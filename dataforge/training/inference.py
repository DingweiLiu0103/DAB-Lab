"""CPU evaluation of models generated here. No model import route or pickle fallback."""

import argparse
import base64
import csv
import hashlib
import io
import json
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

from . import boosting, comparison, encoding, recipes, structured
from .assessment_comparison import PROTOCOL
from .catalog import CATALOG
from .data import images, pixels, sample_fingerprints, sample_keys, table
from .metrics import class_evidence, scores
from .queue import MAX_BYTES
from .text import encode, read_text

# Extra types used by these fixed estimators with the pinned sklearn version.
# Never derive this list from a downloaded file's self-declared types.
TRUSTED = {
    **{key: ['sklearn.utils._bunch.Bunch'] for key in ('voting', 'voting_reg', 'stacking', 'stacking_reg')},
    'lof': ['sklearn.metrics._dist_metrics.EuclideanDistance64', 'sklearn.neighbors._kd_tree.KDTree'],
    'gaussian_process': [
        'sklearn.gaussian_process._gpc._BinaryGaussianProcessClassifierLaplace',
        'sklearn.gaussian_process.kernels.RBF',
    ],
    'gaussian_process_reg': ['sklearn.gaussian_process.kernels.RBF'],
}


def restore(raw):
    """Only call for a trusted local export or a worker-generated job artifact."""
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        if 'manifest.json' in bundle.namelist():
            doc = json.loads(bundle.read('manifest.json'))
            config = doc['config']
            algorithm = config['algorithm']
            spec = CATALOG[algorithm]
            engine = spec['engine']
            if engine in boosting.FILES:
                fitted = boosting.restore(
                    engine, spec['task'], config['params'], bundle.read(boosting.FILES[engine])
                )
            elif engine == 'sklearn':
                import skops.io as sio

                fitted = sio.loads(bundle.read('model.skops'), trusted=TRUSTED.get(algorithm, []))
            else:
                raise ValueError('模型文件类型不匹配')
            return doc, fitted
    import torch

    from .run import model

    doc = torch.load(io.BytesIO(raw), map_location='cpu', weights_only=True)
    config, meta = doc['config'], doc['meta']
    network = model(
        config['algorithm'],
        len(meta['columns']),
        len(meta['classes']) or 1,
        config.get('layers'),
        config.get('params'),
    )
    network.load_state_dict(doc.pop('state_dict'))
    return doc, network.eval()


class OverlapWarning(ValueError):
    def __init__(self, summary):
        self.summary = summary
        super().__init__(summary['message'])


def independence(meta, x, labels, schema):
    target = meta.get('target_column')
    if target and schema.get('target_column') != target:
        raise ValueError('测试集末列目标列名与训练时不一致，请核对目标列')
    notes = []
    result = {}
    if 'target_column' in schema and not target:
        notes.append('无法核验训练目标列名')
    if 'row_keys' not in meta:
        notes.append('旧模型无法核验逐行重叠')
    else:
        keys = [(a[:16], a[:16] + b[:16]) for a, b in sample_keys(x, labels)]
        for name, title in [('train', '训练集'), ('validation', '验证集')]:
            raw = base64.b64decode(meta['row_keys'][name], validate=True)
            pairs = {raw[i : i + 32] for i in range(0, len(raw), 32)}
            features = {pair[:16] for pair in pairs}
            hits = sum(a in features for a, _ in keys)
            changed = hits - sum(pair in pairs for _, pair in keys)
            result[name] = dict(rows=hits, ratio=hits / len(x), changed_labels=changed)
            detail = f'，其中 {changed} 行标签或目标不同' if len(labels) else ''
            notes.append(f'与{title}输入重复 {hits}/{len(x)} 行（{hits / len(x):.2%}）{detail}')
    if meta.get('groups'):
        notes.append('按行比对，请另行核对分组是否交叉')
    if meta.get('split', {}).get('method') == 'tail':
        notes.append('按行比对，请另行核对时间窗口是否交叉')
    result['message'] = '。'.join(notes)
    return result


