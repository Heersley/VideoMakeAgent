# 独立 Critic 的运行方式

VideoMakeAgent 的创作与导演继续使用现有宿主。仅在独立 Critic 中使用 [LangChain](https://docs.langchain.com/oss/python/langchain/overview) 驱动模型与[工具](https://docs.langchain.com/oss/python/langchain/tools)循环。[LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) 在此循环内管理状态。每次调用创建一个全新的进程内检查点容器和线程 ID，结束即释放。尚未做跨进程续跑，也没有将整部视频的创作流程固定成一张图。

```python
from critic.harness import review

messages = review(
    model, "cut.mp4", "drawn.json",
    "核验画面是否说清了关键条件。说明证据、修改建议及代价。",
    overview=[0.1, 2.9],
)
print(messages[-1].content)
```

由调用方提供支持图像和工具消息的 LangChain 聊天模型，指定恒定帧率视频、匹配该视频的[文字记录](../docs/TEXT_REVIEW.md)和概览秒数。两个可用动作分别为按关键词查画面文字的 `find_screen_text(query)`，以及按秒看一帧的 `inspect_frame(second)`。模型不能通过这两个接口指定文件路径。原有制作侧来源查询仍可用，独立审片默认不载入它。作品数据、评语和检查点不跨轮共享。

## 本机验证

为避免干扰制作环境，可在仓库根目录创建独立虚拟环境。使用 Python 3.12。离线测试不调用模型。

```powershell
python -m venv .local/critic-env
$py = '.local/critic-env/Scripts/python.exe'
& $py -m pip install -r critic/requirements.txt
& $py -m unittest discover -s tests -p test_critic_harness.py -v
```

复跑[实验 005](../experiments/critic_005/REPORT.md)还需已登录的 Codex CLI 和支持中文的字体。以下请求会消耗模型用量。请先按[隔离检查](../docs/EXPERIMENTS.md)核验探针。默认字体为 Windows 微软雅黑，可用 `--font` 指定其他字体。

```powershell
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$batch = '.local/' + [guid]::NewGuid().ToString('N').Substring(0,12)
New-Item -ItemType Directory -Path $batch
& $py experiments/critic_001/review.py probe $batch
Get-Content "$batch/context/raw.md", "$batch/access/raw.md" -Encoding utf8
# 核验后执行两次独立评审
& $py -m experiments.critic_005.run $batch
```

`trials/<id>/result.json` 保存每轮动作与结论，`calls/` 保存每次请求的附件、提示和运行记录。主持人可用批次根目录的 `mapping.json` 回查哪个样片添加了遮挡。页面上的历史样例链接仅在原实验机器可用。
