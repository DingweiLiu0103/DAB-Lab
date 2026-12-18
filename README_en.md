# DAB Lab

English | [中文](README.md)

A workbench for comparing large language models on data-analysis and invoice-OCR tasks. Supports Single-Pass SQL, ReAct, Plan-and-Execute and Direct LLM, with scores, latency and call logs per model, thinking level and question.

[Usage & deployment](docs/usage.md) · [Development guide](docs/development.md) · [Official question bank](official/README.md) · [Historical verification records](docs/baseline.md)

The documentation links above lead to the Chinese docs; full English translations are not yet available.

## Run locally

Windows, Python 3.12. Run the following commands from the repository root. Workspaces that already have a working environment can run the last line directly or use `start.ps1`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python start.py
```

Open the [local workbench](http://127.0.0.1:8770). On first use, select `.runtime/official-v6/setup-code.txt` to set up the administrator. The port can be changed with `python start.py --port 8771`.

1. Configure providers or custom endpoints under “Model connections”. `python start.py --configure-key` sets up a default Qwen4 connection. The default address uses HTTP; use it only on trusted networks.
2. Run a small self-test set from “New experiment”. Running experiments and testing connections calls the models and may incur costs.
3. The official DAB fixes 17 groups of 104 questions together with their verifiers. [Database setup is separate](docs/usage.md#准备完整题库). [Invoice samples must be imported locally](docs/usage.md#中文发票识别).

## Where things live

| Task | Location |
| --- | --- |
| HTTP API, login and static assets | [dab/web](dab/web/) |
| Experiment configuration, concurrency scheduling, grading | [dab/evaluation](dab/evaluation/) |
| Model providers, connections and thinking parameters | [dab/models](dab/models/) |
| Official question bank, database queries, OCR | [dab/datasets](dab/datasets/) |
| Statistical analysis, historical comparison and offline review | [dab/reports](dab/reports/) |
| Browser pages, scripts and styles | [static](static/) |
| Data preparation and import | [provision](provision/) |
| Regression tests and synthetic samples | [tests](tests/) |

## Development & verification

```powershell
python -m unittest discover -s tests -v
```

The full test suite requires Node.js and uses temporary directories and mock models. For day-to-day development you can [run a single module's tests](docs/development.md#回归检查).

The default runtime directory is `.runtime/official-v6/`; switch it with `DAB_DATA_DIR`. Do not let multiple servers share one runtime directory. Keep keys, real invoices, runtime databases and export files local. See the [usage guide](docs/usage.md#登录与管理) for backups and account recovery.
