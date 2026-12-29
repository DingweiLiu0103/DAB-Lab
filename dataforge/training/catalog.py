"""Shared, JSON-safe algorithm definitions. No numerical dependencies in the web service."""

from .architecture import DEFAULTS

TASKS = {
    'classification': '分类',
    'regression': '回归',
    'clustering': '聚类',
    'reduction': '降维',
    'anomaly': '异常检测',
    'detection': '单目标检测',
    'segmentation': '二值图像分割',
    'multitask': '多任务分类',
}
PARAMETERS = {
    'alpha': ('正则强度 α', 1.0, 0.0001, 100),
    'l1_ratio': ('L1 比例', 0.5, 0.01, 1),
    'C': ('惩罚系数 C', 1.0, 0.01, 100),
    'epsilon': ('误差容限 ε', 0.1, 0.001, 10),
    'n_neighbors': ('近邻数量', 5, 1, 50),
    'weights': ('近邻权重', 'uniform', {'uniform': '等权', 'distance': '按距离加权'}),
    'max_depth': ('最大树深', 6, 1, 16),
    'min_samples_leaf': ('叶节点最少样本', 1, 1, 100),
    'n_estimators': ('基学习器数量', 50, 1, 150),
    'learning_rate': ('提升学习率', 0.1, 0.001, 1),
    'max_iter': ('最大迭代次数', 60, 1, 200),
    'max_leaf_nodes': ('最多叶节点', 15, 2, 63),
    'n_clusters': ('聚类数量', 3, 2, 20),
    'n_components': ('降维后维数', 2, 1, 64),
    'mixtures': ('高斯分量数', 3, 2, 20),
    'contamination': ('预期异常比例', 0.05, 0.001, 0.5),
    'nu': ('训练误差上界 ν', 0.05, 0.001, 0.99),
    'width': ('隐藏宽度', 32, 8, 128),
    'depth': ('网络层数', 1, 1, 4),
    'dropout': ('丢弃率', 0.1, 0, 0.8),
    'latent': ('编码维数', 2, 1, 64),
    'heads': ('注意力头数', 4, 1, 8),
    'channels': ('基础通道数', 16, 4, 48),
    'length': ('文本截断长度（字符）', 96, 8, 256),
    'max_features': ('最多保留的词项数', 4096, 128, 16384),
    'tree_depth': ('单棵树最大深度', 5, 1, 10),
    'kernel_length': ('径向基核长度尺度', 1.0, 0.01, 100),
    'sgd_alpha': ('正则强度 α', 0.0001, 0.000001, 0.1),
    'reg_param': ('协方差收缩系数', 0.1, 0.01, 1),
    'gamma': ('核系数 γ', 0.1, 0.0001, 10),
    'quantile': ('目标分位数', 0.5, 0.01, 0.99),
    'eps': ('邻域半径', 0.5, 0.01, 20),
    'min_samples': ('核心点最少邻居数（含自身）', 5, 2, 100),
    'nmf_iter': ('最大迭代次数', 300, 30, 800),
    'bandwidth': ('核带宽', 1.0, 0.05, 10),
    'threshold': ('子簇半径阈值', 0.5, 0.01, 10),
}


def spec(name, category, description, params='', *, task='classification', lr=None, sample=None, engine=None):
    return dict(
        name=name,
        category=category,
        description=description,
        params=params.split(),
        task=task,
        sample=sample or task,
        kind='zip' if sample == 'image' else 'csv',
        engine=engine or ('torch' if lr else 'sklearn'),
        lr=lr,
    )


