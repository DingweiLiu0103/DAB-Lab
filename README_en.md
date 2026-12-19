<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/wordmark-dark.svg">
    <img src="docs/wordmark-light.svg" width="200" height="48" alt="DAB Lab">
  </picture>
</h1>
<p align="center">
  A local workbench for evaluating LLMs on data analysis and Chinese invoice OCR.<br>
  Give models the same questions and compare answers, tool calls, latency and cost.<br>
  Data analysis evaluations use 104 questions across 17 datasets from <a href="https://github.com/ucbepic/DataAgentBench">Data Agent Benchmark (DAB)</a>.
</p>
<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong>
</p>
<p align="center">
  <a href="#run-locally">Quick start</a> ·
  <a href="#evaluation-tasks">Evaluation tasks</a> ·
  <a href="#reading-a-comparison-report">Reports</a> ·
  <a href="docs/usage.md">Usage guide</a> ·
  <a href="docs/development.md">Development guide</a>
</p>

![Experiment dashboard with live progress across three architectures, past runs and links to reports](docs/screenshots/workspace.png)

<p align="center"><sub>All screenshots use simulated model names, scores and performance data.</sub></p>

## Run locally

Start with **Windows, Python 3.12 and Git**. Run these commands in PowerShell. The first example uses a built-in SQLite database, so you can skip the full benchmark download.

```powershell
git clone https://github.com/DingweiLiu0103/DAB-Lab.git
Set-Location DAB-Lab
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe start.py
```

