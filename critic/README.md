# 独立 Critic 的运行方式

[LangChain 入口](harness.py) · [多作品工具](screening.py) · [开放评审调用](../experiments/critic_007/run.py) · [离线测试](../tests/test_critic_harness.py)

VideoMakeAgent 的创作与导演继续使用现有宿主。仅在独立 Critic 中使用 [LangChain](https://docs.langchain.com/oss/python/langchain/overview) 驱动模型与[工具](https://docs.langchain.com/oss/python/langchain/tools)循环。每场首评从全新上下文开始。观察使用同一场会话。封存后才可创建讨论会话并跨命令续谈。观察预算耗尽时，仍可提交首评、发送消息或保持沉默。

## 选择推理后端

首评和讨论共用[推理适配器](inference.py)。运行 005–007 或继续讨论前，必须在当前进程显式设置 `VMA_CRITIC_BACKEND`。未选择、配置错误、推理失败或审计失败都会停止，不自动切换服务。关闭 LangSmith 跟踪，仅向获准的服务发送当前批次的媒体和历史。不要提交凭据、原片或讨论记录。

[通信协议](protocol.py)要求所有后端只向 Harness 提交 JSON 文本。首评可返回 `final` 或 `action` 和 `args`。观察工具由本地工厂注册，检查名称、参数及预算。基础工具为 `inspect_frame`、`inspect_clip`、`find_screen_text` 的子集。绑定获准参考快照时另开放 `search_reference`。文件由主持人绑定，模型无法通过工具指定路径。独立首评不提供通信工具，伪造发信、反问或跳过首评的请求也会被拒绝。

### 纯 API

```powershell
$env:VMA_CRITIC_BACKEND = 'api'
$env:VMA_CRITIC_URL = 'http://127.0.0.1:8000/v1/chat/completions'
$env:VMA_CRITIC_MODEL = 'your-vision-model'
```

- `VMA_CRITIC_URL` 为经授权的多模态推理服务的完整 Chat Completions URL，如 `http://127.0.0.1:8000/v1/chat/completions`。仅回环地址支持 HTTP。服务须接受内嵌 JPEG 并返回文本，不能是另带工具的 Agent 网关。
- `VMA_CRITIC_MODEL` 为该服务的视觉模型名。`VMA_CRITIC_API_KEY` 按需设置，使用 Bearer 认证。请求只含模型名、消息和流式开关。拒绝原生工具调用，不启动 CLI 或读取 Codex 登录信息。

### Codex 订阅

使用已登录的本机原生 Codex CLI。用 ChatGPT 订阅进行推理会消耗该账号的额度。配置只接受 ChatGPT 文件登录。环境变量 VMA_CRITIC_CODEX_MODEL 可选，未指定时沿用 CLI 的默认模型。

```powershell
$env:VMA_CRITIC_BACKEND = 'codex_isolated'
codex login status
```

- [App Server](app_server.py) 使用 stdio 和临时线程。正常观察只追加新消息和媒体。折叠改变了已发出的历史时，在同一进程内另开临时线程，按当前可见证据重建。素材路径、工具实现和预算执行都留在本地。模型不得使用原生工具。进程启动一次，正常结束或异常时回收临时配置。旧版 exec 记录仍可复核。
- 每场设置临时空工作区和独立的 CODEX_HOME，仅复制 ChatGPT 登录状态并重写配置。隔离环境关闭项目文档、插件、记忆、子代理、Shell、搜索等，使用只读沙箱。Windows 需要 MXC。线程启动核验空历史、无外部指令来源、非持久、只读和禁网配置。CLI 本身需要联网完成认证与推理。
- 独立角色通过 baseInstructions 提交。核对线程、轮次、输入回显、最终回答和用量，拒绝未识别事件、宿主动作和审批请求。只记录审计所需的事件字段，附件与回答通过摘要关联。失败不交付。已用 Windows 原生 CLI 0.178.0-alpha.5 验证，版本差异可能导致严格审计停止。
- 只读执行环境不能证明所有宿主文件不可读。宿主仍可能附加工具定义、技能、权限和运行环境说明。零原生动作事件不能证明不存在宿主影响。未独立核实的样本标为非严格盲评。连续会话也不保证模型服务只收到一次历史图片。

### Claude Code 订阅

使用已登录的本机原生 Claude Code CLI，推理消耗该账号的订阅额度，并与同一账号上的 Director 共用。`VMA_CRITIC_CLAUDE_MODEL` 可选，例如 `opus`，未指定时由 CLI 决定，实际模型记录在每次调用的 `run.json`。

```powershell
$env:VMA_CRITIC_BACKEND = 'claude_isolated'
$env:VMA_CRITIC_CLAUDE_MODEL = 'opus'
```

- [适配器](claude_isolated.py)使用官方 `claude -p` 的双向 stream-json 协议。一场独立首评维持一个持续推理会话。讨论由[工作进程](worker.py)跨命令复用，一次交流结束后会话继续保留，闲置、失败或配置变化时退出。首评与讨论、不同作品和不同批次都用各自的进程。
- 每个进程在仓库外的临时空目录运行，不保存会话。用 `--safe-mode` 关闭 CLAUDE.md、记忆、技能、插件、钩子、MCP、自定义命令和代理，用 `--restricted` 忽略用户、项目和本地设置，`--tools ""` 不提供任何内置工具，并关闭 Claude Code 自身的上下文压缩。Critic 角色以文件作为完整系统提示。只继承登录，丢弃 API 密钥、提供方切换和上级会话的环境变量。
- 正常情况只追加新增的行、首次出现的附图和当前状态。系统提示、历史前缀或附件前缀与 LangChain 当前可见的上下文不一致，或上一轮未被 Harness 接受时，丢弃该进程，用当前可见视图另起会话。折叠后的新会话只收到占位文字和摘要，收不到被移除的原件。恢复把原件附在末尾，通常继续追加。消息、证据、工具、权限和上下文管理始终由 LangChain 决定，推理会话可以替换和重建。
- 首轮启动事件须显示无工具、无 MCP、无技能和命令、只有内置插件、使用订阅登录且在临时目录。每轮只接受同一会话的一条助手消息，内容限文字和推理块。工具调用、未识别事件（含压缩边界）、两轮之间的额外输出和非成功结果都会停止并丢弃会话。整段回答被单层代码块包裹时只去掉这一层，原文保留在 `events.jsonl`，`run.json` 记 `fenced`。离线审计按记录重算每轮是追加还是重建，并核对会话编号、发送内容摘要和事件。0.19.0 的无状态记录仍可复核。
- Claude 只接收图片，不提供听声音和原生视频，带声音证据的旧讨论会在发送前停止。2.1.348 实测中，模型看不到项目指引、记忆、工具或仓库路径，但 Claude Code 仍附带临时目录、系统平台、日期、模型信息和账户邮箱。它们与作品无关，不影响盲评。
- 2.1.348 真实订阅验收中，同一进程的后续轮次每轮先发一次同会话的启动事件，`num_turns` 为 1。没有其他事件类型、轮次之间的输出或压缩。模型报告后续轮次没有新增提醒，仍能看到之前的附图。`run.json` 的 `usage` 为本轮用量。`cost_usd` 记录 Claude Code 的 `total_cost_usd`，是该会话到此为止的累计值，统计时每个会话取最后一次，不能逐轮相加。它按标价在本地估算，不是订阅账单。
- 官方文档说明，请求超出媒体限制时 Claude Code 会移除最早的图片和 PDF，本机 CLI 中也有按 token 缩放图片的逻辑。验收只用了不超过 60 张小图，未触及这些阈值，也未确认移除时是否发出事件。命令行回显和进程复用都不能证明模型实际可见的内容，也不等于节省订阅额度。
- Windows 需要原生 `claude.exe`。全局权限模式为 bypass 时，适配器显式使用 default，无工具时不影响结果。

### Antigravity（预留）

`antigravity_isolated` 已登记，选择后直接报错。Antigravity CLI 的无界面模式按文档只接受文字输入，也没有关闭内置工具或替换系统提示的开关，因而无法在隔离状态下看片。等它支持图片输入和关闭工具后，按 [claude_isolated.py](claude_isolated.py) 的约定在 [antigravity_isolated.py](antigravity_isolated.py) 补全。需要 Gemini 模型时，可先用 `langchain` 后端和 Gemini API。

### 其他 LangChain 模型

安装所选提供方的 LangChain 集成包，按该提供方配置授权。以下仅展示选择方式，运行前核对服务、费用和材料权限。

```powershell
$env:VMA_CRITIC_BACKEND = 'langchain'
$env:VMA_CRITIC_MODEL = '提供方:模型名'
```

[模型接入](providers.py)使用 init_chat_model。也可以向 Python 的 screen 和 message_critic 传入 model 参数，提供一个已配置且未绑定宿主工具的 BaseChatModel。它要能处理系统说明、文字和内嵌 JPEG，并返回单条协议 JSON。LangChain 的标准内容块用于提取可共享内容，模型私有推理和 SDK 元数据不进入下一次请求。各后端共用消息解析、参数校验、工具预算和审计。用户显式更换后端后，获准的已有上下文将交给新后端。请先检查授权范围。第三方供应商的可用性和费用需要单独确认。

### 单片首评

选择任一后端后，在仓库根目录运行。原片须为恒定帧率，并提供匹配该版本的[绘字记录](../docs/TEXT_REVIEW.md)。

```powershell
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
python -m experiments.critic_007.run $batch cut.mp4 drawn.json
python -m experiments.critic_007.audit "$batch/trial" cut.mp4 drawn.json
```

首个请求只包含独立评审任务、用户明确偏好、匿名编号 A 和视频时长，以及角色、动作协议、可用工具与剩余预算。画面、音轨和文字记录按需获取。Critic 自选首个观察动作、顺序和结束时机，可以直接作答。主持人可从 `trial/result.json` 和 `trial/calls` 核实结论依据。

| 工具 | Critic 可以决定什么 |
|---|---|
| `inspect_frame(film, second)` | 看哪一瞬间 |
| `inspect_clip(film, start, end, pages=0, mode="sample", fps=0)` | 按区间取[抽帧、动态画面或声音](#playback)，可同时查看画面和听音 |
| `find_screen_text(film, query)` | 按哪个关键词查画面文字及时间 |
| `manage_context(operation, evidence, summary="")` | 有了观察结果后，可按本场证据编号保留、解除保留、折叠或恢复 |
| `search_reference(query, offset=0)` | 仅在本轮开放参考时可用。按中文关键词查询或用 * 浏览，每页 5 项。是否检索、是否观看和是否采纳均由 Critic 决定 |

**可选参考**。按[Creative Library 说明](../creative_library/README.md)准备获准的外部片段，在运行单片入口时同时添加 `--references 库目录 --work 待评作品编号`。库目录是包含 catalog.sqlite 的文件夹。使用已核对的作品编号排除其他版本。首个请求不含检索结果、目录清单、Director 的使用记录或图片。查询命中后可用返回的匿名编号调用 inspect_frame、inspect_clip。时间相对于获准片段的起点，参考片没有绘字查询权限。检索与查看各计一次，合用原有预算。

启用后，参考索引哈希写入 result.json，片段哈希保存在索引内。封存、讨论及离线复核校验 `trial/references/`，不访问活动库。请保留该目录。参考批次的离线复核还会对照当前版本的完整工具定义，请使用当时的代码与依赖。隔离 Codex 的事件流会重新接受同一套检查。首评档案与讨论分开保留，禁用 Python 优化模式运行 audit。

单片首评最多观察 10 次，Critic 可随时结束。一次概览请求最多抽取 72 帧，按一次观察计，未请求时不会生成概览。首评预算保存在 `trial/result.json` 的 `action_budget` 中，旧版 007 未记录此字段的档案按 5 次复核，兼容当时的预附概览。历史实验 005 和 006 保留各自的调用预算。制作侧来源查询仍可用，独立审片默认不载入它。

多片评审使用 `run_agent(model, content, media_tools(films))`。每部作品绑定匿名编号、视频和查询函数。新片可用 `Film(video, make_screen_lookup(drawn, video=video))`，旧片可用 `legacy_film(video, index)`。

<a id="playback"></a>
## 动态画面与声音

单片首评和后续讨论共用 [`inspect_clip`](playback.py)。Critic 决定是否取片、起止时间、播放内容和采样密度。每次请求计一次观察，画面与声音可以一起取得。时间单位为秒，区间包含起点，不含终点。

| `mode` | 实际交给模型的内容 |
|---|---|
| `sample` | 保留原有默认行为，均匀抽六帧。`pages` 为 1 至 6 时返回带时间的概览拼图，每页抽十二帧。仅此模式接受非零 `pages` |
| `motion` | 按原片显示时间排列的图像序列，支持原生视频的 LangChain 模型可收到无声 MP4 |
| `audio` | 仅作品 A 的第一条音轨，按原片视频时间轴裁切为 24 kHz 单声道 PCM16 WAV |
| `av` | 同一原片区间的动态画面和独立 WAV。画面带原始时间信息，音频从请求起点开始 |

动态画面和声音每次最多 10 秒。`motion` 和 `av` 的 `fps=0` 保留区间内每个有显示时间戳的帧，正数指定目标采样频率，最高 120，不补帧。图像序列最多 60 帧，且受本场图片上限约束。原生 MP4 最多 300 帧、5 MiB。动态画面长边最多 640 像素。超过单次限制时工具会说明原因，Critic 可以自行缩短区间或降低采样频率。长片概览仍可用 `sample`。

解码以第一条视频流的起点为零，按[显示时间戳](https://pyav.org/docs/stable/api/time.html)筛选。首帧可能晚于请求起点。提取声音时先裁剪原始采样，再重采样。没有音轨、区间内没有音轨采样都会返回说明。部分时间缺采样时在原位补静音并说明缺口，原片的静音仍会生成 WAV。参考快照只授权画面。音轨可能包含身份和对白，使用前请核对材料权限。

### 模型能力与授权

`VMA_CRITIC_AUDIO` 和 `VMA_CRITIC_VIDEO` 支持 `auto`（默认）、`0`（禁用）、`1`（明确要求）。不允许发送声音时，在首评前设置 `$env:VMA_CRITIC_AUDIO = '0'`，该限制会沿用到讨论。禁用原生视频后仍可取带时间戳的图像序列。媒体由本地解码，沿用当前推理后端。

| 所选后端 | 声音 | 动态画面 |
|---|---|---|
| `codex_isolated` | 读取 [App Server](https://learn.chatgpt.com/docs/app-server) 的 `model/list`。所选模型声明支持 `audio` 时可发 WAV | 带时间戳的图像序列 |
| `claude_isolated` | 不支持，要求声音时报错 | 带时间戳的图像序列 |
| `langchain` | 按模型 `profile.audio_inputs` 使用标准 [LangChain 内容块](https://docs.langchain.com/oss/python/langchain/messages) | `profile.video_inputs` 为真时使用无声 MP4，其余使用图像序列 |
| `api` | 默认关闭。确认端点接受 Chat Completions 的 `input_audio` 与 WAV 后可显式启用 | 带时间戳的图像序列 |

能力未知时默认只给图像。`1` 可用于补充缺失的能力声明，已知不支持时会报错。服务和集成包都必须实际接受相应的内容块。更换模型后，若当前可见证据包含不兼容的附件，会在发送前停止。旧的纯视觉批次维持原来的工具权限。

## 一场评审里的证据和上下文

单片入口把每次观察分配给一个本场专用的编号。即使两次看到相同画面，来源、请求时间、实际采样时间和编号也分别保留。访问工具只认本场已出现的编号。文件路径、图像哈希和跨片库都不作为取证入口。

- `pin` 保护一条可见证据，`unpin` 解除保护。`collapse` 用 Critic 自写的 1 至 600 字摘要替换该条原件在当前输入中的位置。已保护的证据先解除保护才可折叠。这三种操作合用单独的管理额度，默认最多 10 次。
- `restore` 把指定的已折叠原件追加在末尾，计一次观察。原件来自本批次的档案，摘要和原始观察记录均保留。观察额度耗尽即关闭所有观察和管理动作，仍可结束首评或本轮讨论。每次讨论重新获得本轮额度。
- 运行单片入口时可用 `VMA_CRITIC_IMAGES` 设置可见的图片出现次数上限，默认 60，范围 6 至 600。拼图按页计。`VMA_CRITIC_TEXT` 限制可见观察结果的文字量，默认 65536 个字符，范围 1024 至 1000000。`VMA_CRITIC_SECONDS` 限制可见 WAV 和 MP4 的区间时长合计，默认 30 秒，范围 10 至 300。同一次观察的音视频按一个区间计，图像序列另计图片数。首评记录这些设置，续谈和复核使用相同设置。它们只限制观察内容，模型本身的总 token 窗口仍适用。
- 超过上限优先折叠最早的未保护观察，保留编号和工具参数。最新观察和受保护的证据不能同时放下时中止，保留 `calls/interrupted-*.json`，不提交残缺评语或讨论。所有操作均可选，不另用模型生成摘要。

[上下文投影](context.py)只改变下一次推理看到的内容。[证据存储](evidence.py)将 JPEG、WAV 和 MP4 按 SHA-256 单独保存。单次输入中完全相同的附件只附一次，各时间点按编号引用。无状态的 API 和 LangChain 模型仍接收完整的可见历史，新增内容排列在历史消息之后，动态预算放在末尾。隔离订阅会话的追加量不代表服务端实际接收量或计费。

格式 3 在 `trial/result.json` 记录本场媒体能力，`trial/evidence.json` 记录来源、时间、附件类型与哈希。`messages.json` 和各请求的 `packet/images.json`、`packet/media.json` 只保存附件引用。保留 `trial/evidence/` 中的原件。讨论复用首评原件，新增附件仅写入 `discussion/evidence/`，索引和消息一起提交到 SQLite。[离线复核](replay.py)从原片和授权快照重做观察，逐步核对上下文、附件顺序、模型输入摘要及回答。旧版纯视觉记录仍按原格式复核。编码器版本可能影响字节级重现，请保留当时的依赖。

<a id="discussion"></a>
## 首评后的双向通信

用[单片入口](../experiments/critic_007/run.py)完成独立评审，写完 trial 下的原始消息、动作和评语后，程序在同一批次的 discussion 目录创建 SQLite 会话，记录首评文件、原片与绘字清单的 SHA-256。Director 在宿主侧通过本地命令调用[独立进程](dialogue.py)。沿用首评时的 Python 环境和批次目录。

**Director 先读首评，自主决定是否沟通。** `--review` 校验封存材料并返回原评语，`--history` 读取讨论历史。两者都不会请求推理或创建对话轮次。Director 可以到此为止。原片不在本机时，评语仍按自己的校验值核对后返回；继续讨论则必须有当时评审的原片。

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

[本地工作进程](worker.py)按讨论目录自动复用 Codex 进程和讨论线程。首评线程已经关闭。默认空闲 180 秒自动退出，运维可用 VMA_CRITIC_IDLE_SECONDS 设置 1 至 86400 秒。没有网络监听端口。直接模型调用不需要该进程。只读命令不会启动模型。

每轮核验材料和历史版本，推理时不持有讨论库写锁，成功才提交。CLI 可指定 --request-id，同一编号和消息只交付一次。失败时丢弃推理会话，再次调用只使用已提交记录。并发写入冲突会中止其中一轮。SQLite 保存材料位置、按用途记录的摘要和后续讨论消息，须保留原片、绘字清单及 trial 下的 messages.json、raw.md、result.json。项目内材料记录相对路径。旧库按绝对路径记录摘要，读取时逐项对应到原片、绘字清单和首评文件，在当前项目中查找，不改写旧库。摘要不一致、绘字清单不属于该视频或出现未知材料时停止。项目外材料按 [Creative Library](../creative_library/README.md#换一台机器打开) 的目录映射查找。首评与讨论的请求索引、提示和运行记录分别保存在 trial/calls 和 discussion/calls，独立于临时目录。无状态请求及会话重建会重放历史。当前支持跨进程逐轮续谈，不支持正在推理时插话、后台主动推送或自动跨作品学习。

## 联调边界

- 精确跳转仅支持恒定帧率（CFR）。OpenCV 解码后严格核对帧号。外部参考片若为可变帧率（VFR），按平均帧率换算的秒数可能偏离实际显示时间，不能据此断言某一时刻缺少内容。
- 纯 API 和 LangChain 模型使用本地响应验证媒体内容与顺序。订阅实测用合成片完成了一场独立首评和两轮讨论。不能从接收了媒体推断模型感知了每一帧或准确听出了同步误差。用量和费用以所选服务为准。

## 本机验证

为避免干扰制作环境，可在仓库根目录创建独立虚拟环境。使用 Python 3.12。离线测试不调用模型。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests -v
```

### 三秒视听样片

[生成器](../experiments/critic_007/calibration.py)只使用本地依赖。第一条命令创建新目录和配套的 `clip.mp4`、`drawn.json`。后两条命令中，`run` 需要先按上文配置推理后端，`audit` 只在本地复核。

```powershell
$batch = '.local/' + [guid]::NewGuid().ToString('N')
& $py -m experiments.critic_007.calibration $batch
& $py -m experiments.critic_007.run $batch "$batch/clip.mp4" "$batch/drawn.json"
& $py -m experiments.critic_007.audit "$batch/trial" "$batch/clip.mp4" "$batch/drawn.json"
```

供主持人在封存后核对，片中每秒 24 帧。第 0.50 秒白环和低音同时出现，球在第 1.50 秒变色折返，高音从第 1.75 秒开始。不要把这些时间或预期结论加入独立首评。Critic 也可只抽帧，或不调用工具。

### 画面文字样片

[实验 005](../experiments/critic_005/run.py) 的技术样片可用于后端联调。先按上文选择并配置一个后端。默认字体为 Windows 微软雅黑，可用 `--font` 指定其他字体。

```powershell
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
& $py -m experiments.critic_005.run $batch
```

`trials/<id>/result.json` 保存每轮动作与结论，`calls/` 保存每次请求的附件、提示和运行记录。主持人可用批次根目录的 `mapping.json` 回查哪个样片添加了遮挡。
