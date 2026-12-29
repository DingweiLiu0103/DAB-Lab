"""Immutable, local OCR datasets. Upload names are metadata, never filesystem paths."""

import hashlib
import io
import json
import math
import re
import tempfile
import threading
from pathlib import Path

import pypdfium2 as pdf
from PIL import Image, ImageOps

from dataforge import storage as s

from . import invoice_labels as labels

PREFIX = 'invoice-user-'
PROTOCOL = 'invoice-custom-v1'
MAX_DOC_BYTES = 12 * 1024**2
MAX_TOTAL_BYTES = 32 * 1024**2
MAX_PAGES = 100
MAX_DOC_PAGES = 10
MAX_IMAGE_PIXELS = 36_000_000
MAX_SIDE = 2300
# PDFium must not be called from multiple threads. Also bound resident image memory.
_IMPORT_LOCK = threading.Lock()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _store():
    return s.DATA / 'invoice-sets'


def _digest(dataset_id):
    match = re.fullmatch(PREFIX + r'([a-f0-9]{64})', dataset_id)
    if not match:
        raise ValueError('票据题集编号无效')
    return match[1]


def _read(digest):
    try:
        data = (_store() / digest / 'labels.json').read_bytes()
    except OSError as exc:
        raise ValueError('票据样本清单缺失，请重新导入原始文件') from exc
    if _sha(data) != digest:
        raise ValueError('票据样本清单校验失败')
    return json.loads(data)


def image(key):
    match = re.fullmatch(r'user-([a-f0-9]{64})-(\d{1,2})-(\d{1,2})', key)
    if not match:
        raise ValueError('发票页面不存在')
    digest, doc, page = match.groups()
    entries = _read(digest)['documents']
    if not 1 <= int(doc) <= len(entries) or not 1 <= int(page) <= len(entries[int(doc) - 1]['pages']):
        raise ValueError('发票页面不存在')
    expected = entries[int(doc) - 1]['pages'][int(page) - 1]
    try:
        data = (_store() / digest / f'{doc}-{page}.png').read_bytes()
    except OSError as exc:
        raise ValueError('票据图片缺失') from exc
    if _sha(data) != expected:
        raise ValueError('票据图片校验失败')
    return data


def _question(fields):
    rules = {'text': '文本，保留前导零', 'money': '金额，单位元，保留两位小数', 'date': '日期，YYYY-MM-DD'}
    lines = [f'「{name}」：{rules[kind]}' for name, kind in fields.items()]
    return '识别整份票据。按以下字段名返回字符串值，无法识别用空字符串。\n' + '\n'.join(lines)


def _dataset(digest, record):
    fields = record['fields']
    question = _question(fields)
    tasks = []
    count = 0
    for n, row in enumerate(record['documents'], 1):
        pages = [f'user-{digest}-{n}-{k}' for k in range(1, len(row['pages']) + 1)]
        count += len(pages)
        tags = [row['filename'].rsplit('.', 1)[-1].upper(), '多页' if len(pages) > 1 else '单页']
        if '发票类型' in row['expected']:
            tags.insert(0, row['expected']['发票类型'])
        tasks.append(
            dict(
                id=f'doc-{n:02}',
                image_ids=pages,
                filename=row['filename'],
                question=question,
                expected=row['expected'],
                field_types=fields,
                tags=tags,
            )
        )
    ds = dict(
        id=PREFIX + digest,
        source='invoice',
        name=record['name'],
        revision='v1-' + digest[:12],
        description=f'{len(tasks)} 份票据，共 {count} 页。每份一次请求，{len(fields)} 项全对才通过。',
        ability='票据识别与结构化提取',
        ability_note='、'.join(fields),
        fields=fields,
        image_manifest_sha256=digest,
        databases={},
        tasks=tasks,
    )

    if 'visual' in record:
        from . import visual_qa

        return visual_qa.dataset(ds, record)
    return ds


def fingerprints(ds):
    digest = _digest(ds['id'])
    canonical = _dataset(digest, _read(digest))
    tasks = {task['id']: task for task in canonical.pop('tasks')}
    if (
        not ds.get('tasks')
        or any(ds.get(k) != v for k, v in canonical.items())
        or any(tasks.get(task['id']) != task for task in ds['tasks'])
    ):
        raise ValueError('票据题目或评分答案与导入时不一致')
    return {ds['id'] + '/' + key: _sha(image(key)) for task in ds['tasks'] for key in task['image_ids']}


def _render(name, data, save):
    try:
        if name.lower().endswith('.pdf'):
            with pdf.PdfDocument(data) as doc:
                if not 1 <= len(doc) <= MAX_DOC_PAGES:
                    raise ValueError(f'每份 PDF 须为 1–{MAX_DOC_PAGES} 页')
                for index in range(len(doc)):
                    page = doc[index]
                    try:
                        size = page.get_size()
                        if not all(math.isfinite(v) and v > 0 for v in size):
                            raise ValueError('PDF 页面尺寸无效')
                        bitmap = page.render(scale=MAX_SIDE / max(size))
                        try:
                            save(bitmap.to_pil())
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
        else:
            fmt = 'PNG' if name.lower().endswith('.png') else 'JPEG'
            with Image.open(io.BytesIO(data), formats=[fmt]) as pic:
                if pic.width * pic.height > MAX_IMAGE_PIXELS or getattr(pic, 'n_frames', 1) != 1:
                    raise ValueError('请使用 3600 万像素以内的单帧图片')
                pic.draft('RGB', (MAX_SIDE, MAX_SIDE))
                pic = ImageOps.exif_transpose(pic)
                pic.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
                if 'A' in pic.getbands() or 'transparency' in pic.info:
                    alpha = pic.convert('RGBA')
                    pic = Image.new('RGB', alpha.size, 'white')
                    pic.paste(alpha, mask=alpha.getchannel('A'))
                save(pic)
    except ValueError as exc:
        raise ValueError(f'{name} · {exc}') from exc
    except Exception as exc:
        raise ValueError(f'{name} · 无法读取，请检查文件格式、加密状态和完整性') from exc


