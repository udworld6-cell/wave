"""Google Gemini adapter with tool calls.

The key goes in a header, not in the URL, so it cannot leak into an error
message or a log line.
"""

from .base import Provider, ProviderError, ToolCall, ToolTurn, split_data_url


class Gemini(Provider):
    name = "gemini"
    title = "Google Gemini"
    base_url = (
        "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    )
    default_models = (
        "gemini-2.0-flash",
        "gemini-2.5-flash",
    )

    def _wire(self, messages):
        system = ""
        contents = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                system = (system + "\n" + (message.get("content") or "")).strip()
                continue
            if role == "tool":
                contents.append({
                    "role": "user",
                    "parts": [{
                        "functionResponse": {
                            "name": message.get("name") or "tool",
                            "response": {"result": str(message.get("content") or "")},
                        }
                    }],
                })
                continue
            if role == "assistant":
                parts = []
                if message.get("content"):
                    parts.append({"text": message["content"]})
                for call in message.get("tool_calls") or []:
                    parts.append({
                        "functionCall": {
                            "name": call["name"],
                            "args": call.get("arguments") or {},
                        }
                    })
                if parts:
                    contents.append({"role": "model", "parts": parts})
                continue
            images = message.get("images") or []
            if images:
                parts = []
                for image in images:
                    mime, payload = split_data_url(image)
                    parts.append({
                        "inline_data": {
                            "mime_type": mime, "data": payload,
                        }
                    })
                if message.get("content"):
                    parts.append({"text": message["content"]})
                contents.append({"role": "user", "parts": parts})
            else:
                contents.append({
                    "role": "user",
                    "parts": [{"text": message.get("content") or ""}],
                })
        return system, contents

    @classmethod
    def _schema(cls, schema):
        if not isinstance(schema, dict):
            return {"type": "object", "properties": {}}
        out = {}
        for key, value in schema.items():
            if key in ("additionalProperties", "$schema"):
                continue
            if key == "type" and isinstance(value, str):
                out[key] = value.lower()
            elif key == "properties" and isinstance(value, dict):
                out[key] = {name: cls._schema(item) for name, item in value.items()}
            elif key == "items":
                out[key] = cls._schema(value)
            else:
                out[key] = value
        return out

    def _declarations(self, tools):
        return [
            {
                "name": item["function"]["name"],
                "description": item["function"].get("description", ""),
                "parameters": self._schema(
                    item["function"].get("parameters") or {}
                ),
            }
            for item in tools
        ]

    def chat_step(self, messages, tools=None):
        system, contents = self._wire(messages)
        payload = {
            "contents": contents or [
                {"role": "user", "parts": [{"text": "Hi"}]}
            ]
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            payload["tools"] = [
                {"functionDeclarations": self._declarations(tools)}
            ]

        data = self._post(
            self.base_url.format(model=self._model_check()),
            {"x-goog-api-key": self.api_key},
            payload,
        )
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(
                "Gemini ka jawab khaali aaya.",
                "python -m wave api test gemini",
            ) from None

        texts = []
        calls = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            if "functionCall" in part:
                call = part["functionCall"] or {}
                calls.append(ToolCall(
                    "call-{0}".format(len(calls)),
                    call.get("name") or "",
                    call.get("args") if isinstance(call.get("args"), dict) else {},
                ))
            elif "text" in part:
                texts.append(part.get("text") or "")

        text = "".join(texts).strip()
        if calls:
            assistant = {
                "role": "assistant",
                "content": text,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments}
                    for c in calls
                ],
            }
            return ToolTurn("tool", text, calls, assistant)
        return ToolTurn("text", text)

    def chat(self, messages):
        return self.chat_step(messages, None).text
