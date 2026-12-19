<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/wordmark-dark.svg">
    <img src="docs/wordmark-light.svg" width="200" height="48" alt="DAB Lab">
  </picture>
</h1>
<p align="center">
  大模型数据分析与发票 OCR 评测工作台<br>
  让多个模型回答同一组题，逐题核对答案、工具调用、耗时和费用。<br>
  数据分析评测采用 <a href="https://github.com/ucbepic/DataAgentBench">Data Agent Benchmark（DAB）</a> 项目的 17 个数据集，共 104 道题。
</p>
<p align="center">
  <strong>中文</strong> · <a href="README_en.md">English</a>
</p>
<p align="center">
  <a href="#本机启动">快速开始</a> ·
  <a href="#评测任务">评测任务</a> ·
  <a href="#读懂对比报告">对比报告</a> ·
  <a href="docs/usage.md">使用与部署</a> ·
  <a href="docs/development.md">开发指南</a>
</p>

![DAB Lab 实验工作台，展示三种架构的运行进度、实验记录和报告入口](docs/screenshots/workspace.png)

<p align="center"><sub>本文截图使用模拟的模型名称、成绩和性能数据，仅用于演示工作台。</sub></p>

## 本机启动

准备好 **Windows、Python 3.12 和 Git**，在 PowerShell 中运行以下命令。首次试跑使用内置 SQLite 数据，无需下载完整题库。

```powershell
git clone https://github.com/DingweiLiu0103/DAB-Lab.git
Set-Location DAB-Lab
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe start.py
```

