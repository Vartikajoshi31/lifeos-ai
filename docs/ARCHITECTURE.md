# LifeOS AI — System Architecture

Status: **proposed** (design only; no implementation yet)
Scope: end-to-end architecture for an autonomous personal operations agent that turns a
high-level user goal ("Organize my interview") into a verified sequence of real-world actions.

This document is the contract that later implementation phases must satisfy. Where a decision is
still open, it is marked **OPEN**. Nothing in this document assumes fake integrations, canned model
output, or invented metrics: every integration listed is a real third-party API that must be
configured with real credentials before the corresponding tool is enabled.

---

## 1. System overview

### 1.1 Product model

A user states a **goal** in natural language. LifeOS produces a **plan** (a DAG of steps), executes
steps by calling **tools** (real external APIs), pauses for **human approval** before any risky or
irreversible action, **verifies** each result, **recovers** from failures, writes durable
**memory**, and streams progress to the UI in real time.

The core invariant: **the agent is a state machine persisted in Postgres, not a chat loop in
memory.** Any worker can pick up any run at any time; a crash loses at most one step attempt.

### 1.2 Component map

```
┌────────────────────────────────────────────────────────────────────────┐
│  Client (Next.js App Router, React Server Components + client islands) │
│   Goal composer · Run timeline · Approval inbox · Memory browser       │
└───────────────┬──────────────────────────────┬─────────────────────────┘
                │ HTTPS (REST + SSE)           │ WebSocket (bi-directional)
┌───────────────▼──────────────────────────────▼─────────────────────────┐
│  API Gateway — FastAPI (ASGI)                                           │
│   AuthN/AuthZ · request validation · rate limit · SSE/WS fan-out        │
└───────┬───────────────┬───────────────┬────────────────┬────────────────┘
        │               │               │                │
┌───────▼──────┐ ┌──────▼───────┐ ┌─────▼───────┐ ┌──────▼────────┐
│ Orchestrator │ │ Tool Runtime │ │ Memory /RAG │ │ Approval Svc  │
│ (state mach.)│ │ (registry +  │ │ (pgvector + │ │ (HITL gates,  │
│              │ │  sandboxed   │ │  summarizer)│ │  notify, TTL) │
│              │ │  executors)  │ │             │ │               │
└───────┬──────┘ └──────┬───────┘ └─────┬───────┘ └──────┬────────┘
        │               │               │                │
┌───────▼───────────────▼───────────────▼────────────────▼────────────────┐
│ Durable substrate                                                        │
│  Postgres 16 (+ pgvector)  ·  Redis (queue, locks, pub/sub)              │
│  Object storage S3-compatible (artifacts)  ·  Temporal-style worker pool │
└──────────────────────────────────────────────────────────────────────────┘
        │
┌───────▼──────────────────────────────────────────────────────────────────┐
│ External providers (real, credentialed): LLM (OpenAI/Anthropic/Bedrock), │
│ Google Calendar, Gmail, Notion, Slack, GitHub, generic HTTP, web search  │
└──────────────────────────────────────────────────────────────────────────┘
```

### 1.3 Design principles

1. **Durable-first.** Every transition is a row. The LLM never holds state that isn't persisted.
2. **Tools are typed contracts,** not prompt text. The model selects from a JSON-Schema registry.
3. **Risk is a first-class property** of a tool call, computed before execution, not after.
4. **Verification is mandatory.** A step is not "done" because the tool returned 200; it is done
   when an explicit verifier says the world changed as intended.
5. **Every LLM call is recorded** (prompt hash, model, tokens, latency, cost) for replayable evals.
6. **No side effect without an idempotency key.**

---

## 2. Frontend architecture

### 2.1 Stack

| Concern | Choice | Rationale |
|---|---|---|
| Framework | Next.js 15 (App Router), React 19, TypeScript strict | RSC for fast first paint of run history; client islands for live streams |
| Styling | Tailwind CSS + shadcn/ui (Radix primitives) | Accessible components; no bespoke design system cost |
| Server state | TanStack Query | Cache + optimistic updates + retry semantics |
| Client state | Zustand (small stores: run stream buffer, approval drawer) | Avoids Redux boilerplate |
| Realtime | Native `WebSocket` with reconnect/backoff; SSE fallback | See §13 |
| Forms/validation | react-hook-form + Zod, schemas generated from the OpenAPI spec | Single source of truth with backend |
| Tables/timeline | TanStack Virtual for long event logs | Runs can emit thousands of events |
| Testing | Vitest + React Testing Library; Playwright for E2E; MSW for API mocks | |

### 2.2 Surfaces

- **Goal composer** — free-text goal, optional deadline, constraints, autonomy level
  (`assisted | supervised | autonomous`), and a **dry-run** toggle.
- **Plan review** — DAG rendered as a dependency graph; user can edit/remove/reorder steps before
  execution when autonomy is `assisted`.
- **Run timeline** — the primary screen. Append-only event stream grouped by step; each step shows
  state, tool call, redacted arguments, verification result, retries, and cost.
- **Approval inbox** — queue of pending approvals with a rendered **diff of intended effect**
  (e.g. "send this email to these 3 recipients", full body shown), Approve / Approve-with-edits /
  Reject + reason, and a visible expiry countdown.
