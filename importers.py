"""Local CSV/PDF extraction. Ambiguous payments remain unselected for human review."""
from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Iterable

import pandas as pd

from ledger import CATEGORIES, normalize_category, paise

MAX_BYTES = 15 * 1024 * 1024
MAX_ROWS = 10000
MAX_PAGES = 100
DATE_PATTERN = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\,?\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2}\,?\s+\d{4})"
MONEY_PATTERN = r"(?i)(?:₹|INR|Rs\.?)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![\d.])"
REFERENCE_PATTERN = r"(?i)\b(?:UPI\s+transaction\s+ID|transaction\s+ID|transaction\s+reference|reference\s+(?:ID|number|no\.?)|RRN|UTR)\s*[:#-]?\s*([A-Z0-9-]{6,})"


def strval(v) -> str:
    if v is None or pd.isna(v):
        return ""
    return " ".join(str(v).strip().split())


def header_key(v):
    return re.sub(r"[^a-z0-9]", "", str(v).casefold())


def guess_column(columns: Iterable[str], names: Iterable[str]) -> str:
    keys={header_key(c):c for c in columns}
    for name in names:
        if header_key(name) in keys:
            return keys[header_key(name)]
    return ""


def local_date(raw: object) -> str:
    s=strval(raw).strip(" ,")
    m=re.search(DATE_PATTERN,s)
    if not m:
        raise ValueError("Date missing or unrecognised")
    s=m.group().replace(",", "")
    # Indian day-month-year convention for numeric local statements.
    for fmt in ("%Y-%m-%d","%d/%m/%Y","%d-%m-%Y","%d %b %Y","%d %B %Y","%b %d %Y","%B %d %Y"):
        try:return datetime.strptime(s,fmt).date().isoformat()
        except ValueError:pass
    raise ValueError("Invalid date")


def classify_direction(raw: str) -> str:
    s=strval(raw).casefold()
    if re.search(r"\b(failed|declined|cancelled|canceled|unsuccessful|reversed|pending)\b",s): return "Failed / pending"
    if re.search(r"\b(refund|refunded|cashback|reversal)\b",s): return "Refund / cashback"
    if re.search(r"\b(self[ -]?transfer|own account|to self|from self)\b",s): return "Self-transfer"
    if re.search(r"\b(received|credit(?:ed)?|incoming|money in|cr)\b",s): return "Incoming"
    if re.search(r"\b(paid to|sent to|payment to|money sent|debit(?:ed)?|outgoing|money out|dr|paid|sent|payment made)\b",s): return "Outgoing"
    return "Unknown"


def classify_status(raw: str) -> str:
    s=strval(raw).casefold()
    if re.search(r"\b(failed|declined|cancelled|canceled|unsuccessful|reversed|pending)\b",s):return "Failed / pending"
    if re.search(r"\b(success(?:ful)?|completed|settled)\b",s):return "Successful"
    return "Unknown"


def category_for(desc: str) -> str:
    s=desc.casefold()
    rules={
        "Food":r"\b(cafe|coffee|restaurant|swiggy|zomato|lunch|dinner|breakfast|tea|pizza|burger)\b",
        "Transport":r"\b(uber|ola|rapido|metro|bus|train|fuel|petrol|parking|toll)\b",
        "Groceries":r"\b(grocery|groceries|supermarket|dmart|blinkit|zepto|bigbasket)\b",
        "Education":r"\b(college|tuition|book|notebook|course|school|udemy|edx)\b",
        "Bills":r"\b(electricity|recharge|broadband|water bill|utility|internet|jio|airtel)\b",
        "Health":r"\b(pharmacy|hospital|doctor|clinic|medical)\b",
        "Entertainment":r"\b(netflix|spotify|cinema|movie|gaming)\b",
        "Shopping":r"\b(amazon|flipkart|myntra|shopping|clothes)\b",
        "Rent":r"\b(rent|hostel fee)\b",
    }
    for category,pattern in rules.items():
        if re.search(pattern,s):return category
    return "Other"


def unique_headers(values):
    seen={}
    result=[]
    for index,v in enumerate(values):
        base=strval(v) or f"Column {index+1}"
        seen[base]=seen.get(base,0)+1
        result.append(base if seen[base]==1 else f"{base} ({seen[base]})")
    return result


