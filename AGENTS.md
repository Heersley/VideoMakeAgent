# VideoMakeAgent

目标是将视频创作全权交给 Agent：人类提出想法，Agent 自主做到成片，对质量和交付负责。用户可以随时提供素材、表达偏好、提出修改或取消，但完成作品不依赖用户中途参与。作品面向观众，重视整体质量、艺术表现与创意。

FreeYourAgent · 工程负责守住边界，Agent 负责在边界内发挥智慧。给 Agent 必要工具，让它自主选择创作路径和观察方式。

- 保持独立首评和导演讨论分离。首评使用全新上下文，仅交代匿名任务、必要的作品定位信息、用户明确偏好、外部参考片的目录及工具权限。首评写完后才开放讨论。
- Director 用 `python -m critic.dialogue <批次目录>/discussion --review` 读完评语，自行决定结束、用 `--message-critic "消息"` 联系对方，或用 `--invite` 让 Critic 先选话题。Critic 可用 `message_director` 补充、反问、回应，也能不发消息。双方都可以停止讨论。
- Critic 由独立 LangChain Harness 管理工具与权限。模型能力和授权允许时，Critic 可自行查看动作、复听声音或同时核对声画。可按本场编号保留、折叠或恢复已观察的证据。恢复计一次观察。首评不改写，讨论另存。Director 核对作品后决定是否采纳建议。
- [Creative Library](creative_library/README.md) 是 Director 的片库和记忆。创作时用 `python -m creative_library rules` 查看用户明确的底线，遵守其中适用的约束。是否查阅其他偏好、经验或影片，查什么、何时查、如何取舍，都由 Director 决定，保留有影响的参考出处。写偏好、反馈和经验时宿主会弹窗，由用户本人同意，任何 Agent 都不得代为确认或绕过。
- 查片库、看片和听声音是[一个 MCP 服务](tools/mcp_server.py)里的三个只读工具，用法写在工具自己的说明里。独立 Critic 不接这些工具。
- Critic 只能看到片库里别人的作品，每场首评都一样，不为某部片子挑选。我们自己的片子、用户的话和 Director 的经验不给它看。
- 作品、凭据、推理附件和私人评价留在本地。示例与测试使用合成材料。
- 运行方式见 README.md 和 critic/README.md。修改通用功能后运行离线测试，并记录变更与局限。