- **Memory browser** — search over episodic/semantic memory, provenance for each fact, and delete
  (right to be forgotten).
- **Integrations** — OAuth connect/disconnect per provider, granted scopes, revoke.
- **Eval dashboard** — results of offline suites per commit (read-only view of real recorded runs).

### 2.3 Client patterns

- The run timeline is an **event-sourced reducer**: the WS delivers `RunEvent`s with a monotonic
  `seq`. On reconnect, the client sends `last_seq` and the server replays the gap from
  `run_events`. Out-of-order/duplicate events are dropped by `seq`.
- Optimistic UI is used only for user-initiated mutations (approve/reject/cancel), never for agent
  progress.
- Secrets and raw tool credentials are never sent to the client; argument previews are redacted
  server-side.

---

## 3. Backend architecture

### 3.1 Stack

| Concern | Choice |
|---|---|
| Language/runtime | Python 3.12 |
| API | FastAPI + Pydantic v2, served by Uvicorn behind an ASGI proxy |
| ORM/migrations | SQLAlchemy 2.0 (async) + Alembic |
| DB | Postgres 16 with `pgvector`, `pg_trgm`, `uuid-ossp` |
| Queue/locks/pubsub | Redis 7 (Streams for work queue, `SETNX` leases, pub/sub for WS fan-out) |
| Workers | Custom durable worker loop over Postgres+Redis (see §5.4). **OPEN:** Temporal is a viable swap if we outgrow it |
| Object storage | S3-compatible (artifacts, large tool payloads, eval traces) |
| LLM access | Provider-abstracted client (`llm/` package) with per-model adapters, streaming, retries, and cost accounting |
| Observability | OpenTelemetry traces → Grafana Tempo/Jaeger; structured JSON logs; Prometheus metrics |
| Lint/type | ruff, black, mypy strict |
| Testing | pytest, pytest-asyncio, testcontainers (real Postgres/Redis in tests) |

Python is chosen over Node for the backend because the agent, eval, and retrieval ecosystems
(tokenizers, embeddings, evaluation tooling) are first-class there; the frontend stays TypeScript.

### 3.2 Process topology

- `api` — stateless HTTP/WS; no agent work happens here.
- `orchestrator-worker` — pulls runnable steps, drives the state machine, calls the LLM.
- `tool-worker` — executes tool calls; separate pool so a slow external API can't starve planning.
  Egress from this pool is the only place outbound calls to user integrations are allowed.
- `scheduler` — cron-like: timeouts, approval expiry, retry backoff wake-ups, monitors (§10).
- `eval-runner` — offline, runs suites against recorded fixtures/sandboxes; never touches prod data.

All processes share the same domain package; only their entrypoint differs.

---

## 4. Agent orchestration architecture

### 4.1 The loop

```
goal ──► [Interpreter] ──► [Retriever] ──► [Planner] ──► plan DAG
                                                          │
                                    ┌─────────────────────▼──────────────────┐
                                    │  step scheduler (topological, parallel)│
                                    └─────────────────────┬──────────────────┘
                                                          │ per ready step
      ┌───────────────────────────────────────────────────▼───────────────────┐
      │ [Tool Selector] → [Risk Classifier] → (approval gate?) → [Executor]    │
      │       → [Verifier] → (ok? commit : [Recovery]) → [Memory Writer]       │
      └───────────────────────────────────────────────────┬───────────────────┘
                                                          │
                                            [Replanner] ◄─┘ (on unrecoverable step)
```

### 4.2 Roles (each is a separate prompt + schema-constrained output, not a "persona")

| Role | Input | Output (validated JSON) | Model tier |
|---|---|---|---|
| **Interpreter** | raw goal, user profile | normalized objective, success criteria, entities, deadline, ambiguity questions | small |
| **Retriever** | objective, entities | ranked context bundle (§10) | n/a (retrieval + rerank) |
| **Planner** | objective, context, tool catalog summary | step DAG: `{id, intent, depends_on, candidate_tools, success_criteria, est_risk}` | large |
| **Tool Selector** | step intent, filtered tool subset | `{tool_id, arguments}` conforming to the tool's JSON Schema | medium |
| **Verifier** | step, tool result, success criteria | `{verified: bool, evidence, reason}` — prefers a deterministic check, LLM only as fallback | small/medium |
| **Recovery** | failure record, attempt history | one of `retry | retry_with_args | alternate_tool | ask_user | replan | abort` | medium |
| **Replanner** | current plan, completed steps, failure | patch to the DAG (add/remove/rewrite remaining steps) | large |
| **Summarizer** | run transcript | episodic memory record + candidate semantic facts | small |

Model tiers are configuration (`MODEL_TIER_SMALL/MEDIUM/LARGE`), not hard-coded model names, so
routing and cost policy can change without code changes.

### 4.3 Context assembly

Each role gets a deterministically assembled context envelope, budgeted by tokens:

```
[system role contract] [user profile & preferences] [goal + success criteria]
[retrieved memory: k semantic facts + m episodic summaries]
[plan state: completed steps w/ compressed results, current step]
[tool schemas for the candidate subset only]
```

Tool schemas are the largest cost driver, so the Planner sees only one-line tool summaries and the
Tool Selector sees full schemas for ≤8 candidate tools chosen by embedding similarity + capability
tags.

