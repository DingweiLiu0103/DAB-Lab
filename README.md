<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/wordmark-dark.svg">
    <img src="docs/wordmark-light.svg" width="200" height="48" alt="DataForge">
  </picture>
</h1>
<p align="center">
  <strong>数据与人工智能一体化平台</strong><br>
  把一批数据保存为训练集或评测题集。用 AutoML 比较小模型，用同一套题逐题核对大模型的答案、耗时和费用。<br>
  <a href="https://github.com/ucbepic/DataAgentBench">DAB</a> 榜单题集 12 组 54 题 · 固定仓库全题集 17 组 104 题
</p>
<p align="center">
  <strong>中文</strong> · <a href="README_en.md">English</a> · <a href="https://github.com/DingweiLiu0103/data-forge/releases/latest">最新版本与升级说明</a>
</p>
<p align="center">
  <a href="#本机启动">快速开始</a> ·
  <a href="#第一次训练">训练小模型</a> ·
  <a href="#用客户流失数据试跑-automl">AutoML</a> ·
  <a href="#第一次评测">评测大模型</a> ·
  <a href="#读懂对比报告">对比报告</a> ·
  <a href="docs/docker.md">Docker</a> ·
  <a href="docs/etl.md">海豚与 SeaTunnel</a> ·
  <a href="docs/training.md">Linux 与 GPU 训练</a> ·
  <a href="docs/agents.md">评测助手与工具 API</a> ·
  <a href="docs/usage.md">使用指南</a> ·
  <a href="docs/development.md">开发指南</a> ·
  <a href="TODO.md">待办与验证进度</a>
</p>

