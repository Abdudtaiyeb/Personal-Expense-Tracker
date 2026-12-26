"""Local rupee ledger: exact paise amounts, transactional inserts, and duplicate checks."""
from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

CATEGORIES = ["Food", "Transport", "Shopping", "Education", "Bills", "Health", "Entertainment", "Groceries", "Rent", "Other"]
DEFAULT_DB = Path(__file__).resolve().parent / ".personal_data" / "expenses.sqlite3"
MAX_PAISE = 100_000_000_000_00


def norm(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def paise(value: object) -> int:
    """Accept positive INR amounts with at most two decimal places; never round silently."""
    s = str(value).strip()
    if re.fullmatch(r"[+-]?(?:₹|INR|Rs\.?)?\s*[0-9,]+(?:\.[0-9]{1,2})?\s*(?:INR|Rs\.?)?", s, re.I) is None:
        raise ValueError("Invalid INR amount")
    s = re.sub(r"(?i)₹|INR|Rs\.?|,|\s", "", s)
    try:
        n = Decimal(s) * 100
    except InvalidOperation as e:
        raise ValueError("Invalid amount") from e
    if not n.is_finite() or n != n.to_integral_value() or not 0 < n <= MAX_PAISE:
        raise ValueError("Amount must be a positive INR value")
    return int(n)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fingerprint(day: str, description: str, amount_paise: int) -> str:
    return _hash(f"{day}\x1f{norm(description)}\x1f{amount_paise}")


def _reference(value: str) -> str | None:
    # Normalise common formatting only; transaction references are never exported.
    value = re.sub(r"\s+", "", str(value)).casefold().strip()
    return _hash(value) if value and value not in {"nan", "none", "-", "n/a"} else None


def _validate(day: str, category: str, description: str, amount: object):
    day = date.fromisoformat(str(day)).isoformat()
    category = str(category).strip()
    description = str(description).strip()
    if category not in CATEGORIES or not description or len(description) > 300:
        raise ValueError("Choose a category and enter a description (max 300 characters)")
    return day, category, description, paise(amount)


@contextmanager
def connection(path: Path = DEFAULT_DB):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(path, timeout=8)
    con.row_factory = sqlite3.Row
    try:
        os.chmod(path, 0o600)
        con.executescript("""
            CREATE TABLE IF NOT EXISTS expense(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              date TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL,
              amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
              source TEXT NOT NULL, reference_hash TEXT UNIQUE, fingerprint TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS expense_fingerprint ON expense(fingerprint);
            CREATE INDEX IF NOT EXISTS expense_date ON expense(date);
            CREATE TABLE IF NOT EXISTS imported_reference(
              reference_hash TEXT PRIMARY KEY, fingerprint TEXT NOT NULL
            );
        """)
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def list_expenses(path: Path = DEFAULT_DB) -> list[dict]:
    with connection(path) as con:
        return [dict(row) for row in con.execute(
            "SELECT id,date,category,description,amount_paise,source FROM expense ORDER BY date DESC,id DESC")]


def add_manual(day: str, category: str, description: str, amount: object, path: Path = DEFAULT_DB) -> int:
    d, c, desc, value = _validate(day, category, description, amount)
    with connection(path) as con:
        cur = con.execute("INSERT INTO expense(date,category,description,amount_paise,source,fingerprint) VALUES(?,?,?,?,?,?)",
                          (d,c,desc,value,"Manual",_fingerprint(d,desc,value)))
        return cur.lastrowid


def _duplicate(con, day, desc, amount, reference):
    fp = _fingerprint(day, desc, amount)
    ref = _reference(reference)
    if ref and con.execute("SELECT 1 FROM imported_reference WHERE reference_hash=?", (ref,)).fetchone():
        return "Same transaction reference already imported"
    # Different explicit references may represent separate, legitimate equal payments.
    if ref:
        matched = con.execute("SELECT 1 FROM expense WHERE fingerprint=? AND reference_hash IS NULL", (fp,)).fetchone()
    else:
        matched = con.execute("SELECT 1 FROM expense WHERE fingerprint=?", (fp,)).fetchone()
    if matched:
        return "Possible duplicate (same date, merchant and amount)"
    return ""


def duplicate_reason(row: dict, path: Path = DEFAULT_DB) -> str:
    try:
        d, _, desc, amount = _validate(row["date"],row["category"],row["description"],row["amount"])
    except (KeyError,ValueError,TypeError):
        return "Invalid fields; review before saving"
    with connection(path) as con:
        return _duplicate(con,d,desc,amount,row.get("reference",""))


def import_expenses(rows: list[dict], source: str, path: Path = DEFAULT_DB) -> dict:
    """Atomically import the selected, successful outgoing transactions only."""
    if source not in {"CSV statement","PDF statement","Existing tracker CSV"}:
        raise ValueError("Unknown source")
    result={"imported":0,"duplicates":0,"excluded":0,"invalid":0}
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        for row in rows:
            if not row.get("include") or row.get("direction") != "Outgoing" or row.get("status") != "Successful":
                result["excluded"] += 1
                continue
            try:
                d,c,desc,amount = _validate(row["date"],row["category"],row["description"],row["amount"])
            except (KeyError,ValueError,TypeError):
                result["invalid"] += 1
                continue
            ref = _reference(row.get("reference",""))
            if _duplicate(con,d,desc,amount,row.get("reference","")):
                result["duplicates"] += 1
                continue
            fp = _fingerprint(d,desc,amount)
            con.execute("INSERT INTO expense(date,category,description,amount_paise,source,reference_hash,fingerprint) VALUES(?,?,?,?,?,?,?)",
                        (d,c,desc,amount,source,ref,fp))
            if ref:
                con.execute("INSERT INTO imported_reference(reference_hash,fingerprint) VALUES(?,?)",(ref,fp))
            result["imported"] += 1
    return result


def delete_expense(expense_id: int, path: Path = DEFAULT_DB) -> bool:
    # Keep imported-reference tombstones to prevent accidental re-import of deleted payments.
    with connection(path) as con:
        return con.execute("DELETE FROM expense WHERE id=?", (int(expense_id),)).rowcount == 1


def csv_export(rows: list[dict]) -> bytes:
    """CSV with spreadsheet-formula escaping of user-entered text."""
    out=io.StringIO(newline="")
    writer=csv.writer(out)
    writer.writerow(["id","date","category","description","amount","source"])
    def safe(s):
        s=str(s)
        return "'" + s if s.lstrip().startswith(("=","+","-","@")) or s.startswith(("\t","\r","\n")) else s
    for r in rows:
        p = int(r["amount_paise"])
        writer.writerow([r["id"],r["date"], safe(r["category"]), safe(r["description"]), f"{p//100}.{p%100:02d}",safe(r["source"])])
    return out.getvalue().encode("utf-8")