CATALOG = {
    'logistic': spec('逻辑回归', '线性模型', '用线性分类层建立表格基线，适合先检查特征区分度。', lr=0.01),
    'mlp': spec('多层感知机', '深度学习', '学习表格特征的非线性关系，可拖拽编辑隐藏层和分支。', lr=0.005),
    'cnn': spec(
        '卷积神经网络',
        '计算机视觉',
        '可编辑卷积、池化与全连接层，从图片学习局部特征。',
        lr=0.001,
        sample='image',
    ),
    'box_net': spec(
        '单目标边界框',
        '计算机视觉',
        '在 8×8 灰度图上判断目标是否存在，并预测至多一个边界框。',
        task='detection',
        sample='box8',
        lr=0.003,
    ),
    'mask_net': spec(
        '像素分割网络',
        '计算机视觉',
        '为 8×8 灰度图的每个像素预测前景概率。',
        task='segmentation',
        sample='mask8',
        lr=0.003,
    ),
    'dual_net': spec(
        '退款与延迟双任务网络',
        '多任务学习',
        '共用特征层，同时预测订单退款和延迟概率。',
        task='multitask',
        sample='dual',
        lr=0.005,
    ),
    'graph_conv': spec(
        '图卷积分类',
        '图神经网络',
        '对 8 个节点的无向图做消息传递和全局池化，每张图预测一个类别。',
        'width dropout',
        lr=0.005,
        sample='graph',
    ),
    'tfidf_nb': spec(
        'TF-IDF + 多项式贝叶斯',
        '文本分类',
        '按单字、相邻字符组合和词频权重建立短文本基线。',
        'max_features alpha',
        sample='text',
    ),
    'tfidf_complement': spec(
        'TF-IDF · 补集朴素贝叶斯',
        '文本分类',
        '用其他类别的字符统计估计权重，适合类别分布不均衡的文本。',
        'max_features alpha',
        sample='text',
    ),
    'tfidf_svm': spec(
        'TF-IDF + 线性 SVM',
        '文本分类',
        '用字符一元组和二元组的稀疏向量训练线性分类器。',
        'max_features C',
        sample='text',
    ),
    'tfidf_logistic': spec(
        'TF-IDF + 逻辑回归',
        '文本分类',
        '根据字符权重学习类别的线性决策边界。',
        'max_features C',
        sample='text',
    ),
    'text_cnn': spec(
        'TextCNN',
        '文本分类',
        '用多种卷积窗口学习连续字符的局部模式。',
        'length width dropout',
        lr=0.003,
        sample='text',
    ),
    'text_gru': spec(
        '双向 GRU',
        '文本分类',
        '从两个方向读取有效字符，融合上下文后分类。',
        'length width depth dropout',
        lr=0.003,
        sample='text',
    ),
    'text_transformer': spec(
        '文本 Transformer',
        '文本分类',
        '从头训练小型字符编码器，注意力计算忽略填充位置。',
        'length width depth heads dropout',
        lr=0.001,
        sample='text',
    ),
    'gaussian_nb': spec('高斯朴素贝叶斯', '概率模型', '按类别估计每列的高斯分布，适合快速建立小样本基线。'),
    'lda': spec('线性判别分析 LDA', '判别分析', '通过收缩协方差估计学习类别之间的线性边界。'),
    'ridge_classifier': spec(
        '岭分类器', '线性模型', '对线性模型施加 L2 正则，降低相关特征带来的波动。', 'alpha'
    ),
    'linear_svc': spec('线性支持向量机', '支持向量机', '寻找最大间隔的线性分类面，适合较多数值特征。', 'C'),
    'svc': spec('核支持向量机 SVC', '支持向量机', '使用径向基核学习弯曲的分类边界，适合中小数据集。', 'C'),
    'knn': spec(
        'K 近邻分类',
        '近邻方法',
        '按标准化后的欧氏距离，让邻近样本投票。模型保留训练特征。',
        'n_neighbors weights',
    ),
    'decision_tree': spec(
        '决策树分类', '树模型', '利用逐层阈值分裂学习规则，用树深控制复杂度。', 'max_depth min_samples_leaf'
    ),
    'random_forest': spec(
        '随机森林分类', '集成学习', '多棵随机抽样的树共同预测，对非线性关系较稳健。', 'n_estimators max_depth'
    ),
    'extra_trees': spec(
        '极端随机树分类', '集成学习', '随机选择特征和分裂阈值，降低树之间的相关性。', 'n_estimators max_depth'
    ),
    'adaboost': spec(
        'AdaBoost 分类',
        '集成学习',
        '逐轮关注先前分类错误的样本，组合浅层决策树。',
        'n_estimators learning_rate',
    ),
    'hist_gradient': spec(
        '直方图梯度提升分类',
        '集成学习',
        '将特征分箱并依次拟合损失梯度，适合较大的表格。',
        'max_iter max_leaf_nodes learning_rate',
    ),
    'linear_regression': spec(
        '线性回归', '线性模型', '用最小二乘法预测连续数值，作为回归基线。', task='regression'
    ),
    'ridge': spec(
        '岭回归', '线性模型', '通过 L2 正则限制回归系数，适合相关特征。', 'alpha', task='regression'
    ),
    'lasso': spec(
        'Lasso 回归', '线性模型', '用 L1 正则将部分系数压到零，适合稀疏关系。', 'alpha', task='regression'
    ),
    'elastic_net': spec(
        '弹性网络回归',
        '线性模型',
        '在 L1 稀疏性和 L2 稳定性之间调整权重。',
        'alpha l1_ratio',
        task='regression',
    ),
    'svr': spec(
        '支持向量回归 SVR',
        '支持向量机',
        '用径向基核预测连续值，忽略容限内的小误差。',
        'C epsilon',
        task='regression',
    ),
    'knn_reg': spec(
        'K 近邻回归',
        '近邻方法',
        '根据相似样本的目标值预测，模型保留训练特征。',
        'n_neighbors weights',
        task='regression',
    ),
    'tree_reg': spec(
        '决策树回归',
        '树模型',
        '按特征阈值把样本划分到不同的预测区间。',
        'max_depth min_samples_leaf',
        task='regression',
    ),
    'forest_reg': spec(
        '随机森林回归',
        '集成学习',
        '取多棵随机树的平均预测值，拟合非线性关系。',
        'n_estimators max_depth',
        task='regression',
    ),
    'extra_reg': spec(
        '极端随机树回归',
        '集成学习',
        '使用多棵随机阈值树平均预测连续数值。',
        'n_estimators max_depth',
        task='regression',
    ),
    'hist_reg': spec(
        '直方图梯度提升回归',
        '集成学习',
        '用后续树修正当前预测误差，适合大样本表格。',
        'max_iter max_leaf_nodes learning_rate',
        task='regression',
    ),
    'kmeans': spec(
        'K-Means', '聚类', '以到簇中心的平方距离为目标，寻找紧凑的样本群。', 'n_clusters', task='clustering'
    ),
    'mini_kmeans': spec(
        'MiniBatch K-Means',
        '聚类',
        '小批量更新簇中心，降低大表聚类的单步成本。',
        'n_clusters',
        task='clustering',
    ),
    'gmm': spec(
        '高斯混合模型 GMM',
        '概率模型',
        '用对角协方差高斯分量估计样本所属群体。',
        'mixtures',
        task='clustering',
    ),
    'pca': spec(
        '主成分分析 PCA',
        '线性模型',
        '提取主要变化方向，用留出样本的重构误差评价降维。',
        'n_components',
        task='reduction',
    ),
    'isolation_forest': spec(
        '孤立森林',
        '异常检测',
        '用随机分割隔离稀有样本，输出验证集的异常比例。',
        'n_estimators contamination',
        task='anomaly',
    ),
    'lof': spec(
        '局部离群因子 LOF',
        '异常检测',
        '按邻域密度检测新样本中的离群点，模型保留训练特征。',
        'n_neighbors contamination',
        task='anomaly',
    ),
    'one_class_svm': spec(
        '单类支持向量机', '异常检测', '用径向基核拟合正常样本的边界，适合中小数据集。', 'nu', task='anomaly'
    ),
    'bayesian_ridge': spec(
        '贝叶斯岭回归',
        '贝叶斯方法',
        '从数据估计权重和噪声的精度，适合相关特征较多的表格。',
        task='regression',
    ),
    'huber': spec(
        'Huber 稳健回归',
        '稳健回归',
        '对较大残差施加线性惩罚，降低离群目标的影响。',
        'alpha',
        task='regression',
    ),
    'adaboost_reg': spec(
        'AdaBoost 回归',
        '集成学习',
        '逐轮增加难预测样本的权重，集成浅树的估计。',
        'n_estimators learning_rate',
        task='regression',
    ),
    'gaussian_process': spec(
        '高斯过程分类',
        '贝叶斯方法',
        '使用固定长度尺度的径向基核学习非线性关系。适用于 800 行以内、最多 10 类的小数据。',
        'kernel_length',
    ),
    'gaussian_process_reg': spec(
        '高斯过程回归',
        '贝叶斯方法',
        '根据样本相似度推断连续目标。限 800 行，训练集内标准化目标。',
        'kernel_length',
        task='regression',
    ),
    'perceptron': spec('感知机', '线性模型', '根据分类错误在线更新线性决策边界。', 'max_iter'),
    'sgd_classifier': spec(
        '随机梯度下降分类 SGD',
        '线性模型',
        '使用对数损失和 L2 正则，逐样本更新线性模型。',
        'sgd_alpha max_iter',
    ),
    'sgd_reg': spec(
        '随机梯度下降回归 SGD',
        '线性模型',
        '使用平方误差和 L2 正则逐步拟合线性函数。',
        'sgd_alpha max_iter',
        task='regression',
    ),
    'qda': spec(
        '二次判别分析 QDA', '概率模型', '分别估计各类别的协方差矩阵，学习二次决策边界。', 'reg_param'
    ),
    'nearest_centroid': spec('最近质心分类', '邻近方法', '用各类特征均值作为原型，按欧氏距离预测类别。'),
    'kernel_ridge': spec(
        '核岭回归',
        '核方法',
        '在径向基核空间中拟合带正则的非线性回归。限 2,000 行。',
        'alpha gamma',
        task='regression',
    ),
    'gbdt': spec(
        '梯度提升分类树 GBDT',
        '梯度提升',
        '逐步拟合分类损失的负梯度，使用精确分裂点。',
        'n_estimators learning_rate tree_depth',
    ),
    'gbdt_reg': spec(
        '梯度提升回归树 GBDT',
        '梯度提升',
        '用一系列回归树拟合前一阶段的残差。',
        'n_estimators learning_rate tree_depth',
        task='regression',
    ),
    'quantile_reg': spec(
        '分位数回归树',
        '梯度提升',
        '估算指定条件分位数。多个分位数需分别训练，报告分位数损失。',
        'quantile n_estimators learning_rate tree_depth',
        task='regression',
    ),
    'dbscan': spec(
        '密度聚类 DBSCAN',
        '聚类',
        '仅在训练集寻找密度连通的簇。新样本归入半径内最近的核心点所属簇，找不到时标为噪声。限 3,000 行。',
        'eps min_samples',
        task='clustering',
    ),
    'birch': spec(
        '层次聚类 BIRCH',
        '聚类',
        '先构建聚类特征树，再将子簇合并到指定数量。限 3,000 行。',
        'n_clusters threshold',
        task='clustering',
    ),
    'ica': spec(
        '独立成分分析 FastICA',
        '信号分解',
        '寻找统计上近似独立的信号成分。训练特征需有足够的秩。',
        'n_components',
        task='reduction',
    ),
    'svd': spec(
        '截断奇异值分解 SVD',
        '线性模型',
        '通过随机化截断奇异值分解获得低秩特征表示。',
        'n_components',
        task='reduction',
    ),
    'kernel_pca': spec(
        '核主成分分析 Kernel PCA',
        '核方法',
        '用径向基核获得非线性表示，用岭回归学习逆变换。限 2,000 行。',
        'n_components gamma alpha',
        task='reduction',
    ),
    'bayesian_gmm': spec(
        '贝叶斯高斯混合',
        '概率模型',
        '在给定数量上限内估计各分量的权重，使用对角协方差。',
        'mixtures max_iter',
        task='clustering',
    ),
    'mean_shift': spec(
        '均值漂移 Mean Shift',
        '密度聚类',
        '根据标准化空间中的带宽寻找密度峰，自动确定簇数。限 1,500 行。',
        'bandwidth max_iter',
        task='clustering',
    ),
    'factor_analysis': spec(
        '因子分析',
        '概率模型',
        '用少数潜在因子解释观测变量的共同变化，保留各特征的独立噪声。',
        'n_components',
        task='reduction',
    ),
    'nmf': spec(
        '非负矩阵分解 NMF',
        '矩阵分解',
        '按训练范围缩放到非负区间并裁剪越界输入，重构误差仍按标准化特征计算。',
        'n_components nmf_iter',
        task='reduction',
    ),
    'elliptic_envelope': spec(
        '稳健协方差椭圆包络',
        '异常检测',
        '在近似高斯的满秩数据上用稳健马氏距离识别离群点，限 32 个特征和 5,000 行。',
        'contamination',
        task='anomaly',
    ),
    'sgd_one_class': spec(
        '随机特征单类 SVM',
        '异常检测',
        '用随机傅里叶特征近似径向基核，以随机梯度学习正常样本的边界。',
        'nu gamma',
        task='anomaly',
    ),
    'mlp_reg': spec(
        '多层感知机回归',
        '深度学习',
        '通过全连接网络拟合连续值，目标按训练集标准化。',
        'width depth dropout',
        task='regression',
        lr=0.003,
    ),
    'autoencoder': spec(
        '自编码器',
        '深度学习',
        '用非线性编码器压缩特征，并从低维表示重构输入。',
        'width latent',
        task='reduction',
        lr=0.003,
    ),
    'resnet': spec(
        '残差网络 ResNet',
        '计算机视觉',
        '残差块通过跳连保留输入信息，适合更深的图像网络。',
        'channels depth',
        sample='image',
        lr=0.001,
    ),
    'separable': spec(
        '深度可分离卷积',
        '计算机视觉',
        '先逐通道卷积再混合通道，减少图像模型参数。',
        'channels',
        sample='image',
        lr=0.002,
    ),
    'vit': spec(
        '视觉 Transformer',
        '计算机视觉',
        '将图片切成 16 个图块，用自注意力融合全图信息。',
        'width depth heads dropout',
        sample='image',
        lr=0.001,
    ),
}

