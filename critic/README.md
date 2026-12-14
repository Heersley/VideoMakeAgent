# 独立 Critic 的运行方式

[LangChain 入口](harness.py) · [多作品工具](screening.py) · [开放评审调用](../experiments/critic_007/run.py) · [离线测试](../tests/test_critic_harness.py)

VideoMakeAgent 的创作与导演继续使用现有宿主。仅在独立 Critic 中使用 [LangChain](https://docs.langchain.com/oss/python/langchain/overview) 驱动模型与[工具](https://docs.langchain.com/oss/python/langchain/tools)循环。每次评审独立运行，不保存 [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) 检查点，不支持断线续跑。单轮预算用尽时，适配器清空可选动作并拒绝继续调用。

## 选择推理后端

首评和讨论共用[推理适配器](inference.py)。运行 005–007 或继续讨论前，必须在当前进程显式设置 `VMA_CRITIC_BACKEND`。未选择、配置错误、推理失败或审计失败都会停止，两个方向都不回退。关闭 LangSmith 跟踪，仅向获准的服务发送当前批次的图像和历史。不要提交凭据、原片或讨论记录。

两个后端都只给 Harness 提交 JSON 文本。首评可返回 `final` 或 `action` 和 `args`。观察工具由本地工厂注册，检查名称、参数及预算。基础工具为 `inspect_frame`、`inspect_clip`、`find_screen_text` 的子集。绑定获准参考快照时另开放 `search_reference`。文件由主持人绑定，模型无法通过工具指定路径。独立首评不提供通信工具，伪造发信、反问或跳过首评的请求也会被拒绝。

### 纯 API

```powershell
$env:VMA_CRITIC_BACKEND = 'api'
$env:VMA_CRITIC_URL = 'http://127.0.0.1:8000/v1/chat/completions'
$env:VMA_CRITIC_MODEL = 'your-vision-model'
```

- `VMA_CRITIC_URL` 为经授权的纯视觉推理服务的完整 Chat Completions URL，如 `http://127.0.0.1:8000/v1/chat/completions`。仅回环地址支持 HTTP。服务须接受内嵌 JPEG 并返回文本，不能是另带工具的 Agent 网关。
- `VMA_CRITIC_MODEL` 为该服务的视觉模型名。`VMA_CRITIC_API_KEY` 按需设置，使用 Bearer 认证。请求只含模型名、消息和流式开关。拒绝原生工具调用，不启动 CLI 或读取 Codex 登录信息。

### Codex 订阅

```powershell
$env:VMA_CRITIC_BACKEND = 'codex_isolated'
codex login status
```

本机实测 Windows 原生 `codex.exe` 0.177.4，使用 ChatGPT 文件登录。优先读取 `CODEX_HOME/auth.json`，未设置时使用 `~/.codex/auth.json`。只支持该登录方式，不使用 API 密钥或系统钥匙串。临时登录状态不会写回原目录。CLI 自行选择订阅模型，不读取 `VMA_CRITIC_MODEL`。登录失效时先在宿主恢复登录。

[进程适配器](codex_isolated.py) 每次推理启动一个新进程。同一次观察动作前后也分别启动。实际命令如下，按图片数重复 `-i`，无图时省略，UTF-8 提示从标准输入传入。

```text
codex exec --sandbox read-only --json --skip-git-repo-check --ephemeral --ignore-rules --strict-config -i frame_001.jpg -- -
```

1. **工作区**。拒绝位于仓库内的临时根目录。每次新建空的工作目录，仅写入按顺序解码的匿名 JPEG。发送前检查含工具返回值的完整提示，发现仓库绝对路径就停止。检查覆盖大小写、斜杠和 JSON 转义的反斜杠，无法识别画面中的文字或任意编码的路径。
2. **独立配置**。单独可写的 `CODEX_HOME` 初始只含鉴权文件和新生成的 [配置](https://learn.chatgpt.com/docs/config-file/config-reference)。使用空的 MCP 表，关闭应用、插件、钩子、记忆、宿主技能发现、子代理和历史持久化。忽略项目说明及用户、项目执行规则。子进程只继承必要的系统与代理变量，用户目录和临时文件指向本轮目录。进程退出、关闭句柄后在 `finally` 清理，Windows 文件占用时有限重试，清理失败报错。
3. **工具权限**。使用只读沙箱默认的禁网策略，关闭审批提权、网页搜索、Shell、统一执行、Code Mode 宿主及额外视觉工具。Windows 显式选择 [MXC](https://learn.chatgpt.com/docs/windows/windows-sandbox)，要求本机支持，不配置弱化回退。限制作用于沙箱内命令。CLI 本身仍须联网向模型服务认证和提交材料，并在临时主目录写入运行状态。
4. **实时审计**。逐行只接受 `thread.started`、`turn.started`、单条最终文本 `item.completed`、`turn.completed`，再检查流结束及退出码。0.177.4 可在回合开始前发一条 Code Mode 已禁用的配置通知，按完整事件精确匹配一次。原生工具、未知或畸形事件、额外消息、截断流一律阻断，终止仍在运行的进程。成功记录含 `events.jsonl` 和 `run.json`。失败时保留已通过的事件前缀，隔离违规写入 `inspect`，不将输出交给 Harness。版本变化时先核实新事件格式。

**安全边界**。空目录和路径检查减少材料泄漏，只读策略仍可能允许读取其他文件。事件审计只能发现 CLI 已报告的行为，无法撤销已经发生的副作用。零原生工具事件不能证明宿主没有其他能力。仍需信任本地程序、CLI、机器级策略及推理服务。严格盲评可再用容器或独立虚拟机隔开仓库、用户文件及凭据，限制服务出口，未经核验的结果标为非盲。历史 001–004 的 CLI 复现实验独立于本适配器。

### 单片首评 · FreeYourAgent

选择任一后端后，在仓库根目录运行。原片须为恒定帧率，并提供匹配该版本的[绘字记录](../docs/TEXT_REVIEW.md)。

```powershell
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
python -m experiments.critic_007.run $batch cut.mp4 drawn.json
python -m experiments.critic_007.audit "$batch/trial" cut.mp4 drawn.json
```

首个请求只包含独立评审任务、用户明确偏好、匿名编号 A 和视频时长，以及角色、动作协议、可用工具与剩余预算。图片和文字记录按需获取。Critic 自选首个观察动作、顺序和结束时机，可以直接作答。主持人可从 `trial/result.json` 和 `trial/calls` 核实结论依据。

| 工具 | Critic 可以决定什么 |
|---|---|
| `inspect_frame(film, second)` | 看哪一瞬间 |
| `inspect_clip(film, start, end, pages=0)` | 看全片或某个区间。默认返回六帧，选 1 至 6 页时改为带时间的概览拼图，每页十二帧。区间不含终点 |
| `find_screen_text(film, query)` | 按哪个关键词查画面文字及时间 |
| `search_reference(query, offset=0)` | 仅在本轮开放参考时可用。按中文关键词查询或用 * 浏览，每页 5 项。是否检索、是否观看和是否采纳均由 Critic 决定 |

**可选参考**。按[Creative Library 说明](../creative_library/README.md)准备获准的外部片段，在运行单片入口时同时添加 `--references 库目录 --work 待评作品编号`。库目录是包含 catalog.sqlite 的文件夹。使用已核对的作品编号排除其他版本。首个请求不含检索结果、目录清单、Director 的使用记录或图片。查询命中后可用返回的匿名编号调用 inspect_frame、inspect_clip。时间相对于获准片段的起点，参考片没有绘字查询权限。检索与查看各计一次，合用原有预算。

启用后，参考索引哈希写入 result.json，片段哈希保存在索引内。封存、讨论及离线复核校验 `trial/references/`，不访问活动库。请保留该目录。参考批次的离线复核还会对照当前版本的完整工具定义，请使用当时的代码与依赖。隔离 Codex 的事件流会重新接受同一套检查。首评档案与讨论分开保留，禁用 Python 优化模式运行 audit。

单片首评最多调用 10 次，Critic 可随时结束。一次概览请求最多抽取 72 帧，按一次调用计，未请求时不会生成概览。后续推理会重发历史附件，页数越多，图像开销越大。首评预算保存在 `trial/result.json` 的 `action_budget` 中，旧版 007 未记录此字段的档案按 5 次复核，兼容当时的预附概览。历史实验 005 和 006 保留各自的调用预算。制作侧来源查询仍可用，独立审片默认不载入它。

多片评审使用 `run_agent(model, content, media_tools(films))`。每部作品绑定匿名编号、视频和查询函数。新片可用 `Film(video, make_screen_lookup(drawn, video=video))`，旧片可用 `legacy_film(video, index)`。

<a id="discussion"></a>
## 首评后的双向通信

用[单片入口](../experiments/critic_007/run.py)完成独立评审，写完 trial 下的原始消息、动作和评语后，程序在同一批次的 discussion 目录创建 SQLite 会话，记录首评文件、原片与绘字清单的 SHA-256。Director 在宿主侧通过本地命令调用[独立进程](dialogue.py)。沿用首评时的 Python 环境和批次目录。

**Director 先读首评，自主决定是否沟通。** `--review` 校验封存材料并返回原评语，`--history` 读取讨论历史。两者都不会请求推理或创建对话轮次。Director 可以到此为止。

```powershell
python -m critic.dialogue "$batch/discussion" --review
python -m critic.dialogue "$batch/discussion" --history
```

如需交流，Director 可以选择以下任一入口，每次调用只开一轮。

| Director 在宿主中执行 | 作用 |
|---|---|
| `python -m critic.dialogue "$batch/discussion" --message-critic "我想听听你对这个取舍的看法。"` | 调用 `message_critic` 发送文字。已有的 `--say` 和 Python `discuss` 继续可用 |
| `python -m critic.dialogue "$batch/discussion" --invite` | 只发出开放讨论的通知，由 Critic 自己选择话题或保持沉默 |

**Critic 自主决定是否发消息。** 只有在 Director 开启的讨论轮中，适配器才向模型提供 LangChain 工具 `message_director(message)`。它只接受一条文字，接收方绑定为当前会话的 Director。Critic 可以提出新话题、反问、回应或表达异议。调用 `{"action":"message_director","args":{"message":"…"}}` 会结束本轮，完整性复核并提交成功后交给 Director。也可用 `{"pass":true}` 结束本轮，记录选择但不生成回复文字。

返回 JSON 的 `kind` 为 `message` 或 `pass`，旧协议的 `question` 和 `reply` 仍可读取。每轮可自主使用与首评相同的观察工具，最多观察 10 次。发送或跳过独立于观察预算。双方都能结束交流，没有最低轮数、自动续问或自动改片。是否读完评语由 Director 判断，代码校验首评封存状态及内容完整性，不设置已读回执。

每轮校验首评材料、恢复首评及讨论消息，成功后单独提交该轮。SQLite 保存材料路径、摘要和后续讨论消息，须保留原片、绘字清单及 trial 下的 messages.json、raw.md、result.json。首评与讨论的请求附件、提示和运行记录分别保存在 trial/calls 和 discussion/calls，独立于临时目录。历史与图片会重发，长会话会增加开销。当前支持跨进程逐轮续谈，不支持正在推理时插话、后台主动推送或自动跨作品学习。

## 联调边界

- 精确跳转仅支持恒定帧率（CFR）。OpenCV 解码后严格核对帧号。外部参考片若为可变帧率（VFR），按平均帧率换算的秒数可能偏离实际显示时间，不能据此断言某一时刻缺少内容。
- 纯 API 用本地模拟服务验证请求和回填流程。Codex 使用 005 的合成样片走 007 首评，封存后再追问复看单帧。用量和计费以所选服务为准。

## 本机验证

为避免干扰制作环境，可在仓库根目录创建独立虚拟环境。使用 Python 3.12。离线测试不调用模型。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests -v
```

[实验 005](../experiments/critic_005/run.py) 的技术样片可用于双后端联调。先按上文选择并配置一个后端。默认字体为 Windows 微软雅黑，可用 `--font` 指定其他字体。

```powershell
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
& $py -m experiments.critic_005.run $batch
```

`trials/<id>/result.json` 保存每轮动作与结论，`calls/` 保存每次请求的附件、提示和运行记录。主持人可用批次根目录的 `mapping.json` 回查哪个样片添加了遮挡。
