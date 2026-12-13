# VideoMakeAgent 开发交接

2026-12-13 · 写给项目发起人和下一位开发 Agent

> **Give it an idea. Let it direct, design, code, render, watch, and rethink.**
>
> 给它一个想法，让它自主完成导演、设计、编程、渲染、审视与重新创作。

**当前进度**　产品定位已获用户明确认可。已有两版同题视频、完整创作案例和本地参考片。独立产品、安装包、Critic 实验、跨宿主适配均未实现。下一步见同目录的 [项目计划](PROJECT_PLAN.md)。

**阅读范围**　这份文档包含用户对两个版本的真实评价。它给开发者和实验主持人使用。独立盲评时，让评审只接触单独准备的匿名材料。

## 换工作区时怎么继续

建议使用独立目录 `E:\VideoMakeAgent`。交接时该目录尚不存在，实际以用户下次打开的工作区为准。两份文档目前位于 `E:\MakeVideo\VideoMakeAgent-handoff`，可一同复制。旧目录继续保存作品、代码和研究材料。新项目无需继承旧项目的生产流程、根级指令或整个依赖目录。

新会话可直接采用下面这段开工说明。

> 在当前独立工作区开发 VideoMakeAgent。先读 `E:\MakeVideo\VideoMakeAgent-handoff\HANDOFF.md` 和同目录的 `PROJECT_PLAN.md`。把两份文档带入新项目，保留已有文件。先实施计划中的 Phase 0，用现有两版 e 做 Critic 盲评，先验证隔离再运行评审。主持人知道答案，评审不能继承本对话、历史偏好、项目文档或答案映射。记录真实的观察、局限和下一步。旧 MakeVideo 仅作素材来源。我们边开发边学习，重要技术选择讲清原理和取舍。

## 产品共识

VideoMakeAgent 是一个面向视频创作的专业 Agent 应用。第一类用户可以在自己喜欢的编程 Agent 中创作。第二类用户可以通过应用或其他 Agent 委托整项视频任务。两种入口可以共用作品、工具和评审记录。

| 已经达成的方向 | 具体含义 |
|---|---|
| 使用成熟的 Agent 运行环境（Harness） | Codex 先行，希望支持 Claude Code、DeepSeek Harness（DSH）、Cursor 和开发者自建宿主。让现有宿主管理通用模型调用与行动循环，暂不自研通用 Harness。 |
| 把创作判断留给 Director | 允许根据题材选择故事、时长、画幅、音乐、工具和技术栈，必要时重写整个创意。 |
| 用实际作品传递审美 | 简短摘要帮助检索。判断构图、运动、节奏时要回到画面与声音。 |
| 让独立 Critic 审片 | 给它真实需求、作品和与本次评审相关的资料，保留独立判断空间。Director 对修改决策负责。 |
| 让模型升级有发挥空间 | 保留可替换的角色定义、案例、工具和评估数据，在同一组任务上重新比较新模型。 |
| 边开发边学习 | 用户正在学习 Agent 开发，希望理解每项技术为何出现，欢迎有依据的反驳。优先做能运行、能检查的小实验。 |

**实现建议仍可调整。** 先做宿主内的原生扩展，逐步发展到有独立应用的 Level 3。Python、CLI 名称 `vma`、第二个宿主、目录结构和发布形式均为候选。此前讨论过的命令和 SDK 伪代码只表达设计意图。

## 最有价值的案例

用户最初只给出选题「自然对数的底数 e 为什么特殊」，允许自由创作。第一版之后，用户要求查看真正的「Vibe 知识大赏」。创作者查看了参考片的全片抽帧，细查了几个连续片段，比较自己的作品并重新构思。用户随后只说了「重做」。

|  | 第一版 | 第二版《生长的尺度》 |
|---|---|---|
| 本地成片 | [natural_e.mp4](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e/natural_e.mp4) | [growth_e.mp4](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/growth_e.mp4) |
| 文件核验 | 68 秒，1080 × 1920，30 fps，2,040 帧 | 168 秒，1920 × 1080，30 fps，5,040 帧 |
| 创作路径 | 从一元钱能否涨到三元切入，后段依赖坐标图、数字和说明文字 | 从生长树出发，经复利时钟、双标尺、底数搜索、现实模型回到生长树 |
| 用户反馈 | 要求重新查看同类作品，之后要求重做 | 用户强烈认可，明确表示这就是想要的效果 |

两版 MP4 的时长、画幅、帧数和标题已用 ffprobe 核对。校验值仅供开发者识别原始文件，匿名副本需另算。

| 文件 | SHA-256 |
|---|---|
| natural_e.mp4 | `49A5B1AD512DFC6E8F6E6D902A4BA999AAC08C46DA4579C80FFEDC75E33C802D` |
| growth_e.mp4 | `EB0904AD9FE95BCBD925EB1C403CBA3E42A46DA71C1A7F9D5835D827C9192A81` |