for base, title, description in (
    ('bagging', '装袋集成 Bagging', '有放回抽样训练多棵决策树，汇总预测以减少方差。'),
    ('voting', '投票集成 Voting', '组合线性模型和随机森林。分类平均类别概率，回归平均预测值。'),
    ('stacking', '堆叠集成 Stacking', '用线性模型与随机森林的三折折外预测训练第二层模型，耗时更长。'),
):
    for suffix, task, label in (('', 'classification', '分类'), ('_reg', 'regression', '回归')):
        CATALOG[base + suffix] = spec(
            title + ' ' + label, '集成学习', description, 'n_estimators max_depth', task=task
        )

for base, title, description in (
    ('xgboost', 'XGBoost', '按梯度与二阶信息生长正则化提升树。'),
    ('lightgbm', 'LightGBM', '使用直方图和按叶生长的树学习非线性关系。'),
    ('catboost', 'CatBoost', '使用对称提升树进行拟合，当前输入为数值特征。'),
):
    for suffix, task, label in (('', 'classification', '分类'), ('_reg', 'regression', '回归')):
        CATALOG[base + suffix] = spec(
            title + ' ' + label,
            '梯度提升',
            description,
            'n_estimators learning_rate tree_depth',
            task=task,
            engine=base,
        )

for base, title, description in (
    ('rnn', 'RNN', '按顺序更新隐藏状态，作为短序列基线。'),
    ('lstm', 'LSTM', '用记忆单元和门控保留较长时间的依赖。'),
    ('bilstm', 'BiLSTM', '对已完整观测的输入窗口进行双向编码，不能使用目标时刻之后的观测。'),
    ('tcn', '时序卷积 TCN', '使用因果扩张卷积与残差连接，从窗口末端读取表示。'),
    ('gru', 'GRU', '用更新门和重置门建模时序，参数少于同宽的 LSTM。'),
    ('conv1d', '一维卷积', '沿时间轴提取短期波形特征。'),
    ('transformer', 'Transformer', '加入位置向量，通过多头自注意力建模远距离关系。'),
):
    for suffix, task, label in (('', 'classification', '分类'), ('_reg', 'regression', '回归')):
        CATALOG[base + suffix] = spec(
            title + ' 序列' + label,
            '序列模型',
            description,
            'width depth dropout' + (' heads' if base == 'transformer' else ''),
            task=task,
            sample='sequence' + suffix,
            lr=0.003,
        )


