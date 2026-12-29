# Atlas Enterprise AI — project guide for Claude sessions

Read this first. It describes what is being built, how the repo is laid out, the decisions already made, and the traps to avoid.
Source spec: `docs/Atlas_Enterprise_AI_Project_docs.pdf` (the original project brief; this file records where we deliberately differ from it).

## 1. What we are building
A **multi-tenant enterprise knowledge copilot (RAG)**. Employees ask natural-language questions about their organization's documents and get grounded answers with source citations.

Business model: **one platform owner ("super admin") enrolls organizations**; each organization has an **admin** who adds **members**. Every organization's data is isolated by `tenant_id`.

Core capabilities: document upload → ingestion (extract, chunk, embed) → RAG chat with conversation memory → deterministic guardrails → human-in-the-loop (HITL) approval queue for sensitive requests → audit trail, feedback, metrics → browser dashboard.

## 2. Stack (what is actually used)
| Concern | Choice | Notes |
|---|---|---|
| API | Python 3.11, FastAPI, uvicorn | Docs UI at `/scalar` (Scalar, not Swagger) |
| Workflow | LangGraph | `app/agent/graph.py` |
| LLM / embeddings | Amazon Bedrock: Nova Lite (chat), Titan Embed v2 (1024-d) | region `ap-southeast-2` |
| Object storage | Amazon S3 | files stored under `<tenant_id>/<doc_id>/<filename>` |
| Database | PostgreSQL on **AWS RDS** (db name `ragdb`), pgvector 0.8.1 | Render Postgres in the PDF is NOT used |
| Vector search | **pgvector** in table `chunks` (HNSW, cosine) | **Pinecone from the PDF was dropped** (decision made; do not re-add without asking) |
| Auth | **Amazon Cognito** user pool, ID-token (JWT) verification | see §6 |
| Frontend | Plain HTML/CSS/JS served by FastAPI at `/` | no React, no build step, no CORS needed |
| Observability | GlassFlow Rius — **NOT implemented yet** | needs its docs/credentials; per-node latency is already recorded in `state["timings"]` as the hook point |

## 3. Folder structure
```
d:\RAG
├─ CLAUDE.md                 this file
├─ README.md                 short setup
├─ requirements.txt
├─ .env / .env.example       config (.env is gitignored and holds secrets — never print or commit it)
├─ certs/global-bundle.pem   AWS RDS CA bundle (untracked)
├─ docs/                     the original PDF spec
├─ migrations/               plain SQL, applied in filename order by scripts/migrate.py
│   ├─ 001_init.sql          tenants, documents, conversations, messages, approvals, feedback, audit_events
│   ├─ 002_chunks.sql        pgvector extension + chunks table (vector(1024), HNSW)
│   └─ 003_roles.sql         tenants.status, 'atlas-platform' tenant, users table
├─ app/                      FastAPI application
│   ├─ main.py               app factory, lifespan (auth config check + DB pool), routers, static, "/"
│   ├─ config.py             pydantic-settings (reads .env)
│   ├─ db.py                 psycopg3 pool (sslmode=require, dict rows), audit() helper
│   ├─ deps.py               Principal + get_principal / require_admin / require_super_admin
│   ├─ auth.py               Cognito: JWT verify, role-from-groups, login/refresh helpers, 60s allow-cache
│   ├─ cognito_admin.py      server-side user creation/disable (AdminCreateUser etc.)
│   ├─ bedrock.py            embed() and converse()
│   ├─ s3.py                 put_object()/head()/client()
│   ├─ vectorstore.py        replace_document() and query() over pgvector
│   ├─ guardrails.py         regex input/output checks + HITL classification
│   ├─ agent/graph.py        the LangGraph chat workflow
│   ├─ routers/              auth, chat, documents, approvals, feedback, metrics, team, platform
│   └─ static/               index.html, app.js, style.css (the whole UI)
├─ worker/
│   ├─ ingest.py             ingestion worker (separate process!)
│   └─ extract.py            text extraction + chunking (pure functions)
├─ scripts/
│   ├─ migrate.py            apply migrations
│   ├─ setup_cognito.py      create pool/client/groups (pool already exists; only for new environments)
│   ├─ create_user.py        create tenant + invited user in Cognito (+ users row); only ONE super_admin allowed
│   └─ upload_test.py        multipart upload smoke test against a running server
└─ tests/                    test_roles.py, test_auth.py, test_chunking.py, test_health.py,
                             bedrock.test.py, databased.test.py (smoke tests that hit real AWS/DB)
```

