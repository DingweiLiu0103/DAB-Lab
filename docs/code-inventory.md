# DataForge 代码盘点

[待办与优先级](../TODO.md) · [目标架构与迁移方案](platform-architecture.md) · [开发与测试命令](development.md)

**2026-12-28，基于 `main` 的 `48dc510` 与本地改动。** 一体化已有登录、工作台和导航基础。[海豚与 SeaTunnel](etl.md)已支持从同一份校验后的快照进入训练数据集与表格出题。普通文件入口仍需分别提供数据，尚无跨项目的授权目录和两路报告追溯，运维连接也未绑定训练执行节点。

## 盘点范围与依据

按 `git ls-files -co --exclude-standard` 枚举。初盘 685 个文件，补充三份规划文档后 688 个，#111 接入后共 707 个，#112 增加 5 个后共 712 个。#113–#116 增加 3 个模块和 1 份演示配置后共 716 个。读取入口、存储、执行与授权代码，静态解析自有 Python 模块，核对前端清单、运行期注册表、官方锁文件和测试。目录统计包含初始化文件。官方题库、锁文件、生成包和截图按用途核对，不计入自研算法或代码覆盖率。未读取日常工作区的实验库、凭据或原始样本。

| 范围 | 盘点结果 |
| --- | --- |
| 应用后端 | [dataforge](../dataforge/) 有 88 个 Python 文件，其中训练 23、报告 10、数据集 9、场景 8、助手 8、模型 7、ETL 8、评测 5、Web 6、包根 4。加上 5 个根入口、[provision](../provision/) 7 个 Python 文件、[ops](../ops/) 4 个 Python 文件，共 104 个 Python 文件 |
| 浏览器 | [清单](../static/bundles.json)将 52 个应用脚本、9 个报告脚本、31 个样式文件分别拼接。登录、重试、助手生成包与终端另行加载 |
| 辅助运行时 | [agent-runtime](../agent-runtime/) 运行 DSH，[assistant-ui](../assistant-ui/) 构建聊天组件，[ops-ui](../ops-ui/) 提供终端页面和 xterm 依赖，三者各有依赖锁 |
| 测试与基准 | [tests](../tests/) 37 个 Python 文件（33 个 `test_*.py`）和 15 个 CJS 文件。官方目录 370 个文件，`verify_sources()` 按 [lock.json](../official/lock.json) 校验 367 个锁定源文件。外部数据的就绪状态需另查 |
| 部署与资料 | 根目录 27 个文件，含 3 个 Dockerfile、8 个 Compose 配置、启动器和入口。另有[演示环境](../provision/etl-demo/)的独立 Dockerfile、1 个 [Windows 工作流](../.github/workflows/tests.yml)及 41 个 docs 文件 |

**复现注意事项**　盘点开始时有 34 个已跟踪文件被修改，另有 [assessments.py](../dataforge/training/assessments.py)、[assessments.js](../static/js/platform/assessments.js)、[sftp_files.py](../ops/sftp_files.py) 3 个未跟踪文件。下文包含这批工作，尤其是 #33、#34、#55、#56。只检出上述提交无法复现当前工作树。发布前应成套核对调用方、实现、清单、镜像与测试。

## 当前系统怎样运行

