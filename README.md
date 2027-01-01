# DAYWELL

**A clearer view of everything in your day.**

DAYWELL is a self-hosted personal AI operating system. It brings mail, calendar, tasks, memory and documents into one workspace, suggests what needs attention, and acts only when you approve. It is built on [LifeOS](docs/specs/product/platform-overview.md); configuration keys and scripts keep the `LIFEOS_` prefix.

<img src="docs/images/daywell/overview.png" width="800" alt="Overview with the daily briefing">

**Contents:** [Why](#why) · [Features](#features) · [Screenshots](#screenshots) · [Workflows](#workflows) · [Quick start](#quick-start) · [Connect accounts](#connect-accounts) · [Architecture](#architecture) · [Limitations](#limitations) · [Contributing](#contributing)

## Why

Deadlines, replies and meeting context are spread across a mailbox, a calendar, notes and task lists. Finding them takes searching, and commitments get dropped between tools.

## Features

| Area | What it does |
|------|--------------|
| **Overview** | Daily briefing: priorities, meetings, conflicts, important and unanswered mail, deadlines, attachments, weekly review |
| **Unified Inbox** | Search by keyword, sender, date and category; urgent, unanswered and deadline filters; full conversations |
| **Calendar** | Day, week and month views, conflict detection, free time |
| **Meeting preparation** | Related mail, documents and memories, with retrieved facts kept apart from inferences and suggested questions |
| **Knowledge Hub** | Routes a question to email, calendar, task, document and memory specialists and shows every source |
| **Personal Memory** | Saved facts you can edit, expire or delete |
| **Action Center** | Task, reply draft, email send, calendar block and memory actions, each needing approval, with an audit trail |
| **Integrations** | Gmail and Google Calendar, Outlook mail and calendar, text, Markdown and CSV upload |
| **Security** | Optional password (`LIFEOS_ACCESS_PASSWORD`); mail and document text is treated as untrusted |

Without a connected mail account the workspace shows clearly labelled demonstration data.

## Screenshots

All screenshots use invented demonstration data.

| Unified Inbox | Action Center |
|---|---|
| <img src="docs/images/daywell/inbox.png" width="400" alt="Inbox with categories, deadlines and a suspicious-message flag"> | <img src="docs/images/daywell/actions.png" width="400" alt="Suggestions awaiting approval"> |
| **Calendar** | **Meeting preparation** |
| <img src="docs/images/daywell/calendar.png" width="400" alt="Month calendar"> | <img src="docs/images/daywell/meeting-prep.png" width="400" alt="Meeting preparation dialog"> |
| **Knowledge Hub** | **Personal Memory** |
| <img src="docs/images/daywell/knowledge.png" width="400" alt="An answer with its retrieved sources"> | <img src="docs/images/daywell/memory.png" width="400" alt="Saved memories with expiry and delete"> |
| **Integrations** | **Dark theme** |
| <img src="docs/images/daywell/integrations.png" width="400" alt="Connection status of each integration"> | <img src="docs/images/daywell/overview-dark.png" width="400" alt="Overview in the dark theme"> |

<details>
<summary>Phone layout</summary>

<img src="docs/images/daywell/mobile.png" width="300" alt="Overview on a narrow screen">

</details>

## Workflows

### A day with DAYWELL

```mermaid
flowchart LR
    A[Open the Overview] --> B[Read priorities and conflicts]
    B --> C[Prepare for a meeting]
    B --> D[Ask the Knowledge Hub]
    B --> E[Review the Action Center]
    E --> F[Approve, dismiss or snooze]
```

### Nothing happens without approval

```mermaid
stateDiagram-v2
    [*] --> Pending: suggested
    Pending --> Snoozed: snooze
    Snoozed --> Pending: time passes
    Pending --> Rejected: dismiss
    Pending --> Executing: approve
    Executing --> Succeeded: the service confirms
    Executing --> Failed: error
    Failed --> Executing: retry
```

Sending mail takes two approvals: one saves the draft, a second sends it.

### How a question is answered

```mermaid
sequenceDiagram
    participant You
    participant Coordinator
    participant Specialists
    participant Model as Language model
    You->>Coordinator: Ask a question
    Coordinator->>Specialists: Only the ones the question needs
    Specialists-->>Coordinator: Items with their sources
    opt AI summary switched on
        Coordinator->>Model: Items marked as untrusted data, no tools
        Model-->>Coordinator: Summary
    end
    Coordinator-->>You: Answer, sources and suggestions
```

## Quick start

You need Linux or macOS and Python 3.11 or newer.

```bash
git clone https://github.com/ayushkumar9122006/DAYWELL.git
```

```bash
cd DAYWELL
```

```bash
python3 -m venv ~/.venvs/lifeos
```

```bash
~/.venvs/lifeos/bin/pip install -r requirements.txt
```

```bash
cp .env.example .env
```

In `.env`, set `LIFEOS_VAULT_PATH` to a folder for your notes. Chat and AI summaries also need a language model, such as `ANTHROPIC_API_KEY`; see [LLM options](docs/specs/product/platform-overview.md#llm-options).

```bash
./scripts/chromadb.sh start
```

```bash
./scripts/server.sh start
```

Open `http://localhost:8000/`. Full walkthrough: [Installation Guide](docs/guides/installation.md).

## Connect accounts

**Google:** save your OAuth client file as `config/credentials-personal.json`, then run:

```bash
~/.venvs/lifeos/bin/python scripts/authenticate_google.py --personal
```

**Outlook:** register an app in Microsoft Entra with public client flows enabled, set `LIFEOS_MS_CLIENT_ID`, restart, then choose Connect under Integrations.

**Password:** set `LIFEOS_ACCESS_PASSWORD` if other devices can reach the server.

## Architecture

```mermaid
flowchart LR
    UI[Workspace at /] --> API["/api/daywell"]
    API --> Brief[Briefing and notices]
    API --> Coord[Coordinator]
    API --> Queue[Approval queue]
    Coord --> Agents[Email · Calendar · Task · Document · Memory]
    Brief --> Sources[Sources: live or demo]
    Agents --> Sources
    Sources --> Mail[Gmail · Google Calendar · Outlook]
    Sources --> Search[Hybrid search over the vault]
    Queue -- after approval --> Writes[Mail · Calendar · Tasks · Memory]
```

Built with FastAPI, vanilla JavaScript (no build step), SQLite and ChromaDB. Details: [DAYWELL spec](docs/specs/technical/daywell.md) · [Platform overview](docs/specs/product/platform-overview.md).

## Limitations

- Gmail, Google Calendar and Outlook are tested against stand-ins, not real accounts.
- Email and deadline analysis is English keyword heuristics.
- No PDF or Word upload.
- Browser notifications arrive only while the page is open.
- Sign-in is off until `LIFEOS_ACCESS_PASSWORD` is set, and protects the password only over HTTPS or a private network.

## Roadmap

Model-assisted classification, PDF and Word upload, and notifications while the page is closed.

## Documentation

### Getting started
- [Installation](docs/guides/installation.md) · [Configuration](docs/guides/configuration.md) · [First Run](docs/guides/first-run.md)
- [Google OAuth](docs/guides/google-oauth.md) · [Telegram](docs/guides/telegram-setup.md) · [Voice](docs/guides/voice-setup.md) · [Slack](docs/guides/slack-integration.md)
- [Personas](docs/guides/personas.md) · [Scheduler](docs/guides/scheduler.md) · [Apple Health](docs/guides/apple-health.md)
- [Agent Worker Setup](docs/guides/agent-worker-setup.md) · [Doctor Bot](docs/guides/doctor-bot.md) · [Human Queue](docs/guides/human-queue.md) · [Operations](docs/guides/operations.md) · [Troubleshooting](docs/guides/troubleshooting.md)
- [Journal Ring Ingest](docs/guides/journal-ring-ingest.md) · [Pebble Capture](docs/guides/pebble-capture.md)

### Product specs
- [Chat UI](docs/specs/product/chat-ui.md) · [CRM UI](docs/specs/product/crm-ui.md) · [CRM Analytics](docs/specs/product/crm-analytics.md)
- [Agent Worker](docs/specs/product/agent-worker.md) · [Agent Viz (`/agents`)](docs/specs/product/agent-viz.md) · [Claude Code / Codex](docs/specs/product/claude-code-orchestration.md)
- [MCP Tools](docs/specs/product/mcp-tools.md) · [Task Management](docs/specs/product/task-management.md) · [Data Model](docs/specs/product/data-model.md) · [Entity Resolution](docs/specs/product/entity-resolution.md) · [Journal Analytics](docs/specs/product/journal-analytics.md) · [API Reference](docs/specs/product/api-reference.md)

### Technical specs
- [Architecture](docs/specs/technical/architecture.md) · [Client Surfaces](docs/specs/technical/client-surfaces.md) · [Data & Sync](docs/specs/technical/data-and-sync.md)
- [Search & Indexing](docs/specs/technical/search-indexing.md) · [Agent Worker (Technical)](docs/specs/technical/agent-worker.md) · [Security & Privacy](docs/specs/technical/security-privacy.md)

### Architecture decisions
- [ADR Index](docs/adr/) — why Python/FastAPI, ChromaDB, hybrid search, local-first, and more

---

## Contributing

Bug reports, ideas and pull requests are welcome.

1. Fork the repository and create a branch such as `fix/empty-search`.
2. Make a focused change, with a test.
3. Run the tests:
   ```bash
   ./scripts/test.sh
   ```
4. Open a pull request that says what changed and why. Add a screenshot for interface changes, using demonstration data only.

Never commit keys, tokens or personal data. Report security problems privately, as [SECURITY.md](SECURITY.md) describes. Full guide: [CONTRIBUTING.md](CONTRIBUTING.md).

## License

GNU General Public License v3.0, see [LICENSE](LICENSE). Third-party material is recorded in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