打开 [http://127.0.0.1:8770](http://127.0.0.1:8770)。首次访问时，在「设置管理员」中选择 `.runtime/official-v6/setup-code.txt`，创建本机账号和密码。设置成功后，应用会删除这个一次性文件。

以后在仓库根目录执行最后一行即可。端口被占用时，在命令末尾加上 `--port 8771`。如果已激活虚拟环境，也可以运行 `.\start.ps1`。

### 用一道题验证评测流程

1. 打开「模型连接 → 添加模型」，选择[预置供应商或自定义接口](docs/usage.md#模型供应商)，填写模型 ID 和密钥后保存。
2. 进入「新建实验 → 数据集评测」，只选一个模型，架构只选 **Single-Pass SQL**，重复次数设为 **1**。
3. 切换到「系统自测」，展开「Retail · 管线自测」的「选题」，只勾选 `revenue`，点击「开始运行」。
4. 在「实验记录」中点击实验名称，查看模型生成的 SQL 和判分结果。这道题要求汇总所有已付款订单的金额，正确答案是 **470**。

> 启动工作台无需调用模型。「测试连接」和运行实验会向所选接口发送请求，可能产生费用。上面的单题示例只需一次模型调用，ReAct 和 Plan-and-Execute 则可能多次调用模型。

## 评测任务

| 任务 | 可以比较什么 | 数据或接口要求 |
| --- | --- | --- |
| [官方 DAB](official/README.md) | 同一组题上，一次生成 SQL、多轮查询和先规划再执行的得分差异 | 仓库收录 17 个数据集共 104 题及验证器，需[另行准备运行数据库](docs/usage.md#准备完整题库) |
| [中文发票 OCR](docs/usage.md#中文发票识别) | 票种、号码、金额、日期的字段准确率和整票通过率 | 本机导入票据，选择 Direct LLM 将整份票据发给视觉模型 |
| [自定义数据](docs/usage.md#自定义数据) | 模型在自己业务数据上的表现 | 导入 JSON，可按精确匹配、数值或集合判分 |
| [并发性能](docs/usage.md#并发性能测试) | 长短上下文下的首 Token 等待时间、请求耗时和总吞吐量 | 接口需支持流式 Chat Completions 和 `stream_options.include_usage` |

完整 DAB 数据下载约 13.6 GB，解压和恢复数据库还需额外空间。数据就绪后，**ReAct** 和 **Plan-and-Execute** 可覆盖全部 104 题。**Single-Pass SQL** 支持其中 53 道不依赖 MongoDB 的题。比较三种架构时，请从这 53 题中选择同一组题。

| 按来源和能力筛选数据集 | 对比长短上下文的并发性能 |
| :---: | :---: |
| [![数据集目录中的官方 DAB 筛选结果和数据库状态](docs/screenshots/datasets.png)](docs/screenshots/datasets.png) | [![不同并发数下的单请求耗时、总耗时、吞吐量和输出速度](docs/screenshots/concurrency.png)](docs/screenshots/concurrency.png) |

## 读懂对比报告

在「实验记录」中点击「报告」，从总分切换到「数据集」，就能看到每个模型擅长哪些任务。下图的模拟实验包含 **24 题 × 3 个模型 × 每题 5 次 = 360 次试验**。Demo-32B 总分最高（81.7%），而在「订单汇总」上，Demo-14B 以 93.3% 领先。

![深色模式下的 ReAct 对比报告，按订单汇总、库存分析、门店排名和客户留存展示三个示例模型的 Pass@1](docs/screenshots/report.png)

- **Pass@1** 先对同一题的多次得分取平均，再对每个数据集内的题目取平均，最后对各数据集等权平均。[查看统计方法](docs/usage.md#架构和统计方法)
- 对比[思考模式](docs/usage.md#思考模式对比)时，可同时查看通过率、耗时和 Token 用量。配置单价且接口返回完整用量后，报告还会显示费用。
- 点击「引入历史成绩」可对比往期实验。工作台只在所有模型均已完成判分的共同题目上重算成绩，无需再次调用模型。[查看对比条件](docs/usage.md#在报告里比较其他模型)
- 打开试验详情可逐次核对模型输出和工具调用。报告支持导出 JSON，图表可导出 SVG、600 dpi PNG 或打印为 PDF。[离线导出和复核](docs/usage.md#离线导出和复核)

## 数据集来源与致谢

感谢 [ucbepic/DataAgentBench](https://github.com/ucbepic/DataAgentBench) 团队公开 DAB 数据集、题目、参考答案和验证器。DAB Lab 使用[固定版本](https://github.com/ucbepic/DataAgentBench/tree/bf0751f801daf90ccf8bcc2b7910313a5e66e4f6)进行评测，数据来源和校验方式见[题库说明](official/README.md)。中文发票 OCR 使用单独导入的票据，成绩独立计算。

如果你的研究使用了 DAB 数据集，请引用原论文 [Can AI Agents Answer Your Data Questions? A Benchmark for Data Agents](https://arxiv.org/abs/2603.20576)。

## 本地数据与隐私

默认运行目录为 `.runtime/official-v6/`，可用 `DAB_DATA_DIR` 切换。每个运行中的服务应使用独立目录。[账号恢复和备份](docs/usage.md#登录与管理)与[外部数据库目录配置](docs/usage.md#准备完整题库)见使用指南。

可用 `--configure-key` 为默认 Qwen4 连接配置密钥。默认地址使用 HTTP，仅适合可信网络。

模型会收到任务所需的输入，包括查询结果或票据图片。请只使用获准处理这些数据的接口。请勿将密钥、真实票据、运行库或含敏感信息的导出文件提交到仓库。

## 开发与反馈

完整测试需要 **Node.js**，使用临时目录和模拟模型。在已安装依赖的仓库根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

<details>
<summary>查看源码目录</summary>

| 目录 | 内容 |
| --- | --- |
| [static/](static/) | 前端页面、样式和交互 |
| [dab/web/](dab/web/) | HTTP 接口、登录和静态资源 |
| [dab/evaluation/](dab/evaluation/) | 实验配置、并发调度和判分 |
| [dab/models/](dab/models/) | 模型供应商、连接和思考参数 |
| [dab/datasets/](dab/datasets/) | 题库、数据库查询和 OCR |
| [dab/reports/](dab/reports/) | 统计分析、历史对比和离线复核 |
| [provision/](provision/) | 数据准备与导入 |
| [tests/](tests/) | 回归测试与合成样本 |

</details>

[开发指南](docs/development.md) · [回归检查](docs/development.md#回归检查) · [历史验证记录](docs/baseline.md) · [提交问题](https://github.com/DingweiLiu0103/DAB-Lab/issues)

## 许可证

DAB Lab 的原创代码采用 [MIT 许可证](LICENSE)。[Data Agent Benchmark 的数据集、题目和验证器](official/README.md)以及其他第三方材料仍受各自权利人的条款约束。
