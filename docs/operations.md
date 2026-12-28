# 服务器运维

管理员从「算力与运维 → 服务器运维」进入，也可以从失败的训练任务选择「检查服务器环境」。先核对页面显示的 SSH 账号、目标和解释器。任务入口只带入失败信息，连接目标由部署配置固定。即使任务在训练容器中运行，连接也不会自动进入该容器。

## 在本地体验

使用 Docker Desktop 的 WSL2 Linux 容器和支持 `!override` 的 Docker Compose。在仓库根目录打开 PowerShell，使用独立项目名和未占用的端口。

```powershell
$env:DAB_PORT = '8773'
$stack = @('-p', 'dab-ops-demo', '-f', 'compose.yaml', '-f', 'compose.ops.yaml', '-f', 'compose.ops-demo.yaml')
docker compose @stack up -d --build --wait --wait-timeout 100
```

打开 [本地演示工作台](http://127.0.0.1:8773/#operations)。首次使用在自己的终端执行 `docker compose @stack exec -T web cat /var/lib/dab/setup-code.txt`，将一次性码填入首次设置页，创建这个工作区自己的管理员。请勿分享一次性码或写入日志。以后直接用工作台密码登录，连接前再验证一次。

演示目标是内部网络的 `lab@target`，没有映射 SSH 端口、宿主机目录或 Docker 套接字。SSH 密钥由演示项目首次启动时创建。工作目录在目标容器内，重建容器时文件会丢失。只放临时数据。用 `docker compose @stack stop` 停止演示，用相同参数的 `up -d --wait` 恢复。

## 排查一次训练失败

1. 连接后在「环境诊断」点「开始检查」。查看 Python、工作目录、可用空间、NVIDIA 驱动、Docker、依赖、PyTorch 和 CUDA。演示容器没有 GPU 和 PyTorch，这两类提示可用于练习排障。诊断会执行 `pip check` 并导入目标环境的 PyTorch，不安装包、不重启服务、不自动重跑任务。只连接可信环境。
2. 在「资源监控」查看曲线，或在终端侧栏观察。每次采样后间隔约 4 秒，保留最近 36 次读数。CPU 和网络速率需要两次有效读数。CPU、内存取自目标可见的 `/proc`，在容器内可能反映宿主机总量。网络汇总当前网络命名空间的非回环接口。磁盘统计工作目录所在卷。GPU 取目标的 `nvidia-smi` 结果，无法读取时不填零。使用 UUID 与训练容器唯一可见的 GPU 核对。设备编号可能不同，缺少 UUID 或训练端多卡时不推断对应关系。显存和利用率随采样时刻变化。
3. 在「SSH 终端」新建标签页。每次连接最多四个终端，支持分屏、全屏、调整尺寸、中文输入和 Ctrl+C。Ctrl+Shift+C 复制选区，Ctrl+Shift+V 粘贴需要浏览器剪贴板权限。终端使用远端登录 Shell 的起始目录和历史设置，可用 `pwd` 确认。终端按序收发，断线后请重新连接并先核对执行结果。关闭连接不能保证终止已在后台运行的任务。
4. 在「文件管理」浏览授权目录，拖入单个文件或上传，点击文件名编辑 UTF-8 文本。新文件拒绝同名覆盖。编辑保存会核对内容版本、所有者和写权限，二次确认路径后原子替换，保留普通权限位。替换会创建新 inode，不能保留原文件的所有扩展属性或 ACL。请避免同时从外部程序修改同一文件。只可删除文件或空目录。

默认文件操作使用 SSH 加密通道调用固定的 Linux Python 程序。路径按目录描述符逐级打开，拒绝链接、特殊文件和上级路径。单文件最大 2 MiB，每个目录最多列出 1,000 项。ZIP 支持存储和 Deflate，最多 128 项，合计 16 MiB，解压到新的 `文件名.unpacked` 目录。

## 接入自己的 Linux 测试机

默认的 `compose.yaml` 不启动运维服务。使用单独的非 root SSH 账号，限定其系统权限。**文件管理的目录限制不适用于交互式终端。** 终端能执行该账号有权执行的命令。不要授予免密 sudo 或 Docker 管理权限。仅将可信的 Web 工作区连接到运维服务。

- 默认模式的目标须支持 SSH 公钥登录、PTY、非交互命令和 `python3`。建议使用 Python 3.11 以上的 Linux 及支持 `renameat2` 的 glibc。配置真实、无符号链接的工作目录。检查训练环境时将 `OPS_PYTHON` 指向训练解释器的绝对路径。
- 在仓库外准备只读挂载的专用目录，放入 `id` 和 `known_hosts`。前者是该账号的专用私钥，当前服务不支持交互输入私钥口令。后者是通过可信途径核对过的 OpenSSH 主机公钥记录，非默认端口使用 `[主机]:端口`。容器 UID 10001 需能读取文件。指纹不匹配时先核对主机身份。
- 以下是新建独立测试工作区的示例，按实际情况替换配置。已有训练部署应沿用原项目名、端口和全部原有 Compose 文件，再追加 `compose.ops.yaml`。不要同时加载演示配置。

```powershell
$env:DAB_PORT = '8774'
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

## 仅开放 SFTP 的目标

在启动前设置 `$env:OPS_SFTP_ONLY = '1'`。连接后只开放文件管理，服务端拒绝终端、诊断和采样请求。目标无需 Python。演示环境也可用此设置强制 OpenSSH 只运行 internal-sftp。恢复默认模式时设置为 `0` 并重新创建相关容器。

使用专用的 OpenSSH 账号，在服务端用 ChrootDirectory 和文件权限限制可访问范围，`OPS_ROOT` 填隔离环境内的绝对工作目录。不要与其他写入者共用目录。SFTP 按路径逐级检查链接，无法像 Linux 目录描述符一样防止其他进程在检查后替换路径。服务端须提供 OpenSSH 长列表的链接数或 nlink、数字 UID 和权限。无法确认链接数的文件不可操作。覆盖使用同目录临时文件、版本复核和 posix-rename 扩展，不支持时拒绝覆盖。中断后先刷新确认结果，异常断线可能留下 .dab- 开头的临时文件。

## 会话和排查

- 运维会话绑定当前登录。离开页面会请求断开。失联超过 60 秒、10 分钟无操作或连接满 1 小时会自动清理，采样和空轮询不延长操作期限。退出登录撤销本次连接，改密撤销该账号的所有连接。
- 演示可用 `docker compose @stack logs --tail 50 ops` 查看时间、账号、主机、操作和结果。日志省略高频采样、终端收发、密码、密钥和文件正文。远端 SSH 服务、Shell 历史和主机审计有各自的记录设置。
- 在安装了 Playwright 和测试浏览器的开发环境中运行 `node tests/operations_smoke.cjs`。默认模式和设置 `OPS_SFTP_ONLY=1` 后各运行一次。该脚本创建独立项目、临时用户和 OpenSSH 目标，结束后清理自己的容器、卷和镜像。`tests/test_operations.py` 的文件与诊断用例需在 Linux 上运行，会话用例还需运维镜像内的 AsyncSSH。
