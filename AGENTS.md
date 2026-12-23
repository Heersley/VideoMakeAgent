# VideoMakeAgent

目标是将视频创作全权交给 Agent：人类提出想法，Agent 自主做到成片，对质量和交付负责。用户可以随时提供素材、表达偏好、提出修改或取消，但完成作品不依赖用户中途参与。作品面向观众，重视整体质量、艺术表现与创意。

FreeYourAgent · 给 Agent 必要工具，让它自主选择创作路径和观察方式。

- 保持独立首评和导演讨论分离。首评使用全新上下文，仅交代匿名任务、必要的作品定位信息、用户明确偏好及工具权限。首评封存后才开放讨论。
- Director 用 `python -m critic.dialogue <批次目录>/discussion --review` 读完评语，自行决定结束、用 `--message-critic "消息"` 联系对方，或用 `--invite` 让 Critic 先选话题。Critic 可用 `message_director` 补充、反问、回应，也能不发消息。双方都可以停止讨论。
- Critic 由独立 LangChain Harness 管理工具与权限。模型能力和授权允许时，Critic 可自行查看动作、复听声音或同时核对声画。外部参考只授权画面。可按本场编号保留、折叠或恢复已观察的证据。恢复计一次观察。保留首评原件，讨论另存。Director 核对作品后决定是否采纳建议。
- 可给 Critic 开放单独批准的外部片段。首评只在冻结的匿名集合内自主检索，禁止导入 Director 的参考清单、创作经验和历史评价。
- Director 可使用 [Creative Library](creative_library/README.md) 的 search、view 和 recall 自主检索片段与经验。开始创作时用 `recall --kind preference` 列出已确认的偏好和类别，适用的底线须遵守，其余由 Director 取舍。保留有影响的参考出处。个人偏好须有用户明确确认，单次反馈和推测独立保存。
- 作品、凭据、推理附件和私人评价留在本地。示例与测试使用合成材料。
- 运行方式见 README.md 和 critic/README.md。修改通用功能后运行离线测试，并记录变更与局限。
