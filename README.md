# VideoMakeAgent

> 给它一个想法，让它自主完成导演、设计、编程、渲染、审视与重新创作。

我们希望将视频创作全权交给 Agent。

人类提出需求，Agent 自主研究、构思、寻找素材、创作、审视与重新创作，最终交付一部值得观众看完、记住的作品。

**从想法到成片，无需人类参与创作过程。**

用户随时可以提供素材、表达偏好、提出修改或取消。这是用户的自由，作品的完成不依赖用户中途参与。

这是项目的目标，目前仍在开发中。公开的是其中一部分组件，见下文。

## FreeYourAgent

**工程负责守住边界，Agent 负责在边界内发挥智慧。**

给 Agent 清晰的目标、必要的工具和足够的选择空间。Let Agent do it.

## 当前可用的能力

目前公开的是独立审片、画面文字记录和本地创作库，完整的自主创作仍在开发中。Director 在创作宿主中工作。渲染时可[记录实际绘制的文字](docs/TEXT_REVIEW.md)，供独立 Critic 查询。Critic 使用独立的 LangChain Harness，自主决定看哪些画面、[复听哪些片段](critic/README.md#playback)、查哪些文字、何时提交评语。它也可以翻看片库里的外部参考片。首评写完后，Director 可以与 Critic 逐轮讨论。

## 从本地测试开始

Director 可用 [Creative Library](creative_library/README.md) 在本地收存影片和镜头说明，按字面或[按意思](creative_library/README.md#按意思找)检索，观看任意一段。查库、看片和听声音是[三个 MCP 工具](creative_library/README.md#director-的三个工具)，Claude Code 和 Codex 共用一个服务，画面直接出现在对话里。它们要先装 [uv](https://docs.astral.sh/uv/)。用户的偏好和做片子的经验是可以直接编辑的文本。新安装是空的，用 `add` 加入第一部影片。

以下示例在仓库根目录用 Python 3.12 和 PowerShell 运行。测试自行生成合成样片，使用模拟模型，无需提供作品或模型密钥。装了 uv 时，MCP 工具那组测试第一次会下载它们的依赖，没装就跳过。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests
```

## 评审自己的第一部作品

1. 准备恒定帧率视频和渲染时生成的 `drawn.json`，两者必须来自同一版本。建议把作品和运行记录保存在 `.local/` 下。
2. 按[运行说明](critic/README.md)选择多模态 API、其他 LangChain 模型或隔离的 Codex App Server。真实推理会向所选服务发送选取的画面、声音与消息，请先确认材料可用范围。仅授权画面时，先设置 `$env:VMA_CRITIC_AUDIO = '0'`。
3. 在同一个终端中运行以下命令。首评从没有画面的请求开始，由 Critic 自己决定看什么。

```powershell
$batch = '.local/reviews/片名_V1'
& $py -m experiments.critic_007.run $batch .local/cut.mp4 .local/drawn.json
Get-Content "$batch/trial/raw.md" -Encoding utf8
```

首评写完后，Director 用 `python -m critic.dialogue "$batch/discussion" --review` 读取原评语，再决定是否开启[独立讨论](critic/README.md#discussion)。可发送消息或让 Critic 先选话题，双方都可以停止交流。讨论需要当时那版影片。不要提交凭据、私人作品或会话。