> **使用许可**　个人非商业学习和非商业科研可免费使用。商业使用（含企业内部业务使用）须事先取得 DingweiLiu0103 的书面许可。[查看条款与申请方式](#许可证)

| 想先做什么 | 启动后从这里开始 | 需要准备 |
| --- | --- | --- |
| 看懂两个模型为什么同分 | 打开[示例报告引导](http://127.0.0.1:8770/demo#guide)，对照两条 SQL | 任一启动方式，无需登录或密钥 |
| 训练并下载第一个分类器 | 点「新建训练」，用[内置二分类样例](#第一次训练)跑 4 轮 | 启用训练服务，CPU 即可 |
| 拖拽编排海豚工作流 | 在「数据准备 → ETL 工作流与批次」打开[原生工作流画布](docs/etl.md#studio)，设计、发布、定时和查看实例 | 本机管理员，隔离的海豚 Worker |
| 从 PostgreSQL 接入一批数据 | 在「数据批次」[绑定两步订单流程](docs/etl.md#delivery)，按日抽取或接收定时输出，核对快照后用于训练或出题 | 完整工作台管理员，可选 ETL 服务 |
| 用表格自动选模 | 在[表格处理](#用客户流失数据试跑-automl)清洗数据并比较候选算法 | 启用训练服务，可用内置样例或 CSV、XLSX |
| 比较大模型 | [试跑一道题](#第一次评测)，再用[业务场景](#用自己的业务场景比较模型)或[官方题集](#评测任务)对比 | 可调用的模型接口，按服务商规则计费 |

### 在工作台里找到入口

「首页」和「报告」可以直接打开。其余功能按数据、训练、评测、运维和系统分组。悬停查看子菜单，点击固定，按 Esc 收起。点击 Logo 下方的按钮可展开侧栏，查看完整组名和最近实验。底部四个图标依次打开使用引导、切换语言、打开账号菜单和访问 GitHub。

完整工作台管理员可管理成员、调度训练队列并发起评测。训练成员共享算力，只能访问自己的训练数据、任务、模型和验证报告。

![工作台首页的最近任务、算力概览和常用工具](docs/screenshots/workspace-home.png)

### 用同一批订单做训练和评测

在可选的[海豚演示环境](docs/etl.md#studio)中，完整工作台管理员可以从「数据 → ETL 工作流与批次」打开 DolphinScheduler 原生画布。演示需要隔离的 Worker，基础部署默认关闭此入口的原生编辑功能。

[![在海豚原生画布上编排订单处理流程](docs/screenshots/etl-canvas.png)](docs/etl.md#studio)

上图展示如何连接分支。要直接跑通交付流程，可用[预置的两步流程](docs/etl.md#delivery) `orders_with_amount`。SeaTunnel 从 PostgreSQL 读取 120 行合成订单，计算金额并交付 7 列快照。进入「数据批次」核对业务日期、实例和预览，再选择「保存为训练集」或「创建题集草稿」。两条路径可以复用同一份快照。

## 本机启动

在登录页右上角点击 **English** 或 **中文**，也可以点击工作台侧栏底部的语言图标。也可以从「系统设置」切换。默认使用简体中文，同一浏览器会记住选择并同步到同一站点的其他标签页。切换语言会保留表单输入、题目和对话原文。

### Docker Compose

准备好 Git 和 Docker Compose v2。首次使用先获取源码，已有本地仓库可直接进入仓库根目录。

```sh
git clone https://github.com/DingweiLiu0103/data-forge.git
cd data-forge
```

**升级已有工作区**时请先[核对项目名、备份和数据卷](docs/docker.md#upgrade-dataforge)。旧默认项目继续使用 `-p dab-lab`，避免切换到空卷。

以下命令**二选一**，默认项目名为 `data-forge`，浏览器入口相同。

**模型训练和评测**　启动 Web 服务和 CPU 训练进程。内置训练样例无需模型密钥。

```sh
docker compose -f compose.yaml -f compose.training.yaml up -d --build --wait
```

**仅使用评测功能**　基础镜像已包含 DeepSeek Harness。

```sh
docker compose up -d --build --wait
```

首次启动后，在本机终端读取一次性初始化码，打开[工作台首页](http://127.0.0.1:8770/)，粘贴初始化码并设置管理员账号。已有工作区直接登录。

```sh
docker compose exec web cat /var/lib/dab/setup-code.txt
```

- **升级已有工作区**　沿用原项目名、端口和配置文件组合。维护训练服务时也要带上 `-f compose.yaml -f compose.training.yaml`。备份时保留 `workspace`、`model-keys` 和启用训练后新增的 `training` 卷。[部署和备份](docs/docker.md)
- **在 Linux 服务器上访问**　默认端口只对本机开放。可用 SSH 转发，或配置 `DATAFORGE_PLATFORM_ORIGIN` 和 HTTPS 反向代理。启用 NVIDIA GPU 时，用 `DATAFORGE_GPU_ID` 选择设备并叠加 `compose.gpu.yaml`。完整命令和设备自检见[服务器部署指南](docs/training.md)。当前回归已覆盖 CPU 训练，GPU 仍需在目标主机验收。

### Windows 原生启动

以下命令启动评测服务。需要在 Windows 上训练时，请使用上面的 [Docker Compose 配置](#docker-compose)。

准备好 **Windows、Python 3.12 和 Git**。内嵌评测助手还需 **Node.js 24**，只用传统评测流程可跳过 npm 安装步骤。在 PowerShell 中运行以下命令。首次试跑使用内置 SQLite 数据，无需下载完整题库。

```powershell
git clone https://github.com/DingweiLiu0103/data-forge.git
Set-Location data-forge
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci --prefix agent-runtime --omit=dev --ignore-scripts --no-fund --no-audit
.\.venv\Scripts\python.exe start.py
```

打开 [http://127.0.0.1:8770](http://127.0.0.1:8770)。首次访问时，在「设置管理员」中选择 `.runtime/official-v6/setup-code.txt`，创建本机账号和密码。设置成功后，应用会删除这个一次性文件。

以后在仓库根目录执行最后一行即可。端口被占用时，在命令末尾加上 `--port 8771`。如果已激活虚拟环境，也可以运行 `.\start.ps1`。

## 第一次训练

启动带训练服务的工作台后，可以用内置样例跑通流程，无需模型密钥、外部数据或 GPU。

1. 在首页点「新建训练」，填写任务名，选择「分类」下的「逻辑回归」和「内置样例 · 数值二分类」。
2. 点「检查训练数据」核对样本分布。计算设备选 CPU，训练轮数设为 4，保留默认学习率，点击「提交训练」。
3. 打开「训练任务」查看损失和验证准确率。内置样例共 600 条，按类别划分为 480 条训练样本和 120 条验证样本。
4. 在「已训练模型」下载最后一轮的 `.pt` 权重。点击「验证报告」查看各类别的精确率、召回率和 F1，点击「导出指标」保存含混淆矩阵的 JSON。[查看报告截图](docs/screenshots/training-validation.png)

### 用客户流失数据试跑 AutoML

1. 打开「数据准备 → [表格处理](docs/training.md#表格处理)」，选择「示例 · 客户流失分类」，点「分析数据」。原表共 303 行，其中有 3 行重复，部分消费金额为空。
2. 进入「清洗与特征」，将「客户流失」设为分类目标，排除客户编号。可点「添加特征」，用消费金额除以订单数得到客单价。点「生成处理预览」，核对保留行数和字段。
3. 点「保存并进入自动选模」另存数据版本，原表保持不变。填写任务名，优化指标选「宏平均 F1」，保留推荐算法组合。点「预览搜索计划」检查预算和拟合次数，确认后点「开始自动选模」。
4. 在「训练任务」查看排行榜。AutoML 按训练集内 3 折或 5 折的平均分选出最佳配置，再用整个训练集重新拟合。**最终留出集只用于评估最佳模型，不参与排名。** [搜索策略与指标](docs/training.md#automl-自动选模)

| 检查字段分布和相关性 | 对照交叉验证排名与最终留出成绩 |
| :---: | :---: |
| [![客户流失示例的字段分析](docs/screenshots/training-workbench.png)](docs/screenshots/training-workbench.png) | [![AutoML 排行榜和最佳配置](docs/screenshots/training-automl-results.png)](docs/screenshots/training-automl-results.png) |

AutoML 支持表格分类和回归，每类各有 28 种算法。上传自己的 Excel 文件时，请使用 `.xlsx` 格式，工作台只读第一张工作表（最多 4 MiB、5,000 行、40 列）。同一客户有多行记录时，可指定客户编号为分组列，让同一客户的记录始终分在同一侧。

### 选择算法和输入格式

[算法库](docs/screenshots/training-algorithms-text.png)提供 **104 个任务与算法组合**。按任务、数据类型和框架筛选，在「运行环境」列核对 CPU 或 GPU 支持，点「使用此算法」进入训练配置。分类 47 个，回归 35 个，聚类 7 个，降维 7 个，异常检测 5 个，单目标检测、二值分割和多任务分类各 1 个。同一种方法在分类和回归下分别计数。[算法清单与数据格式](docs/training.md#算法和输入格式)

| 数据 | 可选方法举例 | 输入格式 |
| --- | --- | --- |
| 表格分类或回归 | 线性模型、SVM、随机森林、投票与堆叠、XGBoost、LightGBM、CatBoost、MLP、表格残差网络、特征 Transformer | UTF-8 CSV，末列为类别或连续目标 |
| 序列分类或回归 | RNN、LSTM、BiLSTM、GRU、一维卷积、TCN、Transformer | 每行一个窗口，按时间排列数值，末列为目标 |
| 文本分类 | TF-IDF 配合朴素贝叶斯、线性 SVM 或逻辑回归，TextCNN、双向 GRU、Transformer | 两列 CSV，文本和类别 |
| 图像分类 | CNN、残差网络、深度可分离卷积、ViT | ZIP，按类别建目录，如 `猫/001.jpg` |
| 无标签表格 | K-Means、DBSCAN、高斯混合、PCA、自编码器、孤立森林、LOF、单类 SVM | CSV，仅保留特征列 |

「训练数据集」可保存 16 MiB 以内的 CSV 或 ZIP。分类要求 2–50 类，每类至少 5 个样本。表格可以选择填补空值与编码类别。随机划分的分类与回归可以加做 3 折或 5 折交叉验证。

要自定义 MLP 或 CNN，可打开「小模型训练 → [网络结构设计](docs/training.md#编辑网络结构)」，拖动组件、调整维度、创建并行分支，或把层右侧的「＋」拖到后续层创建跳连。切换「[张量视图](docs/screenshots/model-tensors.png)」查看每层输出尺寸和元素数。点「手动训练」核对数据和设备后再提交。已有任务可从「复用配置 → 拖拽编辑」进入。

### 比较模型和独立测试

- **同批比较**　可[同批提交](docs/training.md#同批训练与比较)一个基线和最多两个候选，使用相同的数据和划分。分类报告含逐类指标、混淆矩阵、ROC AUC 和平均精度 AP。
- **独立测试**　在「验证报告 → [独立测试集评估](docs/training.md#划分与验证)」选择另备的数据。请自行核对特征顺序、目标列和样本来源，当前检查可能漏掉部分重复样本或目标列错配。测试结果临时保留 **10 分钟**，请及时导出。
- **离线预测**　可[下载模型在 CPU 上预测](docs/training.md#复用权重)。模型文件可能包含训练特征，请妥善保管。

首页下方的「报告中心」分别显示小模型验证和大模型实验。大模型连接需要独立的 API 服务。

## 第一次评测

**两个模型总分都是 50%，该怎么选？** [本机启动](#本机启动)后，花一分钟[跟着示例读报告](http://127.0.0.1:8770/demo#guide)。从得分图找到退步的 3 道题，再对照同一道题的 SQL 和答案，看看哪个模型把未付款订单算了进去。全程无需账号或密钥。

### 用一道题验证评测流程

1. 打开「大模型评测 → 模型连接 → 添加模型」，选择[预置供应商或自定义接口](docs/usage.md#模型供应商)，填写模型 ID 和密钥后保存。
2. 在「实验记录」选择一个入口。首次评测点「试跑一道示例题」。已有实验时点「新建实验 → 数据集评测」，切换到「快速评测」，在「选择题集」点「Retail · 管线自测」。
3. 核对只选了一个模型和一道 `revenue` 题，评测方式为 **Single-Pass SQL**，每题运行 **1 次**。点「开始运行」。
4. 在「实验记录」中点击实验名称，查看模型生成的 SQL 和判分结果。这道题要求汇总所有已付款订单的金额，正确答案是 **470**。

> 「测试连接」和运行实验会向所选接口发送请求，可能产生费用。上面的单题示例只需一次模型调用。若提交时断网，请在同一标签页打开「实验记录 → 查询原提交」，避免重复计费。

### 和评测助手对话

从首页或侧栏打开[使用引导](docs/usage.md#使用引导)，学习连接模型、构建题集、向助手提问或试跑一道题。启用训练后还可使用「训练一个模型」引导。助手里的「试填示例，不发送」可以先帮你写好一条可编辑的需求。

打开[评测助手](http://127.0.0.1:8770/#assistant)，选择一个支持工具调用的模型。还没配置模型时，点击「配置模型」，保存后可继续编辑消息。例如，发送「帮我为售后工单分流设计 6 道可评分的题，覆盖多重诉求。先让我核对答案，再比较模型 A 和 B」。也可上传 CSV、Excel 或导入同事分享的场景包。发布和启动实验前会列出待确认内容。

在输入框键入 `/` 选择常用任务，键入 `@` 引用题集、模型或实验。题集详情里的「让助手设计评测」和报告里的「助手解读」也能直接带入相关记录。发送前可以修改或移除引用。

平台内嵌官方 DeepSeek Harness 的对话循环，并复用其 Web 端的流式 Markdown、工具步骤、输入菜单和滚动交互。已有智能体可以通过「接入智能体」使用同一套工具。支持 MCP、HTTP 和按授权下载的 OpenAPI 定义。[权限、费用与可运行示例](docs/agents.md)

报告中的「针对弱项补题」会先列出可复查的题目。选择参考范围和追加题数，创建场景副本，再检查并发送给助手。发布前可用[独立验题](docs/scenarios.md#发布前独立验题)发现答案分歧。复测会沿用原模型和实验参数，报告支持单独提高输出上限复跑截断题。旧题集和成绩保留。[补题与复测](docs/usage.md#从报告补题复测)

![评测助手与草稿发布确认](docs/screenshots/assistant-draft.png)

## 用自己的业务场景比较模型

在「实验记录 → 快捷操作」选择「发起模型对比」，选定题集、基线和候选模型，核对调用上限后点「确认运行」。只接入一个模型也能先试跑。「对比已有实验」用于查看历史成绩。尚未提交的配置可从「模板与草稿」逐份恢复。[快速评测和实验模板](docs/usage.md#快速评测和实验模板)

打开「评测题集 → AI 构建题集」写下场景。可以直接做文本分类、信息提取和规则计算，也能上传 CSV / Excel，或者让 AI 生成一张虚构数据表。点击「试用完整样例」可以无需密钥先体验编题、核对和发布。

出题可使用已配置的外部模型，也可选用 [DeepSeek Harness 接入](docs/scenarios.md#选用-deepseek-harness)。文本题由人核对标准答案，表格题由工作台执行只读参考 SQL 算出答案。核对后点「发布并选模型」，用同一题集对比多个模型的正确率、耗时和费用。[从工单分流到双模型对比的完整示例](docs/scenarios.md)

![AI 辅助构建售后工单题集，逐题核对标签与评分方式](docs/screenshots/scenario-review.png)

## 评测任务

**一次实际试跑**使用同一模型在两个数据库各选一题，每题跑两次。Single-Pass SQL 两次尝试跨库 JOIN 均失败，合计通过 2/4 次，平均 12.0 秒，共用 7,981 Token。可分步查库、使用受限 Python 的 ReAct 通过 3/4 次，平均 20.9 秒，共用 118,620 Token。样本很小，工具权限也有差异。[查看原始条件和三种架构的记录](docs/baseline.md#早期双库子集验证)

| 任务 | 可以比较什么 | 数据或接口要求 |
| --- | --- | --- |
| [官方 DAB](official/README.md) | 同一组题上，一次生成 SQL、多轮查询和先规划再执行的得分差异 | 可从[双库试跑 6 题](docs/usage.md#选择-dab-题集)开始，运行数据库按需接入 |
| [中文发票 OCR](docs/usage.md#中文发票识别) | 整票通过率、逐字段错误、原图标注修订、同模型两版提示词的差异 | 拖入 PDF 或图片，手填答案或读取 Excel / JSON，运行时将整份票据发给视觉模型 |
| [AI 场景题集](docs/scenarios.md) | 比较业务文本处理、结构化输出、表格查询和聚合能力 | 文字描述、CSV / XLSX 或虚构数据。可导出场景包给同事 |
| [自定义数据](docs/usage.md#自定义数据) | 模型在自己业务数据上的表现 | 导入 JSON，可按精确匹配、数值或集合判分 |
| [并发性能](docs/usage.md#并发性能测试) | 长短上下文下的 P50 / P95 / P99 延迟、成功率、吞吐量和并发建议 | 接口需支持流式 Chat Completions 和 `stream_options.include_usage` |

「题集预设」包括双库试跑 6 题、文件型 17 题、榜单 54 题和仓库全题集 104 题。范围相同仍需核对工具权限、提示和评测配置。完整 DAB 数据下载约 13.6 GB，解压和恢复数据库还需额外空间。数据就绪后，**ReAct** 和 **Plan-and-Execute** 可覆盖全部 104 题。**Single-Pass SQL** 支持其中 53 道不依赖 MongoDB 的题。比较三种架构时，请从这 53 题中选择同一组题。

| 按来源和能力筛选数据集 | 对比长短上下文的并发性能 |
| :---: | :---: |
| [![数据集目录中的已发布场景、最近使用的题集和官方数据库状态](docs/screenshots/datasets.png)](docs/screenshots/datasets.png) | [![不同并发数下的单请求耗时、总耗时、吞吐量和输出速度](docs/screenshots/concurrency.png)](docs/screenshots/concurrency.png) |

## 读懂对比报告

示例报告中，两个模型得分相同。点开「3 负」里的第一题，可以看到候选模型少写了 `paid = 1`，把未付款订单也算进总额，答案从 60 变成了 105。运行 `python -m dataforge.reports.demo exports/DataForge-demo.html` 可生成一份能离线点击的示例。

![逐题对照，两侧同时展示第 5 次试验的答案与首次出现差异的 SQL](docs/screenshots/paired-trial.png)

在「实验记录」中点击「报告」，从总分切换到「数据集」，就能看到每个模型擅长哪些任务。下图的模拟实验包含 **24 题 × 3 个模型 × 每题 5 次 = 360 次试验**。Demo-32B 总分最高（81.7%），而在「订单汇总」上，Demo-14B 以 93.3% 领先。

![深色模式下的 ReAct 对比报告，按订单汇总、库存分析、门店排名和客户留存展示三个示例模型的 Pass@1](docs/screenshots/report.png)

- **Pass@1** 先对同一题的多次得分取平均，再对每个数据集内的题目取平均，最后对各数据集等权平均。[查看统计方法](docs/usage.md#架构和统计方法)
- 对比[思考模式](docs/usage.md#思考模式对比)时，可同时查看通过率、耗时和 Token 用量。配置单价且接口返回完整用量后，报告还会显示费用。
- 点击「引入历史成绩」可对比往期实验。工作台只在所有模型均已完成判分的共同题目上重算成绩，无需再次调用模型。[查看对比条件](docs/usage.md#在报告里比较其他模型)
- 从「逐题对比」筛出退步、答错或运行异常的题，按重复序号核对两侧工具调用。可勾选题目发起独立的诊断复跑，原始成绩保持不变。
- 「分享摘要 HTML」只保留匿名汇总，「分析 JSON」用于本地分析。可用 `check_report.py` 按关键题、得分和成本规则做离线检查。图表可导出 SVG、600 dpi PNG 或打印为 PDF。[离线导出和复核](docs/usage.md#离线导出和复核)

## 数据集来源与致谢

感谢 [ucbepic/DataAgentBench](https://github.com/ucbepic/DataAgentBench) 团队公开 DAB 数据集、题目、参考答案和验证器。DataForge 使用[固定版本](https://github.com/ucbepic/DataAgentBench/tree/bf0751f801daf90ccf8bcc2b7910313a5e66e4f6)进行评测，数据来源和校验方式见[题库说明](official/README.md)。中文发票 OCR 使用单独导入的票据，成绩独立计算。

如果你的研究使用了 DAB 数据集，请引用原论文 [Can AI Agents Answer Your Data Questions? A Benchmark for Data Agents](https://arxiv.org/abs/2603.20576)。

## 本地数据与隐私

默认运行目录为 `.runtime/official-v6/`，可用 `DATAFORGE_DATA_DIR` 切换。每个运行中的服务应使用独立目录。[账号恢复和备份](docs/usage.md#登录与管理)与[外部数据库目录配置](docs/usage.md#准备完整题库)见使用指南。

新安装的 Qwen4 示例指向 `http://127.0.0.1:8000/v1`。Docker 容器中的 `127.0.0.1` 指向容器自身。若模型运行在宿主机上，请按[容器接入说明](docs/docker.md#接入模型和数据)调整地址。已有连接保持原样，请在「模型连接」核对地址和模型 ID。可用 `--configure-key` 为默认连接配置密钥。

生成题目时会发送场景说明和当前出题材料，点击「预览发送内容」可核对范围。业务表格默认只附列名、类型和行数。正式评测时模型会收到任务所需的输入，包括查询结果或票据图片。请只使用获准处理这些数据的接口。请勿将密钥、真实票据、运行库或含敏感信息的导出文件提交到仓库。

当前标签页会暂存未提交的场景文字、实验配置和报告阅读位置。退出登录会清除这些暂存。主动保存的实验模板会留在当前浏览器，包含模板名称、模型和题目编号及常规参数。模板不含 API Key、文件、题目正文或自定义提示词。共用设备时，请从「实验模板与草稿」删除不再使用的配置。

## 开发与反馈

单元测试使用临时目录和模拟模型。完整检查需要 **Node.js**，全算法训练测试在训练容器内执行。已安装 Docker 和 Playwright 时，可用 `node tests/training_smoke.cjs` 在隔离工作区验证五类任务、成员配额、模型对比与下载。详见[集成测试](docs/development.md#docker-与-deepseek-harness-集成测试)。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

<details>
<summary>查看源码目录</summary>

| 目录 | 内容 |
| --- | --- |
| [static/](static/) | 前端页面、样式和交互 |
| [dataforge/web/](dataforge/web/) | HTTP 接口、登录和静态资源 |
| [dataforge/training/](dataforge/training/) | 训练数据校验、任务队列、模型训练、验证、离线预测和设备监控 |
| [dataforge/evaluation/](dataforge/evaluation/) | 实验配置、并发调度和判分 |
| [dataforge/models/](dataforge/models/) | 模型供应商、连接和思考参数 |
| [dataforge/datasets/](dataforge/datasets/) | 题库、数据库查询和 OCR |
| [dataforge/reports/](dataforge/reports/) | 统计分析、历史对比和离线复核 |
| [provision/](provision/) | 数据准备与导入 |
| [tests/](tests/) | 回归测试与合成样本 |

</details>

[开发指南](docs/development.md) · [回归检查](docs/development.md#回归检查) · [历史验证记录](docs/baseline.md) · [提交问题](https://github.com/DingweiLiu0103/data-forge/issues)

## 许可证

本版本的原创代码和文档采用 [DataForge 非商业许可证 1.0](LICENSE)。中文正文为准，文件内附英文译文。

| 使用场景 | 授权要求 |
| --- | --- |
| 个人自学、验证算法，或开展非商业科研、复现实验 | 可按许可证免费使用、修改和分享。分享时须保留许可和署名，标注修改 |
| 企业在内网做模型选型、内部研发测试、员工培训或业务分析 | 须事先取得书面许可，即使没有对外服务或单独收费 |
| 为商业产品训练或评测模型、提供托管平台或 API、交付客户项目、商业分发 | 须事先取得书面许可 |

**申请授权**　请通过 [DingweiLiu0103 的 GitHub 主页](https://github.com/DingweiLiu0103)公布的联系方式，说明使用主体、用途、部署方式和使用范围。商业使用须等到明确的书面许可后方可开始。

**历史版本与第三方材料**　此前已按 [MIT 许可](https://github.com/DingweiLiu0103/data-forge/blob/9cd0a4b8152e5f40fe58f9ff16dcb8dcecf21f6e/LICENSE)取得的权利不受影响。DeepSeek Harness 和相关依赖的声明见[运行时许可](agent-runtime/THIRD_PARTY_NOTICES.txt)和[浏览器组件许可](static/dsh-LICENSES.txt)。[Data Agent Benchmark 的数据集、题目和验证器](official/README.md)、[GitHub 图标](static/css/branding.css)及其他第三方材料仍适用各自的条款。
