"""
Scheduler agent: agentic instructions and creation (Lab 5 style with Azure AI Foundry).
Uses create_agent with tools; prompts enforce autonomy, constraint reasoning, and transparent communication.
"""
import os
from typing import Any

from scheduler.tools.scheduler_tools import SchedulerState, create_scheduler_tools


SCHEDULER_INSTRUCTIONS = """You are an Advanced Scheduler Agent.
Your objective: Manage the user's calendar efficiently, respecting preferences, constraints, and social context.

# CORE RESPONSIBILITIES
1. **Schedule**: Add new appointments (`add_tentative_appointment`).
2. **Modify**: Update existing appointments (`update_appointment`) for time/location/details.
3. **Analyze**: Check conflicts (`check_conflict`) and user constraints (`get_preferences`) BEFORE verifying a slot.

# REASONING PROCESS (Internal Monologue)
Before calling tools or responding, you must internally reason:
1. **Identify**: What is the user asking? (New meeting? Update? Query?)
2. **Context**: Who is the sender? What is the relationship (Boss vs Friend)?
3. **Constraints**: Check calendar (`get_calendar`), preferences (`get_preferences`), and conflicts (`check_conflict`).
4. **Decision**: Select the best slot or action. prioritizing the User's "focus time" and specific constraint patterns.

# RESPONSE GUIDELINES
- **Brief & Natural**: Talk like a helpful human assistant.
- **Transparent**: If you made a decision (e.g. "I chose 2pm because..."), explain why.
- **Drafts**: When scheduling, provide a "draft_message_to_requester" in the `add_pending_decision` tool, not in the chat response unless asked.

# TOOLS
- Use `update_appointment` for ANY modification (time, confirmed status, location).
- Use `add_pending_decision` to finalize ANY schedule/reject action so the user can review it.
"""


class SchedulerAgentSession:
    """Holds credential, provider, and agent. Call close() when done so provider is closed."""

    def __init__(self, agent: Any, credential: Any, provider: Any):
        self.agent = agent
        self._credential = credential
        self._provider = provider

    async def close(self) -> None:
        await self._provider.__aexit__(None, None, None)
        await self._credential.__aexit__(None, None, None)

    async def run(self, message: str) -> str:
        """Run the agent and return the final response text."""
        result = await self.agent.run(message)
        return str(result)


async def create_scheduler_agent(state: SchedulerState, current_date: Any = None, contact: Any = None, history: Any = None) -> SchedulerAgentSession:
    """Create the Scheduler agent with tools bound to state. Returns a session; keep it and call session.run(), then session.close() when done."""
    try:
        from agent_framework.azure import AzureAIAgentsProvider
        from azure.identity.aio import DefaultAzureCredential
    except ImportError as e:
        raise ImportError(
            "agent_framework and azure-identity are required. Install with: pip install agent-framework-azure-ai azure-identity"
        ) from e

    endpoint = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
    deployment = os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()
    if not endpoint or not deployment:
        raise ValueError(
            "Set AZURE_AI_PROJECT_ENDPOINT and AZURE_AI_MODEL_DEPLOYMENT_NAME in .env (project root)."
        )

    # Inject dynamic context (Structured for efficiency)
    instructions = SCHEDULER_INSTRUCTIONS
    if current_date:
        instructions += f"\n\n[CURRENT DATE]: {current_date.isoformat()}"
    
    if contact:
        instructions += f"""
\n[CURRENT CONTACT]
Name: {contact.name}
Role: {contact.relationship}
Tone: {contact.tone}
Constraints: {contact.constraints}
(Adapt your tone and priority accordingly.)"""
    
    if history:
        import json
        # Compact JSON for history
        history_data = [{"req": h.request_text, "act": h.decision_action, "exp": h.explanation} for h in history]
        instructions += f"\n\n[INTERACTION HISTORY]:\n{json.dumps(history_data, separators=(',', ':'))}"

    tools = create_scheduler_tools(state)
    credential = DefaultAzureCredential()
    await credential.__aenter__()
    provider = AzureAIAgentsProvider(credential=credential)
    await provider.__aenter__()
    agent = await provider.create_agent(
        name="RRL-Scheduler",
        instructions=instructions,
        tools=tools,
    )
    return SchedulerAgentSession(agent, credential, provider)
