# Sentinel Phase 9 · Investigation management and audit history

## Executive summary

Sentinel can now open an investigation for a scored transaction, assign an analyst, record notes and related transactions, preserve evidence versions, and route findings through independent human review. An authorized supervisor explicitly resolves the case after an approval. Actions and business audit records commit together in SQLite and PostgreSQL. The workflow is opt-in and available through backend APIs and an authenticated CLI. The existing dashboard keeps its current behavior.

## Starting baseline and workflow audit

The Phase 8 baseline passed **177 tests in 108.18 seconds** from a disposable snapshot of the starting files. The baseline included 44 real PostgreSQL cases, nine real Redis cases, and the Linux Celery crash and restart rehearsal. SQLite started at version 7 and PostgreSQL at `0004_jobs`. Git HEAD was `d52626a8369d78fd7065a2e2dee256ad966887a8`. The approved starting tree included 74 existing changes, 18 modified and 56 untracked. Its Git status and file-hash inventory had SHA-256 `B6F7F04A0E54D6ACACA64EE579D2093D77A2A534104CF6311BED8D08B1E5FB8B`. The inventory was hashed over each sorted Git status line followed by the file's SHA-256, joined by LF. Earlier work was retained.

Before Phase 9, the evidence experience used a transaction ID as the evidence case ID and displayed a human-approval banner. The frontend could request and display an evidence draft. The backend stored that draft and its transaction link and allowed eligible users to regenerate it. There was no persisted investigation assignment, supervisor decision or resolution behind the banner. Phase 8's evidence job similarly created a draft, independently of any human case action. [Phase 8 report](phase-8-redis-background-processing.md)

| Concept | Meaning |
| --- | --- |
| Model fraud probability | A model estimate made through the existing scoring workflow. |
| Automated recommendation | The risk decision and its explanation saved with the transaction. |
| Investigation status | The current step of an explicitly opened human case. |
| Analyst findings | A named analyst's written observations and proposed internal outcome. |
| Supervisor approval | An independent decision bound to one submission and its evidence versions. |
| Internal resolution | A recorded outcome quoting the applicable approval. |
| External financial action | Payments, refunds, account restrictions and actual dispute submissions remain outside the workflow. |

An open case is unique per primary transaction. A resolved case releases that slot while retaining all history. The same transaction can also be linked as related to another case, for example when reviewing connected activity. Cases are created explicitly. Scoring and evidence generation do not create them.

## Schema

```mermaid
erDiagram
    TRANSACTIONS ||--o{ CASES : primary_source
    USERS ||--o{ CASES : creates_or_assigned
    CASES ||--o{ CASE_TRANSACTIONS : includes
    TRANSACTIONS ||--o{ CASE_TRANSACTIONS : referenced_by
    CASES ||--o{ NOTES : contains
    CASE_TRANSACTIONS ||--o{ EVIDENCE_VERSIONS : anchors
    CASES ||--o{ REVIEWS : has_submissions
    REVIEWS ||--o{ REVIEW_EVIDENCE : pins
    EVIDENCE_VERSIONS ||--o{ REVIEW_EVIDENCE : supports
    CASES ||--o{ BUSINESS_EVENTS : records
    NOTES o|--o| BUSINESS_EVENTS : referenced_by
```

The schema uses `investigation_cases`, `investigation_transactions`, `investigation_notes`, `investigation_evidence`, `investigation_reviews`, `investigation_review_evidence` and `investigation_events`. Cases have UUID-style identifiers, a primary transaction, title, reason, priority, status, creator, assignee, timestamps, version and optional resolution fields. The resolution records the reviewer submission it uses. Notes have their own author, content and timestamp. The event links to the note so the text is stored once. Each case-scoped evidence version contains the original draft identifier, source transaction, generation timestamp, linking user, SHA-256 and the complete stored packet.

## State machine