def read_csv(data: bytes) -> pd.DataFrame:
    if not data or len(data)>MAX_BYTES:raise ValueError("Choose a nonempty CSV of 15 MB or less.")
    try:
        df=pd.read_csv(io.BytesIO(data),encoding="utf-8-sig",sep=None,engine="python",dtype=str,keep_default_na=False,nrows=MAX_ROWS+1)
    except (UnicodeError,pd.errors.ParserError,pd.errors.EmptyDataError) as exc:
        raise ValueError("Could not read CSV. Export a UTF-8 comma-separated statement.") from exc
    if len(df)>MAX_ROWS or df.empty:raise ValueError("CSV must contain 1–10,000 data rows.")
    if len(df.columns)<2:raise ValueError("CSV must have at least two columns.")
    return df


def read_pdf(data: bytes) -> tuple[list[pd.DataFrame], str]:
    if not data or len(data)>MAX_BYTES:raise ValueError("Choose a PDF of 15 MB or less.")
    import pdfplumber
    tables={}
    text=[]
    with pdfplumber.open(io.BytesIO(data)) as doc:
        if len(doc.pages)>MAX_PAGES:raise ValueError("PDF is too long; split it into statements of up to 100 pages.")
        for page in doc.pages:
            text.append(page.extract_text(x_tolerance=1.5) or "")
            for table in page.extract_tables():
                if not table or len(table)<2 or max(map(len,table))<2:continue
                width=max(map(len,table))
                cols=unique_headers((table[0]+[None]*width)[:width])
                key=tuple(cols)
                rows=[]
                for row in table[1:]:
                    padded=[strval(v) for v in (row+[None]*width)[:width]]
                    if any(padded) and tuple(padded)!=key:rows.append(padded)
                entries=tables.setdefault(key,[])
                entries.extend(rows)
    result=[pd.DataFrame(rows,columns=cols) for cols,rows in tables.items() if rows]
    if sum(len(t) for t in result)>MAX_ROWS:raise ValueError("Too many PDF table rows.")
    return result,"\n".join(text)


def make_candidate(day,desc,amount,direction,status,reference="",category="",note=""):
    valid=True
    try: day=local_date(day)
    except ValueError:day=strval(day);valid=False;note+=" Date needs review."
    try:
        val=paise(strval(amount).lstrip("+-"))
        decimal=f"{val//100}.{val%100:02d}"
    except ValueError:
        decimal=strval(amount);valid=False;note+=" Amount needs review."
    desc=strval(desc)
    if not desc:valid=False;note+=" Missing description."
    try:category=normalize_category(strval(category))
    except ValueError:category=category_for(desc)
    if direction=="Unknown" or status=="Unknown":note+=" Confirm direction/status."
    return {"include":valid and direction=="Outgoing" and status=="Successful","date":day,"category":category,
            "description":desc[:300],"amount":decimal,"direction":direction,"status":status,
            "reference":strval(reference),"review_note":note.strip()}


def candidates_from_table(df,mapping,amount_mode,completed_only=False):
    rows=[]
    for _,row in df.iterrows():
        get=lambda key: strval(row.get(mapping.get(key,""),""))
        day,desc,amount=get("date"),get("description"),get("amount")
        typ,stat=get("direction"),get("status")
        ref,cat=get("reference"),get("category")
        combined=typ+" "+desc+" "+stat
        direction=classify_direction(combined)
        status=classify_status(stat or typ)
        if completed_only and status=="Unknown":status="Successful"
        debit,credit=get("debit"),get("credit")
        if amount_mode=="Debit / credit columns":
            def nonzero(v):
                try:return paise(v)>0
                except ValueError:return False
            d,c=nonzero(debit),nonzero(credit)
            amount=debit if d else credit
            if direction=="Unknown":
                direction="Outgoing" if d and not c else "Incoming" if c and not d else "Unknown"
            if d and c: direction="Unknown"
        elif direction=="Unknown":
            if amount_mode=="Negative amount = outgoing":
                direction="Outgoing" if amount.lstrip().startswith("-") else "Incoming" if amount.strip() else "Unknown"
            elif amount_mode=="Positive amount = outgoing":
                direction="Incoming" if amount.lstrip().startswith("-") else "Outgoing" if amount.strip() else "Unknown"
            elif amount_mode=="Already filtered to outgoing expenses":
                direction="Outgoing"
        if status=="Failed / pending":direction="Failed / pending"
        rows.append(make_candidate(day,desc,amount,direction,status,ref,cat))
    return rows


