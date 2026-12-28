---
name: render-film
description: 渲染影片前先读。包括怎样接上分段并行的渲染工具、估计要渲多久、出样片和成片、只重渲改过的几秒、断了接着渲、留下画面文字记录，以及用户说“定稿”以后压缩旧版本。给新片写渲染器时也读。
---

# 渲染影片

用什么做画面由你决定。逐帧用程序画的片子，可以把画法交给现成的渲染工具：它管分段、并行、按内存和核数增减路数、续渲、拼接和画面文字记录，你只管画什么、渲哪一段。剪辑实拍、合成素材，直接用 FFmpeg 或别的工具也一样。

```python
# films/demo/render.py
import argparse
import numpy as np
from tools import render as chunked

SIZES = {"preview": (1280, 720, 30, 20), "master": (2560, 1440, 60, 18)}   # 宽、高、帧率、CRF

class Film:
    def __init__(self, trace, width):          # 每一路各建一次
        self.trace, self.width, self.height = trace, width, width * 9 // 16
    def render(self, t):                       # 第 t 秒的一帧，BGRA
        self.trace.draw(lambda words: None, "画面上的字")   # 真正写字的函数放在第一个参数里，字就进了 drawn.json
        return np.zeros((self.height, self.width, 4), np.uint8)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    chunked.add_arguments(parser, SIZES, default="master")
    chunked.run(parser.parse_args(), Film, duration=12, name="demo", sizes=SIZES)   # 有声音时加 sound=函数
```

```bash
videomakeagent python -m films.demo.render Film/12.23/片名_V1 --estimate                     # 抽样估计要多久，不写影片
videomakeagent python -m films.demo.render Film/12.23/片名_V1 --size preview --span 60 75    # 只看一小段
videomakeagent python -m films.demo.render Film/12.23/片名_V1                                # 整片。断了就把同一条命令再跑一遍
videomakeagent python -m films.demo.render Film/12.24/片名_V2 --keep-old --redo 120 125      # 只重渲改过的几秒，其余用上次的分段
```

- 每一版一个新文件夹，工具不会盖掉已有的影片。完整说明：`videomakeagent python -m pydoc tools.render`。
- 代码一改，旧分段默认都算过期。改动只影响几秒时用 `--keep-old --redo`，影响全片时就别加。分段在 `.local/render/`，定稿前留着。
- 有 NVIDIA 显卡，`chunked.run` 里传 `encoder=chunked.nvenc`，由显卡编码。
- 这个 Python 里有 NumPy、SciPy、Pillow、OpenCV、PyAV、skia-python 和 soundfile。还要别的包，用 `uv pip install --python <这个 Python 的路径> 包名`，路径由 `videomakeagent python -c "import sys; print(sys.executable)"` 给出。更新程序后要重装。

## 送评要有画面文字记录

Critic 用它查画面上写过什么字，首评需要。用上面的工具渲，它自动和成片放在一起。别的做法渲的片子，自己写一份：

```python
from tools.render_text import RenderText

trace = RenderText(fps=30)
for n in range(帧数):
    trace.frame(n)                                                # 每一帧一次，从 0 开始
    trace.draw(lambda words: None, "这一帧上的字", kind="subtitle")   # 没有字就不调用
trace.save("drawn.json", video="片名.mp4")                         # 影片编码完以后写
```

## 用户不要中间带点的 0 时

在 `.videomakeagent.json` 里写 `"plain_zero": true`，渲染工具遇到这种字体就停。`videomakeagent fonts 字体文件` 能查。

## 用户说“定稿”以后

没有这句话就不做。让你腾空间不算定稿。

1. 在 `films/<片>/versions.json` 里登记各版：`{"v1": {"folder": "Film/12.23/片名_V1", "sha256": {"片名.mp4": "……"}}}`，哈希在各版的 `render.json` 里。
2. `videomakeagent slim <片> <成片的名字>` 先列出会动哪些，再加 `--apply`。别的版本换成 1080p 副本，成片原件不动。
3. 删掉这部片子在 `.local/render/` 和 `.local/tmp/` 里的东西。
