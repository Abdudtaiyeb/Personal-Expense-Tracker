# Personal Expense Tracker — architecture and study guide

This guide describes the personal edition, not the earlier CS50P coursework. The
application helps you record expenses, import statements, organise transactions,
and understand spending. It runs on your own computer; it does not access a bank
account, sync live with Google Pay, or require an internet service.

## 1. The big picture

```text
Local browser (Streamlit)
        |
        v
app.py — screens, forms, review and orchestration
        |
        +--> importers.py — PDF/CSV -> candidate transactions
        |        |
        |        v
        |    Human reviews and approves selected outgoing expenses
        |        |
        +--------+--> ledger.py — validate, deduplicate, store / edit / export
        |                     |
        |                     v
        |                  SQLite file
        |                     |
        +<--------------------+ saved rows
        |
        +--> analytics.py — filters, summaries, trends, chart specifications
        |
        v
Interactive graphs, ledger and CSV exports
```

This is a **local, modular monolith**. It is one Python application with four
source modules, not four servers or services. The browser communicates with
the local Streamlit process; Python handles the interface logic, processing and
storage. There is no separate REST API or JavaScript application to maintain.

## 2. What each file does, and why

| File | Purpose | Reason for separation |
| --- | --- | --- |
| app.py | Overview, Add expense, Import statement, Expense ledger; widget state and calls to other modules | UI code can change without rewriting persistence or calculations |
| importers.py | Read CSV/PDF, map columns, interpret dates, classify payment type/status, propose categories | File formats vary and parsing is best tested independently |
| ledger.py | Validate money/labels, maintain SQLite tables, check duplicates, save, edit, delete, export | The database layer owns the rules that protect stored data |
| analytics.py | Filter saved rows, group by time/category/payee, create charts | Calculations are reusable and independently testable |
| run.sh | Start Streamlit using this project's virtual environment | One reproducible launch command |
| requirements.txt | Streamlit, pandas, pdfplumber, Altair and pytest | Recreates the project's dependencies |
| tests/ | Independent automated tests for the three processing modules | Regressions can be caught without risking real transactions |
| fixtures/ | Fictional statement for trying the import workflow | Safe practice data without exposing anyone's finances |

Python provides the program logic. Pandas represents tabular statement data
and helps produce data frames for charts and tables. pdfplumber extracts text
and tables from text-based PDFs. Altair describes interactive charts (Vega-Lite
specifications). Streamlit displays forms, tables and charts using the browser.
SQLite is included with Python; unlike MongoDB, it does not need a running
database server. Pytest is for development tests, not financial calculations.

## 3. Step-by-step execution

1. Run `./run.sh`. The shell script changes to this folder and runs the installed
   Python interpreter inside `.venv`.
2. Streamlit serves the app on `127.0.0.1:8502`. This is the computer's own
   loopback address.
3. `main()` in app.py sets up the page, reads the ledger, displays total and
   average spending, and builds four tabs.
4. When a widget changes, Streamlit reruns the script. Session state preserves
   a review, the selected tab and user inputs between reruns. The actual expenses
   are persisted in SQLite instead of session state, so they survive a restart.
5. The UI invokes module functions to read or write expenses. After a successful
   write, the UI reruns so that the charts and ledger can reflect the new data.

### Manual entry

Date, description, category and amount are sent to `add_manual()`.
The ledger validates the date and labels, converts rupees to integer paise,
and inserts a row with source "Manual". Custom category spellings are
normalised and matched to existing categories.

### Statement import

1. A local CSV or PDF is selected (maximum 15 MB; up to 10,000 table rows or
   100 PDF pages). The file is read in the Streamlit session.
2. `read_csv()` or `read_pdf()` extracts text/table data. File identity includes
   the type and SHA-256 content hash; repeated UI reruns reuse the extracted data.
   Replacing/removing the upload clears its stored preview and extraction.
3. The CSV/table workflow lets you map dates, descriptions, amounts, references,
   debit/credit, status and optional categories. The GPay text workflow recognises
   its transaction header and UPI reference layout and extracts dated blocks.
4. `candidates_from_table()` or `candidates_from_pdf_text()` produces candidate
   rows. These are **not saved expenses yet**. Regular expressions identify
   wording such as "Paid to", "Received from", "Self transfer" and "Refund".
   A separate status classifier identifies failed/pending/successful payments.
5. `make_candidate()` normalises dates and amounts and proposes a category using
   description keywords (e.g. "Metro" -> Transport). The category is a suggestion,
   not an AI prediction. You can edit it and the description.
6. `duplicate_reasons()` checks the entire preview against the ledger using
   a single database connection. Invalid or possible duplicate rows are
   not preselected. Ambiguous/missing status requires your verification.
7. Review and explicitly click **Import selected expenses**. Even if an
   unselected or invalid row has appeared in the editor, `import_expenses()`
   performs its own eligibility, field and duplicate checks before insertion.
8. A single database transaction saves accepted rows. The success message
   distinguishes imported, duplicate, excluded and invalid counts.

The parser uses deterministic rules and regular expressions, not machine
learning. Different banks may format text, signs or direction differently.
For statements without status, only confirm completion when you have verified
it. Scanned or encrypted PDFs may need local conversion. An expense log does
not calculate bank balance or reconcile refunds, transfers and incoming funds.

## 4. Database design

The database is `.personal_data/expenses.sqlite3` in the personal edition.
It is ignored by Git, and the program uses private directory/file permissions.
There are two tables:

```text
expense
  id              integer primary key, auto-incremented
  date            ISO date (YYYY-MM-DD)
  category        editable display label
  description     editable display label
  amount_paise    positive integer, never stored as a float
  source          Manual / CSV statement / PDF statement / Existing tracker CSV
  reference_hash  optional unique hash of payment reference
  fingerprint     hash of original date + normalised description + amount

imported_reference
  reference_hash  primary key
  fingerprint     associated original transaction fingerprint
```

