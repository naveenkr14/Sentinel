# Sentinel

Sentinel is a web dashboard for reviewing card payments that might be fraudulent. It gives reviewers a risk score, explains why a payment was flagged, and helps them prepare evidence for a disputed payment. A person makes the final decision. Sentinel never blocks an account or submits a dispute on its own.

## Live Demo

**[Try Sentinel Live](https://sentinel-fraud-demo.onrender.com/)**

Explore the dashboard, fraud review queue, evidence drafts, and model metrics using fictional payment data. The hosted demo is read-only and requires no sign-in.

## What you can do

- **Dashboard** shows recent payments and lets you score a new one.
- **Queue** lets you search and filter payments and see why each one was cleared or flagged.
- **Evidence** shows draft documents based on the original payment details.
- **Metrics** shows how often the scoring system catches fraud or flags legitimate payments.
- **Settings** shows whether the app is running and which scoring and sign-in rules are active.

## Try the demo

The demo includes 28 fictional payments and four evidence drafts. It stores them in a separate local database. You can try it without signing in, downloading a dataset, or training a model.

### 1. Install the requirements

You’ll need Python 3.11 or newer and Node.js 22.12 or newer. From the project folder in PowerShell, run:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
npm --prefix frontend ci
```

### 2. Start the server

Keep this PowerShell window open while you use the demo.

```powershell
$env:SENTINEL_LOCAL_PREVIEW = '1'
$env:SENTINEL_DEMO_DATA = '1'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-proxy-headers
```

### 3. Open the dashboard

In a second PowerShell window, run this from the project folder:

```powershell
npm --prefix frontend run dev
```

Open the [Sentinel dashboard](http://127.0.0.1:5174/). To try scoring, choose a fictional payment under **Synthetic example** and click **Score transaction**.

## Share a demo on Render

The hosted demo lets visitors browse the fictional payments, evidence drafts, and metrics. It uses example data and is read-only.

[Deploy to Render](https://render.com/deploy?repo=https://github.com/naveenkr14/Sentinel)

## Train on payment data

Download `creditcard.csv` and save it as `data/creditcard.csv`. [Credit Card Fraud Detection dataset on Kaggle](https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud)

Stop the demo server. In the same PowerShell window, clear the demo settings, train the model, and create an account if this is your first time signing in.

```powershell
Remove-Item Env:SENTINEL_LOCAL_PREVIEW, Env:SENTINEL_DEMO_DATA -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe backend\training\train.py
.\.venv\Scripts\python.exe backend\create_admin.py --username admin@example.com
```

Use your own email address in the last command. Enter a password when prompted. Start the server again with the command in step 2, leaving out the two lines that begin with `$env:`. Sign in from the dashboard.

Training uses earlier payments to learn and later payments to check how well the model works. The demo has its own results based on fictional payments. [See the model evaluation](docs/metrics.md).

## Run the checks

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests
npm --prefix frontend test
npm --prefix frontend run build
```

[Technical overview](docs/architecture.md) · [MIT License](LICENSE)
