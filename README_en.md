<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/wordmark-dark.svg">
    <img src="docs/wordmark-light.svg" width="200" height="48" alt="DataForge">
  </picture>
</h1>
<p align="center">
  <strong>Unified Data & AI Platform</strong><br>
  Turn a data snapshot into a training set or an evaluation dataset. Compare small models with AutoML and inspect LLM answers, latency and cost question by question.<br>
  <a href="https://github.com/ucbepic/DataAgentBench">DAB</a> leaderboard set · 54 questions in 12 datasets · full pinned repository · 104 questions in 17 datasets
</p>
<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong> · <a href="https://github.com/DingweiLiu0103/data-forge/releases/latest">Latest release and upgrade notes</a>
</p>
<p align="center">
  <a href="#run-locally">Quick start</a> ·
  <a href="#train-your-first-classifier">Train a classifier</a> ·
  <a href="#try-automl-on-customer-churn">AutoML</a> ·
  <a href="#run-your-first-evaluation">Evaluate an LLM</a> ·
  <a href="#reading-a-comparison-report">Reports</a> ·
  <a href="docs/docker.md">Docker</a> ·
  <a href="docs/etl.md">DolphinScheduler and SeaTunnel</a> ·
  <a href="docs/training.md">Linux and GPU training</a> ·
  <a href="docs/agents.md">Assistant and tool API</a> ·
  <a href="docs/usage.md">Usage guide</a> ·
  <a href="docs/development.md">Development guide</a> ·
  <a href="TODO.md">Roadmap and test results</a>
</p>

