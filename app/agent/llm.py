from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from app.config import Settings


class LlmUnavailableError(Exception):
    public_message = "The assistant is unavailable right now. Please try again shortly."


def _key(value: SecretStr | None, env_name: str) -> str:
    if value is None:
        raise RuntimeError(f"{env_name} is not set")

    return value.get_secret_value()


def make_chat_model(s: Settings) -> BaseChatModel:
    """The only provider-specific code. Imports are lazy so only the active
    provider's package needs to be installed."""

    if s.llm_provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=s.llm_model,
            api_key=_key(s.groq_api_key, "ODIN_GROQ_API_KEY"),
            temperature=s.llm_temperature,
            max_tokens=s.llm_max_tokens,
            timeout=s.llm_timeout_s,
            max_retries=2,
        )

    if s.llm_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=s.llm_model,
            google_api_key=_key(s.google_api_key, "ODIN_GOOGLE_API_KEY"),
            temperature=s.llm_temperature,
            max_output_tokens=s.llm_max_tokens,
            timeout=s.llm_timeout_s,
            max_retries=2,
        )

    raise ValueError(f"unknown llm_provider: {s.llm_provider}")
