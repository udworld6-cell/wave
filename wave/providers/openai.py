"""OpenAI adapter with tool calls. Also the base for Groq and OpenRouter."""

import json

from .base import Provider, ProviderError, ToolCall, ToolTurn


class OpenAI(Provider):
    name = "openai"
    title = "OpenAI"
    base_url = "https://api.openai.com/v1/chat/completions"
    default_models = ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini")

    def _headers(self):
        return {"Authorization": "Bearer {0}".format(self.api_key)}

    def _wire(self, messages):
        out = []
        for message in messages:
            role = message.get("role")
            if role == "assistant" and message.get("raw"):
                out.append(message["raw"])
            elif role == "assistant" and message.get("tool_calls"):
                calls = []
                for call in message["tool_calls"]:
                    calls.append({
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call.get("arguments") or {}),
                        },
                    })
                out.append({
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": calls,
                })
            elif role == "tool":
                out.append({
                    "role": "tool",
                    "tool_call_id": message.get("tool_call_id") or "call-0",
                    "content": str(message.get("content") or ""),
                })
            else:
                images = message.get("images") or []
                if images and (role or "user") == "user":
                    parts = []
                    if message.get("content"):
                        parts.append({"type": "text",
                                      "text": message["content"]})
                    for image in images:
                        parts.append({
                            "type": "image_url",
                            "image_url": {"url": image},
                        })
                    out.append({"role": "user", "content": parts})
                else:
                    out.append({
                        "role": role or "user",
                        "content": message.get("content") or "",
                    })
        return out

    def _payload(self, messages, tools):
        payload = {
            "model": self._model_check(),
            "messages": self._wire(messages),
            "max_tokens": 800,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def chat_step(self, messages, tools=None):
        data = self._post(
            self.base_url, self._headers(), self._payload(messages, tools)
        )
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(
                "{0} ka jawab khaali aaya.".format(self.title),
                "python -m wave api test {0}".format(self.name),
            ) from None

        calls = []
        for index, item in enumerate(message.get("tool_calls") or []):
            function = item.get("function") or {}
            raw_args = function.get("arguments")
            if isinstance(raw_args, str):
                try:
                    arguments = json.loads(raw_args or "{}")
                except ValueError:
                    arguments = {}
            elif isinstance(raw_args, dict):
                arguments = raw_args
            else:
                arguments = {}
            calls.append(
                ToolCall(
                    item.get("id") or "call-{0}".format(index),
                    function.get("name") or "",
                    arguments,
                )
            )

        text = (message.get("content") or "").strip()
        if calls:
            assistant = {
                "role": "assistant",
                "content": text,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments}
                    for c in calls
                ],
                "raw": message,
            }
            return ToolTurn("tool", text, calls, assistant)
        return ToolTurn("text", text)

    def chat(self, messages):
        return self.chat_step(messages, None).text
