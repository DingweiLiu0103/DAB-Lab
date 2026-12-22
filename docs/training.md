# 在 Linux 上部署 DAB Lab 统一工作台

[返回首页](../README.md) · [Docker 基础部署与备份](docker.md)

打开同一个网址，登录一次即可在左侧导航切换模块。首页汇总训练与评测任务、模型和算力状态。旧书签 `/training` 会转到同一工作台的 `/#training`。

| 模块 | 常用操作 |
| --- | --- |
| 模型开发 | 保存表格和图片数据集，选择算法，发起训练，查看任务、下载权重和导出验证指标 |
| 模型评测 | 管理评测题集和模型连接，使用评测助手，发起实验、比较模型，按类型查看报告 |
| 算力中心 | 查看 CPU 配额、容器内存和 GPU 读数，管理任务队列 |
| 系统管理 | 添加、停用和启用训练成员，修改自己的密码，设置当前浏览器的系统名称和图标 |

工作区保留一名管理员。管理员可以访问全部训练资源、管理成员和调度，并使用原有的模型连接和评测数据。训练成员使用自己的账号，共享算力，只能访问自己创建的数据、任务、模型和验证报告。队列总量对成员可见。停用成员会撤销登录，已提交的任务继续执行。需要独立的评测权限和模型密钥时，使用[独立工作区](docker.md)。

训练集与评测题集分开管理。管理员的「评测报告」可以按评测实验和训练验证筛选。分类模型的验证准确率取自留出的验证样本，大模型实验沿用原有题集与判分协议，两类指标分别统计。下载的分类模型不能直接作为大模型 API 连接。

Web 容器负责统一登录、界面、权限和调度。训练进程在独立的 trainer 容器中读取队列，使用服务器 CPU 或分配的 NVIDIA GPU 运行 PyTorch。训练容器没有网络连接，只挂载训练卷，无权读取评测工作区或模型密钥。

## 在 Linux 部署

在已安装 Docker Engine 和 Compose v2 的 Linux 主机上从仓库根目录运行。新部署的示例使用项目名 `dab-platform` 和端口 8772。已有 Compose 工作区请先确认没有正在运行的任务，备份现有卷，并把命令中的项目名、端口换成原值。升级会复用账号、题集、实验和模型连接。旧训练记录归管理员管理，历史任务没有保存的逐类指标无法补算。

| 配置 | 浏览器访问方式 |
| --- | --- |
| 只用 `compose.yaml` | 本机统一工作台，可直接评测，训练页会提示启用训练服务 |
| 加载 `compose.training.yaml` | 同一工作台启用训练，支持本机访问和 SSH 端口转发 |
| 再设置 `DAB_PLATFORM_ORIGIN` | 通过指定 HTTPS 域名访问统一工作台，按登录账号授权 |

### 先用 CPU 验证

```sh
export DAB_PORT=8772
export COMPOSE_FILE=compose.yaml:compose.training.yaml
export COMPOSE_PROJECT_NAME=dab-platform
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
docker compose exec web cat /var/lib/dab/setup-code.txt
```

