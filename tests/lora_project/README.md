# LoRA 本地演练

以下为两项主机检查。独立训练镜像、分容器对比、训练授权与适配器回执见[断网容器回归](../../docs/sft.md#在断网容器中训练和对比)。语料检查只读三个指定文件。CPU 演练自行生成对话和微型模型，临时目录随运行结束删除。两者都不下载模型、不调用外部接口，也不会向工作台登记训练作业。

## 检查对话分区

在仓库根目录使用 Python 3.12 运行。只用标准库。

```powershell
python -m maintenance.sft_data --train train.jsonl --validation validation.jsonl --test test.jsonl
```

每个分区使用单独的本地 UTF-8 JSONL 普通文件，限 1 至 10000 行、4 MiB。每行一段完整对话。以下示例仅供一个分区使用。

```json
{"group_id":"order-demo-01","messages":[{"role":"user","content":"订单来自东区吗？"},{"role":"assistant","content":"是"}]}
```

- `group_id` 标记同一原始文档或会话，最多 128 个字符。每段对话含 2 至 64 条消息，每条正文最多 4096 个字符。开头可有一条 system，随后 user 和 assistant 交替，以 assistant 结束。
- 分组和各轮用户题面经 NFKC 规范化、大小写折叠与空白归一化。跨分区重复任一项都会拒绝，通用追问也会触发。检查无法识别所有语义近似样本。
- 分区内按完整消息去重。同一上下文出现不同目标回答时停止。输出各分区原始文件的 SHA-256、分组数、去重后样本数、目标回答数和重复数。正文和路径不写入摘要。

## 复现 CPU 演练

使用已安装 PyTorch CPU 与 NumPy 的隔离 Python 环境。未安装 PyTorch 时相应单测会跳过。实测版本为 Python 3.12 与 PyTorch 2.12.0+cpu。

```powershell
$env:OMP_NUM_THREADS = '2'
python -m unittest -v tests.test_sft_data tests.test_lora_cpu
python -m tests.lora_project.cpu
```

演练生成 16 段训练、4 段验证和 4 段独立评测对话。单层因果 Transformer 随机初始化，按 UTF-8 字节编码，只对助手回答和结束符计算损失。固定随机种子 73，输出层 LoRA 秩 4、缩放参数 8、学习率 0.04，训练 60 步。超出 96 个标记的对话直接拒绝。

训练函数只接收训练分区。重载前重新读入三个文件，与训练时保存的分区摘要和计数逐项核对，同时将两个权重矩阵的摘要与保存前留在内存的摘要比较。即使替换后的权重与文件内自带的摘要一致，也不能替代本次训练得到的适配器。

检查 `frozen`、`updated`、`reloaded` 和 `rollback`，并核对基座与适配器的独立题集摘要相同。输出包含逐题结果与每题平均耗时。显存与成本留空。合成题得分只用于核对流程，不能用于判断实际模型效果。演练里的 JSON 权重仅用于本次进程生成的两个数值矩阵。真实基座、训练作业与适配器管理仍按[微调方案](../../docs/platform-architecture.md#lora)另行验收。
