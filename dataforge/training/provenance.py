"""Generate readback evidence inside the trainer, before committing the worker output."""

import hashlib
import json
import platform
from pathlib import Path

from dataforge import env as runtime_env


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def source_hash():
    code = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob('*.py')):
        code.update(path.name.encode() + b'\0' + path.read_bytes().replace(b'\r\n', b'\n') + b'\0')
    return code.hexdigest()


def capture(raw, data):
    import numpy as np

    from . import inference
    from .catalog import CATALOG
    from .data import training_sets

    doc, model = inference.restore(raw)
    config, meta = doc['config'], doc['meta']
    spec = CATALOG[config['algorithm']]
    if spec['task'] not in ('classification', 'regression'):
        return None
    prepared, _ = training_sets(config, data)
    x, _, _, valid, check = prepared
    if any(check[k] != meta[k] for k in ('split_sha256', 'data_sha256', 'columns')):
        raise ValueError('重载后的数据、划分或特征不匹配')
    sample = x[valid[:8]]
    values = inference.predict(model, spec, meta, sample)
    if len(values) != len(sample) or not np.isfinite(values).all():
        raise ValueError('模型重载输出异常')
    metric = 'accuracy' if spec['task'] == 'classification' else 'rmse'
    runtime = {
        k.removesuffix('_version'): str(v)
        for k, v in doc.items()
        if k.endswith('_version') and k != 'format_version'
    }
    runtime.update(
        python=platform.python_version(),
        numpy=np.__version__,
        system=platform.system(),
        device=config['device'],
    )
    processing = {
        k: meta[k]
        for k in (
            'encoder',
            'selected_indices',
            'mean',
            'scale',
            'scaling',
            'workbench',
            'preprocessing',
            'resampling',
            'target_mean',
            'target_scale',
        )
        if k in meta
    }
    return dict(
        code=source_hash(),
        image=runtime_env.get('DATAFORGE_TRAINER_BUILD', 'local'),
        runtime=runtime,
        artifact=hashlib.sha256(raw).hexdigest(),
        cpu_rows=len(sample),
        data=meta['data_sha256'],
        split=meta['split_sha256'],
        seed=meta.get('seed'),
        schema=digest(
            [meta.get('source_columns'), meta['columns'], meta.get('target_column'), meta['classes']]
        ),
        width=len(meta['columns']),
        processing=digest(processing),
        metric=metric,
        score=doc['metrics'][-1][metric],
        task=spec['task'],
        recipe=digest(config),
    )
