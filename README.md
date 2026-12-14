# VideoMakeAgent

> 给它一个想法，让它自主完成导演、设计、编程、渲染、审视与重新创作。

我们希望创作者可以从一句话开始，和 AI 一起把想法拍成一部值得观众看完、记住的作品。创作者可以参与每一次取舍，也可以把整个创作任务交给 Agent。

## FreeYourAgent

**工程负责守住边界，Agent 负责在边界内发挥智慧。**

给 Agent 清晰的目标、必要的工具和足够的选择空间。Let Agent do it.

## 当前可用的能力

项目处于独立审片阶段。Director 在创作宿主中工作。渲染时可[记录实际绘制的文字](docs/TEXT_REVIEW.md)，供独立 Critic 查询。Critic 自主决定看哪些画面、查哪些文字、何时提交评语。首评封存后，Director 可以与 Critic 逐轮讨论。完整的自动创作流程仍在开发中。

## 从本地测试开始

以下示例在仓库根目录用 Python 3.12 和 PowerShell 运行。测试自行生成合成样片，使用模拟模型，无需提供作品或模型密钥。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests
```

## 评审自己的第一部作品

1. 准备恒定帧率视频和渲染时生成的 `drawn.json`，两者必须来自同一版本。建议把作品和运行记录保存在 `.local/` 下。
2. 按[运行说明](critic/README.md)选择视觉 API 或隔离的 Codex CLI。真实推理会向所选服务发送图像与消息，请先确认材料可用范围。
3. 在同一个终端中运行以下命令。首评从零张图片开始，使用只读工具获取证据。离线复核不再调用模型。

```powershell
$batch = '.local/' + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $batch
& $py -m experiments.critic_007.run $batch .local/cut.mp4 .local/drawn.json
& $py -m experiments.critic_007.audit "$batch/trial" .local/cut.mp4 .local/drawn.json
Get-Content "$batch/trial/raw.md" -Encoding utf8
```

首评完成后可选用[独立讨论会话](critic/README.md#discussion)。只读历史可使用 `--history`。请在本地保留原片、绘字记录及批次目录，不要提交凭据、私人作品或会话。
