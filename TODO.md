# DAB Lab 待办清单

以 `80ae30a` 为排查起点。共 16 项，已完成 P0、P1 共 7 项，剩余 9 项。下一步建议先做 #08 和 #09，分别减少后台统计耗时和浏览器轮询流量。

「代码审阅」标明从实现发现的风险。「建议」供排期选择。完成后勾选，并附上对应的回归测试或验证记录。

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

- [ ] **16　演练 Docker 双卷备份恢复** · 建议

  [现有检查](tests/docker_smoke.cjs)覆盖重建后复用卷。依照[备份说明](docs/docker.md)用临时项目备份工作区卷与密钥卷，恢复到另一个空项目。验证登录、草稿、合成票据、实验和模拟连接，另测缺密钥卷时的提示。仅清理演练创建的资源。

## 已完成 · P0 和 P1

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

2026-12-21 在 Windows 上使用 Python 3.12、Node.js 24、临时工作区和模拟模型。219 项单元测试全部通过，0 跳过。[浏览器主流程](tests/browser_smoke.cjs)、[助手专项](tests/agents_smoke.cjs)、[MCP 与 DSH 客户端集成](tests/mcp_smoke.cjs)、Python 依赖检查、改动文件的 Ruff 检查和 Compose 配置校验均通过。

未运行 Docker 容器端到端测试、可选官方双库 6 题、外部数据库和真实模型。涉及这些环境的改动按[开发指南](docs/development.md#回归检查)单独验证。模拟成绩仅用于检查流程。