| 入口与边界 | 实际行为 | 演进影响 |
| --- | --- | --- |
| [start.py](../start.py) · [paths.py](../dataforge/paths.py) · [managed.py](../provision/managed.py) | 先决定运行目录和准备参数，再导入服务。Windows 原生可只启评测，容器由 [Dockerfile](../Dockerfile) 装好 Web 和 Node.js 24 | 测试和迁移要在导入存储模块前选定目录。只做评测的安装不能强依赖训练卷、GPU、SSH |
| [server.py](../dataforge/web/server.py) · [auth.py](../dataforge/web/auth.py) | `ThreadingHTTPServer` 在同一进程装配账号、训练队列、运维桥、两种授权和评测线程。`Handler` 同时处理来源、角色、请求体、路由和结果投影 | 原生管理员、训练成员、仅训练 HTTPS 入口、完整 HTTPS 入口的权限不同。项目成员能力必须下沉到资源读取和动作执行处，不能只改菜单 |
| [workspace.js](../static/js/workspace.js) · [shell.js](../static/js/platform/shell.js) · [overview.js](../static/js/platform/overview.js) | 统一登录、散列路由与分组导航。`loadWorkspace` 先取 `/api/workspace` 再按需取训练、草稿、成员等。首页合并近期任务 | 已有统一首页。切项目要同时处理请求返回顺序、轮询、草稿键、下载与弹窗，防止沿用上一项目状态 |
| [tasks.js](../static/js/tasks.js) · [continuity.js](../static/js/continuity.js) · [recipes.js](../static/js/experiments/recipes.js) | 浏览器跟踪进度、草稿及断线恢复，按原提交查回任务。出题、安装、助手会话中有短期状态 | 浏览器任务列表不能担当服务端工作流。需要查询域内真实回执，不能靠页面是否仍打开判断完成 |
| [assets.py](../dataforge/web/assets.py) · [main.js](../static/js/main.js) · [guide.js](../static/js/guide.js) | 原生脚本共享作用域，清单顺序生效，`main.js` 收尾。助手组件单独构建，终端资源要鉴权 | 可先沿用页面与组件，按模块拆装配逻辑。保留旧链接、首次引导、深色窄屏、中文输入及文本回退 |
| [tests.yml](../.github/workflows/tests.yml) | 拉取请求运行基础检查，手动触发时再验证浏览器和 MCP | #13 等待真实 PR 验收。#47 负责比较模型报告，两者验收不同 |

### 持久化和身份

在空临时目录初始化实测，工作区库默认有 5 张业务表，启用 ETL 后增加 3 张。训练库有 10 张。它们的授权和生命周期不同。

| 权威来源 | 保存什么 | 读取、删除与重启的含义 |
| --- | --- | --- |
| [state.sqlite](../dataforge/storage.py) | `local_admin`、`training_members`、`objects`、`trials`、`call_budgets`。`objects` 按 `(kind,id)` 存连接、题集、草稿、实验、提交回执等 JSON | 评测对象没有通用项目列。管理员在完整入口能评测，训练成员不会获得题库、连接、实验。账号存库，登录会话在内存。工作区是部署边界 |
| [ETL 批次和快照](../dataforge/etl/ledger.py) | 工作区 `etl_bindings` 保存管理员选择的流程与节点，`etl_runs` 保存工作流版本、实例、批次、尝试及下游引用。`etl_snapshots` 按 SHA-256 保存规范化 CSV | 三表属于工作区管理员。外部令牌留在独立配置中。下游副本删除不会清除来源快照，停用服务后表仍保留 |
| [jobs.sqlite](../dataforge/training/queue.py) | `jobs`、`datasets`、`dataset_plans`、`submissions`、`previews`、`worker`、`member_limits`、`scheduler`、`assessments`、`thresholds`。数据、任务输入和模型二进制随记录保存 | 成员按用户名隔离。列表中空作用域代表管理员全览，但预览、回执、阈值等按精确 owner 查。老记录的空 owner 不能直接解释为团队共享。任务完结清除输入，临时上传不等于长期存档 |
| 工作区文件 | [场景表](../dataforge/scenarios/tables.py)落在 `scenario-data` 的独立 SQLite 文件，另有[自定义票据](../dataforge/datasets/custom_invoices.py)、[固定题库数据](../dataforge/datasets/official_dab.py)和外部实例 | 只备份 `state.sqlite` 无法恢复全部内容。外部实例版本标签与数据文件哈希是不同证据。复制元数据不代表复制文件或继承权限 |
| [密钥](../dataforge/credentials.py)与[容器卷](../compose.yaml) | Windows 的保护入口在 `storage.protect`。Linux 的模型密钥卷独立，训练卷可选。SSH 专用密钥和 known_hosts 只读挂载给运维服务 | 数据、解密能力和运维权限要分别恢复。缺密钥仍应能查看允许的历史结果，不能为重试切换到其他连接 |
| 内存与短期记录 | [Hub](../dataforge/agents/workspace.py) 持有对话及待确认操作，[场景授权](../dataforge/scenarios/bridge.py)与[运维服务](../ops/service.py)另有自己的会话。训练预览持久化但有 600 秒时限 | 恢复备份不得复活审批、外部授权和 SSH 连接。预览过期不能变成新授权，已保存测试报告和旧实验应可独立查看 |

