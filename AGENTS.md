# DataForge 仓库协作指南

本文件面向修改本仓库的开发者和编码智能体。需要从别的智能体调用工作台时，先看[平台工具和授权示例](docs/agents.md)。

## 先确定改动范围

每个工作区有独立账号、连接、草稿和实验记录。用户在同一份题目快照上比较模型，逐题检查结果、耗时与费用。

- 先检查 `git status --short --branch`，保留已有改动。运行库、凭据、导出报告、原始业务文件和本地设计素材都不属于源代码。
- 测试使用临时账号、合成数据和本机模拟模型。真实模型请求可能计费。运行公开基准所需的数据下载和外部数据库另见[使用指南](docs/usage.md)。
- 评测依赖磁盘上的代码指纹。若本目录正在运行正式实验，先用独立工作树开发。仅更改端口或数据目录不会隔离源码。
- 多个智能体并行修改仓库时，在独立工作树或固定源码副本中运行完整回归，确认其中包含待测改动。若运行期间源码变化，固定版本后重跑受影响的用例。禁止关闭指纹校验、改写历史指纹或放宽续跑条件来消除测试冲突。

## DataForge 品牌与兼容性约定

- **产品定位**　中英文界面、报告和文档统一使用 DataForge。中文定位为「数据与人工智能一体化平台」，英文为「Unified Data & AI Platform」，覆盖数据接入、模型训练与评测。
- **品牌标识**　默认使用蓝色层叠色带。更新时同步核对 `static/logo.png`、`static/logo-color.png` 和 `docs/wordmark-{light,dark}.svg`，检查深浅色、窄屏和浏览器小图标，保留用户自定义名称与图片。
- **Python 包**　新代码从 `dataforge` 导入，模块命令示例为 `python -m dataforge.reports.demo --help`。`dab/` 仅兼容旧导入与模块命令，业务实现放在 `dataforge/`，确保新旧入口共享同一份运行状态。
- **运行配置**　新配置使用 `DATAFORGE_*`。Python 通过 [dataforge/env.py](dataforge/env.py) 读取，优先使用新变量，未设置时兼容旧 `DAB_*`。外部数据库目录用 `DATAFORGE_HOME`，旧名为 `DAB_LAB_HOME`。
- **历史兼容**　保留已有数据库、报告协议标识、浏览器存储键和官方 DataAgentBench（DAB）基准标识。不要对 `DAB` 或 `dab` 做全局替换。
- **部署迁移**　新安装默认 Compose 项目名为 `data-forge`。升级沿用实际项目名、数据卷和挂载路径。若已有工作区意外出现初始化页面，先核对项目名和卷，详见[迁移说明](docs/docker.md#upgrade-dataforge)。

## 启动隔离工作台

Windows 使用 Python 3.12。内嵌助手使用 Node.js 24，依赖锁定在 `agent-runtime/package-lock.json`。在仓库根目录打开独立 PowerShell 窗口。

```powershell
python -m venv .venv
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m pip install -r requirements.txt
npm.cmd ci --prefix agent-runtime --omit=dev --ignore-scripts --no-audit --no-fund
$env:PYTHONUTF8 = '1'
$env:DATAFORGE_DATA_DIR = Join-Path (Get-Location) '.runtime/dev'
& $python start.py --port 8771
```

浏览器打开 [本地开发工作台](http://127.0.0.1:8771/)。在页面选择当前工作区生成的 `setup-code.txt`。`/healthz` 检查服务，`/demo` 提供免登录的模拟报告。不要把一次性码或凭据写入测试输出。

保留 Compose 自动命名。默认项目的 `web` 服务容器为 `data-forge-web-1`。测试或并行部署时同时换项目名和端口，例如设置 `$env:DATAFORGE_PORT = '8772'` 后运行 `docker compose -p dataforge-dev up -d --build --wait`。后续管理命令沿用同一项目名。工作区和模型密钥分别存放在两个命名卷。切勿删除正在使用的卷。[部署和备份](docs/docker.md)

已有工作区升级时保留实际 Compose 项目名、卷与网络配置。记录镜像版本，备份配置和数据后完整启动项目。核对工作区、登录、调度和重启恢复。破坏性回归仅在临时卷运行。主机地址、凭据及专用部署说明保留在本机。

## 改动入口

| 任务 | 入口 | 核对重点 |
| --- | --- | --- |
| 海豚与 SeaTunnel | `dataforge/etl/`、`static/js/platform/etl.js`、[接入说明](docs/etl.md) | 仅完整管理员入口。批次绑定已上线的单节点流程。可选原生画布由 `dataforge/web/dolphin_ui.py` 提供，限隔离 Worker，设置 `DATAFORGE_TEST_DOLPHIN=1` 验证。先保存意图再提交，断线只核对原实例。使用 `tests/test_etl.py` 和 `node tests/etl_smoke.cjs` 验证合成订单、两路复用、重启与远端停止 |
| 小模型训练和验证 | `dataforge/training/`、`static/js/platform/`、`Dockerfile.trainer` | 注册表只依赖标准库，数值依赖限训练容器。核对成员权限、配额、训练集预处理、划分指纹和 CPU 重载，禁止上传可执行模型 |
| 服务、登录和配置 | `start.py`、`dataforge/web/`、`dataforge/paths.py`、`dataforge/storage.py` | 路径在模块导入前选定。保留 Host、Origin、会话和写请求校验 |
| 模型连接 | `dataforge/models/` | API Key 留在服务端。思考内容仅在供应商要求的短期会话中回传 |
| 题集、OCR 与官方任务 | `dataforge/datasets/`、`dataforge/scenarios/`、`official/lock.json` | 草稿按版本校验，发布生成不可变快照。真实表格的参考答案由本地只读 SQL 计算 |
| 实验和报告 | `dataforge/evaluation/experiments.py`、`engine.py`、`grading.py`、`dataforge/reports/` | 复用批次队列、并发预算、断点和判分逻辑。保留官方与自测结果的区别 |
| 助手和外部工具 | `dataforge/agents/`、`agent-runtime/worker.mjs`、`static/js/agents/` | 同一工具供 DSH、MCP、HTTP 调用。人审操作通过独立的浏览器会话完成 |
| 助手对话渲染 | [assistant-ui/src](assistant-ui/src/)、`static/css/transcript.css`、`static/js/agents/live.js` | DSH 渲染正文，工作台创建审批控件。保留中文输入、文本回退和滚动位置，重连只读取已存在的回复 |
| 浏览器页面 | `static/index.html`、`static/bundles.json`、`static/js/`、`static/css/` | 原生脚本共享作用域，清单每个文件只登记一次，`js/main.js` 保持最后。界面沿用中文、现有 CSS 变量、移动端和深色模式 |

## 修改助手或前端

- [对话组件](docs/development.md#更新助手对话组件)在进入助手时加载。修改源代码或锁文件后，依次执行 `npm.cmd ci --prefix assistant-ui --ignore-scripts --no-audit --no-fund`、`npm.cmd run build --prefix assistant-ui` 和 `npm.cmd run check --prefix assistant-ui`。一起提交生成的 `static/dsh-chat.js`、`static/dsh-LICENSES.txt`，不要手工编辑生成文件。普通部署只需要安装 `agent-runtime`。
- 由 `dataforge/models/streaming.py` 拼接完整工具调用，私有思考字段和原始工具参数不进入浏览器事件。`@` 引用按类型和 ID 在服务端重新解析。已有草稿的可编辑授权另行核对版本。更换助手模型要开新对话。
- 改动表单或示例报告时，核对 `static/js/guide.js` 中的目标控件和提示文案。`static/js/tour.js` 负责定位、键盘与退出处理。切换步骤不能提交表单、发送助手消息或代替用户确认。首次引导按浏览器记录，与已有实验数量无关。`tests/guides.cjs` 覆盖首次使用，`tests/browser_smoke.cjs` 覆盖同事登录已有实验的工作区。
- 用 `node tests/agents_smoke.cjs` 验证无密钥初次使用、桌面和窄屏、中文输入、引用、工具确认、断线恢复和停止。用 `node tests/browser_smoke.cjs` 验证选题、比较模型、预算、报告和本地场景。检查真实页面，注意焦点、长文本、滚动与深色模式。
- [交互回归](tests/workflows.cjs)由上述两套浏览器测试加载。表单暂存和报告阅读位置限于当前标签页，主动保存的模板只记录公开编号与常规参数。不可序列化完整表单、文件、密钥、模型提示词或审批状态。网络中断后只重读已有记录，不能自动重复计费操作。
- 场景副本使用登录后的 `/api/scenarios/copy` 和 `dataforge/scenarios/exchange.py`。草稿检查当前版本，已发布题集按快照恢复，保留出题来源。表格须校验原文件指纹和参考 SQL。不要复用历史确认、授权或样例共享选项。

## 从出题到补题的回归检查

- 在「实验记录」区分「发起模型对比」和「对比已有实验」。新建对比时必须明确选题，只有明确试跑示例或指定题集的入口才可预选范围。检查单模型、切换基线、快速重复次数、预算不足、取消与再次提交。弹窗本身不会发起请求。
- 实验草稿由 `experiments/recipes.js` 按当前账号和标签页维护。只有内容实际变动才写入。恢复、取消和提交一份配置不能清空其他草稿。对比模式的模板与草稿恢复后仍需核对再运行。
- 助手工具记录可折叠，发布和运行请求的当前操作放在输入区上方。浏览器专用的 `/api/agents/revise` 校验会话、请求和草稿版本。修改后旧申请失效，必须重新核对。外部令牌和模型工具不能执行人工确认。
- `question_outcomes` 复用 `dataforge/reports/analysis_report.py` 的判分逻辑，只返回题号、标签与统计。核对未完成、异常和重复记录。仅实验权限的连接只能读取自己发起的实验。`tests/mcp_smoke.cjs` 还会检查分页与基线互换。
- `static/js/agents/supplement.js` 从报告或逐题勾选进入补题，按已发布版本创建独立副本，显式发送后才交给助手。复测核查模型连接与基线，保留旧题集和成绩。用 `tests/agents_smoke.cjs` 完整验证人工修订、补题与复测。

- 验题入口为 `static/js/datasets/verification.js` 和浏览器专用的 `/api/scenarios/verify`。逐题调用只发送题面和输出要求，复用正式判分，调用前后检查草稿版本。验题结果不得自动改写草稿。中断后用 `/api/agents/recover` 恢复待确认申请，必须来自同一会话最后一轮的有效写入。
- 报告的 `misses` 标识格式和数值错题，`errors` 单列运行异常与截断。修改分类时核对补题范围、逐题筛选与智能体统计。复测预算不足不得自动提额。浏览器测试覆盖人工核对、恢复审批和预算调整。

## 添加一个智能体工具

1. 在 `dataforge/agents/author.py` 或 `evaluation.py` 定义继承 `Args` 的请求和带 `@tool` 的函数。使用明确的参数、权限和中文说明。工具说明及参数来自同一注册表，新增模块需在服务启动时导入。
2. 用 `registry.visible` 和 `Hub.dispatch` 统一执行权限与参数校验。响应按字段选择，避免把原始模型记录、文件路径、隐藏答案、数据库配置或调用轨迹直接返回给模型。
3. 涉及发布、计费评测或取消时，通过 `Grant.request` 创建待确认操作。在 `Hub.decide` 消费一次性请求，并核对草稿版本或模型与数据集快照。智能体令牌不能批准自己的请求。
4. 保持 DSH 的内存会话、原生工具白名单、限额和独立子进程。该进程无需平台密钥、终端或任意文件工具。更新依赖时核对锁文件、运行时版本、许可声明和 Docker 构建。
5. 同步工具文档和测试，覆盖允许、拒绝、失效及重放。影响评测协议的文件要登记到 `engine.PROTOCOL_FILES`，同时核对 `.dockerignore`、`Dockerfile` 与 `.gitattributes`。

## 同步待办

- 每完成一项任务，立即更新根目录 [TODO.md](TODO.md)，勾选对应编号，记录实际验证结果，并同步总数、分组统计与下一步建议。不要等整批任务结束再补记。
- 只完成部分工作或仍缺目标环境验收时，保留未勾选状态，写清已验证范围、剩余步骤和阻塞原因。

## 验证和交付

在另一个 PowerShell 窗口从仓库根目录执行。测试会创建一次性工作区。

```powershell
$env:PYTHON = (Resolve-Path '.\.venv\Scripts\python.exe').Path
$env:PYTHONUTF8 = '1'
$env:DATAFORGE_REQUIRE_DSH = '1'
& $env:PYTHON -m pip check
& $env:PYTHON -m unittest discover -s tests -v
docker compose config --quiet
git diff --check
```

- 涉及小模型时按[开发指南](docs/development.md#docker-与-deepseek-harness-集成测试)用训练镜像运行 `tests.test_training`、`tests.test_model_lab`、`tests.test_workbench` 和 `tests.test_automl`。用 `node tests/training_smoke.cjs` 检查临时 HTTPS 工作区、数据处理、自动选模、模型比较和独立测试集。特征处理只拟合本折训练行，最终留出集不得参与选模。
- 按[开发指南](docs/development.md)安装测试专用依赖。常用命令为 `node tests/browser_smoke.cjs`、`node tests/agents_smoke.cjs`、`node tests/mcp_smoke.cjs` 和 `node tests/docker_smoke.cjs`。Docker 检查创建并清理自己的临时项目。
- 检查实际页面与终端结果。报告测试数量、跳过项和未验证的外部服务。模拟模型分数只用于流程验证。
- 提交前核对 `git diff --cached --stat` 和 `git diff --cached --check`。只暂存本次改动。推送时核对目标分支和远端最新提交，保留其他人的工作。
