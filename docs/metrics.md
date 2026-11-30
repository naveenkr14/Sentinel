# Sentinel real-model evaluation

- Model version: **sentinel-lgbm-ulb-v2**
- Dataset: **ULB creditcard.csv** (284807 rows)
- Duplicate policy: **retain_exact_duplicates_as_published; keep_duplicate_groups_atomic_across_splits** (1081 duplicate rows after first occurrence)
- Split: **chronological 70% train / 15% validation / 15% held-out test; exact duplicate groups kept atomic**
- Decision thresholds: review **0.0100**, block **0.0500**

## Validation metrics

| ROC-AUC | PR-AUC | Precision | Recall | F1 | FPR | TPR |
|---:|---:|---:|---:|---:|---:|---:|
| 0.9492 | 0.8351 | 0.6970 | 0.8364 | 0.7603 | 0.0005 | 0.8364 |

## Held-out test metrics

| ROC-AUC | PR-AUC | Precision | Recall | F1 | FPR | TPR |
|---:|---:|---:|---:|---:|---:|---:|
| 0.9363 | 0.7278 | 0.6610 | 0.7222 | 0.6903 | 0.0005 | 0.7222 |

Rows in the confusion matrix are actual [legitimate, fraud]; columns are predicted [legitimate, fraud].
Validation confusion matrix: `[[42464, 20], [9, 46]]`
Test confusion matrix: `[[43544, 20], [15, 39]]`

The model uses `scale_pos_weight = training legitimate count / training fraud count`; threshold selection minimizes the configured validation cost above the review threshold.
