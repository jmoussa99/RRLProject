"""
Lightweight LLM utility for direct chat-completion calls.

Used by reasoning modules to replace hard-coded heuristics with LLM prompts.
Falls back gracefully so the app keeps working even when the LLM is unavailable.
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
    """Return a sync ChatCompletionsClient (Azure AI Inference SDK)."""
    global _client
    if _client is not None:
        return _client

    try:
        from azure.ai.inference import ChatCompletionsClient
        from azure.identity import DefaultAzureCredential
    except ImportError as exc:
        raise ImportError(
            "azure-ai-inference and azure-identity are required.  "
            "pip install azure-ai-inference azure-identity"
        ) from exc

    endpoint = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
    if not endpoint:
        raise ValueError("AZURE_AI_PROJECT_ENDPOINT is not set.")

    _client = ChatCompletionsClient(
        endpoint=endpoint,
        credential=DefaultAzureCredential(),
    )
    return _client


def _deployment() -> str:
    name = os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    if not name:
        raise ValueError("AZURE_AI_MODEL_DEPLOYMENT_NAME is not set.")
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
    from azure.ai.inference.models import SystemMessage, UserMessage

    client = _get_client()
    response = client.complete(
        model=_deployment(),
        messages=[
            SystemMessage(content=system_prompt),
            UserMessage(content=user_prompt),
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
