# 什么是导数 · 一瞬的方向

[第一版成片](../../.local/derivative/v1/derivative.mp4) · [画面文字](../../.local/derivative/v1/drawn.json) · [无损配乐](../../.local/derivative/v1/lake.wav)

2026-12-14 封存。88 秒，1920 × 1080，30 fps，H.264，AAC 双声道。原片及重渲文件只在本机，版本校验值见 [v1.json](v1.json)。这是首次独立评审前的版本。

## 导演手记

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
& $py -m films.derivative.render .local/design --still 2 37 50.5 75 79
& $py -m films.derivative.render .local/derivative/new-take
Get-FileHash .local/derivative/new-take/*
```

完整渲染要求新目录。使用固定随机种子，依次合成音轨、逐帧绘制、编码、绑定日志。同机重复渲染核对了三个文件的 SHA-256。跨系统的字体、数学库和编码器可能影响逐字节结果。

[场景和绘字](lake.py) · [运动与时间线](film.py) · [合成配乐](music.py) · [渲染入口](render.py)

所有字符串在实际绘制时交给 RenderText，包含字号样式不同的公式片段和动态读数。相邻同文合并，区间左闭右开。绘制记录不能单独证明可见性。
