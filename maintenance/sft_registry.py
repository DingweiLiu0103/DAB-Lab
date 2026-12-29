"""Pin local SFT inputs and reconcile worker receipts. No model imports or execution."""

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

from maintenance import sft_data

LORA = ('target_modules', 'r', 'lora_alpha', 'lora_dropout')
BOUNDS = dict(
    r=(1, 256),
    lora_alpha=(1, 4096),
    batch_size=(1, 1024),
    seed=(0, 2**32 - 1),
    max_length=(2, 131072),
    max_steps=(1, 1000000),
    gpu_mib=(0, 1048576),
)
HASH = re.compile('[0-9a-f]{64}')


def _check(ok, message='登记文件格式无效。'):
    if not ok:
        raise ValueError(message)


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _regular(path, folder=False):
    # Check before resolving or opening any child, including Windows junctions.
    _check(
        not path.drive.startswith('\\\\')
        and all(not p.is_symlink() and not p.is_junction() for p in (path, *path.parents))
        and (path.is_dir() if folder else path.is_file()),
        '请使用本地普通文件和目录，不能使用链接。',
    )


def _read(path, limit=1024**2):
    _regular(path)
    with path.open('rb') as f:
        raw = f.read(limit + 1)
    _check(0 < len(raw) <= limit, '元数据大小无效。')
    return raw


def _json(raw):
    try:
        obj = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=sft_data._unique)
        _check(isinstance(obj, dict) and obj)
        _encode(obj)
        return obj
    except (ValueError, RecursionError):
        raise ValueError('请检查 JSON 结构、编码和数值。') from None


def _weight(path):
    """Only dense floating point weights. Read the tensor layout without importing a runtime."""
    _regular(path)
    with path.open('rb') as f:
        size = os.fstat(f.fileno()).st_size
        n = int.from_bytes(f.read(8), 'little')
        _check(0 < n <= 32 * 1024**2 and n + 8 < size, '权重文件为空或不完整。')
        header = f.read(n)
        _check(header.startswith(b'{'))
        entries = _json(header)
        metadata = entries.pop('__metadata__', {})
        _check(isinstance(metadata, dict) and all(isinstance(v, str) for v in metadata.values()))
        widths = {'F16': 2, 'BF16': 2, 'F32': 4}
        layout, ranges = {}, []
        for name, item in entries.items():
            _check(name and isinstance(item, dict) and set(item) == {'dtype', 'shape', 'data_offsets'})
            kind, shape, bounds = item['dtype'], item['shape'], item['data_offsets']
            _check(
                isinstance(kind, str)
                and kind in widths
                and isinstance(shape, list)
                and len(shape) <= 8
                and all(type(k) is int and 0 < k <= 2**32 for k in shape)
                and isinstance(bounds, list)
                and len(bounds) == 2
                and all(type(k) is int for k in bounds),
                '权重类型或形状不受支持。',
            )
            start, end = bounds
            _check(end - start == math.prod(shape) * widths[kind], '张量长度不匹配。')
            ranges.append((start, end))
            layout[name] = shape
        pos = 0
        for start, end in sorted(ranges):
            _check(start == pos, '张量区间重叠或缺失。')
            pos = end
        _check(pos + n + 8 == size, '权重文件长度不匹配。')
        # Include the exact header used for validation in the digest.
        h = hashlib.sha256(n.to_bytes(8, 'little') + header)
        for block in iter(lambda: f.read(1024**2), b''):
            h.update(block)
        _check(f.tell() == size, '读取时权重文件已变化。')
        return h.hexdigest(), layout


def _expected(tensors, plan):
    # PEFT linear modules use A[r,input] and B[output,r] for W[output,input].
    expected = {}
    for target in plan['target_modules']:
        suffix = target + '.weight'
        keys = [k for k in tensors if k == suffix or k.endswith('.' + suffix)]
        _check(keys, '基座缺少指定的 LoRA 目标层。')
        for key in keys:
            _check(len(tensors[key]) == 2, '目标层须为线性层权重。')
            outputs, inputs = tensors[key]
            prefix = 'base_model.model.' + key.removesuffix('weight')
            expected[prefix + 'lora_A.weight'] = [plan['r'], inputs]
            expected[prefix + 'lora_B.weight'] = [outputs, plan['r']]
    return expected


