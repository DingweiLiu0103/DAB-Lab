# 旧工作区的访问边界

[#66](../TODO.md#phase-a) 保留旧客户端的路径、响应和权限。项目成员关系、跨项目共享和按操作授权留给 #50。迁移生成的账号映射本身不授予访问权。

## 谁可以看到什么

[Handler.project_context](../dab/web/server.py) 每次从 [Accounts.principal](../dab/web/auth.py) 取得同一会话下的账号与角色，结合服务启动时配置的入口，构建只用于本次请求的 [ProjectContext](../dab/platform/access.py)。查询参数、请求体和页面选项均不能指定身份、项目或训练归属。无有效会话时无法创建上下文。

| 身份及入口 | 工作区与实验 | 训练 |
| --- | --- | --- |
| 本机或完整 HTTPS 入口管理员 | 可读管理员私有的评测目录和历史实验 | 保留空 owner 的旧管理员语义。可查看全部任务，提交和回执使用管理员自身的空 owner |
| 仅训练 HTTPS 入口管理员 | 工作区只返回空模型、题集和实验列表及有限状态。禁止读取完整评测目录 | 仍有管理员训练权限，可管理调度 |
| 成员 | 工作区同样隐藏评测内容，禁止助手、账号管理和运维 | 列表、详情、回执、产物和写操作均以登录账号名为范围，不可管理调度 |

[只读目录](../dab/web/catalog.py) 的 `read` 负责 `/api/workspace`、旧别名 `/api/state`、训练目录及详情、用户、提交回执、场景、题集、实验和快照。受限工作区不会查询评测目录或助手状态。未命中继续交给 HTTP 处理器，不能把未命中当作授权。仅供内部使用的 `state()` 保留旧 Python 导入位置，本身不做鉴权。

## 新增接口时核对的入口

| 请求 | 校验位置与要求 |
| --- | --- |
| 浏览器读写 | [Handler.allowed、do_GET、do_POST](../dab/web/server.py) 先检查 Host、Origin 和入口白名单。浏览器写操作还检查 Sec-Fetch-Site、X-DAB-Client 和 JSON 类型。登录、初始化、退出和公开静态资源沿用原规则。成员可写训练路径集中在 `MEMBER_TRAINING_WRITES`，其他业务写入只对管理员开放 |
| 训练目录与下载 | [目录路由](../dab/web/catalog.py) 和 [下载处理器](../dab/web/server.py) 传入 `training_scope`。[Queue](../dab/training/queue.py) 按 owner 读取任务、提交回执、对比、模型和处理后的 CSV。[独立测试](../dab/training/assessments.py) 和 [预检](../dab/training/checks.py) 也接收相同范围 |
| 实验详情、下载与报告 | 读取实验、快照以及 [Handler.do_GET](../dab/web/server.py) 内的对比、JSON 导出、CSV、发票图片都要求完整管理员权限。逐题、历史和分享报告沿用 POST 检查。实验进度是独立的 GET 轮询，[trials.progress](../dab/reports/trials.py) 处理增量和日志 |
| 助手、外部工具与确认 | 浏览器助手使用当前会话摘要。[transport.handle](../dab/agents/transport.py) 对本机 `/mcp/lab` 和 `/api/v1/` 校验来源与 Bearer 令牌。[Hub.lookup、require、dispatch](../dab/agents/workspace.py) 检查会话、有效期、可见工具和参数。[实验读取](../dab/agents/evaluation.py) 另核对报告权限或本连接发起的实验。浏览器 `decide` 独立消费确认请求 |
| 场景专用工具 | 本机 `/mcp/scenario` 使用 [bridge.handle、Grants.valid](../dab/scenarios/bridge.py) 核对来源、单独的令牌、时限和草稿版本。两种 HTTPS 入口均拒绝外部工具路径 |
| 助手事件流 | 完整管理员登录后，[events](../dab/agents/transport.py) 按会话摘要查找已有回复，限制并发订阅，`_frames` 每轮调用 `Hub.require`。重连只读取原回复，不发起新模型调用 |
| ETL、画布和运维 | [ETL 写操作](../dab/web/server.py) 要求完整管理员及显式同源 Origin，执行中复查会话。[原生画布](../dab/web/dolphin_ui.py) 单独检查本机入口、管理员、来源和路径白名单。[运维桥接](../dab/web/operations.py) 再验管理员、操作种类和连接密码，返回前复核会话 |

## 旧实验回归

修改 [协议清单](../dab/evaluation/engine.py) 内的文件前，先检查运行中及中断实验，在隔离副本记录构建版本和 `engine.source_fingerprints()`。本次拆分保留 `server.py`，并把上下文和目录模块一同计入指纹。旧 manifest 和成绩无需改写。

运行 `python -m unittest tests.test_access tests.test_auth tests.test_review tests.test_batches -v`。使用临时账号和合成快照，核对历史目录、详情、快照和导出。对指纹不符的中断实验，[resume](../dab/evaluation/experiments.py) 返回 400 和“运行代码已变更，请复制配置后创建新实验”，不重新排队。运行期间磁盘代码变化时，新建实验也会提示重启。确需续跑时，在有授权且指纹匹配的原版本环境处理。