### 4.4 Concurrency and safety

- Steps with no unmet dependencies run in parallel, bounded by `max_parallel_steps` per run and a
  global per-provider concurrency cap.
- A run holds a **lease** (Redis key + `runs.lease_expires_at`); a worker must renew it to keep
  driving the run. Expired leases are reclaimed by the scheduler — this makes worker crashes safe.
- Every mutating tool call carries an **idempotency key** = `hash(step_id, attempt_kind, args)` so a
  redelivered message cannot double-send an email.
- Global budget guards per run: max steps, max wall-clock, max tokens, max USD. Exceeding any moves
  the run to `needs_attention`, never to silent truncation.

---

## 5. Agent state machine

### 5.1 Run states

```
        ┌───────────┐
        │  created  │
        └─────┬─────┘
              ▼
       ┌────────────┐   ambiguity   ┌──────────────────┐
       │interpreting├──────────────►│ awaiting_input   │
       └─────┬──────┘◄──────────────┴──────────────────┘
             ▼
       ┌───────────┐      ┌──────────────────┐
       │ planning  ├─────►│ awaiting_plan_ok │ (assisted mode only)
       └─────┬─────┘      └────────┬─────────┘
             ▼◄────────────────────┘
       ┌───────────┐
       │ executing │◄──────────────┐
       └─┬───┬───┬─┘               │
         │   │   │                 │
         │   │   └──►┌──────────────────────┐
         │   │       │ awaiting_approval    │──reject──┐
         │   │       └──────────┬───────────┘          │
         │   │        approve   │                      │
         │   │                  └──────────────────────┤
         │   └──►┌───────────┐  unrecoverable          │
         │       │replanning ├─────────────────────────┤
         │       └─────┬─────┘                         │
         │             └───────────────────────────────┘
         ▼                                             ▼
   ┌───────────┐   ┌──────────┐   ┌──────────┐  ┌──────────────┐
   │ succeeded │   │ failed   │   │ cancelled│  │needs_attention│
   └───────────┘   └──────────┘   └──────────┘  └──────────────┘
```

Terminal: `succeeded`, `failed`, `cancelled`. `needs_attention` is a *paused* state (budget
exceeded, repeated failures, expired approval) that a human resumes or aborts.

### 5.2 Step states

```
pending → ready → selecting_tool → risk_check
   ├─ low/medium risk ────────────────────────► executing
   └─ high risk → awaiting_approval → (approved) → executing
                                    → (rejected|expired) → skipped | failed
executing → verifying → verified → completed
                     └─ unverified → recovering → (retry → ready) | (alternate → selecting_tool)
                                                | (escalate → run.needs_attention)
                                                | (give_up → failed)
```

Invariants enforced in the DB layer:
- Transitions are written by a single `advance_step(step_id, from_state, to_state, …)` function that
  uses `UPDATE … WHERE state = from_state` (optimistic concurrency). A losing writer retries.
- Every transition appends a `run_events` row in the same transaction as the state change —
  the timeline can never disagree with the state.
- No step reaches `completed` without a `verifications` row.

### 5.3 Retry policy

Per step: `max_attempts` (default 3), exponential backoff with jitter, and error classification:
`transient` (network/5xx/429 → retry), `argument` (4xx validation → retry_with_args, once),
`permission` (401/403 → escalate to user, re-auth link), `permanent` (→ recovery/replan).

### 5.4 Durability

The work queue is Postgres-backed (`SELECT … FOR UPDATE SKIP LOCKED` over a `step_queue` view) with
Redis Streams as a low-latency notification channel. Postgres is the source of truth, so a total
Redis loss degrades latency, not correctness.

---

## 6. Database schema

Postgres 16. All ids are `uuid v7` (time-ordered). All tables carry `created_at`, `updated_at`.
Multi-tenant isolation via `user_id` + **row-level security** policies.

