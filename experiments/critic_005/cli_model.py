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

    @property
    def _llm_type(self):
        return "isolated-cli"

    def bind_tools(self, tools, **kwargs):
        return self.bind(schemas=[convert_to_openai_tool(t)["function"] for t in tools])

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
        prompt = ('请作为独立视觉推理步骤，依据下方历史决定下一步。禁止调用宿主工具、访问文件或委派。'
                  '仅返回一行合法 JSON，不要代码围栏。若需要更多证据，返回 '
                  '{"action":"可用动作名","args":{参数名:参数值}}，由外层执行。'
                  '若证据已足够或无法再查，返回 {"final":"中文评审意见，限180字"}。'
                  '每次只选一个动作，最多五次，已有结果不要重复请求。\n'
                  + json.dumps(data, ensure_ascii=False))
        result = root / "response"
        invoke(command(packet, images), prompt.encode(), result)
        info = json.loads((result / "run.json").read_bytes())
        if info["inspect"]:
            raise ValueError("Unexpected CLI events. Inspect before accepting result.")
        answer = json.loads((result / "raw.md").read_bytes())
        if set(answer) == {"final"} and isinstance(answer["final"], str) and answer["final"].strip():
            msg = AIMessage(content=answer["final"])
        elif (set(answer) == {"action", "args"} and isinstance(answer["args"], dict)
              and answer["action"] in {s["name"] for s in kwargs["schemas"]}):
            msg = AIMessage(content="", tool_calls=[{"name": answer["action"], "args": answer["args"],
                                                     "id": uuid4().hex}])
        else:
            raise ValueError("Invalid action")
        return ChatResult(generations=[ChatGeneration(message=msg)])
