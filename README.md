# VideoMakeAgent

给它一个想法，让它自主完成导演、设计、编程、渲染、审视与重新创作。

先在现有 Agent 宿主上实验。Director 决定创意与改片，Critic 独立观察作品、提出可以回看验证的意见。当前是 Phase 0，先用一组同题作品检验审美比较能力。

[开发交接](docs/HANDOFF.md) · [项目计划](docs/PROJECT_PLAN.md) · [更新日志](CHANGELOG.md)

[Phase 0 首轮报告](experiments/critic_001/REPORT.md) 记录四次独立抽帧评审、镜头复核和局限。原始反馈仅保留在本机。

这是本地开发仓库。交接文档包含用户评价和原片位置，仅供主持人使用。不要把仓库或历史记录直接作为评审上下文或公开示例。

## 重跑 Phase 0

在仓库根目录使用 PowerShell。首轮环境为 Python 3.12、OpenCV 4.13、Pillow 11.3、FFmpeg 和 ffprobe 9.0.2、已登录的 Codex CLI 0.177.1。CLI 会把中性任务和匿名抽帧交给当前 Codex 服务，消耗模型用量。仅使用获准处理的本地素材。

```powershell
# 本机 PATH 首位的旧版 FFmpeg 无法启动，选用 WinGet 版
$env:FFMPEG_BIN = Split-Path (Get-Command -All ffmpeg | Where-Object Source -Match 'Gyan.FFmpeg' | Select-Object -First 1).Source
python experiments/critic_001/prepare.py E:\MakeVideo
# 填入上一步首行输出的完整批次目录
$env:VMA_BATCH = '.local/<批次编号>'
python -m unittest discover -s tests -v
python experiments/critic_001/review.py probe $env:VMA_BATCH
Get-Content "$env:VMA_BATCH/context/raw.md", "$env:VMA_BATCH/access/raw.md" -Encoding utf8
```

主持人先检查自检记录。附件应读到 PILOT 6385，父目录图应被拒绝，指令中不得出现项目资料、历史评语或答案。若不满足，排查隔离或标为非盲。经核验后运行一次：

```powershell
python experiments/critic_001/review.py review $env:VMA_BATCH
python experiments/critic_001/audit.py $env:VMA_BATCH
```

脚本为每轮单开临时进程，只附带抽帧，不播放 MP4。每批次只写一次。先留存 `results/<轮次>/raw.md`、事件与用量，再用 `private/manifest.json` 的映射、采样时间和来源复核。原片留在旧目录。新增批次会重新随机化，保留所有失败记录。宿主或权限变化后重新验证隔离。
