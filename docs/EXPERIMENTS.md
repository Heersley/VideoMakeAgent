# Phase 0 实验复现

[返回项目首页](../README.md) · [首轮报告](../experiments/critic_001/REPORT.md) · [002–004 研究报告](../experiments/critic_002_004/REPORT.md) · [预先约定](../experiments/critic_002_004/PLAN.md)

本文供实验主持人使用。代码和汇总数据可以直接阅读。原片、参考片、评审附件与会话原文保存在实验机器，克隆仓库不会获得这些材料。报告中的本机链接依赖对应批次。以项目根目录为工作目录。

**历史口径**　001–004 的交付题问“你会把哪一部交给用户？”。实验测量的是模型如何理解这个提问。真实观众未参与，这些结果不代表观众偏好。保留当时的提示词、分组和摘要值，以便审计。新任务使用[面向观众的创作原则](CREATIVE_DIRECTION.md)。

## 离线测试

```powershell
python -m unittest discover -s tests -v
```

指定 `VMA_BATCH` 和 `VMA_STUDY` 后还会核验相应的真实批次。没有对应材料时，涉及真实数据的测试会跳过。

## 准备 001 材料库和重跑首轮

在仓库根目录使用 PowerShell。首轮环境为 Python 3.12、OpenCV 4.13、Pillow 11.3、FFmpeg 和 ffprobe 9.0.2、已登录的 Codex CLI 0.177.1。CLI 会把中性任务和匿名抽帧交给当前 Codex 服务，消耗模型用量。仅使用获准处理的本地素材。

```powershell
# 本机 PATH 首位的旧版 FFmpeg 无法启动，选用 WinGet 版
$env:FFMPEG_BIN = Split-Path (Get-Command -All ffmpeg | Where-Object Source -Match 'Gyan.FFmpeg' | Select-Object -First 1).Source
# 指向具备 prepare.py 约定目录和原件哈希的本地素材库
python experiments/critic_001/prepare.py $env:VMA_MEDIA_ROOT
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

## 复核 002–004

在本机仓库根目录执行下列命令。默认只读取结果并重建本地页面，不调用模型。

```powershell
$dir = 'experiments/critic_002_004'
$env:VMA_STUDY = '.local/dec130020004'
python "$dir/audit_trials.py" $env:VMA_STUDY
python "$dir/explore.py" $env:VMA_STUDY
```

新实验需先按上节准备 001 材料库。新建不同的 12 位十六进制批次目录，沿用 001 的无答案隔离探针，核验后再执行正式实验。下列完整运行会消耗模型用量，本轮成功请求约 182 万输入 tokens。文本和媒体两阶段可分开运行。

```powershell
$dir = 'experiments/critic_002_004'
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
python experiments/critic_001/review.py probe $batch
Get-Content "$batch/context/raw.md", "$batch/access/raw.md" -Encoding utf8
python "$dir/study.py" init $batch --library $env:VMA_BATCH
# 主持人核验探针后再启动正式评审
python "$dir/study.py" text $batch
python "$dir/study.py" media $batch
python "$dir/explore.py" $batch
```

若终评因用量上限失败且没有任何回答，可在额度恢复后执行一次 `python "$dir/audit_trials.py" $batch --retry-missing`。只处理符合上述条件的失败终评，保留先前记录，之后重新生成页面。