```sql
-- identity ---------------------------------------------------------------
users(id, email UNIQUE, name, timezone, locale, status, created_at, ...)
user_settings(user_id PK→users, default_autonomy, budgets JSONB, notification_prefs JSONB)
oauth_identities(id, user_id, provider, provider_user_id, UNIQUE(provider, provider_user_id))
sessions(id, user_id, refresh_token_hash, user_agent, ip, expires_at, revoked_at)
api_keys(id, user_id, name, key_hash, scopes TEXT[], last_used_at, revoked_at)

-- integrations -----------------------------------------------------------
integrations(id, user_id, provider, status, scopes TEXT[], external_account, 
             access_token_enc BYTEA, refresh_token_enc BYTEA, expires_at,
             UNIQUE(user_id, provider, external_account))

-- goals & runs -----------------------------------------------------------
goals(id, user_id, title, raw_text, objective JSONB, success_criteria JSONB,
      deadline_at, status, priority, created_at)
runs(id, goal_id, user_id, state, autonomy, dry_run BOOL, plan_version INT,
     budget JSONB, spent JSONB, lease_owner, lease_expires_at,
     started_at, ended_at, failure_reason)
plans(id, run_id, version, graph JSONB, rationale, created_by_model, superseded_by)
steps(id, run_id, plan_id, key, intent, depends_on UUID[], state, attempt INT,
      max_attempts INT, selected_tool_id, arguments JSONB, arguments_redacted JSONB,
      result JSONB, result_ref TEXT, risk_level, idempotency_key UNIQUE,
      started_at, ended_at, error JSONB)
verifications(id, step_id, method, verified BOOL, evidence JSONB, reason, model, created_at)
run_events(id, run_id, seq BIGINT, step_id NULL, type, payload JSONB, created_at,
           UNIQUE(run_id, seq))         -- append-only; drives the UI stream

-- tools ------------------------------------------------------------------
tools(id, key UNIQUE, version, display_name, description, category,
      input_schema JSONB, output_schema JSONB, side_effect,   -- read|write|external_comm
      default_risk, required_scopes TEXT[], provider, enabled BOOL, embedding VECTOR(1536))
tool_invocations(id, step_id, tool_id, request JSONB, response JSONB, status_code,
                 latency_ms, cost_usd, idempotency_key, created_at)

-- human in the loop ------------------------------------------------------
approvals(id, run_id, step_id, user_id, state,  -- pending|approved|rejected|expired|auto_approved
          risk_level, reason, preview JSONB, requested_at, expires_at,
          decided_at, decided_by, decision_note, edited_arguments JSONB)
approval_policies(id, user_id NULL, tool_key NULL, category NULL, condition JSONB,
                  effect,        -- require_approval | auto_approve | deny
                  priority INT)  -- NULL user_id = system default policy

-- memory -----------------------------------------------------------------
memory_documents(id, user_id, source, source_ref, uri, title, mime, content_hash,
                 ingested_at, expires_at)
memory_chunks(id, document_id, user_id, ordinal, content, token_count,
              embedding VECTOR(1536), tsv TSVECTOR)
memory_facts(id, user_id, subject, predicate, object, confidence, provenance JSONB,
             valid_from, valid_to, superseded_by, embedding VECTOR(1536))
memory_episodes(id, user_id, run_id, summary, outcome, lessons JSONB, embedding VECTOR(1536))

-- llm accounting & evals --------------------------------------------------
llm_calls(id, run_id NULL, step_id NULL, role, provider, model, prompt_hash,
          prompt_tokens, completion_tokens, cost_usd, latency_ms, finish_reason,
          trace_ref, created_at)
eval_suites(id, key UNIQUE, description)
eval_cases(id, suite_id, name, input JSONB, fixtures JSONB, assertions JSONB)
eval_runs(id, suite_id, git_sha, model_config JSONB, started_at, ended_at, summary JSONB)
eval_results(id, eval_run_id, case_id, passed BOOL, score NUMERIC, detail JSONB, trace_ref)

-- ops --------------------------------------------------------------------
audit_log(id, user_id, actor,       -- user|agent|system
          action, resource_type, resource_id, before JSONB, after JSONB, ip, created_at)
outbox(id, aggregate_type, aggregate_id, event_type, payload JSONB, published_at)
```

Key indexes: `steps(run_id, state)`, `run_events(run_id, seq)`, `approvals(user_id, state)`,
HNSW indexes on every `embedding` column, GIN on `memory_chunks.tsv` and JSONB filter columns.

Notes:
- Large tool payloads are offloaded to object storage; `steps.result_ref` holds the key and
  `steps.result` holds a truncated preview.
- `outbox` implements transactional publishing to Redis (write event + row in one tx; a relay
  publishes) so the UI never misses an event after a crash.
- Retention: `run_events` and `tool_invocations` partitioned monthly; raw payloads TTL'd per policy.

---

## 7. Tool abstraction

### 7.1 Contract

Every tool implements one interface:

```python
class Tool(Protocol):
    key: str                     # "google_calendar.create_event"
    version: str                 # semver; changing input schema requires a bump
    description: str             # one line, used by the planner
    input_model: type[BaseModel] # → JSON Schema handed to the model
    output_model: type[BaseModel]
    side_effect: Literal["read", "write", "external_comm", "financial"]
    default_risk: Literal["low", "medium", "high"]
    required_scopes: list[str]   # integration scopes needed
    reversible: bool
    async def preview(ctx: ToolContext, args) -> Preview      # human-readable effect, no side effect
    async def execute(ctx: ToolContext, args) -> ToolResult   # idempotent w.r.t. ctx.idempotency_key
    async def verify(ctx: ToolContext, args, result) -> Verification | None   # deterministic check
    async def compensate(ctx: ToolContext, args, result) -> None | Compensation  # undo, if reversible
```

`preview` is what the approval UI renders — it is a **hard requirement** for any tool whose
`side_effect != "read"`. `verify` returning `None` means "no deterministic check available", which
downgrades verification to the LLM verifier and raises the step's risk.

### 7.2 Registry & selection

- Tools register at import time into a registry; a migration syncs the registry into the `tools`
  table (schemas, embeddings) so selection can be done in SQL + vector search.
- Selection: filter by user's connected integrations and granted scopes → capability-tag match →
  vector similarity to step intent → top-k (≤8) schemas into the Tool Selector prompt.
- Arguments are validated against the Pydantic model before execution; validation failure is an
  `argument` error class (retry once with the validation message appended).

### 7.3 Execution sandbox

