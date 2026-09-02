# Sentinel held-out metrics

- Dataset: **local synthetic demo data (not Kaggle metrics)**
- Split: **time-based 70% train / 15% calibration / 15% held-out test**
- Selected threshold: **0.0700** (minimum calibration cost)

| Precision | Recall | F1 | PR-AUC |
|---:|---:|---:|---:|
| 0.9730 | 0.8780 | 0.9231 | 0.9894 |

## Confusion matrix

Rows are actual [non-fraud, fraud]; columns are predicted [non-fraud, fraud].

`[[858, 1], [5, 36]]`

## Cost table

| Threshold | False-positive cost | False-negative cost | Total cost |
|---:|---:|---:|---:|
| 0.0700 | 1 | 125 | 126 |
| 0.1000 | 1 | 125 | 126 |
| 0.3000 | 1 | 175 | 176 |
| 0.5000 | 0 | 175 | 175 |
| 0.6200 | 0 | 175 | 175 |
| 0.8000 | 0 | 200 | 200 |
| 0.9000 | 0 | 200 | 200 |

Cost assumptions are explicit in `backend/app/config.py`: false negative = 25, false positive = 1.
