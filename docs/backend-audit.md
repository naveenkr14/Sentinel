# Sentinel backend architecture audit

**Phase 1 · December 6, 2026 · source commit `5b45dcdbd8293d05e40e3cc19fb40edf0839c8aa`**

## 1. Executive summary

Sentinel is a single FastAPI application with SQLite storage, a LightGBM scoring path, a separate training command, and optional assisted evidence drafting. It already validates transaction inputs, explains decisions, hashes passwords, stores only hashes of session tokens, and ships a read-only demo with fictional data. The repo contains no route that blocks an account, executes a payment, or submits a dispute.

**The next step is to make existing writes reliable and lock down compatibility before changing databases.** Two simultaneous scoring requests can pass the same ID check and then overwrite one another. Evidence creation and linkage commit separately. Each score also loads the entire transaction history, and its thresholds can come from a different file than the loaded model. A synthetic check confirmed that copies of one training example can reach all three evaluation partitions despite the intended duplicate grouping. These are the main correctness and scaling issues.

**Verification.** The existing backend suite finished with **42 passed in 42.42 seconds**. API paths were checked against the generated OpenAPI document and route registrations. Database relationships were verified against the migration code and a fresh in-memory SQLite schema. The duplicate-boundary check used synthetic rows only. No existing database, training artifact, live service, or deployment was changed. Findings marked *conditional* describe a risk under the stated conditions. Current production traffic, latency, and operational settings were outside the audit scope.

## 2. Current architecture

```mermaid
flowchart LR
    UI[Existing React console] --> API[FastAPI routers]
    API --> Auth[Authentication and CSRF]
    API --> Risk[Rules and decision policy]
    Risk --> Model[LightGBM and optional calibrator]
    API --> Evidence[Evidence drafter]
    Evidence --> Template[Local source-based template]
    Evidence -. optional .-> Claude[External Claude service]
    API --> DB[SQLite storage helpers]
    Auth --> DB
    DB --> File[(Mode-specific SQLite file)]
    Train[Offline training command] --> ModelFiles[Model and metadata files]
    Train --> Metrics[Evaluation files]
    ModelFiles --> Model
    Metrics --> API
    Hosted[Hosted demo entry point] --> API
    Hosted --> Static[Built console files]
```

