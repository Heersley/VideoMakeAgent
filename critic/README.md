# 独立 Critic 的运行方式

[LangChain 入口](harness.py) · [多作品工具](screening.py) · [开放评审调用](../experiments/critic_006/run.py) · [离线测试](../tests/test_critic_harness.py)

VideoMakeAgent 的创作与导演继续使用现有宿主。仅在独立 Critic 中使用 [LangChain](https://docs.langchain.com/oss/python/langchain/overview) 驱动模型与[工具](https://docs.langchain.com/oss/python/langchain/tools)循环。每次评审独立运行，不保存 [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) 检查点，不支持断线续跑。单轮预算用尽时，直连适配器清空可选动作并拒绝继续调用。

## 可执行权限

首评和讨论走同一个[纯推理适配器](inference.py)，不启动 Codex CLI、MCP 或其他 Agent 宿主。请求只含模型名、消息和流式开关。模型可以输出一条 JSON 动作建议。LangChain 仅执行由本地观察工具工厂注册的函数，检查名称、参数和预算。模型无权选择路径。对话中的反问是文本响应。这里约束的是模型的执行通道，Python 程序、所选推理服务及其管理者仍需可信。

运行 005–007 或继续讨论前，在当前进程设置以下变量。不要把凭据、作品或讨论记录提交到 Git。

- `VMA_CRITIC_URL` 为经授权的纯视觉推理服务的完整 Chat Completions URL，如 `http://127.0.0.1:8000/v1/chat/completions`。仅回环地址支持 HTTP。服务须接受内嵌 JPEG 并返回文本，不能是另带工具的 Agent 网关。
- `VMA_CRITIC_MODEL` 为该服务的视觉模型名。`VMA_CRITIC_API_KEY` 按需设置，使用 Bearer 认证。不会读取 Codex 登录信息或回退到 CLI。关闭 LangSmith 跟踪，仅向获准接收该批次图片与历史的服务发送请求。
- 历史 001–004 的 CLI 复现实验与当前 Critic 分开。旧 CLI 探针不能证明宿主工具完全不可用。旧会话可离线读历史，继续讨论时会向所选服务重发首评材料。

```python
from pathlib import Path
from critic.inference import InferenceModel
from critic.harness import review

model = InferenceModel(work=Path(".local/calls"))

messages = review(
    model, "cut.mp4", "drawn.json",
    "请独立评审这部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。",
    overview=[0.1, 2.9],
)
print(messages[-1].content)
```

指定恒定帧率视频、匹配该视频的[文字记录](../docs/TEXT_REVIEW.md)和概览秒数。两个可用动作分别为按关键词查画面文字的 `find_screen_text(query)`，以及按秒看一帧的 `inspect_frame(second)`。模型不能通过这两个接口指定文件路径。原有制作侧来源查询仍可用，独立审片默认不载入它。

多片评审使用 `run_agent(model, content, media_tools(films))`。每部作品绑定匿名编号、视频和查询函数。新片可用 `Film(video, make_screen_lookup(drawn, video=video))`，旧片可用 `legacy_film(video, index)`。可用动作包括复看单帧、均匀抽取区间六帧和查询文字。模型可直接作答。

<a id="discussion"></a>
## 首评后的双向通信

用[单片入口](../experiments/critic_007/run.py)完成独立评审，写完 trial 下的原始消息、动作和评语后，程序在同一批次的 discussion 目录创建 SQLite 会话。首次任务和观察工具保持不变。Director 在宿主侧通过本地命令调用[独立进程](dialogue.py)。沿用首评时的 Python 环境和批次目录。

```powershell
python -m critic.dialogue "$batch/discussion" --say "你最想先和我讨论哪项取舍？"
python -m critic.dialogue "$batch/discussion" --history
```

每条消息发起一轮，标准输出为 JSON。kind 为 question 时，Director 用下一次 --say 回答。reply 表示回复，也可继续追问。--history 只读双方对话，不调用模型。每轮可重新使用五次原片观察工具，调用方只发送希望 Critic 知道的文字。Director 与 Critic 之间无需常驻消息服务器。

每轮校验首评材料、恢复首评及讨论消息，成功后单独提交该轮。推理请求记录保存在 discussion/calls。历史与图片会重发，长会话会增加开销。使用本机绝对路径，保持原片、绘字清单和首评记录在原位。当前支持跨进程逐轮续谈，不支持正在推理时插话或后台主动推送。

## 联调边界

- 精确跳转仅支持恒定帧率（CFR）。OpenCV 解码后严格核对帧号。外部参考片若为可变帧率（VFR），按平均帧率换算的秒数可能偏离实际显示时间，不能据此断言某一时刻缺少内容。
- 用本地模拟服务验证请求和回填流程。真实模型的图像理解、服务端权限和计费取决于所选服务，首次联调先使用非私有样片。

## 本机验证

为避免干扰制作环境，可在仓库根目录创建独立虚拟环境。使用 Python 3.12。离线测试不调用模型。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests -v
```

[实验 005](../experiments/critic_005/REPORT.md) 的技术样片可用于直连联调。需要已配置的推理服务和支持中文的字体。默认字体为 Windows 微软雅黑，可用 `--font` 指定其他字体。

```powershell
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
& $py -m experiments.critic_005.run $batch
```

`trials/<id>/result.json` 保存每轮动作与结论，`calls/` 保存每次请求的附件、提示和运行记录。主持人可用批次根目录的 `mapping.json` 回查哪个样片添加了遮挡。页面上的历史样例链接仅在原实验机器可用。