| Current state | Allowed actions | Result |
| --- | --- | --- |
| Open | Supervisor assigns an active fraud analyst with a reason. | Assigned |
| Assigned | Assigned analyst starts with a reason. A supervisor can reassign with a reason. | In progress or assigned to the replacement |
| In progress | Assigned analyst submits findings. The assigned analyst or supervisor can append notes, link a related scored transaction or link an evidence draft. A supervisor can reassign. | Pending review, in progress or assigned |
| Pending review | A different supervisor approves the submitted proposal or requests changes, with a reason. | Approved or in progress |
| Approved | A supervisor resolves against that same valid approval and supplies a resolution reason. | Resolved |
| Resolved | Authorized users can retrieve the case and its history. | Terminal |

Pending and approved cases freeze notes, assignments and evidence-link actions. A supervisor can return pending work with a documented reason. The next submission has its own case version and can select newer evidence. The previous submission and decision remain visible. Reopening and cancellation are outside this state machine. A new case on a resolved primary transaction preserves the earlier case as a separate record. A stale version, invalid action for the state, or duplicate active case yields 409.

### Role and resource access

| Permission | Admin | Supervisor | Fraud analyst | Auditor | Viewer |
| --- | --- | --- | --- | --- | --- |
| `cases:create` | Yes | Yes | Yes | — | — |
| `cases:read` | Yes | Yes | Own or assigned | Yes | — |
| `cases:read_all` | Yes | Yes | — | Yes | — |
| `cases:assign` | Yes | Yes | — | — | — |
| `cases:investigate` | — | — | Assigned | — | — |
| `cases:notes:add` | Yes | Yes | Assigned | — | — |
| `cases:transactions:link` | Yes | Yes | Assigned | — | — |
| `cases:evidence:link` | Yes | Yes | Assigned | — | — |
| `cases:submit_review` | — | — | Assigned | — | — |
| `cases:review` | Yes | Yes | — | — | — |
| `cases:resolve` | Yes | Yes | — | — | — |
| `cases:audit:read` | Yes | Yes | Own or assigned | Yes | — |

A legacy `ANALYST` without an access-role override is a fraud analyst. The current actor, role and session are checked again inside the business transaction. A disabled analyst cannot sign in, be newly assigned or act through an old session. A case creator can still read a case after reassignment, while the old assignee loses write access. If a case falls outside an analyst's scope, its detail, audit and evidence routes yield 404. An authenticated Viewer receives 403. Ingestion keys, webhook credentials, hosted visitors and the password-free preview identity provide no case access. This is per-case authorization inside Sentinel's existing single workspace.

## Evidence, independent approval and resolution

The evidence action reads a grounded draft already associated with a linked transaction. It saves the full packet and the digest of its bytes, so a later change to the mutable draft cannot alter an older review. Human-approval flags and original transaction provenance stay on the snapshot. The existing synchronous and Celery draft paths both produce a draft eligible for this manual link. Neither path invokes a case action.

Each submission records findings, rationale, proposed resolution, submitter and case version. It pins specific snapshot IDs and preserves that relationship. Confirmed fraud requires at least one linked snapshot. False-positive and insufficient-evidence submissions may document why they have none. A review decision records the reviewer, its rationale, its time, the submitted version and the resulting case version. The same individual cannot approve their submission even if their role changes afterward. If no different eligible reviewer is available, the case stays pending. Approval and resolution are separate writes. The latter can only use the current approval and copies its proposed outcome, which is one of `CONFIRMED_FRAUD`, `FALSE_POSITIVE` or `INSUFFICIENT_EVIDENCE`. The original fraud score and model training data remain as recorded.

## Concurrency and business auditing

