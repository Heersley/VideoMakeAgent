"""Reserved Critic host slot for the Antigravity CLI (`agy`). Selecting it fails closed.

A Critic host must receive the frames it asks for and run without its own tools,
instructions or memory. As documented for Antigravity CLI headless mode, stream-json input
accepts text blocks only, and no switch disables the built-in tools or replaces the system
prompt. Once both are possible, implement the contract of critic/claude_isolated.py here:
one isolated process per call, a strict event whitelist, declared input capabilities and a
log that the offline audit can check.
"""


def settings():
    raise RuntimeError(
        "antigravity_isolated is reserved but not usable yet: Antigravity CLI headless mode "
        "accepts text only and cannot turn off its own tools, so it cannot review frames in "
        "isolation. Choose codex_isolated, claude_isolated, langchain or api."
    )