## 4. How to run (Windows, PowerShell, venv at `.venv`)
```
.venv\Scripts\activate
pip install -r requirements.txt
python scripts/migrate.py                 # idempotent; tracked in schema_migrations
uvicorn app.main:app --reload             # UI at http://127.0.0.1:8000/  API docs at /scalar
python -m worker.ingest                   # SEPARATE terminal; add --once to drain the queue, --doc <id> to reprocess
python tests/test_roles.py                # role/permission matrix (forces dev mode, no AWS; cleans up after itself)
pytest tests/test_auth.py tests/test_chunking.py tests/test_health.py
```
**Uploads only become searchable when the worker has processed them** (`uploaded` → `processing` → `ready`/`failed`). If chat says "couldn't find this" right after an upload, check document status and that the worker is running.

## 5. Data model essentials
- Every table carries `tenant_id`; **every query must filter on it**. `chunks` rows cascade-delete with their document.
- `documents.status`: `pending|uploaded|processing|ready|failed|deleted`. Chat searches `ready` only.
- `users` (mirror of Cognito, because Cognito cannot filter users by custom attribute): `role` = `super_admin|admin|member`, `status` = `invited|active|disabled`, `email` unique globally.
- `tenants.status` = `active|suspended`. `atlas-platform` is the internal tenant holding the super admin and **no customer data**. `default` is a dev/test tenant.
- `approvals`: sensitive requests (delete document / modify policy) → `pending` → approved/rejected by an org admin. **Approving only records the decision; nothing is executed** (matches the PDF). Do not add execution without being asked.
- `audit_events`: significant actions; chat events store `details.latency_ms` and per-node `timings` (metrics read from here).

## 6. Auth & roles (important)
`AUTH_MODE` in `.env`:
- `cognito` — identity comes ONLY from a verified Cognito **ID token** (`Authorization: Bearer`). `X-*` headers are ignored.
- `dev` — identity from headers `X-Tenant-Id`, `X-User-Id`, `X-Role` (`member|admin|super_admin`). **Insecure; local/test only.**

