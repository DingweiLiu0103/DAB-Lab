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

[Windows 测试工作流](../.github/workflows/tests.yml) 可在 GitHub Actions 手动启动。它运行依赖检查、全套单元测试和默认的浏览器检查，使用本机模拟模型，无需供应商密钥。请勿上传个人运行库和真实模型快照。

### 海豚与 SeaTunnel 集成测试

在根目录运行 `python -m unittest tests.test_etl -v`，用本机 HTTP 模拟服务、临时 SQLite 和合成 CSV 验证接入边界。`tests.test_auth` 覆盖管理员、同源和仅训练入口。安装上述 Playwright 测试依赖后运行 `node tests/etl_smoke.cjs`。真实集成测试自行创建并清理独立 Compose 项目，首次构建需要联网下载发行包和镜像。

浏览器检查 Docker 项目名提示、合成 PostgreSQL 订单、确认前不提交、刷新防重、运行中检测连接后继续同步、预览、训练分析、题集草稿、深色窄屏和远端停止。重启海豚和 Web 后复核实例、训练集 SHA-256 与草稿参考 SQL。部署和工作流约束见[接入指南](etl.md)。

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