def inputs(data, spec, meta, evaluate, summary=None):
    if not data or len(data) > MAX_BYTES:
        raise ValueError('请选择大小不超过 16 MiB 的非空文件')
    schema = {}
    text = spec['sample'] == 'text'
    try:
        if spec['kind'] == 'zip':
            if evaluate:
                x, labels, columns = images(data)
            else:
                x, labels, columns = np.asarray([pixels(data)]), [], []
        elif text:
            x, labels, columns = read_text(data, labeled=evaluate)
        elif spec['task'] in structured.TARGETS:
            x, labels, columns = structured.read(spec['task'], data, evaluate)
            schema['target_column'] = spec['task'] + '-v1'
        elif spec['sample'] == 'graph':
            from . import graphs

            graphs.validate(data, evaluate)
            x, labels, columns = table(data, spec['task'] if evaluate else 'prediction', schema=schema)
        else:
            if 'workbench' in meta:
                lineage = meta['workbench']
                plan = lineage['plan']
                header, rows = recipes.read_csv(data)
                source = [k for k in lineage['source_columns'] if evaluate or k != plan['target']]
                group = plan.get('group')
                prepared = meta['source_columns'] + ([plan['target']] if evaluate and plan['target'] else [])
                if header == source or group and header == [k for k in source if k != group]:
                    if evaluate and recipes.source_rows_hash(rows) == lineage['source_rows_sha256']:
                        raise ValueError('测试样本与数据工作台原表整组重复，请改用独立样本')
                    columns, projected, _ = recipes.project(
                        header, rows, plan, prediction=not evaluate, external=True
                    )
                    data = recipes.csv_bytes(columns, projected)
                elif group and header == [group, *prepared]:
                    data = recipes.csv_bytes(prepared, (r[1:] for r in rows))
                elif header != prepared:
                    raise ValueError('请按工作台原表或处理版本的列名和顺序上传，核对目标列')
            x, labels, columns = table(
                data, spec['task'] if evaluate else 'prediction', mixed='encoder' in meta, schema=schema
            )
    except (UnicodeError, csv.Error, OSError, zipfile.BadZipFile, RuntimeError, Image.DecompressionBombError):
        raise ValueError('请检查文件格式、完整性和 CSV 编码') from None
    if not len(x):
        raise ValueError('未找到有效样本')
    if columns != meta.get('source_columns', meta['columns']):
        raise ValueError('输入特征的列名或顺序与训练时不一致')
    if evaluate and meta.get('sample_sets') and sample_fingerprints(x, labels)[0] in meta['sample_sets']:
        raise ValueError('测试样本与原始数据、训练集或验证集整组重复，请改用独立样本')
    if evaluate:
        check = independence(meta, x, labels, schema)
        if summary is not None:
            summary['independence'] = check
            # Preserve the order after projection and before model-specific fitting.
            # Only one digest leaves the trainer, never the individual row keys.
            ordered = hashlib.sha256(json.dumps(columns).encode())
            for key, _ in sample_keys(x, []):
                ordered.update(key)
            target = meta.get('target_column')
            if text:
                target = 'text:second-column'
            elif spec['kind'] == 'zip':
                target = 'image:directory'
            summary['comparison'] = dict(protocol=PROTOCOL, rows_sha256=ordered.hexdigest(), target=target)
    if 'encoder' in meta:
        x, counts = encoding.apply(x, meta['encoder'])
        if 'selected_indices' in meta:
            x = x[:, meta['selected_indices']]
        if summary is not None:
            summary.update(counts)
    if text and spec['engine'] == 'torch':
        x = encode(x, meta['vocabulary'], meta['length'])
    elif not text and columns:
        x = ((x - np.asarray(meta['mean'])) / np.asarray(meta['scale'])).astype(np.float32)
    if evaluate and summary is not None and spec['task'] in ('clustering', 'reduction'):
        # Equal recipes alone do not imply equal fitted encoders, scaling or coordinates.
        transform = {
            k: meta.get(k) for k in ('columns', 'encoder', 'selected_indices', 'mean', 'scale', 'scaling')
        }
        representation = hashlib.sha256(json.dumps(transform, sort_keys=True).encode())
        representation.update(x.astype('<f4', copy=False).tobytes())
        summary['comparison']['representation'] = representation.hexdigest()
    if evaluate and spec['task'] == 'classification':
        mapping = {name: i for i, name in enumerate(meta['classes'])}
        if any(label not in mapping for label in labels):
            raise ValueError('测试集包含训练时未出现的类别，请核对类别映射')
        return x, np.asarray([mapping[label] for label in labels], dtype=np.int64)
    if evaluate and spec['task'] in structured.TARGETS:
        return x, structured.targets(spec['task'], labels)
    if evaluate and spec['task'] == 'regression':
        return x, np.asarray(labels, dtype=np.float64)
    return x, x


def predict(fitted, spec, meta, x, *, reconstruct=False):
    return _outputs(fitted, spec, meta, x, reconstruct)[0]


def _outputs(fitted, spec, meta, x, reconstruct):
    task, engine = spec['task'], spec['engine']
    if engine in boosting.FILES:
        return boosting.predict(fitted, engine, task, x), x
    if engine == 'sklearn':
        from .classic import predict_classic

        if task == 'reduction' and not reconstruct:
            return fitted.transform(x), None
        return predict_classic(fitted, x, reconstruct=task == 'reduction'), x
    import torch

    net = fitted if task != 'reduction' or reconstruct else fitted[:3]
    with torch.inference_mode():
        values = torch.cat([net(batch) for batch in torch.from_numpy(x).split(64)]).numpy()
    if not np.isfinite(values).all():
        raise ValueError('模型输出包含无效数值，请核对特征')
    if task == 'classification':
        return values.argmax(axis=1), values
    if task == 'regression':
        return values[:, 0].astype(np.float64) * meta['target_scale'] + meta['target_mean'], None
    return values, None