Cognito pool (region `ap-southeast-2`): pool `ap-southeast-2_LGKMyOCVv`, SPA app client `15ne827vr82fu8a8hqdm9v27on` (no secret, flows: USER_PASSWORD_AUTH + refresh). Sign-in is by **email**. **Self-registration is OFF** (invite-only) — users are created server-side via `AdminCreateUser`.
- Tenant = custom attribute `custom:tenant_id` (users can NOT write it — the app client's write attributes exclude it; keep it that way or tenant isolation breaks).
- Role = Cognito **group**: `super_admin` > `admin` > `member` (highest wins; no group ⇒ member).
- Rule: `super_admin` ⇔ tenant `atlas-platform`; anyone else in that tenant (or a super_admin elsewhere) is rejected with 403.
- Backend-mediated login: `POST /auth/login`, `/auth/new-password` (first login with temp password), `/auth/refresh`, `GET /auth/me`. No hosted UI / redirect URLs.
- Forgot password: `POST /auth/forgot-password {email}` (Cognito emails a 6-digit code; response is identical whether or not the account exists) and `POST /auth/reset-password {email, code, new_password}`. Needs no IAM permission; relies on the pool's verified-email account recovery. Reset emails count toward Cognito's default sender limit (~50/day).
- `user_id` = lowercase email (may switch to Cognito `sub` later — open idea).

| Role | Can |
|---|---|
| super_admin (exactly one) | create/suspend/activate organizations and invite each org's first admin (`/platform/*`); sees counts only — **never** customer documents/conversations |
| admin | upload documents, approve/reject requests, org metrics, invite/disable **members of own org only** (`/team/*`) |
| member | chat, list documents, submit requests, give feedback |

Server-side calls need AWS creds allowed for `cognito-idp:AdminCreateUser, AdminAddUserToGroup, AdminDisableUser, AdminEnableUser, AdminUserGlobalSignOut, AdminDeleteUser`. `INVITE_SHOW_PASSWORD=true` returns the temp password in the API response (local testing); otherwise Cognito emails it (default sender ≈ 50 emails/day; use SES for more).

## 7. API surface (all JSON unless noted)
- Auth: `GET /auth/config`, `POST /auth/login`, `/auth/new-password`, `/auth/forgot-password`, `/auth/reset-password`, `/auth/refresh`, `GET /auth/me`
- Documents: `POST /documents/upload` (**multipart**, admin only), `GET /documents`, `GET /documents/{id}`, `GET /documents/{id}/link?page=N` (5-minute signed S3 link used by the clickable citations; any member of the tenant, audited as `document.viewed`)
- Chat: `POST /chat {message, conversation_id?}` (one JSON reply; used by `scripts/run_eval.py`), `POST /chat/stream` (same input, **NDJSON** events: `sources`, many `delta`, then `done` with the final answer, or `error`), `GET /conversations`, `GET /conversations/{id}`, `POST /feedback {message_id, rating ±1, comment?}`
- Approvals: `GET /approvals?status=`, `POST /approvals/{id}/approve|reject` (admin)
- Metrics: `GET /metrics?days=` (admin)
- Team (admin): `GET /team`, `POST /team/invite {email}`, `POST /team/{email}/disable|enable`
- Platform (super_admin): `POST /platform/tenants {name, admin_email}`, `GET /platform/tenants`, `POST /platform/tenants/{id}/suspend|activate`
- Misc: `GET /health`, `GET /scalar`, `GET /` (UI)

## 8. Upload & ingestion design
- **Upload is multipart through the server** (not presigned URLs — deliberate: simpler frontend, no S3 CORS). Server enforces `MAX_UPLOAD_MB` (default 10; checks declared Content-Length, then streams and stops at the limit → 413), extension whitelist `.pdf .txt .md .docx` (415), and **content sniffing** (PDF magic bytes, DOCX zip contains `word/document.xml`, text must be UTF-8 without NULs). Then `put_object` to S3 (SSE-S3) and inserts the row as `uploaded`.
- **Worker** (`worker/ingest.py`): claims one `uploaded` row with `FOR UPDATE SKIP LOCKED` (safe with several workers) → downloads from S3 → `extract.py` (pypdf per page so chunks keep page numbers; python-docx incl. tables; txt/md) → chunk ≈3200 chars / 400 overlap on paragraph/sentence boundaries, drop <40 chars → Titan embed (4 threads) → `vectorstore.replace_document` (atomic swap in one transaction) → `ready`, or `failed` with an error message. Stuck `processing` rows (>15 min) are re-queued. Scanned/image-only PDFs fail with "No extractable text" (no OCR).

## 9. Chat workflow (`app/agent/graph.py`)
`input_guard → load_history → classify → rewrite_query → retrieve → generate → output_guard → persist`, with conditional exits to `persist` for: blocked input, sensitive request (creates an `approvals` row and replies "needs administrator approval… no action taken"), and no relevant context ("I couldn't find this in the available documents.").
- Retrieval: embed the (rewritten) question, pgvector cosine search filtered by `tenant_id` and `documents.status='ready'`, top 5, drop scores below `RETRIEVAL_MIN_SCORE` (0.2). Good matches score ≈0.3–0.6 with Titan; irrelevant ≈0.1.
- Generation: Nova Lite via Bedrock `converse_stream` (falls back to `converse` if IAM lacks `bedrock:InvokeModelWithResponseStream`), system prompt forces answering only from numbered context with `[n]` citations and treats context/question as untrusted data.
- Streaming: `generate` writes `sources` then `delta` events through LangGraph's `get_stream_writer()` (a no-op under plain `invoke`, so `POST /chat` is unchanged). Text is withheld as soon as the output guardrail trips, and the final `done` event (after `output_guard`) is what the UI shows and what is saved. Each source carries `text` (the passage, ≤1200 chars) so the UI can show it; clicking `[n]` shows the passage and "Open document at page N" (signed link, PDFs jump to the page).
- **Chat searches ALL ready documents in the tenant.** There is deliberately NO per-document filter (`document_ids` was proposed and the user said to keep it general for now; per-user/department document permissions are a future item).
- Memory: last `HISTORY_TURNS*2` (12) non-blocked messages of the conversation; conversations are scoped to tenant+user.
- **Other-organization requests are refused deterministically** (`guardrails.other_org_reference`, run first in `input_guard`): a question naming another tenant ("…from the default organization") or saying "another organization" gets a fixed refusal without calling the model. Reason: Nova Lite echoed the user's wording ("the default organization's holidays") even though the sources were the caller's own documents; a prompt instruction did not fix it. Retrieval itself was never cross-tenant.
- Guardrails (`guardrails.py`) are **regex heuristics, not a security boundary** — say so to users. "Password policy/reset" questions must stay allowed (negative lookahead in `SECRET_REQUEST`). HITL classification only fires on imperative requests (delete/modify + document/policy), not on questions.

## 10. Frontend (`app/static`)
Single page, vanilla JS, builds DOM with `textContent` (never `innerHTML`) so LLM/document text cannot inject HTML — keep it that way. Tabs are shown by role via `data-roles` on nav buttons and `applyRole()`: Chat/Documents/Approvals (member, admin), Metrics + Team (admin), Organizations (super_admin). Chat pane is fixed-height, scrollable, auto-scrolls. In `cognito` mode a login overlay handles sign-in and the first-login new-password step; tokens live in `sessionStorage`, with automatic refresh on 401. In `dev` mode a "Sign in as" box sets the X-* headers.

## 11. Configuration (.env keys — values are secrets, never echo them)
`APP_NAME, DATABASE_URL, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION, S3_BUCKET, BEDROCK_EMBED_MODEL, BEDROCK_CHAT_MODEL, EMBED_DIM, MAX_UPLOAD_MB, RETRIEVAL_TOP_K, RETRIEVAL_MIN_SCORE, HISTORY_TURNS, AUTH_MODE, COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID, COGNITO_REGION, INVITE_SHOW_PASSWORD`. `.env.example` lists them (some newer ones may be missing there — add when you add settings). The DB connection uses `sslmode=require`.

## 12. Known gaps / not done
- **GlassFlow Rius tracing** — not implemented (need docs/credentials). No sensitive content should be exported by default.
- **Postgres row-level security** as a second tenant-isolation layer — planned, not done. Isolation currently relies on every query filtering `tenant_id`.
- Document **delete** endpoint and execution of approved requests — intentionally absent.
- No rate limiting, no per-tenant quotas, no MFA, no SSO/SAML, no bulk user import. (Discussed for large orgs, e.g. 10,000 users: SSO federation, SES, pagination, department-level document access, Bedrock quotas.)
- Worker is started by hand; production needs it as a managed service (ECS/Lambda+SQS).
- Chat latency is ≈4–5 s (≈3 s retrieval incl. embedding + DB round trips on remote RDS).
- Test data from development lives in the DB (`default` tenant: a few test documents/conversations). `tests/test_roles.py` cleans up its own rows.

## 12b. Gotchas for the next session
- Shell is Windows; Bash tool is Git Bash. Use the venv: `.venv/Scripts/python.exe`.
- The user rejected some `pip install` commands run by Claude earlier and installed packages themselves — **ask before installing/changing the environment**; adding to `requirements.txt` and telling them is fine.
- Creating or modifying AWS resources (Cognito users/pool settings, S3, IAM) affects the user's real account — confirm first unless it is exactly what they just asked for.
- Passwords/temporary passwords must not be written into files or this document.
- `custom:tenant_id` must never be client-writable; invite endpoints must always take tenant and role from the server/token, never from request bodies.
- A change to a user's Cognito attributes/groups only shows in a **new** ID token (sign out/in).
- `tests/*.test.py` smoke tests use a dot name and are not collected by pytest; run them with `python tests/<file>`.