def create(body):
    title = labels._text(body.get('name'), 80)
    fields = labels.schema(body.get('fields'))
    files = body.get('files')
    if not isinstance(files, list) or not 1 <= len(files) <= labels.MAX_DOCS:
        raise ValueError(f'请一次选择 1–{labels.MAX_DOCS} 份票据')
    names = [labels.filename(item.get('name') if isinstance(item, dict) else None) for item in files]
    if len(set(n.casefold() for n in names)) != len(names):
        raise ValueError('票据文件名重复，请重命名后再导入')
    answers = labels.answers_for(names, fields, body.get('answers'))
    record = dict(protocol=PROTOCOL, name=title, fields=fields, documents=[])
    _store().mkdir(parents=True, exist_ok=True)
    with _IMPORT_LOCK, tempfile.TemporaryDirectory(dir=_store()) as tmp:
        stage = Path(tmp) / 'pages'
        stage.mkdir()
        total_bytes = page_count = rendered_bytes = 0
        for n, (name, item) in enumerate(sorted(zip(names, files)), 1):
            data = labels.decode(item.get('content'), MAX_DOC_BYTES)
            total_bytes += len(data)
            if total_bytes > MAX_TOTAL_BYTES:
                raise ValueError('原始票据总大小不能超过 32 MB')
            pages = []
            doc_bytes = 0

            def save(pic):
                nonlocal page_count, rendered_bytes, doc_bytes
                page_count += 1
                if page_count > MAX_PAGES:
                    raise ValueError(f'票据合计不能超过 {MAX_PAGES} 页')
                target = stage / f'{n}-{len(pages) + 1}.png'
                rgb = pic.convert('RGB')
                rgb.info.clear()
                rgb.save(target)
                raw = target.read_bytes()
                rendered_bytes += len(raw)
                doc_bytes += len(raw)
                if doc_bytes > 24 * 1024**2 or rendered_bytes > 160 * 1024**2:
                    raise ValueError('转为 PNG 后每份上限为 24 MB，合计上限为 160 MB，请压缩或分批导入')
                pages.append(_sha(raw))

            _render(name, data, save)
            record['documents'].append(
                dict(
                    filename=name,
                    source_sha256=_sha(data),
                    expected=answers[name],
                    pages=pages,
                )
            )
        return _publish(stage, record)


def revise(body):
    """Save human corrections to a new immutable bank using the verified original pages."""
    ident = body.get('dataset_id')
    if not isinstance(ident, str):
        raise ValueError('请选择本地导入的票据题集')
    digest = _digest(ident)
    if body.get('reviewed') is not True:
        raise ValueError('请对照原图核对所有修改')
    edits = body.get('answers')
    if not isinstance(edits, dict) or not edits:
        raise ValueError('请填写要修订的票据标注')
    with _IMPORT_LOCK:
        saved = s.get('datasets', ident)
        record = _read(digest)
        ds = _dataset(digest, record)
        if any(saved.get(k) != v for k, v in ds.items()) or body.get('revision') != ds['revision']:
            raise ValueError('票据版本不一致，请重新核对')
        tasks = {t['id']: t for t in ds['tasks']}
        if not edits.keys() <= tasks.keys():
            raise ValueError('所选票据不在该版本内')
        changes = {tasks[key]['filename']: value for key, value in edits.items()}
        corrected = labels.answers_for(list(changes), record['fields'], changes)
        if all(corrected[tasks[key]['filename']] == tasks[key]['expected'] for key in edits):
            raise ValueError('规范化后标注没有变化')
        with tempfile.TemporaryDirectory(dir=_store()) as tmp:
            stage = Path(tmp) / 'pages'
            stage.mkdir()
            for n, (task, row) in enumerate(zip(ds['tasks'], record['documents'], strict=True), 1):
                if row['filename'] in corrected:
                    row['expected'] = corrected[row['filename']]
                for page, key in enumerate(task['image_ids'], 1):
                    (stage / f'{n}-{page}.png').write_bytes(image(key))
            return _publish(stage, record)


def _publish(stage, record):
    """Publish a complete bank while holding the import lock. Identical corrections reuse it."""
    payload = json.dumps(record, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    (stage / 'labels.json').write_bytes(payload)
    digest = _sha(payload)
    ds = _dataset(digest, record)
    target = _store() / digest
    existing = target.exists()
    if existing:
        fingerprints(ds)
    with s.LOCK:
        published = False
        try:
            with s.connect() as db:
                db.execute(
                    "INSERT OR IGNORE INTO objects VALUES ('datasets',?,?)",
                    (ds['id'], json.dumps({**ds, 'created_at': s.now()}, ensure_ascii=False)),
                )
                if not existing:
                    stage.rename(target)
                    published = True
        except Exception:
            # A failed SQLite commit must not leave this import's private pages behind.
            if published:
                target.rename(stage)
            raise
    return s.get('datasets', ds['id'])
