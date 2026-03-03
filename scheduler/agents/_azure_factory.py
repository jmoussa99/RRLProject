"""
Shared Azure AI agent creation. Single place for endpoint/credential and provider lifecycle.
Used by Parser, Scheduler, and Communicator agents to avoid duplication and control token use.

Supports two auth strategies:
  1. AzureOpenAIChatClient (needs AZURE_OPENAI_ENDPOINT + credential or API key) — simpler, no project needed.
  2. AzureAIAgentsProvider (needs AZURE_AI_PROJECT_ENDPOINT + DefaultAzureCredential) — legacy/full project endpoint.
"""
import os
from typing import Any, List, Callable

from agent_framework import FunctionTool

# Cached singleton client + credential for Strategy 1 to avoid
# re-creating the HTTP client on every agent request.
_cached_client: Any = None
_cached_credential: Any = None


def _wrap_tools(tools: List[Callable[..., Any]]) -> list[FunctionTool]:
    """Wrap raw callables as FunctionTool objects.

    Works around an SDK bug where ``as_agent()`` fails to serialise bare
    functions for the OpenAI API.
    """
    return [
        FunctionTool(name=fn.__name__, description=fn.__doc__ or "", func=fn)
        for fn in tools
    ]


async def _get_cached_client() -> tuple[Any, Any]:
    """Return (client, credential), creating them once on first call."""
    global _cached_client, _cached_credential

    if _cached_client is not None:
        return _cached_client, _cached_credential

    from agent_framework.azure import AzureOpenAIChatClient

    openai_endpoint = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
    api_key = os.getenv("AZURE_OPENAI_API_KEY", "").strip()
    deployment = (
        os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME", "").strip()
        or os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    )

    client_kwargs: dict[str, Any] = {
        "endpoint": openai_endpoint,
        "deployment_name": deployment,
        "api_version": os.getenv("AZURE_OPENAI_API_VERSION", "2025-01-01-preview").strip(),
    }

    if api_key:
        client_kwargs["api_key"] = api_key
    else:
        from azure.identity.aio import DefaultAzureCredential
        _cached_credential = DefaultAzureCredential()
        await _cached_credential.__aenter__()
        client_kwargs["credential"] = _cached_credential

    _cached_client = AzureOpenAIChatClient(**client_kwargs)
    return _cached_client, _cached_credential


async def create_azure_agent(
    name: str,
    instructions: str,
    tools: List[Callable[..., Any]],
) -> tuple[Any, Any, Any]:
    """Create an Azure AI agent. Returns ``(agent, credential, provider)``.

    For Strategy 1 the client is cached as a singleton, so *credential*
    and *provider* are returned as ``None`` — callers must not close them.
    """
    wrapped_tools = _wrap_tools(tools)

    # --- Strategy 1: AzureOpenAIChatClient (simpler, no project needed) ---
    openai_endpoint = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
    deployment = (
        os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME", "").strip()
        or os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    )

    if openai_endpoint and deployment:
        client, _cred = await _get_cached_client()
        agent = client.as_agent(
            name=name,
            instructions=instructions,
            tools=wrapped_tools,
        )
        # Return None for credential/provider so session.close() is a no-op
        return agent, None, None

    # --- Strategy 2: AzureAIAgentsProvider (needs project endpoint) ---
    project_endpoint = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
    if project_endpoint:
        from agent_framework.azure import AzureAIAgentsProvider
        from azure.identity.aio import DefaultAzureCredential

        credential = DefaultAzureCredential()
        await credential.__aenter__()
        provider = AzureAIAgentsProvider(credential=credential)
        await provider.__aenter__()
        agent = await provider.create_agent(
            name=name,
            instructions=instructions,
            tools=wrapped_tools,
        )
        return agent, credential, provider

    raise ValueError(
        "No Azure endpoint configured. Set AZURE_OPENAI_ENDPOINT (+ optionally "
        "AZURE_OPENAI_API_KEY) or AZURE_AI_PROJECT_ENDPOINT in your .env file."
    )
