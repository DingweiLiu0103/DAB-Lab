# DAB Lab 待办清单

[项目首页](README.md) · [Linux 部署与 GPU 自检](docs/training.md) · [回归检查](docs/development.md#回归检查)

截至 [`2c39543`](https://github.com/DingweiLiu0103/DAB-Lab/commit/2c39543e0af51749d17a89da03eac5632fdc9443)，共 26 项，已完成 11 项，剩余 15 项。原评测清单从 `80ae30a` 开始，保留 #01–#16，统一工作台与训练平台从 #17 开始编号。

| 范围 | 已完成 | 待办 | 建议先做 |
| --- | --- | --- | --- |
| 统一工作台与训练 | 4 | 6 | #21 验证真实 GPU 训练，#22 验证 Linux 服务器的 HTTPS 访问 |
| 评测与通用运维 | 7 | 9 | #08 优化大批量统计，#09 减少详情页轮询，#16 演练备份恢复 |

「待验证」表示已有实现，尚缺对应环境的验收记录。「代码审阅」标明从实现发现的风险。「建议」供排期选择。完成后勾选，并附上对应的回归测试或验证记录。

## P1 · 服务器部署验收

- [ ] **21　在 Linux 主机验证 NVIDIA GPU 训练** · 待验证

  按[GPU 部署步骤](docs/training.md#启用-nvidia-gpu)指定一张卡，记录显卡型号、驱动和 PyTorch 版本。用内置图像样例提交 CNN 训练，对照主机进程和「GPU 监控」确认使用了指定设备。检查逐轮指标，下载权重并在 CPU 上加载。另用无 CUDA 的隔离环境验证 [GPU 配置](compose.gpu.yaml)会明确报错，避免静默改用 CPU。

- [ ] **22　验证真实反向代理下的统一登录与权限** · 待验证

  [现有浏览器测试](tests/training_smoke.cjs)使用临时 HTTPS 代理。在受控 Linux 主机按[反向代理示例](docs/training.md#通过-https-访问统一工作台)配置证书和域名，从另一台设备验证登录、文件上传、任务刷新、模型下载及助手流式回复。分别用管理员和两个训练成员核对资源可见性，确认停用账号后旧会话失效，错误来源及外部工具请求被拒绝。使用合成数据和模拟模型。

## P2 · 训练队列与数据管理

- [ ] **23　训练提交断网后可查回原任务** · 代码审阅

  [训练表单](static/js/platform/training.js)提交后依赖响应中的任务编号。参考评测的 #06，在[队列](dab/training/queue.py)中按账号保存提交编号与配置摘要。模拟入队后响应丢失，重新查询应返回原任务，队列中只有一条记录。相同编号、不同参数应拒绝，跨账号无法查询。

- [ ] **24　避免单个成员占满共享队列和存储** · 建议

  当前 5 个未结束任务、50 条训练记录和 20 个数据集均按工作区计数。支持管理员设置成员配额，并在[资源调度](static/js/platform/compute.js)中提示可用容量。用两个账号并发提交，验证成员和工作区上限都生效，取消任务和删除记录后相应额度恢复，成员看不到他人的任务名。

- [ ] **25　在训练前检查数据集并展示样本分布** · 建议

  当前保存数据集时只做初步检查，详细解析在训练时执行。复用[数据校验逻辑](dab/training/data.py)，在训练容器中检查表头、类别数量、每类样本数和图片完整性。无效文件应在占用 GPU 之前给出可修正的提示。用缺列 CSV、样本不足的类别和损坏图片回归，检查日志中没有原始行或图片内容。

## P3 · 训练结果比较

- [ ] **26　比较同一数据集上的分类模型** · 建议

  从[模型管理](static/js/platform/jobs.js)选择两个模型，核对数据版本、验证集划分和类别映射后，展示准确率、逐类 F1 与训练耗时。用同一 CSV 分别训练逻辑回归和 MLP 进行验收。更换数据或验证划分时应标明不可直接比较，历史记录缺少依据时不计算提升幅度。

## P2 · 改善大批量评测、复核和发布

- [ ] **08　让进度统计随单次结果增量更新** · 代码审阅

  [run_block](dab/evaluation/engine.py)每完成一条都调用 [stats](dab/evaluation/grading.py)遍历全部历史结果，累计工作量随试验数平方增长。用 500、1,000、2,000 条合成记录逐条追加，记录优化前后耗时。断点恢复时重建一次统计，逐步比对全量算法的 Pass@1、未知费用、取消和预算停止结果。

- [ ] **09　减少详情页轮询时重复读取完整轨迹** · 代码审阅

  [页面刷新](static/js/workspace.js)同时请求详情和比较，[两个接口](dab/web/server.py)都会加载整份结果。先量出大批次的读取行数和响应字节数，再将进度与轨迹分开，按需读取[单条记录](dab/reports/trials.py)。验收时无变化的轮询不再传历史轨迹，查看指定重复序号、滚动位置和完整导出保持正常。

- [ ] **10　独立验题中断后仅检查剩余题目** · 建议

  [重新验题](static/js/datasets/verification.js)会清空分歧并从头开始。用 5 题在第 2 题后停止，用户明确选择继续时仅发余下 3 次。已发现的分歧保留，结果未知的请求单列。草稿或连接改变后旧进度失效，沿用[服务端版本检查](dab/scenarios/verification.py)，不自动写入答案或恢复人工确认。

- [ ] **11　在历史对比中标明外部数据库的版本依据** · 代码审阅

  [外部库指纹](dab/evaluation/engine.py)使用声明的版本，自定义库缺省时为 `external-snapshot:unspecified`。[官方接入](dab/datasets/official_dab.py)校验转储与可读性，实例数据仍需部署方确认。让[历史比较](dab/reports/history_report.py)明确显示依据。缺版本时提醒复核，版本不同时不合并，固定题库提交号与实例版本分开呈现。

- [ ] **12　并发报告单列校准请求** · 建议

  [压测引擎](dab/models/benchmark.py)记录 `probes`，[表单](static/js/experiments/benchmark.js)提示校准可能计费。结果页和 CSV 分列校准次数、正式请求数及已知用量。测试长短上下文、校准失败和中断恢复，缺少记录显示未知，校准不参与 P95、吞吐量和推荐档位计算。

- [ ] **13　让拉取请求自动执行基础回归** · 建议

  [Windows 工作流](.github/workflows/tests.yml)目前只支持手动触发。先在 PR 上启用依赖检查、单元测试和助手构建产物校验，保留手动完整回归。验证普通代码变更能触发、测试失败可见、全程无需供应商密钥。同步[开发指南](docs/development.md)。

## P3 · 后续功能与运维演练

- [ ] **14　补题复测报告分开展示原题和新增题** · 建议

  结合[版本差异](static/js/datasets/versions.js)和[补题来源](static/js/agents/supplement.js)，分别展示未变题、改题、新题的样本量与得分。题号顺移仍能识别原题，答案、参考 SQL 或表格变化时排除出原题配对。新题不计入历史提升幅度。

- [ ] **15　从 OCR 核对页修订标注并创建新版本** · 建议

  当前改答案需重新导入。支持从[原图对照](static/js/datasets/ocr.js)发起人工修订，复用[字段校验](dab/datasets/invoice_labels.py)和[按内容生成版本](dab/datasets/custom_invoices.py)的逻辑。用合成多页票据验证票号前导零、金额和日期，修订后旧题集、旧成绩不变，版本间答案不同的票据不纳入提示词对比。

- [ ] **16　演练 Docker 工作区备份恢复** · 建议

  [现有检查](tests/docker_smoke.cjs)覆盖重建后复用卷。依照[备份说明](docs/docker.md)用临时项目备份工作区卷与密钥卷，恢复到另一个空项目。验证登录、草稿、合成票据、实验和模拟连接，另测缺密钥卷时的提示。启用训练的工作区还需按[训练卷说明](docs/training.md#运维与边界)一起备份和恢复第三个卷，检查成员归属、已存数据集、训练记录和模型下载。仅清理演练创建的资源。

## 已完成 · 统一工作台与训练

- [x] **17　合并登录、首页和导航**

  [统一导航](static/js/platform/shell.js)按权限显示模型开发、模型评测、算力中心和系统管理。旧地址 `/training` 跳转到 `/#training`。[浏览器回归](tests/training_smoke.cjs)检查跨模块切换、训练向导、窄屏和深色模式。

- [x] **18　支持三种分类算法与模型下载**

  [训练进程](dab/training/run.py)支持逻辑回归、多层感知机和卷积神经网络。[训练测试](tests/test_training.py)覆盖内置样例、CSV、图片 ZIP 和权重加载。已在 CPU 上完成三种算法训练，生成逐轮指标与[分类验证报告](docs/screenshots/training-validation.png)。

- [x] **19　区分管理员与训练成员权限**

  [账号管理](dab/web/auth.py)支持添加、停用和启用成员。[权限测试](tests/test_auth.py)覆盖会话撤销、成员无法使用评测连接或管理调度、不同账号互不挤占登录会话。[队列测试](tests/test_training.py)核对数据集和模型文件的访问范围。

- [x] **20　接入训练容器、资源监控与队列调度**

  [训练容器](compose.training.yaml)通过共享训练卷领取任务。[队列](dab/training/queue.py)支持暂停、恢复、移至队首和取消任务。[训练服务](dab/training/worker.py)上报资源读数。已验证 CPU 容器和旧训练记录迁移，GPU 设备验收见 #21。

## 已完成 · 评测 P0 和 P1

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

## 回归基线

### 2026-12-22 · 统一工作台 `2c39543`

Windows 本机使用 Python 3.12、Node.js 24 和 Docker Linux 容器。229 项单元测试全部通过，0 跳过。Python 依赖和 Ruff 检查通过。基础版、CPU 训练版、GPU 训练版均通过 Compose 配置校验。

- [训练回归](tests/training_smoke.cjs)通过。使用隔离工作区、本机 HTTPS 代理和真实 PyTorch CPU 训练进程，覆盖数据集复用、队列操作、模型下载、验证报告和账号隔离。
- [评测主流程](tests/browser_smoke.cjs)、[评测助手](tests/agents_smoke.cjs)、[MCP 与 DSH](tests/mcp_smoke.cjs)和[基础 Docker 部署](tests/docker_smoke.cjs)通过。模型调用使用本机模拟接口。
- 未验证真实 NVIDIA GPU、远程 Linux 反向代理、可选官方双库 6 题、外部数据库和真实模型供应商。

### 2026-12-21 · 评测基线

2026-12-21 在 Windows 上使用 Python 3.12、Node.js 24、临时工作区和模拟模型。219 项单元测试全部通过，0 跳过。[浏览器主流程](tests/browser_smoke.cjs)、[助手专项](tests/agents_smoke.cjs)、[MCP 与 DSH 客户端集成](tests/mcp_smoke.cjs)、Python 依赖检查、改动文件的 Ruff 检查和 Compose 配置校验均通过。

未运行 Docker 容器端到端测试、可选官方双库 6 题、外部数据库和真实模型。涉及这些环境的改动按[开发指南](docs/development.md#回归检查)单独验证。模拟成绩仅用于检查流程。