All tool execution happens in the `tool-worker` pool with:
- per-tool timeout, per-provider rate limiter and circuit breaker (open on sustained 5xx),
- **egress allow-list** — only registered provider domains are reachable; the generic `http.request`
  tool is restricted to a user-configured allow-list and blocks private/link-local ranges (SSRF),
- credentials injected at call time from the encrypted `integrations` row, never placed in a prompt,
- full request/response recorded in `tool_invocations` with secret redaction.

### 7.4 Initial tool set (all real APIs; each ships only when credentials are configured)

`calendar.*` (Google Calendar), `email.*` (Gmail), `contacts.lookup`, `notes.*` (Notion),
`tasks.*` (internal task store), `web.search` + `web.fetch`, `files.*` (object storage),
`slack.post_message`, `http.request` (allow-listed), `user.ask` (pseudo-tool that suspends the run
for input), `time.schedule_followup`.

`dry_run` mode: the runtime executes `preview` for every mutating tool and records the would-be
effect instead of calling the provider. This is how the eval suite exercises write paths without
touching the real world.

---

## 8. Human-in-the-loop approval

### 8.1 Risk classification

Risk is computed **deterministically first**, LLM second:

```
risk = max(
  tool.default_risk,
  rules(side_effect, reversible, blast_radius),   # recipients count, money amount, data volume
  policy_overrides(user, tool, condition)
)
```

Rules (examples, all configurable): `external_comm` → at least `medium`; irreversible → `high`;
recipients > 3 → `high`; any `financial` → `high`; deleting data → `high`; low-confidence tool
selection (< threshold) → bump one level.

### 8.2 Gate

| Autonomy | low | medium | high |
|---|---|---|---|
| `assisted` | approve | approve | approve |
| `supervised` | auto | approve | approve |
| `autonomous` | auto | auto | approve |

`high` **always** requires a human. There is no configuration that lets the agent send an email to a
new external recipient or spend money unattended.

### 8.3 Flow

1. Step reaches `risk_check` → an `approvals` row is created with `preview` from `tool.preview()`,
   `expires_at = now + policy TTL` (default 24h), and the step parks in `awaiting_approval`.
   The run does **not** block: independent branches of the DAG keep executing.
2. User is notified via their channel prefs (in-app event + email/Slack push). The notification
   contains no secret data, only a deep link.
3. Decision: **approve** (execute as previewed), **approve with edits** (edited arguments are
   re-validated and re-risk-classified; a downgrade in scope is allowed, an upgrade re-prompts),
   **reject with reason** (reason is fed to the Recovery role, which may replan around it).
4. Expiry → `expired` → run moves to `needs_attention`.
5. Everything is written to `audit_log` with the approving identity — approvals are the legal
   record of intent.

### 8.4 Anti-fatigue

- Batch related approvals in one card (e.g. 3 calendar invites for the same interview).
- "Approve this kind of action for this goal" creates a scoped `approval_policies` row with an
  expiry and a visible entry in settings; scoped policies never widen beyond the current goal
  unless explicitly made global.

---

## 9. Memory & RAG

### 9.1 Layers

| Layer | Lifetime | Store | Use |
|---|---|---|---|
| **Working** | one step | in-process/Redis | current prompt envelope, compressed prior results |
| **Episodic** | per run, retained | `memory_episodes` | "what happened last time I organized an interview" |
| **Semantic** | long-lived facts | `memory_facts` | "my recruiter contact is X", "I prefer mornings" |
| **Document** | ingested sources | `memory_documents`/`memory_chunks` | resumes, job descriptions, emails, notes |
| **Procedural** | learned recipes | `memory_episodes.lessons` + prompt library | successful plan shapes for recurring goals |

### 9.2 Ingestion

Source connectors (Gmail, Notion, uploads) → normalize → chunk (semantic split, ~512 tokens,
64 overlap) → embed (`text-embedding-3-large` or a configured equivalent) → store chunk + `tsv`.
Deduplicated by `content_hash`. Every chunk keeps provenance (`source`, `source_ref`, `uri`).

### 9.3 Retrieval

Hybrid, then rerank:
1. vector top-50 (pgvector HNSW, cosine) **+** BM25/`tsvector` top-50, fused with RRF;
2. metadata filters (user_id always; recency, source, entity tags);
3. cross-encoder rerank → top-8 chunks;
4. facts fetched separately by entity match (facts are cheap and high-value; always included);
5. token-budgeted packing with per-source caps so one long document can't crowd out everything.

Retrieved context is passed with citations; the Verifier can be asked to check that claims used in
a plan trace to a citation.

### 9.4 Writing memory

After a run (and after notable steps), the Summarizer proposes: an episode record, plus candidate
semantic facts with confidence and provenance. Fact writes are **bitemporal** — a contradicting fact
sets `valid_to` on the old row and links `superseded_by` rather than deleting. Facts below a
confidence threshold, or that assert something about a third party, require user confirmation before
becoming retrievable. Users can delete any memory; deletion cascades to chunks and embeddings.

---

## 10. Monitoring active goals

A `scheduler` process periodically evaluates active goals:
- stalled runs (no event within N minutes) → alert + lease reclaim;
- approaching `deadline_at` with incomplete steps → notify;
- external state drift (e.g. a scheduled interview moved in the calendar) via provider webhooks or
  polling → open a new run to reconcile;
- follow-ups scheduled by `time.schedule_followup`.

