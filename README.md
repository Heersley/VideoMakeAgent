# VideoMakeAgent

## VideoMakeAgent 是什么
它是一个通用的视频制作Agent，支持大部分的题材。给Agent一个**想法**它就能自己做出视频。<br>
你可以只给一个题目，也可以附上剧本、录音、实拍素材或参考片。Agent 负责构思、制作画面、处理声音、渲染和交付。<br>你随时可以补充要求、提出修改或叫停，不必逐步选方案、审样片。<br>
Director Agent负责创作，Critic Agent负责评审评审成片的创意和表现力，减少人工审阅。
## 设计哲学:FreeYourAgent

**工程负责守住边界，Agent 负责在边界内发挥智慧。**<br>

## 工作示例
在 Claude Code、Codex 或 Antigravity 里，像平常一样发一条消息就能启动。
> 做一支 30 秒的短片。镜头始终对着同一扇窗，窗外从春天走到冬天，不用旁白。

## 项目流程

```mermaid
flowchart LR
    idea(["你的想法"]) --> director["导演<br/>构思、制作、渲染"]
    director --> cut["一版影片"]
    cut --> critic["独立审片<br/>匿名看片"]
    critic -- 评语 --> director
    director --> film(["成片"])
    library[("创作库")] -. 想查就查 .-> director
```

**导演（Director）** 就是和你对话的 Agent。它可以编写动画、剪辑实拍素材，也可以把两者结合起来，宿主能生成图像或视频时也用得上。比如拍窗外的四季，它可以先试做几秒秋冬交替的画面，回看片段，再决定保留这个转场还是换个拍法。

**独立审片（Critic）** 在全新会话里看匿名作品，自己挑片段细看。首评时，系统不提供你的原始要求、事先评价或导演的解释。写完首评后，双方可以讨论，最终由导演决定局部修改、重新构思或交付。

**创作库** 起初是空的。收录影片后，导演可以按画面描述找到具体镜头，看看同一种做法用过几次。导演遵守你明确的底线，自行决定何时查阅其他偏好和经验。

| Agent 自己决定 | 一定先问你 |
|---|---|
| 怎么讲、用什么画面、多长、什么画幅 | 把你的偏好、反馈和做片子的经验写进创作库 |
| 要不要先试几秒，翻不翻旧片和参考片 | 让另一家的模型看你的片子 |
| 审片意见采不采纳，什么时候算做完 | 公开发布，或者用到新的付费服务 |

## 如何安装

准备好 [uv](https://docs.astral.sh/uv/)、Git 和 FFmpeg，不需要显卡。新建一个空文件夹，在里面打开 Agent，发给它这句话。

> 请按 https://github.com/Heersley/VideoMakeAgent 的 README 把 VideoMakeAgent 装到当前文件夹。

装好以后，在同一文件夹里新开对话。宿主可能会问是否信任这个文件夹、要不要启用工具，同意后就可以说想拍什么了。第一次可以从 30 秒左右的短片试起。

<details>
<summary>手动安装、更新与卸载</summary>

在作品文件夹里运行这两条命令，由 Agent 安装时也一样。

```bash
uv tool install --python 3.12 git+https://github.com/Heersley/VideoMakeAgent
videomakeagent init
```

- 依赖约占 700 MB，Python 3.12 由 uv 准备。
- `init` 会说还缺什么、哪些同名文件你已经有了所以没动、现在由谁审片。Agent 安装时，请把这些转告用户。
- 找不到 `videomakeagent` 时，运行 `uv tool update-shell`，再重启终端和 Agent。
- 更新时运行 `uv tool upgrade videomakeagent`，再到作品文件夹运行 `videomakeagent init`。你改过的文件不动。
- 卸载时在作品文件夹运行 `videomakeagent remove` 移除配置，再运行 `uv tool uninstall videomakeagent` 卸载程序。影片、剧本和创作库都留着。

</details>

## 谁导演，谁审片

两边可以随意搭配，说一声就行。

> 以后你做导演，让 Claude 审片。
>
> 这部片子请 Gemini 看看，我想让它听到原声。

不说就用你正在用的这一家，花的是订阅额度。

| 在哪里开工 | 默认审片 | 要先登录 |
|---|---|---|
| Claude Code | Claude | `claude` |
| Codex | GPT | `codex` |
| Antigravity | Gemini | `agy` |
| 别的 Agent | 由你选 | 选中的那家 |

- 审片用的是各家的命令行程序 `claude`、`codex` 和 `agy`，平时用桌面版的也要装好并登录。
- 想让审片听到原声，就选 Gemini，或者支持音频的 GPT 和 API 模型。
- 也可以用[自己的视觉模型 API](critic/README.md#backends)，地址和密钥填在文件夹的 `.env` 里，不用发到对话里。
- 审片时选取的画面、声音和评语会发给对应的模型服务，所以换成别家之前会请你同意一次。
- 没登录或者额度用完时，它会说明原因，列出能选的几家，由你决定。也可以先不审。

<details>
<summary>接入其他 Agent 宿主</summary>

从作品文件夹启动 `videomakeagent mcp`，支持本地 stdio 的 MCP 客户端就能连接[三个只读工具](tools/mcp_server.py)，用来查创作库、看片和测量声音。宿主还可以加载[导演指引](studio/files/director.md)和两个 Skill，一个讲[渲染](studio/files/render-film.md)，一个讲[谁导演、谁审片](studio/files/models.md)。

没有自带独立审片的宿主也能当导演，审片交给你已有的订阅或自己的 API。

接入时确认三件事：模型能看到返回的画面，宿主能运行渲染命令，写入偏好和经验、换别家审片之前能请用户本人确认。

</details>

## 继续修改同一部片子

下次打开同一文件夹，就能接着改。每一版单独存放，旧版本不会被盖掉。

> 保留前 20 秒。最后一片叶子落下时，让第一片雪刚好飘进来。

## 文件在哪里

| 位置 | 放什么 |
|---|---|
| `Film/` | 成片和每一版样片 |
| `films/` | 剧本和制作代码 |
| `.local/` | 创作库、审片记录、素材和参考片 |
| `docs/PRINCIPLES.md` | 导演和审片共同遵守的创作原则，可以改成你自己的 |
| `.env` | 你自己的接口地址和密钥，用自己的 API 时才有 |

## 参与开发

克隆下来的仓库本身就能用，`videomakeagent …` 写成 `uv run --no-sync python -m studio …`。

```bash
git clone https://github.com/Heersley/VideoMakeAgent
cd VideoMakeAgent
uv venv --python 3.12
uv pip install -e .
uv run --no-sync python -m unittest discover -s tests
```

测试自己生成合成的小片子，用模拟模型，不需要密钥，几分钟跑完。

[创作原则](docs/PRINCIPLES.md) · [创作库](creative_library/README.md) · [独立审片](critic/README.md) · [画面文字记录](docs/TEXT_REVIEW.md) · [更新日志](CHANGELOG.md) · [MIT 许可证](LICENSE)