for base, title, description in (
    ('wide_deep', 'Wide & Deep', '将特征的线性项与多层网络学习的非线性项相加。'),
    ('tab_resnet', '表格残差网络', '用预归一化残差块建模表格特征，保留层间的直接路径。'),
    ('ft_transformer', '特征 Transformer', '为每列分别学习向量表示，使用自注意力捕捉跨列关系。'),
):
    for suffix, task, label in (('', 'classification', '分类'), ('_reg', 'regression', '回归')):
        CATALOG[base + suffix] = spec(
            title + ' · ' + label,
            '表格深度学习',
            description,
            'width depth dropout' + (' heads' if base == 'ft_transformer' else ''),
            task=task,
            lr=0.002,
        )


def parameters(algorithm, supplied):
    spec = CATALOG[algorithm]
    if not isinstance(supplied, dict) or set(supplied) - set(spec['params']):
        raise ValueError('算法参数不匹配')
    values = {}
    for key in spec['params']:
        label, default, *bounds = PARAMETERS[key]
        value = supplied.get(key, default)
        if isinstance(default, str):
            if not isinstance(value, str) or value not in bounds[0]:
                raise ValueError(f'{label}选项无效')
        else:
            types = (int,) if isinstance(default, int) else (int, float)
            if type(value) not in types or not bounds[0] <= value <= bounds[1]:
                raise ValueError(
                    f'{label}应为 {bounds[0]}–{bounds[1]}' + (' 的整数' if types == (int,) else '')
                )
        values[key] = value
    if 'heads' in values and values['width'] % values['heads']:
        raise ValueError('隐藏宽度须能被注意力头数整除')
    return values


