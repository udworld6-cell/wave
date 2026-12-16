"""OpenRouter adapter. Uses the OpenAI-style chat API."""

from .openai import OpenAI


class OpenRouter(OpenAI):
    name = "openrouter"
    title = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1/chat/completions"
    default_models = (
        "openai/gpt-4o-mini",
        "meta-llama/llama-3.3-70b-instruct",
    )

    def _headers(self):
        return {
            "Authorization": "Bearer {0}".format(self.api_key),
            "X-Title": "WAVE",
        }
