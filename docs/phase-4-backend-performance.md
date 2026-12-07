# Sentinel Phase 4 backend performance and runtime consistency

## Executive summary

Scoring now uses a SQLite index to fetch only the fields it needs from the current merchant’s transactions. This keeps the existing decision rules, their floating-point calculations, and the first-committed score for each transaction ID. The real model, its verified metadata, the effective cutoffs, and the evaluation report are captured together when the process starts. The existing active configuration uses review `0.01` and block `0.05` throughout. Phase 4 keeps the published evaluation files and current model in place.

## Scoring lifecycle and bottlenecks

1. Authentication and CSRF run before the handler. In authenticated mode, the guard validates the session and updates its last-seen time. The handler checks the transaction primary key first. It returns the stored score for an identical request and the existing 409 for a conflicting payload.
2. Previously, a new score read all persisted inputs and scores, decoded both JSON payloads for every row, reconstructed full records in Python, and sorted the inputs by event time. The rules then discarded other merchants’ records. Threshold reads also opened and parsed the metrics file up to three times for one score.
3. Now, one merchant-specific query selects the transaction ID, timestamp, and amount. Python validates those fields, stably sorts them by normalized event time, and uses the original risk calculations. One runtime snapshot supplies the model, calibrator, and both cutoffs for the entire scoring result.
4. The database write still happens after inference. The Phase 2 insert-once policy and authoritative reread remain in place. Evidence transactions and all previously stored scores retain their original behavior. [Scoring handler](../backend/app/api/routes_score.py) · [Rules](../backend/app/risk/rules.py) · [Persistence](../backend/app/models/db.py)

The amount rule uses every stored amount for the merchant, including later events for a backdated score in real mode. Velocity includes both ends of the ten-minute window and adds the submitted transaction. Synthetic preview applies its existing cutoff for future records before running the rules. A time-limited history query would change these results. SQL averages or sum-of-squares variance would also change the order or precision of arithmetic near the amount-spike threshold. The query keeps the amount’s JSON token for Python to decode. Rows with equal event timestamps arrive in the same `created_at DESC, transaction_id` order as before. The probability, decision explanation, and human-review flag use the same policy.

## Query and index changes

Previous history query

```sql
SELECT transaction_payload, score_payload, evidence_case_id, created_at, updated_at
FROM transactions
ORDER BY created_at DESC, transaction_id;
```

Current history query

```sql
SELECT transaction_id,
       json_extract(transaction_payload, '$.timestamp'),
       transaction_payload -> '$.amount'
FROM transactions
WHERE json_extract(transaction_payload, '$.merchant_id') = ?
ORDER BY created_at DESC, transaction_id;
```

