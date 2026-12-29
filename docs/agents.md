# 评测助手与智能体接口

[项目首页](../README.md) · [Docker 部署](docker.md) · [场景与评分规则](scenarios.md) · [仓库开发指南](../AGENTS.md)

同事可以直接使用侧栏的「评测助手」，也可以将已有智能体连接到工作台。三种入口共用题集校验、实验队列、授权和确认机制。

| 想做什么 | 从这里开始 |
| --- | --- |
| 在平台里描述业务、出题、比较模型 | 打开[评测助手](http://127.0.0.1:8770/#assistant)，用已经保存的模型对话 |
| 在自己的智能体中调用工作台 | 「评测助手 → 接入智能体」，选择权限，复制 MCP 配置 |
| 对接脚本或支持 OpenAPI 的客户端 | 生成临时令牌，下载该连接可用的 OpenAPI 3.1 定义 |
| 只授权一次出题 | 在题集编辑器使用[单草稿连接](scenarios.md#选用-deepseek-harness)，授权 20 分钟，最多提交一次 |

## 从业务描述到对比报告

[Docker 镜像](docker.md)包含助手运行环境。Windows 原生运行时安装 Node.js 24，在仓库根目录执行 `npm.cmd ci --prefix agent-runtime --omit=dev --ignore-scripts --no-audit --no-fund`。依赖安装完成后刷新页面。助手会在一分钟内重新检查环境，也可重启服务立即复查。

1. 在「模型连接」保存一个支持函数调用的助手模型和希望比较的模型。可以使用 DeepSeek 或其他已支持的模型服务。建议由独立的模型出题，随后由了解业务的人核对答案。
2. 进入「评测助手」，在输入框下选择助手模型，设置本轮最多请求次数。示例按钮只填入消息。电脑上按 Enter 发送，Shift + Enter 换行，也可以按 Ctrl / ⌘ + Enter 发送。手机上使用发送按钮。

   > 我们做电商售后，请设计 6 道分类题，覆盖退款、换货、物流和其他诉求。每题只允许一个标签。如果同时出现多个意图，先问我优先级。核对规则后，把题目写成可自动评分的草稿并申请发布。

3. 若已有材料，点击「添加资料」选择已保存的草稿、上传 CSV 或 XLSX，或导入同事分享的场景包。选中资料后，发送消息会授权助手读取和改写该版本。也可在草稿编辑器里点击「交给评测助手」。有未保存的修改时，先校验并保存。
4. 如果出题中断前已成功写入题目，可点「继续核对」直接恢复发布申请，或点「继续出题」预填下一条消息。恢复核对不会重新调用模型。文本题可在核对窗口[独立验题](scenarios.md#发布前独立验题)。在对话中预览题目，在输入框上方点「核对并发布」查看全部题目。需要修改时点「修改题目」，校验并保存后，原申请失效，重新勾选核对新版。助手不会因人工修改自动取得新版草稿的读写权限。
5. 点击「让助手对比」，也可直接说明要求。比如「以模型 A 为基准，与 B 在刚发布的题集上比较，每题重复两次，并发 2，批次上限 24 次请求」。
6. 调用 `request_experiment` 时可通过 `thinking_api` 指定思考开关参数格式（`auto`、`template` 或 `direct`）。在确认卡片复核发往哪些接口、题量、重复次数和预算。按[最低调用次数](usage.md#调用与-token-预算)核对上限，规划架构每次试验至少需要两次请求。额度低于最低值时，工具会拒绝申请。确认启动后，可以查看进度、打开完整报告，或让助手解读通过率、样本量、配对差值、延迟和费用。请求上限是停止线，实际用量以供应商返回为准。未完成实验的统计只供观察。
7. 在可用的场景报告中选择「针对弱项补题」，或在「逐题对比」选择题目后点「据此补题」。检查副本和预填消息，发送后由助手追加新题。新题集发布与复测各自需要确认。[按原模型复测](usage.md#从报告补题复测)

![在评测助手中设计工单题目并申请发布，使用本地模拟模型](screenshots/assistant-draft.png)

### 对话里的快捷操作

| 想做什么 | 操作 |
| --- | --- |
| 找到常用任务 | 在消息开头输入 `/`，选择设计文本题、分析表格、对比模型或解读结果。方向键移动，Enter 或 Tab 选用，Esc 关闭菜单 |
| 引用已有内容 | 输入 `@` 或点击输入框下方的 `@`，搜索已保存的题集、已配置的模型和实验。每条消息最多引用 6 项 |
| 从当前页面继续 | 在题集详情点击「让助手设计评测」，或在包含 1 至 6 个实验的普通报告点击「助手解读」。先检查带入的引用和消息，再发送 |
| 修改草稿 | 在「评测题集 → 场景草稿」选择目标，点击「交给助手」。也可拖入一个 CSV、XLSX 或场景包，先在本地确认导入 |
| 核对回复 | 成功的工具步骤默认折叠，展开后可查看耗时和结果。代码块可换行、复制。选中文字可引用到下一条消息 |
| 追问或重试 | 向上翻阅时暂停跟随，点击「回到最新」继续。生成期间按 Esc 或点击停止。点击「重新编辑」或「编辑后重试」只会填入输入框，发送前请重新选择所需草稿 |

「流式回复」默认开启。平台接收模型的增量回复，显示正文、工具进度和用量。模型的私有思考字段和分段工具参数不会推送到对话窗口。接口拒绝流式请求时，可以取消勾选，再编辑并发送。断开页面的实时连接后，工作台会读取已有进度，不会因此再次请求模型。若模型端中途断开，请先核对已保存的草稿和待确认操作。

![使用本机模拟模型展示流式 Markdown、对比表和 SQL，数值仅为演示](screenshots/assistant-live.png)

**资料如何发送**

- `@` 引用包含类型、名称和 ID。服务端重新查找记录，模型可以按现有工具权限读取目录、题号、标签和统计。要让助手修改一份已有草稿，需另外选用该草稿后发送。只有明确同意的操作才能发布、启动或取消实验。
- 对话请求可能包含最近 6 轮对话、当前选中的草稿、目录信息、操作回执和工具返回的指标。文本出题时模型可以看到标准答案，表格出题时可以看到题面、列名、类型、行数和参考 SQL。表格原始行与本地计算的答案不会通过助手的草稿工具返回。请勿把敏感数据直接写在题目或消息中。
- 启动实验后，被测模型根据所选架构接收题面、票据图片、数据库结构或查询结果。评测和出题是独立请求。真实数据的权限和供应商留存规则需由使用者确认。
- 每轮默认最多请求助手模型 6 次，可在界面调整至 2、4、6 或 8 次，每次最多输出 8,192 Token。每轮最多执行 16 次平台工具，运行时限 4 分钟。停止操作会拦住后续请求，已发出的请求仍可能产生费用。最后一次模型请求用于总结。
- 最近 20 轮对话保存在当前登录会话的内存中。切换助手模型需要新对话。新对话会清除助手的历史和待确认操作，已经保存到本地的草稿、题集和实验会保留。

## 只读项目查询

完成工作区迁移后，完整管理员可以在「评测助手 → 接入智能体」选择一个个人或团队项目，点击「切换并开始新对话」。前一段对话和待确认申请会清空。要恢复常规助手，点击「新对话」。外部连接在「授权范围」中选择项目后单独签发令牌，不能同时选择常规目录、出题、实验或历史报告权限。项目查询摘要可能经当前助手模型或外部客户端处理，只向获准接收这些信息的服务授权。

项目授权默认只读。DSH、MCP 和 HTTP 从同一注册表读取以下工具。项目和版本在浏览器授权时固定，工具参数不能改变项目。目录、字段、任务三个列表使用 `offset` 和 `limit`，每次 1–50 项。响应中的 `next_offset` 为 null 时结束。

| 工具 | 查询内容 |
| --- | --- |
| `project_catalog` | 当前可见的版本号、类别、名称和报告标记 |
| `project_fields` | 用目录返回的 `version_id` 读取表行数、非掩码字段名、类型和缺失数 |
| `project_tasks` | 项目内任务标识、类型、状态、进度和固定错误分类 |
| `project_report` | 用有报告标记的 `version_id` 读取报告类型、模型数量和可用汇总指标 |

不返回原始行、样本、参考答案、数据库配置、文件路径、调用轨迹或原始错误。限期表、禁止下载或禁止外发的表无法通过这些工具查询。项目对话不能带入常规草稿或跨项目引用。每次调用重新校验会话、项目版本和权限。授权变化后重新选择项目，已撤销的令牌不能恢复。

## 流程草稿与审批

选择项目时另行勾选流程授权，才能使用以下工具。每个连接只维护一份内存草稿。切换对话、撤销或服务重启后不能继续审批，已发布的版本保留在项目中。

- `flow_draft` 初次传 `version=0`，编辑时传当前版本。指定一份允许派生、无限期且不含掩码字段的表版本 `source`、保留列 `columns` 和输出名称 `name`。可用 `filter_column` 与 `equals` 做等值筛选，再选列并按需 `deduplicate` 去重。变更草稿会清除提额、试跑结果和旧申请。
- `request_flow` 传当前版本与 `operation`。输入超过默认 1,000 行时先申请 `increase` 并指定 `limit`，最高 20,000 行。获批后用新版本申请 `run`，试跑成功后才能申请 `publish`。后两步省略 `limit`。
- `flow_status` 读取当前版本、行数上限、申请状态和结果编号。断线后先查询，不能自动补发。

三步分别由签发连接的浏览器会话核对变更、数据去向、行数和费用，逐次确认。令牌不能批准申请。执行前重新核对项目权限、输入和草稿指纹。处理仅在本地进行，发布到同一项目，不开放命令执行或运维凭据。流程本身没有模型费用，助手对话仍按连接计费，提额只改变本草稿的行数上限。

## 连接外部智能体

点击右上角「接入智能体」。填写便于识别的名称，选择权限和 15、30 或 60 分钟有效期。默认只读模型与数据集目录。令牌只展示一次，关闭页面后无法找回。可以在同一窗口切换 Bearer、MCP JSON 或 DeepSeek Harness YAML，或者下载 OpenAPI 文件。定义文件不含令牌。

![为外部智能体选择工具权限](screenshots/assistant-connections.png)

- 工具服务沿用工作台的本机访问限制。下面示例使用默认端口。若启动时指定其他端口，请使用界面生成的地址。同事在其他电脑上可以各自运行一套工作区，通过[场景包](scenarios.md#给同事复用)传递题集。
- 令牌与签发它的浏览器登录会话绑定。退出、会话失效、改密、重启或手动撤销都会中止授权。外部调用不会延长浏览器的空闲登录时间。不要将令牌放进聊天、URL、代码或共享文档。
- 同一连接最多处理 24 份草稿，最多调用工具 1,200 次，其中写操作最多 80 次。单个连接最多同时挂起 6 项申请。确认请求 10 分钟内有效，若连接先过期则一并失效。
- 侧栏数字提示有待确认操作。用签发令牌的浏览器进入「评测助手 → 待确认」，核对并批准或拒绝。撤销连接不会自动取消已批准的实验，如有需要可在实验详情中手动停止。

### MCP

使用 [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)，同一 URL 处理初始化、工具发现和调用。服务逐个处理 JSON-RPC POST 请求，返回 JSON。客户端配置字段因产品而异，以下为常见格式。占位符请替换为临时令牌，优先使用客户端的密钥管理功能。

```json
{
  "mcpServers": {
    "dataforge": {
      "type": "http",
      "url": "http://127.0.0.1:8770/mcp/lab",
      "headers": { "Authorization": "Bearer <令牌>" }
    }
  }
}
```

使用外部 [DeepSeek Harness 的 MCP 插件](https://github.com/deepseek-ai/deepseek-harness/tree/master/packages/mcp/mcp-client)时，可将以下配置加入可信的插件列表。已嵌入平台的助手无需此步骤。

```yaml
- id: mcp-dataforge
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: dataforge
    transport: streamable-http
    url: http://127.0.0.1:8770/mcp/lab
    headers:
      Authorization: 'Bearer <令牌>'
```

连通后可告诉智能体「先列出 DataForge 工具，查一下可用模型和题集。以现有客服场景为例设计三道不同难度的题，写入新草稿，先等我复核。」外部 DSH 的工具名会带 `mcp__dataforge__` 前缀。

### HTTP 与 OpenAPI

所有接口都需要 `Authorization: Bearer <令牌>`。POST 的内容类型为 `application/json`，请求上限为 10 MB。访问被拒时请检查连接范围和有效期，浏览器登录 Cookie 不能替代外部工具令牌。

| 请求 | 用途 |
| --- | --- |
| `GET /api/v1/tools` | 列出本连接可用的工具和输入结构 |
| `GET /api/v1/openapi.json` | 获取同一批工具的 OpenAPI 3.1 定义 |
| `POST /api/v1/tools/{工具名}` | 直接将参数对象作为 JSON 请求体，响应为工具结果 |

**工具清单**

| 所需权限 | 工具 | 作用 |
| --- | --- | --- |
| 目录 | `lab_catalog`、`dataset_outline` | 查模型与题集、题量、架构、题目 ID 和标签 |
| 题集 | `create_draft`、`get_draft`、`write_questions` | 创建文本或合成表格场景，读取本连接的草稿，校验并追加或替换题目 |
| 题集 | `import_table`、`import_scenario` | 接收文件内容或场景包，创建独立草稿 |
| 题集 | `request_publish` | 根据草稿 ID 和版本申请发布，等待人工核对 |
| 实验 | `request_experiment`、`request_cancel` | 为一个题集申请模型对比，或申请取消本连接启动的实验 |
| 题集或实验 | `get_action` | 查询本连接发起的申请及执行回执 |
| 实验或历史报告 | `experiment_status`、`compare_models` | 查询进度和按模型聚合的结果。仅有实验权限时限本连接创建的实验 |
| 实验或历史报告 | `question_outcomes` | 按模型查看题号、标签、得分和配对差异。与 `compare_models` 的实验访问范围相同 |
| 历史报告 | `list_experiments` | 分页查询当前工作台的评测历史，不含并发压测 |

**可运行示例**

先在工作台签发带有题集权限的令牌。下面的脚本使用 Python 标准库，运行时输入令牌。它会新建一份草稿并申请发布，模型不会收到请求。脚本不使用系统代理或跟随重定向。

```python
import getpass
import json
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

base = "http://127.0.0.1:8770/api/v1/tools/"
token = getpass.getpass("输入工作台临时令牌 ")
http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

def call(tool, **args):
    request = urllib.request.Request(
        base + tool,
        data=json.dumps(args, ensure_ascii=False).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with http.open(request, timeout=20) as response:
        return json.load(response)

def ref(doc):
    return {"draft_id": doc["draft_id"], "version": doc["version"]}

catalog = call("lab_catalog")
draft = call("create_draft", title="售后工单", brief="按诉求分类，只输出一个标签", kind="text")
draft = call("write_questions", **ref(draft), mode="replace", tasks=[
    {"question": "订单已经退货，钱还没收到。从退款、换货、物流中选一项。", "validator": "exact", "expected": "退款"},
    {"question": "快递还在运输中，请问何时到？从退款、换货、物流中选一项。", "validator": "exact", "expected": "物流"},
])
publication = call("request_publish", **ref(draft))
print(publication["action_id"], publication["status"])
```

继续在同一 Python 进程运行下一段时，需要题集和实验权限。先在浏览器确认发布，挑选两条已配置的模型连接。脚本只提交实验申请。用户再次在平台确认之后，才会向被测模型发起请求。

```python
published = call("get_action", action_id=publication["action_id"])
assert published["status"] == "approved", "请在平台核对并确认发布"
models = [m for m in catalog["models"] if m["ready"]]
for m in models:
    print(m["model_id"], m["name"])
chosen = [input("基准模型 ID "), input("候选模型 ID ")]
plan = call("request_experiment", name="售后分类对比",
            dataset_id=published["result"]["dataset_id"], model_ids=chosen,
            repeats=1, max_batch_calls=4)
print(plan["action_id"], plan["preview"])
```

确认实验后再次通过 `get_action` 读取 `result.experiment_ids`。将其中一个 ID 传给 `experiment_status` 和 `compare_models` 的 `experiment_id`。结果含每个模型的 `pass1`、`scored`、`tokens`、`cost`、`performance` 和相对于首个模型的配对差值。缺失费用或延迟数据请按未知处理。

需要找出退步题时，可在同一个 Python 进程中查询本次审批的结果。以下代码只读取已完成的实验。

```python
approved = call("get_action", action_id=plan["action_id"])
assert approved["status"] == "approved", "请在平台确认评测"
run = approved["result"]["experiment_ids"][0]
assert call("experiment_status", experiment_id=run)["status"] == "completed", "等待实验完成"
losses = call(
    "question_outcomes",
    experiment_id=run,
    model_id=chosen[1],
    baseline_id=chosen[0],
    focus="loss",
    limit=20,
    offset=0,
)
for row in losses["questions"]:
    print(row["dataset_id"], row["task_id"], row["tags"], row["delta"], row["errors"])
```

- `focus` 取 `all`、`wrong`、`loss` 或 `errors`。默认按实验的首个模型作为基线。`limit` 默认 20，最大 50，`total` 为筛选后题数。
- `scored`、`passed`、`wrong` 和 `errors` 分别为已评分、通过、实际答错和异常次数。`paired` 是同题同序号都已评分的配对次数，`delta` 是候选分减基线分的配对均值。没有可比数据时为 `null`。退步可能涉及异常，请同时检查 `errors` 和实验状态。
- 工具不返回题面、标准答案、接口地址、对话或原始运行记录。已授权草稿可另用 `get_draft`，可选 `task_ids` 只读取指定题号，省略或传入空数组会读取全部题目。选择部分题号只影响这次返回的内容，草稿授权仍覆盖所选版本。
- 追加题目前请核对数据集和草稿的对应关系。将 `write_questions` 的 `mode` 设为 `append`，再用返回的新版本申请发布。

**导入与校验**

- `import_table` 传 `title`、`brief` 和 `file`。文件对象为 `{"name":"orders.csv","content":"<Base64>"}`，支持 UTF-8 CSV 和 XLSX。文件最大 4 MiB、5,000 行数据、40 列。`import_scenario` 传 `package` 对象，真实表格还需传原版 `file`。示例见[文本场景](examples/support.scenario.json)和[合成表格](examples/sales.scenario.json)。
- `write_questions` 的 `mode` 为 `append` 或 `replace`，一次提交 1–20 题，总数最多 100 题。每次写入后使用返回的新版本。表格题写 `question` 和 `sql`，引用 `records` 表。合成场景的首次提交需附带 `data.columns` 和 `data.rows`。
- `pending` 表示待批准。只有 `approved` 才有成功回执。遇到 `rejected`、`failed` 或 `expired` 时停止自动调用，核对原因再决定是否创建新申请。外部智能体不能自行批准、获取模型密钥、执行终端命令或任意读取本机路径。

## 运行时与许可证

内置助手采用 [DeepSeek Harness 的官方 Agent Loop](https://github.com/deepseek-ai/deepseek-harness/tree/master/packages/core/agent-loop) 和原生工具注册组件。每条消息使用一个独立的内存会话，Python 服务提供模型连接与工具调度。运行环境没有装载终端、文件浏览器或自动加载用户插件的 CLI 配置。[依赖锁文件](../agent-runtime/package-lock.json)固定版本，[第三方声明](../agent-runtime/THIRD_PARTY_NOTICES.txt)保留相应版权与 MIT 条款。模型 API 的使用和计费按各供应商的条件执行。

浏览器按需加载 [DeepSeek Harness Web 组件](https://github.com/deepseek-ai/deepseek-harness/tree/22a53e17f6b4c38096bfa655da76c46f2f9887b3/packages/client)，版本为 `0.3.0-rc.4`。工作台采用上游的增量 Markdown 解析与渲染、步骤摘要、输入触发器、中文输入法保护、文本选区、复制和滚动跟随，保留本项目的界面配色和审批控件。远程图片和本地文件引用只显示说明文字。详见[构建方法](development.md#更新助手对话组件)、[依赖锁文件](../assistant-ui/package-lock.json)与[浏览器组件许可](../static/dsh-LICENSES.txt)。