**证据边界**　第二版已获得用户认可。当时由用户触发审美纠偏，创作者自己反思和重做，尚无独立 Critic 成功纠偏的实证。两片在时长、画幅、故事、技术投入等方面同时变化，仅凭这一对样本无法判断是哪项变化造成偏好，也无法证明换会话就能复现。用户对 6.3 Astra 的表现满意，下一次实验记录实际可见的模型标识，无法确认时保留未知。

### 重看第二版时可以从哪里开始

先看 [成片抽帧](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/frames.jpg)，再打开成片查看连续运动。以下是研究线索，不要求下一部照搬。

| 时间 | 值得观察的问题 |
|---|---|
| 00:00–00:14 | 新枝继续分叉，观众如何在公式出现前理解增长？ |
| 00:14–00:52 | 机械表盘、四分之一元的珠子和连续计息，如何把新增的利息变得可见？ |
| 00:52–01:00 | 先看到数字稳定再揭晓 e，等待是否值得？ |
| 01:14–01:56 | 双标尺和双指针如何让观众判断斜率？接近重合时还有没有可辨认的变化？ |
| 01:56–02:24 | 细胞、热饮和弹簧分别展示了什么？模型成立的条件是否说清？ |
| 02:24–02:48 | 从增长倍数反读时间，再回到树，首尾是否形成呼应？ |

工程入口在第二版同目录的 [film.py](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/film.py)、[stage.py](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/stage.py)、[score.py](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/score.py)、[finish.py](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/finish.py) 和 [check.py](file:///E:/MakeVideo/output/evergreen_vibe/2026-12-12/natural_e_wide/check.py)。它们用到 Python、ModernGL、GLSL、Skia、FFmpeg 和程序合成音频。脚本依赖本机的 `work/lib`、`work/ff.txt`、Windows 字体及旧项目的相对路径。直接复制几个脚本不足以独立重渲。Phase 0 只需现有成片。

## 参考作品在哪里

本地根目录为 `E:\MakeVideo\inbox\references\style_study_20261120`。`videos/<id>.mp4` 是视频，`items/<id>/contact_sheet.png` 是全片抽帧。目录有六支视频，下表是本次实际用于审美研究的五支。

| 参考作品与原页 | 本地视频 | 研究切入点 |
|---|---|---|
| [电子智人《信息论》](https://www.douyin.com/video/7690337875291950345) | [7690337875291950345](file:///E:/MakeVideo/inbox/references/style_study_20261120/videos/7690337875291950345.mp4) | 开场填字，让观众亲自体验可预测性 |
| [Iwanau《运气的形状》](https://www.douyin.com/video/7690344836800913785) | [7690344836800913785](file:///E:/MakeVideo/inbox/references/style_study_20261120/videos/7690344836800913785.mp4) | 约 01:41–01:52 的高尔顿板，落珠逐渐堆出分布 |
| [土豆未响应《宫商角徵羽》](https://www.douyin.com/video/7697671776544804138) | [7697671776544804138](file:///E:/MakeVideo/inbox/references/style_study_20261120/videos/7697671776544804138.mp4) | 开场音符、小球和选择题共同推进 |
| [肖三川川川《电势思想》](https://www.douyin.com/video/7697527130892111154) | [7697527130892111154](file:///E:/MakeVideo/inbox/references/style_study_20261120/videos/7697527130892111154.mp4) | 从空间曲面转到平面图，如何保持概念连贯 |
| [速通主义《速通节奏》](https://www.douyin.com/video/7699826971504610594) | [7699826971504610594](file:///E:/MakeVideo/inbox/references/style_study_20261120/videos/7699826971504610594.mp4) | 同一节拍线贯穿不同场景，浅色画面也成立 |

保留本地索引即可。外部视频、用户评价、原始会话和本机路径不随公开示例自动发布。新仓库公开前单独核对可分发范围。

## 哪些偏好可以直接使用

- 用户明确喜欢经典 LaTeX 风格的数学公式和数字，不喜欢数字 0 中间有点。对动态读数也要查看实际字形。用户没有单独表态是否接受斜杠零，不把助手以前的推断写成已确认偏好。
- 用户认可《生长的尺度》的整体效果，也赞同真实参考作品、独立审美评审、利用新模型能力这三个方向。
- 横屏、金青配色、发光树、时钟、特定片长、延后片名、Python 和 OpenGL 都是本期选择。保留模型为不同题材探索新方案的空间。
- 作品获赞、用户明确偏好、Agent 对成功原因的推测要分别记录。评审意见可以帮助创作者改片，不能自动变成用户偏好。

## 交接时还没有做的事

尚未建立新仓库、注册技能、配置 MCP、安装产品、运行独立盲评或更改旧生产流程。此处的案例只提供研究起点。下一位开发 Agent 可以直接从 [Phase 0](PROJECT_PLAN.md#phase-0) 开始。
