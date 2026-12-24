# 独立 Critic

Critic 没有参与制作。它用全新的上下文看成片，写出第一份评语。之后 Director 可以找它讨论，也可以不找。

[循环](harness.py) · [看片](screening.py) · [动态画面和声音](playback.py) · [外部参考片](references.py) · [上下文](context.py) · [首评入口](../experiments/critic_007/run.py) · [讨论](dialogue.py)

## 做一次首评

先[选一个推理后端](#backends)，再在仓库根目录运行：

```powershell
$batch = '.local/reviews/12.23/片名_V1'
python -m experiments.critic_007.run $batch cut.mp4 drawn.json
python -m critic.dialogue "$batch/discussion" --review
```

影片要用恒定帧率，`drawn.json` 是同一次渲染[记下的画面文字](../docs/TEXT_REVIEW.md)。批次目录由命令创建，以后可以移动或改名，名字不会发给模型。评语在 `trial/raw.md`，看过什么在 `trial/result.json`，每次请求的原样在 `trial/calls/`。

第一条消息只有任务、用户的明确偏好、编号 A、片长和外部参考片的目录。看什么、按什么顺序、看不看参考、何时结束，都由 Critic 决定。

受众由 Director 和 Critic 一起考虑。每场的任务里都有“内容要适合它的受众”，适合谁由 Critic 自己判断。用户说过这部片子给谁看时，再加 `--audience "信息学竞赛选手"`，第一条消息就多一句“用户说明，作品面向信息学竞赛选手。”只写用户自己说的，Director 的假设不写，免得影响独立判断。

| 工具 | 用来做什么 |
|---|---|
| `inspect_frame` | 看一个瞬间 |
| `inspect_clip` | 看一段画面、听一段声音，或一起核对，见[下文](#playback) |
| `find_screen_text` | 按关键词查画面上出现过的字和时间 |
| `search_reference`、`open_reference` | 在外部参考片里查镜头，先按字面，再[按意思](../creative_library/README.md#按意思找)。打开一部看全片概览。细看仍用 `inspect_clip` |
| `manage_context` | 保留、折叠或恢复看过的证据，见[下文](#context) |

看本片最多 10 次，查参考片另有 10 次，互不占用，都没有最低次数。用完仍可写评语。

参考片来自[创作库](../creative_library/README.md)里别人的作品，每场评审都一样，Director 不为某部片子挑选。我们自己的片子、用户的话和 Director 的经验不在其中。运行 `--review` 时会一并列出 Critic 看过哪几部。

<a id="backends"></a>
## 推理后端

`VMA_CRITIC_BACKEND` 必须明确选一个。不自动切换，失败就停。

后端只负责推理。消息、工具、次数和证据都由本项目的 [LangChain](https://docs.langchain.com/oss/python/langchain/overview) 循环管理，模型每次只返回一行 JSON，拿不到文件路径，也用不了宿主自带的工具。换后端不影响评审方式。

| 值 | 用什么 | 设置 | 声音 | 动态画面 |
|---|---|---|---|---|
| `api` | 兼容 Chat Completions 的视觉模型 | `VMA_CRITIC_URL`、`VMA_CRITIC_MODEL`，按需 `VMA_CRITIC_API_KEY` | 确认服务支持后设 `VMA_CRITIC_AUDIO=1` | 图像序列 |
| `langchain` | LangChain 支持的任何提供方，另装它的集成包 | `VMA_CRITIC_MODEL` 写成 `提供方:模型名` | 模型声明支持时可用 | 模型声明支持时给无声 MP4，否则图像序列 |
| `claude_isolated` | Claude Code 订阅 | 可选 `VMA_CRITIC_CLAUDE_MODEL`，例如 `opus` | 不支持 | 图像序列 |
| `codex_isolated` | Codex 订阅 | 可选 `VMA_CRITIC_CODEX_MODEL` | 模型声明支持时可用 | 图像序列 |
| `antigravity_isolated` | 预留，选择后报错 | | | |

- **API** 地址写完整的 Chat Completions 网址，只有本机地址可以用 HTTP。也可以在 Python 里给 `screen` 和 `message_critic` 传入 `model`。
- **两种订阅** 使用本机已登录的 CLI，消耗该账号的额度。每场首评在仓库外的临时空目录里开一个进程，关闭宿主自带的项目指引、记忆、技能、插件、MCP 和工具，只留登录，结束后清理。出现工具调用或不认识的事件就停止。正常观察只追加新内容，折叠过的证据改变了历史时才重建会话。
- **Claude Code** 仍会附带临时目录、系统平台、日期、模型信息和账户邮箱，与作品无关。`run.json` 里的 `cost_usd` 是该会话到此为止的累计估算，每个会话取最后一次，不能逐次相加。
- **Codex** 只接受 ChatGPT 文件登录，Windows 上需要 MXC 沙箱。
- **Antigravity** 的无界面模式只接受文字，也没有关闭内置工具的开关，暂时不能隔离看片。等它支持后，按 [claude_isolated.py](claude_isolated.py) 的约定补全 [antigravity_isolated.py](antigravity_isolated.py)。要用 Gemini，可以先走 `langchain`。

`VMA_CRITIC_AUDIO` 和 `VMA_CRITIC_VIDEO` 可设 `auto`（默认）、`0`（禁用）、`1`（明确要求）。不允许发送声音时，在首评前设 `VMA_CRITIC_AUDIO=0`，讨论也沿用。

<a id="playback"></a>
## 动态画面与声音

`inspect_clip` 每次计一次观察，时间以秒计，包含起点，不含终点。

| `mode` | 得到什么 |
|---|---|
| `sample` | 均匀抽六帧。`pages` 设 1 至 6 时改为带时间的概览拼图，每页十二帧，长度不限 |
| `motion` | 逐帧画面。`fps=0` 保留每一帧，正数按该频率取样 |
| `audio` | 作品 A 的原声，24 kHz 单声道 WAV |
| `av` | 同一段的画面和声音，按原片时间对齐 |

后三种每次最多 10 秒。图像序列最多 60 帧，原生 MP4 最多 300 帧、5 MiB。超过时工具会说明原因，由 Critic 缩短区间或降低频率。没有音轨时返回说明，不会补出声音。外部参考片只给画面。

<a id="context"></a>
## 一场评审里的上下文

每次观察有一个本场专用的编号。看过的图片和声音只存一份，再次出现时按编号引用。

- `pin` 保留一条证据，`unpin` 解除，`collapse` 用 Critic 自己写的摘要替换原件，合计最多 10 次。`restore` 恢复原件，计一次观察。
- 当前最多看得到 60 张图、65536 个观察字符和 30 秒音视频，用 `VMA_CRITIC_IMAGES`、`VMA_CRITIC_TEXT`、`VMA_CRITIC_SECONDS` 调整。超过时先折叠最早的未保留证据，编号还在，随时可以恢复。
- 实在放不下时停止，已有的观察存进 `calls/interrupted-*.json`。

[实验与取舍](../docs/CRITIC_CONTEXT.md)另有记录。

<a id="discussion"></a>
## 首评后的讨论

首评写完才能讨论，讨论不改写首评。Director 读完自己决定，可以到此为止。

```powershell
python -m critic.dialogue "$batch/discussion" --message-critic "想听听你对这个取舍的看法。"
python -m critic.dialogue "$batch/discussion" --invite     # 由 Critic 先选话题，也可以不说
python -m critic.dialogue "$batch/discussion" --history
```

- Critic 可以回答、反问、提新话题、保留异议或沉默。每轮有新的观察次数，也能查参考片。双方随时可以停。
- 对话保存在 `discussion/讨论.md`。一轮写下来才算数，中途失败的不留痕迹，重发即可。
- 订阅后端由[工作进程](worker.py)保持会话，连续几条命令接着同一段思路。空闲 180 秒自动退出，可用 `VMA_CRITIC_IDLE_SECONDS` 调整。
- 讨论需要当时那版影片，它换了文件夹也能找到。影片不在了，评语照样能读。

首评和讨论的文字会存进 `.local` 里的本地 Git，没有远程仓库。

## 局限

- 外部参考片若是可变帧率，按平均帧率换算的时间可能有偏差。
- 模型收到了画面和声音，不等于看清了每一帧、听出了每个细节。
- 只向所选服务发送当前批次的画面、声音和消息。请先确认材料可以发给它。

## 测试

测试自己生成合成样片，用模拟模型，不需要密钥。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests
```

想用真实后端试一遍，先生成三秒的视听样片：

```powershell
$batch = '.local/tmp/calibration'
& $py -m experiments.critic_007.calibration $batch
& $py -m experiments.critic_007.run $batch "$batch/clip.mp4" "$batch/drawn.json"
```

片中 0.50 秒白环和低音同时出现，1.50 秒小球变色折返，1.75 秒才响起高音。这些答案供人核对，不要告诉 Critic。
