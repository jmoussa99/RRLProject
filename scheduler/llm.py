"""
Lightweight LLM utility for direct chat-completion calls.

Used by reasoning modules to replace hard-coded heuristics with LLM prompts.
Falls back gracefully so the app keeps working even when the LLM is unavailable.

Uses the standard ``openai`` Python library with ``AzureOpenAI`` for API-key
authentication against Azure OpenAI (cognitiveservices.azure.com endpoints).
"""
import json
import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Singleton client (lazy-initialised)
# ---------------------------------------------------------------------------
_client: Any = None


def _get_client():
    """Return a sync AzureOpenAI client authenticated with an API key."""
    global _client
    if _client is not None:
        return _client

    try:
        from openai import AzureOpenAI
    except ImportError as exc:
        raise ImportError(
            "openai is required.  pip install openai"
        ) from exc

    # Primary env vars, with legacy fallbacks
    endpoint = (
        os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
        or os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
    )
    api_key = os.getenv("AZURE_OPENAI_API_KEY", "").strip()
    api_version = os.getenv("AZURE_OPENAI_API_VERSION", "2025-01-01-preview").strip()

    if not endpoint:
        raise ValueError("AZURE_OPENAI_ENDPOINT is not set.")
    if not api_key:
        raise ValueError("AZURE_OPENAI_API_KEY is not set.")

    _client = AzureOpenAI(
        azure_endpoint=endpoint,
        api_key=api_key,
        api_version=api_version,
    )
    return _client


def _deployment() -> str:
    name = (
        os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME", "").strip()
        or os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    )
    if not name:
        raise ValueError("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME is not set.")
    return name


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def llm_complete(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.3,
    max_tokens: int = 512,
) -> str:
    """Send a chat-completion request and return the assistant's text.

    Raises on network / auth errors — callers should catch and fall back.
    """
    client = _get_client()
    response = client.chat.completions.create(
        model=_deployment(),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return response.choices[0].message.content.strip()


def llm_json(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.1,
    max_tokens: int = 512,
) -> dict:
    """Call llm_complete and parse the result as JSON.

    Tries the raw response first; if that fails, extracts the first ``{…}``
    block.  Raises ``ValueError`` if no valid JSON can be found.
    """
    raw = llm_complete(system_prompt, user_prompt, temperature, max_tokens)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # LLMs sometimes wrap JSON in markdown fences — strip and retry.
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass
        raise ValueError(f"Could not parse JSON from LLM response: {raw!r}")