def partition(algorithm, value):
    """Keep split randomness independent of estimator initialization."""
    if not isinstance(value, dict) or set(value) - {'method', 'percent', 'seed', 'folds'}:
        raise ValueError('验证集划分参数无效')
    method = value.get('method', 'random')
    percent = value.get('percent', 20)
    if type(percent) is not int or not 10 <= percent <= 40:
        raise ValueError('验证集比例应为 10–40 的整数百分比')
    folds = value.get('folds', 0)
    spec = CATALOG[algorithm]
    if type(folds) is not int or folds not in (0, 3, 5):
        raise ValueError('交叉验证请选择 3 折或 5 折')
    if folds and (method != 'random' or spec['task'] not in ('classification', 'regression')):
        raise ValueError('交叉验证仅适用于随机划分的分类或回归任务')
    if method == 'tail':
        if (
            spec['task'] not in ('classification', 'regression')
            or spec['kind'] != 'csv'
            or spec['sample'] == 'text'
        ):
            raise ValueError('按行顺序留出仅适用于数值分类或回归表格')
        if 'seed' in value:
            raise ValueError('按行顺序留出不使用随机种子')
        return dict(method=method, percent=percent)
    if method != 'random':
        raise ValueError('不支持的验证集划分方式')
    seed = value.get('seed', 42)
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('划分种子应为 0–2147483647 的整数')
    policy = dict(method=method, percent=percent, seed=seed)
    if folds:
        policy['folds'] = folds
    return policy


def public_catalog():
    from .automl import public_options

    fields = {}
    for key, (label, default, *bounds) in PARAMETERS.items():
        field = dict(label=label, default=default)
        if isinstance(default, str):
            field['options'] = bounds[0]
        else:
            field.update(min=bounds[0], max=bounds[1], integer=isinstance(default, int))
        fields[key] = field
    return dict(
        tasks=TASKS,
        automl=public_options(),
        algorithms={k: dict(v, editable=k in DEFAULTS) for k, v in CATALOG.items()},
        parameters=fields,
    )