def _names(folder):
    _regular(folder, True)
    names = set()
    for item in folder.iterdir():
        _check(len(names) < 1024, '目录文件过多。')
        names.add(item.name)
    return names


def _base(folder):
    names = _names(folder)
    required = {'config.json', 'tokenizer.json', 'tokenizer_config.json'}
    optional = {
        'chat_template.jinja',
        'special_tokens_map.json',
        'generation_config.json',
        'added_tokens.json',
    }
    _check(required <= names, '缺少基座配置或分词器。')
    files = {}
    for name in sorted(names & (required | optional)):
        raw = _read(folder / name, 64 * 1024**2 if name == 'tokenizer.json' else 4 * 1024**2)
        files[name] = _sha(raw)
        if name == 'chat_template.jinja':
            try:
                _check(raw.decode('utf8').strip())
            except UnicodeError:
                raise ValueError('需要 UTF-8 对话模板。') from None
            continue
        meta = _json(raw)
        if name in ('config.json', 'tokenizer_config.json'):
            _check('auto_map' not in meta, '不接受需要自定义代码的模型。')
        if name == 'tokenizer_config.json':
            template = meta.get('chat_template')
            if 'chat_template.jinja' in names:
                _check(template is None, '存在多个对话模板。')
            else:
                _check(isinstance(template, str) and template.strip(), '缺少单一对话模板。')
    mapping = None
    weights = names - set(files)
    if 'model.safetensors.index.json' in weights:
        index = 'model.safetensors.index.json'
        raw = _read(folder / index, 16 * 1024**2)
        files[index] = _sha(raw)
        mapping = _json(raw).get('weight_map')
        _check(isinstance(mapping, dict) and mapping and all(isinstance(v, str) for v in mapping.values()))
        weights.remove(index)
        _check(set(mapping.values()) == weights, '分片与索引不一致。')
        _check(
            weights
            == {f'model-{n:05d}-of-{len(weights):05d}.safetensors' for n in range(1, len(weights) + 1)},
            '分片编号不连续或文件名无效。',
        )
    else:
        _check(weights == {'model.safetensors'}, '请提供只含规定配置和 safetensors 权重的目录。')
    tensors = {}
    for name in sorted(weights):
        files[name], layout = _weight(folder / name)
        if mapping is not None:
            _check(all(mapping.get(t) == name for t in layout), '分片张量与索引不一致。')
        tensors.update(layout)
    _check(mapping is None or mapping.keys() == tensors.keys(), '分片缺少登记张量。')
    return files, tensors


