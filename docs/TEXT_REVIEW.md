# Director 的文字复核

当 Critic 建议补充一句信息时，Director 先查询对应版本的文字时间线，再回到成片看效果。脚本记录创作意图，画面和声音提供实际呈现的证据。这里的工具只读本地文件，输出检查记录，不能直接改片。

## 让台词只写一遍

新作品可以在生成时输出以下 JSON 数组，让渲染、字幕导出和复核共同读取。时间单位为秒，起点包含、终点不包含。示例保存为本机 `.local/timeline.json`。

```json
[
  {"kind":"subtitle", "start":1.0, "end":4.5, "text":"再看一次指针的位置。"},
  {"kind":"label", "start":1.5, "end":6.0, "text":"起点斜率"},
  {"kind":"narration", "start":1.0, "end":4.5, "text":"再看一次指针的位置。"}
]
```

三种内容分别对应字幕、画面标注和旁白稿。生成动态文字的作品宜由渲染程序导出实际的时间与文本，不要求创作者另抄一份。当前工具尚未接入自动创作流程。

## 查询和抽查

仅整理时间线时使用 Python 3.12 标准库。指定新目录保存每次结果，避免覆盖上一版。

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
