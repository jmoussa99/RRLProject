"""
Shared Azure AI agent creation. Single place for endpoint/credential and provider lifecycle.
Used by Parser, Scheduler, and Communicator agents to avoid duplication and control token use.

Supports two auth strategies:
  1. AzureOpenAIChatClient (needs AZURE_OPENAI_ENDPOINT + credential or API key) — simpler, no project needed.
  2. AzureAIAgentsProvider (needs AZURE_AI_PROJECT_ENDPOINT + DefaultAzureCredential) — legacy/full project endpoint.
"""
import os
from typing import Any, List, Callable

# Compatibility: opentelemetry-semantic-conventions-ai 0.4.x removed LLM_* span attributes
# that agent_framework.observability expects. Patch them back before importing agent_framework.
import opentelemetry.semconv_ai as _semconv_ai
for _attr, _val in [
    ("LLM_REQUEST_MODEL", "gen_ai.request.model"),
    ("LLM_RESPONSE_MODEL", "gen_ai.response.model"),
    ("LLM_TOKEN_TYPE", "llm.usage.token_type"),
    ("LLM_SYSTEM", "gen_ai.system"),
    ("LLM_REQUEST_MAX_TOKENS", "gen_ai.request.max_tokens"),
    ("LLM_REQUEST_TEMPERATURE", "gen_ai.request.temperature"),
    ("LLM_REQUEST_TOP_P", "gen_ai.request.top_p"),
]:
    if not hasattr(_semconv_ai.SpanAttributes, _attr):
        setattr(_semconv_ai.SpanAttributes, _attr, _val)

from agent_framework import FunctionTool, tool


def _wrap_tools(tools: List[Callable[..., Any]]) -> list[FunctionTool]:
    """Wrap raw callables as FunctionTool instances.

    Works around an SDK bug where ``as_agent()`` fails to serialise bare
    functions for the OpenAI API.
    """
    return [tool(fn) for fn in tools]


async def create_azure_agent(
    name: str,
    instructions: str,
    tools: List[Callable[..., Any]],
) -> tuple[Any, Any, Any]:
    """Create an Azure AI agent. Returns ``(agent, credential, provider)``.

    *credential* and *provider* may be ``None`` when using Strategy 1.
    The caller must call ``provider.__aexit__`` / ``credential.__aexit__``
    if they are not ``None``.
    """
    wrapped_tools = _wrap_tools(tools)

    # --- Strategy 1: AzureOpenAIChatClient (simpler, no project needed) ---
    openai_endpoint = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
    api_key = os.getenv("AZURE_OPENAI_API_KEY", "").strip()
    deployment = (
        os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME", "").strip()
        or os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    )

    if openai_endpoint and deployment:
        from agent_framework.azure import AzureOpenAIChatClient

        client_kwargs: dict[str, Any] = {
            "endpoint": openai_endpoint,
            "deployment_name": deployment,
            "api_version": os.getenv("AZURE_OPENAI_API_VERSION", "2025-01-01-preview").strip(),
        }
        credential = None
        if api_key:
            client_kwargs["api_key"] = api_key
        else:
            from azure.identity.aio import DefaultAzureCredential
            credential = DefaultAzureCredential()
            await credential.__aenter__()
            client_kwargs["credential"] = credential

        client = AzureOpenAIChatClient(**client_kwargs)
        agent = client.as_agent(
            name=name,
            instructions=instructions,
            tools=wrapped_tools,
        )
        return agent, credential, client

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