## 按业务链路核对

### 1. 数据接入、处理和数据集构建

| 现有能力与代码 | 已能完成 | 仍缺少 |
| --- | --- | --- |
| [数据库工具](../dataforge/datasets/databases.py) · [题集目录](../dataforge/datasets/catalog.py) | 自测题集 JSON、固定目录导入、SQLite、DuckDB、PostgreSQL 只读 SQL 和 MongoDB 查询。SQL 工具返回至多 200 行并标注截断，外部凭据由服务端环境提供 | 按项目管理连接、探测表结构、执行有界抽取、增量同步和数据质量检查。工具返回行不能直接当全表导入结果 |
| [官方数据](../dataforge/datasets/official_dab.py) · [下载](../provision/fetch.py) · [PostgreSQL](../provision/postgres.py) · [MongoDB](../provision/mongo.py) | 固定源校验、分段下载、受管实例准备、转储恢复和就绪检查 | 这些脚本服务于特定基准。业务连接与 ETL 不应继承恢复实例的权限或触发基准安装 |
| [数据接入与 ETL](../static/js/platform/etl.js) → [海豚客户端](../dataforge/etl/dolphin.py) → [结果校验](../dataforge/etl/results.py) | 受控的单节点与多节点海豚流程、按日防重、停止、重跑、CSV 校验及快照复用。抽取和创建草稿可独立于训练服务 | 仍需跨项目授权、跨时区补数、增量水位、质量规则和目标端审批 |
| [处理工作台](../static/js/platform/workbench.js) → [Queue.workbench](../dataforge/training/queue.py) → [inspect_table](../dataforge/training/workbench.py) | 样例、上传、已有 CSV、Excel 首表。空值、分布、相关性、目标复制提示。提交预检后由训练环境的 CPU 子进程分析，保存前复核源和版本 | 单表分析和处理配方仍依赖在线 trainer。没有可跨项目授权的数据源或多表图 |
| [处理配方](../dataforge/training/recipes.py) · [编码](../dataforge/training/encoding.py) · [分组](../dataforge/training/grouping.py) · [平衡](../dataforge/training/balance.py) | 单表筛行、去重、选列、日期和数值派生，配方与内容指纹分开。填补、裁剪、编码、缩放、筛选特征和过采样由训练分区决定，分组划分减少实体交叉 | 多表 Join/Union、聚合、依赖图和数据质量发布规则。不得将训练期拟合提前到全量数据处理 |
| [场景草稿](../dataforge/scenarios/workshop.py) · [参考 SQL](../dataforge/scenarios/tables.py) · [校验](../dataforge/scenarios/questions.py) · [交换](../dataforge/scenarios/exchange.py) | 文本、真实单表、合成数据，人工或辅助出题。验证版本和参考答案后显式发布，草稿指针与不可变题集在同一事务写入。支持复制、场景包和复测来源 | 与训练数据间缺少受控转换。真实表格的场景包恢复仍需匹配源内容，不能自动继承样例共享和发布确认 |
| [发票导入](../provision/invoice_import.py) · [字段标签](../dataforge/datasets/invoice_labels.py) · [自定义票据](../dataforge/datasets/custom_invoices.py) | 图片或多页 PDF、字段映射、人工修订、新版本、逐字段判分 | 范围限于票据。通用标注任务、多人复核、冲突裁决及跨版本样本身份仍待建 |

