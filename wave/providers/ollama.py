"""Local Ollama / OpenAI-compatible endpoint adapter.

Default URL: http://localhost:11434/v1/chat/completions
Change it with the environment variable WAVE_OLLAMA_URL (for example
http://192.168.1.5:11434/v1 or a full .../v1/chat/completions URL).
No API key is needed for a local server.
"""

import os

from .. import config
from .openai import OpenAI


class Ollama(OpenAI):
    name = "ollama"
    title = "Ollama (local)"
    allow_insecure = True  # Local HTTP is allowed for this provider only.
    timeout = 120
    default_models = ("llama3.2", "qwen2.5-coder")

    @property
    def base_url(self):
        raw = (os.environ.get("WAVE_OLLAMA_URL")
               or getattr(config, "OLLAMA_BASE_URL",
                          "http://localhost:11434/v1/chat/completions"))
        raw = str(raw).strip().rstrip("/")
        if raw.endswith("/chat/completions"):
            return raw
        if raw.endswith("/v1"):
            return raw + "/chat/completions"
        return raw + "/v1/chat/completions"

    def _headers(self):
        key = (self.api_key or "").strip() or "ollama"
        return {"Authorization": "Bearer {0}".format(key)}
