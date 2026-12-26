from pathlib import Path
import pandas as pd
import pytest
from importers import read_csv, local_date, classify_status, classify_direction, candidates_from_table, candidates_from_pdf_text, read_pdf

def test_dates():
    assert local_date("26/12/2026")=="2026-12-26"
    assert local_date("Dec 26, 2026")=="2026-12-26"
    assert local_date("2026-12-26")=="2026-12-26"
    with pytest.raises(ValueError):local_date("31/02/2026")

def test_types():
    assert classify_direction("Received from friend")=="Incoming"
    assert classify_direction("Self-transfer")=="Self-transfer"
    assert classify_direction("Paid to shop")=="Outgoing"
    assert classify_direction("Refund credit")=="Refund / cashback"
    assert classify_status("Unsuccessful")=="Failed / pending"

def test_fixture():
    data=(Path(__file__).resolve().parents[1]/"fixtures/demo_statement.csv").read_bytes()
    df=read_csv(data)
    m=dict(date="Date",description="Description",amount="Amount",direction="Type",status="Status",reference="Transaction ID")
    rows=candidates_from_table(df,m,"Use explicit transaction type")
    assert len(rows)==8
    assert [r["description"] for r in rows if r["include"]]==["Metro fare","Coffee shop","College notebook"]
    assert [r["category"] for r in rows[:3]]==["Transport","Food","Education"]
    assert rows[-1]["direction"]=="Unknown"

def test_bank_debit_credit():
    df=pd.DataFrame([["26/12/2026","Metro","60",""],["26/12/2026","Received","","100"]],columns=["Date","Narration","Debit","Credit"])
    m=dict(date="Date",description="Narration",debit="Debit",credit="Credit")
    rows=candidates_from_table(df,m,"Debit / credit columns",True)
    assert rows[0]["include"] and not rows[1]["include"]
    assert rows[0]["amount"]=="60.00"

def test_unknown_status_requires_confirmation():
    df=pd.DataFrame([["26/12/2026","Paid to restaurant","10"]],columns=["date","description","amount"])
    mapping={v:v for v in df.columns}
    assert not candidates_from_table(df,mapping,"Use explicit transaction type")[0]["include"]
    assert candidates_from_table(df,mapping,"Use explicit transaction type",True)[0]["include"]

def test_pdf_text_conservative():
    t="""26 Dec 2026
Paid to Coffee shop
INR 120.50
UPI transaction ID: TEST000001
Status: Successful
25 Dec 2026
Received from friend
INR 500.00
Status: Successful
24 Dec 2026
Paid to Unknown
INR 10.00
INR 20.00
Status: Successful
"""
    rows=candidates_from_pdf_text(t)
    assert len(rows)==3
    assert rows[0]["include"] and rows[0]["amount"]=="120.50"
    assert rows[0]["reference"]=="TEST000001"
    assert not rows[1]["include"] and not rows[2]["include"]

def test_real_synthetic_pdf_extraction():
    # A tiny valid PDF with fictional text; no real statements needed.
    stream=b"BT /F1 12 Tf 72 700 Td (26 Dec 2026) Tj 0 -18 Td (Paid to Coffee shop) Tj 0 -18 Td (INR 120.50) Tj 0 -18 Td (Status: Successful) Tj ET"
    objs=[b"<< /Type /Catalog /Pages 2 0 R >>",b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream"]
    pdf=bytearray(b"%PDF-1.4\n");offsets=[0]
    for i,obj in enumerate(objs,1):
        offsets.append(len(pdf));pdf+=f"{i} 0 obj\n".encode()+obj+b"\nendobj\n"
    xref=len(pdf);pdf+=f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode()
    for off in offsets[1:]:pdf+=f"{off:010d} 00000 n \n".encode()
    pdf+=f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    tables,text=read_pdf(bytes(pdf))
    assert "Coffee shop" in text
    rows=candidates_from_pdf_text(text)
    assert rows and rows[0]["include"]

def test_gpay_statement_paginated_layout():
    # All details are fictional: match layout, never store or disclose real rows.
    from importers import is_gpay_statement
    text="""Transaction statement
Transaction statement period Sent Received
01 September 2026 - 30 November 2026 ₹4,500.00 ₹1,200
Date & time Transaction details Amount
26 Sep, 2026 Paid to Fictional Cafe ₹150.50
12:30 PM UPI Transaction ID: FICT00000001
Paid using fictional bank 0000
26 Sep, 2026 Received from Fictional Person ₹300
12:40 PM UPI Transaction ID: FICT00000002
Received in fictional bank 0000
Transaction statement
Date & time Transaction details Amount
27 Sep, 2026 Self transfer Fictional account ₹500.00
08:00 AM UPI Transaction ID: FICT00000003
Paid using fictional bank 0000
28 Sep, 2026 Paid to Fictional Metro ₹50
08:00 AM UPI Transaction ID: FICT00000004
Paid using fictional bank 0000
"""
    assert is_gpay_statement(text)
    rows=candidates_from_pdf_text(text)
    assert len(rows)==4 and not any(r["include"] for r in rows)
    rows=candidates_from_pdf_text(text,completed_only=True)
    assert [r["direction"] for r in rows]==["Outgoing","Incoming","Self-transfer","Outgoing"]
    assert [r["amount"] for r in rows]==["150.50","300.00","500.00","50.00"]
    assert [r["description"] for r in rows if r["include"]]==["Fictional Cafe","Fictional Metro"]
    assert all(r["reference"].startswith("FICT") for r in rows)

def test_gpay_statement_missing_reference_requires_review():
    text="""Date & time Transaction details Amount
26 Sep, 2026 Paid to Fictional Cafe ₹150
27 Sep, 2026 Paid to Fictional Shop ₹60
11:00 AM UPI Transaction ID: FICT00000004
"""
    rows=candidates_from_pdf_text(text,completed_only=True)
    assert len(rows)==2 and not rows[0]["include"] and rows[1]["include"]

def test_import_mapping_preserves_custom_category():
    df=pd.DataFrame([["26/12/2026","Cafe","25","University canteen"]],columns=["date","description","amount","category"])
    m={c:c for c in df.columns}
    rows=candidates_from_table(df,m,"Already filtered to outgoing expenses",True)
    assert rows[0]["category"]=="University canteen" and rows[0]["include"]
