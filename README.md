# DAB Lab

[English](README_en.md) | 中文

用于比较大模型在数据分析与发票 OCR 任务中的表现。支持 Single-Pass SQL、ReAct、Plan-and-Execute 和 Direct LLM，可按模型、思考模式和题目查看成绩、耗时与调用记录。

[使用与部署](docs/usage.md) · [开发指南](docs/development.md) · [官方题库](official/README.md) · [历史验证记录](docs/baseline.md)

## 本机启动

Windows、Python 3.12。在仓库根目录运行以下命令。已有可用环境的工作区可直接执行最后一行或运行 `start.ps1`。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python start.py
```

打开 [本机工作台](http://127.0.0.1:8770)。首次使用时，选择 `.runtime/official-v6/setup-code.txt` 设置管理员。端口可用 `python start.py --port 8771` 修改。

1. 在「模型连接」配置供应商或自定义接口。可用 `python start.py --configure-key` 设置默认 Qwen4 连接。默认地址使用 HTTP，请只在可信网络使用。
2. 从「新建实验」选择系统自测的少量题目试跑。运行实验和测试连接会请求模型，可能产生费用。
3. 官方 DAB 固定了 17 组 104 道题的题目和验证器。[运行数据库需另行准备](docs/usage.md#准备完整题库)。[发票样本需在本机导入](docs/usage.md#中文发票识别)。

## 常用入口

| 任务 | 位置 |
| --- | --- |
| HTTP 接口、登录与静态资源 | [dab/web](dab/web/) |
| 实验配置、并发调度、判分 | [dab/evaluation](dab/evaluation/) |
| 模型供应商、连接与思考参数 | [dab/models](dab/models/) |
| 官方题库、数据库查询、OCR | [dab/datasets](dab/datasets/) |
| 统计分析、历史比较和离线复核 | [dab/reports](dab/reports/) |
| 浏览器页面、脚本和样式 | [static](static/) |
| 数据准备与导入 | [provision](provision/) |
| 回归测试与合成样本 | [tests](tests/) |

## 开发与验证

```powershell
python -m unittest discover -s tests -v
```

完整测试需 Node.js，使用临时目录和模拟模型。日常开发可[单独运行一个模块的测试](docs/development.md#回归检查)。

默认运行目录为 `.runtime/official-v6/`，可通过 `DAB_DATA_DIR` 切换。请勿让多个服务共用同一运行目录。密钥、真实发票、运行库和导出文件请保留在本地。备份和账号恢复见[使用说明](docs/usage.md#登录与管理)。
