# 服务器运维

管理员从「算力与运维 → 服务器运维」进入，也可以从失败的训练任务选择「检查服务器环境」。先核对页面显示的 SSH 账号、目标和解释器。任务入口只带入失败信息，连接目标由部署配置固定。即使任务在训练容器中运行，连接也不会自动进入该容器。

## 在本地体验

使用 Docker Desktop 的 WSL2 Linux 容器和支持 `!override` 的 Docker Compose。在仓库根目录打开 PowerShell，使用独立项目名和未占用的端口。

```powershell
$env:DATAFORGE_PORT = '8773'
$stack = @('-p', 'dab-ops-demo', '-f', 'compose.yaml', '-f', 'compose.ops.yaml', '-f', 'compose.ops-demo.yaml')
docker compose @stack up -d --build --wait --wait-timeout 100
```

打开 [本地演示工作台](http://127.0.0.1:8773/#operations)。首次使用在自己的终端执行 `docker compose @stack exec -T web cat /var/lib/dab/setup-code.txt`，将一次性码填入首次设置页，创建这个工作区自己的管理员。请勿分享一次性码或写入日志。以后直接用工作台密码登录，连接前再验证一次。

演示目标是内部网络的 `lab@target`，没有映射 SSH 端口、宿主机目录或 Docker 套接字。SSH 密钥由演示项目首次启动时创建。工作目录在目标容器内，重建容器时文件会丢失。只放临时数据。用 `docker compose @stack stop` 停止演示，用相同参数的 `up -d --wait` 恢复。

## 排查一次训练失败

1. 连接后在「环境诊断」点「开始检查」。查看 Python、工作目录、可用空间、NVIDIA 驱动、Docker、依赖、PyTorch 和 CUDA。演示容器没有 GPU 和 PyTorch，这两类提示可用于练习排障。诊断会执行 `pip check` 并导入目标环境的 PyTorch，不安装包、不重启服务、不自动重跑任务。只连接可信环境。
2. 在「资源监控」查看曲线，或在终端侧栏观察。每次采样后间隔约 4 秒，保留最近 36 次读数。CPU 和网络速率需要两次有效读数。CPU、内存取自目标可见的 `/proc`，在容器内可能反映宿主机总量。网络汇总当前网络命名空间的非回环接口。磁盘统计工作目录所在卷。GPU 取目标的 `nvidia-smi` 结果，无法读取时不填零。训练容器仅在 PyTorch 和 `nvidia-smi` 看到同一张卡且均能报告唯一 UUID 时，才上报对应的 UUID 和利用率。监控页用该 UUID 与目标主机的 GPU 核对。设备编号可能不同，缺少 UUID 或训练端多卡时不推断对应关系。显存和利用率随采样时刻变化。同次采样出现重复设备编号或重复 UUID 时，冲突设备暂停绘图和归属核对，其他设备继续显示。采样时间没有前进时重新开始计数。CPU 或网络计数器回退时，对应指标本次不显示速率，下一次有效采样后恢复。
3. 在「SSH 终端」新建标签页。每次连接最多四个终端，支持分屏、全屏、调整尺寸、中文输入和 Ctrl+C。Ctrl+Shift+C 复制选区，Ctrl+Shift+V 粘贴需要浏览器剪贴板权限。终端使用远端登录 Shell 的起始目录和历史设置，可用 `pwd` 确认。终端按序收发，断线后请重新连接并先核对执行结果。关闭连接不能保证终止已在后台运行的任务。
4. 在「文件管理」浏览授权目录，拖入单个文件或上传，点击文件名编辑 UTF-8 文本。新文件拒绝同名覆盖。编辑保存会核对内容版本、所有者和写权限，二次确认路径后原子替换，保留普通权限位。替换会创建新 inode，不能保留原文件的所有扩展属性或 ACL。请避免同时从外部程序修改同一文件。只可删除文件或空目录。

默认文件操作使用 SSH 加密通道调用固定的 Linux Python 程序。路径按目录描述符逐级打开，拒绝链接、特殊文件和上级路径。单文件最大 2 MiB，每个目录最多列出 1,000 项。ZIP 支持存储和 Deflate，最多 128 项，合计 16 MiB，解压到新的 `文件名.unpacked` 目录。

## 接入自己的 Linux 测试机

默认的 `compose.yaml` 不启动运维服务。使用单独的非 root SSH 账号，限定其系统权限。**文件管理的目录限制不适用于交互式终端。** 终端能执行该账号有权执行的命令。不要授予免密 sudo 或 Docker 管理权限。仅将可信的 Web 工作区连接到运维服务。

- 默认模式的目标须支持 SSH 公钥登录、PTY、非交互命令和 `python3`。建议使用 Python 3.11 以上的 Linux 及支持 `renameat2` 的 glibc。配置真实、无符号链接的工作目录。检查训练环境时将 `OPS_PYTHON` 指向训练解释器的绝对路径。
- 在仓库外准备只读挂载的专用目录，放入 `id` 和 `known_hosts`。前者是该账号的专用私钥，当前服务不支持交互输入私钥口令。后者是通过可信途径核对过的 OpenSSH 主机公钥记录，非默认端口使用 `[主机]:端口`。容器 UID 10001 需能读取文件。指纹不匹配时先核对主机身份。
- 以下是新建独立测试工作区的示例，按实际情况替换配置。已有训练部署应沿用原项目名、端口和全部原有 Compose 文件，再追加 `compose.ops.yaml`。不要同时加载演示配置。

```powershell
$env:DATAFORGE_PORT = '8774'
$env:OPS_KEYS_DIR = 'D:\private\dab-ops'
$env:OPS_HOST = 'training.example.invalid'
$env:OPS_PORT = '22'
$env:OPS_USER = 'lab'
$env:OPS_ROOT = '/home/lab/work'
$env:OPS_PYTHON = '/home/lab/venv/bin/python'
$env:OPS_SCOPE = 'host'
docker compose -p dab-ops-test -f compose.yaml -f compose.ops.yaml up -d --build --wait
```

`OPS_SCOPE` 可设为 `host` 或 `container`，仅用于标识目标类型。Web 服务通过专用 Unix 套接字调用运维服务，私钥只挂载到运维服务。套接字访问权相当于使用预设账号的权限，不能挂载给训练器或其他容器。成员、仅训练入口、助手和外部工具没有运维接口权限。

## 多台服务器

在 `compose.yaml` 和 `compose.ops.yaml` 之后追加 `-f compose.ops-inventory.yaml`。多目标模式只读取部署端批准的清单，不能在浏览器改写地址，也不会回退到单机配置。只读挂载的两个目录都需要允许运维容器的 UID 10001 读取，禁止提交到仓库。

- `OPS_KEYS_DIR` 存放 UTF-8 的 `targets.json` 和每个目标独立的加密 PKCS#8 PEM 私钥，如 `east.key`。
- `OPS_UNLOCK_DIR` 单独存放对应的解锁文件，文件名为目标 ID，如 `east`。没有扩展名，文件内容是解锁口令。由部署端保管和轮换，不要在命令参数、页面或日志里传递。

清单是最多 32 项的 JSON 数组。示例里的主机公钥必须换成通过可信渠道独立核实的完整 OpenSSH 公钥。

```json
[{
  "id": "east", "group": "订单测试", "label": "东区",
  "host": "east.example.invalid", "port": 22, "user": "lab",
  "root": "/home/lab/work", "scope": "host", "python": "python3",
  "sftp_only": false, "host_key": "ssh-ed25519 REPLACE_WITH_VERIFIED_PUBLIC_KEY"
}]
```

选择分组下的目标，核对账号、端口、目录和主机指纹，再验证工作台密码。指纹不匹配时连接停止。断开后再选另一台，旧终端、文件内容、监控和本次操作记录均清空。仅 SFTP 目标不会开启终端与采样。SSH 目标 ID 不授予计算节点身份。

在独立 Linux Docker 环境中运行[双目标回归](../tests/ops_project/run.py)。从仓库根目录执行以下命令，使用一次性项目名、私有网络和测试密钥，两个目标不发布 SSH 端口。

```sh
set -eu
project=dab-ssh-$(cat /proc/sys/kernel/random/uuid)
dc() { docker compose -p "$project" -f tests/ops_project/compose.yaml "$@"; }
trap 'dc down --volumes' EXIT
dc build
dc run --rm -T init
dc up -d --wait east west
dc run --rm -T check
```

轮换时先从清单移除该项，待会话失效后更换密钥及对应解锁文件，核对远端授权和主机公钥，再恢复条目。撤销时移除条目并撤销远端公钥。使用原子替换更新清单。在每次操作及后台清理时核对当前配置。清单损坏或凭据文件缺失会停止多目标连接。本次操作记录最多保留最近 100 条，断开后可通过部署侧日志核对。

## 计算节点身份与任务归属

已迁移的工作区中，完整管理员打开「项目 → 计算节点」获取项目编号。节点、训练队列和 SSH 目标分别核对。页面每 5 秒刷新当前状态，不通过 SSH 发任务。先在工作台服务端使用相同的工作区和密钥目录签发身份，将文件放在受限目录，只有对应训练进程需要读取。命令只打印公开的身份编号。

```powershell
python -m dataforge.platform.nodes --project $projectId issue --name cpu-lab --ttl 900 --out $identityFile
python -m dataforge.platform.nodes --project $projectId revoke --id $nodeId
```

第二条命令用于撤销。有效期 60–3600 秒，续期请签发新身份并撤销旧身份。文件包含短期密钥，不要上传、打印或放进报告目录。签发时可同时指定 `--target` 和 `--fingerprint`，分别使用多目标清单的 ID 和独立核对的 SHA256 主机公钥指纹。匹配只说明登记内容与当前清单一致，不代表已连接。未登记、指纹不符、运维服务离线、仅 SFTP 均不会当作可用 SSH 身份。

在工作台和训练进程分别设置 `DATAFORGE_NODE_REPORT_DIR`，指向同一个独立状态目录。训练进程需可写，工作台只需读。训练进程另设 `DATAFORGE_NODE_IDENTITY` 指向只读身份文件，`DATAFORGE_NODE_INSTANCE` 填本次容器实例唯一编号。容器重建后应更新该编号。未配置身份时训练照常运行。

训练进程随心跳原子替换签名状态文件，上报 Python、PyTorch、CPU、内存及可用的 GPU 信息。工作台拒绝篡改和早于已见时间的报告，超过 15 秒无新报告时显示离线。只有一个节点能证明持有当前队列租约时才显示本项目的运行中任务。重名、地址相同或设备型号相同均不构成归属依据。撤销或过期后不再认可该身份，过期一天以上的登记在下次签发时清理。

## CPU 节点租约

这组可选工具在已迁移项目中执行数值列的均值估计。只处理获准下载、派生和外发的非掩码、无限期上传表。输入为 2–10,000 个数值。节点按固定种子有放回抽样 400 次，返回原均值及重采样均值的 95% 百分位区间。这项计算不改变训练队列或模型预算。

1. 管理员为每个受信 CPU 节点单独签发上述短期身份。在受限交换目录 `$root` 下按身份编号建立子目录。工作台控制父目录，节点只能读写自己的子目录。节点只需 Python、[独立脚本](../dataforge/training/cpu_node.py)、只读身份和这个子目录，不挂载工作区、训练库或模型密钥。交换文件有签名，数值为明文，跨机传输和存储需另行加密和隔离。
2. 每个节点预留一核，按实际可用内存设置 `--memory-mib`。每个身份仅启动一个进程。核对各机时钟。工作台在独立终端运行调度器。

```powershell
python -I cpu_node.py --identity $identityFile --folder $ownFolder --memory-mib 128
python -m dataforge.platform.leases --project $projectId serve --root $root
```

3. 默认每项目同时运行一个任务，最多排队和运行共 32 个。可将并发调整为 1–16。控制端优先选择能力匹配且预留内存最多的空闲节点，最低 64 MiB。提交前核对数据授权和所有候选节点，确认允许将指定列交给这些节点处理。

```powershell
python -m dataforge.platform.leases --project $projectId quota 2
python -m dataforge.platform.leases --project $projectId submit --version $version --column amount --confirm-export
python -m dataforge.platform.leases --project $projectId status $jobId
```

管理员可在任务中心查状态、用量页查各次尝试。节点每半秒上报一次，短任务租约截止于分配所用心跳后 15 秒或身份到期时。失联、超时或实例切换后重新排队，最多尝试三次。任务、实例和本次随机租约同时匹配才会接收结果。晚到或重复结果不计入完成数。控制端断开后重启同一调度器，先查原编号。

将最后一条的 `status $jobId` 换为 `cancel $jobId` 可撤销结果接收，已取到数据的短计算可能仍会结束。`drain $nodeId` 停止新分配并等待在途任务结束，`resume $nodeId` 恢复接单。下线时先排空，待调度器清理任务文件后停止进程并撤销身份，按数据保留要求清理节点目录和身份文件。

## 失败诊断与复训

完整管理员打开本人失败的训练任务，选择「失败诊断与复训」。先查看故障分类、本地排查建议和当前训练进程状态。能同时核对项目、任务编号、节点租约和容器实例时，面板展示签名事件。若还匹配运维清单的 SSH 身份，可进入环境检查、资源曲线和终端。连接须再次验证管理员密码。多目标模式无法确认主机时会停止关联连接。单机部署的原有手动运维入口仍需自行核对。

可选 AI 建议需选择已记录版本和单价的模型，预览将要发送的系统指令、故障类别、设备类别和最多 5 条数值事件。原始消息、路径、主机名、命令及任务名不在片段中。核对预算并明确确认后只发一次请求。建议只显示为文本，不提供工具或自动执行。请求中断后重读记录，结果未知时不自动补发。真实供应商可能收费。

修复后可「复查进程与日志」，再从原始配置提交新任务。系统重新核对所有者、数据版本、配额和进程能力。内置样例及仍可核实的保存数据集支持重新训练。临时文件需要重新上传。复训保留失败记录，使用断点继续训练仍有单独的入口。

## 日志中心

完成节点登记后，完整管理员进入「项目 → 日志中心」。工作台核对当前训练租约和项目归属，已绑定管理目标还需匹配 SSH 清单指纹。离线、过期、冲突或仅 SFTP 的节点不会开放训练日志。未绑定管理目标的本机节点用节点编号区分。

训练进程在独立状态目录记录任务开始、运行与结束事件。每条记录都签名，只记录任务标识、容器实例、状态和允许的数值指标。原始命令、参数、异常正文、文件内容和密钥不会写入这份日志。仅显示当前租约内、当前项目可核实的任务记录。不能用此入口读取任意主机文件。

按节点、容器、任务、时间和关键词筛选。每个节点保留当前和上一份日志，每份最多 128 KiB。单次最多读取两份，返回 50 条事件。页面约每 3 秒增量读取，断线后从上次位置续读，暂停期间不追加内容。若轮转已覆盖续读位置，页面会提示缺口。可导出当前页面保留的最近 300 条脱敏记录，导出前会再次核对访问权限。

## 资源与费用

在「项目 → 资源与费用」按成员、创建日期（UTC，含起止日）查看明细。个人项目只显示本人数据，团队汇总限完整管理员。筛选依据是当前仍保留记录的创建日，删除后的数据不用于追溯历史账单。

- 每次真正开始的训练按任务和开始时间记一次，排队取消不计尝试。训练子进程从进入训练入口至提交结果记录进程 CPU 秒数。未报告的 CPU、GPU 用时都显示未知，旁边列出已上报部分。训练时长、设备存在与显存占用不能推算 GPU 用时。
- 存储按项目原件及规范化表、派生表、训练数据、当前任务输入、权重、检查点和保留模型计算实际载荷字节。同一版本只计一次。数据库索引、报告、日志和临时文件不在此统计范围内。
- 个人管理员项目汇总正式评测、压测与校准、裁判、多轮对话及私有端点探测中已留存的调用记录。同一题次同时出现在旧格式和逐题表时优先使用逐题表。批次预算已预留却没有对应记录的次数单列，不能据此认定供应商已扣款。压测多次中断无法核对的请求数显示问号。
- 单价或用量缺失时总费用显示未知，并列出可估算部分。计费单位为美元。临时对话、未记录调用和外部服务账单不在这个统计范围。

## Python 环境与依赖

可选回归使用独立的 Conda 测试环境。将 `DATAFORGE_TEST_CONDA_PYTHON` 设为其中 Python 解释器的绝对路径，环境需含 pip 并且 Python 版本或包清单与内置环境有差异。运行 `python -m unittest tests.test_environments.Environments.test_registered_conda_interpreter_and_pinned_queue -v`。测试仅读取该解释器和包清单，切换记录、任务队列及撤销登记均位于临时目录。真实只读镜像回归见下。

部署管理员在训练节点使用 `python -m dataforge.training.environments`。默认没有开启环境切换。使用同一训练镜像、用户、Python 路径和目录布局运行管理命令，设置 `DATAFORGE_ENV_DIRECTORY` 为专用目录的绝对路径。只有离线的管理进程能写该目录，常规 trainer 在同一路径只读挂载。不要向 Web、助手或项目用户开放写权限。目录须允许执行受信任的解释器。现有镜像和安装锁保持不变。

管理员审查解释器与包的来源后在该目录创建 `registry.json`。以下三项分别表示已有 Conda、已有 venv 和新建的 venv。使用真实绝对路径和 wheel 的 SHA-256，删除用不到的示例。登记项与 wheel 必须来自部署管理员，安装包和解释器可以执行代码。

```json
{
  "analysis": {"kind": "conda", "python": "/opt/conda/envs/analysis/bin/python"},
  "orders": {"kind": "venv", "python": "/opt/orders/bin/python"},
  "orders-v2": {"kind": "create", "wheels": {"example-2.0-py3-none-any.whl": "替换为完整指纹"}}
}
```

1. 运行 `python -m dataforge.training.environments list` 查看当前版本和各环境的 Python、pip 包与 Conda 包版本。新建项显示计划版本，依赖来自当前镜像和同目录内登记的 wheel。已有 Conda 环境应可直接通过解释器运行。
2. 运行 `python -m dataforge.training.environments preview orders-v2` 核对目标、Python 版本、增删及变更依赖。仅在确认无误后运行 `python -m dataforge.training.environments activate orders-v2 --confirm <本次指纹>`。禁用下载和依赖自动解析，需列全新增 wheel。安装及依赖检查通过后原子切换，失败保留原指向。变更记录见 `changes.jsonl`。
3. 等「算力监控」出现目标版本后再提交新任务。在「任务配置」核对实际绑定的环境。排队、运行、断点续训、原样复现和独立测试保留原绑定，显式复训按新任务处理。环境被撤销、版本或依赖变化时停止启动受影响的任务。保留旧目录及原登记项，升级用新名称。按相同步骤预览并切换到 `builtin` 可恢复内置环境。

### 只读环境回归

在独立 Linux Docker 引擎从仓库根目录执行。构建时安装 Conda Python 3.12.16，复用 CPU 训练镜像中同一 ABI 的训练依赖。运行时无网络。管理进程创建两个含不同版本合成 wheel 的 venv，分别提交 venv、Conda 和切换后的 venv 任务。再尝试安装缺依赖的 wheel，检查失败保留当前版本。训练进程以只读方式挂载环境目录，检查写入失败并按原解释器完成三次训练。

```sh
set -eu
docker build -f Dockerfile.trainer -t dataforge-trainer-tests:cpu .
docker build -t dab-venv58:test tests/environment_project
project=dab-env-$(cat /proc/sys/kernel/random/uuid)
dc() { docker compose -p "$project" -f tests/environment_project/compose.yaml "$@"; }
trap 'dc down --volumes' EXIT
dc run --rm -T prepare
dc run --rm -T check
```

## 训练容器管理

限部署管理员在可直接读取本地 Docker 命名卷的引擎主机上使用。独立的 `maintenance` 目录不进入服务镜像。无需向任何应用容器提供 Docker 套接字。管理员须能操作 Docker 并只读访问卷内的训练队列。登记文件及相邻的操作记录库只允许管理员访问。

在工作区外创建 JSON 文件，字段为 `context`（本机 Docker 上下文）、`engine`（引擎 ID）、`project`（Compose 项目名）、`container`（完整容器 ID）、`image`（完整 sha256 镜像 ID）和 `volume`（训练卷名称）。仅支持标签为 trainer 的服务。容器重建后重新核对登记。

- `python -m maintenance.containers <登记文件> status` 显示镜像、状态、资源、关联任务与最近 60 行日志的时间和异常类别，省略原始输出。详细训练事件见日志中心。
- 将 `status` 换为 `start`、`stop`、`restart`、`remove` 或 `shell --job <运行中任务编号>`，先核对实例及影响范围，再在原命令末尾加 `--confirm <本次确认码>`。90 秒内有效一次。停止或重启会中断运行中的任务。删除仅限队列已清空、租约已过期的停止实例，保留命名卷和镜像。
- 终端拥有训练容器用户的权限，进入前再次校验当前任务和租约。断线后先查询状态，不自动重连或重复提交。确认与结果写入登记文件旁的 `.reviews.sqlite`。

[容器回归](../tests/container_project/run.py)需要独立 Linux Docker 引擎、默认本机上下文、上面的 `dataforge-trainer-tests:cpu` 镜像以及读取本机 Docker 卷的权限。运行 `python3 -B -m tests.container_project.run`。它为本次演练创建随机 Compose 项目，以合成任务占用租约，实测终端与重建、启停、重启和移除，确认移除容器后记录仍在原卷，再清理该测试项目。

## 进程管理

在计算主机的独立管理环境中安装 `maintenance/requirements.txt`。管理员运行 `python -m maintenance.processes --pid <进程号>` 采样指定进程，查看主机指纹、进程名、归属、启动标识、CPU 百分比与累计秒数、常驻内存字节数和可获取的 NVIDIA 进程显存 MiB。显存无有效读数时显示 null。不会输出命令行参数。

管理员在工作区外用专用权限保存 JSON 文件。将采样结果的 `identity` 对象原样放入同名字段。对训练子进程设置 `kind` 为 `training`，填写 `job` 任务号及 `queue` 训练队列目录的绝对路径。其他允许管理的进程设置 `kind` 为 `other`。进程操作限同一系统账号，禁止登记系统进程和无关任务。

运行 `python -m maintenance.processes --registry <登记文件>` 核对操作与目标。确认后在原命令末尾加 `--confirm <本次确认码>`，90 秒内有效一次。训练任务检查同一运行尝试并通过个人或项目队列取消，无法核对时拒绝操作。其他进程经复核后通过 Windows 进程句柄终止或使用 Linux pidfd 发送 SIGTERM。应用可能自行处理 SIGTERM，发送后需核对退出状态。操作记录位于登记文件旁的 `.reviews.sqlite`。

## 仅开放 SFTP 的目标

在启动前设置 `$env:OPS_SFTP_ONLY = '1'`。连接后只开放文件管理，服务端拒绝终端、诊断和采样请求。目标无需 Python。演示环境也可用此设置强制 OpenSSH 只运行 internal-sftp。恢复默认模式时设置为 `0` 并重新创建相关容器。

使用专用的 OpenSSH 账号，在服务端用 ChrootDirectory 和文件权限限制可访问范围，`OPS_ROOT` 填隔离环境内的绝对工作目录。不要与其他写入者共用目录。SFTP 按路径逐级检查链接，无法像 Linux 目录描述符一样防止其他进程在检查后替换路径。服务端须提供 OpenSSH 长列表的链接数或 nlink、数字 UID 和权限。无法确认链接数的文件不可操作。覆盖使用同目录临时文件、版本复核和 posix-rename 扩展，不支持时拒绝覆盖。中断后先刷新确认结果，异常断线可能留下 .dab- 开头的临时文件。

## 会话和排查

- 运维会话绑定当前登录。离开页面会请求断开。失联超过 60 秒、10 分钟无操作或连接满 1 小时会自动清理，采样和空轮询不延长操作期限。退出登录撤销本次连接，改密撤销该账号的所有连接。
- 演示可用 `docker compose @stack logs --tail 50 ops` 查看时间、账号、主机、操作和结果。日志省略高频采样、终端收发、密码、密钥和文件正文。远端 SSH 服务、Shell 历史和主机审计有各自的记录设置。
- 在安装了 Playwright 和测试浏览器的开发环境中运行 `node tests/operations_smoke.cjs`。默认模式和设置 `OPS_SFTP_ONLY=1` 后各运行一次。该脚本创建独立项目、临时用户和 OpenSSH 目标，结束后清理自己的容器、卷和镜像。`tests/test_operations.py` 的文件与诊断用例需在 Linux 上运行，会话用例还需运维镜像内的 AsyncSSH。
