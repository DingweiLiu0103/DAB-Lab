"""Allowlisted CPU estimators. Only the isolated worker restores these artifacts."""

import io
import json
import time
import warnings
import zipfile

import numpy as np

from . import boosting
from .catalog import CATALOG
from .data import profile
from .metrics import class_evidence, scores


def estimator(algorithm, params):
    from sklearn import (
        cluster,
        decomposition,
        discriminant_analysis,
        ensemble,
        kernel_ridge,
        linear_model,
        mixture,
        naive_bayes,
        neighbors,
        svm,
        tree,
    )

    spec = CATALOG[algorithm]
    if spec['engine'] in boosting.FILES:
        return boosting.estimator(spec['engine'], spec['task'], params)
    if algorithm.removesuffix('_reg') in ('bagging', 'voting', 'stacking'):
        return combined(algorithm, params)
    if algorithm == 'nmf':
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import MinMaxScaler

        return make_pipeline(
            MinMaxScaler(clip=True),
            decomposition.NMF(
                n_components=params['n_components'],
                max_iter=params['nmf_iter'],
                init='nndsvda',
                random_state=42,
            ),
        )
    if algorithm == 'sgd_one_class':
        from sklearn.kernel_approximation import RBFSampler
        from sklearn.pipeline import make_pipeline

        return make_pipeline(
            RBFSampler(gamma=params['gamma'], n_components=128, random_state=42),
            linear_model.SGDOneClassSVM(nu=params['nu'], random_state=42),
        )
    if algorithm == 'elliptic_envelope':
        from sklearn.covariance import EllipticEnvelope

        return EllipticEnvelope(**params, random_state=42)
    if algorithm.startswith('tfidf_'):
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.pipeline import make_pipeline

        options = dict(params)
        vectorizer = TfidfVectorizer(
            analyzer='char',
            ngram_range=(1, 2),
            max_features=options.pop('max_features'),
            sublinear_tf=True,
            dtype=np.float32,
        )
        classifier = {
            'tfidf_nb': naive_bayes.MultinomialNB,
            'tfidf_complement': naive_bayes.ComplementNB,
            'tfidf_logistic': linear_model.LogisticRegression,
            'tfidf_svm': svm.LinearSVC,
        }[algorithm]
        if algorithm not in ('tfidf_nb', 'tfidf_complement'):
            options.update(random_state=42, max_iter=2000)
        return make_pipeline(vectorizer, classifier(**options))
    if algorithm.startswith('gaussian_process'):
        from sklearn.gaussian_process import GaussianProcessClassifier, GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import RBF

        options = dict(kernel=RBF(params['kernel_length']), optimizer=None, random_state=42)
        if spec['task'] == 'regression':
            return GaussianProcessRegressor(**options, normalize_y=True, alpha=1e-4)
        return GaussianProcessClassifier(**options)
    registry = {
        'perceptron': linear_model.Perceptron,
        'sgd_classifier': linear_model.SGDClassifier,
        'sgd_reg': linear_model.SGDRegressor,
        'qda': discriminant_analysis.QuadraticDiscriminantAnalysis,
        'nearest_centroid': neighbors.NearestCentroid,
        'kernel_ridge': kernel_ridge.KernelRidge,
        'gbdt': ensemble.GradientBoostingClassifier,
        'gbdt_reg': ensemble.GradientBoostingRegressor,
        'quantile_reg': ensemble.GradientBoostingRegressor,
        'dbscan': cluster.DBSCAN,
        'birch': cluster.Birch,
        'ica': decomposition.FastICA,
        'svd': decomposition.TruncatedSVD,
        'kernel_pca': decomposition.KernelPCA,
        'adaboost_reg': ensemble.AdaBoostRegressor,
        'bayesian_ridge': linear_model.BayesianRidge,
        'huber': linear_model.HuberRegressor,
        'gaussian_nb': naive_bayes.GaussianNB,
        'lda': discriminant_analysis.LinearDiscriminantAnalysis,
        'ridge_classifier': linear_model.RidgeClassifier,
        'linear_svc': svm.LinearSVC,
        'svc': svm.SVC,
        'knn': neighbors.KNeighborsClassifier,
        'decision_tree': tree.DecisionTreeClassifier,
        'random_forest': ensemble.RandomForestClassifier,
        'extra_trees': ensemble.ExtraTreesClassifier,
        'adaboost': ensemble.AdaBoostClassifier,
        'hist_gradient': ensemble.HistGradientBoostingClassifier,
        'linear_regression': linear_model.LinearRegression,
        'ridge': linear_model.Ridge,
        'lasso': linear_model.Lasso,
        'elastic_net': linear_model.ElasticNet,
        'svr': svm.SVR,
        'knn_reg': neighbors.KNeighborsRegressor,
        'tree_reg': tree.DecisionTreeRegressor,
        'forest_reg': ensemble.RandomForestRegressor,
        'extra_reg': ensemble.ExtraTreesRegressor,
        'hist_reg': ensemble.HistGradientBoostingRegressor,
        'kmeans': cluster.KMeans,
        'mini_kmeans': cluster.MiniBatchKMeans,
        'gmm': mixture.GaussianMixture,
        'bayesian_gmm': mixture.BayesianGaussianMixture,
        'mean_shift': cluster.MeanShift,
        'factor_analysis': decomposition.FactorAnalysis,
        'pca': decomposition.PCA,
        'isolation_forest': ensemble.IsolationForest,
        'lof': neighbors.LocalOutlierFactor,
        'one_class_svm': svm.OneClassSVM,
    }
    model = registry[algorithm]()
    values = dict(params)
    if 'random_state' in model.get_params():
        values['random_state'] = 42
    if algorithm in ('sgd_classifier', 'sgd_reg'):
        values['alpha'] = values.pop('sgd_alpha')
        if algorithm == 'sgd_classifier':
            values['loss'] = 'log_loss'
    elif algorithm in ('gbdt', 'gbdt_reg', 'quantile_reg'):
        values['max_depth'] = values.pop('tree_depth')
        if algorithm == 'quantile_reg':
            values.update(loss='quantile', alpha=values.pop('quantile'))
    elif algorithm in ('kernel_ridge', 'kernel_pca'):
        values['kernel'] = 'rbf'
        if algorithm == 'kernel_pca':
            values.update(fit_inverse_transform=True, eigen_solver='arpack')
    elif algorithm == 'ica':
        values.update(max_iter=500, whiten='unit-variance')
    elif algorithm == 'lda':
        values.update(solver='lsqr', shrinkage='auto')
    elif algorithm in ('gmm', 'bayesian_gmm'):
        values.update(n_components=values.pop('mixtures'), covariance_type='diag')
    elif algorithm == 'lof':
        values['novelty'] = True
    elif algorithm in ('knn', 'knn_reg'):
        values['algorithm'] = 'brute'
    elif algorithm in ('hist_gradient', 'hist_reg'):
        values['early_stopping'] = False
    elif algorithm == 'linear_svc':
        values['max_iter'] = 5000
    return model.set_params(**values)


