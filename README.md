# Sentinel

Sentinel is a small, auditable fraud-risk console for a hackathon demo. It combines deterministic merchant rules, a LightGBM classifier trained with a time-based split, a cost-sensitive decision layer, and a strictly grounded chargeback-evidence drafter.

## Defense-only boundary

Sentinel never auto-blocks an account and never auto-submits a dispute. `BLOCK` is a risk decision surfaced to a human analyst; every evidence packet has `human_approval_required: true`. This constraint is visible in the dashboard sidebar and top bar.

## Architecture

```text
transaction JSON ─┬─> merchant velocity / amount-z-score rules ─┐
                  └─> LightGBM probability ─────────────────────┤
                                                               v
                                              cost-sensitive decision
                                            ALLOW / REVIEW / BLOCK

disputed transaction JSON ─> Claude (strict JSON + grounding validator)
                         └─> deterministic source-only fallback
                                      └─> SQLite evidence draft
```

The backend is FastAPI + Pydantic with SQLite persistence. The frontend is React + Vite + TypeScript, with Recharts for evaluation views. Sentinel now uses a small, versioned SQLite migration layer, server-side cookie sessions, and Argon2id password hashes. Scored transactions are persisted locally; the API is authoritative for scores, decisions, timestamps, and evidence sources.

## Real-data training and local run

1. Work from `C:\Sentinel`.
2. Put Kaggle's ULB `creditcard.csv` in `data/creditcard.csv` (the raw dataset is local-only and protected by `.gitignore`).
3. Install Python dependencies from `backend/requirements.txt` into `C:\Sentinel\.venv`.
4. Train and generate measured artifacts:

   ```powershell
   cd C:\Sentinel
   .venv\Scripts\python.exe backend\training\train.py
   ```

   The command validates the raw schema, retains published duplicate observations while keeping exact duplicate groups atomic across chronological splits, trains on real data, calibrates only if validation Brier score improves, selects review/block thresholds on validation, and writes held-out metrics. The explicit `--demo` option is only a pipeline smoke test and must never be presented as ULB evaluation.

5. Start the API and frontend in separate terminals, or use `scripts\run_local.ps1`:

   ```powershell
   C:\Sentinel\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir C:\Sentinel\backend --host 127.0.0.1 --port 8000 --reload
   cd C:\Sentinel\frontend
   npm install
   npm run dev
   ```

Open `http://127.0.0.1:5174`. Port 5173 may be used by another local application. The API docs are at `http://127.0.0.1:8000/docs`.

The frontend API URL is configurable through `frontend/.env.local` using `VITE_API_BASE`. Start with the non-secret example in `frontend/.env.example`. The default is `http://127.0.0.1:8000/api/v1`.

Transactions sent to `POST /api/v1/transactions/score` must include the complete ULB feature contract: `Time`, `V1` through `V28`, and `Amount`. `Time` is elapsed seconds from the dataset reference, not a Unix timestamp. All timestamps must include a timezone and are normalized to UTC.

The active real model is stored as a versioned pickle under `backend/artifacts/` with a matching `.metadata.json` sidecar containing the feature contract, dataset/split counts, thresholds, measured metrics, and artifact SHA-256. The backend verifies both files before loading; missing, tampered, old, or incompatible artifacts fail closed. Do not use the synthetic demo run as production model evidence.

### Decision policy

The backend is authoritative. It evaluates the deterministic rules and model probability, then applies the measured block threshold first, followed by rule flags and the measured review threshold. Rules create `REVIEW`; only the model block threshold creates `BLOCK`. The API never performs an account or dispute action.

### Local persistence

`sentinel.sqlite3` is created at the project root. The `transactions` table stores the original transaction JSON, model probability, derived risk score, decision, rule JSON, model version, evidence reference, and UTC creation/update timestamps. `evidence_drafts` stores the source-linked packet and its UTC creation timestamp.

## Measured evaluation

`backend/training/train.py` sorts by `Time`, keeps exact duplicate groups together, trains on the earliest 70%, uses an internal tail of that training partition only for calibration, selects review/block thresholds on the next 15% validation slice, and reports ROC-AUC, PR-AUC, precision, recall, F1, confusion matrix, FPR/TPR, and a cost table on the final 15% held-out slice. The block threshold minimizes `25 × false negatives + 1 × false positives` above the review threshold; both costs are named in `backend/app/config.py`.

`GET /api/v1/model/metadata` exposes the active model version, contract version, training timestamp, selected thresholds, and a safe evaluation summary. `GET /api/v1/system/readiness` returns `503` until a compatible trained artifact is available.

Run training before treating `docs/metrics.md` or `docs/metrics.json` as evaluation results. The checked-in repository deliberately contains no hand-typed Kaggle numbers because the raw dataset and resulting artifact are local inputs.

## Verification

```powershell
C:\Sentinel\.venv\Scripts\python.exe -m pytest backend/tests
cd frontend
npm test
npm run build
```

The versioned API is available under `/api/v1`. Legacy unversioned routes remain temporarily available for compatibility. Evidence requests use only a persisted transaction ID, for example `{ "transaction_id": "txn-123" }`; the frontend never submits reconstructed transaction facts.

### Local authentication

For a temporary password-free preview, run the backend from `C:\Sentinel` with the local preview flag and open `http://127.0.0.1:5174/` after starting Vite.

```powershell
$env:SENTINEL_LOCAL_PREVIEW = '1'
$env:SENTINEL_DEMO_DATA = '1'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-proxy-headers
```

The demo flag seeds `sentinel-preview.sqlite3` with a fixed set of fictional payment scenarios and source-backed evidence drafts. The Metrics page evaluates those known outcomes. Stop the API and clear `SENTINEL_DEMO_DATA` to preview your existing transactions. Clear `SENTINEL_LOCAL_PREVIEW` before restarting to restore sign-in.

The first local administrator must be created explicitly; Sentinel never creates a known default account or password. From `C:\Sentinel`, run:

```powershell
.venv\Scripts\python.exe backend\create_admin.py --username admin@example.com
```

The command prompts for the password without putting it in the command line, source code, or git. The migration layer records applied versions in `schema_migrations` and applies the additive `users` and `sessions` migrations automatically at startup. Existing transactions and evidence drafts are preserved.

The frontend authenticates with an HttpOnly `sentinel_session` cookie. The raw session token is never written to SQLite or `localStorage`; only its SHA-256 hash is stored in `sessions`. Sessions expire after 8 hours absolutely or 30 minutes idle, and logout/rotation revokes the prior session. State-changing authenticated requests send the in-memory double-submit token from `GET /api/v1/auth/csrf` in `X-CSRF-Token`. CORS credentials are enabled only for the explicit local origins `http://127.0.0.1:5174` and `http://localhost:5174`; wildcard origins are not used.

Login attempts are limited in the current single-process development server to five failures per IP/username in five minutes. This limiter is intentionally in-memory and must be replaced with a shared store before running multiple API workers.

The evidence tests exercise the deterministic fallback and malformed-model-response recovery. The fallback copies factual values directly from input JSON and the validator rejects unknown fields, mismatches, and packets that do not require human approval.

## Known failure case

See [`docs/failure_case.md`](docs/failure_case.md). In short: a model response that paraphrased a transaction value was rejected by exact source-value validation and routed to the deterministic fallback.
