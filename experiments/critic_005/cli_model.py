"""Experiment-only inference bridge. LangChain executes all media tools."""
import base64
import json
from pathlib import Path
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from experiments.critic_001.review import command, invoke


class CliModel(BaseChatModel):
    work: Path
    action_budget: int = 5

    @property
    def _llm_type(self):
        return "isolated-cli"

    def bind_tools(self, tools, **kwargs):
        return self.bind(schemas=[convert_to_openai_tool(t)["function"] for t in tools])

    def protocol(self, remaining):
        return ('禁止调用宿主工具、访问文件或委派。只返回一行 JSON。'
                '输出 {"final":"中文评审意见"}，或在有可用动作时返回 '
                '{"action":"动作名","args":{参数名:参数值}}。'
                f'剩余动作上限 {remaining}。\n')

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        root = self.work / uuid4().hex[:12]
        packet = root / "packet"
        packet.mkdir(parents=True)
        images, history = [], []
        for m in messages:
            content = []
            for part in m.content if isinstance(m.content, list) else [m.content]:
                if isinstance(part, str):
                    content.append(part)
                elif part["type"] == "text":
                    content.append(part["text"])
                elif part["type"] == "image_url":
                    prefix, encoded = part["image_url"]["url"].split(",", 1)
                    if prefix != "data:image/jpeg;base64":
                        raise ValueError("Expected embedded image")
                    path = packet / f"{len(images)+1}.jpg"
                    path.write_bytes(base64.b64decode(encoded, validate=True))
                    images.append(path)
                    content.append(f"[附图 {len(images)}]")
                else:
                    raise ValueError("Unsupported block")
            history.append(dict(role=m.type, content=content, calls=getattr(m, "tool_calls", []),
                                name=m.name))
        data = {"available_actions": kwargs["schemas"], "history": history}
        start = max((i for i, item in enumerate(history) if item["role"] == "human"), default=0)
        remaining = max(0, self.action_budget - sum(len(item["calls"]) for item in history[start:]))
        prompt = self.protocol(remaining) + json.dumps(data, ensure_ascii=False)
        result = root / "response"
        invoke(command(packet, images), prompt.encode(), result)
        info = json.loads((result / "run.json").read_bytes())
        if info["inspect"]:
            raise ValueError("Unexpected CLI events. Inspect before accepting result.")
        answer = json.loads((result / "raw.md").read_bytes())
        msg = self.parse_answer(answer, kwargs["schemas"])
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def parse_answer(self, answer, schemas):
        if set(answer) == {"final"} and isinstance(answer["final"], str) and answer["final"].strip():
            msg = AIMessage(content=answer["final"])
        elif (set(answer) == {"action", "args"} and isinstance(answer["args"], dict)
              and answer["action"] in {s["name"] for s in schemas}):
            msg = AIMessage(content="", tool_calls=[{"name": answer["action"], "args": answer["args"],
                                                     "id": uuid4().hex}])
        else:
            raise ValueError("Invalid action")
        return msg