Users see one "Active goals" view with per-goal health: state, next action, pending approvals,
budget consumed, deadline risk.

---

## 11. Evaluation framework

Nothing here reports a number that wasn't measured on a real execution.

### 11.1 Levels

1. **Unit** — deterministic logic: risk classifier, state machine transitions, argument validation,
   retrieval fusion. No LLM.
2. **Component (LLM-in-the-loop, replayable)** — Planner/Selector/Verifier scored against a curated
   case set. Cases live in `eval_cases` with fixtures (frozen retrieval context, frozen tool
   catalog). Recorded provider responses are replayed by default (VCR-style cassettes); live mode is
   opt-in and costed.
3. **Scenario (end-to-end, sandboxed)** — full runs against **sandbox tool implementations** that
   are real state machines (an in-memory calendar/mailbox with the same schema and error modes), or
   provider sandbox accounts where offered. These are simulators, clearly labeled as such — never
   presented as production integrations.
4. **Regression/canary** — replay a sample of real production runs (redacted) against a new prompt
   or model and diff plan/tool selection.

### 11.2 Metrics (all computed from recorded runs)

- Goal success rate (scenario assertions satisfied), step success rate, verification pass rate.
- Tool-selection accuracy vs. labeled ground truth; argument validity rate.
- Unnecessary-approval rate and **missed-escalation rate** (a high-risk action executed without a
  gate — this is a release blocker at any non-zero value).
- Recovery success rate; mean attempts per completed step.
- Cost/latency per goal (from `llm_calls` + `tool_invocations`).
- Hallucinated-citation rate in retrieval-grounded outputs.

### 11.3 Gating

`eval-runner` executes suites 1 and 2 on every PR, 3 nightly and pre-release. Results write to
`eval_runs`/`eval_results` and render in the dashboard with the git SHA and model config. A PR that
regresses safety metrics cannot merge. **OPEN:** exact thresholds set after the first baseline —
they will not be invented in advance.

---

## 12. Authentication & security

### 12.1 AuthN

- **OPEN (recommended):** a managed IdP (Auth0/Clerk/WorkOS) for OIDC + email/passkey + MFA, so we
  don't own password storage. Fallback: local email+Argon2id passwords with TOTP MFA.
- API uses short-lived JWT access tokens (10 min) + rotating refresh tokens stored as httpOnly,
  `Secure`, `SameSite=Lax` cookies with reuse detection.
- Programmatic access via scoped `api_keys` (hashed, prefix-identifiable, revocable).

### 12.2 AuthZ

- Every query is user-scoped; Postgres **row-level security** with `SET LOCAL app.user_id` is the
  backstop so an application bug can't leak across tenants.
- Agent actions carry the initiating user's identity — the agent never has ambient privilege.
- Tool execution checks `required_scopes ⊆ granted scopes` at call time, not just at plan time.

### 12.3 Secrets & data protection

- Integration tokens encrypted at rest with envelope encryption (KMS-held key, per-user data key);
  `access_token_enc` is never logged, never in a prompt, never in an API response.
- Secret redaction filter on all logs, events, and LLM inputs (pattern + known-value based).
- PII classification per column; export and hard-delete endpoints (GDPR/CCPA); configurable
  retention per data class.
- LLM providers configured with zero-retention/no-training terms; provider choice is per-deployment
  config.

### 12.4 Agent-specific threats

| Threat | Mitigation |
|---|---|
| Prompt injection from retrieved email/web content | Untrusted content is fenced and labeled; tool selection cannot be driven by content inside a fenced block; any tool call originating from a step whose context includes untrusted external text is risk-bumped and approval-gated for `external_comm`; output is schema-constrained |
| Data exfiltration via a tool | Egress allow-list; recipients outside the user's contact graph force approval; volume caps |
| SSRF via `http.request` | Deny private/link-local/metadata IPs, follow-redirect re-validation, allow-list |
| Runaway cost/loops | Per-run budgets, step caps, loop detection on repeated (tool, args) pairs |
| Replay/duplicate side effects | Idempotency keys + unique constraint |
| Compromised worker | Least-privilege DB roles, network policy, no long-lived cloud creds (workload identity) |

Rate limiting at the gateway per user and per IP; CSRF protection for cookie-auth routes; strict CSP
and Trusted Types on the frontend.

---

## 13. Real-time execution updates

- **Transport:** WebSocket `/ws/runs/{run_id}` (also `/ws/inbox` for approvals). SSE
  `/api/v1/runs/{id}/events/stream` is the fallback for restrictive networks; both carry the same
  `RunEvent` envelope.
- **Delivery:** step transition writes `run_events` + `outbox` in one transaction → relay publishes
  to Redis pub/sub channel `run:{id}` → any `api` instance holding a subscriber socket forwards.
  This gives at-least-once delivery with a durable replay log.
- **Resume:** client sends `{last_seq}` on connect; server replays `run_events` where
  `seq > last_seq`, then switches to live. Idempotent by `seq`.
- **Event types:** `run.state_changed`, `plan.created`, `plan.revised`, `step.state_changed`,
  `step.output` (token streaming for user-visible text), `tool.started/finished`,
  `approval.requested/decided`, `verification.completed`, `budget.updated`, `run.error`.
