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
| 多层感知机 | 同上 | 默认隐藏层 64、32，ReLU |
| 卷积神经网络 | ZIP 根目录直接放类别文件夹，如 `猫/001.jpg`、`狗/002.png` | RGB 缩放到 32 × 32，默认两层卷积和两层池化，按整张图分类 |

ZIP 最多 2,000 张静态图片，解压后总计不超过 64 MiB，每张不超过 4 MiB、400 万像素。不要包含额外的根文件夹、系统隐藏文件、脚本或加密文件。数据在内存解码。训练按类别随机留出约 20% 验证，种子 42，批量 64，优化器 Adam，损失为交叉熵。

以下为内置表格样例训练四轮后的验证报告。样例用于检查流程，实际效果取决于数据和参数。

![表格分类任务的训练曲线、逐类指标与任务配置](screenshots/training-validation.png)

### 编辑网络结构

从侧栏「模型开发 → 模型编辑工作台」首次进入时，画布展示一个带并行分支和跳连的卷积神经网络（CNN）。点击「恢复默认结构」可从顺序网络开始。也可以在「模型训练 → 网络结构」点击「拖拽编辑」，继续编辑当前的多层感知机（MLP）或 CNN。逻辑回归只有一个分类层，从训练页进入工作台会切换到 MLP。

![模型编辑工作台，左边选择组件，中间拖动调整网络，右边修改层参数](screenshots/model-designer.png)

1. **读图**　沿箭头从输入读到分类输出。点选一层会高亮相连的路径，右侧显示输入和输出尺寸、可调参数及各层参数量。拖动画布空白处平移，用上方的加减号缩放，点击百分比适应画布。
2. **改层**　将组件拖到连线上插入，拖动已有层调整顺序。也可以点击组件追加层，在「层属性」里上移、下移、复制或删除。用滑杆或数字框修改输出维度，后续尺寸同步更新。按 Esc 取消拖动，画布上方可以撤销和重做。
3. **分支**　选中卷积、池化或全连接层，点击「并行分支」。新层与原层共用输入，默认将两路输出拼接。可分别调整每条分支的参数，或在「输入来源」改接其他上游层。
4. **跳连**　将层右侧的「＋」拖到后续层，也可先点击「＋」再点目标层。目标层之后会新增一个合并节点。两路宽度相同时默认逐元素相加，否则默认拼接。点选合并节点可以更改「合并方式」和「分支来源」。相加需要各维度相同，拼接沿通道或特征维进行，图像的高和宽仍须相同。
5. **训练**　点击「配置训练」核对数据和设备。工作台和训练页共用本次配置，切换这两个页面会保留临时文件。已选自有数据时，如需切换网络类型，请先在训练页改用内置样例。离开这两个页面或重新加载网页会丢失未提交的修改。只有「提交训练」会创建任务。

试试「分支示例」中的 CNN。第 2、3 层用 3×3 和 5×5 卷积核分别输出 8 个通道，第 4 层拼接得到 16 个通道，第 5 层再与第 1 层的 16 个通道相加。把第 2 层改成 12 个通道，第 5 层会提示 20 与 16 不匹配。将第 3 层改为 4 个通道即可恢复相加。切换「张量视图」可查看每层输出尺寸和元素数，图块大小、叠放数量和圆点数量为示意。

![张量视图展示两条卷积分支、跳连、池化和展平后的尺寸](screenshots/model-tensors.png)

训练页也支持直接点选网络图或下方的层。默认使用上一层的输出作为输入。分支只能引用同一阶段的上游层，不能跨越自动展平节点。所有可编辑层都要连到同一个分类输出。

![CNN 结构编辑器，第一层步幅改为 2 后展平维度变为 512](screenshots/training-architecture.png)

- **表格**　选择 MLP 和内置样例，把第一层输出维度从 64 改为 48，网络随即变为 `4 → 48 → 32 → 2`。逻辑回归只含线性分类层，可直接切换到 MLP 增加隐藏层。
- **图片**　尺寸按通道、高、宽排列。选择 CNN，把第一层步幅改为 2，第一层输出变为 `16 × 16 × 16`。经过后续池化、卷积和池化，`32 × 4 × 4` 自动展平为 512 维。添加全连接层后，分类层接收最后一个全连接层的输出。
- **增删与排序**　顶部按钮添加层，展开层后可复制、删除或上下移动。卷积和池化在展平前，全连接在展平后。MLP 至少保留一个隐藏层，CNN 至少保留一个卷积层。「恢复默认」只重置当前算法的结构。

| 层 | 可调参数 |
| --- | --- |
| 全连接 | 输出维度 1–1024 |
| 卷积 | 输出通道 1–128，方形卷积核边长 1–7，步幅 1–4，每侧填充 0 至核边长的一半向下取整 |
| 池化 | 最大或平均池化，窗口边长 2–4，步幅 1–4 |
| 合并 | 逐元素相加或拼接，分支来源 |

卷积和全连接可选择 ReLU、GELU、Tanh、Sigmoid 或无激活，并设置 0–90% 的丢弃率（Dropout）。编辑器最多配置 12 层，含合并节点，自动展平、激活、Dropout 和最终分类层不计入层数。为控制内存，模型参数最多 400 万，每个样本在可编辑层的输出元素总数最多 524,288。

表格输入特征数和分类输出数跟随数据。内置样例实时显示总参数量。自有文件由训练进程读取，提交前未知的维度以「特征数」「类别数」标记。训练进程按实际维度复核参数上限。训练完成后可在任务详情和验证报告中查看实际结构。点击「复用配置」从原配置新建训练，权重重新初始化，临时文件需要重新选择。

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
net = model(algorithm, len(meta["columns"]), len(meta["classes"]), checkpoint["config"].get("layers"))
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