Indexes on expense date and fingerprint help chronological sorting and duplicate
lookups. A hash is a deterministic digest, not encryption. It lets us recognise
reference numbers without keeping the original references in the DB/CSV export.
The reference table retains hashes even if a referenced expense is deleted,
so accidentally importing the same statement cannot silently recreate it.

SQL statements use parameter placeholders rather than interpolating user text.
The connection context manager commits on success, rolls back on exceptions
and always closes. Imports and label edits explicitly obtain a write transaction.
This makes the accepted changes atomic, rather than saving half a failed batch.

## 5. Algorithms, with examples

### Exact money

```text
₹120.50 -> 12,050 paise
₹ 39.75 ->  3,975 paise
Total   -> 16,025 paise -> display ₹160.25
```

Decimal parses the input and rejects invalid values and more than two fractional
digits. Integer addition prevents binary floating-point rounding errors from
accumulating. Charts display rupees after aggregation. Average metrics use
integer division: values smaller than one paise are truncated. The CSV export
formats the stored integer exactly, and escapes formula-like user text.

### Duplicate detection

Given a candidate expense:
- Normalise the optional UPI/reference ID (case and whitespace), then hash it.
- Hash the original date, normalised description and paise amount.
- If the reference hash already exists, skip it.
- Otherwise check the fingerprint. With no reference, any matching fingerprint
  is a possible duplicate. With a new reference, only a matching unreferenced
  expense is considered a possible duplicate. Different explicit references
  can represent real equal-value purchases.
- Repeat this check at commit time, inside the write transaction.

Editing "Coffee shop" to "Campus canteen" does not alter the original reference
hash or fingerprint. A repeated statement can still be recognised. The
single-expense and bulk-editor UI both call `update_expense_labels()`, which
validates edits atomically and supports comparing old labels to reject stale
changes. Amount/date/source cannot be changed by the label editor.

### Graphs and aggregation

Every graph uses the same filters: inclusive start/end date, selected categories
and source. The program groups transactions in dictionaries (hash maps).
For example, if fictional transactions are Food ₹120, Food ₹80 and Transport ₹40:
- Total spend = ₹240; transactions = 3; average = ₹80.
- Food = ₹200, 83.3% of total; Transport = ₹40, 16.7%.

For time trends, each date is converted into a daily, weekly (Monday-start) or
monthly (first day) bucket. Each bucket tracks spending and the number of
transactions. Empty periods are inserted with zero values, so a chart does not
pretend that missing dates were continuous spending. A running total gives
cumulative spending. Payee grouping is case-insensitive and whitespace-normalised.
The top-N payees are sorted by total; percentage shares remain relative to the
entire filtered dataset, not just the top N.

## 6. Optimization performed

Rather than aggressively removing safeguards, the cleanup targets repeated work:
- A statement preview used to open and initialise a SQLite connection per row.
  Now it opens one connection and uses an ordered read snapshot for the whole
  batch. The same indexed duplicate logic is reused at import.
- Import computes the reference hash/fingerprint once per candidate, rather
  than repeating hash operations. Existing category spellings are loaded once
  into a dictionary for the batch.
- Table parsing uses dictionaries instead of building a pandas Series for every
  row. Unused imports are removed; PDF layout recognition is reused.
- Ledger search normalises the query once and uses a set for category membership.
  Dashboard date boundaries decode only the two relevant dates.
- Preview reset clears extracted content and prevents one file's editor state
  from being reused for another file.

Fictional 1,000-row benchmark, median of five runs on this laptop:

| Operation | Before | After |
| --- | ---: | ---: |
| Duplicate preview (500 existing, 500 new) | 597.6 ms | 33.3 ms |
| Table -> candidate rows | 231.1 ms | 81.7 ms |
| Import 1,000 new rows | 119.8 ms | 54.3 ms |

These timings measure particular Python/database functions, not end-to-end PDF
extraction or browser load. They will vary by hardware, data and conditions.
No database schema migration, user data changes or extra dependency is required.

## 7. Why this design instead of a more complicated system?

For one user's expenses, a web API, separate frontend, authentication service,
cloud database and background workers would create more installation and privacy
risks than benefits. Streamlit + SQLite is appropriate for local, single-user
use. Modules isolate the responsibilities that do benefit from separation.
The program is not an accounting platform or multi-user network financial service.
If data grew to hundreds of thousands of records, SQL-side filtering, pagination
and aggregations could improve memory and UI response. That scale does not justify
adding infrastructure now.

## 8. Read and experiment in this order

1. run.sh, then app.py's main() — how the project starts.
2. ledger.py's paise(), connection(), add_manual() and list_expenses() — data flow.
3. importers.py's candidates_from_table() and make_candidate() — how raw records
   become structured, reviewable rows.
4. ledger.py's duplicate_reasons() and import_expenses() — why files are not
   directly written into the database.
5. analytics.py's filter_rows(), trend_rows() and breakdown() — the mathematical
   logic before charts appear.
6. The source tests — check how expected results and safety rules are asserted.

Try running the tests in the personal environment:

```sh
.venv/bin/python -m pytest -q
```

Open the app with `./run.sh`. To experiment without changing your real ledger,
set PERSONAL_TRACKER_DB to a new temporary database file when starting a
separate local test session (and use a different port if the main app is running).
Use only the fictional CSV in fixtures. Do not upload your real statement,
exports, database or virtual environment to a public repository.

The optimized edition is separate from the submitted CS50P project. It never
writes to the coursework files or its original expense CSV.