**用合成数据复核的兼容性差异**

| 输入或操作 | 训练侧 | 场景侧 | 设计后果 |
| --- | --- | --- | --- |
| 5,001 行双列 CSV | `recipes.read_csv` 接受 | `tables.prepare` 拒绝超过 5,000 行 | 发布前显示不兼容原因。允许新建显式筛选或抽样版本，不隐式截取 |
| 表头 `id,ID` | 按原大小写区分 | 按大小写折叠查重，拒绝 | 保存列映射并预先提示重名 |
| 双列表头，某行仅一格 | 工作台拒绝行宽不符 | 场景补空值后推断列类型 | 记录缺列、空值、标识符前导零等解析策略，复用必须核对解析结果 |
| 容量边界（源码） | 工作台 CSV 上限 16 MiB、20,000 行、129 列。可用特征还有任务约束 | 场景文件 4 MiB、5,000 行、40 列。工作台 **Excel** 也复用这个读取器 | 不给所有模块承诺统一最大值。表格、图片和文本各自验证 |

同一份表可以有原件摘要、转换后的 CSV 摘要、配方版本、场景内容摘要和 SQLite 文件摘要。它们回答不同问题。`recipes.version_hash` 由源摘要与方案计算，不包含处理代码版本。工作台处理 XLSX 时先转 CSV。新增资产目录需要补充原件与解析器版本，不能从既有摘要倒推已清除的文件。

### 2. 模型设计、训练与评估

| 代码路径 | 当前可用 | 下一步需要补足 |
| --- | --- | --- |
| [算法注册表](../dataforge/training/catalog.py) · [结构约束](../dataforge/training/architecture.py) · [编辑器](../static/js/platform/designer.js) · [画布](../static/js/platform/graph.js) | 100 个任务与算法配置，分类 46、回归 35、聚类 7、降维 7、异常 5。`logistic` 无隐藏层，MLP 和 CNN 可配置层、分支与合并。Web 可在没有 PyTorch 的情况下验证结构 | 画布描述受限神经网络。通用 ETL 需要表结构、输入端口、行数变化与字段血缘，不能直接执行网络层图 |
| [队列](../dataforge/training/queue.py) → [worker](../dataforge/training/worker.py) → [run](../dataforge/training/run.py) | 单工作区一份有效租约，按优先级和入队顺序逐个监督训练子进程，另跑 CPU 预检。支持提交回执、同批 2–3 个模型、配额、取消和暂停调度。默认工作区上限为 5 个未结束任务、50 条记录和 20 个数据集 | 5 个未结束任务不表示并行训练 5 个。新进程接管时将原运行中任务标为失败。断点续训、多设备分配、远程工作节点分别需要 #36、#49、#107 |
| [数据划分](../dataforge/training/data.py) · [文本处理](../dataforge/training/text.py) · [AutoML](../dataforge/training/automl.py) · [搜索](../dataforge/training/search.py) | 支持表格、文本、图片和已排列的序列窗口。表格自动选模支持 28 个分类、28 个回归候选，单次至多 32 组配置。网格、随机或[贝叶斯搜索](../dataforge/training/adaptive.py)，训练集内分折排名，支持特征交互与折外融合后重训胜者 | 已有顺序留出和分组，不等于按时间回测。新增早停、特征筛选、融合、阈值搜索时必须写清内折、验证、最终测试各用哪些行 |
| [经典模型](../dataforge/training/classic.py) · [提升树](../dataforge/training/boosting.py) · [神经网络](../dataforge/training/networks.py) → [推理](../dataforge/training/inference.py) | 63 个 sklearn、31 个 PyTorch、6 个提升树引擎配置。已支持工作台产物下载、可信文件离线预测和 CPU 重载。验证已训练模型与新测试文件 | 训练结束后的权重依附任务。缺独立的模型版本、审批、在线端点、受管批量推理与回滚。保留受信本地产物边界，不新增任意模型反序列化入口 |
| [验证比较](../dataforge/training/comparison.py) · [指标](../dataforge/training/metrics.py) | 验证比较检查数据、划分、任务、类别和部分任务特有条件。支持混淆矩阵、ROC AUC、AP、误差、交叉验证。训练完成时可为有连续分数的二分类模型生成验证阈值选项 | 训练/验证比较、独立测试、解释模型是三种不同分析。#35 尚无通用置换重要性和 SHAP 入口 |
| [预检](../dataforge/training/checks.py) → [独立测试](../dataforge/training/assessments.py) → [浏览器比较](../static/js/platform/assessments.js) | 检测整组重复、目标列和逐行重叠。提交后 10 分钟内可主动保存，支持逐样本结果、错例和残差。锁定按任务及账号保存，原始指标留存。报告按保存者归属，成员仅能访问本人保存的报告，管理员可全览。成员 40 份、工作区 200 份，删除任务不连带删除已存报告 | 当前列表在前端按任务、文件、实际目标序列与样本数分组。分位数、聚类噪声、特征表示和降维维数尚未统一复核。#95 负责把可比性判定下沉到服务端，避免直接给出误导性排行 |

