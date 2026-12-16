"""Anthropic adapter with tool calls."""

from .base import Provider, ProviderError, ToolCall, ToolTurn, split_data_url


class Anthropic(Provider):
    name = "anthropic"
    title = "Anthropic"
    base_url = "https://api.anthropic.com/v1/messages"
    default_models = (
        "claude-3-5-haiku-latest",
        "claude-3-5-sonnet-latest",
    )

    def _append(self, turns, role, blocks):
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": list(blocks)})

    def _wire(self, messages):
        system = ""
        turns = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                system = (system + "\n" + (message.get("content") or "")).strip()
                continue
            if role == "tool":
                self._append(turns, "user", [{
                    "type": "tool_result",
                    "tool_use_id": message.get("tool_call_id") or "call-0",
                    "content": str(message.get("content") or ""),
                }])
                continue
            if role == "assistant":
                raw = message.get("raw") or {}
                if raw.get("content"):
                    self._append(turns, "assistant", raw["content"])
                    continue
                blocks = []
                if message.get("content"):
                    blocks.append({"type": "text", "text": message["content"]})
                for call in message.get("tool_calls") or []:
                    blocks.append({
                        "type": "tool_use",
                        "id": call["id"],
                        "name": call["name"],
                        "input": call.get("arguments") or {},
                    })
                if blocks:
                    self._append(turns, "assistant", blocks)
                continue
            images = message.get("images") or []
            if images:
                blocks = []
                for image in images:
                    mime, payload = split_data_url(image)
                    blocks.append({
                        "type": "image",
                        "source": {
                            "type": "base64", "media_type": mime,
                            "data": payload,
                        },
                    })
                if message.get("content"):
                    blocks.append({
                        "type": "text", "text": message["content"],
                    })
                self._append(turns, "user", blocks)
            else:
                self._append(turns, "user", [
                    {"type": "text", "text": message.get("content") or ""}
                ])
        return system, turns

    @staticmethod
    def _tools(tools):
        return [
            {
                "name": item["function"]["name"],
                "description": item["function"].get("description", ""),
                "input_schema": item["function"].get("parameters") or {
                    "type": "object", "properties": {}
                },
            }
            for item in tools
        ]

    def chat_step(self, messages, tools=None):
        system, turns = self._wire(messages)
        payload = {
            "model": self._model_check(),
            "max_tokens": 800,
            "messages": turns or [{"role": "user", "content": "Hello"}],
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = self._tools(tools)

        data = self._post(
            self.base_url,
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            payload,
        )
        blocks = data.get("content")
        if not isinstance(blocks, list):
            raise ProviderError(
                "Anthropic ka jawab khaali aaya.",
                "python -m wave api test anthropic",
            )

        texts = []
        calls = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(block.get("text") or "")
            elif block.get("type") == "tool_use":
                calls.append(ToolCall(
                    block.get("id"),
                    block.get("name") or "",
                    block.get("input") if isinstance(block.get("input"), dict) else {},
                ))

        text = "".join(texts).strip()
        if calls:
            assistant = {
                "role": "assistant",
                "content": text,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments}
                    for c in calls
                ],
                "raw": {"role": "assistant", "content": blocks},
            }
            return ToolTurn("tool", text, calls, assistant)
        return ToolTurn("text", text)

    def chat(self, messages):
        return self.chat_step(messages, None).text
