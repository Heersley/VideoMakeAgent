# 007 · 第一部原生作品的首次独立单片评审

2026-12-14 · 一部作品，一轮开放评审。Director 已在提交 `6993c83` 封存[《什么是导数》第一版](../../films/derivative/README.md)。本轮到原始记录为止，未据此修改作品，尚未共同讨论。

[原片](../../.local/derivative/v1/derivative.mp4) · [完整原始评语](../../.local/f4ab372c910e/trial/raw.md) · [动作与结论](../../.local/f4ab372c910e/trial/result.json) · [LangChain 消息及图片](../../.local/f4ab372c910e/trial/messages.json) · [72 个文件的 SHA-256](../../.local/f4ab372c910e/checksums.json)

## 任务和权限

> 请独立评审这部作品。用户偏好是作品面向观众，优先整体质量、艺术表现与创意，阅读体验其次。

使用独立 LangChain 1.6.0 进程、临时内存图和既有 CliModel。每次推理单开 Codex CLI 0.177.4 临时线程，由 LangChain 提供本轮历史。推理强度请求 medium，模型版本和金额未知。没有提供主题之外的创作资料、Director 自评、历史实验、参考片、检查要求或预期结论。首轮以匿名 A 编号均匀抽取 [36 帧](../../.local/f4ab372c910e/trial/overview.json)，附三张概览图。可选复看单帧、区间六帧或查画面绘字，最多五次，可自行结束。只提供视觉材料。

[上下文探针](../../.local/f4ab372c910e/context/raw.md) 读出附件，未报告项目文档、历史对话或实验答案。宿主仍显示通用工作区偏好、工具名称及一条 Git 审批记录。[权限探针](../../.local/f4ab372c910e/access/raw.md) 对目录内外两张图均拒绝读取，原因是 Windows 沙箱无法实施分区读取而关闭访问。正式调用关闭宿主看图、命令行、记忆等能力。已核对作品输入与本轮历史，无法证明宿主上下文完全空白，按非严格盲评记录。

## 实际调用顺序

| 步骤 | 请求中的图片数（含重发） | 本步返回 | 耗时 |
|---|---:|---|---:|
| [1](../../.local/f4ab372c910e/trial/calls/dc8e934bbf01/response/prompt.txt) | 3 | [复看 77.5 至 83.5 秒](../../.local/f4ab372c910e/trial/calls/dc8e934bbf01/response/raw.md) | 31.75 秒 |
| [2](../../.local/f4ab372c910e/trial/calls/ec5bb5a36ad1/response/prompt.txt) | 9 | [复看 58 至 64 秒](../../.local/f4ab372c910e/trial/calls/ec5bb5a36ad1/response/raw.md) | 20.05 秒 |
| [3](../../.local/f4ab372c910e/trial/calls/e479bfeea54c/response/prompt.txt) | 15 | [复看 7 至 13 秒](../../.local/f4ab372c910e/trial/calls/e479bfeea54c/response/raw.md) | 20.75 秒 |
| [4](../../.local/f4ab372c910e/trial/calls/f6b055967786/response/prompt.txt) | 21 | [最终响应原始 JSON](../../.local/f4ab372c910e/trial/calls/f6b055967786/response/raw.md) | 27.64 秒 |

三次调用均为 inspect_clip，起点包含、终点不包含。本轮没有调用 inspect_frame 或 find_screen_text。共计 100.19 秒推理请求时间，输入 87,113 tokens，输出 436 tokens。抽帧无法验证连续运动或音轨。未采集真人反馈。

## 核验与复跑

本机运行 [audit.py](audit.py) 复算概览、复看帧与请求历史，核对四个独立线程、附件字节、调用参数、事件状态和原文。另核对消息与工具 ID、封存原片和文字清单哈希。原始材料留在本机，不进入提交。

按 [Critic 环境说明](../../critic/README.md) 准备 Python、Pillow、OpenCV 和 LangChain。仓库根目录下执行以下离线核对，不调用模型。

```powershell
python -m experiments.critic_007.audit .local/f4ab372c910e/trial .local/derivative/v1/derivative.mp4 .local/derivative/v1/drawn.json
```

以下命令只用于另开一次实验，会消耗模型用量。先按[实验说明](../../docs/EXPERIMENTS.md)核对探针记录。原批次不可覆盖。

```powershell
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
python experiments/critic_001/review.py probe $batch
Get-Content "$batch/context/raw.md","$batch/access/raw.md" -Encoding utf8
# 核对后再运行
python -m experiments.critic_007.run $batch .local/derivative/v1/derivative.mp4 .local/derivative/v1/drawn.json
```
