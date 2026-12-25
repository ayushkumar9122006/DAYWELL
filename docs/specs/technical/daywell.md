# DAYWELL Workspace

DAYWELL is the workspace served at `/`: one view over mail, calendar, tasks,
memory and documents, with suggestions that wait for approval. It is a layer on
the existing services and has no separate sync, index or agent framework. The
page launcher is at `/home`.

## Components

| Path | Role |
|------|------|
| `web/daywell.html`, `web/daywell/` | Vanilla JS single page: ten sections, light and dark themes |
| `api/routes/daywell.py` | `/api/daywell/*` |
| `api/services/daywell/sources.py` | Gmail, Calendar and hybrid search access; live or demo |
| `api/services/daywell/intelligence.py` | Categories, urgency, deadlines, requests, conflicts, free time |
| `api/services/daywell/briefing.py` | Daily briefing, weekly review, suggestions |
| `api/services/daywell/coordinator.py` | Routes a request to specialists and merges results |
| `api/services/daywell/actions.py` | Approval queue, audit trail, run records |
| `api/services/daywell/prep.py` | Meeting preparation |
| `api/services/daywell/outlook.py` | Outlook mail and calendar (Microsoft Graph, device-code sign-in) |
| `api/services/daywell/uploads.py` | Text documents added to the vault |
| `api/services/daywell/safety.py` | HTML to text, instruction-like text flag, prompt fencing |

Tasks and memories use the existing `/api/tasks` and `/api/memories` routes.

## Data

Mail and events are fetched on request and not stored. `daywell.db`, next to the
other LifeOS stores, holds three tables:

| Table | Content | Constraints |
|-------|---------|-------------|
| `actions` | Kind, parameters, source reference, status | unique `dedupe_key`; index on `status, created_at` |
| `audit` | One row per state change of an action | append only |
| `runs` | Coordinator request, per-agent trace, duration, tokens | |

Action parameters can include a drafted message, so `daywell.db` is private data.

## Modes

| Mode | When | Behaviour |
|------|------|-----------|
| `live` | A Google account has a usable token | Real mail and events |
| `demo` | No account (default) | Synthetic `example.com` data, labelled; approvals end `simulated` |
| `disconnected` | No account and `LIFEOS_DAYWELL_DEMO=off` | Empty views |

## Approval

Action kinds are `create_task`, `create_draft`, `send_draft`, `create_event`,
`remember` and `notice` (a conflict, overdue task or quiet conversation to
acknowledge). Statuses are `pending`, `snoozed`, `executing`, `succeeded`,
`failed`, `rejected` and `simulated`.

- `approve` claims the row with one conditional update, so it executes at most once.
- `succeeded` is written only after the service returns a result.
- Saving a draft queues a separate `send_draft` action whose content cannot be edited.
- A dismissed suggestion is not proposed again.
- Connected apps are refused, and no MCP tool reaches these routes.

An action left `executing` by a crash stays there and is not retried, because the
external operation may have happened.

## Agents

The coordinator picks among `email`, `calendar`, `tasks`, `documents` and
`memory` by the words in the request, runs them in parallel with a shared
timeout, and records each result. Retrieval is deterministic. A language model
runs only when the user turns on the summary; it receives fenced excerpts and no
tools. Long-running autonomous work stays with the
[agent worker](agent-worker.md).

## Sign-in

`api/services/access_control.py` covers the whole API when
`LIFEOS_ACCESS_PASSWORD` is set. Direct loopback programs, `/health` and the
routes with their own bearer token are exempt. Ten wrong passwords from one
address within five minutes are answered with 429. Callers behind one local
proxy share that limit.

## Meeting preparation and memory

`prep.py` returns retrieved facts, an inferred purpose and suggested questions
as separate fields. A memory may carry an end date; past it, it is neither listed
nor recalled. The workspace refuses a memory that repeats a live one.

## Outlook, uploads and notifications

Outlook joins the live sources when connected; its token is a `0600` file beside
`daywell.db`. Approved drafts, sends and events for Outlook items go to Outlook.
Uploads are `.md`, `.txt` or `.csv` text up to 2 MB, saved without overwriting
under `DAYWELL Uploads` in the vault. Browser notifications work only while the
workspace is open.

## Limits

- Analysis is English keyword heuristics and can miss or misread.
- Mailing-list mail is Promotions unless it concerns the reader's application or a
  dated career session. Mass mail worded that way is shown too.
- Unanswered detection looks only at fetched messages in the date window.
- Outlook is tested against a stand-in for Microsoft Graph, not a real account.
- Without `LIFEOS_ACCESS_PASSWORD`, access control is the network boundary.

## Related Documents

- [Security and privacy](security-privacy.md)
- [Agent worker](agent-worker.md)
- [API reference](../product/api-reference.md)
