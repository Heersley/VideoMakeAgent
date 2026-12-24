# Creative Library · 创作库

> 让经验拓展 Agent 的想象力，也让 Agent 拥有超越经验的自由。

Director 的片库和记忆，收着可以学习的影片、用户的偏好，以及做片子时发生过的事。看不看、看哪部、用不用，由 Director 决定。

内容都在 `.local/creative/`，只留在本机，不进 GitHub。

| 文件 | 内容 |
|---|---|
| `偏好.md` | 用户定的要求，以后每部片子都算。**底线**必须遵守，**方向**只说追求什么，**建议**可以不采纳 |
| `总片.md` | 全部影片的目录，一行一部，自动生成。我们的片子和外部参考分开列 |
| `经验.md` | 按片子记。**反馈**是用户对那一部说的话，只算那一部。**经验**是发生过的事和结果。**推测**还没有验证 |
| `片库.sqlite` | 每部影片的位置、出处、哪一段有什么，以及画面上出现过的字 |
| `创作库.html` | 给人看的一页，用浏览器打开，自动更新 |
| `语义检索/` | [按意思找](#按意思找)用的小模型和算好的向量，向量随时可以重算 |

开工先读 `偏好.md` 和 `总片.md`，其余用到再查。

## 六个命令

只需要 Python 3.12 和 FFmpeg，在仓库根目录运行。想让 `search` 也按意思找，要先[装一次小模型](#按意思找)。

```powershell
python -m creative_library search 水面 倒影           # 影片、镜头、画面上的字、偏好和经验一起查，先按字面，再按意思
python -m creative_library open 3                     # 打开一部：全片画面，以及哪一段有什么
python -m creative_library view 3 1:41-1:52 --clip    # 看任意一段，--clip 另给带声音的片段
python -m creative_library add 影片 --title 片名 --about "一句话" --origin "作者，链接，授权"
python -m creative_library describe 3 "1:41-1:52 高尔顿板，落珠"
python -m creative_library note 底线 "数字 0 中间不能有点。" --source "用户原话，日期"
```

- 镜头说明只写画面里有什么，不写好不好。好在哪里要自己看，所以 `open` 先给画面，再给文字。
- 我们的片子在 `Film/`，外部影片先放进 `.local/creative/media/`，片库按位置区分。以后换了文件夹也会自动找到。
- `add` 我们的片子时，渲染记下的画面文字会一并收进来。
- `note` 的类别是底线、方向、建议、反馈、经验、推测，后三类用 `--film` 写明哪一部。单次评价记成反馈，不升级成偏好。
- 要改、要删、要换类别，直接编辑 `偏好.md` 或 `经验.md`，编号不变。

## 按意思找

`search` 先列出真有这些字的，再列出字不一样、意思相近的。搜“江面”，会找到“白鹭飞过湖面”。相近的不一定对，合不合适由 Director 看画面决定。说得具体，找得更准。

1. 一个 24 MB 的小模型把每条镜头说明、画面上的字、偏好和经验各变成一个向量，也就是 512 个数字。它学过大量成对的句子，意思相近的，向量的方向也相近。
2. 搜索词也变成向量，和每一条比方向，夹角最小的排在最前。
3. 每条只算一次，存在 `语义检索/向量.sqlite`，新加的在下次搜索时补算。几千条逐条比只要几毫秒，不需要向量数据库。

全部在本机算，不联网。没有装也能用，只按字面找。安装只做一次：

```powershell
pip install onnxruntime numpy
$to = ".local/creative/语义检索"; New-Item -ItemType Directory -Force $to
curl.exe -L -o "$to/model.onnx" https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/onnx/model_quantized.onnx
curl.exe -L -o "$to/vocab.txt" https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/main/vocab.txt
```

模型是智源研究院的 [bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5)，MIT 授权，这里用的是别人转换并压缩过的版本。

## 写偏好和经验要用户同意

写 `偏好.md` 和 `经验.md` 时，宿主弹窗显示原文，用户同意才写入。任何 Agent 都不代为确认，也不绕过。加影片和写镜头不用问。

弹窗由各宿主自带的权限功能触发：Claude Code 用 [.claude/settings.json](../.claude/settings.json)，Codex 用 [.codex/rules](../.codex/rules/library.rules)，Antigravity 用 [.agents/hooks.json](../.agents/hooks.json)。后两个要先信任本项目，Antigravity 的还没有在真机上试过。

每次改动，连同片库，都存进 `.local` 里的本地 Git，它没有远程仓库。看以前的版本用 `git -C .local log -p`。

## 独立 Critic 能看到什么

只有外部参考片的编号、片名、一句话介绍、镜头说明和画面。我们的片子、用户的话和 Director 的经验都不给它。每场评审面对同一个书架，Director 不替它挑。