Version 1 is case creation. Each successful action increments the version and inserts exactly one event in the same transaction. PostgreSQL locks the case and live actor records during the check and update. SQLite claims the writer with `BEGIN IMMEDIATE`. Both still use a conditional version check on the final update. This prevents concurrent writers from both claiming the same version. Transaction/assignee/evidence checks, business writes and their audit insertion are short local database work. Provider calls happen in the existing evidence flow before any case mutation. [PostgreSQL row locks](https://www.postgresql.org/docs/16/explicit-locking.html) · [SQLite transaction modes](https://www.sqlite.org/lang_transaction.html)

The business history records actor ID and role, timestamp, prior and resulting states, correlation ID, version, relevant IDs and reasons. The case version orders events deterministically when timestamps tie. Failed commands roll back both state and event. Database triggers protect note, evidence and event rows from updates and deletes. A submitted review is immutable except for its one independent decision. There is no automatic history deletion or retention period configured. Operators should apply their approved record retention and backup policies. The database owner can alter the database schema, so these controls do not certify tamper-proof or regulatory-compliant storage.

Case inputs have length limits, and free-text validation rejects recognizable card numbers, labeled security codes and service key formats. Keep evidence references and relevant investigation facts in notes and use the existing credential stores for secrets. This validation cannot identify every possible sensitive detail embedded in prose.

## APIs and backend walkthrough

All routes start with `/api/v1/cases`. Start the authenticated backend with `SENTINEL_ENABLE_INVESTIGATIONS=1`. This setting is off by default. Mutations use the normal Sentinel session cookie and CSRF token. The cases and audit lists return a maximum of 100 records per request.

| Method and path | Behavior |
| --- | --- |
| `POST /api/v1/cases` | Open a case and return HTTP 201 and its location. Fields are `primary_transaction_id`, `title`, `reason` and optional `priority`. |
| `GET /api/v1/cases` | List scoped cases newest first. Supports `status`, `priority`, `assigned_to`, `limit` and `after_id`. |
| `GET /api/v1/cases/{case_id}` | Read a case, its status and current version. |
| `POST /api/v1/cases/{case_id}/actions` | Run one validated business action with `action` and `expected_version`. |
| `GET /api/v1/cases/{case_id}/audit` | Page through events, notes and link references using `after_version` and `limit`. |
| `GET /api/v1/cases/{case_id}/evidence/{evidence_id}` | Recover the case-owned evidence snapshot. |
| `GET /api/v1/cases/{case_id}/reviews/{submitted_version}` | Read the exact submitted findings, supporting evidence IDs and supervisor decision. |

| Action | Extra fields |
| --- | --- |
| `assign` | `analyst_id`, `rationale` |
| `start` | `rationale` |
| `add_note` | `content` |
| `link_transaction` | `transaction_id`, `rationale` |
| `link_evidence` | `draft_id`, `rationale` |
| `submit_review` | `findings`, `proposed_resolution`, `evidence_ids`, `rationale` |
| `review` | `submitted_version`, `decision` (approve or request changes), `rationale` |
| `resolve` | `submitted_version`, `rationale` |

### Fictional workflow

**Working directory** `C:\Sentinel`. The simulator uses an in-process FastAPI client with real session cookies and CSRF, a fresh temporary SQLite database, secure randomly generated local passwords and fictional payments. It uses the approved local artifact and deterministic evidence drafting. It never sends an HTTP request to a network host.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
$env:SENTINEL_MODEL_PATH = Join-Path (Get-Location) 'backend\artifacts\sentinel-lgbm-ulb-v2.pkl'
$env:SENTINEL_MODEL_METADATA_PATH = Join-Path (Get-Location) 'backend\artifacts\sentinel-lgbm-ulb-v2.metadata.json'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
.\.venv\Scripts\python.exe backend\scripts\simulate_investigation.py
```

The rehearsal scored one fictional transaction, assigned and started a case, added two notes, linked an evidence snapshot, requested changes, accepted a resubmission, and approved and resolved through an independent supervisor. It stored 11 ordered audit events, preserved the original score and produced the internal outcome `INSUFFICIENT_EVIDENCE`.

### API and CLI examples

**Working directory** `C:\Sentinel`. Point these commands at your isolated development database. Use an eligible account and an already scored fictional transaction in that database.

```powershell
$env:SENTINEL_ENABLE_INVESTIGATIONS = '1'
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP 'sentinel-p9-api-fixtures.sqlite3'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-proxy-headers
```

**Working directory** `C:\Sentinel` in a second PowerShell window. Set the CLI's database and mode variables to the same rehearsal settings. Use a configured account and transaction ID.

```powershell
$base = 'http://127.0.0.1:8000/api/v1'
$securePassword = Read-Host -AsSecureString 'Local operator password'
$plain = [System.Net.NetworkCredential]::new('', $securePassword).Password
$login = @{ username = 'analyst@example.invalid'; password = $plain } | ConvertTo-Json
Invoke-RestMethod ($base + '/auth/login') -Method Post -ContentType 'application/json' -Body $login -SessionVariable sentinel | Out-Null
Remove-Variable plain,login
$csrf = (Invoke-RestMethod ($base + '/auth/csrf') -WebSession $sentinel).csrf_token
$title = @{ primary_transaction_id = 'FICTIONAL-001'; title = 'Fictional case'; reason = 'Review stored facts'; priority = 'HIGH' }
$case = Invoke-RestMethod ($base + '/cases') -Method Post -WebSession $sentinel -Headers @{ 'X-CSRF-Token' = $csrf } -ContentType 'application/json' -Body ($title | ConvertTo-Json)
Invoke-RestMethod ($base + '/cases/' + $case.id + '/audit') -WebSession $sentinel
$env:SENTINEL_ENABLE_INVESTIGATIONS = '1'
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP 'sentinel-p9-api-fixtures.sqlite3'
.\.venv\Scripts\python.exe backend\manage_cases.py --actor analyst@example.invalid show $case.id
.\.venv\Scripts\python.exe backend\manage_cases.py --actor analyst@example.invalid audit $case.id
```

The same CLI offers `list`, `create <json_file>`, `act <case_id> <json_file>`, `evidence <case_id> <evidence_id>` and `review <case_id> <submitted_version>`. JSON files use the request shapes above. The CLI prompts for an operator password and calls the same action validation and authorization as the API.

## Migrations, fictional cutover and rollback

The additive migration advances SQLite to **8** and PostgreSQL to **`0005_cases`**. It adds case tables, relationship and history constraints, targeted indexes and history-protection triggers. It leaves existing transaction, evidence, user, session, security audit, receipt and background job data in place.

The SQLite-to-PostgreSQL utility accepts v4 through v8. A fictional v8 cutover rehearsed dry-run and copy into a fresh PostgreSQL database, preserving actor references, complete review history, audit sequence, notes and exact evidence packets. The tool verifies source and destination row digests and checks evidence provenance. Existing exclusions for sessions, service credentials and background jobs/outbox remain. The original SQLite file checksum stayed the same.

**Working directory** `C:\Sentinel`. Use the isolated PostgreSQL setup in the [Phase 8 report](phase-8-redis-background-processing.md) and set the disposable destination URL before migrating.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
$env:SENTINEL_DATABASE_URL = Read-Host -MaskInput 'Disposable PostgreSQL database URL'
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
$source = Read-Host 'Absolute path to a disposable SQLite snapshot'
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $source
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $source --apply
```

For operational rollback, switch off `SENTINEL_ENABLE_INVESTIGATIONS` and restart the backend. The additive tables can preserve investigation history while the feature is off. PostgreSQL's reverse migration rejects a database that contains cases. Use the following only on an empty disposable case schema after stopping writers. SQLite can keep the additive tables. No reverse migration of an operational case history was performed.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini downgrade 0004_jobs
```

## Query performance and verification

Primary keys and the case-transaction relationships support direct lookups. The active-primary unique index is separate from the all-history primary-transaction index. Filtered pages use status, creator, assignee and creation-order indexes. Case audit pages use the unique case ID and version index and join one note at a time on its primary key. SQL filters visible rows before pagination.

**Working directory** `C:\Sentinel`. Reuse a loopback PostgreSQL rehearsal server with the optional PostgreSQL Python dependencies installed. The benchmark creates temporary databases, populates fictional histories, warms each query and prints latency and the actual query plans.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
$env:SENTINEL_POSTGRES_TEST_URL = Read-Host -MaskInput 'Disposable loopback PostgreSQL URL'
.\.venv\Scripts\python.exe backend\benchmarks\investigation_queries.py --cases 1200 --samples 100
```

The compatibility tests compare exact OpenAPI fingerprints for the 28 original operations, the three Phase 7 ingestion routes and both Phase 8 job routes. The hosted-entry test attempts private case reads and both write paths while case configuration is enabled. Hosted reads find no investigation routes, writes remain blocked, and the demo continues to use its isolated fixtures. The preview test verifies that even a valid authenticated role cannot use the new case routes while preview mode is active.

The local benchmark populated **1,200 fictional cases and 14,400 events** in each database and took 100 warm measurements per query on Windows build 26200. SQLite used a local file, and PostgreSQL 16.16 ran in Docker and was queried over loopback. The numbers include the driver and row fetch. They exclude session checks and HTTP serialization.

| Query | SQLite median / p95 | PostgreSQL median / p95 | Rows fetched |
| --- | ---: | ---: | ---: |
| Status-filtered case page | 0.161 / 0.196 ms | 1.088 / 2.213 ms | 31 |
| Creator/assignee-scoped case page | 0.196 / 0.300 ms | 1.748 / 2.639 ms | 19 |
| Audit page with referenced notes | 0.178 / 0.236 ms | 1.827 / 4.433 ms | 21 |

Both engines used the status index for the first query, the creator and assignee indexes before sorting the small visible set, and the case/version index plus indexed note reads for the audit page. PostgreSQL's server-side execution times in the sampled plans were 0.082 ms, 0.133 ms and 0.163 ms. The driver round trips are included in the table. This is a local query sample with fictional data and no concurrent investigation load.

### Automated and integration results

The final suite passed **192 backend tests in 131.36 seconds** with zero skips. All 177 baseline cases passed alongside 15 new cases. In total, 52 tests used real PostgreSQL, including eight Phase 9 cases. The suite repeated the nine real Redis cases and real Linux Celery child crash and restart. The restarted worker produced an evidence draft that an analyst attached explicitly. The case remained in progress with its human review still required.

The new tests checked both adapters for the full workflow, legacy analyst and reviewer permissions, case and evidence isolation, a reviewer role change that cannot bypass separation of duties, concurrent creation/assignment/start/approval/resolution, a concurrent role change, rollback when audit insertion failed, and bounded query ordering. The v8 cutover test checked row digests, evidence reconstruction, the complete audit and review records, and PostgreSQL's downgrade guard. The CLI also passed a disposable SQLite check for creation, detail, audit retrieval and incorrect-password rejection with simulated terminal input.

## Frontend and artifacts

The frontend Git diff and status were empty before, during and after implementation. The tree stayed `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54` and the combined SHA-256 across 39 files stayed `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. All 12 frontend tests and the production build passed in a disposable copy. Vite retained its existing bundle-size warning.

| File | SHA-256 before and after |
| --- | --- |
| Active model | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active sidecar | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy classifier | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source `data/creditcard.csv` | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| `docs/metrics.json` | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| `docs/metrics.md` | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

Git HEAD stayed at the starting revision. The case implementation remains in the workspace. The Render deployment and existing databases were outside the rehearsal. The local PostgreSQL and Redis test services were stopped with their containers and volumes retained.

## Remaining limits and Phase 10 plan

SQLite still has a single writer. Case history and snapshots grow with usage, and retention administration needs a separately approved policy. Cases waiting for an independent reviewer remain pending. The query rehearsal reflects one local host and fictional histories. Production capacity and live-provider performance remain unmeasured. Phase 10 can establish observability and alerts, exercise representative concurrency and failure scenarios, verify backups and restoration, and add repeatable CI and deployment checks. Deployment and threshold changes remain separate approvals.

## Phase 9 file inventory

| Area | Files |
| --- | --- |
| New case code | [Investigations package](../backend/app/investigations), [API routes](../backend/app/api/routes_cases.py), [CLI](../backend/manage_cases.py) |
| Schema and migration | [Shared schema](../backend/app/investigation_schema.py), [Alembic](../backend/migrations/versions/0005_cases.py), [SQLite](../backend/app/models/db.py), [PostgreSQL](../backend/app/storage/postgres.py), [copy utility](../backend/migrate_sqlite_to_postgres.py) |
| Existing wiring | [Feature configuration](../backend/app/config.py), [application](../backend/app/main.py), [permissions](../backend/app/security/policy.py) |
| Verification | [Case tests](../backend/tests/test_investigations_phase9.py), [compatibility](../backend/tests/test_api_compatibility.py), [background jobs](../backend/tests/test_background_phase8.py), [ingestion migration](../backend/tests/test_ingestion_phase7.py), [scoring migration](../backend/tests/test_scoring_history.py) |
| Rehearsal tooling | [Fictional workflow](../backend/scripts/simulate_investigation.py), [query benchmark](../backend/benchmarks/investigation_queries.py) |