The folders already suggest useful boundaries, but routes also coordinate business rules, storage, error translation, and configuration. The scoring router owns the loaded classifier, and [the system router imports it from there](../backend/app/api/routes_system.py#L8). SQLite helpers serialize API schema types directly, which makes storage, data migration, and API changes harder to separate. Demo seeding and normal evidence creation repeat the same draft-enrichment and linking workflow. A shared application service and storage interfaces would isolate these choices within one deployable application. [Scoring orchestration](../backend/app/api/routes_score.py#L64) · [Storage serialization](../backend/app/models/db.py#L143) · [Evidence](../backend/app/api/routes_evidence.py#L20) · [Demo seeding](../backend/app/demo.py#L65)

### Module inventory

Paths in this table are relative to the repository root. Package markers group code and do not host request logic.

| Module or file | Responsibility and dependencies |
| --- | --- |
| `backend/app/main.py` | Standard ASGI entry point. Builds the app, initializes the database, seeds demo mode, registers routes and CORS, and maps errors and request logs. |
| `backend/app/hosted.py` | Public demo entry point. Imports `main.app`, requires demo mode, blocks write methods, and serves the built console. |
| `backend/app/config.py`, `backend/app/demo.py` | Process configuration and mode-specific paths. The demo uses fabricated scenarios, shared decision and evaluation logic, the evidence template, and database helpers. |
| `backend/app/api/routes_auth.py` | Issues CSRF tokens, signs users in and out, returns their profile, and rotates sessions. Uses the auth helpers, limiter, and database. |
| `backend/app/api/routes_score.py` | Scores, lists, and retrieves transactions. Uses the database, rules, classifier, threshold configuration, and explanation helpers. |
| `backend/app/api/routes_evidence.py` | Reads stored transactions and creates or retrieves one draft per case ID. Uses the agent or local template and database helpers. |
| `backend/app/api/routes_metrics.py`, `backend/app/api/routes_system.py` | Return evaluation results, health, model metadata, and settings. Read demo results, evaluation files, the scoring router’s classifier, runtime config, and database readiness. |
| `backend/app/models/db.py`, `backend/app/models/schemas.py` | SQLite migrations and queries, and Pydantic models shared across HTTP, storage, inference, and evidence. |
| `backend/app/security/passwords.py`, `sessions.py`, `dependencies.py`, `csrf.py`, `rate_limit.py` | Argon2id hashing, hashed session storage and cookies, session and role checks, browser mutation checks, and the process-local login limiter. |
| `backend/app/ml/features.py` | Defines `ulb-v1`, feature order, and validation for training and inference. |
| `backend/app/risk/classifier.py` | Loads and writes the model and metadata bundle. Calls the feature transformer, LightGBM prediction, and optional calibration. |
| `backend/app/risk/rules.py`, `decision.py`, `explain.py`, `evaluation.py` | Merchant signals, decision order and threshold selection, rule/model explanations, and shared evaluation calculations. |
| `backend/app/evidence/agent.py`, `templates.py` | Optional external drafting, data filtering, exact-source checks, retries, and local draft generation. |
| `backend/app/__init__.py`, `api/__init__.py`, `ml/__init__.py`, `models/__init__.py`, `risk/__init__.py`, `security/__init__.py`; `backend/training/__init__.py` | Python package markers. |
| `backend/create_admin.py`, `backend/reset_admin_password.py` | Operator commands using hidden password prompts. The reset script also uses SQLite helpers directly. |
| `backend/training/train.py`, `validation.py`, `splitting.py` | Offline training and reporting, input quality checks, and chronological partitions. Training uses the app’s shared features, artifact writer, and evaluation code. |
| `backend/training/data/README.md`, `backend/notebooks/eda_and_metrics.ipynb` | Dataset placement notes and an empty notebook placeholder. |
| `backend/tests/` | Existing test suite and import setup. The testing section lists all modules and results. |
| `backend/.env.example`, `backend/pyproject.toml`, `backend/requirements.txt` | Example configuration, Python project and pytest settings, and dependencies. |
| `scripts/run_local.ps1`, `scripts/run_local.sh`, `Dockerfile`, `.dockerignore`, `render.yaml` | Local startup and hosted image/build definitions. |
| `docs/metrics.json`, `docs/metrics.md` | Checked-in evaluation outputs. The JSON file is also consumed by the server for live metrics and threshold lookups. |

### Request lifecycle

```mermaid
sequenceDiagram
    participant B as Browser
    participant F as FastAPI middleware
    participant A as Auth and CSRF
    participant R as Scoring route
    participant D as SQLite
    participant M as Rules and model
    B->>F: POST /api/v1/transactions/score
    Note over F: Hosted demo rejects this write before routing
    F->>A: Resolve session and check browser mutation token
    A->>D: Look up session and update last-seen time
    A->>R: Validated transaction and access
    R->>D: Look up transaction ID
    alt Same ID and payload already stored
        R-->>F: Return stored score
    else Same ID and different payload already stored
        R-->>F: Conflict
    else New ID
        R->>D: Load transaction history
        R->>M: Compute rules, score and decision
        M-->>R: Advisory result
        R->>D: Write transaction and score
        R-->>F: Score response
    end
    F-->>B: JSON plus request ID for normal app responses
```

The HTTP middleware records timing and a request ID; browser preflight is handled by CORS. FastAPI runs synchronous handlers and database dependencies using worker threads. Validation, explicit HTTP failures, and unexpected exceptions take different error handlers. A draft request reads a stored transaction, generates a draft synchronously, then saves and links it in separate storage calls. [Middleware and exceptions](../backend/app/main.py#L33) · [Scoring](../backend/app/api/routes_score.py#L94) · [Evidence](../backend/app/api/routes_evidence.py#L20)

## 3. API inventory and compatibility baseline

The application registers **17 versioned method/path pairs** and **11 unversioned pairs**, representing **15 business operations** once alternative scoring and model paths are grouped. The table lists all 28 pairs. Database operations below are in addition to normal session lookup and last-seen updates when a route requires a session. [Route wiring](../backend/app/main.py#L41)

**Access key.** `Public` requires no session. `User` accepts an active `ANALYST` or `ADMIN` session in normal mode. Explicit preview mode supplies a preview analyst only under its loopback checks. On the hosted demo, reads can use the demo analyst identity and the entry point rejects write methods with its own 403 response. `Session` requires an actual session. `CSRF` means a matching cookie and `X-CSRF-Token` header on a mutation when a session cookie is present or a local preview request qualifies. Login and logout can reach their handlers without either cookie in normal mode. [Access checks](../backend/app/security/dependencies.py#L26) · [CSRF](../backend/app/security/csrf.py#L36) · [Hosted gate](../backend/app/hosted.py#L10)

| Method and paths | Request, validation, response | Access and expected failures | Storage, logic, and console caller |
| --- | --- | --- | --- |
| `GET /api/v1/auth/csrf` | No body. 200 `{csrf_token}` and a CSRF cookie. | Public. | Generates a random token. Mutation client and login. [Route](../backend/app/api/routes_auth.py#L27) |
| `POST /api/v1/auth/login` | `AuthLogin`, with bounded nonempty username and password. Username is trimmed and lowercased. 200 `AuthLoginResponse` and session cookie. | Public + conditional CSRF. 401 invalid credentials, 403 CSRF, 422 invalid body, 429 with `Retry-After`. Database failures can become 500. | Reads user, verifies password, replaces any current session and updates last login. `AuthContext` and sign-in screen. [Route](../backend/app/api/routes_auth.py#L34) |
| `POST /api/v1/auth/logout` | No body. 200 `{logged_out: true}` and cookie removal. | Public + conditional CSRF. 403 bad CSRF, possible 500 storage failure. | Revokes a supplied session if present. Safe to repeat without a cookie. `AuthContext`. [Route](../backend/app/api/routes_auth.py#L60) |
| `GET /api/v1/auth/me` | No body. 200 `PublicUser` directly. | User. 401 invalid or missing session, possible 500 storage failure. | Returns current identity from the session or preview mode. `AuthContext` startup. [Route](../backend/app/api/routes_auth.py#L70) |
| `POST /api/v1/auth/rotate-session` | No body. 200 `AuthLoginResponse` and replacement session cookie. | Session + CSRF. 401 invalid session, 403 bad CSRF, possible 500 storage failure. | Revokes old session and creates a new one. Client helper exists without a current view caller. [Route](../backend/app/api/routes_auth.py#L75) |
| `POST /api/v1/transactions/score`, `/api/v1/score`, `/transactions/score`, `/score` | `Transaction`: nonempty ID and merchant, finite nonnegative amount, timezone-bearing timestamp converted to UTC, and optional fields. Additional fields survive. Real scoring requires finite `Time` and `V1`–`V28` after model availability check; model `Amount` comes from `amount`. 200 `ScoreResponse`. | User + CSRF. 401, 403, 409 same stored ID with different data, 422 request or feature validation, 503 storage or unavailable model. | Checks existing ID, reads history, computes and persists score. Score form calls only versioned `/transactions/score`. [Route](../backend/app/api/routes_score.py#L94) · [Features](../backend/app/ml/features.py#L40) |
| `GET /api/v1/transactions`, `/transactions` | No query options. 200 `ScoreResponse[]`, overall order by insertion time descending then ID. | User. 401, 503 transaction read failure. | Reads and deserializes all stored records. Dashboard, Queue, and Evidence. [Route](../backend/app/api/routes_score.py#L123) · [Query](../backend/app/models/db.py#L211) |
| `GET /api/v1/transactions/{transaction_id}`, `/transactions/{transaction_id}` | String path ID. 200 `StoredTransaction`. | User. 401, 404 absent, 503 transaction read failure. | Finds original input, score, optional draft reference, and timestamps. Queue drawer and Evidence. [Route](../backend/app/api/routes_score.py#L133) |
| `POST /api/v1/evidence`, `/evidence` | `EvidenceRequest` with a nonempty transaction ID. 200 `StoredEvidence`. | User + CSRF. 401, 403, 404 missing source, 409 source is not disputed, 422 body, 503 database failure. | Reads stored source, drafts inline, saves and links draft. Evidence page and drawer. [Route](../backend/app/api/routes_evidence.py#L20) |
| `GET /api/v1/evidence/{case_id}`, `/evidence/{case_id}` | String case ID. 200 `StoredEvidence`. | User. 401, 404 absent, 503 database failure. | Reads current draft by case ID. Evidence page. [Route](../backend/app/api/routes_evidence.py#L51) |
| `GET /api/v1/metrics`, `/metrics` | No body. 200 `MetricsResponse`; status is `trained`, `demo`, or `not_trained`. Invalid or unreadable metrics files yield the `not_trained` response. | User. 401; unexpected failures use generic 500. | Reads evaluation JSON or cached demo calculations. Metrics page. [Route](../backend/app/api/routes_metrics.py#L17) |
| `GET /api/v1/system/health`, `/health` | No body. 200 `{status: "ok", human_review_required: true}`. | Public. | Process liveness only. No database or current console caller. [Route](../backend/app/api/routes_system.py#L19) |
| `GET /api/v1/system/readiness`, `/readiness` | No body. `{status, checks}` with database and model states. 200 `ready` or 503 `not_ready` in the same shape. Model details may include a version or message. | Public. The 503 is a readiness response rather than the usual error envelope. | Runs database initialization and checks demo or classifier state. Dashboard, Settings, Render health check. [Route](../backend/app/api/routes_system.py#L30) · [Render spec](../render.yaml#L6) |
| `GET /api/v1/model/metadata`, `/api/v1/model`, `/model/metadata`, `/model` | No body. 200 `ModelMetadataResponse`; status is `trained`, `unavailable`, or `demo`. | User. 401; unexpected errors can yield 500. | Reads loaded model metadata and a permitted metric subset, or demo thresholds. Dashboard and Settings use `/model/metadata`. [Route](../backend/app/api/routes_system.py#L51) |
| `GET /api/v1/system/settings` | No body. 200 object with `workspace`, `preview`, `read_only`, `role`, `security`, and `rules`. | User. 401; unexpected errors can yield 500. | Returns active runtime rules, session policy, and workspace mode. Settings. [Route](../backend/app/api/routes_system.py#L88) |

**Framework routes.** `GET` and `HEAD` for `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, and `/redoc` are framework routes. CORS middleware handles qualifying `OPTIONS` requests. The hosted static mount serves the console and assets with `GET`/`HEAD`; unknown static paths are not business endpoints. [App setup](../backend/app/main.py#L33) · [Static mount](../backend/app/hosted.py#L14)

### Contract details to preserve

- **Payloads.** `PublicUser` has `id`, `username`, `role`, `status`, and optional true flags `preview`, `demo`, `read_only`; normal auth responses omit default false flags. Login and rotation wrap the user in `{user}`, while `me` returns it directly. `ScoreResponse` includes identifiers, amount/currency/time, dispute status, probability, risk score, thresholds, version, exact decision strings, reasons, rules, feature contributions, and the human-review flag. `StoredTransaction` wraps the original transaction and score with nullable `evidence_reference`, `created_at`, and `updated_at`. `StoredEvidence` is `{packet, created_at}`; the packet includes source facts, timeline, checks, recommendation, model/risk fields, generator, and review and grounding flags. Metrics and metadata preserve their enums, nulls, arrays, and per-threshold numbers. [Response models](../backend/app/models/schemas.py#L16)
- **Error variants.** Explicit application failures normally use `{error: {code, message, request_id}}`; framework request-validation errors add `fields` of `{location, message}` and return `invalid_request`. Feature validation raised in the score route also returns 422, but with `request_failed` and no `fields`. The mappings include `authentication_required` (401), `csrf_failed` or `forbidden` (403), `rate_limited` (429), and `internal_error` (500). Readiness 503, hosted write rejection `{error: {message}}`, and framework-generated 404/405 are separate behaviors. Preserve `Retry-After` and `X-Request-ID` where currently emitted, and baseline errors per route rather than assuming one universal shape. [Error handlers](../backend/app/main.py#L74) · [Hosted response](../backend/app/hosted.py#L14)
- **Browser behavior.** The client uses credentials, obtains a CSRF cookie and matching header, clears auth state on 401, reports 403, and reads validation `fields` and error `message`. It sends transaction and case IDs in paths, translates editor keys on score submission, consumes null values and enum strings, and reads readiness JSON even on 503. Its shared request path has a 10-second timeout; the separate readiness and CSRF calls do not use that wrapper. [Client](../frontend/src/lib/api.ts#L136) · [Auth state](../frontend/src/auth/AuthContext.tsx#L15)
- **List and storage behavior.** Queue filtering, sorting, paging, dashboard totals, and recent activity currently depend on the full array. Keep empty lists as `[]`, decimal probability units, date serialization, the 200 score replay behavior, and draft lookup by stored `evidence_reference`. Legacy routes remain available; the default browser cookie path `/api/v1` does not cover those aliases. [Queue](../frontend/src/pages/QueuePage.tsx#L50) · [Dashboard](../frontend/src/pages/DashboardPage.tsx#L78) · [Cookie path](../backend/app/config.py#L38)

**No silent contract changes.** Preserve published endpoints, shapes, status codes, validation behavior, cookie and guard behavior, and scoring results. Characterize legacy and hosted exceptions first. Tightening authorization, changing login CSRF requirements, replacing list contents with a single page, or changing scoring policy requires explicit approval. An unused client helper remains part of the backend baseline.

## 4. Database assessment

```mermaid
erDiagram
    USERS ||--o{ SESSIONS : "enforced foreign key"
    TRANSACTIONS ||..o| EVIDENCE_DRAFTS : "intended link, enforced in code only"
    USERS {
        integer id PK
        text username UK
        text password_hash
        text role
        text status
    }
    SESSIONS {
        text id PK
        text token_hash UK
        integer user_id FK
        text expires_at
        text last_seen_at
        text revoked_at
    }
    TRANSACTIONS {
        text transaction_id PK
        text transaction_payload
        text score_payload
        text evidence_case_id
        text created_at
        text updated_at
    }
    EVIDENCE_DRAFTS {
        text case_id PK
        text transaction_id
        text payload
        text created_at
    }
    SCHEMA_MIGRATIONS {
        integer version PK
        text name
        text applied_at
    }
```

| Table | Rows and constraints | Indexes and access patterns |
| --- | --- | --- |
| `transactions` | Text ID primary key. Required input, score, and rule JSON as text; probability, derived risk score and decision; optional model version and evidence link; required timestamps as text. No database range/enum checks on score or decision. Merchant and payment time are inside JSON. | Primary-key lookups and index on `created_at`. The list scans all rows ordered by `created_at DESC, transaction_id`. Writes use an upsert. [Schema](../backend/app/models/db.py#L36) · [Writes](../backend/app/models/db.py#L143) · [Reads](../backend/app/models/db.py#L188) |
| `evidence_drafts` | Text case ID primary key, nullable `transaction_id`, required packet JSON and timestamp. Code uses transaction ID as the case ID and updates the transaction’s back-reference. The database has neither a foreign key nor a unique constraint on `transaction_id`. | Case primary key and nonunique `transaction_id` index. Re-drafting replaces the packet and `created_at`. The original migration can add `transaction_id` to a legacy table without backfilling it. [Schema](../backend/app/models/db.py#L56) · [Persistence](../backend/app/models/db.py#L241) |
| `users` | Integer ID, case-insensitive unique username, required password hash, checked role (`ANALYST`, `ADMIN`) and status (`ACTIVE`, `DISABLED`), and creation, update, and optional last-login times. | Unique username constraint plus another explicit case-insensitive unique index; both exist on a fresh schema. [Schema](../backend/app/models/db.py#L73) · [User operations](../backend/app/models/db.py#L297) |
| `sessions` | Text ID, unique token hash, user FK with cascade deletion, issue/expiry/last-seen times, and optional revocation time. | Indexes on `user_id` and `expires_at`; lookup by unique token hash joins the current user. Every successful standard session check writes `last_seen_at`. Expired and revoked records have no scheduled cleanup. [Schema](../backend/app/models/db.py#L91) · [Session operations](../backend/app/models/db.py#L364) |
| `schema_migrations` | Integer version primary key, name, and applied time. Three additive migration steps cover base storage, users, and sessions. | Applied versions are read on every initialization. No migration lock, schema verification, or rollback commands are provided. [Migration runner](../backend/app/models/db.py#L109) |

**Transactions and concurrency.** Connections enable foreign keys and wait up to five seconds for SQLite locks. The connection context manager handles transaction commit/rollback but does not explicitly close the connection. Initialization runs at startup, readiness, and the beginning of storage helpers, so a read may open a separate connection and check migrations first. There is no configured WAL mode or connection pool in this module. Per-call commits cannot make a workflow atomic when several helper calls participate. SQLite's single-writer model and per-request session updates add contention before the database becomes large. [Connections and migrations](../backend/app/models/db.py#L24) · [Readiness](../backend/app/api/routes_system.py#L30) · [Python connection context](https://docs.python.org/3.11/library/sqlite3.html#how-to-use-the-connection-context-manager) · [SQLite isolation](https://www.sqlite.org/isolation.html)

**Migration recommendation.** First put transactions, evidence, and session persistence behind small repository interfaces and let a unit of work own each commit. A unit of work is the point where all writes for one action either succeed together or are undone. Keep the existing SQLite implementation as the first adapter. Then introduce PostgreSQL with SQLAlchemy Core and Alembic after the compatibility suite can exercise both databases. Start with a small pool sized across all worker processes and measure actual use. Use timezone-aware database timestamps with explicit UTC serialization, preserve original JSON round trips and `ulb-v1` numbers, and add merchant/time query columns and indexes. Review Alembic migrations manually. Rehearse the move from a private snapshot, check row counts and content digests without logging row contents, preserve IDs and sequences, and reconcile legacy evidence links before enforcing new relationships. Keep local and hosted demo databases separate from authenticated data. [SQLAlchemy pooling](https://docs.sqlalchemy.org/en/20/core/pooling.html) · [Alembic migration review](https://alembic.sqlalchemy.org/en/latest/autogenerate.html)

## 5. Security assessment

| Area | Existing protections and remaining concerns |
| --- | --- |
| Authentication | Argon2id password hashing and a dummy hash for missing or disabled users limit enumeration through credential messages. Operator commands prompt for passwords, and no default administrator is seeded. Login updates the session and last-login time in separate operations. The password-reset command also updates the password and revokes sessions separately. [Passwords](../backend/app/security/passwords.py#L1) · [Login](../backend/app/api/routes_auth.py#L34) · [Admin creation](../backend/create_admin.py#L13) · [Password reset](../backend/reset_admin_password.py#L45) |
| Authorization | Both roles can use the current protected business endpoints. The role dependency exists but is unused by those routes. Transactions and evidence have no ownership or workspace fields. This is acceptable only for an explicitly shared analyst workspace with authorized users. Define record scope before any multi-customer use. [Role dependency](../backend/app/security/dependencies.py#L85) · [Protected routes](../backend/app/api/routes_score.py#L23) · [Evidence schema](../backend/app/models/db.py#L36) |
| Sessions | Opaque random tokens, SHA-256 hashes in storage, active-user checks, expiry and revocation, and cookie rotation. Defaults are eight hours absolute and 30 minutes idle. Concurrent touch/rotation and cleanup are untested. Cookie expiry and database expiry are separate controls. [Session issuance](../backend/app/security/sessions.py#L15) · [Session checks](../backend/app/security/dependencies.py#L49) · [Defaults](../backend/app/config.py#L38) |
| Cookies, CSRF, and CORS | Session cookie is HttpOnly. Defaults are `SameSite=Lax`, `Secure=false` for local use, and `/api/v1` path. Login with no session cookie skips CSRF verification even though the current browser client sends a token. The token is matched by constant-time comparison but is not bound to the session. CORS uses an explicit credentialed allowlist by default. Require a reviewed HTTPS cookie profile and origin boundary before hosting authenticated data. Approve any changed authentication or CSRF contract first. [Cookies](../backend/app/security/sessions.py#L42) · [CSRF](../backend/app/security/csrf.py#L15) · [CORS](../backend/app/main.py#L33) · [OWASP CSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) |
| Rate limiting | The login limiter uses client address and normalized username, a time window, and a process-local lock. The allow check and failure recording are separate, counters are not shared between workers, and expired keys are not removed globally. Scoring and drafting have no route quotas. Make the limiter atomic and bound memory; move it to shared storage when multiple workers require common limits. [Login key and checks](../backend/app/api/routes_auth.py#L35) · [Limiter](../backend/app/security/rate_limit.py#L11) |
| Validation and SQL | Pydantic enforces core amount/time fields, and model features are checked for required finite numbers. Transaction extras are accepted and persisted. Several IDs, optional fields, and body sizes have no application-level limits. SQL uses bound parameters for user-supplied values in the inspected queries. Keep binding when changing databases. Validate new field limits against existing clients before enforcement. [Transaction model](../backend/app/models/schemas.py#L41) · [Feature transformer](../backend/app/ml/features.py#L21) · [Bound queries](../backend/app/models/db.py#L188) |
| Secrets and privacy | Provider use is explicitly enabled through configuration and the SDK resolves its credential separately. The example environment file contains defaults. Raw transaction JSON and fallback drafts may retain identifiers or extra data. No retention policy, application-level encryption, or access audit trail is implemented. Logs include request paths and scoring IDs. Restrict data accepted in future integrations, minimize provider disclosure, and keep logs free of personal data, passwords, and tokens. [Provider client](../backend/app/evidence/agent.py#L65) · [Fallback template](../backend/app/evidence/templates.py#L10) · [Request logs](../backend/app/main.py#L55) · [Scoring logs](../backend/app/api/routes_score.py#L108) |
| Environment boundaries | Local preview identity requires a mode flag, loopback client and host, and the exact UI origin. Hosted read-only enforcement is applied by its entry point, with a separate synthetic database path. Normal application startup and the demo boundary should be characterized together in tests before broadening deployment options. [Mode config](../backend/app/config.py#L18) · [Preview identity](../backend/app/security/dependencies.py#L26) · [Hosted app](../backend/app/hosted.py#L10) |

Security findings below are based on source review. No exploit reproduction, destructive access, secret inspection, or production probing was performed.

## 6. Machine learning and fraud engine assessment

**What is in place.** Data validation checks expected columns, numeric inputs, labels, and quality summaries. Training orders by elapsed time and aims for 70% training, 15% validation, and 15% test. LightGBM uses class weighting and validation early stopping. The last 20% of the training partition is used to fit optional logistic calibration; calibration is retained only when it improves validation Brier score, a measure of how close predicted probabilities are to outcomes. Validation sets the highest review threshold meeting the recall target and a higher block threshold minimizing the configured 25:1 missed-fraud to false-alert cost. The final test partition produces ROC-AUC, average precision labeled PR-AUC, precision, recall, F1, confusion counts, error rates, and cost/curve data. These measurements evaluate probability cutoffs, not the full merchant-rule decision policy. [Validation](../backend/training/validation.py#L66) · [Training](../backend/training/train.py#L74) · [Calibration and reporting](../backend/training/train.py#L112) · [Thresholds](../backend/app/risk/decision.py#L45) · [Metrics](../backend/app/risk/evaluation.py#L25)

**Verified duplicate-boundary defect.** The splitter finds a group position in cumulative row counts, then treats the position as a row offset. Stable sorting only by time also does not guarantee identical rows at the same timestamp are adjacent. A 15-row synthetic check produced 8/2/5 rows and spread one group of four identical examples across all three partitions (1/2/1). The calibration tail is sliced by row offset as well. The checked-in metrics report 198,650/42,539/43,618 rows; this audit does not establish whether those exact historical partitions contained overlapping duplicates. Treat the report as historical until rerun after an approved split correction. [Splitter](../backend/training/splitting.py#L42) · [Calibration cut](../backend/training/train.py#L149) · [Existing evaluation](metrics.md#held-out-test-metrics)

**Runtime contract.** Training and inference share `ulb-v1` column order (`Time`, `V1`–`V28`, `Amount`). `Time` is elapsed seconds for the source dataset, independent of the timezone-aware payment timestamp; inference supplies model `Amount` from the API amount. Real scoring fails with 503 when the classifier cannot load. SHA-256, feature/version checks, and sidecar validation catch incompatibilities; a digest stored beside the model is not independent proof of a trusted publisher. Load only artifacts from a trusted, controlled source, and plan a signed or otherwise verified release manifest and safer model serialization. [Features](../backend/app/ml/features.py#L13) · [Loader](../backend/app/risk/classifier.py#L58) · [Python pickle warning](https://docs.python.org/3.11/library/pickle.html)

**Policy and release gaps.** Runtime checks the block threshold first, then merchant rule flags, then the review threshold. A rule flag alone yields `REVIEW`. Velocity uses the current merchant and ten-minute event window; the amount deviation uses all already-stored amounts for the merchant without an event-time cutoff in real mode, so backdated scoring may include later events. The passed `rule_signal` is unused by LightGBM, and top features currently come from rule/model explanations rather than SHAP. The active thresholds are independently reread from the metrics file while model metadata comes from the loaded sidecar. The offline `--demo` command may also write synthetic-trained files with the real model label and default output paths when it falls back to generated data. The hosted scenario scorer is a separate path. Preserve current live results during backend refactoring, and obtain explicit approval before applying threshold, split, training, or event-time behavior changes. [Decision order](../backend/app/risk/decision.py#L86) · [Rules](../backend/app/risk/rules.py#L35) · [Classifier](../backend/app/risk/classifier.py#L113) · [Explanations](../backend/app/risk/explain.py#L8) · [Threshold reads](../backend/app/api/routes_score.py#L31) · [Training paths](../backend/training/train.py#L55) · [Train status](../backend/training/train.py#L230)

## 7. Evidence generation assessment

1. `POST /evidence` accepts only a transaction ID. The route loads the stored transaction and rejects missing or undisputed records. It uses the local template in demo mode, or the optional provider in normal mode. The response attaches the existing decision and score so generated text does not supply the authoritative risk values. [Evidence route](../backend/app/api/routes_evidence.py#L20)
2. The provider receives selected fields from the stored transaction. Customer, device, and card identifier fields are filtered out. Merchant and transaction IDs, time, amount, location fields, and model inputs can still be sent. Review provider processing and retention before enabling it with real records. The deterministic draft uses stored fields, including permitted identifiers, without any provider call. [External field allowlist](../backend/app/evidence/agent.py#L16) · [Template](../backend/app/evidence/templates.py#L10)
3. The validator checks that the structured facts and timeline exactly match included source values, checks citations, and requires human approval and grounding flags. It does not substantiate free-text summary, controls, or recommendations, and can accept packets without substantive cited facts. Provider/parsing/validation errors fall back after two attempts, but no route-specific time budget or fallback reason is recorded. [Grounding](../backend/app/evidence/agent.py#L37) · [Provider and fallback](../backend/app/evidence/agent.py#L65)
4. A draft upsert and its link commit separately. There is one replaceable packet per case, no revisions, and no workflow state for an analyst’s approval. That is consistent with the current draft interface. Keep the human-review flags and all external financial or dispute actions out of the service. Start with atomic persistence and a bounded provider deadline. Consider a queue only when measured provider latency or retries justify it. Any visible pending-job or approval workflow is blocked by the frontend freeze until explicitly approved. [Persistence](../backend/app/models/db.py#L241) · [Human review fields](../backend/app/models/schemas.py#L113)

## 8. Performance and scalability assessment

| Concern | Current limit and practical next step |
| --- | --- |
| Scoring history | Every new score reconstructs every transaction and stored score, sorts transaction inputs, and then filters merchant history in Python. Preserve behavior first with merchant-scoped reads. Add explicitly indexed merchant/time access and event-time corrections only after policy review; verify history windows and output parity with fixtures. [History query](../backend/app/models/db.py#L211) · [Rules](../backend/app/risk/rules.py#L35) |
| Queue and pagination | The whole serialized queue is returned and searched/paged by the console. Select only serialized score fields internally, preserve ordering, and measure payload size. Introduce a separate cursor-based endpoint only for new clients. Sending a page to the frozen UI would undercount dashboard totals and hide matching transactions. [Queue API](../backend/app/api/routes_score.py#L123) · [Frontend pagination](../frontend/src/pages/QueuePage.tsx#L50) |
| SQLite and connection pooling | SQLite is suitable for the single demo process. Target PostgreSQL only for the authenticated service once contract and transaction tests exist. Reuse connections through a small pool and use query plans before adding indexes; avoid speculative indexes that slow inserts. [SQLite open](../backend/app/models/db.py#L24) · [SQLAlchemy pooling](https://docs.sqlalchemy.org/en/20/core/pooling.html) |
| Concurrent writes and retries | Make score insertion conflict-safe at the database constraint and compare the winning canonical request before returning the response. A single successful owner prevents duplicates and prevents a replay from recalculating a historical result. Commit draft and link together. For new machine clients, add bounded ingestion batches and explicit per-record results in a separate contract. The current console continues making one score request per submission. [Score replay](../backend/app/api/routes_score.py#L94) · [Upsert](../backend/app/models/db.py#L143) · [PostgreSQL conflict handling](https://www.postgresql.org/docs/current/sql-insert.html) |
| Redis | Shared atomic counters solve the verified per-process limiter issue when scaling to more workers. Consider caching immutable, versioned metrics and metadata only after measuring file or database overhead. Avoid caching live session or decision state without a defined invalidation and revocation policy. Choose explicit behavior for cache downtime. [Limiter](../backend/app/security/rate_limit.py#L11) · [Metrics reads](../backend/app/api/routes_metrics.py#L17) |
| Background work and Celery | External evidence generation holds a request worker while it waits. Add deadlines first. A durable database job or lightweight worker may suffice for internal reprocessing. Use Celery only if retries, routing, or throughput require it. Workers need duplicate-safe writes, bounded retries, and monitoring. Keep existing synchronous response semantics. [Evidence call](../backend/app/evidence/agent.py#L80) · [Celery task behavior](https://docs.celeryq.dev/en/stable/userguide/tasks.html) |
| Measurement | No load benchmark was run. Establish request volume, p50/p95/p99 latency, wait time for the database, error rates, provider latency, and queue payload size against synthetic test data. Test one process and several workers before choosing pool sizes, concurrency, or capacity targets. |

## 9. Testing assessment

Executed `python -m pytest -p no:cacheprovider backend/tests` with the repository virtual environment, a temporary database path, a deliberately absent model path and sidecar, and demo and external provider use disabled. Existing integration tests supply an isolated SQLite database and a model stub where needed. The actual run used Python 3.11.15 and pytest 9.1.1. **42 passed, zero failures, skips, or errors reported.** This validates the existing suite, including the demo seed unit/integration test, and does not establish performance or production behavior. No frontend build or tests were run because they are outside this audit and can write generated files.

| Existing test module | Cases | Coverage |
| --- | ---: | --- |
| [`test_api.py`](../backend/tests/test_api.py#L52) | 2 | Authenticated scoring and persistence, health/metadata, draft read and write, structured malformed request. Uses a model stub. |
| [`test_auth.py`](../backend/tests/test_auth.py#L43) | 17 | Passwords, login, identity, rotation, token storage, idle and absolute expiry, logout, auth requirements, both roles, CSRF, limit behavior, and CORS. Includes parametrized cases. |
| [`test_database.py`](../backend/tests/test_database.py#L37) | 2 | Round trips and repeatable schema initialization. |
| [`test_classifier.py`](../backend/tests/test_classifier.py#L13) | 2 | Missing and legacy artifact rejection. |
| [`test_decision.py`](../backend/tests/test_decision.py#L7), [`test_rules.py`](../backend/tests/test_rules.py#L20), [`test_explain.py`](../backend/tests/test_explain.py#L7) | 7 | Decision order, relative cost, merchant velocity, amount deviation, and explanations. |
| [`test_features.py`](../backend/tests/test_features.py#L24) | 3 | Shared ordering and units, missing fields, invalid values. |
| [`test_training_pipeline.py`](../backend/tests/test_training_pipeline.py#L29) | 4 | Dataset validation, one split fixture, ordered thresholds, and artifact sidecar compatibility. Does not train and validate the real dataset. |
| [`test_evidence_agent.py`](../backend/tests/test_evidence_agent.py#L30) | 4 | Exact fallback values, two malformed provider responses, removal of direct identifiers. Uses a fake client. |
| [`test_demo.py`](../backend/tests/test_demo.py#L5) | 1 | Repeatable seed, linked drafts, and evaluated synthetic outcomes. No hosted ASGI integration assertion. |
| [`conftest.py`](../backend/tests/conftest.py#L1) | — | Adds backend import path for repository-root execution. |

**Priority gaps.** Add contract tests for every registered method and alias, auth and demo modes, content types, headers, and each error variant. Add synchronized same-ID submissions with equal and unequal payloads, draft-link failure injection, and concurrent session rotation and password reset. Cover real PostgreSQL parity and migration rehearsal on ephemeral data. Add temporal tests for interleaved duplicates, tied timestamps and backdated scoring. Test metric provenance and threshold ordering with mismatched bundles, invalid probabilities, and isolated smoke-training outputs. Add hosted public-read/write-denial coverage, role and scope negative tests, secure cookie and proxy tests, malformed oversized inputs, provider timeout and free-text review cases, and representative load tests. Missing tests describe work for later phases, not additional results from this audit.

## 10. Deployment assessment

- **Checked-in hosted setup.** Render defines one free Docker web service and checks `/api/v1/system/readiness`. The Docker build uses Node 22 with `npm ci`, builds the existing frontend with the same-origin `/api/v1` base, copies its output to the Python 3.11 image, and runs Uvicorn as a non-root user on `$PORT`. `.dockerignore` explicitly limits files. The hosted app starts with demo mode required, seeds a separate SQLite file, serves the static frontend, and denies write methods. No persistent disk or production service appears in this Blueprint. Free Render storage is ephemeral, and the service can sleep when idle. No actual Render settings, logs, traffic, or database were accessed during this audit. [Render](../render.yaml#L1) · [Docker](../Dockerfile#L1) · [Build context](../.dockerignore#L1) · [Hosted entry point](../backend/app/hosted.py#L10) · [Render free service limits](https://render.com/docs/free)
- **Local setup and environment.** Windows and Bash launchers run the main API with reload on loopback and start Vite separately. Runtime values are read from the process environment; the example file documents options and is not loaded by those launchers. Relevant groups are mode flags (`SENTINEL_LOCAL_PREVIEW`, `SENTINEL_DEMO_DATA`, `SENTINEL_HOSTED_DEMO`), data and model paths (`SENTINEL_DATABASE_PATH`, `SENTINEL_DATA_PATH`, `SENTINEL_ARTIFACT_DIR`, `SENTINEL_MODEL_PATH`, `SENTINEL_MODEL_METADATA_PATH`, `SENTINEL_MODEL_VERSION`, `SENTINEL_METRICS_PATH`, `SENTINEL_METRICS_MARKDOWN_PATH`), `SENTINEL_RANDOM_SEED`, `SENTINEL_REVIEW_TARGET_RECALL`, CORS and cookie settings, session time limits, login limit settings, and the optional provider enable/model settings. The provider SDK handles its credential. The frontend build can use `VITE_API_BASE`. Normal, local synthetic, and hosted synthetic databases use distinct paths by default. Treat the hosted demo and authenticated deployment as separate profiles with startup assertions and separate secrets and stores. [Config](../backend/app/config.py#L8) · [Example settings](../backend/.env.example#L1) · [Windows launcher](../scripts/run_local.ps1#L1) · [Bash launcher](../scripts/run_local.sh#L1) · [Provider gate](../backend/app/evidence/agent.py#L65)
- **Builds and operational visibility.** Python dependencies use lower bounds without a resolved lock, base image tags are mutable, and the hosted image installs training and test dependencies. Git contains a platform deployment definition and Dockerfile, with no checked-in CI workflow. Request timing and scoring messages go to application logs, with no app-provided metrics, traces, alerting, audit ledger, or tested restore procedure. Build with resolved dependencies and pinned images, run compatibility and migration checks before release, and record deploy and artifact versions. Provide a production readiness check with a bounded storage probe after migrations are moved out of requests; preserve the existing readiness response used by the frontend and Render. [Dependencies](../backend/requirements.txt#L1) · [Project config](../backend/pyproject.toml#L1) · [Image](../Dockerfile#L9) · [Logging](../backend/app/main.py#L55) · [Readiness](../backend/app/api/routes_system.py#L30)

## 11. Prioritized findings

**Severity.** Critical means an immediate, verified severe production impact. High covers data correctness, access, or release risks that should block authenticated production use. Medium covers material operational risks or scaling constraints. Low covers cleanup or avoidable complexity. No Critical finding was confirmed within this scope. *Source* means the mechanism was verified in the code; it does not assert a production incident. *Conditional* means the impact requires the named deployment or data condition.

| ID | Severity and verification | Finding and impact | Evidence |
| --- | --- | --- | --- |
| H1 | High · Source | Duplicate scoring checks and writes are separate. Concurrent distinct payloads for one ID can pass the check, with the upsert overwriting the winning stored payload and score. | [Check](../backend/app/api/routes_score.py#L96) · [Upsert](../backend/app/models/db.py#L143) |
| H2 | High · Source | Draft and transaction link commit separately, and the link has no database constraint. One failure can leave a draft without the pointer the console expects. | [Route](../backend/app/api/routes_evidence.py#L44) · [Schema](../backend/app/models/db.py#L36) · [Writes](../backend/app/models/db.py#L241) |
| H3 | High · Verified on synthetic data | The splitter leaks duplicate examples across evaluation partitions in the verified synthetic case. Existing published scores were not rerun. | [Splitter](../backend/training/splitting.py#L42) · [Existing test](../backend/tests/test_training_pipeline.py#L37) |
| H4 | High · Source | The loaded model and independently read thresholds can disagree. Training can leave a mixture of file versions, and synthetic smoke training can publish under the default real-model label. | [Thresholds](../backend/app/api/routes_score.py#L31) · [Loader and save](../backend/app/risk/classifier.py#L58) · [Training](../backend/training/train.py#L230) |
| H5 | High · Conditional on artifact supply | A writable or untrusted model and sidecar cannot be trusted solely on their matching hash. Pickle deserialization requires trust in release inputs. | [Deserialize](../backend/app/risk/classifier.py#L67) · [Python pickle warning](https://docs.python.org/3.11/library/pickle.html) |
| H6 | High · Conditional on authenticated hosting or multiple customer scopes | Whole-workspace record access and local cookie defaults need an explicit production boundary. There is no per-record authorization or separate tenant ID today. | [Guard](../backend/app/security/dependencies.py#L40) · [Cookies](../backend/app/config.py#L38) · [Schema](../backend/app/models/db.py#L36) |
| H7 | High · Conditional on provider use | A draft can present unverified narrative under a successful grounding flag. Live provider use also transmits selected transaction attributes. Establish trust, review, and minimization before enabling it with real data. | [Allowlist and validation](../backend/app/evidence/agent.py#L16) · [Provider call](../backend/app/evidence/agent.py#L80) |
| M1 | Medium · Source | Whole-history scoring and unbounded queue reads grow with stored data. Neither the server nor its current indexes can target a merchant/time window without a schema or query change. | [Queries](../backend/app/models/db.py#L211) · [Rules](../backend/app/risk/rules.py#L35) |
| M2 | Medium · Source | Frequent migration checks, per-read session writes, and multiple commits add lock contention. Session rotation, password reset and login can fail partway. | [Init](../backend/app/models/db.py#L116) · [Session touch](../backend/app/security/dependencies.py#L73) · [Rotate](../backend/app/api/routes_auth.py#L75) · [Reset](../backend/reset_admin_password.py#L45) |
| M3 | Medium · Source | Login limiting is per process and split into check and record operations. Unused keys are retained, and sustained multi-worker use has no shared protection. | [Limiter](../backend/app/security/rate_limit.py#L11) · [Login](../backend/app/api/routes_auth.py#L35) |
| M4 | Medium · Source | Default CSRF protections depend on session cookies and mode; cookie-less login is outside the token check. Broad transaction extras and missing quotas leave weak input and resource boundaries for a public authenticated service. | [CSRF](../backend/app/security/csrf.py#L36) · [Transaction schema](../backend/app/models/schemas.py#L41) |
| M5 | Medium · Source | The live amount signal can use later transactions for a backdated payment. Validation and test reports measure a probability threshold rather than the complete rules-based decision path. | [Rules](../backend/app/risk/rules.py#L35) · [Evaluation](../backend/app/risk/evaluation.py#L25) |
| M6 | Medium · Source | Synchronous drafting has no application-specific timeout or fallback telemetry. The browser can stop waiting before the service finishes. | [Draft call](../backend/app/evidence/agent.py#L80) · [Client timeout](../frontend/src/lib/api.ts#L158) |
| M7 | Medium · Source | Request logs are not a durable, access-controlled audit trail. The repository has no restore exercise, hardened production profile, or repeatable CI release evidence. | [Request logs](../backend/app/main.py#L55) · [Blueprint](../render.yaml#L1) · [Dependencies](../backend/requirements.txt#L1) |
| L1 | Low · Source | Duplicated username index, repeated threshold parsing, and coupling from readiness to the score router add upkeep. The unused rule signal and extra DataFrame construction make inference harder to explain without improving it. | [User index](../backend/app/models/db.py#L73) · [Threshold parsing](../backend/app/api/routes_score.py#L31) · [Readiness import](../backend/app/api/routes_system.py#L8) · [Inference](../backend/app/risk/classifier.py#L106) |

## 12. Target backend architecture

Keep **one deployable backend with clear domain boundaries**. This is a modular monolith: transactions, identity, evidence, and scoring each own their rules, and the API ties them together. It avoids network and operational overhead until workloads demonstrate a need for separate processes.

```mermaid
flowchart LR
    UI[Frozen frontend] --> V1[Existing v1 routes and aliases]
    V1 --> Services[Application services]
    Services --> Domain[Identity, transactions, scoring, evidence]
    Domain --> Ports[Storage and provider interfaces]
    Ports --> SQLite[SQLite for demo and local use]
    Ports --> PG[PostgreSQL for authenticated service]
    Domain --> Release[Validated model release bundle]
    Ports -. when justified .-> Queue[Durable jobs and worker]
    Services --> Signals[Audit events and operational metrics]
```

Keep Pydantic request/response models at the HTTP boundary. Application services own one transaction per accepted action and receive storage, clock, model, and provider interfaces. SQLite and PostgreSQL adapters reconstruct the same response. The trained scoring bundle is a release unit containing model, calibrator, feature contract, thresholds, and evaluation provenance. Keep the hosted demo’s entry point and isolated seeded dataset. Add a job worker, Redis, and ingestion endpoints only for measured needs. Preserve the frontend API. PostgreSQL does not resolve duplicated writes on its own; constraints and transaction boundaries do.

## 13. Prioritized backend roadmap

R1 is the proposed implementation scope for Phase 2. R2 through R13 are later proposals. File lists show likely touchpoints. Paths described as new are proposed. Establish compatibility tests before changing persistence, and collect baseline measurements before deciding on Redis or workers. Keep operational documentation and audit events small enough to maintain with one backend team.

### R1. Backend architecture and database foundation · first

- **Problem and approach.** Scoring and evidence actions perform several storage steps that can race or partially succeed. Extract those two workflows into a small application service layer. Give each accepted write one SQLite transaction and let an existing transaction ID resolve to one persisted result. Make connection ownership explicit. Preserve the existing scorer, thresholds, templates, and public models.
- **Files and dependencies.** Start with `backend/app/models/db.py`, `backend/app/api/routes_score.py`, `backend/app/api/routes_evidence.py`, and new `backend/app/services/scoring.py` and `backend/app/services/evidence.py`. Extend `backend/tests/test_api.py`, `backend/tests/test_database.py`, `backend/tests/test_evidence_agent.py`, and `backend/tests/test_demo.py`. Capture contract fixtures before moving code. Use SQLite and existing Python dependencies.
- **Security and API.** Preserve authorization, hosted method restrictions, and stored results. Avoid holding a database write lock while waiting on the provider. Return the saved result for an identical replay and apply the existing 409 format to a different payload once the winning record is known.
- **Acceptance and rollback.** Existing tests and compatibility fixtures pass. Concurrent identical writes converge on the same persisted result. Forced failure leaves no partially accepted write. Revert the service wiring and retain the existing SQLite file format. Any proposed schema addition needs a backup and downgrade rehearsal.
- **Frontend freeze.** Compatible.

### R2. PostgreSQL and database migrations · after R1

- **Problem and approach.** SQLite serializes writers. PostgreSQL gives the authenticated service concurrent write capacity and managed backups. Add a SQLAlchemy adapter and Alembic revisions. Exercise both storage adapters while the demo stays on a separate SQLite file.
- **Files and dependencies.** Plan changes in `backend/app/config.py`, `backend/app/models/db.py`, `backend/requirements.txt`, and `backend/tests/test_database.py`. Add `backend/app/storage/postgres.py`, `backend/alembic.ini`, `backend/migrations/`, and `backend/tests/test_storage_parity.py`. Depends on R1 and a staging database with a least-privilege runtime account and a distinct migration account.
- **Security and API.** Keep credentials in deployment secrets, require encrypted connections, and preserve IDs, timestamps, serialized fields, indexes used by list queries, and lookup semantics. Check for orphan references before adding stricter foreign keys. Decide with the owner how to handle outstanding login sessions before moving identity data.
- **Acceptance and rollback.** Run migrations against an empty database and a sanitized copy. Verify row counts, key sets, referential integrity, representative response parity, concurrent writes, and backup restoration. Keep SQLite as a recoverable snapshot. After accepting PostgreSQL writes, use a forward fix or reconcile and replay those writes before returning to SQLite.
- **Frontend freeze.** Compatible if identity and response parity hold. A forced session reset requires approval for the user-facing change.

### R3. Authentication and role-based authorization · after contract capture

- **Problem and approach.** The local experience can bypass sign-in, and current admin checks offer little room to separate investigators from maintainers. Define a small permission matrix, keep demo identity read-only, and explicitly configure the authenticated service to require sign-in. Extend existing session and password primitives before considering an external identity provider.
- **Files and dependencies.** Review `backend/app/config.py`, `backend/app/api/routes_auth.py`, `backend/app/security/dependencies.py`, `backend/app/security/sessions.py`, `backend/app/security/csrf.py`, `backend/app/models/db.py`, `backend/.env.example`, and `backend/tests/test_auth.py`. Coordinate role persistence with R2 and privileged-action event recording with R9.
- **Security and API.** Test cookie attributes, rotation, revocation, and CSRF on all affected writes. Keep current login routes, cookies, and response models. Any new denial or redirect on an existing flow needs explicit behavioral approval.
- **Acceptance and rollback.** Verify the matrix across signed-out users, each role, expiry, revocation, and the hosted demo. Roll back permission mapping to the previous authenticated rules with the demo guard and session revocation intact.
- **Frontend freeze.** Backend-only permission foundations can be built compatibly. Role controls in the UI and forced sign-in changes to a frozen experience are blocked pending explicit approval.

### R4. Transaction ingestion and idempotency · after R1

- **Problem and approach.** Existing scoring is one transaction per request. A selective batch API could help a trusted importer. Give retries a stable result with a unique, scoped idempotency key and a payload fingerprint, plus explicit per-item outcomes for batch calls.
- **Files and dependencies.** Use `backend/app/models/db.py`, `backend/app/models/schemas.py`, `backend/app/main.py`, proposed `backend/app/api/routes_ingestion.py`, and `backend/tests/test_ingestion.py`. Depends on R1 atomic writes, R3 service permissions, and an agreed ID namespace. Use R2 constraints for multi-instance production.
- **Security and API.** Bound item count and total body size, validate every item, restrict the route to approved callers, and apply rate limits. Keep the existing score route and its duplicate semantics. Document conflict and retry semantics on the new API.
- **Acceptance and rollback.** Concurrent replays create one accepted record per key. A changed payload using the same key receives the documented conflict. Partial failure and retry preserve order and results. Disable the new route and retain imported rows and idempotency records for reconciliation.
- **Frontend freeze.** Compatible as an additive backend API. A bulk-upload UI is blocked pending explicit approval.

### R5. Redis and caching · conditional

- **Problem and approach.** Process-local throttling does not share counts across replicas. Add Redis for shared rate limits when deploying multiple replicas. Consider a short-lived cache only for measured, costly reads such as model metrics, keyed by release and data scope. PostgreSQL remains the operational record.
- **Files and dependencies.** Change `backend/app/security/rate_limit.py`, `backend/app/config.py`, `backend/app/api/routes_metrics.py`, `backend/requirements.txt`, and `backend/tests/test_auth.py`. Add `backend/tests/test_rate_limit.py`. Depends on replica plans, R10 metrics, and R11 measurements for caching.
- **Security and API.** Use a private, authenticated, encrypted connection and keep raw user identifiers and transaction bodies out of keys and values. Define failure behavior for the login limiter before release. Preserve current successful responses and 429 format.
- **Acceptance and rollback.** Prove a single limit across two app instances, expiry, relevant release invalidation, and safe behavior during loss of Redis. Turn off the response cache independently. Reduce replica count before returning to the local limiter.
- **Frontend freeze.** Compatible.

### R6. Background jobs and asynchronous processing · conditional

- **Problem and approach.** Optional provider drafting keeps a request occupied. If measurements justify it, add a durable queue and a Celery worker for a separately authorized job API. Persist job state with scoped ownership, retry limits and a unique action key. Preserve the existing synchronous draft route.
- **Files and dependencies.** Extend `backend/app/evidence/agent.py`, `backend/app/config.py`, `backend/requirements.txt`, and storage. Add `backend/app/jobs/evidence.py`, `backend/app/api/routes_jobs.py`, `backend/tests/test_evidence_jobs.py`, and a staging worker definition under `deploy/`. Depends on R2 durable storage, R3 authorization, R9 lifecycle events, and a managed broker. R5 can supply Redis if broker durability and isolation meet requirements.
- **Security and API.** Send record IDs through the queue, load authorized data in the worker, and maintain provider privacy controls. Keep existing success and fallback behavior. Any new job state and polling semantics belong to additive endpoints.
- **Acceptance and rollback.** Simulate timeouts, retries, worker restarts, duplicate delivery, and unavailable brokers. Require one durable result for a retried job. Disable new submissions, drain or cancel outstanding jobs with a retained status, then stop the worker.
- **Frontend freeze.** Compatible as a separate API. Replacing the draft action with polling, progress, or cancellation in the existing UI is blocked pending explicit approval.

### R7. Fraud investigation case management · after permissions

- **Problem and approach.** Transaction results and drafts exist without a formal investigation lifecycle. Add backend records for case ownership, status, notes, and links to scored transactions. Define valid status transitions and guard against two reviewers overwriting each other.
- **Files and dependencies.** Add `backend/app/api/routes_cases.py`, `backend/app/services/cases.py`, migration files under `backend/migrations/`, and `backend/tests/test_cases.py`. Extend `backend/app/main.py`, `backend/app/models/schemas.py`, and policy in `backend/app/security/dependencies.py`. Depends on R2, R3, and R9.
- **Security and API.** Scope access to cases and note history. Limit sensitive data and retain a record of changes. Use new endpoints with explicit permissions. Every disposition remains a human decision, with no automatic account, financial, or dispute action.
- **Acceptance and rollback.** Test permissions, transition rules, conflicting updates, audit events, and disabled demo writes. Disable the endpoints and keep existing case records readable through authorized operational tooling.
- **Frontend freeze.** Backend records and APIs are compatible. Case screens and navigation are blocked pending explicit approval.

### R8. Advanced fraud detection rules and model integrity · before policy rollout

- **Problem and approach.** Repair training split correctness before trusting future metrics. Validate a versioned bundle containing the model, feature names, calibration, thresholds, and evaluation information. Assess event-time rules in shadow mode, which records proposed decisions without applying them. Approve any rule or threshold changes separately.
- **Files and dependencies.** Review `backend/training/splitting.py`, `backend/training/train.py`, `backend/training/validation.py`, `backend/app/ml/features.py`, `backend/app/risk/classifier.py`, `backend/app/risk/rules.py`, `backend/app/risk/decision.py`, `backend/app/risk/evaluation.py`, `backend/tests/test_training_pipeline.py`, and `backend/tests/test_rules.py`. Depends on an approved representative dataset, reproducible releases, and agreement on evaluation criteria.
- **Security and API.** Verify integrity of trusted model artifacts before loading. Review drift and false positives, including review workload. Preserve scores, feature names, reasons, and decisions while shadowing. Any live change to scores or recommendations requires approval. Keep human review as the only decision point.
- **Acceptance and rollback.** Assert group disjointness, split reproducibility, no future-event use, calibration, and end-to-end decision parity for current-policy fixtures. Compare shadow decisions and review workload with the baseline before release. Roll back model, calibration, thresholds, and rules as one release.
- **Frontend freeze.** Compatible for offline correction, release validation, and shadowing. Any new user-visible rule display or decision behavior is blocked pending explicit approval.

### R9. Audit logging · before privileged operations

- **Problem and approach.** Request logs describe traffic. Add an append-only event record for privileged access and state changes. Record actor ID, action, target ID, outcome, time, and correlation ID, and write successful state-change events in the same database transaction.
- **Files and dependencies.** Add `backend/app/services/audit.py`, migrations under `backend/migrations/`, and `backend/tests/test_audit.py`. Connect `backend/app/api/routes_auth.py`, the R1 services, and subsequent ingestion and case services. Depends on agreed retention, access rules, and reliable actor identity.
- **Security and API.** Restrict audit reads and deletion, redact secrets and payment details, and record denied actions where relevant using a path that does not depend on successful writes. Preserve existing response bodies.
- **Acceptance and rollback.** Verify redaction, event ordering, access denial, and atomicity when event insertion fails. Retain event history if writers are rolled back. Keep write actions requiring audit disabled if durable recording fails.
- **Frontend freeze.** Compatible. An end-user audit browser is blocked pending explicit approval.

### R10. Monitoring and observability · establish early baselines

- **Problem and approach.** Request logs alone cannot separate database contention, slow inference, and provider failures. Add structured logs and bounded-cardinality metrics for route latency, errors, database lock and pool wait time, model readiness, and provider fallbacks. Add traces if metrics leave a diagnostic gap.
- **Files and dependencies.** Extend `backend/app/main.py`, `backend/app/api/routes_system.py`, `backend/app/config.py`, and add `backend/app/telemetry.py` and `backend/tests/test_telemetry.py`. Use existing logging plus a Prometheus-compatible exporter or OpenTelemetry if staging supports it.
- **Security and API.** Keep identifiers, bodies, tokens, and full provider content out of telemetry. Restrict internal metrics access. Preserve the current health and readiness paths, statuses, and shapes.
- **Acceptance and rollback.** Inject a provider timeout and an unavailable model and confirm separate signals. Test redaction and a broken exporter. Disable export using a configuration switch and retain ordinary request logs.
- **Frontend freeze.** Compatible.

### R11. Performance and load testing · before choosing capacity

- **Problem and approach.** No measured capacity baseline exists. Use k6 or a small equivalent harness against isolated staging and synthetic data. Measure list reads, scoring contention, login, evidence with stubbed provider, and readiness. Compare SQLite and PostgreSQL and vary concurrency and worker count independently.
- **Files and dependencies.** Add `backend/load/sentinel.js` and `backend/load/README.md`. Reuse deterministic fixtures in `backend/tests/conftest.py` where practical. Depends on R10 measures, synthetic volume assumptions, and R2 for database comparisons.
- **Security and API.** Restrict targets to isolated environments and use synthetic callers and records. Exercise existing contracts without route or model changes.
- **Acceptance and rollback.** Collect reproducible throughput, latency percentiles, errors, resource use, and lock or pool wait times. Agree workload and budgets before treating a benchmark as a release gate. Stop a run on threshold breach and dispose of its temporary state.
- **Frontend freeze.** Compatible.

### R12. Docker and CI/CD · before production promotion

- **Problem and approach.** A repeatable release process makes environment drift and silent contract breaks easier to detect. Keep the existing Render build intact and add a separately tested container and CI checks for dependencies, tests, compatibility, migrations, and the frontend freeze.
- **Files and dependencies.** Extend the existing `Dockerfile` and `.dockerignore`. Add `.github/workflows/backend-ci.yml`. Review `backend/requirements.txt` and `backend/pyproject.toml`. Depends on R1 compatibility fixtures and R2 migration checks for the PostgreSQL pipeline.
- **Security and API.** Run containers as a non-root user, keep credentials out of build layers, and scan the release image. Smoke-test both normal and hosted demo entry points against their own configuration. Preserve the existing static build inputs.
- **Acceptance and rollback.** A clean runner builds the same pinned release inputs, runs tests and migration rehearsals, and reports frontend tree drift. Promote only tested images. Retain the prior image and existing Render build route for rollback.
- **Frontend freeze.** Compatible. Builds consume the frozen files and CI fails on unexpected changes.

### R13. Production-oriented deployment · final promotion gate

- **Problem and approach.** The current public Render application is a read-only demo. Stage a separate authenticated service with durable storage, least-privilege secrets, controlled migrations, backups, and tested failure response. Keep the demo’s isolated seeded data and current guard.
- **Files and dependencies.** Add `deploy/render.production.yaml` and `docs/backend-runbook.md`. Review production settings in `backend/app/config.py` and keep `render.yaml` as the demo configuration. Depends on R2, R3, R9, R10, R11, and R12 and a reviewed operational budget and retention policy.
- **Security and API.** Separate credentials, storage, and environments. Enforce HTTPS, access controls, and trusted model provenance. Run authenticated and hosted read-only contract smoke tests before promotion.
- **Acceptance and rollback.** Rehearse restore and deploy rollback, verify readiness, trace a synthetic request, and check that hosted write attempts remain denied. Pin the last compatible app and model release. Stop promotion if the migration or restore gate fails. Reconcile any accepted writes before a database rollback.
- **Frontend freeze.** Compatible with the same client build and contracts. Any new origin or sign-in behavior that requires frontend changes is blocked pending explicit approval.

## 14. Backward compatibility, testing, and rollback

1. **Pin the HTTP contract.** Capture the route set and sanitized golden responses for all documented operations and aliases. Assert JSON types, nullability, error details, status codes, cookie attributes, and response headers the client uses. Include local preview with bypass, authenticated mode, and hosted read-only mode. Characterize framework validation and errors, readiness 503, missing or expired sessions, username cookie behavior, CSRF checks, hosted write denials, list ordering, and existing duplicate score and draft responses. Compare stable fields while controlling time and generated IDs. A compatibility change requires explicit review.
2. **Test at the backend boundaries.** Keep the 42 existing cases and layer focused tests over them. Compare scores, labels, reasons, thresholds and draft shapes under fixed inputs. Exercise concurrent writes with separate connections, overlapping retries, worker failure where relevant, and injected persistence failures. Use synthetic inputs and disposable stores. Check application and hosted entry points independently.
3. **Verify migration and release separately.** Capture a backup and rehearse restoring it. On an authorized sanitized copy, compare counts, IDs, timestamps, references, sample digests, and representative API results. Stop writes during the final export and validation window. Rehearse the cutover and run smoke tests before opening writes. Keep the prior app build, configuration and coherent scoring bundle available. Keep preview, staging, authenticated service, and demo data isolated.
4. **Set a rollback decision point.** Before new writes, redeploy the prior app configuration and open the prior database. After new writes, fix forward or stop writes and reconcile new records before restoring the previous store. When changing a model release, restore its compatible model, calibrator, feature contract, thresholds, and rules together. Preserve audit history through a rollback and record what changed.

## 15. Frontend freeze verification

| Baseline | Value |
| --- | --- |
| Audited commit | `5b45dcdbd8293d05e40e3cc19fb40edf0839c8aa` |
| Committed `frontend/` Git tree | `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54` |
| Tracked frontend working-copy SHA-256 | `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD` |
| Initial worktree | Clean |
| Final worktree | Only this new audit report. The tracked frontend digest and Git tree match the baseline. |

For each future phase, compare the committed frontend tree to the freeze baseline and check staged, unstaged, and untracked changes under `frontend/`. The working-copy checksum uses the SHA-256 of every tracked file’s current bytes, two spaces, and its repository-relative path, in Git index order. It hashes those records with LF separators in UTF-8. Compare working-copy digests in the same checkout environment because Git line-ending conversion can affect the result.

```powershell
git status --porcelain=v1 --untracked-files=all -- frontend
git diff HEAD -- frontend
git rev-parse HEAD:frontend
$trackedFrontend = @(git ls-files frontend)
$digestInput = ($trackedFrontend | ForEach-Object {
    (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash + '  ' + $_
}) -join "`n"
[Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData(
    [Text.Encoding]::UTF8.GetBytes($digestInput)
))
```

Phase 1 inspected frontend sources in read-only mode and ran no frontend build. The digest covers tracked files. The Git status check also covers untracked files that Git would report. A future browser smoke test can confirm compatibility with an existing build without changing the client. Any requirement to edit the client or alter an existing user-visible flow is blocked pending explicit approval.

## 16. Phase 2 implementation proposal

Start with **R1 only**, after explicit approval. This is the smallest change that improves write reliability and gives later database work an observable compatibility baseline.

1. Capture the public contracts in the existing API, auth, demo, and evidence tests. Characterize repeated submissions for the same ID before tightening persistence.
2. Extract the orchestration in the score and evidence routes into application services. Keep SQLite for this phase. Use a single database transaction for accepted writes, have retries return the persisted result, and close database connections explicitly. Keep the provider call outside the write transaction.
3. Verify all existing tests plus contract, concurrent write, and injected failure checks. Confirm no unexpected application side effects and verify the frontend tree, digest, and status. Explain any proposed schema or error changes before implementation. Keep rollout and rollback within the current SQLite format where possible.

Keep the current model release, authorization behavior, demo settings, public schemas, and deployment profile throughout R1. Plan PostgreSQL cutover, permission behavior changes, and model promotion as separate reviewed steps. Phase 1 verified the training split defect on synthetic rows. Prior model split outcomes, production capacity, hosted runtime health, and deployed storage settings remain unverified. Production checks, deployment, and Phase 2 work are outside this audit.