def combined(algorithm, params):
    from sklearn import ensemble, linear_model, tree

    classify = not algorithm.endswith('_reg')
    if algorithm.startswith('bagging'):
        cls = ensemble.BaggingClassifier if classify else ensemble.BaggingRegressor
        base = tree.DecisionTreeClassifier if classify else tree.DecisionTreeRegressor
        return cls(
            estimator=base(max_depth=params['max_depth']),
            n_estimators=params['n_estimators'],
            random_state=42,
            n_jobs=1,
        )
    forest = ensemble.RandomForestClassifier if classify else ensemble.RandomForestRegressor
    linear = (
        linear_model.LogisticRegression(random_state=42, max_iter=2000) if classify else linear_model.Ridge()
    )
    estimators = [('linear', linear), ('forest', forest(**params, random_state=42, n_jobs=1))]
    if algorithm.startswith('voting'):
        if classify:
            return ensemble.VotingClassifier(estimators=estimators, voting='soft', n_jobs=1)
        return ensemble.VotingRegressor(estimators=estimators, n_jobs=1)
    cls = ensemble.StackingClassifier if classify else ensemble.StackingRegressor
    return cls(estimators=estimators, final_estimator=linear, cv=3, n_jobs=1)


def predict_classic(model, sample, *, reconstruct=False):
    from sklearn.cluster import DBSCAN

    if isinstance(model, DBSCAN):
        from sklearn.metrics import pairwise_distances_argmin_min

        # DBSCAN is transductive. Assign held-out inputs only to existing core points.
        if not len(model.components_):
            return np.full(len(sample), -1, dtype=np.int64)
        ids, distances = pairwise_distances_argmin_min(sample, model.components_)
        labels = model.labels_[model.core_sample_indices_[ids]]
        return np.where(distances <= model.eps, labels, -1)
    if reconstruct:
        from sklearn.decomposition import FactorAnalysis

        latent = model.transform(sample)
        if isinstance(model, FactorAnalysis):
            return latent @ model.components_ + model.mean_
        return model.inverse_transform(latent)
    return model.predict(sample)


