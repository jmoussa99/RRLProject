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
- **Agents**: **3 dedicated agents** in a token-optimized pipeline: **Parser** (extracts intent/entities, JSON only), **Scheduler** (constraint reasoning + tools), **Communicator** (user reply + draft to requester). Orchestrator runs Parser → Scheduler → Communicator with compact handoffs; falls back to single Scheduler agent if parsing fails.

If you prefer Flask+React, different env vars, or a different agent topology (e.g. strict Parser → Scheduler → Communicator pipeline), say what you want and we can adjust.

## API keys / Environment

Put these in a **`.env`** file at the **repo root** (parent of `RRLProject/`). The app loads them via `dotenv`.

**Required for the agents (Azure OpenAI / Azure AI Foundry):**

```bash
# Primary (Azure OpenAI-style)
AZURE_OPENAI_ENDPOINT=https://your-resource.openai.azure.com/
AZURE_OPENAI_API_KEY=your-api-key
AZURE_OPENAI_CHAT_DEPLOYMENT_NAME=your-deployment-name   # e.g. gpt-4o

# Optional: API version (defaults to 2025-01-01-preview)
# AZURE_OPENAI_API_VERSION=2025-01-01-preview
```

**Legacy aliases** (if you use Lab 5/6 style names, these are used as fallbacks):

```bash
AZURE_AI_PROJECT_ENDPOINT=...
AZURE_AI_MODEL_DEPLOYMENT_NAME=...
```

At startup, the UI checks for `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, and `AZURE_OPENAI_CHAT_DEPLOYMENT_NAME` (or the legacy vars). If any are missing, it will warn and skip the agent ping.

**Optional – email / meeting invites:** To send real meeting-invite emails, add SMTP settings to `.env`:

```bash
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-email@gmail.com
SMTP_PASSWORD=your-app-password
FROM_EMAIL=your-email@gmail.com
```

Contacts have an optional `email` field (see `scheduler/data/contacts.json`). The agent uses it when you say e.g. "Ask Alice if she's free for a meeting tomorrow" – it finds a slot, confirms with you, then sends an invite email via `send_meeting_invite`. Without SMTP configured, the agent still composes the invite and reports that email is not configured.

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
    │   ├── _azure_factory.py            # Shared Azure agent creation (token-efficient)
    │   ├── parser_agent.py              # Parser: message → JSON (intent, entities)
    │   ├── scheduler_agent.py           # Scheduler: tools + pipeline/standalone modes
    │   └── communicator_agent.py        # Communicator: decision + contact → reply + draft
    ├── orchestrator.py                  # Parser → Scheduler → Communicator pipeline
    └── app.py                           # Gradio UI + run loop
```

## Agent Pipeline (3 dedicated agents)

1. **Parser** – Consumes the raw user message and contact context only. Outputs a single JSON object (intent, duration_minutes, proposed_times, title, location). No calendar or history; minimizes tokens.
2. **Scheduler** – Receives the parsed JSON, request_id, compact contact, and short history. Uses calendar/preference/conflict tools and records a pending decision. In pipeline mode it does not use contact/memory tools (orchestrator injects that context).
3. **Communicator** – Receives the pending decision and contact. Produces `chat_reply` (for the user) and `draft_message_to_requester`; the draft is written back to the pending decision.

The **orchestrator** (`scheduler/orchestrator.py`) runs this flow and falls back to the single Scheduler agent if parsing fails, so behavior is preserved.

## Agentic Prompts

The Scheduler agent is instructed to:

- **Act autonomously** within confidence: propose slots without asking when constraints are clear; ask or shorten grace period when uncertain.
- **Reason over constraints**: no conflicts, respect blackouts and buffers, prefer clustering and user preferences.
- **Communicate contextually**: draft messages to requesters (tone, detail, justification) and produce user-facing explanations for "Why did you schedule this then?"

All prompts are in `scheduler/agents/scheduler_agent.py` and can be tuned for more autonomy or more confirmation.
