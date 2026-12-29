# 使用 Docker 部署 DataForge

[项目首页](../README.md) · [AI 构建业务题集](scenarios.md) · [使用指南](usage.md)

一个工作区包含一个管理员、自己的模型连接、草稿、数据和历史实验。建议给每位同事一份源码，在各自的机器上启动。机器上只需支持 Linux 容器的 Docker 和 Compose，镜像已包含 Python、Node.js 和 DeepSeek Harness 的运行依赖。

下文介绍基础评测部署。要在同一工作台增加模型开发、训练成员和算力调度，请看[统一工作台部署指南](training.md)。沿用项目名和端口，叠加训练配置即可。已有账号、模型连接与评测记录仍在原卷，训练数据使用第三个命名卷。

<a id="upgrade-dataforge"></a>
## 从 DAB Lab 升级

1. 在原部署目录运行 `docker compose ls -a`，核对实际项目名、配置文件顺序和卷。等正式实验完成并备份工作区、模型密钥、训练数据及已有扩展卷。原实验与报告仍可查阅。源码指纹变更后，中断实验需要复制配置重新运行。
2. 在部署目录现有的 `.env` 中保留或添加 `COMPOSE_PROJECT_NAME=dab-lab`（以实际旧项目名为准），也可每次使用 `-p 原项目名`。旧项目（包括 `dataforge`）在迁移前沿用原名。若统一改为 `data-forge`，先停写并备份全部卷，再将同一批数据恢复到 `data-forge_` 前缀的空卷，保留文件属主和权限。比对通过后再切换项目名、更新挂载和续期脚本并启动完整服务。保留旧卷用于回退。若登录页意外要求初始化，先检查项目名和卷，避免误建新工作区。
3. 用原配置组合运行 `docker compose config --services` 与 `docker compose config --volumes` 核对服务、卷，再按原部署流程完整构建、启动并检查 `docker compose ps -a`。确认原账号、历史报告和模型连接可用。回退时沿用相同的项目名、卷和旧版镜像，保留原配置备份。
4. 新命令使用 `python -m dataforge.reports.demo` 等入口。旧 `python -m dab.reports.demo` 仍可用。运行变量将 `DAB_` 前缀换为 `DATAFORGE_`，例如 `DAB_DATA_DIR` 改为 `DATAFORGE_DATA_DIR`。外部数据库目录从 `DAB_LAB_HOME` 改为 `DATAFORGE_HOME`。同一项请只配置一个名称，应用优先读取新名称。Compose 的端口等参数兼容旧变量。
5. 容器内源码目录为 `/opt/dataforge`，保留 `/opt/dab` 兼容链接。卷挂载点、UID、数据库、会话与报告格式保持不变。旧版外部助手配置仍可连接，新导出的 MCP 配置使用 `dataforge` 作为服务名。

## 项目和容器命名

默认项目名为 `data-forge`，服务名为 `web`。Compose 生成容器 `data-forge-web-1`、镜像 `data-forge-web`、网络 `data-forge_default` 和命名卷 `data-forge_workspace`、`data-forge_model-keys`。移动源码目录不会改变默认项目名。没有设置全局固定的 `container_name`，同一台机器可以运行多个实例。

项目名也决定使用哪组数据卷。旧版若按目录名部署过，请先在原目录用原配置执行 `docker compose ls -a` 和 `docker compose ps -a`，记下原项目名。确认没有运行中的实验并备份两卷后，用旧配置执行 `docker compose -p 原项目名 down` 保留卷。换用新配置时在所有命令加 `-p 原项目名` 即可复用旧卷。若直接改用新的项目名，平台会使用另一组卷，看起来像全新工作区。

## 首次运行

在含 [compose.yaml](../compose.yaml) 的目录中打开终端，执行下面两行。

```sh
docker compose up -d --build --wait
docker compose exec web cat /var/lib/dab/setup-code.txt
```