def _valid_lora(plan):
    targets = plan.get('target_modules')
    return (
        isinstance(targets, list)
        and 1 <= len(targets) <= 64
        and all(isinstance(k, str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9.]{0,127}', k) for k in targets)
        and len(set(targets)) == len(targets)
        and type(plan.get('lora_dropout')) in (int, float)
        and 0 <= plan['lora_dropout'] < 1
        and all(type(plan.get(k)) is int for k in ('r', 'lora_alpha'))
    )


def _plan(raw):
    params = _json(raw)
    _check(
        set(params) == {*LORA, *BOUNDS, 'learning_rate'}
        and _valid_lora(params)
        and all(type(params[k]) is int and lo <= params[k] <= hi for k, (lo, hi) in BOUNDS.items())
        and type(params['learning_rate']) in (float, int)
        and 0 < params['learning_rate'] <= 1,
        '请检查目标层、LoRA 参数、训练步数和资源上限。',
    )
    return params


def _inputs(base, data, plan):
    _regular(data, True)
    raw = _read(plan)
    params = _plan(raw)
    paths = [data / (part + '.jsonl') for part in sft_data.PARTS]
    for path in paths:
        _regular(path)
    _, splits = sft_data.inspect(paths)
    files, tensors = _base(base)
    return dict(schema=1, base=files, data=splits, plan=params, plan_sha256=_sha(raw)), _expected(
        tensors, params
    )


def _authorize(path, inputs):
    raw = _read(path)
    grant = _json(raw)
    try:
        valid_until = date.fromisoformat(grant['expires'])
    except (KeyError, ValueError, TypeError):
        raise ValueError('请提供训练授权截止日期。') from None
    _check(
        set(grant) == {'purpose', 'inputs', 'reference', 'expires'}
        and grant['purpose'] == 'sft'
        and grant['inputs'] == inputs
        and valid_until >= datetime.now(UTC).date()
        and isinstance(grant['reference'], str)
        and 0 < len(grant['reference'].strip()) <= 128,
        '请核对训练用途、输入版本、授权编号与有效期。',
    )
    return dict(sha256=_sha(raw), expires=valid_until.isoformat())


def _binding(folder, receipt, run, plan, expected):
    _check(_names(folder) == {'adapter_model.safetensors', 'adapter_config.json'}, '适配器目录内容无效。')
    raw = _read(folder / 'adapter_config.json')
    config = _json(raw)
    _check(
        config.get('peft_type') == 'LORA'
        and config.get('task_type') == 'CAUSAL_LM'
        and _valid_lora(config)
        and set(config['target_modules']) == set(plan['target_modules'])
        and all(config[k] == plan[k] for k in LORA[1:])
        and config.get('bias', 'none') == 'none'
        and not any(
            config.get(k)
            for k in (
                'rank_pattern',
                'alpha_pattern',
                'use_dora',
                'use_rslora',
                'modules_to_save',
                'fan_in_fan_out',
                'lora_bias',
            )
        ),
        '适配器与登记的 LoRA 参数不一致。',
    )
    proof = _json(_read(receipt))
    _check(
        set(proof) == {'run', 'config', 'weights', 'steps', 'image'}
        and proof['run'] == run
        and proof['config'] == _sha(raw)
        and type(proof['steps']) is int
        and 1 <= proof['steps'] <= plan['max_steps']
        and isinstance(proof['image'], str)
        and HASH.fullmatch(proof['image']),
        '适配器、训练回执或原登记不一致。',
    )
    digest, layout = _weight(folder / 'adapter_model.safetensors')
    _check(proof['weights'] == digest and layout == expected, '适配器摘要、目标层、秩或矩阵形状不符。')
    return dict(schema=1, kind='adapter', **proof)


def _record(folder, entry, existing=False):
    _regular(folder, True)
    raw = _encode(entry)
    key = _sha(raw)
    target = folder / (key + '.json')
    if not existing and not target.exists():
        # Link a complete snapshot into place without clobbering a concurrent writer.
        tmp = tempfile.NamedTemporaryFile(dir=folder, delete=False)
        try:
            with tmp:
                tmp.write(raw)
                tmp.flush()
                os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, target)
            except FileExistsError:
                pass
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    _check(target.exists() and _read(target) == raw, '原登记缺失或内容已改变。')
    return key


def register(*, base, data, plan, grant=None, registry=None, adapter=None, receipt=None, existing_only=False):
    """With existing_only, validate the original records without publishing even a missing snapshot."""
    _check(
        (adapter is None) == (receipt is None)
        and (registry is None) == (grant is None)
        and (adapter is None or registry is not None),
        '请同时提供授权与登记目录，绑定时另需适配器和训练回执。',
    )
    if registry is not None:
        _regular(registry, True)
        for folder in (base, data, adapter):
            if folder is not None:
                _regular(folder, True)
                _check(
                    not registry.resolve().is_relative_to(folder.resolve()), '登记目录不能位于输入目录内。'
                )
    snapshot, expected = _inputs(base, data, plan)
    inputs = _sha(_encode(snapshot))
    result = dict(inputs=inputs, **snapshot)
    if grant is None:
        return result
    approval = _authorize(grant, inputs)
    result['run'] = _record(
        registry, dict(result, approval=approval, kind='sft'), existing=existing_only or adapter is not None
    )
    if adapter is not None:
        proof = _binding(adapter, receipt, result['run'], snapshot['plan'], expected)
        result['adapter'] = _record(registry, proof, existing=existing_only)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='核对本地训练输入，登记授权与适配器版本。不加载模型或执行训练。'
    )
    for key in ('base', 'data', 'plan', 'grant', 'registry', 'adapter', 'receipt'):
        parser.add_argument('--' + key, type=Path, required=key in ('base', 'data', 'plan'))
    args = parser.parse_args()
    try:
        result = register(**vars(args))
    except OSError:
        parser.error('请检查本地文件、登记目录权限和硬链接支持。')
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
