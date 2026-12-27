# DAB Lab 待办清单

[项目首页](README.md) · [Linux 部署与 GPU 自检](docs/training.md) · [回归检查](docs/development.md#回归检查)

共 32 项，已完成 29 项，剩余 3 项。原评测清单从 `80ae30a` 开始，保留 #01–#16，统一工作台与训练平台从 #17 开始编号。

| 范围 | 已完成 | 待办 | 建议先做 |
| --- | --- | --- | --- |
| 统一工作台与训练 | 14 | 2 | #21 验证真实 GPU 训练，#22 验证 Linux 服务器的 HTTPS 访问 |
| 评测与通用运维 | 15 | 1 | #13 在拉取请求上执行基础回归 |

「待验证」表示已有实现，尚缺对应环境的验收记录。「代码审阅」标明从实现发现的风险。「建议」供排期选择。完成后勾选，并附上对应的回归测试或验证记录。

## P1 · 服务器部署验收

- [ ] **21　在 Linux 主机验证 NVIDIA GPU 训练** · 待验证

  按[GPU 部署步骤](docs/training.md#启用-nvidia-gpu)指定一张卡，记录显卡型号、驱动和 PyTorch 版本。用内置图像样例提交 CNN 训练，对照主机进程和「GPU 监控」确认使用了指定设备。检查逐轮指标，下载权重并在 CPU 上加载。另用无 CUDA 的隔离环境验证 [GPU 配置](compose.gpu.yaml)会明确报错，避免静默改用 CPU。

- [ ] **22　验证真实反向代理下的统一登录与权限** · 待验证

  [现有浏览器测试](tests/training_smoke.cjs)使用临时 HTTPS 代理。在受控 Linux 主机按[反向代理示例](docs/training.md#通过-https-访问统一工作台)配置证书和域名，从另一台设备验证登录、文件上传、任务刷新、模型下载及助手流式回复。分别用管理员和两个训练成员核对资源可见性，确认停用账号后旧会话失效，错误来源及外部工具请求被拒绝。使用合成数据和模拟模型。

## P2 · 发布前检查

- [ ] **13　让拉取请求自动执行基础回归** · 建议

  [Windows 工作流](.github/workflows/tests.yml)目前只支持手动触发。先在 PR 上启用依赖检查、单元测试和助手构建产物校验，保留手动完整回归。验证普通代码变更能触发、测试失败可见、全程无需供应商密钥。同步[开发指南](docs/development.md)。

## 已完成 · 统一工作台与训练

- [x] **17　合并登录、首页和导航**

  [统一导航](static/js/platform/shell.js)按权限显示模型开发、模型评测、算力中心和系统管理。旧地址 `/training` 跳转到 `/#training`。[浏览器回归](tests/training_smoke.cjs)检查跨模块切换、训练向导、窄屏和深色模式。

- [x] **18　支持三种分类算法与模型下载**

  [训练进程](dab/training/run.py)支持逻辑回归、多层感知机和卷积神经网络。[训练测试](tests/test_training.py)覆盖内置样例、CSV、图片 ZIP 和权重加载。已在 CPU 上完成三种算法训练，生成逐轮指标与[分类验证报告](docs/screenshots/training-validation.png)。

- [x] **19　区分管理员与训练成员权限**

  [账号管理](dab/web/auth.py)支持添加、停用和启用成员。[权限测试](tests/test_auth.py)覆盖会话撤销、成员无法使用评测连接或管理调度、不同账号互不挤占登录会话。[队列测试](tests/test_training.py)核对数据集和模型文件的访问范围。

- [x] **20　接入训练容器、资源监控与队列调度**

  [训练容器](compose.training.yaml)通过共享训练卷领取任务。[队列](dab/training/queue.py)支持暂停、恢复、移至队首和取消任务。[训练服务](dab/training/worker.py)上报资源读数。已验证 CPU 容器和旧训练记录迁移，GPU 设备验收见 #21。

- [x] **23　训练提交断网后可查回原任务**

  [队列测试](tests/test_training.py)核对并发重复提交、参数和上传内容冲突、账号隔离及删除后的重放。[浏览器回归](tests/training_smoke.cjs)在入队后丢弃响应，刷新页面再查询原任务，验证仅提交一次，并核对不同成员的查询权限。

- [x] **24　成员配额与剩余容量**

  [队列](dab/training/queue.py)在写事务内同时检查个人和工作区上限。[双成员用例](tests/test_model_lab.py)覆盖并发、修改配额、释放容量和可见范围。[资源调度](static/js/platform/compute.js)提供管理员设置。

- [x] **25　训练前检查数据集**

  [CPU 预检](dab/training/checks.py)与训练共用格式及参数校验。预览显示样本分布、划分、重复输入、常量特征、文本截断与类别失衡。覆盖缺列、样本不足、错误 ZIP、图片损坏和未授权访问。

- [x] **26　比较同一数据集上的模型**

  [比较服务](dab/training/comparison.py)核对任务、数据、划分、类别映射和降维维数。指纹缺失或不一致时不计算差值。[浏览器回归](tests/training_smoke.cjs)用同一 CSV 实训 MLP 和逻辑回归，核对逐类 F1、训练与运行时间、互换基线、导出和数据不一致提示。

- [x] **27　扩展小模型训练算法与离线预测**

  [算法中心](dab/training/catalog.py)提供 100 个分类、回归、聚类、降维和异常检测配置，支持纯数值或混合表格、有序窗口、中文文本和图片。保留原 MLP 与 CNN 结构编辑。[训练回归](tests/test_model_lab.py)逐项拟合、下载格式重载、复算指标并执行预测。

- [x] **28　交叉验证与独立测试集评估**

  [数据处理](dab/training/data.py)支持随机或按行留出。随机分类与回归可另做 3 折、5 折交叉验证，逐折拟合预处理，保留最终验证集。独立测试使用[原模型与预处理](dab/training/inference.py)，不覆盖原指标。新模型能识别原始数据、训练分区或验证分区整组重复，部分重叠仍需人工排查。

- [x] **29　分类排序指标与错误分析**

  [分类报告](static/js/platform/jobs.js)显示混淆矩阵、平衡准确率、逐类 ROC AUC 和平均精度 AP。二分类可展开两类曲线。[回归](tests/test_model_lab.py)交叉核对同分处理、测试集缺类和多分类模型重载，包含 LightGBM 原生文件。

- [x] **30　同批训练基线与候选**

  [队列](dab/training/queue.py)支持同一份数据与划分一次入队 2–3 个模型。共用提交回执、整批核对配额，分别取消、保存、下载与比较。[回归](tests/test_model_lab.py)核对并发、删除、断网重查、成员隔离和独立重载。

- [x] **31　数据处理工作台与处理版本**

  支持 CSV、Excel、已保存的表格与合成示例。查看空缺、重复、分布与相关性，配置行筛选、目标、实体分组、派生特征和去重。预览后另存新版本。填补、裁剪、编码、特征筛选、缩放和过采样按训练分区执行。支持在新表上按列名复用方案，导出模型可读取原始或处理后的列。[使用说明](docs/training.md#数据处理工作台) · [处理回归](tests/test_workbench.py)

- [x] **32　AutoML 表格分类与回归**

  覆盖 28 个分类和 28 个回归算法。按可选参数范围和时间预算做网格或随机搜索，用相同的训练集内分折排名，重训最佳配置并在最终留出集上评估。训练进度、排行榜、下载、独立测试和提交回执沿用统一工作台。[使用说明](docs/training.md#automl-自动选模) · [选模回归](tests/test_automl.py) · [浏览器工作流](tests/workbench_smoke.cjs)

## 已完成 · 评测与通用运维

- [x] **01　取消并删除队首实验后继续调度** · P0

  [工作线程](dab/evaluation/engine.py)领取任务时重新读取记录，跳过已取消或已删除的实验。[回归测试](tests/test_budgets.py)在队列读取与领取之间插入取消和删除操作，确认下一项无需重启即可完成，共享预算只扣一次。

- [x] **02　提交时核对模型连接与题集版本** · P1

  [实验表单](static/js/experiments/create.js)和[压测表单](static/js/experiments/benchmark.js)保留用户看到的版本标识，[服务端](dab/evaluation/experiments.py)在筛题前核对将要保存的快照。双标签页验证了修改模型版本或答案后，旧表单不会入队或调用模型。[新发布题集](tests/test_scenarios.py)可直接进入评测。旧接口调用方若未传版本标识，仍按当前保存的记录创建实验。

- [x] **03　区分前一轮截断和最后一次请求失败** · P1

  [报告](dab/reports/analysis_report.py)用最后一次请求的状态判断截断信号是否仍有效，调用统计包含未返回响应的失败请求。[两轮用例](tests/test_budgets.py)中，先返回 `length` 再遇到 HTTP 503，离线报告记录 2 次请求和 1 次接口异常，助手逐题统计为 1 次异常、0 次答错。

- [x] **04　按架构计算完整覆盖的最低调用次数** · P1

  Plan-and-Execute 至少需要规划和执行各一次。[页面](static/js/experiments/create.js)保留原上限并提示再次确认，[助手](dab/agents/evaluation.py)拒绝低于最低额度的申请。[前端](tests/render_frontend.cjs)和[工具测试](tests/test_agents.py)覆盖混合架构、重复和思考开关对比。

- [x] **05　导入和补录时校验评分参数** · P1

  [导入](dab/datasets/databases.py)和[补录](dab/datasets/catalog.py)共用数值、容差与集合校验。[系统测试](tests/test_system.py)覆盖无效参数、可选答案和多题补录失败时整批不保存。

- [x] **06　提交响应丢失后可查回原实验** · P1

  [存储层](dab/storage.py)在同一事务中保存提交回执、预算和实验。删除实验后保留编号和摘要，防止迟到的重复请求重新入队。[并发测试](tests/test_batches.py)覆盖批次和压测。[浏览器测试](tests/browser_smoke.cjs)模拟提交响应与首次查询同时丢失，刷新后通过「查询原提交」找回原实验，全程只提交一次。

- [x] **07　修正助手切页测试的检查时机** · P1

  [助手专项](tests/assistant_live.cjs)等模型页可见后再断言旧订阅关闭、视图释放。保留返回助手后同一轮完整显示 56 段的检查。[浏览器回归](tests/agents_smoke.cjs)连续两次通过，未发现持续残留的订阅。

- [x] **08　增量更新大批量进度**

  [进度统计](dab/evaluation/grading.py)从断点恢复时重建一次，再逐条更新。对 500、1,000、2,000 条合成记录，本地逐条全量计算约 0.0478、0.1929、0.7522 秒，增量约 0.0033、0.0053、0.0116 秒。[测试](tests/test_trial_progress.py)逐步比对 Pass@1、未知费用、取消、预算停止和恢复。时间仅用于本机比较。

- [x] **09　详情轮询与单条轨迹分离**

  [进度接口](dab/reports/trials.py)按已接收条数返回增量，打开单条记录时再加载轨迹。2,000 条合成记录每条含 4,096 字符轨迹，旧双请求读取 4,000 行，返回 8,742,296 字节。新接口首次读取 2,000 行，返回 468,325 字节，无变化时读取 0 行历史结果，返回 339 字节。[浏览器测试](tests/browser_smoke.cjs)核对重复编号、滚动、日志和完整导出。

- [x] **10　继续独立验题**

  [验题](static/js/datasets/verification.js)只暂存状态和版本标识。[回归](tests/scenarios_smoke.cjs)检查 5 题中的 2 题后停止，明确继续只请求剩余 3 题。结果未知单列，连接或草稿变化后进度失效，不恢复人工确认。

- [x] **11　标明外部数据库版本依据**

  [历史对比](dab/reports/history_report.py)分列实例版本和题集版本。缺失时提醒复核，不把题库提交当作实例匹配证据。[测试](tests/test_history_comparison.py)核对版本不一致、未声明和旧记录。

- [x] **12　单列校准和正式请求**

  [并发压测](dab/models/benchmark.py)分别累计校准和正式请求及已知用量，分开展示和导出。校准不计入时延百分位、吞吐与推荐。[测试](tests/test_benchmark.py)含失败、中断、恢复和旧记录。

- [x] **14　补题复测报告分开展示原题和新增题**

  [复测报告](dab/reports/retest.py)按未变题、改题、新增题分组。题号顺移不影响匹配，改动答案、参考 SQL、标签或原始表格时排除出原题分差。[测试](tests/test_retest.py)含部分选题和重复记录，[助手回归](tests/agents_smoke.cjs)核对原调用预算调整及 2 道未变题与 1 道新增题。

- [x] **15　从 OCR 核对页修订标注并创建新版本**

  [本地票据修订](dab/datasets/custom_invoices.py)逐页核对图片并校验修改的答案，按内容另存，不改变旧版和成绩。[测试](tests/test_invoice_import.py)验证多页 PDF、前导零、日期、金额和失败回滚。[浏览器回归](tests/browser_smoke.cjs)验证更改一份标注后仅余两份可用于跨版本提示词对比。

- [x] **16　Docker 三卷备份恢复演练**

  [隔离演练](tests/restore.cjs)将工作区、密钥和训练卷归档后恢复到新的空项目，验证管理员和成员登录、模拟连接、草稿、票据原图、实验成绩、数据集、逐折报告、归属和模型下载摘要。另一个只恢复工作区的副本能读取历史成绩，连接测试明确提示缺少密钥卷。演练创建的项目和卷均已清理。

## 回归基线

### 2026-12-28 · 数据处理工作台和 AutoML

Windows 上运行 304 项 Python 测试，270 项通过，34 项因缺少训练依赖跳过。CPU 训练容器运行 68 项，67 项通过，包含 Windows 跳过的全部测试。唯一跳过的 Excel 解析测试在 Windows 通过。依赖、Ruff、前端脚本语法、Compose 配置和文档链接检查通过。

- **数据处理**　用合成 CSV 和 Excel 验证空缺、去重、日期、筛选、分组、派生特征和处理版本复用。每折单独拟合填补、编码、筛选、缩放和类别平衡。验证原始列与处理后列的预测一致，训练、验证两侧没有共同分组。
- **选模**　[训练回归](tests/test_automl.py)覆盖 28 种表格分类算法与 28 种表格回归算法。更改最终留出样本后，交叉验证成绩与胜出配置保持一致。检查参数范围、预算、候选失败、取消和最终模型重载。
- **端到端**　[浏览器回归](tests/workbench_smoke.cjs)验证自动选模提交响应丢失后刷新并查询原任务，确认全程仅提交一次，另覆盖排行榜下载、复训和独立测试。WSL2 使用已有 CUDA 12.4 依赖镜像，验证 RTX 3060 Laptop GPU 上的分组神经网络回归和 [31 种 PyTorch 配置](tests/gpu_catalog.py)的 CPU 重载。[三卷恢复](tests/restore.cjs)核对处理方案、CSV、排名、交叉验证和权重。评测页、助手、MCP 与 DeepSeek Harness 均使用本地模拟模型。

### 2026-12-27 · 统一训练与评测

Windows 本机使用 Python 3.12.6 和 Node.js 24.19.0。270 项 Python 测试中 252 项通过，18 项因缺少训练依赖跳过。用标准 CPU 训练镜像运行 [队列与训练测试](tests/test_training.py)和[算法回归](tests/test_model_lab.py)，34 项全部通过，包含上述 18 项。依赖、Ruff、助手渲染构建产物、脚本语法和 Compose 配置检查通过。

- **算法与验证**　对全部 100 个任务与算法组合逐项训练、重载、复算指标和预测，覆盖 5 类任务。命令行另外验证了逻辑回归、随机森林、堆叠、CatBoost、LightGBM 和 XGBoost 的模型导出与独立评估。数据全部来自合成样例。
- **#21 本地 GPU**　WSL2 与 Docker Desktop 使用 GPU 0，NVIDIA GeForce RTX 3060 Laptop GPU，驱动 561.09，PyTorch 2.6.0+cu124。临时构建配置预装了经哈希核对的 16 个缓存包。主机与容器的显卡 UUID 一致。[全部 31 个 PyTorch 配置](tests/gpu_catalog.py)均在 CUDA 上训练一轮，有显存分配，模型能在 CPU 上重载和预测。浏览器另外验证 CNN 三轮、下载与监控，隐藏 CUDA 后自检明确拒绝启动。仍需在目标 Linux 主机验证标准 GPU 构建并核对训练进程。
- **#22 本地 HTTPS**　CPU 和 GPU 工作台均通过临时 HTTPS 代理测试，覆盖两名成员的权限、断线后查询、同批训练、重复样本拦截及独立测试。真实域名、另一台设备和目标代理下的流式回复仍待验证。
- **评测与恢复**　浏览器、助手、MCP 与 DeepSeek Harness 使用本机模拟模型。Docker 三卷恢复后核对模型与票据摘要，并用恢复的数据集提交预检。训练服务的健康检查会核对当前容器是否已接管队列，避免把备份中的心跳误认为新进程已就绪。

### 2026-12-22 · 本地 GPU 与训练提交恢复

Windows 上运行 231 项 Python 测试，229 项通过，2 项因缺少训练依赖跳过。另在 CPU 训练容器中运行全部 8 项训练测试，均通过，包含上述 2 项。评测主流程、助手、CPU 和 GPU 工作台浏览器回归均通过。

- **#21 本地验证**　WSL2 与 Docker Desktop 分配 GPU 0，NVIDIA GeForce RTX 3060 Laptop GPU，驱动 561.09，PyTorch 2.6.0+cu124。构建时用临时配置预装了 11 个按 PyPI 哈希核对的 NVIDIA 缓存包。浏览器显示显卡与显存，内置 CNN 完成 3 轮，下载的权重能在 CPU 上加载，隐藏 CUDA 后自检拒绝启动。容器内设备 UUID 与主机一致。WSL 的 `nvidia-smi` 未列出容器训练进程，仍需在目标 Linux 主机核对进程并验证正式构建。
- **#22 本地验证**　临时 HTTPS 代理覆盖管理员、两名成员的提交记录隔离、停用后旧会话失效、错误来源和外部工具请求拒绝。真实域名、跨设备访问和经目标代理的助手流式回复仍待验证。

### 2026-12-22 · 统一工作台 `2c39543`

Windows 本机使用 Python 3.12、Node.js 24 和 Docker Linux 容器。229 项单元测试全部通过，0 跳过。Python 依赖和 Ruff 检查通过。基础版、CPU 训练版、GPU 训练版均通过 Compose 配置校验。

- [训练回归](tests/training_smoke.cjs)通过。使用隔离工作区、本机 HTTPS 代理和真实 PyTorch CPU 训练进程，覆盖数据集复用、队列操作、模型下载、验证报告和账号隔离。
- [评测主流程](tests/browser_smoke.cjs)、[评测助手](tests/agents_smoke.cjs)、[MCP 与 DSH](tests/mcp_smoke.cjs)和[基础 Docker 部署](tests/docker_smoke.cjs)通过。模型调用使用本机模拟接口。
- 未验证真实 NVIDIA GPU、远程 Linux 反向代理、可选官方双库 6 题、外部数据库和真实模型供应商。

### 2026-12-21 · 评测基线

2026-12-21 在 Windows 上使用 Python 3.12、Node.js 24、临时工作区和模拟模型。219 项单元测试全部通过，0 跳过。[浏览器主流程](tests/browser_smoke.cjs)、[助手专项](tests/agents_smoke.cjs)、[MCP 与 DSH 客户端集成](tests/mcp_smoke.cjs)、Python 依赖检查、改动文件的 Ruff 检查和 Compose 配置校验均通过。

未运行 Docker 容器端到端测试、可选官方双库 6 题、外部数据库和真实模型。涉及这些环境的改动按[开发指南](docs/development.md#回归检查)单独验证。模拟成绩仅用于检查流程。