> **License** — Personal noncommercial learning and noncommercial scientific research are free. Commercial use, including internal business use, requires prior written permission from DingweiLiu0103. [Terms and permission requests](#license)

| Goal | Where to start after launch | Requirements |
| --- | --- | --- |
| Investigate a tie between two models | Follow the [guided demo](http://127.0.0.1:8770/demo#guide) and compare their SQL | Any setup, no login or API key |
| Train and download a classifier | Click **New training job** and run the [binary classification sample](#train-your-first-classifier) for four epochs | Training worker on CPU |
| Design a DolphinScheduler workflow | Open **Data preparation → ETL workflows & batches** and use the [embedded project console](docs/etl.md#studio) to connect tasks, publish workflows, schedule runs and inspect instances | Local administrator and isolated workers |
| Import a PostgreSQL batch | Open **Data batches** and [bind the two-stage orders workflow](docs/etl.md#delivery). Collect manual or scheduled output for training or a question set draft | Full workspace administrator and optional ETL services |
| Select a model for a table | [Prepare the data and run AutoML](#try-automl-on-customer-churn) | Training worker and a sample, CSV or XLSX file |
| Compare LLMs | [Try one question](#run-your-first-evaluation), then use [your own scenarios](#build-a-dataset-for-your-team) or [benchmark tasks](#evaluation-tasks) | A model endpoint, which may incur charges |

### Find your way around

Home and Reports open directly. The remaining pages are grouped under Data, Train, Eval, Ops and System. Hover to preview a menu, click to keep it open or press Esc to close it. Expand the sidebar below the logo to see full group names and recent experiments. The four icons at the bottom open the guide, switch languages, open your account menu and take you to GitHub.

In the full workspace, the administrator manages members, schedules training and runs evaluations. Training members share compute and can only access their own training data, jobs, models and validation reports.

![Dashboard showing recent jobs, compute usage and shortcuts](docs/screenshots/workspace-home.png)

### Use one batch for training and evaluation

In the optional [DolphinScheduler sandbox](docs/etl.md#studio), a full workspace administrator can open **Data → ETL workflows & batches** to edit workflows in the native canvas. This requires isolated workers. The default deployment leaves the native editor disabled.

[![A branching order workflow in the embedded DolphinScheduler canvas](docs/screenshots/etl-canvas.png)](docs/etl.md#studio)

The canvas above illustrates branching. For a runnable example, use the [two-stage workflow](docs/etl.md#delivery) `orders_with_amount`. SeaTunnel reads 120 synthetic PostgreSQL orders and calculates the order amounts. Open **Data batches** to check the business date, workflow instance and seven-column preview. Both **Save as training dataset** and **Create dataset draft** can use the same snapshot.

## Run locally

Select **English** or **中文** at the top right of the sign-in page, or use the language icon at the bottom of the sidebar. The default is Simplified Chinese. You can also switch in **System settings**. Your browser remembers the choice and shares it across tabs on the same site. Form entries, questions and conversations keep their original text.

### Docker Compose

Install Git and Docker Compose v2. Clone the repository if needed, or open the root directory of your existing checkout.

```sh
git clone https://github.com/DingweiLiu0103/data-forge.git
cd data-forge
```

**Upgrading an existing workspace?** Keep the previous Compose project name (for example, `-p dab-lab`) and back up its volumes before upgrading. The new default points to separate volumes. See the [migration guide](docs/docker.md#upgrade-dataforge).

Choose **one** of the following commands. Both configurations use the same web interface and the default Compose project `data-forge`.

**Training and evaluation** — Start the web service and CPU worker with Docker Compose v2.

```sh
docker compose -f compose.yaml -f compose.training.yaml up -d --build --wait
```

**Evaluation only** — The base image includes DeepSeek Harness.

```sh
docker compose up -d --build --wait
```

For a new workspace, read the one-time setup code in your terminal, open [DataForge](http://127.0.0.1:8770/) and create the administrator account. Existing users can sign in directly.

```sh
docker compose exec web cat /var/lib/dab/setup-code.txt
```

- **Upgrades** — Keep the project name, port and Compose files. Include `-f compose.yaml -f compose.training.yaml` when managing the training worker. Back up `workspace`, `model-keys` and, when training is enabled, `training`. [Deployment and backups](docs/docker.md)
- **Linux servers** — The default port binds to loopback. Use SSH forwarding or configure `DATAFORGE_PLATFORM_ORIGIN` with an HTTPS reverse proxy. For an NVIDIA GPU, select a device with `DATAFORGE_GPU_ID` and add `compose.gpu.yaml`. Follow the [server deployment guide](docs/training.md) to check the device. CPU training has passed end-to-end tests. GPU execution still needs verification on a target host.

### Windows and Python

The commands below start the evaluation service. For training on Windows, use the [Docker Compose setup](#docker-compose) above.

Start with **Windows, Python 3.12 and Git**. The embedded assistant also requires **Node.js 24**. You can skip the npm step for the regular evaluation UI. Run these commands in PowerShell. The first example uses a built-in SQLite database, so you can skip the full benchmark download.

```powershell
git clone https://github.com/DingweiLiu0103/data-forge.git
Set-Location data-forge
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci --prefix agent-runtime --omit=dev --ignore-scripts --no-fund --no-audit
.\.venv\Scripts\python.exe start.py
```

Open [http://127.0.0.1:8770](http://127.0.0.1:8770). On the first visit, select `.runtime/official-v6/setup-code.txt` under **Set up administrator** and create a local account and password. The app deletes the one-time code file after setup.

To start the app again, run the last command from the repository root. Append `--port 8771` if the default port is busy. With the virtual environment activated, you can also run `.\start.ps1`.

## Train your first classifier

With the worker enabled you can use the built-in sample without a model API key, an external dataset or a GPU.

1. Click **New training job** on the dashboard, name the job and select **Classification → Logistic regression** and **Built-in sample · Binary classification**.
2. Click **Check training data** to inspect the split. Choose CPU, set the epoch count to 4, keep the default learning rate and click **Submit training job**.
3. Open **Training jobs** to check loss and validation accuracy. The built-in sample has 480 training rows and 120 validation rows, split by class.
4. Download the final epoch’s `.pt` weights under **Trained models**. The [validation report](docs/screenshots/training-validation.png) shows precision, recall and F1 by class. Click **Export Indicators** to export JSON with the confusion matrix.

### Try AutoML on customer churn

1. In **Data preparation → [Table processing](docs/training.md#表格处理)**, choose **Sample · Customer churn classification** and click **Analyze data**. The 303 rows include three duplicates and some missing spending amounts.
2. Open **Clean and transform**. Set **Customer churn** as the classification target and exclude the customer ID. To add average order value, use **Add Feature** to divide spending by order count. Click **Generate processing preview** and check the retained rows and columns.
3. Click **Save and open AutoML** to save a new version and keep the source table intact. Name the job, select **Macro F1** and keep the recommended algorithms. Click **Preview search plan** to review the budget and number of fits, then **Start AutoML** to start.
4. Open **Training jobs** to see the leaderboard. AutoML ranks configurations by their mean score across three or five folds of the training set and refits the winner on the full training set. **Only the winning model is evaluated on the final holdout.** [Search strategies and metrics](docs/training.md#automl-自动选模)

| Inspect distributions and correlations | Compare cross-validation scores and the final holdout result |
| :---: | :---: |
| [![Customer churn data profile](docs/screenshots/training-workbench.png)](docs/screenshots/training-workbench.png) | [![AutoML leaderboard and winning configuration](docs/screenshots/training-automl-results.png)](docs/screenshots/training-automl-results.png) |

AutoML supports 28 tabular classifiers and 28 tabular regressors. For Excel, the workbench reads the first sheet of an `.xlsx` file (up to 4 MiB, 5,000 rows and 40 columns). If a customer appears in multiple rows, use the customer ID as a grouping column to keep their records together across splits.

### Choose an algorithm and input format

Filter the [algorithm catalog](docs/screenshots/training-algorithms-text.png) (**Algorithm library**) by task, data type and framework. Check **Runtime** for CPU or GPU support, then click **Use algorithm** to configure training. The catalog lists **100 task and estimator combinations** across classification (46), regression (35), clustering (7), dimensionality reduction (7) and anomaly detection (5). Methods available for both classification and regression count once per task. [Input formats and limits](docs/training.md#算法和输入格式)

| Data | Examples | Format |
| --- | --- | --- |
| Tabular classification or regression | Linear models, SVM, random forest, voting, stacking, XGBoost, LightGBM, CatBoost, MLP, tabular residual network, feature Transformer | UTF-8 CSV with a header, numeric or mixed features and a final target column |
| Sequence classification or regression | RNN, LSTM, BiLSTM, GRU, 1D CNN, TCN, Transformer | One independent window per row, observations in time order, target last |
| Text classification | TF-IDF with naive Bayes, logistic regression or linear SVM, TextCNN, bidirectional GRU, Transformer | CSV with a text column and a class column |
| Image classification | CNN, residual and separable convolutional networks, ViT | ZIP with one folder per class, e.g. `cat/001.jpg` |
| Unlabeled tables | K-Means, DBSCAN, Gaussian mixtures, PCA, autoencoder, isolation forest, LOF, one-class SVM | CSV with no label column |

Save CSV or ZIP files up to 16 MiB under **Training datasets**. Classification requires 2–50 classes with at least 5 samples per class. Tabular jobs support optional imputation and one-hot encoding. Randomly split classification and regression tasks can use three- or five-fold cross-validation inside the training partition.

Open **Small model training → Network designer** (the [model editor](docs/training.md#编辑网络结构)) to build an MLP or CNN. Drag layers into the graph, edit dimensions, or create parallel branches. Drag **＋** to a later layer to add a skip connection. Switch to [Tensor view](docs/screenshots/model-tensors.png) to inspect output shapes and element counts. Click **Manual training** to review the data and device before submitting. Use **Reuse settings** on a finished job to edit its architecture and train a new model.

### Compare models and test on fresh data

- **Batch comparison** — [Train a baseline and up to two candidates](docs/training.md#同批训练与比较) on the same split. Classification reports include a confusion matrix, per-class scores, balanced accuracy, ROC AUC and average precision.
- **Independent testing** — Open **Validation report → [Independent test set assessment](docs/training.md#划分与验证)** and select a separate dataset. Verify feature order, the target column and sample provenance. Automatic checks can miss partial overlap or a mismatched target. Export the results within **10 minutes**.
- **Offline prediction** — [Download the model for CPU inference](docs/training.md#复用权重). Treat model files as sensitive because they can retain training features.

**Reports**, just below Home, separates validation metrics from graded LLM experiments. LLM connections require a model API endpoint.

## Run your first evaluation

**Which questions did the new model start getting wrong?** [Start the app](#run-locally), open the [guided demo](http://127.0.0.1:8770/demo#guide) and click **3 losses**. Compare SQL, answers and latency side by side. Both sample models score 50% overall, yet they pass completely different questions. No account or API key is needed.

### Run your first question

Choose English on the sign-in page to follow these steps. The linked guides and screenshots are in Chinese.

1. Open **Model connections → Add model**. Choose a [provider or custom endpoint](docs/usage.md#模型供应商), enter the model ID and API key, then save.
2. Under **Experiments**, click **Try a sample question** for your first run. If runs already exist, open **New experiment → Dataset evaluation**, select **Quick evaluation** and click **Retail · Pipeline test** under **Choose a dataset**.
3. Check that you have one model, one question (`revenue`) and one **Single-Pass SQL** trial. Click **Start run**.
4. Open the run by name under **Experiments**. Inspect the SQL and grade. The question asks for the sum of all paid orders. The expected answer is **470**.

> Testing a connection or running an experiment sends requests to the selected endpoint and may incur charges. This example makes one model call. If you lose the connection during submission, use **Experiments → Check submission** in the same tab to check the original request and avoid duplicate charges.

### Work with the evaluation assistant

Start with **View sample report** or **Create sample draft** on the empty experiment list. Both work without an API key.

Open [Evaluation assistant](http://127.0.0.1:8770/#assistant) and choose a model with tool calling support. You can set up a connection in place and keep your draft message. Describe a scenario, upload a CSV or Excel file, or import a shared scenario package. The embedded DeepSeek Harness agent can draft and validate questions, propose a comparison and interpret aggregate results. Review questions and confirm the models and call budget before the run starts.

The chat uses DeepSeek Harness Web components for incremental Markdown, tool steps, keyboard menus and scroll behavior. Type `/` for common tasks or `@` to reference a saved dataset, model or experiment. **Ask assistant** opens the assistant with a report’s experiments selected. Only **Attach** and explicit draft handoffs grant access to edit a draft when you send the message.

Under **Connect an agent** you can issue a temporary scoped token for another agent, copy an MCP configuration or download the OpenAPI definition. See the [tool guide and Python examples](docs/agents.md).

## Build a dataset for your team

Choose **Experiments → Quick actions → Compare models** to start a comparison. Select the questions, baseline and candidates. Review the call budget before clicking **Confirm run**. For existing results, use **Compare existing experiments**. Resume an unsubmitted configuration under **Templates and drafts**. [Quick evaluation and templates](docs/usage.md#快速评测和实验模板)

Open **Evaluation datasets → Build with AI**. Describe a text task, upload a CSV or Excel sheet, or have AI generate a small synthetic table. **Try a full example** opens a ready-to-edit example without an API key. [Scenario walkthrough](docs/scenarios.md)

Use a configured model as the author, or connect [DeepSeek Harness via MCP](docs/scenarios.md#选用-deepseek-harness). Preview the outbound context before generation. Review text labels and locally calculated SQL answers, then publish a frozen version and choose the models to compare. Share a scenario package without including the original business table, credentials or chat history.

You can copy a published version into a new draft without changing existing results. Before publishing, ask a model to [check the questions](docs/scenarios.md#发布前独立验题) without seeing the answer key. Review disagreements manually. [Retests](docs/usage.md#从报告补题复测) reuse the original settings and show changes before submission. You can also rerun just the truncated questions with a higher output limit.

## Evaluation tasks

**A run from the project log** used one model on two questions, twice each. Single-Pass SQL failed both attempts at a cross-database join and passed 2/4 trials, averaging 12.0 seconds and using 7,981 tokens in total. ReAct could query in stages and use restricted Python. It passed 3/4 trials, averaging 20.9 seconds and using 118,620 tokens. This tiny sample also involves different tool permissions. [See the setup and all three architectures](docs/baseline.md#早期双库子集验证)

| Task | What you can compare | Requirements |
| --- | --- | --- |
| [Business scenarios](docs/scenarios.md) | Text classification, structured extraction, calculations and tabular analysis | Text brief, CSV, XLSX, synthetic data or an existing scenario package |
| [Official DAB questions](official/README.md) | Single-pass SQL generation, iterative queries and planning before execution on the same questions | Start with [six questions across two datasets](docs/usage.md#选择-dab-题集). Attach databases as needed. |
| [Chinese invoice OCR](docs/usage.md#中文发票识别) | Field errors, whole-invoice accuracy and two prompts on the same model | Drop PDFs or images, then enter labels or load Excel / JSON. A trial sends all pages to the vision model. |
| [Custom datasets](docs/usage.md#自定义数据) | Answers on your own data | Import JSON with exact, numeric or set-based grading. |
| [Concurrency tests](docs/usage.md#并发性能测试) | P50 / P95 / P99 latency, success rate, throughput and suggested concurrency for each context length | The endpoint must support streaming Chat Completions and `stream_options.include_usage`. |

Presets cover a six-question starter, 17 file-backed questions, the 54-question leaderboard set and all 104 questions in the pinned tree. Check tool access, hints and settings before comparing scores. The full DAB download is about 13.6 GB. Allow extra space to unpack the files and restore the databases. **ReAct** and **Plan-and-Execute** support all 104 questions once the databases are ready. For a three-way comparison, use the same selection from the 53 questions that **Single-Pass SQL** supports. These questions have no MongoDB dependencies.

| Filter datasets by source and capability | Compare concurrency across context lengths |
| :---: | :---: |
| [![Filtered DAB datasets and database readiness](docs/screenshots/datasets.png)](docs/screenshots/datasets.png) | [![Request latency, total duration, throughput and output speed at different concurrency levels](docs/screenshots/concurrency.png)](docs/screenshots/concurrency.png) |

## Reading a comparison report

The demo models tie on the overall score. Open the first of the **3 losses** and look at the two SQL queries. The candidate omitted `paid = 1`, including unpaid orders and changing the answer from 60 to 105. Run `python -m dataforge.reports.demo exports/DataForge-demo.html` to generate an interactive offline copy.

![The fifth trial for both models with the first different SQL call highlighted](docs/screenshots/paired-trial.png)

Open **Report** from the experiment list and switch from the overall score to **Datasets**. In this simulated run, **24 questions × 3 models × 5 repetitions = 360 trials**. Demo-32B leads overall at 81.7%, while Demo-14B scores highest on order aggregation (订单汇总) at 93.3%.

![Dark mode report comparing ReAct Pass@1 for three demo models across order aggregation, inventory analysis, store ranking and customer retention](docs/screenshots/report.png)

- **Pass@1** averages repeated scores for each question, then weights questions equally within each dataset and datasets equally in the overall score. [Scoring method](docs/usage.md#架构和统计方法)
- Compare [reasoning settings](docs/usage.md#思考模式对比) by pass rate, latency and token usage. The report also shows costs when you configure prices and the provider returns complete usage data.
- **Add past results** recalculates scores on shared questions with complete grades for all selected models. It makes no new model calls. [Comparison criteria](docs/usage.md#在报告里比较其他模型)
- **Question comparison** separates regressions, incorrect answers and execution errors. Review the same repetition on both sides and rerun selected questions as a separate diagnostic experiment.
- Export an anonymized HTML summary or a detailed analysis JSON. Apply local score, critical-question and cost rules with `check_report.py`. Save charts as SVG or 600 dpi PNG, or print to PDF. [Offline export and verification](docs/usage.md#离线导出和复核)

## Dataset credits

Thanks to the [ucbepic/DataAgentBench](https://github.com/ucbepic/DataAgentBench) team for publishing the DAB datasets, questions, reference answers and verifiers. DataForge uses a [pinned revision](https://github.com/ucbepic/DataAgentBench/tree/bf0751f801daf90ccf8bcc2b7910313a5e66e4f6). See [data provenance and verification](official/README.md) for details. Chinese invoice OCR uses separately imported samples and is scored independently.

If you use DAB in your research, please cite the original paper, [Can AI Agents Answer Your Data Questions? A Benchmark for Data Agents](https://arxiv.org/abs/2603.20576).

## Local data and privacy

The runtime directory defaults to `.runtime/official-v6/`. Override it with `DATAFORGE_DATA_DIR` and give each running server its own directory. See [account recovery and backups](docs/usage.md#登录与管理) and [external database configuration](docs/usage.md#准备完整题库).

New installations point the Qwen4 example at `http://127.0.0.1:8000/v1`. Inside Docker, `127.0.0.1` refers to the container itself. If the model runs on the host, follow the [Docker connection guide](docs/docker.md#接入模型和数据) to adjust the endpoint. Existing connections are preserved. Check the endpoint and model ID before testing. Use `--configure-key` to set a key for the default connection.

Model requests can include query results or invoice images. Choose an endpoint authorized to process that data. Keep secrets, real invoices, runtime databases and sensitive exports out of version control.

The current browser tab can restore an unfinished scenario, experiment settings and your place in a report. Signing out clears that temporary state. Saved templates remain in the browser for the current account and contain a label, model and task IDs, dataset revisions and standard settings. They exclude API keys, uploaded files and custom prompts. On shared devices, remove saved templates under **Experiment templates** when you finish.

## Development and feedback

Unit tests use temporary directories and mock models. Full coverage uses **Node.js** and the trainer image for numerical tests. With Docker and Playwright installed, run `node tests/training_smoke.cjs` to check all five task types, member quotas, model comparison and downloads in an isolated workspace. See [integration tests](docs/development.md#docker-与-deepseek-harness-集成测试).

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

<details>
<summary>Browse the source tree</summary>

| Directory | Contents |
| --- | --- |
| [static/](static/) | Browser UI, styles and interactions |
| [dataforge/web/](dataforge/web/) | HTTP API, authentication and static assets |
| [dataforge/training/](dataforge/training/) | Data validation, job queue, training, evaluation, CPU inference and hardware monitoring |
| [dataforge/evaluation/](dataforge/evaluation/) | Experiment configuration, scheduling and grading |
| [dataforge/models/](dataforge/models/) | Providers, connections and reasoning parameters |
| [dataforge/datasets/](dataforge/datasets/) | Question banks, database queries and OCR |
| [dataforge/reports/](dataforge/reports/) | Statistics, historical comparisons and offline review |
| [provision/](provision/) | Data setup and imports |
| [tests/](tests/) | Regression tests and synthetic fixtures |

</details>

[Development guide](docs/development.md) · [Running tests](docs/development.md#回归检查) · [Historical verification records](docs/baseline.md) · [Report an issue](https://github.com/DingweiLiu0103/data-forge/issues)

## License

The original code and documentation in this version are covered by the [DataForge Noncommercial License 1.0](LICENSE). The file includes an English translation. The Chinese text controls.

| Use case | Permission |
| --- | --- |
| Personal study, testing algorithms for learning, noncommercial research or replication studies | Free use, modification and sharing under the license. Include the license and attribution notices and identify changes when sharing |
| Internal business use such as model selection, R&D testing, employee training or business analysis | Prior written permission is required even on a private network with no external service or separate charge |
| Training or evaluating models for commercial products, providing hosted services or APIs, delivering client projects or commercial distribution | Prior written permission is required |

**Request permission** through the contact information published on [DingweiLiu0103’s GitHub profile](https://github.com/DingweiLiu0103). Identify the applicant and describe the purpose, deployment method and scope of use. Wait for explicit written permission before starting commercial use.

**Earlier versions and third-party materials** — Rights already obtained under the [previous MIT License](https://github.com/DingweiLiu0103/data-forge/blob/9cd0a4b8152e5f40fe58f9ff16dcb8dcecf21f6e/LICENSE) remain unchanged. See the [runtime notices](agent-runtime/THIRD_PARTY_NOTICES.txt) and [browser component notices](static/dsh-LICENSES.txt) for DeepSeek Harness and other dependencies. [Data Agent Benchmark datasets, questions and verifiers](official/README.md), the [GitHub icon](static/css/branding.css) and other third-party materials remain subject to their own terms.