### 3. 大模型评测、报告与助手

| 代码路径 | 已有机制 | 复用边界与缺口 |
| --- | --- | --- |
| [模型连接](../dataforge/models/connections.py) · [供应商](../dataforge/models/providers.py) · [调用](../dataforge/models/client.py) · [流处理](../dataforge/models/streaming.py) | 10 个预设条目，含自定义 OpenAI 兼容入口和区域端点。思考参数、流式脱敏、用量和计价分开处理 | 预设条目数不代表已实测的厂商数。缺项目级连接授权、通用提示词版本、私有推理端点能力探测 |
| [实验](../dataforge/evaluation/experiments.py) → [评测执行](../dataforge/evaluation/engine.py) → [判分](../dataforge/evaluation/grading.py) | `create_batch` 固定题集、连接与协议，`save_trials_batch` 一次保存回执、预算和实验。`work_loop` 领取实验，块内并发。支持单次 SQL、ReAct、规划执行、视觉和文本直答，重复试验、思考开关和诊断复跑 | 重启将未取消的运行中实验记为中断。续跑依赖原协议和检查点。模型请求先预留额度，连接中断不能推断请求未计费。编排层不得另起一套自动重试 |
| [范围](../dataforge/datasets/scopes.py) · [固定验证器](../dataforge/datasets/validator_runner.py) · [受限计算](../dataforge/evaluation/python_runtime.py) | 本地目录为双库 2 组 6 题、文件型 5 组 17 题、榜单 12 组 54 题、全库 17 组 104 题，范围重叠。固定验证器在独立进程，工具计算只用受限 Python 子集 | 区分官方题库与评分、自定义执行协议和自测。不能把独立进程或受限计算器当作任意 Notebook、代码题或 ETL 脚本运行环境 |
| [验题](../dataforge/scenarios/verification.py) · [出题](../dataforge/scenarios/agent.py) · [补题](../static/js/agents/supplement.js) · [复测](../dataforge/reports/retest.py) | 草稿版本校验、独立文本验题、表格本地 SQL 判定、发布前人审、错题补题、保持原题和新增题分组 | 已覆盖出题和反馈闭环。开放题评分、盲评、检索证据、通用 Agent 和多轮协议仍待独立设计 |
| [压测](../dataforge/models/benchmark.py) · [逐题读取](../dataforge/reports/trials.py) · [分析](../dataforge/reports/analysis_report.py) · [历史](../dataforge/reports/history_report.py) | 压测分离校准和正式调用，支持首字延迟与吞吐。进度增量读取，轨迹按需获取。分析按快照条件配对，支持重复、区间估计、费用与失败类别 | 压测、准确率、正式评测与诊断复跑用途不同。已有推理测量无需从零实现，服务常态观测和成本归集另建 |
| [离线报告](../dataforge/reports/offline_report.py) · [分享摘要](../dataforge/reports/summary_report.py) · [复核](../dataforge/reports/verify_report.py) · [回归判定](../dataforge/reports/check_report.py) | 根目录保留 CLI 包装入口。`check_report.py` 区分通过、退步、需复核和输入错误，拒绝把分享摘要当作逐题证据 | #47 网页和 CLI 共用[选型规则](selection-rules.json)。#104 [私有端点核对](../dataforge/reports/endpoint_gate.py)只在管理员同源浏览器会话读取当前连接，单独显示两侧匹配结果，不探测或切流 |
| [工具注册表](../dataforge/agents/registry.py) · [授权与确认](../dataforge/agents/workspace.py) · [传输](../dataforge/agents/transport.py) · [场景专用桥](../dataforge/scenarios/bridge.py) | DSH、`/mcp/lab`、`/api/v1/` 共享 15 个注册工具，按目录、题集、实验、报告权限和调用方筛选。`/mcp/scenario` 是另一条草稿授权路径。发布、运行、取消经浏览器一次性人审 | 当前是评测助手。项目授权需覆盖两类授权、编辑范围与确认时刻。仅训练或完整 HTTPS 代理不对外开放这些本机工具入口 |
| [会话](../dataforge/agents/harness.py) · [运行时](../dataforge/agents/runtime.py) · [DSH 子进程](../agent-runtime/worker.mjs) · [对话渲染](../assistant-ui/src/) | Python 侧调模型和工具，Node 子进程受限，接收公开结果。浏览器按版本恢复既有回复，正文与审批分开 | 先扩展只读元数据，写操作另行授权。禁止将终端、任意文件或模型密钥传给助手。换模型、重连及切项目都要处理失效 |