Migration 4 adds `idx_transactions_merchant_history`. The leading expression selects the merchant and the remaining fields provide the original tie order without a second database sort. Using an expression index avoids copying values from JSON into separately maintained columns and leaves existing record contents intact. The indexed expression matches the query exactly. The existing queue index and primary key remain useful for their own queries. This history query needs the merchant’s full history, so an event-time range index would bring no benefit to it. [SQLite expression indexes](https://www.sqlite.org/expridx.html) · [SQLite JSON functions](https://www.sqlite.org/json1.html)

Current SQLite must support JSON and the `->` operator introduced in version 3.38. The migration’s build step walks existing transactions once. On an already migrated database, initialization now reads migration versions without issuing DDL. First startup and upgrades take a write lock, recheck the version under that lock, and commit the migration and version entry together. This phase added no tables, columns, or data backfills and ran migrations only on disposable stores. The migration test preserved a previously linked evidence draft and verified repeated application.

## Reproducible benchmark and query plans

Both runs used Windows build 26200, Python 3.11.15, SQLite 3.53.1, and an Intel Core i5-13420H with 12 logical processors. The script populates fresh SQLite databases with deterministic fictional transactions spread over 100 merchants. The workload measures a new score for one of those merchants. Each size uses one warm-up call, 12 sequential scoring samples, six requests split across two worker threads, and an extra single request for Python allocation tracing. The script separately times 12 executions of the history SQL and fetch. The p95 uses nearest rank, which is the maximum for these sample sizes. [Benchmark script](../backend/benchmarks/scoring.py) · [Raw measurements](phase-4-benchmark-results.json)

```powershell
$env:PYTHONPATH = 'backend'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
.\.venv\Scripts\python.exe backend\benchmarks\scoring.py
```

The benchmark calls the actual scoring handler and includes SQLite connection, history decoding, rules, model feature conversion, and score persistence. It uses the same fixed-probability model fixture in both runs and omits HTTP, authentication, and CSRF overhead. SQL-only timings include copying SQLite’s result rows into Python and exclude application JSON decoding. The memory statistic covers traced Python allocations for one score and excludes native SQLite memory or total process use. Timing is from one workstation, and background work overlapped part of the baseline, so treat the observed latencies as local measurements. The row counts, traced statement counts, and query plans provide separate evidence for the optimization.

| Seeded rows | Measurement | Before median / p95, ms | After median / p95, ms |
| ---: | --- | ---: | ---: |
+| 1,000 | Scoring handler | 168.92 / 327.28 | 35.78 / 45.80 |
| 1,000 | History helper | 138.89 / 284.17 | 7.14 / 10.21 |
| 1,000 | SQL execute + fetch | 3.23 / 5.17 | 0.85 / 1.12 |
| 1,000 | Two-worker scoring | 187.73 / 297.99 | 56.30 / 80.78 |
| 1,000 | Fixture inference | 2.34 / 4.33 | 3.77 / 5.09 |
| 10,000 | Scoring handler | 1,948.53 / 2,256.96 | 44.76 / 53.23 |
| 10,000 | History helper | 1,829.18 / 2,120.59 | 13.07 / 14.40 |
| 10,000 | SQL execute + fetch | 190.87 / 397.24 | 1.55 / 1.90 |
| 10,000 | Two-worker scoring | 4,629.68 / 6,042.86 | 73.58 / 90.83 |
| 10,000 | Fixture inference | 3.56 / 12.11 | 3.51 / 5.30 |
| 100,000 | Scoring handler | 21,745.81 / 26,347.23 | 116.04 / 147.38 |
| 100,000 | History helper | 20,803.57 / 25,435.50 | 78.19 / 96.67 |
| 100,000 | SQL execute + fetch | 2,046.57 / 2,212.60 | 48.96 / 56.16 |
| 100,000 | Two-worker scoring | 40,761.28 / 45,045.01 | 234.28 / 244.71 |
| 100,000 | Fixture inference | 4.13 / 7.52 | 4.10 / 6.53 |

| Seeded rows | Traced SQL statements per new score | History rows after workload | Peak traced Python allocations, MiB |
| ---: | ---: | ---: | ---: |
+| 1,000 | 18 → 15 | 1,020 → 30 | 11.015 → 0.046 |
| 10,000 | 18 → 15 | 10,020 → 120 | 108.544 → 0.135 |
| 100,000 | 18 → 15 | 100,020 → 1,020 | 1084.885 → 1.144 |

For all three sizes, the original plan was `SCAN transactions USING INDEX idx_transactions_created_at` and `USE TEMP B-TREE FOR LAST TERM OF ORDER BY`. The optimized plan was `SEARCH transactions USING INDEX idx_transactions_merchant_history (<expr>=?)` with no temporary sort. The search still visits matching rows to read their projected values. The queue’s full-array read remains as required by the current client. [How to read SQLite query plans](https://www.sqlite.org/eqp.html)

The median fixture inference time rose from 2.34 ms to 3.77 ms in the 1,000-row trial. The inference path is the same in both runs, and it was nearly flat in the two larger trials. The benchmark shows the largest savings in reading and decoding history. A merchant with a much larger share of the database will still require more rows, and SQLite still serializes writes. These results establish no production capacity target.

A separate inference-only check loaded the existing trusted model and ran 50 predictions for a fictional transaction, after one warm-up. Feature conversion and prediction measured 32.67 ms median and 58.44 ms p95, with no database involved. This check also confirmed model version `sentinel-lgbm-ulb-v2`, the expected cutoffs, and no runtime configuration warnings.

## Model and threshold consistency

Previously, a scoring request read the metrics file independently of the loaded classifier, and its second review-cutoff read could disagree with the first. Model metadata came from the sidecar, while the metrics endpoint reread its own file. Now a single startup snapshot supplies reporting and inference for the process. The classifier verifies the digest of the actual bytes passed to the deserializer, then checks the payload and sidecar model version, feature order, feature contract, and training status. A missing or incompatible artifact retains the existing unavailable metadata, readiness 503, and 503 for new scores. An existing committed score can still replay.

| Value | Owner |
| --- | --- |
| Model-selected review and block cutoffs | The verified artifact sidecar. |
| Effective review and block cutoffs | The existing metrics precedence, including a configured `SENTINEL_METRICS_PATH` and the existing per-value fallbacks. A restart applies deliberate changes. |
| Reported historical metrics | The existing published report, with its original evaluation cutoffs. |
| Demo configuration | The existing fictional scenario model and its own cutoffs. |

On normal startup the code checks probabilities and ordering and diagnoses mismatched report model versions, feature contracts, and artifact hashes. It also flags an effective cutoff override that differs from the selected artifact cutoffs. The verified local default report and sidecar identify the same model release and agree on review `0.01` and block `0.05`. Settings keep their existing schema and do not add threshold fields. Historical score records keep their original values.

Changing a legacy mismatch to reject scoring or readiness, change an effective cutoff, or rewrite the report would change existing decisions or visible behavior. That enforcement remains pending explicit approval. A mismatch is logged once per startup while existing overrides and response meanings are preserved. Individually unusable metrics values still use the previous defaults. Historically accepted values in reverse order are flagged while their existing decision precedence is preserved. The demo does not load real-model cutoffs. [Runtime snapshot](../backend/app/risk/runtime.py) · [Classifier](../backend/app/risk/classifier.py)

## Files changed

| File | Purpose |
| --- | --- |
| [db.py](../backend/app/models/db.py) | Merchant history projection, migration 4, and a read-only fast path for migration checks. |
| [routes_score.py](../backend/app/api/routes_score.py) | Uses merchant history and one model/cutoff snapshot per score. |
| [routes_metrics.py](../backend/app/api/routes_metrics.py) and [routes_system.py](../backend/app/api/routes_system.py) | Share the startup snapshot for reporting and readiness while keeping their response schemas. |
| [classifier.py](../backend/app/risk/classifier.py) | Verifies the exact model bytes that are deserialized. |
| [runtime.py](../backend/app/risk/runtime.py) | Captures model, selected and effective cutoffs, published report, and configuration diagnostics. |
| [test_scoring_history.py](../backend/tests/test_scoring_history.py) and [test_runtime_model.py](../backend/tests/test_runtime_model.py) | Add parity, migration, validation, fail-closed, and demo isolation checks. |
| [test_api.py](../backend/tests/test_api.py) and [test_api_compatibility.py](../backend/tests/test_api_compatibility.py) | Inject the shared startup snapshot in the existing fixtures. The original assertions remain. |
| [scoring.py](../backend/benchmarks/scoring.py) and [raw results](phase-4-benchmark-results.json) | Reproduce and record the measured workloads. |
| `docs/phase-4-backend-performance.md` | Documents behavior, evidence, and rollback. |

## Verification

The focused run passed **34 tests**, covering exact full-history parity, UTC normalization, merchant isolation, inclusive velocity boundaries, future events, numerical cutoffs, missing history fields, preserved evidence, and repeated migration. Runtime checks covered matching and mismatched model/report identities, absent and malformed cutoffs, startup snapshot stability, readiness, and demo isolation.

The final backend run passed **100 tests in 74.93 seconds**. All 82 previous cases and 18 new cases passed, including all 12 Phase 2 write-integrity cases, all 24 Phase 3 ML integrity cases, and all 28 API method/path pairs and both OpenAPI fingerprints. The suite also verified authentication, local preview, and the hosted read-only entry point with disposable data. The hosted service itself received no test traffic.

All 12 frontend tests passed across three test files, and the production build succeeded in a disposable copy. Vite reported a bundle-size warning. The original frontend files and dependencies were neither built nor rewritten.

## Frontend and artifact integrity

Frontend Git status and diff stayed empty at the start, after the query and migration change, after the runtime change, and at the end. The frontend tree stayed `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54`. The combined SHA-256 of all 39 tracked frontend files stayed `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

| File | SHA-256 before and after |
| --- | --- |
| Active `sentinel-lgbm-ulb-v2.pkl` | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active `sentinel-lgbm-ulb-v2.metadata.json` | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy `sentinel_model.pkl` | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| ULB source `creditcard.csv` | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| Published `docs/metrics.json` | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published `docs/metrics.md` | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

The Phase 3 candidate remained inactive. All database tests and benchmarks used temporary SQLite files. The working changes have not been committed, pushed, or deployed.

## Migration rollback and Phase 5

Take a verified SQLite backup before first applying the migration to a real database. Rehearse on a disposable copy and schedule index creation away from competing writers. To roll back the code, stop the app’s writers and restore the Phase 3 runtime implementation from `147dd740770edfa43b876c5692bba0517a128abe`. The additive index and migration record are compatible with Phase 3. A separately planned schema downgrade can drop just the index and remove the version 4 record in one transaction. Preserve accepted scores and evidence through either operation. Restore a backup only after reconciling any newer writes.

Phase 5 should first test storage parity on disposable snapshots, including stable ordering for equal timestamps, exact numeric round trips, score replay, conflict responses, and atomic evidence writes. Then add a PostgreSQL adapter with a typed merchant lookup and an index that preserves stable tie order. Evaluate SQLAlchemy and Alembic for the adapter and schema revisions. Compare row counts, IDs, timestamps, persisted scores, and evidence links, rehearse restore, and retain SQLite for the isolated demo. Test contention and size the connection pool before a cutover. Hold writers during final validation, keep a rollback snapshot, and reconcile newly accepted writes before any storage rollback. Keep the API schema and frontend frozen and obtain approval for any policy change.
