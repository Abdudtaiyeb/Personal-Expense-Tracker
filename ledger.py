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


def normalize_category(category: str) -> str:
    if not isinstance(category, str):
        raise ValueError("Category must be text")
    category = " ".join(category.split())
    if not category or len(category) > 60:
        raise ValueError("Enter a category of 1–60 characters")
    # Preserve the built-in spelling while allowing any custom category.
    return next((c for c in CATEGORIES if norm(c)==norm(category)), category)


def _validate_labels(category: str, description: str):
    category = normalize_category(category)
    if not isinstance(description, str):
        raise ValueError("Description must be text")
    description = description.strip()
    if not description or len(description) > 300:
        raise ValueError("Enter a description of 1–300 characters")
    return category, description


def _canonical_category(con, category: str) -> str:
    # Reuse an existing custom category's spelling to avoid accidental duplicate labels.
    for row in con.execute("SELECT DISTINCT category FROM expense"):
        if norm(row[0])==norm(category):
            return row[0]
    return category


def category_options(rows: list[dict], include_defaults: bool = True) -> list[str]:
    present = sorted({str(r["category"]) for r in rows},key=str.casefold)
    result = list(CATEGORIES) if include_defaults else [c for c in CATEGORIES if c in present]
    seen = {norm(c) for c in result}
    for c in present:
        if norm(c) not in seen:
            result.append(c)
            seen.add(norm(c))
    return result


def _validate(day: str, category: str, description: str, amount: object):
    day = date.fromisoformat(str(day)).isoformat()
    category, description = _validate_labels(category,description)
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
        c = _canonical_category(con,c)
        cur = con.execute("INSERT INTO expense(date,category,description,amount_paise,source,fingerprint) VALUES(?,?,?,?,?,?)",
                          (d,c,desc,value,"Manual",_fingerprint(d,desc,value)))
        return cur.lastrowid


def _duplicate(con, fp, ref):
    """Use indexed identities; the caller owns the database transaction."""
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


def duplicate_reasons(rows: list[dict], path: Path = DEFAULT_DB) -> list[str]:
    """Check a whole preview in one connection and consistent read snapshot."""
    if not rows:
        return []
    reasons = []
    with connection(path) as con:
        con.execute("BEGIN")
        for row in rows:
            try:
                day, _, desc, amount = _validate(
                    row["date"], row["category"], row["description"], row["amount"]
                )
            except (KeyError, ValueError, TypeError):
                reasons.append("Invalid fields; review before saving")
                continue
            reasons.append(_duplicate(
                con, _fingerprint(day, desc, amount), _reference(row.get("reference", ""))
            ))
    return reasons


def duplicate_reason(row: dict, path: Path = DEFAULT_DB) -> str:
    """Single-row convenience API, sharing the bulk validation logic."""
    return duplicate_reasons([row], path)[0]


def import_expenses(rows: list[dict], source: str, path: Path = DEFAULT_DB) -> dict:
    """Atomically import the selected, successful outgoing transactions only."""
    if source not in {"CSV statement","PDF statement","Existing tracker CSV"}:
        raise ValueError("Unknown source")
    result={"imported":0,"duplicates":0,"excluded":0,"invalid":0}
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        # Imports only insert rows: category spellings can be reused throughout
        # the transaction instead of querying the same categories for every row.
        categories = {}
        for row in con.execute("SELECT DISTINCT category FROM expense"):
            categories.setdefault(norm(row[0]), row[0])
        for row in rows:
            if not row.get("include") or row.get("direction") != "Outgoing" or row.get("status") != "Successful":
                result["excluded"] += 1
                continue
            try:
                d,c,desc,amount = _validate(row["date"],row["category"],row["description"],row["amount"])
            except (KeyError,ValueError,TypeError):
                result["invalid"] += 1
                continue
            ref = _reference(row.get("reference", ""))
            fp = _fingerprint(d, desc, amount)
            if _duplicate(con, fp, ref):
                result["duplicates"] += 1
                continue
            c = categories.setdefault(norm(c), c)
            con.execute("INSERT INTO expense(date,category,description,amount_paise,source,reference_hash,fingerprint) VALUES(?,?,?,?,?,?,?)",
                        (d,c,desc,amount,source,ref,fp))
            if ref:
                con.execute("INSERT INTO imported_reference(reference_hash,fingerprint) VALUES(?,?)",(ref,fp))
            result["imported"] += 1
    return result


def update_expense_labels(changes: list[dict], path: Path = DEFAULT_DB) -> int:
    """Atomically update only display labels; preserve amounts, dates, and original import identity.

    If a caller supplies expected_category/expected_description, reject stale edits.
    """
    if not changes:
        return 0
    validated = []
    seen = set()
    for change in changes:
        try:
            expense_id = int(change["id"])
            if expense_id <= 0 or expense_id in seen:
                raise ValueError("Invalid or repeated expense ID")
            c, desc = _validate_labels(change["category"], change["description"])
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid expense edit") from exc
        seen.add(expense_id)
        validated.append((expense_id,c,desc,change))
    updated = 0
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        for expense_id,c,desc,change in validated:
            current = con.execute("SELECT category,description FROM expense WHERE id=?", (expense_id,)).fetchone()
            if current is None:
                raise ValueError(f"Expense #{expense_id} no longer exists; refresh the ledger")
            if (("expected_category" in change and current["category"] != change["expected_category"])
                or ("expected_description" in change and current["description"] != change["expected_description"])):
                raise ValueError(f"Expense #{expense_id} changed in another session; reload and try again")
            c = _canonical_category(con,c)
            if (c,desc) != (current["category"],current["description"]):
                # The fingerprint and reference hash are intentionally not changed:
                # re-importing the original statement must still detect this transaction.
                con.execute("UPDATE expense SET category=?, description=? WHERE id=?", (c,desc,expense_id))
                updated += 1
    return updated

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
