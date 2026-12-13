# 查询画面文字与复核来源

避免抽帧漏字时，直接查画面上的字幕、标题、公式和标注等绘制记录。视频无需先有剧本。Critic 的默认工具只返回与成片绑定的画面文字、类别和时间。制作时仍可使用原有的剧本和旁白稿查询入口。是否显示、是否可读要回看画面，是否发声要回听音轨。

```python
from tools.render_text import RenderText, make_screen_lookup

trace = RenderText(fps=30)
for n, canvas in enumerate(canvases):
    trace.frame(n)
    trace.draw(lambda s: canvas.text((80, 200), s, font=font), f"第 {n//30 + 1} 秒")
# 完成编码后绑定成片
trace.save("drawn.json", video="cut.mp4")
find_screen_text = make_screen_lookup("drawn.json", video="cut.mp4")
print(find_screen_text("第 2 秒"))
```

每次按字面关键词查询，忽略空白，返回总数及最早的 20 个匹配。只有经绘制入口传入的文字才被记录，路径、作者意见和未绘制的输入不会通过此函数返回。

## 可选的定时文本来源

新作品可以在生成时输出以下 JSON 数组，让渲染、字幕导出和复核共同读取。时间单位为秒，起点包含、终点不包含。示例保存为本机 `.local/timeline.json`。

```json
[
  {"kind":"subtitle", "start":1.0, "end":4.5, "text":"再看一次指针的位置。"},
  {"kind":"label", "start":1.5, "end":6.0, "text":"起点斜率"},
  {"kind":"narration", "start":1.0, "end":4.5, "text":"再看一次指针的位置。"}
]
```

三种内容分别对应字幕、画面标注和旁白稿。自由构思时可以先写普通文本。进入定时渲染后，原型以这一份 JSON 作为台词来源，无需再维护第二份逐字稿。

## 在绘制入口记录

下面用 Pillow 的画布示意。每一帧创建画布后取得当前文字，把最终字符串交给绘制函数。动态数字也可通过相同的入口记录。结束编码后再保存清单，让它关联该版本成片。

```python
from tools.render_text import RenderText

trace = RenderText("script.json", fps=30)
for n, canvas in enumerate(canvases):
    for cue in trace.frame(n):
        xy = (80, 900) if cue["kind"] == "subtitle" else (80, 100)
        trace.draw(lambda s: canvas.text(xy, s, font=font), cue["text"], kind=cue["kind"])
    trace.draw(lambda s: canvas.text((80, 200), s, font=font), f"第 {n//30 + 1} 秒")
# 由宿主完成编码后调用
trace.save("drawn.json", video="cut.mp4")
```

当前实现适合从第 0 帧开始按顺序渲染的恒定帧率作品。只记录通过该入口且正常返回的绘制调用，跳过绘制时回调应返回 False。同类同文在连续帧中合并为一个区间，中途消失后再次出现会另起一条。旁白稿不进入画面记录。同帧同文多处出现不区分位置，绘制后被遮挡也可能有记录。未接入的其他渲染器不会自动生成清单。

## 保留制作侧的来源查询

```python
from tools.render_text import make_lookup

find_text = make_lookup("script.json", "drawn.json", video="cut.mp4")
print(find_text("斜率"))
```

尚未渲染时只传剧本路径。返回的 `script` 表示写过，`drawn` 表示提交过绘制。没有提供绘制记录时不返回该字段。查询忽略空白，按字面匹配。绑定后若作品有新版本，应重新创建查询函数。绑定时检查剧本哈希，传入视频时还会检查视频哈希。

若宿主使用 LangChain，可选地将同一函数包装成工具。本地已用 `langchain-core==1.9.4` 验证以下调用，无需模型密钥。

```python
from langchain_core.tools import tool

lookup_tool = tool(find_text)
print(lookup_tool.invoke({"query": "斜率"}))
```

宿主固定作品，模型只能传查询词。返回字段仅含种类、文本和时间。该接口不限制模型可能获得的其他工具权限，宿主仍需控制文件访问和上下文。内容本身也需要检查是否泄露答案。此前 001–004 保持原实验输入。

当前 Codex 宿主可直接调用 Python。将来需要自定义模型循环时可评估 [LangChain 工具](https://docs.langchain.com/oss/python/langchain/tools)，需要跨进程接续评审时可评估 [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence)。作品目录保留可独立读取的剧本，无需依赖特定框架。

## 查询和抽查

仅整理时间线时使用 Python 3.12 标准库。输入也可换成 `drawn.json`。指定新目录保存每次结果，避免覆盖上一版。

```powershell
python tools/text_review.py .local/timeline.json --out .local/review-v1
Select-String -Path .local/review-v1/review.md -Pattern '斜率' -Encoding UTF8
```

核对画面时使用本机 OpenCV、RapidOCR 与 ONNX Runtime。测试环境为 OpenCV 4.13、RapidOCR 3.7.0 和已缓存的中文 PP-OCRv4 模型。首次使用需准备模型。示例使用恒定帧率成片。

```powershell
python tools/text_review.py .local/timeline.json --video .local/render.mp4 --out .local/review-v2
```

默认识别整帧。若字幕固定在画面下方，添加 `--region bottom` 只检查画面底部 20% 的字幕，标注仍检查全图。对兼容的旧脚本，可以用 Python 文件替换 JSON 输入，程序只读取形如 `sub(t, [(起始秒, 结束秒, 文字), ...])` 的字面量，不导入或运行脚本。普通绘图函数中的片名、公式与动态数字不会自动进入清单。

- `review.md` 可全文搜索，`review.json` 记录来源及成片 SHA-256、时间、从零起算的帧号、OCR 原文与状态。不同版本不混用。
- **抽查匹配** 表示该时间段中点附近有一帧识别到了整行文字。比较忽略空白、句末部分标点和百分号宽度。仍需结合字号、位置、时长和遮挡判断观看效果。
- **需回看** 表示未匹配。原片可能有文字被拆行、淡入、误识别或实际缺失。先看原帧及相邻画面，再决定处理方式。
- **未核实** 包括未提供视频、未取到区间内有效帧和旁白稿。旁白稿需要核对音轨，不能由画面证明。

工具的覆盖范围由输入清单决定。它不从未知视频中自动发现全部文字，也不检查所有帧。变帧率、语音识别、公式语义及阅读效果尚未覆盖。盲评不得自动注入包含来源和作者信息的导演记录。
