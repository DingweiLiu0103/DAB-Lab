# DAB 固定版本与数据准备

题目、原始答案和验证器来自 [ucbepic/DataAgentBench 固定提交](https://github.com/ucbepic/DataAgentBench/tree/bf0751f801daf90ccf8bcc2b7910313a5e66e4f6)。本目录收录 17 组共 104 道题和 367 份上游文件。运行时使用本应用的模型调用、提示编排和工具环境。官方验证器得分仅对应实际运行的题目和配置。

## 核验来源

* `lock.json` 记录固定提交、Git 树、原始路径、文件字节数、Git blob 标识和 SHA-256。[`validator_runner.py`](../dataforge/datasets/validator_runner.py) 还固定了锁文件自身的 SHA-256。若更换上游版本，需要重新审核验证器及其依赖并更新锁文件。
* 上游 `dataset_manifest.tsv` 收录 36 个数据文件，下载后按字节数和 SHA-256 核验。另有 10 个普通 Git 数据文件直接按固定提交的 Git blob 标识与字节数核验，例如音乐库的 `sales.duckdb`。
* 每次判分只复制已核验的官方入口、公共编辑距离函数、该题验证器和参考答案到临时目录。独立 Python 子进程未继承模型凭据。该机制不提供操作系统级沙箱，只可运行已经审核的固定版本。
* 题目上的中文标签基于数据库配置和题目措辞，由本应用生成，不参与官方判分。

## 安装与检查

自动准备完整题库请参阅 [应用说明](../docs/usage.md#准备完整题库)。只检查源文件或手动接入少量本地库时，在应用根目录打开 PowerShell，使用与运行服务相同的数据目录。

```powershell
$env:DATAFORGE_DATA_DIR = Join-Path -Path (Get-Location) -ChildPath '.runtime\official-v6'
$pointer = Join-Path $env:DATAFORGE_DATA_DIR 'lab-home.txt'
if (Test-Path -LiteralPath $pointer) {
    $env:DATAFORGE_HOME = (Get-Content -LiteralPath $pointer -Raw -Encoding utf8).Trim()
    $env:DATAFORGE_OFFICIAL_DATA_DIR = Join-Path $env:DATAFORGE_HOME 'data'
}
python -c "from dataforge.datasets import official_dab as d; print(len(d.verify_sources()['catalog']))"
python official_dab.py stockindex
python official_dab.py music_brainz_20k
```

本地 SQLite 与 DuckDB 可直接运行的 5 组包括以上两组及 `DEPS_DEV_V1`、`GITHUB_REPOS`、`stockmarket`。较大的库按需下载。使用 `--no-hints` 可单独注册不带提示的版本。默认数据文件位于 `DATAFORGE_DATA_DIR/official-data/<commit>` 下，可在启动服务前通过 `DATAFORGE_OFFICIAL_DATA_DIR` 指定另一处存储目录。

## PostgreSQL 和 MongoDB

自动部署使用评测专用实例。可在设置好 `DATAFORGE_HOME` 的终端中执行下列命令，复核数据与只读访问。数据库脚本支持 `start`、`status`、`restore`、`verify`、`stop`，其中 `restore` 和 `verify` 可附指定的数据集名称。停止服务前请确认没有评测正在运行。

```powershell
python provision/postgres.py verify
python provision/mongo.py verify
```

选择自行维护外部库时，需要恢复到独立的评测实例。可先只下载对应组的官方转储，命令会输出文件目录、目标库名和所需环境变量。

```powershell
python official_dab.py bookreview --download-only
python official_dab.py agnews --download-only
```

确认目标库为空且有权限后，按上游配置将相应 SQL 或 BSON 转储恢复到指定库。为 Web 服务和安装命令设置只读连接 `DATAFORGE_POSTGRES_DSN` 或 `DATAFORGE_MONGO_URI`，然后去掉 `--download-only` 再次安装。应用不会修改外部数据库。预检能确认转储文件校验通过且实例中存在可读的表或集合。实例实际内容与转储是否一致由部署方核实。