- Payloads are redacted server-side per the same filter used for logs. Backpressure: per-connection
  bounded buffer; on overflow the server sends a `resync` directive rather than dropping silently.

---

## 14. Folder structure

```
lifeos-ai/
├── docs/
│   ├── ARCHITECTURE.md            # this file
│   ├── adr/                       # architecture decision records
│   └── runbooks/
├── apps/
│   ├── api/                       # FastAPI service + workers (Python)
│   │   ├── src/lifeos/
│   │   │   ├── main.py            # ASGI app factory
│   │   │   ├── api/v1/            # routers: goals, runs, approvals, tools, memory, integrations
│   │   │   ├── core/              # config, logging, otel, errors, security primitives
│   │   │   ├── db/                # models, session, RLS helpers, repositories
│   │   │   ├── domain/            # pure domain types + state machine (no I/O)
│   │   │   ├── orchestrator/      # planner, selector, verifier, recovery, scheduler loop
│   │   │   ├── llm/               # provider adapters, prompt templates, cost accounting
│   │   │   ├── tools/             # registry + one module per provider
│   │   │   ├── memory/            # ingestion, chunking, embedding, retrieval
│   │   │   ├── approvals/         # policy engine, notifications
│   │   │   ├── realtime/          # ws/sse hubs, outbox relay
│   │   │   ├── workers/           # entrypoints: orchestrator, tool, scheduler, relay
│   │   │   └── evals/             # harness, scorers, cassettes
│   │   ├── alembic/
│   │   └── tests/{unit,integration,e2e}
│   └── web/                       # Next.js app
│       ├── src/app/               # routes: /goals, /runs/[id], /approvals, /memory, /settings
│       ├── src/components/        # ui/ (shadcn), timeline/, plan-graph/, approvals/
│       ├── src/lib/               # api client (generated), ws client, zod schemas
│       └── tests/{unit,e2e}
├── packages/
│   ├── shared-schemas/            # OpenAPI + JSON Schemas, generated TS & Python types
│   └── eval-datasets/             # versioned eval cases & fixtures (no real PII)
├── infra/
│   ├── docker/                    # Dockerfiles, docker-compose.dev.yml
│   ├── terraform/                 # cloud resources
│   └── k8s/                       # Helm chart / manifests
├── scripts/                       # dev bootstrap, seed, codegen
└── .github/workflows/             # ci.yml, evals.yml, deploy.yml
```

---

## 15. API structure

REST + JSON, versioned at `/api/v1`, described by an OpenAPI 3.1 spec that generates both the TS
client and the docs. Errors follow RFC 9457 `application/problem+json`. Mutating endpoints accept an
`Idempotency-Key` header. List endpoints are cursor-paginated.

```
POST   /api/v1/goals                        create goal (optionally auto-start a run)
GET    /api/v1/goals?status=&cursor=        list
GET    /api/v1/goals/{id}                   goal + runs summary
PATCH  /api/v1/goals/{id}                   update title/deadline/priority
DELETE /api/v1/goals/{id}

POST   /api/v1/goals/{id}/runs              start a run {autonomy, dry_run}
GET    /api/v1/runs/{id}                    run + plan + steps
GET    /api/v1/runs/{id}/events?after_seq=  paginated event log (replay)
GET    /api/v1/runs/{id}/events/stream      SSE
POST   /api/v1/runs/{id}/cancel
POST   /api/v1/runs/{id}/resume             from needs_attention/awaiting_input
POST   /api/v1/runs/{id}/input              answer an agent question
GET    /api/v1/runs/{id}/steps/{step_id}
POST   /api/v1/runs/{id}/plan/approve       assisted mode: accept/edit the proposed plan

GET    /api/v1/approvals?state=pending
GET    /api/v1/approvals/{id}
POST   /api/v1/approvals/{id}/decision      {decision, note?, edited_arguments?}
GET    /api/v1/approval-policies            CRUD for scoped auto-approve rules
POST   /api/v1/approval-policies
DELETE /api/v1/approval-policies/{id}

GET    /api/v1/tools                        catalog visible to this user
GET    /api/v1/tools/{key}                  schema + risk + required scopes
POST   /api/v1/tools/{key}/preview          dry-run preview (no side effect)

GET    /api/v1/integrations
POST   /api/v1/integrations/{provider}/connect     → OAuth authorize URL
GET    /api/v1/integrations/{provider}/callback
DELETE /api/v1/integrations/{provider}             revoke + delete tokens

POST   /api/v1/memory/documents             upload/ingest
GET    /api/v1/memory/search?q=&k=
GET    /api/v1/memory/facts
PATCH  /api/v1/memory/facts/{id}            confirm/correct
DELETE /api/v1/memory/{documents|facts}/{id}

GET    /api/v1/evals/runs                   eval history (read-only)
GET    /api/v1/evals/runs/{id}

GET    /api/v1/me                           profile, settings, budgets
PATCH  /api/v1/me/settings
GET    /healthz  /readyz  /metrics          ops (unauthenticated healthz only)

WS     /ws/runs/{id}                        live run stream
WS     /ws/inbox                            approvals + notifications
```

Webhooks in: `/api/v1/webhooks/{provider}` (signature-verified) for calendar/email change events.

---

## 16. Testing strategy

