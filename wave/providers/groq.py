"""Groq adapter. Uses the OpenAI-style chat API."""

from .openai import OpenAI


class Groq(OpenAI):
    name = "groq"
    title = "Groq"
    base_url = "https://api.groq.com/openai/v1/chat/completions"
    default_models = (
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
    )
