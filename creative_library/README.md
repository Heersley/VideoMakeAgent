# Creative Library · 创作库

> 让经验拓展 Agent 的想象力，也让 Agent 拥有超越经验的自由。

Director 的片库和记忆，收着可以学习的影片、用户的偏好，以及做片子时发生过的事。看不看、看哪部、用不用，由 Director 决定。

内容都在 `.local/creative/`，只留在本机，不进 GitHub。

| 文件 | 内容 |
|---|---|
| `偏好.md` | 用户定的要求，以后每部片子都算。**底线**必须遵守，**方向**只说追求什么，**建议**可以不采纳 |
| `总片.md` | 全部影片的目录，一行一部，自动生成。我们的片子和外部参考分开列，末尾是用过的做法 |
| `经验.md` | 按片子记。**反馈**是用户对那一部说的话，只算那一部。**评语**来自 Critic。**经验**是发生过的事和结果。**推测**还没有验证 |
| `片库.sqlite` | 每部影片的位置、出处、哪一段有什么、用了哪种做法，以及画面上出现过的字 |
| `创作库.html` | 给人看的一页，用浏览器打开，自动更新 |
| `语义检索/` | [按意思找](#按意思找)用的小模型和算好的向量，向量随时可以重算 |

## 底线与按需检索

创作时运行 `python -m creative_library rules`，只显示用户明确登记的底线、编号和适用范围。还有方向和建议时，末尾说一声有几条、在哪个文件里，不列内容。它只读 `偏好.md`，无需影片数据库和向量模型。什么都没登记时输出为空。主机提交提示时不会自动查库。

是否查看方向、建议、经验或影片目录，由 Director 决定。调用 `search_library` 时，一次查询同时查字面和语义，缺少模型时只查字面。搜到的候选可按需追读或复看。语义检索依赖现有文字描述，可能漏掉画面中存在但未写明的视觉特征。

## Director 的三个工具

Agent 查和看用工具，画面直接出现在对话里，不必记命令。它们由[一个 MCP 服务](../tools/mcp_server.py)提供，Claude Code 从 [.mcp.json](../.mcp.json)、Codex 从 [.codex/config.toml](../.codex/config.toml) 启动同一条命令，两边都设成一开始就能看见。

| 工具 | 用来做什么 |
|---|---|
| `search_library` | 和下面的 `search` 相同。服务一直开着，小模型只装一次，之后每次查不到 0.2 秒 |
| `view_film` | 看一部片子或其中任意一段。给片号，或给项目里影片文件的路径，刚渲好的样片也能看 |
| `listen_audio` | Director 听不到声音，用它听。响度、峰值和断音马上量出来；像什么乐器、什么情绪，要主机显卡上的小模型来说，它会给出接着调用的参数 |

三个都只读。写入仍用下面的命令，因为[用户同意](#写偏好和经验要用户同意)的弹窗认的是命令。

先装 [uv](https://docs.astral.sh/uv/)，它第一次启动时自动取好需要的包，单独放着。Claude Code 第一次会问要不要启用这个服务，Codex 要先信任本项目。独立 Critic 不接这些工具。

Windows 上需要能找到配套的 FFmpeg 和 FFprobe。电脑里有多套时，优先用 PATH 中支持 `tile` 和 `drawtext` 的一套。可用 `FFMPEG_BIN` 指定目录。

听音的测量在 Windows 本机运行。要让小模型描述声音，装有本地听音程序和模型的电脑还可以用 WSL2。默认发行版需要 Python 3、NumPy 和显卡支持。按 `listen_audio` 返回的参数从项目根目录执行，Windows 只把选定时段的采样传给 WSL2。模型和运行库不随仓库分发。

## 命令行

给人和脚本用，也给没有那三个工具的 Agent 宿主用，还管写入。只需要 Python 3.12 和 FFmpeg，在仓库根目录运行。装到自己的文件夹里以后，`python -m creative_library` 写成 `videomakeagent library`。想让 `search` 也按意思找，要先[装一次小模型](#按意思找)。

```powershell
python -m creative_library rules                      # 只显示底线和适用范围
python -m creative_library search 水面 倒影           # 影片、镜头、画面上的字、偏好和经验一起查，先按字面，再按意思
python -m creative_library open 3                     # 打开一部：全片画面，以及哪一段有什么
python -m creative_library view 3 1:41-1:52 --clip    # 看任意一段，--clip 另给带声音的片段
python -m creative_library view Film/样片.mp4 0:10-0:15  # 没有入库的影片，写它的路径
python -m creative_library listen Film/样片.mp4       # 每一小段的响度、峰值和断音
python -m creative_library add 影片 --title 片名 --about "一句话" --origin "作者，链接，授权"
python -m creative_library describe 3 "1:41-1:52 高尔顿板，落珠〔随机累积成形〕"
python -m creative_library note 底线 "数字 0 中间不能有点。" --source "用户原话，日期"
```

- 镜头说明只写画面里有什么，不写好不好。好在哪里要自己看，所以 `open` 先给画面，再给文字。
- 说明末尾的〔〕里写这个镜头用的做法，也就是它用了哪一招。题材变了，招没变，就还用同一个名字，已有的名字在 `总片.md` 末尾。名字由 Director 起，不写也能用。它在片库里单独占一栏，不混进说明。
- 每部片子的第一个镜头自动标上“开场”，最后一个标上“结尾”，所以镜头要从第 0 秒写到片尾。搜这两个词，各部片子怎么开头、怎么收尾就一次列全。
- 我们的片子在 `Film/`，外部影片先放进 `.local/creative/media/`，片库按位置区分。以后换了文件夹也会自动找到。
- 只有 `add` 和 `note` 会新建片库。别的命令和工具找不到片库就直说，不会留下一个空的。
- `add` 我们的片子时，渲染记下的画面文字会一并收进来。
- 底线、方向、建议只记用户决定的偏好。单片用 `--film` 写明片名。用户单次评价记为反馈，Critic 的判断记为评语，可核实的观察记为经验，未验证的解释记为推测。重复次数不会改变类别。
- 要改、要删、要换类别，直接编辑 `偏好.md` 或 `经验.md`，编号不变。

### 经验和反例

正文可以只写当时的问题。单片记录可用 `--condition` 记适用条件、`--design` 记实际做法、`--reason` 记原因推测、`--outcome` 记观察结果。未知的部分留空，`--source` 写出处、版本和对应时间。旧记录可直接用。

例如下面两条虚构记录，假定第一条得到编号 41。第二条说明同一设计在哪种情境下失效。每次写入仍需要用户本人同意。

```bash
python -m creative_library note 经验 "远处的车号能看清吗" --film "示例甲" --condition "观众只需辨认车号" --design "推近车牌" --outcome "试看的观众读对了号码" --source "甲试映记录，0:12"
python -m creative_library note 反馈 "只看得见号码，认不出路口" --film "示例乙" --condition "需要判断位置" --source "乙试映反馈，0:25" --counter-to 41
```

只把有依据的对照记成反例。搜索可从任一端查回另一端，页面里的编号也能互跳。用 `search_library(query="#41")` 或 `python -m creative_library search "#41"` 看原文和出处，一次可以给几个编号。指定 `film=3` 或 `--film 3` 可聚焦一部片子的镜头和它的记录，记录里的片名可以是简称，例如“湖边”算《夏天的湖边》的。片号与记录号彼此独立。

## 按意思找

`search` 先列出真有这些字的，再列出字不一样、意思相近的。搜“江面”，会找到“白鹭飞过湖面”。相近的不一定对，合不合适由 Director 看画面决定。说得具体，找得更准。

1. 一个 24 MB 的小模型把每条镜头说明、画面上的字、偏好和经验各变成一个向量，也就是 512 个数字。它学过大量成对的句子，意思相近的，向量的方向也相近。
2. 搜索词也变成向量，按相近的程度排。镜头列 15 条，偏好和经验列 5 条。
3. 每条只算一次，存在 `语义检索/向量.sqlite`，新加的在下次搜索时补算。几千条逐条比只要几毫秒，不需要向量数据库。

全部在本机算，不联网。没有装也能用，只按字面找。安装只做一次：

```powershell
pip install onnxruntime numpy
$to = ".local/creative/语义检索"; New-Item -ItemType Directory -Force $to
curl.exe -L -o "$to/model.onnx" https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx
curl.exe -L -o "$to/vocab.txt" https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/vocab.txt
```

模型是智源研究院的 [bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5)，MIT 授权，这里用的是别人转换并压缩过的版本。

## 每种做法只列一处

跨作品搜索多半是在找灵感。同一种结尾列出六遍，就占掉了别的想法的位置，也容易让 Director 一再照着某一种旧设计做，也就是过拟合。所以跨作品搜索时：

- 同一种做法只列最贴切的一处，后面写明它用过几处、几部片，例如 `〔首尾呼应〕5 处，4 部片`。用不用仍由 Director 决定，这只是让它知道哪种已经用得很多。
- 搜做法的名字，每一处都会列出来。没有写做法的镜头各算各的。
- 一部片子先列三行，别的片子都轮到以后，再列它剩下的。

用 `film=3` 或 `--film 3` 研究一部片子时不合并，全按相关性排。

这是 MMR（最大边际相关性）的思路，每选一条，就压低和它相像的。通常的 MMR 靠文字向量判断像不像，可是同一种做法常常写成完全不同的话，向量认不准。试过调它的权重，能看到的有用做法反而变少。改看做法的名字，规则更简单，也没有权重要调。

## 写偏好和经验要用户同意

写 `偏好.md` 和 `经验.md` 时，宿主弹窗显示原文，用户同意才写入。任何 Agent 都不代为确认，也不绕过。加影片和写镜头不用问。

弹窗由各宿主自带的权限功能触发：Claude Code 用 [.claude/settings.json](../.claude/settings.json)，Codex 用 [.codex/rules](../.codex/rules/library.rules)，Antigravity 用 [.agents/hooks.json](../.agents/hooks.json)。后两个要先信任本项目，Antigravity 的还没有在真机上试过。

每次改动，连同片库，都存进 `.local` 里的本地 Git，它没有远程仓库。看以前的版本用 `git -C .local log -p`。

## 独立 Critic 能看到什么

只有外部参考片的编号、片名、一句话介绍、镜头说明和画面。我们的片子、用户的话、Director 的经验，以及它给做法起的名字，都不给它。名字连检索也不参与，所以 Critic 搜到什么、排在第几，不会被 Director 的看法带着走。每场评审面对同一个书架，Director 不替它挑。
