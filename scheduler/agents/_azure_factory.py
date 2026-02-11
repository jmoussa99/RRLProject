"""
Shared Azure AI agent creation. Single place for endpoint/credential and provider lifecycle.
Used by Parser, Scheduler, and Communicator agents to avoid duplication and control token use.
"""
import os
from typing import Any, List, Callable

try:
    from agent_framework.azure import AzureAIAgentsProvider
    from azure.identity.aio import DefaultAzureCredential
except ImportError as e:
    raise ImportError(
        "agent_framework and azure-identity are required. Install with: pip install agent-framework-azure-ai azure-identity"
    ) from e


def _check_env() -> None:
    endpoint = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
    deployment = os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    if not endpoint or not deployment:
        raise ValueError(
            "Set AZURE_AI_PROJECT_ENDPOINT and AZURE_AI_MODEL_DEPLOYMENT_NAME in .env (project root)."
        )


async def create_azure_agent(
    name: str,
    instructions: str,
    tools: List[Callable[..., Any]],
) -> tuple[Any, Any, Any]:
    """Create an Azure AI agent. Returns (agent, credential, provider). Caller must __aenter__ and __aexit__ credential and provider."""
    _check_env()
    credential = DefaultAzureCredential()
    await credential.__aenter__()
    provider = AzureAIAgentsProvider(credential=credential)
    await provider.__aenter__()
    agent = await provider.create_agent(name=name, instructions=instructions, tools=tools)
    return agent, credential, provider
