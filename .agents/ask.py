"""Antigravity asks the user before the library takes a note and before another service may see their films. The command says all of it."""
import json
import sys

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
command = json.load(sys.stdin).get("toolCall", {}).get("args", {}).get("CommandLine", "")
asks = any(words in command for words in ("creative_library note", "studio models allow"))
print(json.dumps({"decision": "force_ask", "reason": command} if asks else {}, ensure_ascii=False))
