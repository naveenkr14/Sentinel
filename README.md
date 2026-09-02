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

The backend is FastAPI + Pydantic with SQLite persistence. The frontend is React + Vite + TypeScript, with Recharts for evaluation views. Postgres, authentication, and Docker are intentionally future work for this time-boxed build.

## Run locally

1. Put Kaggle's ULB `creditcard.csv` in `backend/training/data/` (the raw dataset is not committed).
2. Install Python dependencies from `backend/requirements.txt`.
3. Train and generate measured artifacts:

   ```powershell
   cd backend
   python training/train.py
   ```

   For a pipeline smoke test without the Kaggle data, use `python training/train.py --demo`; the output is labeled synthetic demo data and must not be presented as the ULB result.

4. Start the API and frontend in separate terminals:

   ```powershell
   uvicorn app.main:app --app-dir backend --reload
   cd frontend
   npm install
   npm run dev
   ```

Open `http://localhost:5173`. The API docs are at `http://localhost:8000/docs`.

## Measured evaluation

`backend/training/train.py` sorts by `Time`, trains on the earliest 70%, chooses the threshold on the next 15% calibration slice, and reports precision, recall, F1, PR-AUC, confusion matrix, and a cost table on the final 15% held-out slice. The threshold minimizes `25 × false negatives + 1 × false positives`; both costs are named in `backend/app/config.py`.

Run training before treating `docs/metrics.md` or `docs/metrics.json` as evaluation results. The checked-in repository deliberately contains no hand-typed Kaggle numbers because the raw dataset and resulting artifact are local inputs.

## Verification

```powershell
pytest backend/tests/test_rules.py backend/tests/test_decision.py backend/tests/test_evidence_agent.py
```

The evidence tests exercise the deterministic fallback and malformed-model-response recovery. The fallback copies factual values directly from input JSON and the validator rejects unknown fields, mismatches, and packets that do not require human approval.

## Known failure case

See [`docs/failure_case.md`](docs/failure_case.md). In short: a model response that paraphrased a transaction value was rejected by exact source-value validation and routed to the deterministic fallback.
