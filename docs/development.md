# 开发指南

[返回首页](../README.md) · [使用与部署](usage.md) · [题库版本与校验](../official/README.md)

## 本地开发

先按[首页说明](../README.md#本机启动)准备 Python 环境。若已有日常使用的工作台，在另一个 PowerShell 窗口设置隔离目录和端口。下面的设置只影响该窗口。

```powershell
$env:DATAFORGE_DATA_DIR = Join-Path (Get-Location) '.runtime/dev'
python start.py --port 8771
```

新目录会生成独立的管理员初始化码和系统自测题。应用只监听本机。默认启动不会发起模型评测。正在运行的正式工作台会检查磁盘上的评测代码，若需同时改动后端，建议用独立的 Git 工作树开发。

## 代码从哪里开始

- [start.py](../start.py) 选定运行目录，读取 [provision/managed.py](../provision/managed.py) 的准备选项，再加载 Web 应用。路径由 [dataforge/paths.py](../dataforge/paths.py) 统一定义。运行库读写及 Windows 密钥保护位于 [storage.py](../dataforge/storage.py)。
- [Dockerfile](../Dockerfile) 和 [compose.yaml](../compose.yaml) 使用非特权用户、只读根文件系统和两个命名卷。Linux 凭据保护见 [credentials.py](../dataforge/credentials.py)，部署方法见 [Docker 指南](docker.md)。
- [统一工作台](../static/js/platform/)使用原有路由和会话。账号权限由 [auth.py](../dataforge/web/auth.py) 与 [server.py](../dataforge/web/server.py) 校验。[训练队列](../dataforge/training/queue.py)通过第三个命名卷连接 Web 与 [训练进程](../dataforge/training/worker.py)，PyTorch 只安装在训练镜像中。参见[部署和测试](training.md)。
- [评测助手](agents.md)使用 [worker.mjs](../agent-runtime/worker.mjs) 加载官方 DSH 对话循环，模型密钥由 Python 服务管理。[registry.py](../dataforge/agents/registry.py) 统一工具定义，入口见 [transport.py](../dataforge/agents/transport.py)，会话、令牌与人工确认见 [workspace.py](../dataforge/agents/workspace.py)。开发时可参阅 [AGENTS.md](../AGENTS.md)。
- [场景构建](../dataforge/scenarios/)将出题请求投影、表格校验、草稿发布、场景包和 MCP 授权分开。前端在 [scenarios.js](../static/js/datasets/scenarios.js) 与 [scenario-editor.js](../static/js/datasets/scenario-editor.js)。发布后通过现有评测队列、报告与预算机制运行。
- [server.py](../dataforge/web/server.py) 校验来源、会话和请求格式，再调用业务模块。账号初始化、登录与改密在 [auth.py](../dataforge/web/auth.py)。
- 新建批次走 `POST /api/batches` → [experiments.create_batch](../dataforge/evaluation/experiments.py) → [engine.work_loop](../dataforge/evaluation/engine.py)。提交时保存题目、预算、模型和协议快照，工作线程执行试验，[grading.py](../dataforge/evaluation/grading.py) 判分并汇总。
- [connections.py](../dataforge/models/connections.py) 保存和测试模型连接，[providers.py](../dataforge/models/providers.py) 维护供应商和适配参数，[client.py](../dataforge/models/client.py) 发起请求并提取响应与用量。自定义思考等级由 [thinking_levels.py](../dataforge/models/thinking_levels.py) 校验。
- [catalog.py](../dataforge/datasets/catalog.py) 管理数据集接入，[official_dab.py](../dataforge/datasets/official_dab.py) 读取固定题库并调度独立验证进程，[databases.py](../dataforge/datasets/databases.py) 负责只读查询，[invoice.py](../dataforge/datasets/invoice.py) 处理发票样本与字段评分。
- [analysis_report.py](../dataforge/reports/analysis_report.py) 只分析快照，[history_report.py](../dataforge/reports/history_report.py) 按共同题目查找历史成绩。根目录的 `official_dab.py`、`offline_report.py` 和 `verify_report.py` 保留原命令行用法。Python 代码从 `dataforge` 包导入实现。`dab` 只负责兼容旧导入与模块命令。

## 修改前端

界面默认简体中文。新增文案时在 [英文词典](../static/js/i18n/en.js) 补充英文，动态数字可用 `{0}`、`{1}` 等占位。含名称、路径等文本占位符的模板还须登记到 `dabNamedMessages`。用空数组保留所有参数原文，只把需继续翻译的界面片段序号列入数组，序号从 0 开始。

原生对话框使用 `uiConfirm` 或 `uiText`。用户提供的正文、标识和代码用 `translate="no"` 标记，表单选项应显式提供稳定的 `value`。[语言切换脚本](../static/js/i18n/locale.js) 只更新显示内容，浏览器在 `dab.language` 中保存 `zh-CN` 或 `en`。执行 `node tests/language_smoke.cjs` 检查登录、各页面动态提示、下拉选项及分组、模拟评测、分享摘要、跨标签页同步、窄屏和离线报告。

页面入口为 [index.html](../static/index.html) 和 [login.html](../static/login.html)。工作台页面使用原生 JavaScript 和 CSS。内嵌助手单独使用 Node.js 24，运行前执行 `npm.cmd ci --prefix agent-runtime --omit=dev --ignore-scripts --no-audit --no-fund`。缺少运行依赖时，传统评测页和外部 MCP / HTTP 工具仍可使用。

| 修改内容 | 主要文件 |
| --- | --- |
| 导航、品牌、路由、通用控件 | [workspace.js](../static/js/workspace.js)、[shared.js](../static/js/shared.js) |
| 快捷操作、表单暂存与后台进度 | [home.js](../static/js/home.js)、[continuity.js](../static/js/continuity.js)、[tasks.js](../static/js/tasks.js) |
| 使用引导、控件高亮与键盘交互 | [guide.js](../static/js/guide.js)、[tour.js](../static/js/tour.js)、[guide.css](../static/css/guide.css) |
| 实验列表、详情、选题、思考等级、OCR 提示词 | [js/experiments](../static/js/experiments/) |
| 数据集、样本预览和 OCR 错误对照 | [js/datasets](../static/js/datasets/) |
| 评测助手、操作确认与外部连接 | [js/agents](../static/js/agents/) |
| 供应商表单和连接列表 | [models.js](../static/js/models.js) |
| 结果表、历史对比、跑分图、图片导出 | [js/reports](../static/js/reports/) |
| 页面样式与适配 | [css](../static/css/) |

[资源清单](../static/bundles.json) 按顺序定义 `/reports.js`、`/app.js` 和 `/style.css`。服务读取源码后直接拼接，保存后刷新即可。各脚本仍共享浏览器作用域，避免重名。新增文件只登记一次，保持 `js/main.js` 最后执行。样式顺序会影响层叠结果。新增独立资源地址时同步检查 [assets.py](../dataforge/web/assets.py) 的公开名单。

### 更新助手对话组件

仓库包含可直接运行的 [浏览器模块](../static/dsh-chat.js)。Windows 和 Docker 启动时直接使用它。只有修改或检查组件的开发者需要安装 [assistant-ui](../assistant-ui/) 的构建依赖。使用 Node.js 24，在根目录运行以下命令。

```powershell
npm.cmd ci --prefix assistant-ui --ignore-scripts --no-audit --no-fund
npm.cmd run build --prefix assistant-ui
npm.cmd run check --prefix assistant-ui
```

- [构建脚本](../assistant-ui/build.mjs)读取版本锁定的 DSH Web 组件，限制链接和媒体目标，将上游 CSS 模块名映射到 [transcript.css](../static/css/transcript.css)。构建会生成 `static/dsh-chat.js` 和 [许可声明](../static/dsh-LICENSES.txt)，两者一起提交。`check` 在内存中重建并逐字比较。
- [对话挂载](../assistant-ui/src/transcript.jsx)按消息复用渲染节点，正文交给 DSH 的增量 Markdown，按钮和审批卡片由工作台创建。[菜单](../assistant-ui/src/triggers.js)只检索当前工作区可见条目。不要把模型返回值作为 HTML、工具操作或本地文件路径执行。
- [模型流](../dataforge/models/streaming.py)只将公开正文和阶段送给 [助手](../dataforge/agents/harness.py)。[浏览器订阅](../static/js/agents/live.js)用当前登录会话读取 `GET /api/agents/events/{turn_id}`。首帧为快照，后续按版本追加或替换。失联时重新读取状态，页面切换时移除订阅，任何重连都不得重新提交聊天请求。
- 升级依赖时复查上游渲染边界、第三方许可和锁文件。用 `node tests/agents_smoke.cjs` 测试新工作区、中文输入、选择引用、断流、停止、审批和小屏深色模式。再运行 Docker 检查，确认运行镜像带有浏览器模块和许可声明。

浏览器回归脚本会加载 [workflows.cjs](../tests/workflows.cjs)。测试使用临时账号和本地模拟模型，覆盖模板恢复、调用上限确认、断网后检查草稿、版本复制对比和报告阅读位置。不要把真实密钥或业务文件写入 Playwright 截图和测试夹具。

## 评测版本和本地数据

- 新增影响实验结果的 Python 模块时，更新 [engine.PROTOCOL_FILES](../dataforge/evaluation/engine.py)。工作台按文件字节计算指纹。评测代码变化后需重启服务，旧版中断实验只能使用原版继续，或复制配置新建实验。已保存的历史结果仍可查看。
- [official/source](../official/source/) 和 [lock.json](../official/lock.json) 固定上游字节，勿对它们执行批量格式化或换行转换。验证器使用 `-I -S` 单独启动，仅依赖标准库和经校验的官方文件。
- 数据下载、恢复及发票导入脚本在 [provision](../provision/)。请将本机状态放在 `.runtime/`，生成的报告放在 `exports/`。提交前检查暂存区，不要上传密钥、票据、数据库或原始模型对话。

## 回归检查

Windows 下运行，前端检查需要 Node.js。测试使用临时运行库、[合成样本](../tests/fixtures.py) 和模拟模型接口，无需真实票据、连接密钥或完整数据库。

```powershell
python -m unittest tests.test_layout tests.test_frontend -v
python -m unittest tests.test_batches tests.test_providers tests.test_thinking -v
python -m unittest tests.test_official tests.test_invoice -v
$env:DATAFORGE_REQUIRE_DSH = '1'
python -m unittest tests.test_scenarios tests.test_container tests.test_agents tests.test_streaming tests.test_providers -v
python -m unittest discover -s tests -v
```

### 旧工作区归属预检

升级前先从同一批次的私有备份中取出工作区库与训练库。确认已停写、完成 WAL 检查点且没有并发访问，将副本放入隔离目录 `.runtime/rehearsal`。在仓库根目录执行一条命令。只有备份清单明确记录未启用训练时，才选 `--without-training`。

```powershell
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m dataforge.platform.legacy --workspace-db .runtime/rehearsal/state.sqlite --training-db .runtime/rehearsal/jobs.sqlite
# 仅限未启用训练的工作区
& $python -m dataforge.platform.legacy --workspace-db .runtime/rehearsal/state.sqlite --without-training
```

[预检命令](../dataforge/platform/legacy.py)只读打开指定副本。它无法证明两库处于同一恢复点，也不会读取 CSV 正文来重算摘要。管理员须另行核对备份清单、内容完整性、账号变更历史和实际访问范围。不要在运行库上执行，也不要删除 `-wal`、`-shm` 或 `-journal` 来通过检查。

| `$LASTEXITCODE` | 含义与处理 |
| --- | --- |
| 0 | 所选范围未发现归属阻断。保留原有私有范围，预检本身不迁移数据、不授权共享 |
| 1 | 在隔离环境核对 `blocked`。管理员缺失、无效或重名为 `admin_unresolved`，成员记录异常为 `invalid_member`，未知工作区类型为 `unknown_kind`，停用或未匹配的训练归属为 `inactive` 或 `unknown`，海豚引用异常为 `etl_references` |
| 2 | `invalid_arguments` 表示参数有误，见 `--help`。`invalid_snapshot` 表示副本不可用，检查路径、旁文件、批次及表结构，必要时重新制作一致副本 |

`workspace` 汇总原管理员私有的对象、逐题记录、预算与海豚台账，并分别统计成员和停用账号。`training` 按表统计管理员、成员、停用与未知记录，未启用时为 `null`。回执、处理方案和报告各自计数，不能相加当作唯一资产数。

`workspace.etl` 为 `null` 表示没有海豚表，`bindings` 为 `null` 表示旧版台账没有绑定表。[引用检查](../dataforge/platform/legacy_etl.py)按批次统计缺失的快照、训练集、草稿以及训练集归属、类型或摘要不符的次数。无训练库但有训练集引用时记为 `unchecked_dataset`。异常快照键按快照记录单列。不根据发起人、海豚项目号或相同内容推断共享权限。

```powershell
& $python -m unittest tests.test_legacy tests.test_legacy_etl tests.test_legacy_cli -v
```

### 两库升级和回滚

第 1 版[升级工具](../dataforge/platform/migrate.py)只在管理员显式运行命令时修改指定的恢复副本。启动 Web 不会自动升级旧工作区。先冻结写入、训练和外发，核准备份时间点，保留一份独立的原始备份。在隔离目录完成上面的归属预检和账号重置历史核对。两份数据库不能来自不同恢复点。密钥卷必须配套保留，迁移命令无需读取它。

```powershell
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$pair = @('--workspace-db', '.runtime/rehearsal/state.sqlite', '--training-db', '.runtime/rehearsal/jobs.sqlite')
& $python -m dataforge.platform.migrate upgrade @pair
```

仅评测部署把最后两个参数换为 `--without-training`。先前已成对升级的工作区缺失训练卷时，应恢复对应卷。请勿用此参数临时跳过。退出码 0 表示完成，1 表示归属、版本或批次需要人工核对，2 表示参数、文件或 SQLite 操作有误。遇到 `ownership_blocked` 先查看归属预检给出的明细。日志仅需保留版本、批次、阶段和数量。

| 状态 | 处理 |
| --- | --- |
| 无迁移记录 | 按旧权限启动。首次升级时只在工作区建立 `platform_subjects`。管理员映射固定的空 owner，成员按原用户名精确匹配，新增成员在创建账号的事务内分配 ID |
| `preparing` 或 `reverting` | Web 在建库和启动队列前停止。保持两卷停写，核对恢复清单后用原路径重跑原命令。不要反向操作或编辑完成标记 |
| `complete` | 两库的 `platform_migration` 版本、批次和完成状态一致，重复升级不重新分配 ID。先核对账号、权限、历史报告与回执，再启动下游服务 |
| `inactive` | 回滚后停用映射和新增成员触发器，保留批次与旧 ID，旧主键、owner、报告和实验快照仍按旧方式读取。再次升级时为期间新建的成员补齐 ID |

成对升级先写工作区意图，再写训练库，最后将工作区标为完成。第一次提交前记录未迁移训练库的文件摘要，供中断恢复核对。两库均已标记后按批次核对，摘要不能替代备份时间点或逐项数据核验。若卷不匹配、版本未知或恢复证据不足，停止服务，从完整的同批备份重新演练。

如需回退，先确认没有启用项目共享和依赖新权限的数据写入，重新停写并备份，再运行 `& $python -m dataforge.platform.migrate rollback @pair`。这是映射回退，不会撤销业务写入。需要还原旧文件时，按[备份与恢复](docker.md#更新备份和恢复)将原始卷恢复到空环境，核准恢复点与新增写入后再切换。不得用旧版直接读取新项目的共享数据。

`python -m unittest tests.test_migration tests.test_access -v` 覆盖中断、跨批次、无训练卷、重复启动与[访问边界](access.md)。升级改变了评测代码指纹，旧实验可查看和导出。中断实验须在指纹匹配的版本续跑，或复制配置创建新实验。

创建[团队项目](access.md#启用团队项目)后禁止回滚到旧权限模型。命令会在改写任一批次前返回 `shared_projects`。如需还原迁移前的环境，请另建隔离副本，恢复同一时间点的原始备份，保留现有项目库和对应版本。

运行 `python -m unittest tests.test_projects tests.test_audit tests.test_audit_web`，并在训练镜像运行 `tests.test_projects` 核对 CPU 实训。用 `node tests/projects_smoke.cjs` 检查双账号授权、撤权、迟到响应、下载、[审计与告警](audit.md)和深色窄屏。脚本使用临时库、合成 CSV、模拟训练心跳与模拟海豚。GitHub 手动回归也运行该脚本。

在装有训练 CPU 依赖和 Web 依赖的测试环境，将 `DATAFORGE_TEST_PG_BIN` 指向含 `initdb` 与 `pg_ctl` 的 PostgreSQL 工具目录，再执行 `python -m unittest -v tests.test_sources tests.test_selection tests.test_selected_etl tests.test_postgres_snapshot tests.test_order_paths`。使用有权创建临时目录的普通账号，测试只访问随机本机端口的临时库。订单用例逐路检查完整上传、单库、双库和数据库加项目文件，并从 SQLite 备份核对版本和报告。运行 `node tests/order_selection_smoke.cjs` 可在临时项目检查逐表关联诊断、错误定位、修正后的 120 行结果和中英文窄屏。此脚本只使用项目内的合成 CSV，检查预览没有触发调度。调度器与结果文件由测试提供，真实 SeaTunnel 仍需单独验收。

### 本机抽取和转换进程

受控连接检查、单源抽取、表格关联和项目方案预览、发布复算与版本校验通过 [独立解释器](../dataforge/ingestion/isolation.py) 执行，不需要训练容器。每次仅执行固定的声明式操作。数据通过匿名管道交换，单次 JSON 输入和输出各限 32 MiB。子进程不继承工作区、模型、代理和数据库环境变量。只有连接器收到本次核准目标和凭据。转换仅接收固定输入，禁用文件、网络和进程创建操作。此限制适用于内置函数，不提供用户代码运行环境。

单个 Web 服务同时可有两次计算，每个项目一次。一次请求的计算时限为 30 秒，单子进程内存上限 384 MiB。Windows 使用 Job Object，Linux 使用资源上限。转换不允许写临时文件，临时工作目录在结束、超时、失败或取消后清理。操作者可在另一标签页的项目“任务记录”取消本人的计算。计算结束后重新核对权限与版本，取消不触发写入或重试。海豚已提交的批次仍使用原有远端停止流程。

用 `python -m unittest -v tests.test_isolation tests.test_project_recipes tests.test_selection tests.test_sources` 核对限额、权限变化、孤立子进程、超时和清理。真实 PostgreSQL 临时库按上文配置。

## 可视化数据流程

从项目空间进入「流程编辑」。选择固定的项目表版本，点击输入表或中间步骤即可添加下游节点。可重新选择上游，从同一节点分出多路，或在同一个流程使用多张独立输入表。每一条分支都需要命名的输出表。首版支持选列与改名、筛选、去重、算术和日期派生。最多 24 个节点和 4 个不同输入版本，中间表合计最多 24 MiB。

第二版处理器增加按键关联和纵向合并。在画布添加第二个输入，选中左表后增加关联节点，指定第二路输入和两列键。多对一要求右表键唯一，一对多要求左表键唯一。空键或左表有未匹配行时拒绝发布。除了右表键，其他同名列请先改名。纵向合并要求同名同序，先保留左侧全部行，再追加右侧全部行，保留重复行。DuckDB 只在内存中处理键和行号，禁用外部访问与磁盘溢写。两个上游版本同时登记，结果继承严格的字段用途和较早的到期时间。

单步预览只运行当前节点及其上游，显示行数和列变化。预览整个流程后才有发布入口。对话框中的编辑只保留在当前页面。确认发布时按原版本重算并复核权限、用途、质量和配额。任何分支失败都会回滚整批发布。每张输出表保留所需上游步骤和算子版本，可在版本目录复算。继续编辑已发布流程使用当前处理器，旧版本仍用原处理器复算。

需要交给海豚时，将已发布输出的版本编号登记为 `project_csv`，再按[选源流程](etl.md)核对发布模板。预览不产生可引用的版本。用 `python -m unittest tests.test_graphs tests.test_graph_tables tests.test_project_recipes tests.test_asset_controls` 检查多分支、拒绝发布、重放、字段控制和海豚输入。

### 汇总、透视与拆分

分组汇总要求至少一个非空分组键。指标支持十进制求和、最大值、最小值和非空计数。小数最多 18 位整数及 6 位小数，不自动四舍五入。空值不参与汇总，整组为空时计数为 0，其他指标留空。分组按首次出现的顺序输出。

透视还需指定独立的类别列和最多 32 个类别，每行填一个。未声明的类别会阻止发布。逆透视保留其余列，依次输出原列名和值，空单元格也保留一行。结果最多 20,000 行和 128 列。

类型转换可规范为整数、小数或 UTC 时间。时间输入须带时区。拆列使用字面分隔符，提供 2–16 个结果列名，空值拆成同样数量的空列。非空行拆分数量不符时，预览会指出节点和数据行。需要多份结果时从同一节点建立多条分支。预览核对各步行数、缺失数与字段来源，再统一发布。各分支各自保留计算步骤、字段来源和使用限制。

### 时点特征

订单表需要实体键和查询时点，另准备一张固定版本的历史表，包含实体键、业务时间、可用时间和特征值。时间用带时区的 ISO 8601，如 `2026-03-01T08:00:00+08:00`。在流程中添加两张输入表，选中订单表，添加「时点特征」。指定历史表和对应的列，按输出顺序勾选特征。

`asof-v1` 将时刻换算为 UTC，保留业务时间和可用时间都不晚于查询时点的同一实体记录。先取最新业务时间，再取当时可见的最新修订。相同实体的两个时间都相同则拒绝。缺失可留空或报错。无跨行拟合，填补与标准化留给模型在各折训练行内完成。历史数据的可用时间需由数据方确认，已提前混入未来信息的原始值无法自动识别。

预览可核对未匹配行数和特征定义摘要。摘要包含历史表版本、键和时间映射、特征顺序、缺失规则、计算版本与拟合范围。发布后可将输出送入训练。推理时从已发布版本继续编辑，只更换查询表，核对摘要保持一致，再发布新输出。在[项目预测服务](training.md#项目预测服务)读取模型列名后选择时点特征表。批量预测按模型列名取值，表须允许测试和导出，最多 500 行。使用者需核对训练和推理的定义摘要，服务只检查列名、版本与权限。

### 订单流程

训练服务启用后，完整管理员在个人项目进入「订单流程」。准备两个不同的项目表版本，并从训练源版本手工建题、核对及发布表格题集。可以使用[海豚交付的版本](etl.md)。选择该题集、独立测试表、特征、目标、可选实体、CPU 算法和评测连接，填写调用次数上限。评测使用单轮 SQL、一个模型、一次重复。调用次数上限必须覆盖题数，不能保证实际费用。

选择实体列时，训练表和测试表都要填全实体编号。系统会在保存和推进前按列名读取原始文本，去掉首尾空白，保留前导零和大小写。同一买家在同一张表可以有多笔订单，出现在两张表中则会拦截，即使订单特征完全不同。未指定实体列时仍由独立测试检查逐行输入重叠。

保存只固定版本和预算。模型或题集变动时需要新建流程。逐步确认质量检查、创建训练集、创建测试集、训练、独立测试和评测。质量检查有阻断项则停止。模型限岭分类、随机森林分类或岭回归。建集、训练和独立测试在提交前复核当前会话、流程版本、来源可见性、字段用途及模型和题集快照。另一标签页已取消的流程不再提交新任务。若会话失效导致本步回滚，重新登录后只重试失败的步骤。独立测试需及时核对，核对成功会保存报告，未保存的短期结果按训练预览期限清理。发现重叠时流程不代为确认。评测前核对题集、所选字段、模型和上限，分别确认外发和计费后才可提交。实验、提交回执和调用预算写入同一事务。提交前再次核对登录会话、项目权限、来源可见性、字段用途、模型与题集快照及独立测试报告。如果此时会话已失效、关联库改指或报告已撤销，本次写入回滚。

页面不自动推进。已保存流程的某一步提交后若没有收到响应，该流程的旧操作按钮会停用。点击「重新读取流程」查看最新步骤和提交记录，重新读取不会再次执行该步骤。若本地校验在写入实验前明确拒绝了请求，例如模型连接缺少凭据，流程会标明「未提交」并保留训练和独立测试结果。解决问题后须重新确认外发和计费。若需要更换模型或题集，请新建流程。

未核实的请求保持待对账。响应丢失时，在「核对原任务」读取原提交编号的回执。仅本地步骤明确失败后才允许手动重试该步。已提交的评测不会自动重跑。取消后续步骤保留原任务，停止在途任务需到对应任务页处理。当前使用工作台同源会话，不向调度器提供审批接口。

从训练任务页取消 CPU 任务后，在流程中核对会停止后续步骤。独立测试报告若已删除或与训练任务、测试集不符，评测提交前会被拦截。若评测意外中断，先去「实验记录」核对原实验，在该页决定是否继续。返回流程点「核对原任务」只读取同一实验，不会重新提交评测。旧流程显示「评测已停止」时也可核对原记录。

隔离测试可运行 `python -m unittest tests.test_pipelines tests.test_order_paths` 和 `node tests/pipelines_smoke.cjs`。混合来源测试使用临时 PostgreSQL、合成订单文件、模拟调度器和模拟模型。另在独立 CPU 测试环境设置 `DATAFORGE_TEST_PIPELINE_CPU=1` 再运行 `node tests/pipelines_smoke.cjs`，可检查评测中断时窄屏对账和防重复提交。改为 `DATAFORGE_TEST_PIPELINE_CPU=reject` 再运行一次，模拟缺少模型凭据，核对清空授权、只读刷新和未提交记录。使用 `DATAFORGE_TEST_PIPELINE_CPU=expire` 可在写入评测时让临时浏览器会话失效，检查 HTTP 403、清空两项授权，以及实验、预算和回执回滚。设置 `DATAFORGE_TEST_PIPELINE_CPU=train-expire` 可在训练读取数据集后让会话失效，核对重新登录后原有两份数据集仍在，手动重试只创建一个训练任务和一份提交回执。

## 浏览器端到端检查

安装 Chrome，在已激活的 Python 3.12 虚拟环境中执行以下命令。可通过 `PYTHON` 指定解释器，通过 `DATAFORGE_CHROME_CHANNEL` 选择本机的 Chrome 或 Edge 通道。Playwright 仅供开发测试使用。

```powershell
$ui = Join-Path $env:TEMP 'dataforge-ui-test'
npm.cmd install --prefix $ui --no-save --package-lock=false --ignore-scripts playwright@1.62.1
$env:NODE_PATH = Join-Path $ui 'node_modules'
node tests/browser_smoke.cjs
node tests/agents_smoke.cjs
```

脚本使用临时管理员、临时数据库、本机模拟接口和合成票据。浏览器阻止外部网络请求。默认路径不下载官方数据，会检查示例报告、逐题对照、诊断复跑、预算、票据导入、提示词对比、智能体追问、场景校验和发布、双模型报告、分享与压测。设定 `DATAFORGE_TEST_SHOTS` 可将截图存到指定目录。若要额外测试官方双库的 6 道题，将 `DATAFORGE_TEST_FILES` 指向已准备好 `music_brainz_20k` 与 `stockindex` 的官方数据根目录（和 `DATAFORGE_OFFICIAL_DATA_DIR` 的目录层次相同）。只使用实验用数据副本。

[Windows 测试工作流](../.github/workflows/tests.yml) 在拉取请求创建、更新或重新打开时执行基础回归，包括相对目标分支的空白检查、依赖检查、助手构建产物和许可校验、前端清单与单元测试。在 GitHub Actions 手动启动时，空白检查比较所选提交与首个父提交，并额外执行浏览器、助手和 MCP 端到端检查。两种方式都使用临时工作区与本机模拟模型，无需供应商密钥。请勿上传个人运行库和真实模型快照。

### 私有端点发布回归

在临时工作区运行 `python -m unittest tests.test_private_rollout tests.test_endpoint_gate tests.test_recovery` 和 `node tests/private_rollout_smoke.cjs`。测试启动两个本机回环模拟服务，验证报告绑定、影子验证、人工确认、20 次灰度请求、全量切换、失败与手动回滚、断线对账、审批留存和恢复后停用。无需配置外部端点或真实密钥。

### 第一阶段订单回归

Windows 工作流的 `orders` 作业单独安装 CPU 和 PostgreSQL 测试依赖。使用相同的版本和独立测试解释器，在仓库根目录运行 `python -m tests.orders_regression`。运行前把 `DATAFORGE_TEST_PG_BIN` 设为含 `initdb`、`pg_ctl` 和 `postgres` 的本地二进制目录，具体版本与安装命令见[工作流](../.github/workflows/tests.yml)。测试只在回环地址启动一次性集群，使用随机口令，退出时停止并移除。缺少依赖、未发现测试、出现失败或跳过都返回非零。

该作业覆盖 CSV 与 Excel 上传、选源、跨库关联、项目授权、直接保存 PostgreSQL 快照、海豚交付、真实 CPU 训练与模拟模型评测。提交前撤权测试在质量检查写入期间注销临时会话或移除来源，核对未提交的版本和回执随事务回滚。转存训练集、独立测试集和题目草稿时，另在写入成功审计后、提交前注销会话或改指关联库。核对直接表和派生表均不能继续转存，临时题库、划分记录和成功回执都没有保留。恢复授权后用新提交号明确重试，同号再次提交只返回已保存的副本。调度器和远端交付为模拟，不能据此验收生产 Worker 的网络、驱动或隔离配置。

从仓库根目录在一次性 Linux Docker 引擎运行 `sh tests/etl_project/verify.sh`，可实测[两个独立海豚实例与双库交付](../tests/etl_project/README.md)并在新卷验证停机恢复。脚本会构建测试镜像，拒绝非预期的 Worker 挂载，使用随机 Compose 项目名，退出时清理各自的测试卷。只使用合成数据。[Linux 订单交付工作流](../.github/workflows/orders-linux.yml)可手动调用同一脚本，不会随 PR 自动运行。

### 海豚与 SeaTunnel 集成测试

**升级检查。** 升级海豚、SeaTunnel、画布适配脚本或工作台网关时，在支持 Linux 容器的隔离机器上执行下列命令。先运行离线权限与分页测试，再用 Chrome 检查筛选请求乱序、空结果、取消运行。最后一条依次启动两个临时项目，分别验收纯批次模式、原生画布和真实定时，任一步失败即退出。不要复用日常演示项目。

```powershell
python -m unittest tests.test_etl tests.test_dolphin_ui tests.test_auth tests.test_frontend tests.test_layout -v
node tests/browser_smoke.cjs
node tests/etl_smoke.cjs --upgrade
```

两种模式请顺序验证。并行启动多个项目时，Docker 可用内存不足可能触发海豚负载保护，实例会长时间停在「已提交」。如果测试等待快照超时，先检查临时项目的海豚日志是否出现 `BaseServerLoadProtection` 和 `SystemMemoryUsedPercentage`。等临时项目清理后单独复测，避免重复提交同一批次。

核对工作流工具和数据批次在 360、390 像素下同时可达，画布不被工具栏遮挡。验证超时后可重新加载，取消离开保留节点，保存成功解除提醒。绑定金额流程后应显示该流程的空记录，返回全部记录能找到普通订单。进入实例时核对项目、定义版本及节点，返回时仍选中原批次，保留详情展开和键盘焦点。原生接收的新批次需明确点选后才切换详情。

在根目录运行 `python -m unittest tests.test_etl -v`，用本机 HTTP 模拟服务、临时 SQLite 和合成 CSV 验证接入边界。`tests.test_auth` 覆盖管理员、同源和仅训练入口。安装上述 Playwright 测试依赖后运行 `node tests/etl_smoke.cjs`。真实集成测试自行创建并清理独立 Compose 项目，首次构建需要联网下载发行包和镜像。

浏览器检查 Docker 项目名提示、合成 PostgreSQL 订单、确认前不提交、刷新防重、运行中检测连接后继续同步、预览、训练分析、题集草稿、深色窄屏和远端停止。重启海豚和 Web 后复核实例、训练集 SHA-256 与草稿参考 SQL。部署和工作流约束见[接入指南](etl.md)。

启用海豚原生界面时，先执行 `python -m unittest tests.test_dolphin_ui -v`。再运行以下命令。测试增加独立本机端口，验证管理员界面、DAG 连线、保存上线、下线状态的定时计划、两节点执行和回到数据批次。验证绑定和停用，实测 PostgreSQL → 中间文件 → 金额列，重启 Web 核对关页接收和海豚原生手动运行。另设 `$env:DATAFORGE_TEST_SCHEDULE='1'` 时，在浏览器关闭后为一次性项目上线最长 75 秒的计划，检查两次触发、同日防重并下线。测试只清理该临时项目。

```powershell
$env:DATAFORGE_TEST_DOLPHIN = '1'
node tests/etl_smoke.cjs
Remove-Item Env:DATAFORGE_TEST_DOLPHIN
```

### Docker 与 DeepSeek Harness 集成测试

在项目根目录用已安装 Playwright 的测试环境运行 `node tests/docker_smoke.cjs`。需启动 Docker Desktop 或 Docker Engine。脚本随机生成独立 Compose 项目，使用动态本机端口，验证首次登录、示例、密钥保护和工作区持久化。脚本还检查项目和容器命名。重建后通过临时的容器内模拟接口运行 DSH 对话、工具调用、出题与双模型试验。结束时只清理本次测试项目和它创建的卷。

需要[恢复演练](../tests/restore.cjs)时，在临时 PowerShell 窗口设置 `$env:DATAFORGE_TEST_RESTORE='1'` 再执行 `node tests/docker_smoke.cjs`。需要 CPU 训练镜像。脚本停用测试项目后用内存中的 tar 归档恢复到独立空卷，另建一个缺少密钥卷内容的副本。在升级前、重复升级和回滚后分别核对用户、连接、草稿、票据、实验、模型下载、独立测试 40 行明细、原始和锁定阈值成绩、成员权限及提交回执。再次升级后删除训练并重启，验证同号重放被拒且已保存报告仍可读取，最后清理这次创建的测试资源。

在独立 PowerShell 窗口设置 `$env:DATAFORGE_TEST_LINUX_PROXY='1'` 后运行 `node tests/training_smoke.cjs`，可用 [Linux Nginx](../tests/proxy/nginx.conf) 终止 HTTPS，只向宿主机回环端口发布代理，Web 不直接发布。额外检查助手分段回复和模拟模型调用次数。使用临时自签证书，测试浏览器忽略证书信任错误，未修改系统信任设置。此项仍要配合真实域名、受信证书及另一台设备验收。不能与主机 CPU 模式同时使用。

需要在 Docker 离线时补测时，准备好与训练镜像对应的 Python 依赖、Playwright 和 Chrome。在独立 PowerShell 会话中设置 `$env:PYTHON` 指向测试解释器，设置 `$env:DATAFORGE_TEST_HOST_CPU='1'` 和 `$env:DATAFORGE_CHROME_CHANNEL='chrome'` 后运行 `node tests/training_smoke.cjs`。该模式在临时目录启动本机 CPU Worker、HTTPS 回环代理和独立账号，复用下述浏览器流程。它不能验证容器隔离、镜像或异机访问。使用默认 Compose 模式前移除 `DATAFORGE_TEST_HOST_CPU`。

在同一测试环境运行 `node tests/training_smoke.cjs` 检查[统一工作台](training.md)。脚本为临时 Compose 项目创建本机 HTTPS 代理和测试账号，检查共用导航、训练引导、成员隔离与停用、数据集复用、提交断线恢复、暂停调度、验证报告和模型下载。CPU 回归覆盖分类、回归、聚类、降维、异常检测、同批训练、交叉验证、独立测试集、整组重复识别、基线比较、成员配额和预检失败。可设置 `DATAFORGE_TEST_GPU=1` 追加[GPU 训练回归](training.md#运维与边界)，逐项核对 [PyTorch 配置](../tests/gpu_catalog.py)的显存分配和权重在 CPU 上的预测。[工作台回归](../tests/workbench_smoke.cjs)在同一临时项目里验证 CSV 和 Excel 分析、公式拒绝、处理配置复用、版本下载、跨账号拒绝、AutoML 分类和分组回归、参数范围、断线后查询、排行榜 CSV、逐项复训入口与窄屏深色模式。测试结束后移除该项目及测试卷。

Web 进程不安装数值计算依赖。在仓库根目录用训练镜像运行 [训练与重载测试](../tests/test_model_lab.py)，覆盖算法中心的全部配置、独立测试集、CPU 预测、划分指纹和旧版可编辑网络。[数据处理测试](../tests/test_workbench.py)覆盖 CSV、Excel、行筛选、逐折拟合、类别平衡、模型重载和权限。[AutoML 测试](../tests/test_automl.py)覆盖所有表格候选、预算、错误隔离与排名。修改留出行后要求各折成绩与最佳配置保持一致。Excel 读取使用 Web 进程里的 openpyxl，留给主机单测。Windows PowerShell 示例只挂载只读测试代码，容器无网络，不挂工作卷。

```powershell
docker build -f Dockerfile.trainer -t dataforge-trainer-tests:cpu .
docker run --rm --network none --read-only --tmpfs /tmp:mode=1777 --cpus=2 --memory 4g `
    --mount "type=bind,src=$PWD/tests,dst=/opt/dataforge/tests,readonly" `
    --entrypoint python dataforge-trainer-tests:cpu -m unittest tests.test_training tests.test_model_lab tests.test_workbench tests.test_automl -v
```

修改评测统计或轮询时，运行 `python -m tests.test_trial_progress` 测量 500、1,000、2,000 条合成试验的累计统计时间，以及 2,000 条带轨迹记录的读取行数和 JSON 字节数。常规单测逐步核对全量结果和断点恢复，不对本机运行速度设阈值。

以下可选检查使用 Node.js 24，真实 MCP 客户端和 DeepSeek Harness 发布的插件。脚本启动临时工作区，用实际的 Cordis 上下文、原生工具注册表与 DSH MCP 插件调用工作台，并用通用客户端完成发布、对比和撤销测试。模型由本机 HTTP 服务模拟。若只验证通用 MCP SDK，省略 `DATAFORGE_TEST_DSH` 和插件安装即可。

```powershell
$tools = Join-Path $env:TEMP 'dab-mcp-test'
npm.cmd install --prefix $tools --no-save --package-lock=false --ignore-scripts '@modelcontextprotocol/sdk@1.32.3' '@deepseek-ai/dsh-mcp-client@0.3.0-rc.4' '@deepseek-ai/dsh-tool-registry-native@0.3.0-rc.4' '@deepseek-ai/dsh-session-data@0.3.0-rc.4' '@deepseek-ai/dsh-session-projection@0.3.0-rc.4' '@deepseek-ai/dsh-system-prompt@0.3.0-rc.4'
$env:NODE_PATH = Join-Path $tools 'node_modules'
$env:DATAFORGE_TEST_DSH = '1'
node tests/mcp_smoke.cjs
```

### 静态检查

可选的 Python 代码检查使用仓库内的 [ruff.toml](../ruff.toml)，已排除官方文件和本地运行目录。

```powershell
python -m pip install ruff==0.11.12
ruff check .
ruff format --check .
```
