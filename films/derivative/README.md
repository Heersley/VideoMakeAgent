# 什么是导数 · 一瞬的方向

**2026-12-14 定稿 · [V2 正式成片](../../.local/derivative/masters/v2/derivative.mp4)**

用户对比两版后选定 V2。保留 V1 和首次评审原件供复查。[本次评价](../../.local/derivative/acceptance.json)仅保存在本机，适用于本片。

[在浏览器中对照两版](compare.html) · [成片校验值](masters.json) · [首次独立评审](../../experiments/critic_007/REPORT.md)

| 版本 | 成片 | 时长 | 画面文字 |
|---|---|---:|---|
| V1 原版 | [2560 × 1440，60 fps](../../.local/derivative/masters/v1/derivative.mp4) | 88 秒 | [drawn.json](../../.local/derivative/masters/v1/drawn.json) |
| V2 定稿 | [2560 × 1440，60 fps](../../.local/derivative/masters/v2/derivative.mp4) | 83 秒 | [drawn.json](../../.local/derivative/masters/v2/drawn.json) |

用浏览器打开本机的 compare.html 可在两版之间切换。开头和结尾按对应时刻对齐，长短不同的片段按各自镜头的相对进度切换。源文件使用下方约定的本地目录。原始评审用片保留 30 帧规格和原有哈希，属于 V1 的同一剪辑。

## V2 的导演取舍

用户认可本片开场过渡、放大镜及公式可读性的改进方向，认为中段略显单调，要求保留原版再做一版对比。回看封存片的 9–14 秒和 35–63 秒后，采用以下改法。图形、音色和节奏的具体选择由导演决定。

- 5.8–16.55 秒。保留光珠经过的位置，同一批点沿横轴展开成曲线，呼应结尾的折叠。模型文字稍后出现，为运动让出空间。
- 35–48.35 秒。原版先右后左，修改版让两个时间段同时缩短。以第 1 秒的光点为中心，把圆镜直径从 342 放大到 660 个设计单位。珊瑚色对应前一段的平均速度，青色对应后一段。时间间隔从 0.50 秒缩至 0.10 秒、0.01 秒。两组读数和两条声部同步汇合。这样可以直接比较两侧，代价是需要同时跟踪两组数。
- 48.35–53.35 秒。曲线暂时退场，单独呈现极限表达式。下标从 29 放大到 56 个设计单位。随后回到切线图，保留顶点、下落和最后的折叠。
- 本次同时改变转场、布局、时长和配乐。只做版本比较，不据此归因单项改动的效果。首次 Critic 只评审过 V1。

## 本机核验

在仓库根目录运行 `python -m films.derivative.verify`。需要保留首次评审用片及两版原始交付文件。核对两版编码参数、时间、哈希和绘制记录，并按帧比较原始 30 fps 与 60 fps 版 V1 在相同时刻的文字集合。抽查 V2 的三组双侧读数、极限下标和下落速度。该核验不判断美感。

## 首次评审原件

[第一版封存片](../../.local/derivative/v1/derivative.mp4) · [画面文字](../../.local/derivative/v1/drawn.json) · [无损配乐](../../.local/derivative/v1/lake.wav)

2026-12-14 封存。88 秒，1920 × 1080，30 fps，H.264，AAC 双声道。原片及重渲文件只在本机，版本校验值见 [v1.json](v1.json)。这是首次独立评审前的版本。

## V1 导演手记

假设观众能读坐标图，第一次接触导数。夜湖上一颗光珠停在半空，观众看不出它正要去哪儿。把运动按时间画开，两次经过同一高度的瞬间分居顶点两侧。再把时间轴折回，两点重新叠在一起。用同一场景提出问题，也用它收尾。

横向构图为时间轴留出空间。金色保留给光珠和高度，青色用来表现变化。局部圆镜等比放大横纵两轴。原创器乐的音序在最高点前后反向，画面独立承担讲解，没有旁白。这些是本片的创作选择，不计入用户偏好。

| 时间 | 画面 |
|---|---|
| 0–10 秒 | 停格与抛接 |
| 10–26 秒 | 画出高度曲线，找出两次经过 15 米的时刻 |
| 26–53 秒 | 从一秒的平均速度开始，分别从左右缩小时间间隔 |
| 53–64 秒 | 给出极限表达式，重演割线趋向切线 |
| 64–78 秒 | 切线随光珠转动，速度从正经过零到负 |
| 78–88 秒 | 折回时间轴，回到湖上 |

以抛出位置为高度零点，向上为正。取初速 20 米/秒、重力加速度大小 10 米/秒²，忽略空气阻力。高度 h(t) = 20t − 5t²，0 ≤ t ≤ 4。第 1 秒到 1 + d 秒的差商化简为 10 − 5d，d 可正可负且非零。这个例子中两侧的极限均为 10。图上时间由读数决定，讲解时有停顿和变速。片中只展示可导情形。

## 重渲

在仓库根目录使用 Windows、Python 3.12.4、FFmpeg 9.0.2 完整版和系统字体 NotoSerifSC-VF.ttf、NotoSansSC-VF.ttf、cambria.ttc、cambriai.ttf。字体来自 Windows Fonts 目录。未使用旧项目素材。FFmpeg 在 PATH 中时可略去选择版本的一行。

```powershell
python -m venv .local/film-env
$py = '.local/film-env/Scripts/python.exe'
& $py -m pip install -r films/derivative/requirements.txt
$env:FFMPEG_BIN = Split-Path (Get-Command -All ffmpeg | Where-Object Source -Match 'Gyan.FFmpeg' | Select-Object -First 1).Source
& $py -m films.derivative.render .local/design --version v2 --preview --still 12 37 43 50 73
& $py -m films.derivative.render .local/derivative/new-preview --version v2 --preview
& $py -m films.derivative.render .local/derivative/masters/v1 --version v1
& $py -m films.derivative.render .local/derivative/masters/v2 --version v2
& "$env:FFMPEG_BIN/ffmpeg.exe" -n -ss 2.3 -i .local/derivative/masters/v1/derivative.mp4 -frames:v 1 -vf scale=1440:810 -q:v 2 .local/derivative/masters/cover.jpg
```

默认按 2560 × 1440、60 fps 输出，--preview 按 1920 × 1080、30 fps 输出。--still 仅导出 960 × 540 的检查图。完整渲染要求新目录，若本机已有成片，请更换输出目录。使用固定随机种子，依次合成音轨、逐帧绘制、编码、绑定日志。首次评审使用的 30 帧原件曾在同机重复渲染，三个文件的 SHA-256 一致。跨系统的字体、数学库和编码器可能影响逐字节结果。

[场景和绘字](lake.py) · [原版运动与时间线](film.py) · [修改版镜头](revision.py) · [合成配乐](music.py) · [渲染入口](render.py)

所有字符串在实际绘制时交给 RenderText，包含字号样式不同的公式片段和动态读数。相邻同文合并，区间左闭右开。绘制记录不能单独证明可见性。
