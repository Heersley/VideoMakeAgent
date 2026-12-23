"""Antigravity asks the user before the library takes a note. The command holds the whole text, so the window shows it."""
import json
import sys

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
command = json.load(sys.stdin).get("toolCall", {}).get("args", {}).get("CommandLine", "")
print(json.dumps({"decision": "force_ask", "reason": command} if "creative_library note" in command else {}, ensure_ascii=False))