def configured(config):
    if config.get('blend'):
        from sklearn.ensemble import VotingClassifier, VotingRegressor

        members = [(f'base{i}', configured(spec)) for i, spec in enumerate(config['members'])]
        if config['algorithm'] == 'voting':
            return VotingClassifier(members, voting='soft', n_jobs=1)
        return VotingRegressor(members, n_jobs=1)
    fitted = estimator(config['algorithm'], config.get('params', {}))
    if config.get('interactions'):
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import PolynomialFeatures

        return make_pipeline(PolynomialFeatures(2, interaction_only=True, include_bias=False), fitted)
    return fitted


def fit_classic(config, split_data, report, cv=None, search=None, *, collect=None):
    import sklearn
    import skops
    import skops.io as sio
    from sklearn.exceptions import ConvergenceWarning

    from .balance import resample

    x, y, train, valid, meta = resample(split_data)
    task = meta['task']
    engine = CATALOG[config['algorithm']]['engine']
    model = configured(config)
    started = time.monotonic()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', ConvergenceWarning)
        try:
            model.fit(x[train], None if y is None else y[train])
            sample = x[valid]
            if engine in boosting.FILES:
                predicted = boosting.predict(model, engine, task, sample)
            else:
                predicted = predict_classic(model, sample, reconstruct=task == 'reduction')
            evidence = class_evidence(model, engine, sample) if task == 'classification' else None
            if collect is not None:
                collect.append(evidence[1] if evidence else predicted)
            metrics, extra = scores(
                task,
                sample if y is None else y[valid],
                predicted,
                meta['classes'],
                quantile=config.get('params', {}).get('quantile'),
                validation=report is not None,
                evidence=evidence,
            )
        except (ValueError, FloatingPointError, np.linalg.LinAlgError, OverflowError):
            raise ValueError('无法拟合，请检查常量列、重复样本、目标值和算法参数') from None
        if any(issubclass(w.category, ConvergenceWarning) for w in caught):
            extra['warning'] = '模型未完全收敛或有效簇数不足，请检查数据和参数。'
    if report is None:
        return metrics, extra
    from . import explain

    def predict(rows):
        if engine in boosting.FILES:
            return boosting.predict(model, engine, task, rows)
        return predict_classic(model, rows)

    extra['explanation'] = explain.validation(model, predict, *split_data)
    if config['algorithm'].startswith('tfidf_'):
        meta['vocabulary_size'] = len(model[0].vocabulary_)
    validation = dict(profile(meta), **extra, fit_seconds=time.monotonic() - started)
    if cv:
        validation['cross_validation'] = cv
    if search:
        validation['automl'] = search
    history = [metrics]
    report(history)
    output = io.BytesIO()
    manifest = dict(
        format_version=1,
        config=config,
        meta=meta,
        metrics=history,
        validation=validation,
        sklearn_version=sklearn.__version__,
        skops_version=skops.__version__,
    )
    if engine in boosting.FILES:
        from importlib import import_module

        filename = boosting.FILES[engine]
        serialized = boosting.save(model, engine)
        manifest[engine + '_version'] = import_module(engine).__version__
    else:
        filename = 'model.skops'
        if config['algorithm'] == 'birch':
            # Inference needs the nearest subcluster, not the mutable cyclic CF tree.
            from sklearn.neighbors import KNeighborsClassifier

            model = KNeighborsClassifier(n_neighbors=1, algorithm='brute').fit(
                model.subcluster_centers_, model.subcluster_labels_
            )
        serialized = sio.dumps(model)
    manifest.update(engine=engine, model_file=filename)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr('manifest.json', json.dumps(manifest, allow_nan=False, ensure_ascii=False))
        archive.writestr(filename, serialized)
    if output.tell() > 32 * 1024**2:
        raise ValueError('模型超过 32 MiB，请减少树数量、深度或样本数')
    return output.getvalue(), validation
