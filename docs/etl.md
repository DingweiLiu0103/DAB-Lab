# 海豚与 SeaTunnel 接入

[首页](../README.md) · [平台架构](platform-architecture.md#etl-engines) · [批次验收](../TODO.md#etl-done) · [部署与备份](docker.md)

完整工作台的管理员打开「数据准备 → ETL 工作流与批次」。选一个已发布的海豚工作流和业务日期，确认运行。海豚执行 SeaTunnel 节点。DAB Lab 在海豚报告成功后，核对实例、节点和 CSV，再保存本地快照。预览、保存训练数据集和创建题集草稿分别由管理员操作。

| 当前环境 | 启动方式 |
| --- | --- |
| 想用合成订单试跑 | 用下面的[独立演示](#demo)。无需已有集群、GPU、业务库或模型密钥 |
| 已有海豚和 SeaTunnel | [绑定服务端配置](#existing)，只启动原有工作台服务 |
| 只用本地文件 | 继续使用原启动方式。未配置时不连接海豚，无需 Java、PostgreSQL 或额外 Python 包 |

<a id="demo"></a>
## 独立演示

使用 Docker Compose 和一个未使用的项目名、端口。下面的 PowerShell 命令在仓库根目录执行。首次构建会下载海豚、PostgreSQL、Java 和约 500 MB 的 SeaTunnel 发行包，并校验发行包和连接器摘要。含训练入口的示例需要 CPU 训练镜像。

```powershell
$env:DAB_PORT = '8773'
$env:DAB_TRAINING_ORIGIN = ''
$env:DAB_PLATFORM_ORIGIN = ''
$demo = @('-p','dab-etl-demo','-f','compose.yaml','-f','compose.training.yaml','-f','compose.etl-demo.yaml')
docker compose @demo up -d --build --wait --wait-timeout 180
docker compose @demo ps -a
```

打开[演示工作台](http://127.0.0.1:8773/#etl)。新工作区按[首次登录说明](docker.md)创建管理员。Docker 登录框需要粘贴一次性初始化码。使用同一个 `$demo` 指定演示项目，不要从默认项目读取。可在本机 PowerShell 直接复制到剪贴板，粘贴后清空剪贴板，不要把初始化码写入日志或聊天。

```powershell
docker compose @demo exec -T web cat /var/lib/dab/setup-code.txt | Set-Clipboard
```

粘贴并完成登录后执行以下命令。

```powershell
Set-Clipboard -Value ''
```

1. 选择「每日订单 · PostgreSQL 示例」，点击「检测连接」。此操作核对海豚流程和任务定义，不会发起抽取。
2. 选定一天，点击「运行批次」并确认。可刷新页面或稍后回来。查看原记录时会同步当前批次状态，也可手动同步。任务在海豚继续运行，工作台关闭期间不主动接收数据。
3. 核对 **120 行、6 列**。输入表有 30 个买家，主键为 `days`，规范化 CSV 的 SHA-256 前 12 位为 `c0e332aa3ece`。在「批次详情与指纹」可核对海豚项目、流程和节点版本、任务实例、尝试次数和两个摘要。
4. 「保存为训练集」后进入「表格处理」分析数据。按 `units × price` 计算金额，东区 `E` 合计为 **1,000**。相同内容复用管理员已有的数据集。删除训练集后，如需恢复数据，可从该批次再次点击「保存为训练集」。训练需单独提交。
5. 「创建题集草稿」会把**全部列**写入本地表格草稿。默认关闭样例共享，初始题目为空。创建草稿不调用模型、不发布题集。业务数据若需隐藏买家或标签，应先在来源流程中筛列。演示的两路结果只能由完整工作台管理员访问。
6. 同版本同日期再次运行只打开原记录。可选另一天试跑，运行中点击「停止任务」并核对最终状态。演示库按日期中的日号选择分区。31 个分区使用相同的[固定订单样例](platform-architecture.md#orders)，便于逐批核对。

若只需抽取和建题，初次部署时从 `$demo` 中去掉 `'-f','compose.training.yaml',` 即可。日后管理同一项目沿用首次选定的文件组合。演示环境只发布本机工作台端口。`etl-init` 成功退出属于正常情况。

```powershell
docker compose @demo stop
docker compose @demo up -d --wait
```

停止及重启保留工作区、密钥、训练数据、海豚 H2 元数据、令牌和输出目录。合成 PostgreSQL 表在启动时重建。演示令牌有效期约 90 天，初次配置后会更换海豚的初始管理员密码。演示只供本机合成数据验收，禁止挂载业务库、真实凭据或公开海豚端口。使用新项目名即可重建隔离示例。不要删除其他环境使用的卷。

<a id="existing"></a>
## 接入已有集群

### 1. 在海豚准备一个已发布的流程

本次实测 [DolphinScheduler 3.4.3](https://github.com/apache/dolphinscheduler/releases/tag/3.4.3) 和 [SeaTunnel 3.1.0](https://github.com/apache/seatunnel/releases/tag/3.1.0)。适配器使用 3.4 的 `workflow-definition`、`workflow-instances` 和 `executors` 路由。请在升级前复测实际版本。演示 Worker 用 Java 8 运行海豚，用独立 Java 17 运行 SeaTunnel 本地引擎。启动脚本见 [seatunnel.sh](../provision/etl-demo/seatunnel.sh)。

- 为工作台单设海豚项目和服务账号，授权读取定义、发起运行、读取实例与任务、停止本项目的实例。使用专用访问令牌。限制谁可编辑、上线或调度该项目的流程。生产中使用 HTTPS 和受信任证书。
- 使用一个在线工作流，只有一个启用的 [SeaTunnel 节点](https://raw.githubusercontent.com/apache/dolphinscheduler/3.4.3/docs/docs/zh/guide/task/seatunnel.md)。工作流只定义两个 `IN / VARCHAR` 全局参数。`dab_run_id` 为工作台生成的 32 位小写十六进制批次号，`dab_date` 为 `YYYY-MM-DD` 业务日期。使用默认租户和工作组。禁用重复调度和节点自动重试。Worker 的 `SEATUNNEL_HOME`、启动器、连接器、JDBC 驱动和进程管理工具 `pstree` 都要就绪。
- [示例配置](../provision/etl-demo/orders.conf)展示 [JDBC Source](https://seatunnel.apache.org/docs/connectors/source/Jdbc/) 和 [LocalFile Sink](https://seatunnel.apache.org/docs/connectors/sink/LocalFile/)。示例数据库只在内部网络允许专用角色读取合成表。生产账号单独授予必要的只读权限。海豚节点可能记录任务配置，真实密码使用部署环境的凭据管理机制，避免直接写入节点脚本或全局参数。
- 用单并行批任务向共享目录写入 `<结果根目录>/<dab_run_id>/result.csv`。供工作台读取的每个批次目录中只能有这一个普通文件，禁止链接、额外分片和临时文件。暂存目录单设访问控制，Worker 可写，Web 只读。远端 Worker 需将同一存储挂载给双方，Web 不会从任意 URI 或远端磁盘抓取文件。
- Web 在提交前核对项目、流程编号、上线版本和节点，接收前再核对实例版本、参数和节点成功状态。海豚启动接口按编号提交，检查与提交之间存在时间差。用新流程编号发布不兼容变更，避免在运行窗口内替换已批准的定义。

### 2. 在工作台绑定项目、工作流与列

在**仓库外**创建私有目录，仅放一个 UTF-8 编码的 `config.json`。以下为示意值，替换为自己的项目编号、流程编号、版本、访问令牌与列定义。`url` 包含海豚的 API 根路径，不含查询串、账号或密码。

```json
{
  "url": "https://scheduler.example.org/dolphinscheduler",
  "project": 123456789,
  "token": "REPLACE_WITH_SERVICE_TOKEN",
  "workflows": [
    {
      "id": "orders",
      "name": "每日订单",
      "code": 987654321,
      "version": 1,
      "columns": ["buyer", "region", "days", "units", "price", "refund_7d"],
      "header": true,
      "key": "days",
      "min_rows": 120,
      "max_rows": 120
    }
  ]
}
```

- `project` 和 `code` 用海豚的数字编码，`version` 是已上线的版本。一个配置绑定一个项目、1–32 个流程，每个编号只能绑定一次。`id` 是稳定的本地短名，以小写英文字母开头，仅使用小写字母、数字、连字符和下划线，最长 48 个字符。
- `header` 默认开启。核对首行列名和顺序，无表头时须明确设为 `false`，并按 `columns` 的顺序补入列名。`key` 可省略，配置后检查该列非空且唯一。`min_rows`、`max_rows` 的默认值分别为 1 和 20,000。示例 120 行的约束仅适用于合成表。
- 每批最多 16 MiB、20,000 行、129 列。读取 UTF-8 逗号分隔 CSV，使用[现有表格规则](../dab/training/recipes.py)去除 BOM、忽略空行、去除单元格首尾空白，保留前导零。字段内容最多 512 个可打印字符。规范化后的 CSV 使用 LF 换行。题集草稿另受 [4 MiB、5,000 行、40 列等规则](../dab/scenarios/tables.py)限制，超限请先在来源流程处理。
- 生产地址建议始终使用 HTTPS。除本机回环外，只有在隔离网络显式设置顶层 `"allow_http": true` 才能使用明文 HTTP。客户端直接访问配置地址，不读取系统代理，不跟随重定向。配置及令牌仅服务端读取，改动后重启 Web。不要将配置目录放在结果目录、静态目录、工作区卷或仓库中。

### 3. 启动工作台

已有 Docker 部署保持原项目名、端口和服务组合，追加 [compose.etl.yaml](../compose.etl.yaml)。下例用于新的隔离项目。两个目录必须事先存在。容器内的 UID 10001 需能读取配置和结果，Web 侧均只读挂载。

```powershell
$env:DAB_PORT = '8774'
$env:DAB_ETL_CONFIG_DIR = 'D:\private\dab-etl'
$env:DAB_ETL_LANDING = 'D:\exchange\orders'
$stack = @('-p','dab-etl-test','-f','compose.yaml','-f','compose.training.yaml','-f','compose.etl.yaml')
docker compose @stack config --quiet
docker compose @stack up -d --build --wait
```

原生 Python 启动时 `DAB_ETL_CONFIG` 直接指向文件。数据目录在导入模块前选定。下例也可在不启用训练服务时创建题集草稿。

```powershell
$env:PYTHONUTF8 = '1'
$env:DAB_DATA_DIR = Join-Path (Get-Location) '.runtime/etl-dev'
$env:DAB_ETL_CONFIG = 'D:\private\dab-etl\config.json'
$env:DAB_ETL_LANDING = 'D:\exchange\orders'
& .\.venv\Scripts\python.exe start.py --port 8774
```

仅训练入口、训练成员和助手令牌不能执行 ETL。只允许完整工作台的同源管理员会话发起写请求。网页可选择获批流程和日期，不能指定服务器地址、任意文件、SQL、脚本或调高限额。

<a id="recovery"></a>
## 断线、停止和重跑

| 页面提示 | 后续操作 |
| --- | --- |
| 已提交、运行中 | 工作台先保存批次记录再发出一次启动请求。工作流版本、海豚项目和业务日期相同会打开原记录。回到页面选中当前批次可继续同步 |
| 待核对 | 先核对原批次。自动匹配仅检查该流程最近 10 个实例的详情，也可手动填海豚实例编号。项目、流程、版本、批次号与业务日期必须全部相符。找不到唯一对应实例时不会重发 |
| 校验未通过 | 核对海豚节点、文件名、行列和主键。共享存储尚未就绪时，修复挂载后点击「重新校验」。不要改写已经接收的快照 |
| 停止中 | 工作台再次核对实例后发送一次停止请求。未获确认时由运维人员核对海豚和底层任务，不自动重复发送。停止请求无法撤销已经发生的外部副作用 |
| 已停止、结果已丢弃、运行失败 | `STOP` 才表示海豚确认停止。停止请求后若仍返回 `SUCCESS`，工作台丢弃结果。以上状态都可以显式重跑，产生新批次号并保留原尝试 |
| 快照可用 | 保存快照后预览、建集和建题都读取本地校验过的相同内容。再次确认同一操作会复用原记录。草稿后续编辑或发布沿用原有工作区规则 |

**存储和停用**　批次元数据与内容快照保存在工作区 `state.sqlite` 的 `etl_runs` 和 `etl_snapshots`，相同内容只存一份。原文件、快照和训练数据集可能含敏感数据，请按相应级别限制访问和备份。训练集位于训练卷，题集草稿和表格位于工作区。外部海豚元数据、访问令牌和共享目录需另行备份。删除下游副本不会删除来源快照。先在海豚核对所有未结束实例，再移除 ETL 配置并重启，原有本地功能可继续使用。清理源目录前应核对已接收批次和保留策略。

**当前范围**　支持手动按日启动、核对和显式重跑。定时计划、跨节点依赖、增量水位、外部写回、自动训练或付费评测仍由[后续工作](../TODO.md#phase-d)处理。演示仅验证本地引擎的批处理。其他海豚 API 版本、集群引擎、真实数据库和高可用部署需单独验收。