| Layer | Tooling | What it covers | Where it runs |
|---|---|---|---|
| Unit (backend) | pytest | state machine transitions, risk classifier, policy engine, retrieval fusion, redaction, schema validation | every PR |
| Property-based | Hypothesis | state machine can never reach `completed` without a verification; idempotency key stability | every PR |
| Integration | pytest + testcontainers (real Postgres+Redis) | repositories, RLS policies, outbox→pubsub, lease reclaim, migration up/down | every PR |
| Contract | schemathesis against the OpenAPI spec; provider contract tests recorded with VCR cassettes | API conformance; provider client behavior incl. 429/5xx paths | every PR |
| Tool sandboxes | in-repo fake providers implementing the real schemas + error modes | write-path behavior without real side effects (explicitly labeled simulators) | every PR |
| Frontend unit | Vitest + RTL + MSW | reducers, timeline ordering/resync, approval forms | every PR |
| E2E | Playwright against docker-compose stack with sandboxed tools and a recorded LLM | goal → plan → approval → execution → verification happy path + rejection + failure/recovery | every PR (smoke), full nightly |
| Agent evals | §11 harness | plan quality, tool selection, verification, escalation safety | PR (replay), nightly (scenario) |
| Load | k6 | WS fan-out at N concurrent runs, queue throughput | pre-release |
| Security | CodeQL, `pip-audit`/`npm audit`, Trivy on images, secret scanning; periodic prompt-injection red-team suite | | PR + nightly |

Conventions: no test may call a real external provider or a live LLM in CI by default; any test that
does is marked `@pytest.mark.live` and runs only in a nightly job with real credentials. Coverage
gate on `domain/`, `orchestrator/`, and `approvals/` (the safety-critical core) — **OPEN:** exact
percentage after baseline.

---

## 17. Deployment architecture

### 17.1 Environments

`local` (docker-compose) → `preview` (per-PR ephemeral) → `staging` (real integrations, test
accounts) → `production`.

### 17.2 Runtime

- **OPEN (recommended):** containers on a managed Kubernetes cluster (or ECS/Cloud Run to start),
  with separate deployments for `api`, `orchestrator-worker`, `tool-worker`, `scheduler`,
  `outbox-relay`. Frontend on Vercel or as a container behind the same CDN/WAF.
- Postgres: managed (RDS/Cloud SQL) with pgvector, PITR, read replica for analytics.
- Redis: managed, AOF persistence.
- Object storage: S3/GCS with lifecycle rules matching retention policy.
- Autoscaling: `api` on RPS/latency; workers on queue depth (steps `ready` count).

### 17.3 Delivery

GitHub Actions: lint+typecheck+unit → integration (services) → build & scan images → push to
registry → deploy to staging → smoke + eval replay → manual approval → production.
Migrations run as a pre-deploy job and must be **backward compatible** (expand/contract) because
workers roll gradually. Deploys are rolling; workers drain by finishing the current step and
releasing their lease. Feature flags gate new tools; new tools default to `enabled=false` and
`high` risk until they have eval coverage.

### 17.4 Operations

- SLOs: API p95 < 300 ms; step pickup latency p95 < 2 s; event delivery p95 < 1 s; run success rate
  tracked per goal category. Error budget policy pauses feature deploys on breach.
- Alerts: stalled runs, expired-lease spikes, approval backlog age, provider circuit-breaker open,
  budget burn anomalies, any missed-escalation detection.
- Traces span goal → run → step → tool call → LLM call with a single `run_id` baggage key.
- Backups: nightly full + PITR; restore drill quarterly. DR target **OPEN** (proposed RPO 15 min,
  RTO 1 h).

---

## 18. Phased delivery plan

| Phase | Deliverable | Exit criteria |
|---|---|---|
| 0 | Repo scaffold, CI, docker-compose, migrations, auth, health checks | `docker compose up` runs api+web+db+redis; CI green |
| 1 | Durable state machine + run/step/event model + timeline UI, one read-only tool | A run executes a scripted 2-step plan with real streaming; crash-resume works |
| 2 | LLM planner + tool selector + registry + typed tool contracts | Real goal → real plan → read-only tools execute and verify |
| 3 | Risk engine + approvals + first write tool (calendar) behind approval | No write executes without an approval row; audit trail complete |
| 4 | Verification + recovery + replanning | Injected failures recover or escalate; no silent success |
| 5 | Memory/RAG ingestion + retrieval + fact write-back | Retrieval measurably changes plans; provenance shown in UI |
| 6 | Eval harness + dashboards + baseline metrics | Baseline recorded; safety metrics gate merges |
| 7 | Hardening: rate limits, budgets, injection red-team, load test, prod deploy | SLOs met in staging; DR drill passed |

---

## 19. Open decisions

1. IdP: managed (Auth0/Clerk/WorkOS) vs. self-hosted auth.
2. Workflow engine: keep the Postgres/Redis worker or adopt Temporal at phase 4.
3. Primary LLM provider and per-role model routing (needs a cost/quality bake-off in phase 2).
4. Hosting target (Kubernetes vs. Cloud Run/ECS) — depends on expected concurrency.
5. Which integrations ship first beyond Google Calendar + Gmail.
6. Eval thresholds and coverage gates — set from the phase-6 baseline, not guessed.