1. 用浏览器打开 [工作台](http://127.0.0.1:8770/)，粘贴第二行输出的一次性初始化码，设置自己的管理员和密码。初始化码在设置成功后自动删除，重新启动时使用已有账号登录。
2. 想先体验报告，直接打开[示例](http://127.0.0.1:8770/demo)。需要正式出题或评测时，进入「模型连接」填写自己的模型 ID、接口地址和密钥。
3. 点击「[评测助手](agents.md)」直接用自然语言设计题集、安排评测和查看统计。接入同机其他智能体时，复制界面生成的 MCP 配置或下载 OpenAPI 文件。
4. 需要手动编题或预览单次出题请求时，点击「数据集 → AI 构建题集」。可以直接写文本任务、上传业务表格，或让 AI 合成虚构数据。预览发送内容，确认后再发起有费用的请求。

安装应用依赖和拉取基础镜像需要网络。镜像内含固定版本的官方题目和验证器，首次启动生成 Retail 自测库。外部模型、私有数据和完整 DAB 数据库需要另行配置。默认仅将端口发布到 `127.0.0.1`。服务同时校验 Host 和 Origin，容器内的 `--container` 监听参数留给镜像入口使用。[Docker 端口发布说明](https://docs.docker.com/engine/network/port-publishing/)

## 接入模型和数据

- 使用 DeepSeek 等外部模型时，在「模型连接」选择对应供应商或获准的 OpenAI 兼容接口。出题模型、基线和候选模型可以分别配置。测试连接、出题和正式实验都可能产生费用。
- 模型服务运行在同一台宿主机上时，容器中的 `127.0.0.1` 指向容器自身。Docker Desktop 下可在自定义连接尝试 `http://host.docker.internal:8000/v1`，确认宿主的模型服务和防火墙允许该连接。Linux Engine 下可按实际网络配置可达地址。请勿为了连通而公开管理端口。[Docker Desktop 宿主网络](https://docs.docker.com/desktop/features/networking/networking-how-tos/)
- 浏览器上传 CSV、Excel、图片和 PDF 时无需挂载宿主目录。使用「本地目录导入」时，填写容器能看到的路径。额外挂载的数据目录建议只读，单独维护，避免把个人主目录挂进容器。
- 文件型 DAB 数据可在工作台按需下载。这个 Compose 项目只启动应用。PostgreSQL、MongoDB 及 Windows 专用准备脚本的环境需自行准备，详见[完整题库](usage.md#准备完整题库)。需要已有的外部数据库时，可通过单独的本地 Compose 覆盖文件传入 `DATAFORGE_POSTGRES_DSN` 和 `DATAFORGE_MONGO_URI`。核对实际数据后，在同一覆盖文件中设置公开版本标记 `DATAFORGE_POSTGRES_SNAPSHOT`、`DATAFORGE_MONGO_SNAPSHOT`，供[历史比较](usage.md#准备完整题库)使用。请勿将含密钥的文件交给同事或提交到仓库。

## 多个工作区

不同电脑使用默认配置即可。要在同一台机器创建另一个工作区，请同时使用不同的项目名和端口。以下为 PowerShell 示例，后续管理同一套服务也要使用相同项目名、目录与端口。

```powershell
$env:DATAFORGE_PORT = '8772'
docker compose -p dataforge-alice up -d --build --wait
docker compose -p dataforge-alice exec web cat /var/lib/dab/setup-code.txt
```

该实例的容器名为 `dataforge-alice-web-1`，地址是 [127.0.0.1:8772](http://127.0.0.1:8772/)。端口可选 1024–65535。回到默认实例前先换一个终端或移除本终端的 `DATAFORGE_PORT`。在 Bash 中可用 `export DATAFORGE_PORT=8772`。

Compose [项目名](https://docs.docker.com/compose/how-tos/project-name/)用于区分容器和命名卷。有宿主系统或 Docker 管理权限的人仍可访问这些卷。对于需要隔离访问的团队，请给各人独立受控的机器或虚拟机。应用没有提供公网多租户登录。可用[场景包](scenarios.md#给同事复用)传递经审核的题目。

## 跨服务离线恢复演练

[恢复工具](../maintenance/recovery.py)只读取停机导出副本，要求完成工作区与训练库的配对迁移。适用于分离 Fernet 密钥的 Linux 部署。Windows 本机 DPAPI 凭据需在原系统处理。目标目录必须尚不存在且相互独立。密钥和数据放在不同的加密存储中，分别限制访问。恢复测试应禁用网络和真实模型凭据。

1. 冻结写入与海豚计划，记录截止时间、在途实例和版本。等待数据库正常关闭，复制完整 `workspace/` 和 `training/` 到离线源目录。单独导出 `models.key` 到密钥源目录。不要复制临时身份、一次性码、明文服务令牌或活动数据库的旁路文件。
2. 源目录下写 `services.json`，例如 `{"release":"qa-1","ports":{"web":8771},"objects":false,"etl":false}`。用版本号关联保管的部署配置，恢复时重新审核环境变量和目标主机。可选 `snapshots/` 下按内容 SHA256 命名外部快照。
3. 启用对象存储时设 `objects=true`。按项目回执将指定代次的原始字节放到 `objects/<name_hash>/<generation>`。在 `objects/expires.json` 用 `<name_hash>/<generation>` 映射到实际保留期限的 Unix 秒。核对代次、大小、摘要和到期时间，不回退到最新版本。
4. 启用海豚时设 `etl=true`。分别保存冻结后的元数据库备份 `etl/metadata.dump`、含 code 与 version 的工作流数组 `etl/workflows.json`、含工作流 code 与 state 的计划数组 `etl/schedules.json`、交付目录 `etl/landing/`。所有计划均应为 OFFLINE。工具另存绑定和批次台账，校验共享快照并统计下游缺失引用。元数据库文件作为离线副本保存，未自动导入调度服务。包含凭据的海豚元数据需单独加密、限权存放。[临时 H2 停机恢复演练](../tests/etl_project/README.md#停机恢复演练)展示了在新卷启动和核对原实例的流程。

```powershell
python -m maintenance.recovery capture --source $stopped --keys $keySource --target $backup --vault $sealedKeys
python -m maintenance.recovery restore --source $backup --keys $sealedKeys --target $isolated --vault $isolatedKeys --max-age 86400
```

示例将备份最大年龄设为 24 小时。实际可接受数据损失由业务方按冻结时间设定，并扣除从冻结到执行 capture 的间隔。输出的 seconds 只计本地校验和还原耗时。单独记录停机、卷复制、服务启动和人工验收用时。恢复会暂停训练队列，停止项目预测服务并移除回滚目标，清空旧 Worker、计算节点密钥和项目流程发布授权，挂起待核对批次。只在隔离环境重签节点、重新授权连接。逐批核对原实例、共享快照和已删除下游，避免重建已删除的资源。经负责人确认后逐个启用计划。密钥库中的回执必须独立可信。两个输出目录中任一缺失都不能用作下一次恢复。

## 更新、备份和恢复

| 操作 | 仓库目录中的命令 |
| --- | --- |
| 检查状态与健康探针 | `docker compose ps`，浏览器访问 [healthz](http://127.0.0.1:8770/healthz) |
| 查看最近的启动日志 | `docker compose logs --tail=80 web` |
| 暂停、继续 | `docker compose stop`，随后 `docker compose start` |
| 更新代码后重建 | `docker compose up -d --build --wait` |
| 停止并移除容器，保留数据卷 | `docker compose down` |

先等已运行的实验结束再升级或备份。工作区卷 `workspace` 挂在 `/var/lib/dab`，保存账号、SQLite、题集源数据、票据和实验记录。密钥卷 `model-keys` 挂在 `/var/lib/dab-keys`，保存解密模型凭据用的本地文件。Linux 使用 [Fernet](https://cryptography.io/en/latest/fernet/)，Windows 原生运行沿用 DPAPI。两个环境的凭据不可直接互用。

停机后分别备份两个[命名卷](https://docs.docker.com/engine/storage/volumes/)，限制备份访问权限。恢复时匹配同一批次的卷、项目名和数据路径，保留文件权限与 UID/GID 10001。还原后登录，确认题集、草稿与实验记录，再检查模型连接。不要使用 `down -v` 清理仍在使用的工作区，它会删除数据卷。不要用丢失密钥卷的副本继续跑旧实验，需要重新配置连接并创建新实验。

启用训练的项目同时备份 `training` 卷并恢复到 `/var/lib/dab-training`。恢复前确保目标卷为空，并将原项目和演练项目分开。登录后用原成员查看数据集和模型归属，检查训练记录、验证分数及模型下载。可参考[测试项目恢复演练](development.md#docker-与-deepseek-harness-集成测试)，脚本只处理自身生成的测试数据。

忘记密码时，在自己的工作区停止服务，交互式重置管理员，随后重新启动。命令不会要求把密码放进命令行。

```sh
docker compose stop web
docker compose run --rm --no-deps web --reset-admin
docker compose up -d --wait
```
