---
name: models
description: 查看或更换 VideoMakeAgent 里谁做导演、谁做独立审片。用户说“以后让 Claude 审片”“这次用 Gemini 看看”“恢复默认”“接我自己的 API”时用。独立审片因为没有可用的模型停下来时也用。
---

# 谁导演，谁审片

导演就是正在和用户说话的你。独立审片默认用你这一家的模型。两边可以随意搭配，由用户说了算。

```bash
videomakeagent models                                    # 现在是谁，还能换谁。加 --json 方便你读
videomakeagent models claude                             # 以后都让 Claude 审。claude:opus 指定模型
videomakeagent review --critic antigravity <其余照旧>      # 只这一次
videomakeagent models auto                               # 恢复默认，跟着导演走
videomakeagent models off                                # 暂时不做独立审片
videomakeagent models allow codex                        # 用户同意让这一家看片子
```

可以写 `claude`、`codex`、`antigravity`、`deepseek`、`api`，后面都可以加 `:模型名`，也可以写 `langchain:提供方:模型`。

- **同意**　别家要看这个文件夹里的片子，用户得先同意，每家一次。它会收到送审的委托原文、画面、声音、评语和讨论，用的是它那边的额度。先把这些告诉用户，再运行 `allow`，宿主会请用户本人确认，没有弹窗的宿主就等用户答应了再运行。同意过的几家怎么搭配、要不要多请一家独立看看，就由用户和你决定。
- **停下来的时候**　没装、没登录或额度用完，都会停下。把能选的几条告诉用户，由用户选。不要自己换一家，也不要替用户登录。
- **用户自己的密钥**　DeepSeek 运行 `videomakeagent models deepseek`，只要填一个密钥。别的视觉模型运行 `videomakeagent models api`，要填地址、模型名和密钥。它们都会在文件夹里备好 `.env`，请用户自己打开填上，填好就算同意，再运行一次就用上了。不要读这个文件，也不要让用户把密钥发到对话里。LangChain 的提供方把自己的密钥写在同一个文件里，例如 `DEEPSEEK_API_KEY`。
- **讨论**　默认接着找上次说话的那一位。服务或 API 地址变了会先停下，恢复原配置即可继续。确定要把首评、之前的讨论和相关媒体交给另一家已获授权的服务时，在 `discuss` 后面加 `--critic` 点名，例如 `--critic api`。要独立意见，换一个批次从头做首评。
- **声音**　Claude 和 DeepSeek 听不到原声，Gemini 可以，GPT 和 API 要看模型。
- **换导演**　在宿主自己的模型选择里换，例如 `/model`，或者换一个宿主打开这个文件夹。这些命令换不了你自己。
