# Claude Code 入口

本项目只有一份 Agent 指引，即 AGENTS.md。下一行将其原样导入。不要在本文件复制或改写其中的规则，修改指引请改 AGENTS.md。

@AGENTS.md

## AGENTS.md 在 Claude Code 中的对应

以下只说明已有约定在 Claude Code 里落在哪里，不新增规则。

- **你是 Director，不是独立 Critic。** 独立首评只能通过 `python -m experiments.critic_007.run` 运行，推理后端由 `VMA_CRITIC_BACKEND` 显式选择。不要用子代理、Agent 工具或你自己代替首评。后端为 `claude_isolated` 时同样如此，它是另起的隔离进程，不是本会话。子代理可能继承本项目指引和会话上下文，无法满足首评隔离。
- **偏好与经验的去处。** Claude Code 的自动记忆只记开发协作方式。用户确认的偏好、具体反馈、创作记录和模型推测，按 AGENTS.md 用 Creative Library 分别保存并保留出处。
- **工具。** 三个工具在 `.mcp.json` 注册，第一次由用户在弹窗里批准，以后每次对话都直接看得到。看不到就是没批准或没启动，`/mcp` 里能查；`python -m creative_library` 一样能找片、看片。
- **命令环境。** README 中的命令示例为 PowerShell。在其他 shell 中按相同参数改写。
