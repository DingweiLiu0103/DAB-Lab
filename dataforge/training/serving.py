"""Serve only trainer-generated retained versions. Never deserialize a request as a model."""

import base64
import hashlib
import json
import math

from . import inference, recipes
from .catalog import CATALOG


def schema(raw):
    doc, _ = inference.restore(raw)
    meta = doc['meta']
    return dict(columns=meta.get('source_columns', meta['columns']))


def batch(raw, request):
    import numpy as np

    doc, model = inference.restore(raw)
    spec = CATALOG[doc['config']['algorithm']]
    meta = doc['meta']
    columns = request.get('columns')
    rows = request.get('rows')
    if (
        spec['sample'] != spec['task']
        or spec['task'] not in ('classification', 'regression')
        or set(request) != {'columns', 'rows'}
        or not isinstance(rows, list)
        or not 1 <= len(rows) <= 500
        or columns != meta.get('source_columns', meta['columns'])
    ):
        raise ValueError('仅支持表格分类和回归。请按训练特征列顺序提供 1–500 行。')
    results = []
    valid = []
    prepared = []
    for i, row in enumerate(rows, 1):
        record = dict(row=i)
        results.append(record)
        if not isinstance(row, list) or len(row) != len(columns):
            record['error'] = 'width'
            continue
        if any(
            not (
                (isinstance(x, str) and len(x) <= 128 and x.isprintable())
                or (type(x) in (int, float) and -1e12 <= x <= 1e12)
            )
            for x in row
        ):
            record['error'] = 'value'
            continue
        try:
            data = recipes.csv_bytes(columns, [row])
            x, _ = inference.inputs(data, spec, meta, False)
            if len(x) != 1 or not np.isfinite(x).all():
                raise ValueError()
        except (ValueError, OverflowError):
            record['error'] = 'value'
            continue
        valid.append(record)
        prepared.append(x)
    if prepared:
        values = inference.predict(model, spec, meta, np.concatenate(prepared))
        for record, out in zip(valid, values, strict=True):
            if not math.isfinite(out):
                record['error'] = 'output'
            else:
                record['prediction'] = (
                    meta['classes'][int(out)] if spec['task'] == 'classification' else float(out)
                )
    return dict(rows=results)


def export(raw):
    import numpy as np
    import onnx
    import onnxruntime as ort
    from onnx import TensorProto, helper, numpy_helper

    doc, model = inference.restore(raw)
    cfg, meta = doc['config'], doc['meta']
    if (
        cfg['algorithm'] not in ('ridge', 'linear_regression')
        or cfg.get('interactions')
        or any(k in meta for k in ('workbench', 'encoder', 'selected_indices'))
    ):
        raise ValueError('ONNX 仅支持无额外编码或特征交互的纯数值岭回归和线性回归。')
    n = len(meta['columns'])
    # The native path converts raw inputs to float32 before scaling in double precision.
    constants = dict(
        offset=np.array(meta['mean'], dtype='float64'),
        scale=np.array(meta['scale'], dtype='float64'),
        weights=np.asarray(model.coef_, dtype='float32').reshape(n, 1),
        bias=np.asarray(model.intercept_, dtype='float32').reshape(1),
    )
    steps = [
        helper.make_node('Cast', ['features'], ['double'], to=TensorProto.DOUBLE),
        helper.make_node('Sub', ['double', 'offset'], ['centered']),
        helper.make_node('Div', ['centered', 'scale'], ['scaled']),
        helper.make_node('Cast', ['scaled'], ['x'], to=TensorProto.FLOAT),
        helper.make_node('MatMul', ['x', 'weights'], ['product']),
        helper.make_node('Add', ['product', 'bias'], ['prediction']),
    ]
    graph = helper.make_graph(
        steps,
        'dab-regression',
        [helper.make_tensor_value_info('features', TensorProto.FLOAT, [None, n])],
        [helper.make_tensor_value_info('prediction', TensorProto.FLOAT, [None, 1])],
        [numpy_helper.from_array(value, name) for name, value in constants.items()],
    )
    package = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 17)], ir_version=9)
    helper.set_model_props(
        package, dict(columns=json.dumps(meta['columns']), artifact=hashlib.sha256(raw).hexdigest())
    )
    onnx.checker.check_model(package)
    content = package.SerializeToString()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    session = ort.InferenceSession(content, opts, providers=['CPUExecutionProvider'])
    probes = np.asarray(
        [
            constants['offset'],
            constants['offset'] + constants['scale'],
            constants['offset'] - constants['scale'],
        ],
        dtype='float32',
    )
    native = model.predict(((probes - constants['offset']) / constants['scale']).astype('float32'))
    portable = session.run(None, {'features': probes})[0].ravel()
    if not np.isfinite(portable).all() or not np.allclose(native, portable, atol=1e-4, rtol=1e-5):
        raise ValueError('ONNX 预测一致性校验失败。')
    return dict(
        columns=meta['columns'],
        onnx=base64.b64encode(content).decode(),
        sha256=hashlib.sha256(content).hexdigest(),
    )