最后一行只在初始化时执行。用 SSH 转发时，在客户端执行 `ssh -N -L 8772:127.0.0.1:8772 user@server`，打开[工作台首页](http://127.0.0.1:8772/)。新工作区输入一次性码并设置管理员账号，已有工作区直接登录。不要在工单、截图或日志中保存初始化码。直接使用 HTTPS 时，可在配置好下一节后再初始化。

### 通过 HTTPS 访问统一工作台

为工作台准备独立域名与证书。示例将域名解析到同一台 Linux 服务器，Nginx 在宿主机终止 TLS。将示例域名替换成实际域名，不含路径或末尾斜线。使用非标准 HTTPS 端口时，来源中也要写明端口。

```sh
unset DAB_TRAINING_ORIGIN
export DAB_PLATFORM_ORIGIN=https://lab.example.org
docker compose up -d --wait
```

Nginx 示例放在 http 配置块中。替换证书路径，并按实际域名和端口调整。仅对受信网络开放 HTTPS，保留 Docker 的回环端口绑定。反向代理须原样传递 Host 与 Origin，不要把客户端来源统一改写为受信来源。

```nginx
limit_req_zone $binary_remote_addr zone=dab_login:10m rate=2r/s;

server {
    listen 443 ssl;
    server_name lab.example.org;
    ssl_certificate /etc/letsencrypt/live/lab.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/lab.example.org/privkey.pem;
    client_max_body_size 48m;
    proxy_buffering off;
    proxy_read_timeout 300s;
    proxy_set_header Host $http_host;
    proxy_set_header Origin $http_origin;
    location /api/auth/ {
        limit_req zone=dab_login burst=10 nodelay;
        proxy_pass http://127.0.0.1:8772;
    }
    location / {
        proxy_pass http://127.0.0.1:8772;
    }
}
```

运行 `sudo nginx -t` 检查后再重载 Nginx。浏览器打开配置的 HTTPS 地址，完成登录。服务器本机的 `curl -f http://127.0.0.1:8772/healthz` 用于健康检查。此时直接访问回环地址的其他页面返回 403。通过 HTTPS 登录的管理员可以打开「模型评测」，训练成员访问 `/api/state` 返回 403。外部工具的 MCP 和 REST 接口在此部署方式下关闭。

**从旧版升级**　只保留 `DAB_TRAINING_ORIGIN` 会继续限制该部署只提供训练相关功能。开放完整工作台时请从 `.env` 和当前终端移除旧变量，只设置 `DAB_PLATFORM_ORIGIN`，并确认允许通过此域名使用评测、模型连接及助手。两个变量不能同时设置。

### 启用 NVIDIA GPU

先确认宿主机 `nvidia-smi` 正常，驱动和硬件兼容所选 [PyTorch CUDA 13.0 构建](https://pytorch.org/get-started/previous-versions/)。安装并配置 [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)。如果需要重启 Docker，先协调其他正在运行的服务。

确认队列空闲后，在同一终端执行以下命令。默认分配一张卡，用 `nvidia-smi -L` 查编号，参见 [Compose GPU 分配](https://docs.docker.com/compose/how-tos/gpu-support/)。

```sh
export DAB_GPU_ID=0
export COMPOSE_FILE=compose.yaml:compose.training.yaml:compose.gpu.yaml
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec trainer python -c 'import torch; print(torch.__version__, torch.cuda.get_device_name(0))'
```

训练服务启动时执行一次优化器更新。GPU 版要求 CUDA 自检通过。页面显示 GPU 型号后，明确选中 GPU，提交 CNN 内置样例，在主机用 `nvidia-smi` 核对进程。若启动失败，运行 `docker compose logs --tail 80 trainer` 检查驱动、容器设备和内存。切回 CPU 时恢复两文件的 COMPOSE_FILE 并重新执行带 `--build` 的启动命令。

**保存部署配置。** 以上 export 仅作用于当前 shell。将最终使用的 COMPOSE_PROJECT_NAME、COMPOSE_FILE、DAB_PORT、DAB_PLATFORM_ORIGIN 和可选 DAB_GPU_ID 写入这份独立源码目录的本机 `.env`，每行一个键值，不带 export。维护、更新和备份时使用相同项目名与配置。已有部署先检查 `.env`，保留原有卷名、端口和其他配置。

## 训练与下载

1. 从「工作台首页」点击「新建训练」，输入任务名并选择算法。可先运行内置合成样例，验证流程无需 API Key。
2. 可以临时上传文件，或在「数据集管理」导入并保存文件供多次训练使用。原文件最多 16 MiB，需要 2–50 个类别，每类至少 5 个样本。
3. 选择 CPU 或 GPU、1–100 轮和 0.0001–0.1 的学习率。点击提交后，可关闭页面，重新登录查看进度。若提交时断网，先核对记录再手动重试。
4. 在「训练任务」查看逐轮损失和验证准确率。完成后从「模型管理」下载最后一轮的 `.pt`，或打开「验证报告」查看逐类精确率、召回率和 F1，导出含混淆矩阵的 JSON。验证准确率用于该次划分，正式使用前还需在独立测试集上验证。

| 算法 | 输入 | 处理 |
| --- | --- | --- |
| 逻辑回归 | UTF-8 CSV，首行为唯一列名，末列为类别，其余为 1–128 列有限数值，最多 20,000 行 | 用训练集均值与标准差归一化，线性分类 |
| 多层感知机 | 同上 | 隐藏层 64、32，ReLU |
| 卷积神经网络 | ZIP 根目录直接放类别文件夹，如 `猫/001.jpg`、`狗/002.png` | RGB 缩放到 32 × 32，两层卷积和池化，按整张图分类 |

ZIP 最多 2,000 张静态图片，解压后总计不超过 64 MiB，每张不超过 4 MiB、400 万像素。不要包含额外的根文件夹、系统隐藏文件、脚本或加密文件。数据在内存解码。训练按类别随机留出约 20% 验证，种子 42，批量 64，优化器 Adam，损失为交叉熵。

以下为内置表格样例训练四轮后的验证报告。样例用于检查流程，实际效果取决于数据和参数。

![表格分类任务的训练曲线、逐类指标与任务配置](screenshots/training-validation.png)

### 复用权重

在安装了训练依赖的仓库根目录，用以下代码读取自己下载的模型。权重可映射到 CPU。文件还包含类别顺序、列名、预处理统计量、训练参数、逐轮指标、验证统计和上传文件的 SHA-256。仅加载可信来源的文件。

```python
from pathlib import Path
import torch
from dab.training.data import pixels
from dab.training.run import model

checkpoint = torch.load("model.pt", map_location="cpu", weights_only=True)
meta = checkpoint["meta"]
algorithm = checkpoint["config"]["algorithm"]
net = model(algorithm, len(meta["columns"]), len(meta["classes"]))
net.load_state_dict(checkpoint["state_dict"])
net.eval()
if algorithm == "cnn":
    x = torch.from_numpy(pixels(Path("example.jpg").read_bytes()))
else:
    # 按 meta["columns"] 的顺序替换为自己的特征
    x = torch.zeros(len(meta["columns"]))
    x = (x - torch.tensor(meta["mean"])) / torch.tensor(meta["scale"])
with torch.no_grad():
    print(meta["classes"][net(x.unsqueeze(0)).argmax(1).item()])
```

## 运维与边界

- 单机、单训练进程、每次一个任务，最多 5 个未结束任务、50 条记录。单次限时 30 分钟。训练容器默认限制为 2 个 CPU 和 4 GiB 主内存，GPU 显存由所分配的设备提供。
- 默认按提交顺序处理。管理员可在「资源调度」暂停或恢复领取新任务，也可将某个排队任务移至队首。已开始的任务不受暂停影响。取消会停止任务，删除已完成记录将一并删除模型和验证报告。进程异常中断后，新进程接管时将中断任务标为失败，保留排队项。切换和重启可能需要等待约 20 秒。当前不支持断点续训、分布式训练、自定义脚本或模型在线推理服务。
- 每个工作区最多保存 20 个训练数据集。导入的数据保存在 training 卷的 SQLite 库中，直到手动删除。任务提交时会复制一份输入，删除数据集不会影响已提交的任务。任务结束后清空任务输入字段，包括临时上传的原件，模型和指标保留到手动删除。数据库空闲页及备份可能保留旧数据，按业务要求管理卷和备份。模型包含类别名和特征名，按敏感文件管理。
- 备份前先等队列清空，执行 `docker compose stop`，按[卷备份流程](docker.md)同时保存 workspace、model-keys、training 三个命名卷。恢复时对应同一工作区。不要删除使用中的卷。
- 验证可在安装 Playwright 的环境运行 `node tests/training_smoke.cjs`。它创建临时 Compose 项目、私有测试证书和临时账号，使用 CPU 训练三类模型，最后清理该项目。该测试不能替代目标主机上的 GPU 验收。