**协议敏感点**　`dab-lab-v3` 的 [PROTOCOL_FILES](../dataforge/evaluation/engine.py) 当前有 40 项，包含 `server.py`、`storage.py`、部分助手、依赖锁和官方锁。即使只重排 Web 路由，也可能改变磁盘指纹，影响中断实验续跑。新功能要先划出影响评测结果的文件集合，保留旧记录和离线复核能力，升级时提示已中断实验的处理方式，绝不补写新指纹冒充原协议。

### 4. 算力、运维和部署

| 入口 | 已验证或可读出的能力 | 边界 |
| --- | --- | --- |
| [训练部署](../compose.training.yaml) · [GPU 叠加配置](../compose.gpu.yaml) · [资源页](../static/js/platform/compute.js) | Web 与 trainer 使用训练卷。trainer 无网络，按心跳报告资源，GPU 配置指定一张卡。调度支持暂停、恢复、优先级和成员配额 | 当前队列没有选择任意远端主机的能力。节点资源租约、GPU 并发和 SSH 管理是三件事 |
| [运维桥](../dataforge/web/operations.py) → [独立服务](../ops/service.py) → [SSH 文件](../ops/files.py) / [SFTP](../ops/sftp_files.py) | 默认关闭。管理员同源会话、再次验密、Unix 套接字、固定目标和主机公钥，按操作校验。支持中文文件、版本冲突、原子替换、ZIP、终端与撤销。仅 SFTP 模式拒绝终端与探针 | 当前连接指向部署时配置的单一目标。目录限制只覆盖文件操作。SFTP 需要隔离根目录并避免外部并发写入。终端受目标系统账号权限约束 |
| [探针](../ops/probe.py) · [操作界面](../static/js/platform/operations.js) · [终端](../ops-ui/terminal.html) | 环境检查、CPU、内存、磁盘、网络、GPU 采样与近期曲线。训练失败可进入诊断，设备可依据 UUID 核对 | 任务链接带入失败上下文，不证明当前 SSH 目标就是运行节点。缺长期留存、跨节点日志与受控变更。真实 NVIDIA 核验保留 #56 |
| [基础 Compose](../compose.yaml) · [运维配置](../compose.ops.yaml) · [恢复演练](../tests/restore.cjs) | 默认本机映射，工作区卷和密钥卷独立。可选训练卷、运维控制套接字卷及外置 SSH 密钥。已演练工作区、密钥和训练三卷恢复及缺密钥情形 | 三卷演练不等于恢复外部数据库、SSH 密钥或未来的对象存储。标准脚本未逐项校验 #34 的报告及阈值。本次临时补测通过，跨版本演练仍需纳入 |

