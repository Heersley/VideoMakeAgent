# 独立 Critic

Critic 没有参与制作。它用全新的上下文看成片，写出第一份评语。之后 Director 可以找它讨论，也可以不找。

[循环](harness.py) · [看片](screening.py) · [动态画面和声音](playback.py) · [外部参考片](references.py) · [上下文](context.py) · [首评入口](../experiments/critic_007/run.py) · [讨论](dialogue.py)

## 做一次首评

在仓库根目录运行。默认由导演所在宿主那一家的模型来审，换别家见[谁来审片](#backends)：

```powershell
$batch = '.local/reviews/12.23/片名_V1'
python -m experiments.critic_007.run $batch cut.mp4 drawn.json --brief "给小学生讲清楚为什么会有回声。"
python -m critic.dialogue "$batch/discussion" --review
```

装到自己的文件夹里以后，这两条命令写成 `videomakeagent review` 和 `videomakeagent discuss`。

影片要用恒定帧率，`drawn.json` 是同一次渲染[记下的画面文字](../docs/TEXT_REVIEW.md)。批次目录由命令创建，以后可以移动或改名，名字不会发给模型。评语在 `trial/raw.md`，看过什么在 `trial/result.json`，每次请求的原样在 `trial/calls/`。

用 `--brief` 传用户对这部片子的创作要求原文，包括指定的受众和约束。没有委托时省略。原文单独交给 Critic，和布置审片的任务分开。作品归属、用户对成片的评价和导演的解读留在首评之外。

<a id="skills"></a>
## 审片 Skill

每场首评带上[创作原则](../docs/PRINCIPLES.md)和两份核心 Skill 的全文。

- [整体审片](skills/review-film/SKILL.md)让 Critic 从委托出发，想象目标观众会得到什么，再和实际观看体验对照。
- [创意与表现形式](skills/review-concept/SKILL.md)让 Critic 比较打磨现有方案和换个切入点的效果，判断哪些取舍影响整部作品。

专项入口各有一个可以直接试的问题。Critic 自己决定要不要用 `read_skill` 展开全文。只有本场能接收声音时才提供声音专项。

| 专项 | 用途 |
|---|---|
| [故事与叙事](skills/review-story/SKILL.md) | 从人物选择、铺垫和转折看故事是否动人 |
| [知识传达](skills/review-explanation/SKILL.md) | 只凭片中的信息尝试解决一个新问题 |
| [视觉与镜头](skills/review-visual/SKILL.md) | 追踪视线、空间和关键动作 |
| [节奏与剪辑](skills/review-rhythm/SKILL.md) | 判断停顿、重复和段落长短的效果 |
| [声音与视听关系](skills/review-sound/SKILL.md) | 结合实际听到的片段判断声画配合 |

每个专项本场只展开一次，正文延续到讨论，保留全部看片次数。`trial/result.json` 的 `skills` 和 `--review` 列出首评收到的核心和专项 Skill。讨论中展开的专项随该轮消息保存。

## 观察工具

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
## 谁来审片

导演和 Critic 可以各选各的。默认用导演所在宿主那一家：Claude Code 用 Claude，Codex 用 GPT，Antigravity 用 Gemini，DeepSeek Harness 用 DeepSeek。程序从宿主给命令设的环境变量认出是哪一家，认不出来就停下，把能选的列出来。

```powershell
python -m studio models                   # 现在是谁，还能换谁
python -m studio models claude:opus       # 这个文件夹以后都由它审
python -m studio models auto              # 恢复默认。off 是暂时不审
python -m experiments.critic_007.run --critic antigravity $batch cut.mp4 drawn.json   # 只这一场
```

装到自己的文件夹里以后，写成 `videomakeagent models` 和 `videomakeagent review --critic …`。

| 写法 | 用什么 | 声音 | 动态画面 |
|---|---|---|---|
| `claude` | Claude Code 订阅 | 不支持 | 图像序列 |
| `codex` | Codex 订阅 | 模型声明支持时可用 | 图像序列 |
| `antigravity` | Antigravity 订阅 | Gemini 模型可用 | 图像序列，`VMA_CRITIC_VIDEO=1` 时给无声 MP4 |
| `deepseek` | 自己的 DeepSeek 密钥，默认 `deepseek-flash` | 不支持 | 图像序列 |
| `api` | 自己的别的视觉模型，兼容 Chat Completions | 确认服务支持后设 `VMA_CRITIC_AUDIO=1` | 图像序列 |
| `langchain:提供方:模型` | LangChain 支持的任何提供方，另装它的集成包 | 模型声明支持时可用 | 模型声明支持时给无声 MP4，否则图像序列 |

前五种后面都可以加 `:模型名`。

- **谁能看到片子**　选定的服务会收到送审的委托原文、画面、声音和评审对话。别家要用户先同意，每个作品文件夹每家一次。命令是 `python -m studio models allow codex`，宿主会弹窗请用户本人确认，`deny` 收回。选择和同意记在 `.local/models.json`。这些命令不启动模型，不花额度。
- **自己的密钥**　写在作品文件夹的 `.env` 里，由用户自己填，填好就算同意。DeepSeek 只要一行 `DEEPSEEK_API_KEY=密钥`，`models deepseek` 会备好这个文件。别的视觉模型用 `models api`，要填三行。地址要写完整的 Chat Completions 网址，只有本机地址可以用 HTTP。密钥只发给它那一家，不进 Git 和评审记录，也不显示。

  ```bash
  VMA_CRITIC_URL=https://example.com/v1/chat/completions
  VMA_CRITIC_MODEL=模型名
  VMA_CRITIC_API_KEY=密钥
  ```

  LangChain 提供方的密钥也写在这里，例如 `DEEPSEEK_API_KEY`。它的集成包要装进同一个环境，用 uv 安装时加上 `--with langchain-deepseek`。本页其他 `VMA_CRITIC_…` 设置同样可以写进来。环境里已经有的，以环境为准。
- **停下来的时候**　没装、没登录或额度用完，都会停下，写明原因，把能选的列出来。不自动换成别家。
- **记录**　每场首评和每轮讨论都写着是哪一家、哪个模型。Critic 自己看不到这些。

模型只负责推理。消息、工具、次数和证据都由本项目的 [LangChain](https://docs.langchain.com/oss/python/langchain/overview) 循环管理，模型每次只返回一行 JSON，拿不到文件路径，也用不了宿主自带的工具。换谁来审，评审方式都一样。宿主自带的子代理不能代替首评，它可能带上项目指引和会话内容，也没有次数限制和证据记录。

- **三种订阅** 使用本机已登录的 CLI，消耗该账号的额度。每场首评在仓库外的临时空目录里开一个进程，关闭宿主自带的项目指引、记忆、技能、插件、MCP 和工具，只留登录，结束后清理。出现工具调用或不认识的事件就停止。正常观察只追加新内容，折叠过的证据改变了历史时才重建会话。
- **Claude Code** 仍会附带临时目录、系统平台、日期、模型信息和账户邮箱，与作品无关。`run.json` 里的 `cost_usd` 是该会话到此为止的累计估算，每个会话取最后一次，不能逐次相加。
- **Codex** 只接受 ChatGPT 文件登录，Windows 上需要 MXC 沙箱。
- **Antigravity** 走官方的 [`agy acp`](https://antigravity.google/docs/ide/extensions/acp/)，它能收图片和声音，`agy -p` 只收文字。要装命令行工具 `agy`，只有桌面版不够。登录存在系统钥匙串里，没登录过就先运行一次 `agy`。
  - 它用单独的配置目录和单独的角色，系统提示只有 Critic 的职责，你的规则、技能、钩子和 MCP 都不加载。内置工具还剩一个关不掉的 `manage_task`，只能管本会话的后台任务，模型一旦调用就停止。
  - 找不到角色时，`agy acp` 不报错，会换成带全部工具的默认角色，所以每场先核对它是谁，再发第一条消息。
  - 额度用完或拒答时，它把错误当成普通回答返回。这里会认出来，停下并写明原因。
  - 不写模型名就用它默认的 Gemini。默认的不是 Gemini 就停下，请你指定，例如 `antigravity:gemini-4-carbon-high`。写错时会列出能用的。它也提供 Claude 等模型，那些收不到声音，自动按只有画面处理。
  - 它仍会附带日期、模型名和附件的临时路径，并把第一条消息交给一个小模型起标题，与评审无关。

`VMA_CRITIC_AUDIO` 和 `VMA_CRITIC_VIDEO` 可设 `auto`（默认）、`0`（禁用）、`1`（明确要求）。不允许发送声音时，在首评前设 `VMA_CRITIC_AUDIO=0`，讨论也沿用。

写代码的人也可以给 `screen` 和 `message_critic` 传入 `model`，或者用环境变量 `VMA_CRITIC_BACKEND` 指定 `claude_isolated`、`codex_isolated`、`antigravity_isolated`、`api` 或 `langchain`。这个变量优先于文件夹的默认选择，单次指定的 `--critic` 优先级更高。继续已有讨论时仍会核对接收方。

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

读过的审片 Skill 随对话保留，不占观察证据的容量。

<a id="discussion"></a>
## 首评后的讨论

首评写完后，Director 自己决定是否讨论。Critic 可坚持原判断、修正、复看、提问或保持沉默。讨论另存，首评原文不变。

```powershell
python -m critic.dialogue "$batch/discussion" --message-critic "想听听你对这个取舍的看法。"
python -m critic.dialogue "$batch/discussion" --invite     # 由 Critic 先选话题，也可以不说
python -m critic.dialogue "$batch/discussion" --history
```

- Critic 可以回答、反问、提新话题、保留异议或沉默。每轮有新的观察次数，也能查参考片。双方随时可以停。
- 讨论默认接着找上次说话的那一位。如果当前配置指向别的服务，即使只有 API 地址变了，发送前也会停下。恢复原配置即可继续。
- 确定要换人时，在讨论命令中点名，例如用 `--critic api` 转给当前配置的 API。仍须满足该服务的授权条件。新接收方看得到首评、之前的讨论和相关媒体。要独立意见，换一个批次从头做首评。
- 对话保存在 `discussion/讨论.md`，每轮标明是谁。一轮写下来才算数，中途失败的不留痕迹，重发即可。
- 订阅后端由[工作进程](worker.py)保持会话，连续几条命令接着同一段思路。空闲 180 秒自动退出，可用 `VMA_CRITIC_IDLE_SECONDS` 调整。
- 讨论需要当时那版影片，它换了文件夹也能找到。影片不在了，评语照样能读。

首评和讨论的文字会存进 `.local` 里的本地 Git，没有远程仓库。

## 局限

- 外部参考片若是可变帧率，按平均帧率换算的时间可能有偏差。
- 模型收到了画面和声音，不等于看清了每一帧、听出了每个细节。
- Antigravity 后端用真的 CLI 1.6.4 接本机的模拟模型测过，只在 Linux 上跑过，还没有用真账号评过片子。
- 只向所选服务发送当前批次的画面、声音和消息。请先确认材料可以发给它。

## 测试

测试自己生成合成样片，用模拟模型，不需要密钥。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -e .
& $py -m unittest discover -s tests
```

想用真实后端试一遍，先生成三秒的视听样片：

```powershell
$batch = '.local/tmp/calibration'
& $py -m experiments.critic_007.calibration $batch
& $py -m experiments.critic_007.run $batch "$batch/clip.mp4" "$batch/drawn.json"
```

片中 0.50 秒白环和低音同时出现，1.50 秒小球变色折返，1.75 秒才响起高音。这些答案供人核对，不要告诉 Critic。
