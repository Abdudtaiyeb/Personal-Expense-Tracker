# Personal Expense Tracker — personal edition

A local-only personal finance extension maintained separately from the submitted CS50P coursework. It does not alter or replace the course submission. It supports manually entering expenses and importing reviewed transactions from CSV and text-based PDF statements. It does not connect to a bank, Google Pay account or live transaction API.

## Run on Linux

Use the personal edition folder:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./run.sh
```

On the existing laptop the virtual environment is already prepared. Launch with `./run.sh` from this directory. The personal app listens only on http://127.0.0.1:8502 (separate from the original tracker on port 8501). Use Ctrl+C to stop the app.

## Import a statement

1. Download your statement from Google Pay (or use a bank CSV).
2. Open **Import statement** and choose the file. CSV tables are parsed locally; text-based PDFs offer extracted tables and a conservative dated-block text parser. A scanned or password-protected PDF may need to be exported or converted locally first. A PDF layout that does not extract correctly should not be imported; use a CSV export or manually enter verified entries.
3. Map the relevant date, merchant, amount, debit/credit, transaction type, status and optional reference columns. If the statement doesn't specify status, confirm that it is a completed-transaction export only if you have verified this. Never assume that a signed amount convention matches your bank without checking.
4. Click **Prepare review**. Inspect the rows, correct descriptions and categories and confirm direction/status. Only select successful outgoing expenses. Incoming payments, refunds, self-transfers, failed/pending payments and uncertain rows are intentionally not preselected.
5. Click **Import selected expenses**. The ledger rejects repeated transaction references and possible duplicate date/description/amount combinations; distinct transaction references permit legitimate equal-value payments. A hash of each reference is retained to block accidental repeated imports. A possible duplicate without a reference is deliberately skipped; inspect the ledger and add it manually only if you have confirmed that it is a separate real payment.
6. See totals and charts in **Overview**. Export the full expense ledger as CSV.

The personal edition recognises a Google Pay e-statement with dated Paid to, Received from, and Self transfer rows and UPI transaction references. Some exports omit settlement status: confirm completion before selecting outgoing expenses. Layouts vary; verify the extraction against your actual statement before approving rows. The app is an expense log, not a bank reconciliation or accounting service.

## Organise imported expenses

In **Expense ledger**, search for a description and filter categories. Open **Edit one expense using text boxes**, select a saved transaction and type its new category or description; custom categories are created automatically. Use the bulk editable table to change several rows and save once. Only labels change: the original date, amount, source, reference hash and duplicate-detection fingerprint are preserved. New categories appear in the analytics filters and charts. You can also type a custom category at import review or when recording a manual expense.

## Custom graphs

In Overview, filter by date range, categories and source. Choose a daily, weekly (Monday-start) or monthly spending trend, a bar/line/area style, spending/cumulative spending/transaction count, and accent colour. Change the category breakdown between donut and horizontal bars; adjust the top-payees list and export only filtered expenses. Charts and summaries use the same filters. Averages and group totals are calculated from integer paise; graph rendering uses rupees for display.

## Data and privacy

The raw statement remains in local app memory while you review it. Only approved date, category, description, integer paise amount, source label, and hashes needed for deduplication are written to `.personal_data/expenses.sqlite3`. That database is private and ignored in Git, as are uploads, exports, virtual environments and local caches. Do not upload a real PDF, CSV or database to GitHub. The original course expense CSV is not silently copied. If desired, upload it explicitly under the same CSV importer, select the existing outgoing-expense convention, and review the rows.

## Modules

For a beginner-friendly walkthrough of the complete system, see [Architecture and study guide](ARCHITECTURE.md).

- `app.py`: Streamlit front end and preview/review workflow.
- `importers.py`: local PDF/CSV extraction, field mapping and conservative transaction classification.
- `analytics.py`: filters, exact-paise time series and breakdowns, interactive chart definitions.
- `ledger.py`: transactional SQLite storage, integer paise validation, duplicate checks and safe CSV export.
- `tests/`: automated synthetic data regression tests.
- `fixtures/demo_statement.csv`: fictional payments, credits, refund, self-transfer and failed payment.

Use `python -m pytest -q` inside the personal environment to run tests.