def run(raw, data, *, evaluate, algorithm=None, confirm_overlap=False, rows=None, threshold=None):
    try:
        doc, fitted = restore(raw)
    except Exception:
        raise ValueError('无法加载模型，请核对导出文件和训练镜像版本') from None
    name = doc['config']['algorithm']
    if algorithm is not None and name != algorithm:
        raise ValueError('模型与训练记录不匹配')
    spec, meta = CATALOG[name], doc['meta']
    digest = hashlib.sha256(data).hexdigest()
    if evaluate:
        if not meta.get('data_sha256'):
            raise ValueError('旧模型未记录训练数据指纹，无法核对测试集')
        if digest in (meta['data_sha256'], meta.get('workbench', {}).get('source_sha256')):
            raise ValueError('测试文件与训练文件完全相同，请使用另一份未参与训练的数据')
    description = {}
    x, expected = inputs(data, spec, meta, evaluate, description)
    if evaluate and not confirm_overlap:
        check = description['independence']
        if any(check.get(name, {}).get('rows') for name in ('train', 'validation')):
            raise OverlapWarning(check)
    try:
        values, inputs_for_scores = _outputs(fitted, spec, meta, x, evaluate)
        evidence = (
            class_evidence(fitted, spec['engine'], inputs_for_scores)
            if evaluate and spec['task'] == 'classification'
            else None
        )
    except Exception:
        raise ValueError('预测失败，请检查测试数据与模型是否匹配') from None
    if not np.isfinite(values).all():
        raise ValueError('模型输出包含无效数值，请核对特征')
    if not evaluate:
        if spec['task'] == 'classification':
            return [meta['classes'][i] for i in values]
        if spec['task'] == 'anomaly':
            return (values == -1).tolist()
        return values.tolist()
    metrics, details = scores(
        spec['task'],
        expected,
        values,
        meta['classes'],
        quantile=doc['config'].get('params', {}).get('quantile'),
        evidence=evidence,
    )
    result = dict(
        algorithm=name,
        task=spec['task'],
        samples=len(x),
        classes=meta['classes'],
        metrics=metrics,
        data_sha256=digest,
        training_sha256=meta['data_sha256'],
        model_sha256=hashlib.sha256(raw).hexdigest(),
        **description,
        **details,
    )
    facts = result['comparison']
    params = doc['config'].get('params', {})
    if spec['task'] == 'regression':
        facts['quantile'] = params.get('quantile')
    elif spec['task'] == 'reduction':
        facts['dimensions'] = comparison.dimensions(params)
    elif spec['task'] == 'clustering':
        facts['noise_sha256'] = hashlib.sha256((values == -1).tobytes()).hexdigest()
    adjusted = None
    if threshold is not None:
        if (
            len(meta['classes']) != 2
            or evidence is None
            or evidence[0] != threshold['kind']
            or threshold['positive'] != meta['classes'][1]
            or threshold['split_sha256'] != meta['split_sha256']
        ):
            raise ValueError('锁定阈值与模型不匹配')
        adjusted = (evidence[1][:, 1] >= threshold['value']).astype(np.int64)
        locked_metrics, locked_details = scores('classification', expected, adjusted, meta['classes'])
        result['locked'] = dict(threshold=threshold, metrics=locked_metrics, **locked_details)
    if rows is not None:
        # Keep features, text and image names out of the queue. Array order is test sample order.
        task = spec['task']
        if task in ('classification', 'regression') or task in structured.TARGETS:
            rows['actual'] = expected.tolist()
        if task == 'reduction':
            rows['mse'] = np.mean((expected.astype(np.float64) - values) ** 2, axis=1).tolist()
        else:
            rows['predicted'] = values.tolist()
        if adjusted is not None:
            rows['adjusted'] = adjusted.tolist()
    return result


def main():
    parser = argparse.ArgumentParser(description='只加载自己导出的可信模型，使用 CPU 预测或测试。')
    parser.add_argument('model', type=Path)
    parser.add_argument('data', type=Path)
    parser.add_argument('--evaluate', action='store_true', help='使用带真值的测试集，输出汇总指标')
    parser.add_argument('--confirm-overlap', action='store_true', help='已核对重复行，仍继续评分')
    args = parser.parse_args()
    try:
        if args.model.stat().st_size > 32 * 1024**2 or args.data.stat().st_size > MAX_BYTES:
            raise ValueError('文件过大，模型上限 32 MiB，数据上限 16 MiB')
        result = run(
            args.model.read_bytes(),
            args.data.read_bytes(),
            evaluate=args.evaluate,
            confirm_overlap=args.confirm_overlap,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