<a id="integration-status"></a>
### 5. 海豚、SeaTunnel 与 LoRA 的接入现状

- **ETL。** [依赖清单](../requirements.txt)已包含 DuckDB 1.4.3 和 psycopg。本地数据处理工作台仍是单表流程。另用内存 DuckDB 将[订单样本](platform-architecture.md#orders)与地区维表关联，120 行的地区、金额和现有配方按值及重复次数核对一致，东区合计 1,000。故意增加一条重复的东区键后得到 160 行。这是对 #40 的独立可行性验证，工作台尚未提供该多表操作。
- **调度与抽取**　[#111](../TODO.md#etl-done) 已通过 [真实组件验收](../tests/etl_smoke.cjs)。DolphinScheduler 3.4.3 调用 SeaTunnel 3.1.0 的 JDBC 和 LocalFile 连接器，读取合成 PostgreSQL 订单。Web 在提交和接收时校验版本，按实例与批次对账。支持[既有集群配置](../compose.etl.yaml)和[隔离演示](../compose.etl-demo.yaml)。[#112](etl.md#studio) 另接入海豚原生界面，支持多节点编排、定时管理和实例查询。[#113–#116](etl.md#delivery) 支持多节点交付、关页后台接收及海豚手动和周期触发。生产集群未验收。
- **大模型微调。** [现有训练镜像](../Dockerfile.trainer)和[算法目录](../dataforge/training/catalog.py)未提供大模型 LoRA 作业或适配器管理。现有模型连接用于调用与评测。[#101](platform-architecture.md#lora) 已有[离线对话分区检查与微型 CPU 演练](../tests/lora_project/README.md)，[独立 LoRA 镜像](../Dockerfile.sft)已在合成 Llama 上完成[训练、登记与逐题对比](sft.md)。[工作台作业审批和逐题对比](sft.md#工作台审批与本机执行)已通过本地 CPU 联调。[适配器归档和统一报告](sft.md#归档与报告中心)已通过合成回归。[本机试用](sft.md#本机试用切换与回退)已通过切换与回退实测，真实授权基座和 GPU 仍待验收。

## 对下一轮开发影响最大的发现

1. **同名对象必须分型。** `datasets` 在两库分别指训练输入和评测题集，`models` 在评测库指连接，训练权重位于 `jobs.artifact`。先定义带项目、类型和版本的引用，再做统一检索。
2. **现有权限不能用一个角色字段替换。** 训练成员、管理员、仅训练入口、工具授权、运维再认证是不同约束。把 `can_evaluate` 直接开放给项目成员会连带影响工作区数据读取。先清点哪些对象没有所有者。
3. **两条队列已有各自的防重和恢复语义。** 训练按 owner 与提交号留回执，评测回执在工作区对象中，预算和试验另存。先统一状态查询，之后再编排提交。
4. **临时数据与长期版本需要主动选择。** 聊天、上传、模型输入、预览和独立测试明细的生命周期不同。做血缘不能默认永久保存每份原件或敏感标签。
5. **分离运维与调度。** 运维服务能诊断一台机器，计算资源池需要独立节点身份、租约、资源预留和任务对账。不能让训练任务经管理员终端下发。

具体改造顺序见[平台架构](platform-architecture.md)和[分阶段待办](../TODO.md)。

## 本次验证与限制

| 检查 | 2026-12-28 实际结果 | 仍需保留的验证 |
| --- | --- | --- |
| [主机测试](development.md#回归检查) | Windows Python 3.12.10，359 项中 317 项通过。32 项需要训练依赖，7 项需要 Linux，3 项需要运维容器依赖 | 按测试名核对下两行互补结果，不重复累加 |
| [训练镜像](../Dockerfile.trainer) | [训练](../tests/test_training.py)、[模型](../tests/test_model_lab.py)、[工作台](../tests/test_workbench.py)、[AutoML](../tests/test_automl.py) 共 70 项，69 项通过。跳过的 Web Excel 测试在主机通过 | 仅 CPU。目标 Linux NVIDIA 训练、进程和采样核对仍须实机 |
| [运维镜像](../Dockerfile.ops) | [运维单测](../tests/test_operations.py) 13/13 通过。三种环境的通过用例并集为 359 项 | 仅模拟与隔离环境，未登录业务服务器 |
| [ETL 单测](../tests/test_etl.py) · [真实批处理](../tests/etl_smoke.cjs) | 33 项批次单测通过，另见[网关与权限回归](../TODO.md#baseline)。隔离海豚与 SeaTunnel 完成 120 行订单抽取、快照校验、训练集复用、草稿建表、停止和重启核对。另测 Windows 目录只读挂载和无训练容器接收 | 多节点与原生定时需显式绑定，原生接收另需 Worker 登记文件 |
| [前端](../tests/browser_smoke.cjs) · [助手](../tests/agents_smoke.cjs) · [MCP](../tests/mcp_smoke.cjs) | 本机模拟服务、DSH 客户端与工具审批通过，聊天产物及许可文件通过 `npm.cmd run check` | 未调用真实供应商，未跑外部官方双库数据，未检查真实域名和跨设备访问 |
| [训练浏览器](../tests/training_smoke.cjs) · [运维浏览器](../tests/operations_smoke.cjs) · [Docker](../tests/docker_smoke.cjs) | 临时 HTTPS、工作台、AutoML、独立测试、默认 SSH、仅 SFTP、服务重建、三卷恢复及缺密钥副本均通过 | 演示容器不证明真实主机的设备归属、吞吐或可靠性 |
| [海豚原生界面](../dataforge/web/dolphin_ui.py) · [权限测试](../tests/test_dolphin_ui.py) | 6 项网关单测通过。Chrome 拖拽两个 SeaTunnel 节点，连线、保存、上线、执行成功，并保存下线状态的定时计划 | 本机隔离容器已试跑短期计划。原生接收需显式开启，跨时区补数待验收 |
| 工程检查 | `pip check`、Ruff 0.11.12 的 lint 和格式检查通过。覆盖基础、训练、运维、外接 ETL 和独立演示的 12 种 Compose 配置校验通过 | 本机 Ruff 0.17.8 另提示 [databases.py](../dataforge/datasets/databases.py) 和 [agents.md](agents.md) 既有排版差异，保留原排版 |

**评测指纹**　接入 ETL 改动了已纳入指纹的 [server.py](../dataforge/web/server.py) 和 [workshop.py](../dataforge/scenarios/workshop.py)。主机与演示 Web 镜像的 40 个协议文件摘要一致。判分规则保持原样。升级前请结束正在执行的实验，旧版中断实验需要在匹配的代码版本上恢复。

**#34 恢复补测**　在 [Docker 测试](../tests/docker_smoke.cjs)和[恢复脚本](../tests/restore.cjs)的临时副本里，给成员的逻辑回归任务附提交编号，在验证集锁定阈值，用另一批 40 行合成样本做独立测试并保存报告。停写后将三个卷恢复到空项目，复核报告原始指标、阈值、调整后指标和逐样本结果，全部与恢复前相同。管理员和原成员可读，另一成员不可见。按原号重放只返回原训练。删除训练后再重放被拒，已存报告仍可读。该演练验证了同版本恢复，标准脚本及产品代码未改，#65 还需覆盖跨版本升级和回退。

另用[订单样本](platform-architecture.md#orders)分别调用现有训练和场景组件，验证首个跨域里程碑的输入可行。组件分别通过不等于平台已实现资产引用、项目授权或跨域提交。
