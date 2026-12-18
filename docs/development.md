# 开发指南

[返回首页](../README.md) · [使用与部署](usage.md) · [题库版本与校验](../official/README.md)

## 本地开发

先按[首页说明](../README.md#本机启动)准备 Python 环境。若已有日常使用的工作台，在另一个 PowerShell 窗口设置隔离目录和端口。下面的设置只影响该窗口。

```powershell
$env:DAB_DATA_DIR = Join-Path (Get-Location) '.runtime/dev'
python start.py --port 8771
```

新目录会生成独立的管理员初始化码和系统自测题。应用只监听本机。默认启动不会发起模型评测。正在运行的正式工作台会检查磁盘上的评测代码，若需同时改动后端，建议用独立的 Git 工作树开发。

## 代码从哪里开始

- [start.py](../start.py) 选定运行目录，读取 [provision/managed.py](../provision/managed.py) 的准备选项，再加载 Web 应用。路径由 [dab/paths.py](../dab/paths.py) 统一定义。运行库读写及 Windows 密钥保护位于 [storage.py](../dab/storage.py)。
- [server.py](../dab/web/server.py) 校验来源、会话和请求格式，再调用业务模块。账号初始化、登录与改密在 [auth.py](../dab/web/auth.py)。
- 新建批次走 `POST /api/batches` → [experiments.create_batch](../dab/evaluation/experiments.py) → [engine.work_loop](../dab/evaluation/engine.py)。提交时保存题目、预算、模型和协议快照，工作线程执行试验，[grading.py](../dab/evaluation/grading.py) 判分并汇总。
- [connections.py](../dab/models/connections.py) 保存和测试模型连接，[providers.py](../dab/models/providers.py) 维护供应商和适配参数，[client.py](../dab/models/client.py) 发起请求并提取响应与用量。自定义思考等级由 [thinking_levels.py](../dab/models/thinking_levels.py) 校验。
- [catalog.py](../dab/datasets/catalog.py) 管理数据集接入，[official_dab.py](../dab/datasets/official_dab.py) 读取固定题库并调度独立验证进程，[databases.py](../dab/datasets/databases.py) 负责只读查询，[invoice.py](../dab/datasets/invoice.py) 处理发票样本与字段评分。
- [analysis_report.py](../dab/reports/analysis_report.py) 只分析快照，[history_report.py](../dab/reports/history_report.py) 按共同题目查找历史成绩。根目录的 `official_dab.py`、`offline_report.py` 和 `verify_report.py` 保留原命令行用法。Python 代码从 `dab` 包导入实现。

## 修改前端

页面入口为 [index.html](../static/index.html) 和 [login.html](../static/login.html)。工作台使用原生 JavaScript 和 CSS，运行服务时无需 Node.js。

| 修改内容 | 主要文件 |
| --- | --- |
| 导航、品牌、路由、通用控件 | [workspace.js](../static/js/workspace.js)、[shared.js](../static/js/shared.js) |
| 实验列表、详情、选题、思考等级、OCR 提示词 | [js/experiments](../static/js/experiments/) |
| 数据集、样本预览和 OCR 错误对照 | [js/datasets](../static/js/datasets/) |
| 供应商表单和连接列表 | [models.js](../static/js/models.js) |
| 结果表、历史对比、跑分图、图片导出 | [js/reports](../static/js/reports/) |
| 页面样式与适配 | [css](../static/css/) |

[资源清单](../static/bundles.json) 按顺序定义 `/reports.js`、`/app.js` 和 `/style.css`。服务读取源码后直接拼接，保存后刷新即可。各脚本仍共享浏览器作用域，避免重名。新增文件只登记一次，保持 `js/main.js` 最后执行。样式顺序会影响层叠结果。新增独立资源地址时同步检查 [assets.py](../dab/web/assets.py) 的公开名单。

## 评测版本和本地数据

- 新增影响实验结果的 Python 模块时，更新 [engine.PROTOCOL_FILES](../dab/evaluation/engine.py)。工作台按文件字节计算指纹。评测代码变化后需重启服务，旧版中断实验只能使用原版继续，或复制配置新建实验。已保存的历史结果仍可查看。
- [official/source](../official/source/) 和 [lock.json](../official/lock.json) 固定上游字节，勿对它们执行批量格式化或换行转换。验证器使用 `-I -S` 单独启动，仅依赖标准库和经校验的官方文件。
- 数据下载、恢复及发票导入脚本在 [provision](../provision/)。请将本机状态放在 `.runtime/`，生成的报告放在 `exports/`。提交前检查暂存区，不要上传密钥、票据、数据库或原始模型对话。

## 回归检查

Windows 下运行，前端检查需要 Node.js。测试使用临时运行库、[合成样本](../tests/fixtures.py) 和模拟模型接口，无需真实票据、连接密钥或完整数据库。

```powershell
python -m unittest tests.test_layout tests.test_frontend -v
python -m unittest tests.test_batches tests.test_providers tests.test_thinking -v
python -m unittest tests.test_official tests.test_invoice -v
python -m unittest discover -s tests -v
```

可选的 Python 代码检查使用仓库内的 [ruff.toml](../ruff.toml)，已排除官方文件和本地运行目录。

```powershell
python -m pip install ruff==0.11.12
ruff check .
ruff format --check .
```
