"""Prepare the 10 private invoice inputs locally. Requires Pillow and pypdfium2."""

import hashlib
import io
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import pypdfium2 as pdf
from PIL import Image, ImageOps

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dataforge.datasets import invoice
from dataforge.paths import runtime_dir

ROOT = runtime_dir() / 'invoices-v2'
FIELDS = ['发票类型', '发票号码', '发票金额', '发票日期']


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepare(archive):
    ROOT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
        files = {}
        for entry in z.infolist():
            if entry.is_dir() or entry.filename.startswith('__MACOSX/'):
                continue
            name = entry.filename.split('/')[-1]
            if not entry.flag_bits & 0x800:
                name = name.encode('cp437').decode('utf-8')
            if name in files or entry.file_size > 10_000_000:
                raise ValueError('重复文件或文件过大')
            files[name] = entry
        expected = {i: f'发票{i}' + ('.jpg' if i in (7, 8) else '.pdf') for i in range(1, 11)}
        missing = {'正确答案.txt', *expected.values()} - files.keys()
        if missing:
            raise ValueError(
                '缺少固定票据文件 '
                + '、'.join(sorted(missing))
                + '。自己的票据请通过工作台「导入票据」添加。'
            )
        text = z.read(files['正确答案.txt']).decode('utf-8-sig')
        answers = {}
        for index, body in re.findall(r'#发票(\d+)[：:]([^#]+)', text):
            values = dict(re.findall(r'(\S+?)[：:][ \t]*(\S+)', body))
            if set(values) != set(FIELDS) or int(index) in answers:
                raise ValueError('请检查标注字段和编号')
            answers[int(index)] = values
        if sorted(answers) != list(range(1, 11)):
            raise ValueError('需提供发票 1–10 的答案')
        rows = []
        for i in sorted(answers):
            key = f'bill-{i:02}'
            name = expected[i]
            data = z.read(files[name])
            pages = []

            def save(pic, number):
                image_id = f'{key}-p{number}'
                target = Path(tmp) / (image_id + '.png')
                pic = pic.convert('RGB')
                pic.info.clear()
                pic.save(target)
                print(image_id, pic.size)
                pages.append(dict(id=image_id, sha256=digest(target.read_bytes())))

            if name.endswith('.pdf'):
                with pdf.PdfDocument(data) as doc:
                    if len(doc) != (4 if i == 10 else 1):
                        raise ValueError('与固定票据包页数不一致。请在数据集页面使用「导入票据」。')
                    for n in range(len(doc)):
                        page = doc[n]
                        try:
                            bitmap = page.render(scale=2300 / max(page.get_size()))
                            try:
                                save(bitmap.to_pil(), n + 1)
                            finally:
                                bitmap.close()
                        finally:
                            page.close()
            else:
                with Image.open(io.BytesIO(data)) as src:
                    save(ImageOps.exif_transpose(src), 1)
            rows.append(
                dict(id=key, filename=name, expected=answers[i], pages=pages, source_sha256=digest(data))
            )
        label = Path(tmp) / 'labels.json'
        label.write_bytes(json.dumps(rows, ensure_ascii=False, indent=2).encode())
        print('Manifest SHA256', digest(label.read_bytes()))
        if digest(label.read_bytes()) != invoice.LOCK:
            raise ValueError('与固定票据包不一致。请在数据集页面使用「导入票据」。')
        if ROOT.exists():
            if any(
                not (ROOT / f.name).exists() or (ROOT / f.name).read_bytes() != f.read_bytes()
                for f in Path(tmp).iterdir()
            ):
                raise ValueError('已存在不同的样本，请检查版本')
        else:
            Path(tmp).rename(ROOT)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('用法  python provision/invoice_import.py "发票测试.zip"')
    try:
        prepare(sys.argv[1])
    except (ValueError, OSError, zipfile.BadZipFile, pdf.PdfiumError) as exc:
        sys.exit(f'固定票据包导入失败 · {exc}')