Open [http://127.0.0.1:8770](http://127.0.0.1:8770). On the first visit, select `.runtime/official-v6/setup-code.txt` under **设置管理员** (Set up administrator) and create a local account and password. The app deletes the one-time code file after setup.

To start the app again, run the last command from the repository root. Append `--port 8771` if the default port is busy. With the virtual environment activated, you can also run `.\start.ps1`.

### Run your first question

The interface and detailed guides are in Chinese. The steps below include the labels you’ll see on screen.

1. Open **模型连接 → 添加模型** (Model connections → Add model). Choose a [provider or custom endpoint](docs/usage.md#模型供应商), enter the model ID and API key, then save.
2. Go to **新建实验 → 数据集评测** (New experiment → Dataset evaluation). Choose one model, select only **Single-Pass SQL** and set the repeat count to **1**.
3. Under **系统自测** (Self-test), open **选题** (Select questions) for **Retail · 管线自测**. Select only `revenue` and click **开始运行** (Start).
4. Open the run by name under **实验记录** (Experiments). Inspect the generated SQL and grade. The question asks for the sum of all paid orders. The expected answer is **470**.

> Starting the workbench makes no model calls. Testing a connection or running an experiment sends requests to the selected endpoint and may incur charges. This example makes one model call. ReAct and Plan-and-Execute can make several calls per trial.

## Evaluation tasks

| Task | What you can compare | Requirements |
| --- | --- | --- |
| [Official DAB questions](official/README.md) | Single-pass SQL generation, iterative queries and planning before execution on the same questions | The repository includes 104 questions across 17 datasets and their verifiers. [Set up the databases separately](docs/usage.md#准备完整题库). |
| [Chinese invoice OCR](docs/usage.md#中文发票识别) | Accuracy by field (type, number, amount and date) and exact matches across all four fields | Import samples locally. Direct LLM sends all pages of an invoice to a vision model in a single request. |
| [Custom datasets](docs/usage.md#自定义数据) | Answers on your own data | Import JSON with exact, numeric or set-based grading. |
| [Concurrency tests](docs/usage.md#并发性能测试) | Time to first token, request latency and throughput for short and long inputs | The endpoint must support streaming Chat Completions and `stream_options.include_usage`. |

The full DAB download is about 13.6 GB. Allow extra space to unpack the files and restore the databases. **ReAct** and **Plan-and-Execute** support all 104 questions once the databases are ready. For a three-way comparison, use the same selection from the 53 questions that **Single-Pass SQL** supports. These questions have no MongoDB dependencies.

| Filter datasets by source and capability | Compare concurrency across context lengths |
| :---: | :---: |
| [![Filtered DAB datasets and database readiness](docs/screenshots/datasets.png)](docs/screenshots/datasets.png) | [![Request latency, total duration, throughput and output speed at different concurrency levels](docs/screenshots/concurrency.png)](docs/screenshots/concurrency.png) |

## Reading a comparison report

Open **报告** (Report) from the experiment list and switch from the overall score to **数据集** (Datasets). In this simulated run, **24 questions × 3 models × 5 repetitions = 360 trials**. Demo-32B leads overall at 81.7%, while Demo-14B scores highest on order aggregation (订单汇总) at 93.3%.

![Dark mode report comparing ReAct Pass@1 for three demo models across order aggregation, inventory analysis, store ranking and customer retention](docs/screenshots/report.png)

- **Pass@1** averages repeated scores for each question, then weights questions equally within each dataset and datasets equally in the overall score. [Scoring method](docs/usage.md#架构和统计方法)
- Compare [reasoning settings](docs/usage.md#思考模式对比) by pass rate, latency and token usage. The report also shows costs when you configure prices and the provider returns complete usage data.
- **引入历史成绩** (Add historical results) recalculates scores on shared questions with complete grades for all selected models. It makes no new model calls. [Comparison criteria](docs/usage.md#在报告里比较其他模型)
- **Trial details** show model responses and tool calls. Export the report as JSON, save charts as SVG or 600 dpi PNG, or print to PDF. [Offline export and verification](docs/usage.md#离线导出和复核)

## Dataset credits

Thanks to the [ucbepic/DataAgentBench](https://github.com/ucbepic/DataAgentBench) team for publishing the DAB datasets, questions, reference answers and verifiers. DAB Lab uses a [pinned revision](https://github.com/ucbepic/DataAgentBench/tree/bf0751f801daf90ccf8bcc2b7910313a5e66e4f6). See [data provenance and verification](official/README.md) for details. Chinese invoice OCR uses separately imported samples and is scored independently.

If you use DAB in your research, please cite the original paper, [Can AI Agents Answer Your Data Questions? A Benchmark for Data Agents](https://arxiv.org/abs/2603.20576).

## Local data and privacy

The runtime directory defaults to `.runtime/official-v6/`. Override it with `DAB_DATA_DIR` and give each running server its own directory. See [account recovery and backups](docs/usage.md#登录与管理) and [external database configuration](docs/usage.md#准备完整题库).

Use `--configure-key` to set a key for the default Qwen4 connection. Its default address uses HTTP. Only use it on a trusted network.

Model requests can include query results or invoice images. Choose an endpoint authorized to process that data. Keep secrets, real invoices, runtime databases and sensitive exports out of version control.

## Development and feedback

The full test suite requires **Node.js** and uses temporary directories and mock models. After installing the Python dependencies, run the following command from the repository root.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

<details>
<summary>Browse the source tree</summary>

| Directory | Contents |
| --- | --- |
| [static/](static/) | Browser UI, styles and interactions |
| [dab/web/](dab/web/) | HTTP API, authentication and static assets |
| [dab/evaluation/](dab/evaluation/) | Experiment configuration, scheduling and grading |
| [dab/models/](dab/models/) | Providers, connections and reasoning parameters |
| [dab/datasets/](dab/datasets/) | Question banks, database queries and OCR |
| [dab/reports/](dab/reports/) | Statistics, historical comparisons and offline review |
| [provision/](provision/) | Data setup and imports |
| [tests/](tests/) | Regression tests and synthetic fixtures |

</details>

[Development guide](docs/development.md) · [Running tests](docs/development.md#回归检查) · [Historical verification records](docs/baseline.md) · [Report an issue](https://github.com/DingweiLiu0103/DAB-Lab/issues)

## License

DAB Lab’s original code is available under the [MIT License](LICENSE). [Data Agent Benchmark datasets, questions and verifiers](official/README.md) and other third-party materials remain subject to their respective owners’ terms.
