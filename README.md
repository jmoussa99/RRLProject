# RRL-Scheduler: Agentic Calendar Assistant

Production-style project based on the **KRR Project Proposal** (annotated PDF in this folder). Implements an **autonomous agentic scheduling system** with a **simulated environment**, **multi-step reasoning**, and a **test interface**.

## What This Implements (from the PDF)

- **5 stages**: (1) Preference libraries, appointments, blackouts (2) Parse requests, conflicts, priorities (3) Scheduling decisions with grace period (4) Context-aware communication (5) Learning from feedback
- **Knowledge**: Tabular (Pandas-style) appointments/preferences/blackouts; optional graph/temporal reasoning
- **Reasoning**: Constraint satisfaction, priority resolution, spatial clustering, temporal patterns, transparent NL explanations
- **3 agentic decisions**: Scheduling autonomy & risk, constraint resolution & optimization, context-aware communication

## Assumptions / Clarifications

- **Simulated environment**: No real Google/Microsoft Calendar or email. Calendar, incoming requests, and "sent" messages are in-memory (or SQLite) so you can run and test without API keys.
- **LLM**: Uses **Azure AI Foundry** (same as Lab 5/6): `AZURE_AI_PROJECT_ENDPOINT` and `AZURE_AI_MODEL_DEPLOYMENT_NAME` in project root `.env`. No separate OpenAI API key required if using Azure credential.
- **UI**: Gradio for a single-page test interface (request input, calendar view, pending decisions with approve/reject, explanations). Can be swapped to Flask+React later.
- **Agents**: One main **Scheduler** agent with tools (get_calendar, get_preferences, propose_slot, add_tentative, etc.) and agentic prompts; optional Parser/Communicator as tools or separate agents if you prefer.

If you prefer Flask+React, different env vars, or a different agent topology (e.g. strict Parser → Scheduler → Communicator pipeline), say what you want and we can adjust.

## Environment (same as Lab 5 / Lab 6)

From **project root** `.env`:

```bash
# Azure AI Foundry (required for agents)
AZURE_AI_PROJECT_ENDPOINT=https://your-project.services.ai.azure.com
AZURE_AI_MODEL_DEPLOYMENT_NAME=gpt-4o
```

Optional for future real integrations (not needed for simulated run):

```bash
# AZURE_OPENAI_ENDPOINT=...   # if using Azure OpenAI directly (Lab 6 style)
# AZURE_AI_API_KEY=...        # if using API key auth
```

## Run

```bash
# From repo root (with venv activated)
cd RRLProject
python -m scheduler.app
```

Then open the Gradio URL (e.g. http://127.0.0.1:7860). Use the interface to:

1. **New request** – Type or paste a scheduling request (e.g. "Can we meet Tuesday 2pm for 1 hour?").
2. **Pending** – See tentative decisions; **Approve** or **Reject** (grace period).
3. **Calendar** – View current appointments.
4. **Why?** – See the agent’s reasoning for a decision.

## Project Layout

```
RRLProject/
├── annotated-KRR Project Proposal.pdf   # Spec
├── README.md                            # This file
└── scheduler/
    ├── __init__.py
    ├── config.py                        # Load .env (Lab 5/6 style)
    ├── env/                             # Simulated environment
    │   ├── __init__.py
    │   ├── calendar_store.py            # Appointments, conflicts
    │   ├── preferences.py              # User prefs, blackouts
    │   └── requests.py                  # Incoming scheduling requests
    ├── knowledge/                       # Representation (tabular + optional graph)
    │   ├── __init__.py
    │   └── tables.py                    # Appointments, prefs, blackouts as tables
    ├── reasoning/                       # Constraint & optimization helpers
    │   ├── __init__.py
    │   ├── constraints.py              # Conflict check, buffers, blackouts
    │   └── explanations.py             # Why-did-you-schedule-this
    ├── tools/                           # Tools the Scheduler agent uses
    │   ├── __init__.py
    │   └── scheduler_tools.py           # get_calendar, propose_slot, add_tentative, etc.
    ├── agents/                          # Agentic prompts and wiring
    │   ├── __init__.py
    │   └── scheduler_agent.py           # Create agent with tools + instructions
    └── app.py                           # Gradio UI + run loop
```

## Agentic Prompts

The Scheduler agent is instructed to:

- **Act autonomously** within confidence: propose slots without asking when constraints are clear; ask or shorten grace period when uncertain.
- **Reason over constraints**: no conflicts, respect blackouts and buffers, prefer clustering and user preferences.
- **Communicate contextually**: draft messages to requesters (tone, detail, justification) and produce user-facing explanations for "Why did you schedule this then?"

All prompts are in `scheduler/agents/scheduler_agent.py` and can be tuned for more autonomy or more confirmation.
