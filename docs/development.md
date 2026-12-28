# 开发指南

[返回首页](../README.md) · [使用与部署](usage.md) · [题库版本与校验](../official/README.md)

## 本地开发

先按[首页说明](../README.md#本机启动)准备 Python 环境。若已有日常使用的工作台，在另一个 PowerShell 窗口设置隔离目录和端口。下面的设置只影响该窗口。

```powershell
$env:DAB_DATA_DIR = Join-Path (Get-Location) '.runtime/dev'
python start.py --port 8771
```

新目录会生成独立的管理员初始化码和系统自测题。应用只监听本机。默认启动不会发起模型评测。正在运行的正式工作台会检查磁盘上的评测代码，若需同时改动后端，建议用独立的 Git 工作树开发。

## 代码从哪里开始

- [start.py](../start.py) 选定运行目录，读取 [provision/managed.py](../provision/managed.py) 的准备选项，再加载 Web 应用。路径由 [dab/paths.py](../dab/paths.py) 统一定义。运行库读写及 Windows 密钥保护位于 [storage.py](../dab/storage.py)。
- [Dockerfile](../Dockerfile) 和 [compose.yaml](../compose.yaml) 使用非特权用户、只读根文件系统和两个命名卷。Linux 凭据保护见 [credentials.py](../dab/credentials.py)，部署方法见 [Docker 指南](docker.md)。
- [统一工作台](../static/js/platform/)使用原有路由和会话。账号权限由 [auth.py](../dab/web/auth.py) 与 [server.py](../dab/web/server.py) 校验。[训练队列](../dab/training/queue.py)通过第三个命名卷连接 Web 与 [训练进程](../dab/training/worker.py)，PyTorch 只安装在训练镜像中。参见[部署和测试](training.md)。
- [评测助手](agents.md)使用 [worker.mjs](../agent-runtime/worker.mjs) 加载官方 DSH 对话循环，模型密钥由 Python 服务管理。[registry.py](../dab/agents/registry.py) 统一工具定义，入口见 [transport.py](../dab/agents/transport.py)，会话、令牌与人工确认见 [workspace.py](../dab/agents/workspace.py)。开发时可参阅 [AGENTS.md](../AGENTS.md)。
- [场景构建](../dab/scenarios/)将出题请求投影、表格校验、草稿发布、场景包和 MCP 授权分开。前端在 [scenarios.js](../static/js/datasets/scenarios.js) 与 [scenario-editor.js](../static/js/datasets/scenario-editor.js)。发布后通过现有评测队列、报告与预算机制运行。
- [server.py](../dab/web/server.py) 校验来源、会话和请求格式，再调用业务模块。账号初始化、登录与改密在 [auth.py](../dab/web/auth.py)。
- 新建批次走 `POST /api/batches` → [experiments.create_batch](../dab/evaluation/experiments.py) → [engine.work_loop](../dab/evaluation/engine.py)。提交时保存题目、预算、模型和协议快照，工作线程执行试验，[grading.py](../dab/evaluation/grading.py) 判分并汇总。
- [connections.py](../dab/models/connections.py) 保存和测试模型连接，[providers.py](../dab/models/providers.py) 维护供应商和适配参数，[client.py](../dab/models/client.py) 发起请求并提取响应与用量。自定义思考等级由 [thinking_levels.py](../dab/models/thinking_levels.py) 校验。
- [catalog.py](../dab/datasets/catalog.py) 管理数据集接入，[official_dab.py](../dab/datasets/official_dab.py) 读取固定题库并调度独立验证进程，[databases.py](../dab/datasets/databases.py) 负责只读查询，[invoice.py](../dab/datasets/invoice.py) 处理发票样本与字段评分。
- [analysis_report.py](../dab/reports/analysis_report.py) 只分析快照，[history_report.py](../dab/reports/history_report.py) 按共同题目查找历史成绩。根目录的 `official_dab.py`、`offline_report.py` 和 `verify_report.py` 保留原命令行用法。Python 代码从 `dab` 包导入实现。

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

[资源清单](../static/bundles.json) 按顺序定义 `/reports.js`、`/app.js` 和 `/style.css`。服务读取源码后直接拼接，保存后刷新即可。各脚本仍共享浏览器作用域，避免重名。新增文件只登记一次，保持 `js/main.js` 最后执行。样式顺序会影响层叠结果。新增独立资源地址时同步检查 [assets.py](../dab/web/assets.py) 的公开名单。

### 更新助手对话组件

仓库包含可直接运行的 [浏览器模块](../static/dsh-chat.js)。Windows 和 Docker 启动时直接使用它。只有修改或检查组件的开发者需要安装 [assistant-ui](../assistant-ui/) 的构建依赖。使用 Node.js 24，在根目录运行以下命令。

```powershell
npm.cmd ci --prefix assistant-ui --ignore-scripts --no-audit --no-fund
npm.cmd run build --prefix assistant-ui
npm.cmd run check --prefix assistant-ui
```

- [构建脚本](../assistant-ui/build.mjs)读取版本锁定的 DSH Web 组件，限制链接和媒体目标，将上游 CSS 模块名映射到 [transcript.css](../static/css/transcript.css)。构建会生成 `static/dsh-chat.js` 和 [许可声明](../static/dsh-LICENSES.txt)，两者一起提交。`check` 在内存中重建并逐字比较。
- [对话挂载](../assistant-ui/src/transcript.jsx)按消息复用渲染节点，正文交给 DSH 的增量 Markdown，按钮和审批卡片由工作台创建。[菜单](../assistant-ui/src/triggers.js)只检索当前工作区可见条目。不要把模型返回值作为 HTML、工具操作或本地文件路径执行。
- [模型流](../dab/models/streaming.py)只将公开正文和阶段送给 [助手](../dab/agents/harness.py)。[浏览器订阅](../static/js/agents/live.js)用当前登录会话读取 `GET /api/agents/events/{turn_id}`。首帧为快照，后续按版本追加或替换。失联时重新读取状态，页面切换时移除订阅，任何重连都不得重新提交聊天请求。
- 升级依赖时复查上游渲染边界、第三方许可和锁文件。用 `node tests/agents_smoke.cjs` 测试新工作区、中文输入、选择引用、断流、停止、审批和小屏深色模式。再运行 Docker 检查，确认运行镜像带有浏览器模块和许可声明。

浏览器回归脚本会加载 [workflows.cjs](../tests/workflows.cjs)。测试使用临时账号和本地模拟模型，覆盖模板恢复、调用上限确认、断网后检查草稿、版本复制对比和报告阅读位置。不要把真实密钥或业务文件写入 Playwright 截图和测试夹具。

## 评测版本和本地数据

- 新增影响实验结果的 Python 模块时，更新 [engine.PROTOCOL_FILES](../dab/evaluation/engine.py)。工作台按文件字节计算指纹。评测代码变化后需重启服务，旧版中断实验只能使用原版继续，或复制配置新建实验。已保存的历史结果仍可查看。
- [official/source](../official/source/) 和 [lock.json](../official/lock.json) 固定上游字节，勿对它们执行批量格式化或换行转换。验证器使用 `-I -S` 单独启动，仅依赖标准库和经校验的官方文件。
- 数据下载、恢复及发票导入脚本在 [provision](../provision/)。请将本机状态放在 `.runtime/`，生成的报告放在 `exports/`。提交前检查暂存区，不要上传密钥、票据、数据库或原始模型对话。

## 回归检查

Windows 下运行，前端检查需要 Node.js。测试使用临时运行库、[合成样本](../tests/fixtures.py) 和模拟模型接口，无需真实票据、连接密钥或完整数据库。

```powershell
python -m unittest tests.test_layout tests.test_frontend -v
python -m unittest tests.test_batches tests.test_providers tests.test_thinking -v
python -m unittest tests.test_official tests.test_invoice -v
$env:DAB_REQUIRE_DSH = '1'
python -m unittest tests.test_scenarios tests.test_container tests.test_agents tests.test_streaming tests.test_providers -v
python -m unittest discover -s tests -v
```

### 旧工作区归属预检

升级前先从同一批次的私有备份中取出工作区库与训练库。确认已停写、完成 WAL 检查点且没有并发访问，将副本放入隔离目录 `.runtime/rehearsal`。在仓库根目录执行一条命令。只有备份清单明确记录未启用训练时，才选 `--without-training`。

```powershell
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m dab.platform.legacy --workspace-db .runtime/rehearsal/state.sqlite --training-db .runtime/rehearsal/jobs.sqlite
# 仅限未启用训练的工作区
& $python -m dab.platform.legacy --workspace-db .runtime/rehearsal/state.sqlite --without-training
```

[预检命令](../dab/platform/legacy.py)只读打开指定副本。它无法证明两库处于同一恢复点，也不会读取 CSV 正文来重算摘要。管理员须另行核对备份清单、内容完整性、账号变更历史和实际访问范围。不要在运行库上执行，也不要删除 `-wal`、`-shm` 或 `-journal` 来通过检查。

| `$LASTEXITCODE` | 含义与处理 |
| --- | --- |
| 0 | 所选范围未发现归属阻断。保留原有私有范围，预检本身不迁移数据、不授权共享 |
| 1 | 在隔离环境核对 `blocked`。管理员缺失、无效或重名为 `admin_unresolved`，成员记录异常为 `invalid_member`，未知工作区类型为 `unknown_kind`，停用或未匹配的训练归属为 `inactive` 或 `unknown`，海豚引用异常为 `etl_references` |
| 2 | `invalid_arguments` 表示参数有误，见 `--help`。`invalid_snapshot` 表示副本不可用，检查路径、旁文件、批次及表结构，必要时重新制作一致副本 |

`workspace` 汇总原管理员私有的对象、逐题记录、预算与海豚台账，并分别统计成员和停用账号。`training` 按表统计管理员、成员、停用与未知记录，未启用时为 `null`。回执、处理方案和报告各自计数，不能相加当作唯一资产数。

`workspace.etl` 为 `null` 表示没有海豚表，`bindings` 为 `null` 表示旧版台账没有绑定表。[引用检查](../dab/platform/legacy_etl.py)按批次统计缺失的快照、训练集、草稿以及训练集归属、类型或摘要不符的次数。无训练库但有训练集引用时记为 `unchecked_dataset`。异常快照键按快照记录单列。不根据发起人、海豚项目号或相同内容推断共享权限。

```powershell
& $python -m unittest tests.test_legacy tests.test_legacy_etl tests.test_legacy_cli -v
```

### 浏览器端到端检查

安装 Chrome，在已激活的 Python 3.12 虚拟环境中执行以下命令。可通过 `PYTHON` 指定解释器，通过 `DAB_CHROME_CHANNEL` 选择本机的 Chrome 或 Edge 通道。Playwright 仅供开发测试使用。

```powershell
$ui = Join-Path $env:TEMP 'dab-lab-ui-test'
npm.cmd install --prefix $ui --no-save --package-lock=false --ignore-scripts playwright@1.62.1
$env:NODE_PATH = Join-Path $ui 'node_modules'
node tests/browser_smoke.cjs
node tests/agents_smoke.cjs
```

脚本使用临时管理员、临时数据库、本机模拟接口和合成票据。浏览器阻止外部网络请求。默认路径不下载官方数据，会检查示例报告、逐题对照、诊断复跑、预算、票据导入、提示词对比、智能体追问、场景校验和发布、双模型报告、分享与压测。设定 `DAB_TEST_SHOTS` 可将截图存到指定目录。若要额外测试官方双库的 6 道题，将 `DAB_TEST_FILES` 指向已准备好 `music_brainz_20k` 与 `stockindex` 的官方数据根目录（和 `DAB_OFFICIAL_DATA_DIR` 的目录层次相同）。只使用实验用数据副本。

[Windows 测试工作流](../.github/workflows/tests.yml) 在拉取请求创建、更新或重新打开时执行基础回归，包括相对目标分支的空白检查、依赖检查、助手构建产物和许可校验、前端清单与单元测试。在 GitHub Actions 手动启动时，空白检查比较所选提交与首个父提交，并额外执行浏览器、助手和 MCP 端到端检查。两种方式都使用临时工作区与本机模拟模型，无需供应商密钥。请勿上传个人运行库和真实模型快照。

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

启用海豚原生界面时，先执行 `python -m unittest tests.test_dolphin_ui -v`。再运行以下命令。测试增加独立本机端口，验证管理员界面、DAG 连线、保存上线、下线状态的定时计划、两节点执行和回到数据批次。验证绑定和停用，实测 PostgreSQL → 中间文件 → 金额列，重启 Web 核对关页接收和海豚原生手动运行。另设 `$env:DAB_TEST_SCHEDULE='1'` 时，在浏览器关闭后为一次性项目上线最长 75 秒的计划，检查两次触发、同日防重并下线。测试只清理该临时项目。

```powershell
$env:DAB_TEST_DOLPHIN = '1'
node tests/etl_smoke.cjs
Remove-Item Env:DAB_TEST_DOLPHIN
```

### Docker 与 DeepSeek Harness 集成测试

在项目根目录用已安装 Playwright 的测试环境运行 `node tests/docker_smoke.cjs`。需启动 Docker Desktop 或 Docker Engine。脚本随机生成独立 Compose 项目，使用动态本机端口，验证首次登录、示例、密钥保护和工作区持久化。脚本还检查项目和容器命名。重建后通过临时的容器内模拟接口运行 DSH 对话、工具调用、出题与双模型试验。结束时只清理本次测试项目和它创建的卷。

需要[恢复演练](../tests/restore.cjs)时，在临时 PowerShell 窗口设置 `$env:DAB_TEST_RESTORE='1'` 再执行 `node tests/docker_smoke.cjs`。需要 CPU 训练镜像。脚本停用测试项目后用内存中的 tar 归档恢复到独立空卷，另建一个缺少密钥卷内容的副本。核对用户、连接、草稿、合成票据、实验和模型下载后，清理这次创建的测试资源。

在同一测试环境运行 `node tests/training_smoke.cjs` 检查[统一工作台](training.md)。脚本为临时 Compose 项目创建本机 HTTPS 代理和测试账号，检查共用导航、训练引导、成员隔离与停用、数据集复用、提交断线恢复、暂停调度、验证报告和模型下载。CPU 回归覆盖分类、回归、聚类、降维、异常检测、同批训练、交叉验证、独立测试集、整组重复识别、基线比较、成员配额和预检失败。可设置 `DAB_TEST_GPU=1` 追加[GPU 训练回归](training.md#运维与边界)，逐项核对 [PyTorch 配置](../tests/gpu_catalog.py)的显存分配和权重在 CPU 上的预测。[工作台回归](../tests/workbench_smoke.cjs)在同一临时项目里验证 CSV 和 Excel 分析、公式拒绝、处理配置复用、版本下载、跨账号拒绝、AutoML 分类和分组回归、参数范围、断线后查询、排行榜 CSV、逐项复训入口与窄屏深色模式。测试结束后移除该项目及测试卷。

Web 进程不安装数值计算依赖。在仓库根目录用训练镜像运行 [训练与重载测试](../tests/test_model_lab.py)，覆盖算法中心的全部配置、独立测试集、CPU 预测、划分指纹和旧版可编辑网络。[数据处理测试](../tests/test_workbench.py)覆盖 CSV、Excel、行筛选、逐折拟合、类别平衡、模型重载和权限。[AutoML 测试](../tests/test_automl.py)覆盖所有表格候选、预算、错误隔离与排名。修改留出行后要求各折成绩与最佳配置保持一致。Excel 读取使用 Web 进程里的 openpyxl，留给主机单测。Windows PowerShell 示例只挂载只读测试代码，容器无网络，不挂工作卷。

```powershell
docker build -f Dockerfile.trainer -t dab-trainer-tests:cpu .
docker run --rm --network none --read-only --tmpfs /tmp:mode=1777 --cpus=2 --memory 4g `
    --mount "type=bind,src=$PWD/tests,dst=/opt/dab/tests,readonly" `
    --entrypoint python dab-trainer-tests:cpu -m unittest tests.test_training tests.test_model_lab tests.test_workbench tests.test_automl -v
```

修改评测统计或轮询时，运行 `python -m tests.test_trial_progress` 测量 500、1,000、2,000 条合成试验的累计统计时间，以及 2,000 条带轨迹记录的读取行数和 JSON 字节数。常规单测逐步核对全量结果和断点恢复，不对本机运行速度设阈值。

以下可选检查使用 Node.js 24，真实 MCP 客户端和 DeepSeek Harness 发布的插件。脚本启动临时工作区，用实际的 Cordis 上下文、原生工具注册表与 DSH MCP 插件调用工作台，并用通用客户端完成发布、对比和撤销测试。模型由本机 HTTP 服务模拟。若只验证通用 MCP SDK，省略 `DAB_TEST_DSH` 和插件安装即可。

```powershell
$tools = Join-Path $env:TEMP 'dab-mcp-test'
npm.cmd install --prefix $tools --no-save --package-lock=false --ignore-scripts '@modelcontextprotocol/sdk@1.32.3' '@deepseek-ai/dsh-mcp-client@0.3.0-rc.4' '@deepseek-ai/dsh-tool-registry-native@0.3.0-rc.4' '@deepseek-ai/dsh-session-data@0.3.0-rc.4' '@deepseek-ai/dsh-session-projection@0.3.0-rc.4' '@deepseek-ai/dsh-system-prompt@0.3.0-rc.4'
$env:NODE_PATH = Join-Path $tools 'node_modules'
$env:DAB_TEST_DSH = '1'
node tests/mcp_smoke.cjs
```

### 静态检查

可选的 Python 代码检查使用仓库内的 [ruff.toml](../ruff.toml)，已排除官方文件和本地运行目录。

```powershell
python -m pip install ruff==0.11.12
ruff check .
ruff format --check .
```
