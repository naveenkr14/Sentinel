# Sentinel Phase 3 machine learning correctness

## Executive summary

Sentinel now makes four separate chronological partitions for model fitting, calibration, validation, and the final test. A cut can only fall between distinct timestamps, so identical model inputs cannot land on opposite sides. The training workflow retains every observation and reports identical inputs with conflicting labels. A candidate run on the local ULB dataset completed with all 284,807 rows and zero cross-partition canonical input overlap. The active artifact, published metrics, fraud decision policy, API, and frontend stayed in place.

## Root cause and original pipeline

At starting commit `54c85ea9002b3751d3548a0ddfcf91d1b5c4a209`, the split code sorted only by `Time` and assigned groups to adjacent rows with the same feature values **and** label. It searched cumulative group sizes for the target boundary, then used the returned group position as a row offset. Those positions differ as soon as a group has multiple rows. Tied timestamps could also separate duplicate inputs in the sorted order, and different labels split identical inputs into distinct groups. The calibration tail was sliced separately by row count, so it shared none of the outer splitter’s intended protections. [Original splitter, lines 42–50](https://github.com/naveenkr14/Sentinel/blob/54c85ea9002b3751d3548a0ddfcf91d1b5c4a209/backend/training/splitting.py#L42-L50) · [Original calibration cut, lines 149–157](https://github.com/naveenkr14/Sentinel/blob/54c85ea9002b3751d3548a0ddfcf91d1b5c4a209/backend/training/train.py#L149-L157) · [Phase 1 audit](backend-audit.md#6-machine-learning-and-fraud-engine-assessment)

The pre-change regression reproduced one group of four identical inputs broken across partitions of 8, 2, and 5 rows. The same test passes with the corrected splitter. A separate read-only reconstruction on the current ULB CSV with the old parser and splitter reproduced the historical published train, validation, and test counts. That reconstruction shared a timestamp across each adjacent boundary, including the calibration cut. It found zero identical model-input groups crossing those particular boundaries. The synthetic regression demonstrates the defect without establishing that it inflated the historical published metrics.

| Stage | Original workflow | Phase 3 workflow |
| --- | --- | --- |
| Load | Read the CSV with the default numeric parser and validate it. The CLI validated again. | Hash the same bytes that are parsed and validate once. Preserve round-trip float values and record source size. |
| Split | Aim for 70% training, 15% validation, and 15% test. Slice the last 20% of training for calibration. | Choose the three cuts together with target shares of 56%, 14%, 15%, and 15%. Keep whole timestamps and require both classes in each partition. |
| Fit | Fit LightGBM on the earlier training rows. Validation features and labels informed early stopping. | Fit the same class-weighted LightGBM architecture with the existing 1,000 estimator setting. Fitting has no access to calibration, validation, or test rows. |
| Calibrate and set thresholds | Fit optional Platt calibration on the sliced training tail. Compare validation Brier scores and select thresholds on validation. | Preserve those selection rules with a chronologically separate calibration set. The test rows enter the prediction and evaluation code only after thresholds are set. |
| Evaluate and save | Report validation and test metrics and write a pickled model and a checksum sidecar. | Keep the serializer and metric definitions. Add partition and input provenance. An isolated output directory keeps a candidate and its reports separate from runtime paths. |

## Duplicate identity, chronology, and calibration

The key is the exact canonical `ulb-v1` feature vector, in order: elapsed-seconds `Time`, `V1` through `V28`, and `Amount`. The key excludes `Class`, CSV row positions, and DataFrame indices. The pipeline uses the same finite float64 features as inference and applies no extra rounding or approximate matching. Two rows with the same input and different labels stay together. Their disagreement is counted and both original labels are retained. [Shared features](../backend/app/ml/features.py) · [Dataset validation](../backend/training/validation.py)

The splitter sorts by canonical time and then uses the remaining features and label to make the order within each timestamp deterministic. It finds the latest feasible starts for later partitions, then picks each available cut nearest its target share, preferring the earlier cut on a tie. This leaves enough rows and both classes for the remaining splits, even when fraud is rare. Different records that share a timestamp stay together because they have no reliable earlier/later order. Very large groups may shift the cuts. If every valid sequence of cuts would leave a partition too small or without one class, training fails with row, fraud, and timestamp counts. The calibration minimum is 20 rows. No record is dropped or moved ahead of an earlier transaction to repair a split. [Splitter](../backend/training/splitting.py)

Calibration fits a logistic model on the base model’s predictions from the separate calibration window. Validation decides whether its probabilities improve Brier score, a measure of probability error. Validation also chooses the review and block cutoffs under the existing recall and cost rules. The test set gives one final measurement with those choices fixed. The shared feature conversion learns no parameters. [Training](../backend/training/train.py) · [Threshold selection](../backend/app/risk/decision.py) · [Evaluation](../backend/app/risk/evaluation.py) · [LightGBM fit documentation](https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.LGBMClassifier.html)

## Dataset validation and reproducibility

The CSV must contain the canonical features and binary `Class` in the expected order. Validation rejects empty data, missing or extra fields, duplicate column names, wrong column order, unsupported numeric types, missing values, infinities, invalid labels, out-of-range elapsed time, and negative amounts. The splitter separately checks minimum partition sizes and class coverage. Column validation is strict and no record or label is changed to make the dataset pass. CSV parsing uses the round-trip converter available in the installed pandas version. [pandas CSV parsing](https://pandas.pydata.org/pandas-docs/stable/reference/api/pandas.read_csv.html)

The report records the byte checksum and size for file input, feature contract, duplicate and conflicting-label counts, split offsets and actual ratios, fraud counts, time ranges, overlap verification, random seed, relevant library versions, and training settings. A strictly increasing boundary proves zero cross-partition exact input overlap because time is part of the key. Tests also check feature keys directly. In-memory synthetic fixtures use a recorded seed and have no source CSV checksum. Synthetic model artifacts are explicitly labeled and the existing runtime loader rejects them. The real candidate uses the existing artifact serialization with additive report fields. [Artifact format](../backend/app/risk/classifier.py) · [Training report code](../backend/training/train.py)

## Local ULB candidate evaluation

The source file contained 150,828,752 bytes with SHA-256 `76274b691b16a6c49d3f159c883398e03ccd6d1ee12d9d8ee38f4b4b98551a89`. It contained 284,807 rows, including 492 fraud rows. There were 773 duplicate input groups, 1,854 observations in those groups, and 1,081 copies beyond the first occurrence. No duplicate input groups had conflicting labels. The run retained all rows. It used seed 7, four LightGBM threads, LightGBM 4.7.0, NumPy 2.4.6, pandas 3.0.5, and scikit-learn 1.9.0.

| Partition | Rows | Fraud | Share | Elapsed seconds |
| --- | ---: | ---: | ---: | --- |
| Model fit | 159,492 | 356 | 56.000% | 0–112,555 |
| Calibration | 39,872 | 28 | 14.000% | 112,558–132,928 |
| Validation | 42,722 | 56 | 15.000% | 132,929–151,328 |
| Held-out test | 42,721 | 52 | 15.000% | 151,329–172,792 |

| Metric | Validation | Held-out test |
| --- | ---: | ---: |
| ROC-AUC | 0.955632 | 0.925348 |
| Average precision, reported as PR-AUC | 0.844585 | 0.727896 |
| Precision | 0.429825 | 0.383838 |
| Recall and true-positive rate | 0.875000 | 0.730769 |
| F1 | 0.576471 | 0.503311 |
| False-positive rate | 0.001523 | 0.001430 |
| Brier score | 0.00055676 | 0.00065975 |
| Confusion matrix, actual class by predicted class | `[[42601, 65], [7, 49]]` | `[[42608, 61], [14, 38]]` |
| Expected cost at the block threshold | 240 | 411 |

The candidate selected review `0.01` and block `0.03` on validation. Its raw validation Brier score was `0.00055676`, compared with `0.00062856` after fitting Platt calibration. The run kept the raw probabilities. The threshold metrics above use the candidate block cutoff. Cost counts a missed fraud as 25 and a false positive as 1. These model-only figures do not measure the full merchant-rule decision path or a financial outcome. No candidate output was activated.

The older reconstruction produced model fit, calibration, validation, and test sizes of 158,920 / 39,730 / 42,539 / 43,618, respectively. The historical report also used a different block cutoff. The changed time windows, model fitting procedure, numeric parser, and threshold make the historical and candidate results unsuitable for an uplift claim. A future promotion decision needs a common untouched evaluation window with the same comparison conditions and explicit analyst workload criteria. [Historical metrics](metrics.md)

To repeat the isolated run, pass a new directory as the destination. It receives the candidate model, sidecar, and JSON and Markdown reports. The candidate artifact in this run had SHA-256 `ed6bc9f371fc1ed0d13a2f9482b1743fdf381c71419dff633c5aa9d1e2dcc795`. Pickle bytes and report timestamps are not a portability or cross-version reproducibility guarantee.

```powershell
$candidate = Join-Path $env:TEMP ("sentinel-candidate-" + [guid]::NewGuid())
.\.venv\Scripts\python.exe backend\training\train.py --data data\creditcard.csv --output-dir $candidate --seed 7 --jobs 4
```

## Files and rollback

| File | Change |
| --- | --- |
| [splitting.py](../backend/training/splitting.py) | Adds deterministic feasible cuts and an independent calibration partition. |
| [validation.py](../backend/training/validation.py) | Adds exact input diagnostics and hashes the parsed CSV bytes. |
| [train.py](../backend/training/train.py) | Separates fitting from validation, records reproducibility details, and supports isolated output. |
| [test_ml_integrity.py](../backend/tests/test_ml_integrity.py) | Reproduces the defect and tests partition integrity, validation, evaluation order, and candidate metadata. |
| `docs/phase-3-ml-correctness.md` | Records verification, candidate evaluation, and rollout limits. |

For a code rollback, restore the three training files from `54c85ea9002b3751d3548a0ddfcf91d1b5c4a209` after retaining any candidate report needed for comparison. There is no schema rollback or active artifact restore to perform. The audit’s training split defect would return with the old code, so use the isolated candidate workflow before generating future evaluation claims.

## Automated verification

| Check | Result |
| --- | --- |
| Pre-change duplicate regression | Failed as expected because copies crossed partition boundaries. |
| Training, features, and Phase 3 targeted suite | 31 passed. |
| Complete backend suite | **82 passed in 28.37 seconds**, including all 58 previous and 24 new cases. |
| OpenAPI and Phase 2 persistence | All 28 method/path pairs and both OpenAPI fingerprints matched. All 12 Phase 2 write integrity cases passed. |
| Demo and preview | Hosted read-only startup and local preview workflows passed against isolated temporary databases. The suite exercised the actual hosted entry point with a static fixture. |

New cases check partition ordering and independence, large duplicate groups, shuffled input, identical timestamps, conflicting labels without rounding, failure on impossible splits, feature and label validation, exact CSV checksums, fit/calibration/validation isolation, test access after threshold selection, candidate sidecar consistency, runtime feature order, and synthetic output isolation. Frontend-specific tests and builds were already verified in Phase 2 and were not rerun for these offline changes. The Python suite made no requests to the live demo.

## Frontend and active model integrity

Frontend Git status and diff were empty before and after. Its Git tree remained `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54`. The checksum across all 39 tracked working-copy frontend files matched Phase 2 and remained `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

| Local file | SHA-256 before and after |
| --- | --- |
| Active `sentinel-lgbm-ulb-v2.pkl` | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active `sentinel-lgbm-ulb-v2.metadata.json` | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy `sentinel_model.pkl` | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Published `docs/metrics.json` | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published `docs/metrics.md` | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

The active sidecar’s artifact digest matches the active model file. The source CSV digest also matched its starting value. This is local integrity verification. No commit, push, deployment, or live model activation occurred during Phase 3.

## Remaining limitations and proposed Phase 4

Phase 4 should bind the loaded model, calibrator, and effective thresholds to one verified release while preserving existing API behavior. Establish score parity fixtures before changing threshold ownership. Measure the cost of full-history reads, then evaluate narrowing merchant history queries against fixtures, including backdated events and existing rule semantics. Keep any candidate promotion outside those refactors until a controlled comparison supports it and the owner approves.

The model input contract has no cardholder or merchant identifier for testing correlated examples beyond exact inputs. Strict time boundaries and exact input checks address the audited leakage mechanism. The dataset covers one historical time window, and the Phase 3 run establishes offline evaluation on that source only.