def is_gpay_statement(text: str) -> bool:
    """Recognise Google Pay's paginated three-column export, not merely its filename."""
    return bool(re.search(r"(?i)Date\s*&\s*time\s+Transaction\s+details\s+Amount", text)
                and re.search(r"(?i)UPI\s+Transaction\s+ID\s*:", text))


def _gpay_statement_rows(text: str, completed_only: bool) -> list[dict]:
    """Parse the e-statement's dated transaction rows and their own reference lines.

    Header totals and account suffixes are excluded. Do not guess settlement status.
    """
    start = re.compile(
        rf"(?im)^[ \t]*(?P<date>{DATE_PATTERN})[ \t]+"
        r"(?P<kind>Paid to|Received from|Self[ -]?transfer|Refund from|Cashback|Money sent|Money received)"
        r"\b(?P<rest>[^\n]*)"
    )
    tail_amount = re.compile(r"(?i)[ \t]+(?:₹|INR|Rs\.?)\s*(?P<amount>[0-9,]+(?:\.\d{1,2})?)[ \t]*$")
    hits = list(start.finditer(text))
    rows = []
    for i, match in enumerate(hits):
        block = text[match.end():hits[i+1].start() if i+1<len(hits) else len(text)]
        kind = match["kind"].casefold()
        rest = match["rest"].strip()
        a = tail_amount.search(" " + rest)
        amount = a.group("amount") if a else ""
        desc = (" " + rest)[:a.start()].strip() if a else rest
        direction = classify_direction(kind)
        # A refund/cashback/self-transfer label overrides a generic payment label.
        if direction == "Unknown":
            if kind == "money sent": direction = "Outgoing"
            elif kind == "money received": direction = "Incoming"
        refs = list(dict.fromkeys(re.findall(REFERENCE_PATTERN, block)))
        reference = refs[0] if len(refs)==1 else ""
        explicit = re.search(r"(?im)^\s*Status\s*[:\-]?\s*(.+)$", block)
        status = classify_status(explicit.group(1)) if explicit else "Unknown"
        if status == "Unknown" and completed_only:
            status = "Successful"
        if status=="Failed / pending":
            direction="Failed / pending"
        note = "GPay e-statement; verify against the original."
        if not explicit:
            note += " Settlement status confirmed by you." if completed_only else " Statement does not explicitly show settlement status."
        if not reference:
            note += " Missing/ambiguous reference; verify carefully."
        if not amount:
            note += " Missing/ambiguous amount."
        row=make_candidate(match["date"],desc,amount,direction,status,reference,note=note)
        if not reference:row["include"]=False
        rows.append(row)
    return rows


def candidates_from_pdf_text(text: str, completed_only: bool = False) -> list[dict]:
    if is_gpay_statement(text):
        return _gpay_statement_rows(text,completed_only)
    """Conservative text fallback for dated GPay-style blocks; no guessed direction or amount."""
    # Each transaction should start on a date line. Strip page headers via matching.
    blocks=re.split(rf"(?m)(?=^\s*(?:Date\s*[: -]?\s*)?{DATE_PATTERN}\b)",text)
    rows=[]
    for block in blocks:
        date_match=re.search(DATE_PATTERN,block)
        if not date_match:continue
        values=list(dict.fromkeys(re.findall(MONEY_PATTERN,block)))
        merchant=re.search(r"(?im)\b(?:paid to|sent to|payment to|received from|refund from)\s+([^\n]+)",block)
        if merchant:
            desc=re.split(r"\s*(?:₹|INR|Rs\.?)\s*\d",merchant.group(1),maxsplit=1,flags=re.I)[0].strip()
            desc=re.split(r"(?i)\s+(?:transaction ID|UPI transaction ID|Status)\s*[: ]",desc,maxsplit=1)[0]
        else:desc=""
        if not values and not desc:continue
        ref=re.search(REFERENCE_PATTERN,block)
        direction=classify_direction(block)
        status=classify_status(block)
        if status=="Unknown" and completed_only:status="Successful"
        note="PDF text — verify against original."
        if len(values)!=1:
            note+=" Multiple or missing amounts; enter exact value."
        rows.append(make_candidate(date_match.group(),desc,values[0] if len(values)==1 else "",
                                   direction,status,ref.group(1) if ref else "",note=note))
    return rows
