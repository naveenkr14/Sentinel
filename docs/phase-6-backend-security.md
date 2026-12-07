# Sentinel Phase 6 backend security

## Summary

The API now enforces permission grants from the stored account on both versioned and legacy routes. Existing administrators and analysts keep their access. Five backend roles can be administered through a password-authenticated CLI. Role changes, account status changes, password resets, and explicit revocations invalidate existing sessions. Administrative state changes and their audit records commit together.

SQLite still runs by default and the hosted demo stays read-only on its own database. The Phase 5 implementation was already present as uncommitted work when this phase began. Its files were used as the baseline and preserved, including where Phase 6 extended them.

## Verified audit findings and changes

| Previous behavior | Phase 6 response |
| --- | --- |
| Both existing roles could use the business routes, and the role helper was unused. | Each protected route now has a specific grant. Both existing roles keep their legitimate business grants. [Prior audit](backend-audit.md#5-security-assessment) · [Policy enforcement](../backend/app/security/dependencies.py#L96) |
| Login verified a password, revoked a previous session, created a new session, and updated the account as separate operations. A concurrent reset or disablement could land between verification and issuance. | Credential state is rechecked under a short transaction. Old-cookie revocation, fresh session creation, last-login update, and the success event commit together. [Issuance](../backend/app/security/sessions.py#L23) |
| The login limiter checked first and recorded afterward. Concurrent requests could pass the same counter, and stale keys accumulated. | The limiter reserves a slot before password verification. It limits the client-account pair, the account, and the source address, and bounds retained keys. [Limiter](../backend/app/security/rate_limit.py#L16) |
| Loopback preview depended on client address, origin, and an enabled flag. A production configuration or reverse proxy needed an explicit safety boundary. | The preview check excludes production mode, HTTPS or secure-cookie profiles, and requests with forwarding headers. The trusted direct preview workflow is preserved. [Preview guard](../backend/app/security/dependencies.py) |
| Administrative commands relied on shell/database access and there was no HTTP security event trail. | Routine administration verifies operator credentials and permissions. Trusted bootstrap and recovery commands keep their purpose and emit events with no app actor. [Administrative operations](../backend/app/security/admin.py) |

## Authentication and sessions

The login route normalizes the username, reserves a rate-limit slot, then checks Argon2id. Unknown and disabled accounts use a dummy Argon2id hash and return the same 401 message as a wrong password. Existing password hashes and algorithm defaults stay in place. Installed Argon2id settings are three iterations, 65,536 KiB, parallelism four, a 32-byte result, and a 16-byte salt. [Password code](../backend/app/security/passwords.py#L11) · [Login route](../backend/app/api/routes_auth.py#L36)

Each login or rotation uses a new token from `secrets.token_urlsafe(32)`. Only its SHA-256 hash is persisted. A session must be active, unrevoked, and within both the eight-hour absolute lifetime and 30-minute idle window by default. Activity timestamps advance monotonically. A revocation between session lookup and the activity update rejects the request. PostgreSQL keeps its conditional single-winner session rotation and SQLite keeps its transactional replacement. Explicit logout revokes the cookie’s session and clears the session and CSRF cookies. Login uses the current account record after its short lock. Existing rotation continues to start a new lifetime for the replacement session, so introducing a fixed lifetime across rotations would require behavior approval. [Session guard](../backend/app/security/dependencies.py#L57) · [Cookie helpers](../backend/app/security/sessions.py)

The session cookie stays HttpOnly, host-only, and scoped to `/api/v1` by default. SameSite defaults to Lax. The Secure flag remains configurable so direct HTTP localhost works. CSRF still checks the cookie and matching header for session-authenticated mutations and eligible local preview mutations. Anonymous login and cookie-less logout retain their existing CSRF exceptions. CORS retains the configured credentialed allowlist and must use explicit trusted origins. Enforcing CSRF on credential-only login or changing browser cookie defaults is approval-gated because it changes an established client contract. [CSRF code](../backend/app/security/csrf.py) · [Configuration](../backend/app/config.py) · [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)

## Roles and permissions

| Grant | ADMIN | SUPERVISOR | FRAUD_ANALYST | AUDITOR | VIEWER |
| --- | --- | --- | --- | --- | --- |
| `transactions:read` | Yes | Yes | Yes | Yes | Yes |
| `transactions:score` | Yes | Yes | Yes | — | — |
| `evidence:read` | Yes | Yes | Yes | Yes | — |
| `evidence:generate` | Yes | Yes | Yes | — | — |
| `metrics:read` and `system:read` | Yes | Yes | Yes | Yes | Yes |
| `users:read`, `users:create`, `users:update`, `roles:assign`, `sessions:revoke` | Yes | — | — | — | — |
| `security_audit:read` | Yes | Yes | — | Yes | — |

A missing or unsupported grant is denied. The API takes role information only from a validated persisted account or an explicit demo identity. It ignores any role field sent in a login payload. Legacy `ADMIN` keeps administrator access. Legacy `ANALYST` with no backend role override maps to `FRAUD_ANALYST`, preserving both read and write workflows. Legacy account status and password hashes are carried forward with zero role guessing. Public identity still serializes the original `ADMIN` or `ANALYST` value. Restricted roles are for backend use until frontend behavior is approved. The frontend has no role-aware controls. [Role policy](../backend/app/security/policy.py) · [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)

## Policy for all existing HTTP operations

Below, `/api/v1` is written in full where its position differs from an alias. Any request that requires a session receives the existing structured 401 if none is valid. A denied grant uses 403 with code `forbidden` and message `Insufficient permissions`. A failed mutation CSRF check retains its existing 403 envelope. For a valid reader, missing records keep their documented 404 behavior. Both route aliases enforce the same permissions. The default browser cookie path excludes unversioned routes, as before.

| Method and paths | Normal authentication and grant | Local preview | Hosted demo |
| --- | --- | --- | --- |
| GET `/api/v1/auth/csrf` | Public. Returns the token and CSRF cookie. | Same | Same |
| POST `/api/v1/auth/login` | Credentials, conditional CSRF. Generic 401 or existing 429 with Retry-After. | Valid credentials still required for this operation. CSRF required for eligible preview. | 403 read-only response |
| POST `/api/v1/auth/logout` | Cookie optional, conditional CSRF. Repeated logout is harmless. | CSRF required. | 403 read-only response |
| GET `/api/v1/auth/me` | Any active session. | Preview identity | Demo identity |
| POST `/api/v1/auth/rotate-session` | Actual session with CSRF. No synthetic session rotation. | Requires an actual session and CSRF. | 403 read-only response |
| POST `/api/v1/transactions/score`, `/api/v1/score`, `/transactions/score`, `/score` | Session, `transactions:score`, CSRF. | Allowed with CSRF. | 403 read-only response |
| GET `/api/v1/transactions`, `/transactions` | Session, `transactions:read`. | Allowed | Fictional data |
| GET `/api/v1/transactions/{transaction_id}`, `/transactions/{transaction_id}` | Session, `transactions:read`. | Allowed | Fictional data |
| POST `/api/v1/evidence`, `/evidence` | Session, `evidence:generate`, CSRF. | Allowed with CSRF. | 403 read-only response |
| GET `/api/v1/evidence/{case_id}`, `/evidence/{case_id}` | Session, `evidence:read`. | Allowed | Fictional data |
| GET `/api/v1/metrics`, `/metrics` | Session, `metrics:read`. | Allowed | Scenario metrics |
| GET `/api/v1/system/health`, `/health` | Public liveness. | Same | Same |
| GET `/api/v1/system/readiness`, `/readiness` | Public readiness, existing 200 or 503 check summary. | Same | Demo readiness |
| GET `/api/v1/model/metadata`, `/api/v1/model`, `/model/metadata`, `/model` | Session, `system:read`. | Allowed | Scenario metadata |
| GET `/api/v1/system/settings` | Session, `system:read`. | Allowed | Read-only settings |

No administrative or audit HTTP routes were added. Framework docs, OpenAPI, and the hosted static mount are outside the 28-operation count.

## Administrative operations and security events

Routine administration rechecks the operator’s active status, role, and verified password hash inside the operation. Password prompts are masked, hashes never appear in the CLI’s listing and event output, and there is no public registration. Account creation, role assignment, enabling and disabling, password reset, and session revocation write an audit event in the same transaction as any associated state changes. Role and status changes also revoke the target’s sessions. A database guard row in PostgreSQL, and the existing single-writer transaction in SQLite, serialize changes to administrator membership. The last active administrator cannot be demoted or disabled. A trusted database operator can still use the legacy bootstrap and recovery scripts. Restrict shell and database access accordingly. [Admin service](../backend/app/security/admin.py#L117) · [Shared transaction](../backend/app/security/persistence.py#L50)

The security table records event type, timestamp, actor ID, target ID, result, and a server-generated request correlation ID where applicable. Operations with no app actor leave the actor field empty. Events cover successful user creation, status and role changes, password reset, explicit revocation, login and logout, and sampled rejected operations. Rejection events are independently committed after any failed admin write. At most one rejection of each type per minute is written for a database. The local sampler also avoids repeated database writes when throttling traffic. Request logs correlate by the server-generated ID and record route templates. Successful event writes contain no credentials, hashes, session tokens, or financial payloads.

The application exposes append-only event operations. Database operators can still modify records. Establish an authorized retention schedule before deployment. A starting point for review is 30 days for routine authentication events and longer retention for administrative changes. Archive and prune through authorized maintenance after approving the retention policy. This phase schedules no automatic deletion of events or old sessions. Storage monitoring should cover both tables. [Rejection audit](../backend/app/security/audit.py#L31) · [OWASP logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)

## Rate limiting and remaining security boundaries

By default one process allows five attempts per client-account pair per five minutes, 20 per account across addresses, and 50 per address across accounts. Successful authentication releases its reserved slots and resets completed pair failures. Failures and in-flight attempts count toward the cap, and timed recovery replaces permanent account locks. A 4,096-key cap bounds memory. Once capacity is full, new buckets wait for expiry instead of evicting active counters. The limiter uses the client address from the ASGI server and never parses client-supplied forwarding headers for its key. Configure trusted proxy addresses at the ASGI server. Overly broad upstream trust can still change the address in ASGI scope. Multi-process counters are a known limitation and shared state remains separate work. [Rate limiter](../backend/app/security/rate_limit.py#L16) · [OWASP authentication guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)

Password-free local preview requires explicit opt-in, a direct HTTP loopback request and exact origin, no forwarding headers, and neither production mode nor secure cookies. Set `SENTINEL_ENVIRONMENT=production` for authenticated production environments and keep `SENTINEL_LOCAL_PREVIEW` disabled. Render’s environment flag also disables local preview. Hosted mode selects its SQLite database despite PostgreSQL settings, explicitly uses a business-read demo identity, and rejects mutations before the route runs. Neither synthetic identity has a CLI administrator account. No public service was tested.

The permission model controls functions. The database still has no object ownership or tenant relationship. Authorized readers share the workspace and transaction IDs remain resource identifiers. Request size limits, provider quotas, MFA, trusted proxy deployment, a policy for expiring sessions across rotation, distributed throttling, and separate audit-storage permissions need review before authenticated production use. Store calls bind parameters, route validation preserves their schemas, and no setting is sourced from client-supplied roles. Already-authorized requests in flight may finish before revocation takes effect.

## Schema changes, cutover, and rollback

SQLite migration 5 and PostgreSQL revision `0002_security` add a nullable role column, a security event table with a time index and sampling key, and a one-row administrator guard. SQLite migrations 1 through 4 and PostgreSQL revision `0001_initial` retain their definitions. The original two-value account field still supports the API role wire format. The database constrains the new entitlement column to valid non-admin overrides on legacy analyst rows. PostgreSQL must be upgraded explicitly before the application starts. No data is migrated automatically between engines. [SQLite migration](../backend/app/models/db.py#L134) · [PostgreSQL migration](../backend/migrations/versions/0002_security.py)

The copy utility accepts read-only SQLite v4 or v5 snapshots. Version 4 users keep their legacy permissions. Version 5 copies backend roles, status, and security events to the explicitly upgraded empty destination. Users and financial records retain their identifiers and hashes. Sessions remain excluded, so users sign in again after an approved cutover. Counts and content digests are checked before commit. [Copy utility](../backend/migrate_sqlite_to_postgres.py#L110)

Run the PostgreSQL revision check and upgrade from `C:\Sentinel`, with `SENTINEL_DATABASE_URL` already set to the intended disposable database.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini current
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini current
```

For rollback rehearsal on a disposable database with no restricted roles or events, run from `C:\Sentinel`.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini downgrade 0001_initial
```

That downgrade refuses to drop role assignments or event data. SQLite does not provide an automatic v5 downgrade. Before any real rollback, stop writers and take consistent backups. A pre-Phase 6 app interprets the legacy analyst role as broad access, so never run it against a database containing enabled restricted accounts. Review a compatible restore or fix forward. Preserve event history and reconcile changes accepted since a backup before any restore.

Run a dry run against an approved disposable source from `C:\Sentinel`, with an empty upgraded PostgreSQL destination selected in `SENTINEL_DATABASE_URL`. The second line applies the copy.

```powershell
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $snapshotPath
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $snapshotPath --apply
```

## Operator commands

Run from `C:\Sentinel` using the intended authenticated store. The values below are fictional. Prompts accept passwords without command-line arguments. Role assignments affect backend permissions only. Use the legacy administrator commands solely from the trusted database operator shell for bootstrap or recovery.

```powershell
.\.venv\Scripts\python.exe backend\create_admin.py --username operator@example.invalid
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid create-user reviewer@example.invalid --role FRAUD_ANALYST
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid list-users
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid assign-role reviewer@example.invalid --role AUDITOR
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid disable-user reviewer@example.invalid
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid enable-user reviewer@example.invalid
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid reset-password reviewer@example.invalid
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid revoke-sessions reviewer@example.invalid
.\.venv\Scripts\python.exe backend\manage_security.py --actor operator@example.invalid list-events
.\.venv\Scripts\python.exe backend\reset_admin_password.py --username operator@example.invalid
```

Run backend tests from `C:\Sentinel`. Use the isolated Compose setup from Phase 5 and set the test URL to a loopback development server. The harness creates and removes only its own unique fictional test databases.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_ENABLE_ANTHROPIC = 'false'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP ('sentinel-phase6-test-' + [guid]::NewGuid() + '.sqlite3')
$env:SENTINEL_POSTGRES_TEST_URL = Read-Host -MaskInput 'Disposable PostgreSQL test URL'
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider backend\tests
```

## Verification

| Check | Result |
| --- | --- |
| Phase 5 regression run | All 114 existing tests passed, including the updated expectation for additive SQLite version 5. |
| Focused Phase 6 tests | 24 passed, including 10 against real PostgreSQL 16.16. |
| Final backend run | **138 passed in 159.48 seconds**. The full suite included 23 real PostgreSQL tests across Phases 5 and 6. |
| API compatibility | All 28 original method/path combinations and both OpenAPI fingerprints matched. No new API operations. |
| Earlier phases | Scoring concurrency, evidence rollback, ML partition integrity, scoring parity, and PostgreSQL storage and migration regressions passed. |
| Authorization | Both stores enforced the five-role matrix and legacy aliases. Client role inputs and unauthorized account or role changes were rejected. |
| Database protection | Both stores protected the final active administrator under concurrent changes. Forced audit failure rolled back role and session changes. PostgreSQL refused a downgrade with restricted roles, and the v5 rehearsal copied role, status, and event records. |
| Preview and hosted demo | Isolated preview rejected forwarding and production bypass. The hosted entry point stayed read-only and could not select PostgreSQL or expose admin and audit routes. |
| CLI smoke test | SQLite bootstrap, authenticated account creation, and event listing passed with fictional masked prompts. |
| Frontend | All 12 tests passed, and the production build succeeded in a disposable copy with Vite’s existing bundle-size warning. |

The PostgreSQL 16.16 Compose rehearsal container was stopped after testing. Its named volume was retained.

## Frozen frontend and model artifacts

The frontend Git tree stayed `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54`. The SHA-256 across its 39 tracked files stayed `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. Frontend status and diff remained empty. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

| File | SHA-256 before and after |
| --- | --- |
| Active model `sentinel-lgbm-ulb-v2.pkl` | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active model metadata `sentinel-lgbm-ulb-v2.metadata.json` | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy model `sentinel_model.pkl` | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source `data/creditcard.csv` | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| Published `docs/metrics.json` | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published `docs/metrics.md` | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

No commit, push, deployment, live database migration, or model activation took place.

## Files changed

| Files | Change |
| --- | --- |
| [policy.py](../backend/app/security/policy.py), [dependencies.py](../backend/app/security/dependencies.py), [csrf.py](../backend/app/security/csrf.py) | Central grants, synthetic identity limits, and robust CSRF comparison. |
| [routes_auth.py](../backend/app/api/routes_auth.py), [routes_score.py](../backend/app/api/routes_score.py), [routes_evidence.py](../backend/app/api/routes_evidence.py), [routes_metrics.py](../backend/app/api/routes_metrics.py), [routes_system.py](../backend/app/api/routes_system.py) | Login admission and grants on all protected business aliases. |
| [admin.py](../backend/app/security/admin.py), [manage_security.py](../backend/manage_security.py), [create_admin.py](../backend/create_admin.py), [reset_admin_password.py](../backend/reset_admin_password.py) | Operator administration and auditable local bootstrap and recovery. |
| [sessions.py](../backend/app/security/sessions.py), [rate_limit.py](../backend/app/security/rate_limit.py), [audit.py](../backend/app/security/audit.py), [persistence.py](../backend/app/security/persistence.py) | Atomic login and logout, request admission, sampled denials, and database transaction helpers. |
| [config.py](../backend/app/config.py), [main.py](../backend/app/main.py) | Explicit production preview guard and sanitized request correlation. |
| [db.py](../backend/app/models/db.py), [postgres.py](../backend/app/storage/postgres.py), [0002_security.py](../backend/migrations/versions/0002_security.py), [copy utility](../backend/migrate_sqlite_to_postgres.py) | Schema, session touch safety, and preservation across engines. |
| [test_security_phase6.py](../backend/tests/test_security_phase6.py), [test_scoring_history.py](../backend/tests/test_scoring_history.py) | New auth, authorization, migration, and demo coverage. The existing migration test now expects the additional additive version. |

## Recommended Phase 7

Review authenticated deployment settings on a disposable staging environment. Establish explicit trusted proxies and allowed origins, secure cookies, a reviewed session retention policy, and least-privilege database roles. Run resource-limit and restore rehearsals before enabling wider traffic. Document any approved browser changes separately from backend rollout. Defer shared throttling and investigation auditing to their planned phases.
