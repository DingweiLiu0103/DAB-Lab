# 本地 LoRA 版本登记、训练与独立对比

[待办 #101](../TODO.md#phase-f) · [微调设计](platform-architecture.md#lora) · [语料格式与 CPU 演练](../tests/lora_project/README.md)

`maintenance.sft_registry` 使用 Python 3.12 标准库，在本机先核对训练输入，再登记训练授权记录与适配器回执。预览只读，登记只写指定目录。命令不会下载或执行模型、渲染模板、启动训练、改变工作台连接或批准发布。已登记的 CPU 作业可另由[工作台审批与本机执行](#工作台审批与本机执行)流程处理。

## 准备本地文件

将以下目录分别放在本地受控存储中，用仓库根目录之外的实际路径替换示例路径。不要把权重、语料、授权文件或登记目录放入 Git。只读取可信来源的文件，不要使用网络目录、符号链接、目录联接或训练中仍会变化的文件。

| 目录 | 内容 |
| --- | --- |
| `base` | `config.json`、`tokenizer.json`、`tokenizer_config.json`、权重和一个对话模板。模板放在分词器配置的 `chat_template` 字段或独立 `chat_template.jinja`，二选一。可带 `special_tokens_map.json`、`generation_config.json`、`added_tokens.json` |
| `data` | [三个独立分区](../tests/lora_project/README.md#检查对话分区) `train.jsonl`、`validation.jsonl`、`test.jsonl` |
| `records` | 预先创建的单独登记目录，文件系统须支持硬链接，不能位于上述目录或适配器目录内 |
| `adapter` | 由训练执行器导出的 `adapter_config.json` 和 `adapter_model.safetensors` |

基座使用单个 `model.safetensors`，或 `model.safetensors.index.json` 加连续编号的 `model-00001-of-00002.safetensors` 等分片。登记工具核对索引到每个张量的映射、形状、数据区间和文件长度，逐块计算文件 SHA-256。限稠密 F16、BF16 或 F32 权重。拒绝额外脚本、Pickle 权重、需要 `auto_map` 的配置。此检查不验证数值是否有限、模型是否能加载、分词器语义或模板可执行性。

## 预览输入

在 `plan.json` 记录普通线性层 LoRA 参数。示例中的目标层须在实际基座内存在。显存预算单位为 MiB，CPU 演练填 0。登记时只核对预算字段，执行时的资源限制仍需单独验证。

```json
{
  "target_modules": ["q_proj", "v_proj"],
  "r": 8,
  "lora_alpha": 16,
  "lora_dropout": 0.05,
  "learning_rate": 0.0002,
  "batch_size": 2,
  "seed": 73,
  "max_length": 1024,
  "max_steps": 100,
  "gpu_mib": 8192
}
```

在仓库根目录运行以下 PowerShell 命令。

```powershell
$root = 'D:\isolated-sft'
$inputs = @('--base', "$root\base", '--data', "$root\data", '--plan', "$root\plan.json")
python -m maintenance.sft_registry @inputs
```

核对输出的 `inputs`、文件摘要、分区统计与参数。调整权重、分词器、模板、语料或训练计划后要重新预览。文件指纹包含换行和空格，参数相同但原文件字节不同也会产生新编号。

## 登记训练授权

在已确认具备相应训练权限后，从独立审批记录取得 `grant.json`。仅有模型 API 调用权的连接不能用于训练。下表列出文件的全部字段。

| 字段 | 值 |
| --- | --- |
| `purpose` | 固定字符串 `sft` |
| `reference` | 训练授权凭据的内部编号，1 至 128 个字符。不要填写 API 密钥 |
| `inputs` | 被批准的完整输入摘要 |
| `expires` | 授权有效期最后一天，使用 UTC 日期 `YYYY-MM-DD` |

```powershell
$approval = @('--grant', "$root\grant.json", '--registry', "$root\records")
python -m maintenance.sft_registry @inputs @approval
```

返回的 `run` 是输入与授权记录的登记编号，不能据此认定已经训练。对应文件为 `records/<run>.json`，记录授权文件指纹和截止日期，不写入授权原文、对话正文或本地路径。相同内容重复登记返回同一编号，既有记录损坏时拒绝覆盖。

## 核对适配器回执

从受信执行器单独取得 `receipt.json`，须恰好包含下列字段。下文[断网容器](#在断网容器中训练和对比)成功后会生成该文件。不要将待核对的适配器目录本身当作回执来源。

| 字段 | 值 |
| --- | --- |
| `run` | 执行前确认的原登记编号 |
| `config`、`weights` | 分别为适配器配置与权重文件的原始字节 SHA-256 |
| `image` | 训练镜像 SHA-256，64 位小写十六进制，不带前缀 |
| `steps` | 实际训练步数，正整数且不超过计划上限 |

```powershell
python -m maintenance.sft_registry @inputs @approval --adapter "$root\adapter" --receipt "$root\receipt.json"
```

命令重新读取输入、授权和已有登记。适配器限定 `LORA`、`CAUSAL_LM` 和计划中的目标层、秩、缩放及 dropout。对每个形状为 `[输出, 输入]` 的目标层，核对 PEFT 格式下 A 矩阵为 `[秩, 输入]`、B 矩阵为 `[输出, 秩]`。所有矩阵须配对，无额外张量。通过后写入 `records/<adapter>.json`，保留原 `run` 引用。

文件摘要只能核对内容一致性。授权方身份、许可真实性、撤销状态、回执来源和镜像运行情况需要在受信环境中另行验证。登记工具没有签名验证或发布权限。

## 工作台审批与本机执行

完整管理员进入「模型连接 → LoRA 微调」。这里只能操作由本机受信操作员登记到当前工作区的作业。浏览器不能上传权重、指定路径或镜像、执行命令、读取原始对话或调用付费模型。训练和独立评测都要单独批准。工作台没有 Docker 套接字，批准后需由本机操作员显式领取当前阶段。下列示例适用于本机 Python 启动的隔离工作区，连接到它的同一份本地 SQLite 数据库。不要将生产卷挂给训练容器。

1. 先按照上文完成输入预览、授权登记和下文的[独立镜像构建](#构建与合成回归)。本机桥接程序目前只接受 CPU 计划，`gpu_mib` 为 0。请将 `$root` 设为受控训练根目录，包含 `base/`、`data/`、`records/`、`plan.json` 和 `grant.json`。训练根目录与工作台数据目录必须分开。将 `$run` 设为本次登记返回的完整编号。
2. 在仓库根目录打开单独的 PowerShell，使用已初始化的测试工作区路径和本机已构建的受信镜像，执行下列命令。操作员需要本机 Docker 权限。不要在 Web 进程内执行此命令。

```powershell
$env:DATAFORGE_DATA_DIR = 'D:\isolated-workspace'
$job = @('--root', $root, '--image', 'dataforge-sft:local', '--run', $run)
python -m maintenance.sft_jobs stage @job
```

3. 管理员刷新 LoRA 作业列表，展开「版本、授权与参数」，核对输入、有效期、分区数量、镜像和参数。点击「批准训练」并确认。本机操作员再执行以下命令。默认只允许同一工作区内一个正在执行的微调或对比，单个容器上限 2 CPU 和 3 GiB 内存。

```powershell
python -m maintenance.sft_jobs train @job
```

4. 训练容器看不到独立测试集。完成后，适配器、训练回执和训练记录保存在 `artifacts/<adapter>/`。刷新并核对训练损失、验证损失和适配器摘要。点击「批准独立评测」并确认后，操作员执行以下命令。对比容器只挂载基座、核对所需的登记文件、适配器和独立测试分区。

```powershell
python -m maintenance.sft_jobs compare @job
```

5. 刷新后选择「逐题对比」。每页最多 25 题，按独立集原始去重顺序显示题号、是否通过和两次生成耗时。浏览器只读取汇总及该页结果。工作台保存作业和对比记录，不备份训练根目录。保留它才能再次核对适配器。

### 归档与报告中心

训练成功后，可以在作业卡片中归档适配器。等待领取、执行中和停止中的作业需先完成或取消。归档会撤销旧页面的操作版本并阻止新的评测审批，保留文件、历史成绩和原评测时间。恢复需要授权仍有效，后续评测需另行批准。两个操作均记入审计，不会加载模型或切换服务。

完整管理员可以从「打开完整报告」或「报告中心 → LoRA 微调」进入已完成的独立评测。展开「核对版本」可查看训练输入、适配器、独立题集和镜像摘要。总览复用常规报告的配对统计，点击胜、平、负数量可定位对应题目。逐题页可互换基线，按错题或题号筛选，点题号查看两次生成耗时。完整报告一次读取全部题号和脱敏结果，不包含原始对话、参考答案和调用轨迹。此处无法直接复跑、补题或调用助手。

每题各生成一次，末轮按含结束标记的完整序列精确匹配。平均耗时与 P95 包含预热，CPU 显存和未计价费用留空。样本结果只用于本次核对。

### 恢复后核对原文件

还原工作区和训练目录后，在有权读取训练文件的本机检查已训练的作业。使用原工作区、镜像和完整作业编号。可在归档期间执行，授权仍需有效。

```powershell
python -m maintenance.sft_jobs verify @job
```

`verified` 表示现有登记与当前工作区记录一致。操作员程序按作业记录定位适配器，复读基座、分词器、模板、三个分区、参数、授权、适配器配置和权重，核对回执的镜像和步数。只读取本机镜像标识，不启动模型容器，不改变归档、审批或评测状态。内容一致性检查不能证明授权仍未撤销，也不验证模型的实际输出。

提交作业、领取训练和领取对比都要求原始输入登记存在。领取对比时会再次核对适配器。若检查报错，请先从同一版备份找回原文件，确认版本后重新检查。检查不会补建登记或替换文件。若对比已排队，核对失败后审批仍在队列中，管理员可以取消。

### 本机试用切换与回退

仅供完整管理员与本机操作员在隔离环境试用已完成独立评测的 CPU 作业。先核对报告、版本、训练与推理授权。授权文件只记录训练许可，推理权限需另行确认。请用获准的测试输入，避免在终端历史、日志或管道中保留敏感信息。

1. 在作业卡片选择「批准本机试用 15 分钟」，核对后确认。时限从审批开始计算。一个工作区只允许一个试用会话，试用期间暂停领取微调训练和独立评测。
2. 操作员在独立的本机终端沿用上述 `$job` 参数，执行以下命令。用同一个支持试用的镜像完成训练、评测和试用。旧镜像不支持该模式时不要修改登记摘要。

```powershell
python -m maintenance.sft_jobs serve @job
```

3. 收到 `{"status":"ready","role":"base"}` 后，每次输入一行 UTF-8 JSON，例如 `{"message":"zone A"}`。只接收一个非空消息，最多 4096 字节，模板处理后还要能容纳 32 个新标记。每条独立生成，返回当前角色、审批版本、回答和生成长度。格式错误、超长或运行失败均结束本次试用。
4. 在网页刷新作业状态。核对报告后选择「切换至 LoRA」，确认后新请求使用 `adapted`。选择「回退至基座」后新请求使用 `base`。切换期间完成的旧版本回答会被丢弃，返回 `discarded`，不会自动重发。工作台只保存状态和审批审计。
5. 选择「停止本机试用」或结束输入。操作员进程会回收试用容器。若操作员进程意外退出，先停止网页中的旧审批，在本机核对容器是否已退出后再申请新会话。审批过期、授权到期或还原工作区会使旧会话失效。过期但未领取的审批可以点「停止本机试用」清除。其他作业领取资源时也会清理未领取的过期审批。

试用容器使用只读基座、适配器和登记材料，不挂载语料分区或输出目录。关闭 Docker 日志，禁用网络，不监听端口。操作员程序只把当前批准的模型角色传给容器。切换只作用于这次试用，既有实验、助手和其他服务连接保持原样。

### 取消与中断

刷新只读取已有状态。取消尚未领取的审批立即生效。运行时取消由本机操作员进程检查，待容器停止后作业转为已取消。迟到结果不能恢复审批或覆盖新作业。失败和取消后要再次人工批准相应阶段，服务不会自动重试。还原工作区备份时会取消在途审批和领取记录，已完成的报告保留。

若本机操作员进程意外退出，先在工作台取消作业，在原 Docker 引擎核对原容器。仅在该容器已经不存在时使用以下命令结束待取消状态。命令只检查本次领取编号对应的容器，不会停止其他容器或重新运行训练。若容器仍存在，需由操作员在原环境核实并处理。

```powershell
python -m maintenance.sft_jobs reconcile @job
```

### 工作台回归

使用已安装 Playwright 和 Chrome 的测试环境。脚本在临时目录生成合成基座、临时登录和独立工作区，不加载用户模型。测试结束后移除本次容器。

```powershell
$env:DATAFORGE_TEST_SFT_IMAGE = 'dataforge-sft:local'
node tests/sft_jobs_smoke.cjs
```

## 在断网容器中训练和对比

[独立镜像](../Dockerfile.sft)使用本机已有的 Python 3.12、PyTorch 训练镜像。测试在 Windows Docker Desktop 的 Linux x86_64 引擎运行。训练容器和对比容器顺序启动，均不需要工作台服务、Docker 套接字、模型 API 密钥或业务卷。不要将整份工作区挂入容器。

### 构建与合成回归

使用本机 Docker 上下文，确认 `dataforge-trainer-tests:cpu` 指向本地受信的基础训练镜像。测试所用版本为 PyTorch 2.12.0+cpu。镜像名称不同可在构建时使用 `--build-arg TRAINER=你的本地镜像名`。以下命令从仓库根目录运行，第一步只获取[锁定哈希的 Linux 依赖](../maintenance/sft-linux-amd64.txt)，已有离线包时跳过下载。

```powershell
$wheels = Join-Path $env:TEMP ('dab-sft-wheels-' + [guid]::NewGuid())
python -m pip download --no-deps --only-binary=:all: --require-hashes --python-version 3.12 --implementation cp --abi cp312 --abi abi3 --platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 --platform manylinux2014_x86_64 --dest $wheels -r maintenance/sft-linux-amd64.txt
docker build --network none --pull=false --build-context "wheels=$wheels" --tag dataforge-sft:local --file Dockerfile.sft .
python -m tests.lora_project.isolated dataforge-sft:local
```

[隔离回归](../tests/lora_project/isolated.py)自行生成一次性微型 Llama、快速分词器、合成对话和审批编号。检查冻结、更新、重载和关闭适配器，重新登记镜像与回执，在另一容器对同一题集生成。还核对额外挂载、错版、缺 CUDA 以及实际训练中止后的清理。容器内用户为 10001，输入只读，输出需允许该用户写入。

### 执行已登记的作业

仅在确认训练和评测授权后执行。受信调度方应从本机引擎读取镜像 ID 并按 ID 启动容器。参数 `--image` 记录调度方指定的 ID，执行器无法自行证明宿主机身份。将上一步返回的 `run` 作为 `--run`，保持原文件字节与登记时一致。每次准备一个新的输入目录和空的输出目录，未经审核的输入不可执行。输入文件集合必须恰好如下。

| 阶段 | 只读挂载到 `/input` 的内容 |
| --- | --- |
| 训练 | `plan.json`、`grant.json`、`records/<run>.json` 的副本 `run.json`、`train.jsonl`、`validation.jsonl` |
| 对比 | 同一份 `plan.json`、`grant.json` 和 `run.json`，另带 `test.jsonl`、训练返回的 `adapter/` 和 `receipt.json`、`records/<adapter>.json` 的副本 `adapter.json` |

以下为 CPU 运行示例，`gpu_mib` 应为 0。两个阶段分开执行。将 `$run` 设为核对过的登记编号。训练结束后，按[核对适配器回执](#核对适配器回执)登记 `train-out/result` 内的适配器和回执，并将返回的 `adapter` 设为 `$adapter`，再准备对比目录。示例的资源上限仅适用于微型基座。

```powershell
$image = docker image inspect dataforge-sft:local --format '{{.Id}}'
if ($LASTEXITCODE -ne 0 -or $image -notmatch '^sha256:[0-9a-f]{64}$') { throw '请核对本机镜像' }
$digest = $image.Substring(7)
$limits = @('--rm', '--pull=never', '--network=none', '--read-only', '--user=10001:10001', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--cpus=2', '--memory=3g', '--memory-swap=3g', '--pids-limit=96', '--tmpfs=/tmp:rw,nosuid,noexec,size=256m', '--mount', "type=bind,src=$root\base,dst=/base,readonly")
docker run @limits --mount "type=bind,src=$root\train-in,dst=/input,readonly" --mount "type=bind,src=$root\train-out,dst=/out" $image --image $digest --run $run
```

训练只用训练分区更新 LoRA，使用验证分区核对重载与回退。执行器限制为本地 `llama`、`qwen2` 配置和 safetensors，模型按 FP32 加载，不启用自定义模型代码。模板必须生成明确的助手起始标记，逐轮前缀与完整对话要一致。只对助手回答和结束标记计算损失。超长、目标含未知标记或前缀不匹配时停止。成功时一次性发布 `result/`，含 `training.json`、`adapter/` 和 `receipt.json`。只在退出码为 0 且回执核对通过后继续。停止容器使用 SIGTERM，正常取消返回 130。强制终止后不得使用未发布的临时目录。

```powershell
docker run @limits --mount "type=bind,src=$root\compare-in,dst=/input,readonly" --mount "type=bind,src=$root\compare-out,dst=/out" $image --image $digest --run $run --adapter $adapter
```

对比先用原基座生成，再加载已登记的适配器。只将最后一轮回答前的上下文传给生成函数。两次都使用贪心解码，上限 32 个新标记，要求剩余上下文足够，最后一轮答案含单个末尾 EOS 且不超过上限。逐题按完整标记序列精确匹配，记录在 `result/comparison.json`，含序号、通过与否、耗时、独立分区摘要和版本。两次的耗时均为生成阶段墙钟时间，未扣除预热。CPU 的显存与未定价成本留空。申请正数显存预算时需要单个可见 CUDA 设备，运行时限制 PyTorch 分配器并记录分配峰值。尚未验证 NVIDIA 实机、量化、真实业务模型与工作台发布。

## 主机回归

```powershell
python -m unittest -v tests.test_sft_data tests.test_sft_registry tests.test_sft_worker tests.test_lora_cpu tests.test_sft_jobs
```

前三组只需标准库。第四组使用 PyTorch CPU 和 NumPy，在临时目录训练微型基座的输出层适配器，再以合成授权记录和模拟镜像摘要验证版本绑定。没有 PyTorch 时第四组会跳过，不能据此判定训练通过。
