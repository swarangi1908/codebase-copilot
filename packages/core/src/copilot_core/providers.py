"""The model clients that answer questions, set up from the settings."""

from copilot_core.config import get_settings
from copilot_core.embeddings import Embedder, GeminiEmbedder
from copilot_core.llm import LLM, GeminiLLM


def query_embedder() -> Embedder | None:
    key = get_settings().gemini_api_key
    # Someone is waiting for this one, so give up on a rate limit quickly.
    return GeminiEmbedder(key, max_wait=5) if key else None


def chat_llm() -> LLM | None:
    settings = get_settings()
    models = [name.strip() for name in settings.llm_models.split(",") if name.strip()]
    return GeminiLLM(settings.gemini_api_key, models) if settings.gemini_api_key else None
