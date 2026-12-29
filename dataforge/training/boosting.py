"""CPU-only boosted trees with native model formats. No pickled estimators."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .resources import run_threads

FILES = {'xgboost': 'model.ubj', 'lightgbm': 'model.txt', 'catboost': 'model.cbm'}


def estimator(engine, task, params):
    classify = task == 'classification'
    count, rate, depth = (params[k] for k in ('n_estimators', 'learning_rate', 'tree_depth'))
    if engine == 'catboost':
        from catboost import CatBoostClassifier, CatBoostRegressor

        cls = CatBoostClassifier if classify else CatBoostRegressor
        return cls(
            iterations=count,
            learning_rate=rate,
            depth=depth,
            thread_count=run_threads(),
            random_seed=42,
            verbose=False,
            allow_writing_files=False,
        )
    options = dict(
        n_estimators=count, learning_rate=rate, max_depth=depth, random_state=42, n_jobs=run_threads()
    )
    if engine == 'xgboost':
        from xgboost import XGBClassifier, XGBRegressor

        cls = XGBClassifier if classify else XGBRegressor
        return cls(**options, tree_method='hist', device='cpu', verbosity=0)
    if engine == 'lightgbm':
        from lightgbm import LGBMClassifier, LGBMRegressor

        cls = LGBMClassifier if classify else LGBMRegressor
        return cls(
            **options,
            num_leaves=min(2**depth, 63),
            min_child_samples=3,
            deterministic=True,
            force_col_wise=True,
            verbosity=-1,
        )
    raise ValueError('未知提升树类型')


def save(model, engine):
    if engine == 'lightgbm':
        return model.booster_.model_to_string().encode()
    with TemporaryDirectory() as directory:
        path = Path(directory) / FILES[engine]
        model.save_model(str(path))
        return path.read_bytes()


def restore(engine, task, params, data):
    if engine == 'lightgbm':
        from lightgbm import Booster

        return Booster(model_str=data.decode())
    model = estimator(engine, task, params)
    if engine == 'xgboost':
        model.load_model(bytearray(data))
    else:
        model.load_model(blob=data, format='cbm')
    return model


def predict(model, engine, task, sample):
    import numpy as np

    # The sklearn wrapper already returns integer class IDs. Use the same
    # native Booster probabilities at fit time and after restoring model.txt.
    if engine == 'lightgbm':
        model = getattr(model, 'booster_', model)
    values = model.predict(sample)
    if task == 'classification' and engine == 'lightgbm':
        values = values.argmax(axis=1) if values.ndim > 1 else values > 0.5
    return np.asarray(values, dtype=np.int64 if task == 'classification' else np.float64).reshape(-1)
