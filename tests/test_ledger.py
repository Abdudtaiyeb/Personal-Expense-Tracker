from pathlib import Path
import pytest
from ledger import paise, add_manual, list_expenses, import_expenses, duplicate_reason, delete_expense, csv_export

def row(ref="",**kw):
    r=dict(include=True,date="2026-12-26",category="Food",description="Coffee shop",amount="120.50",direction="Outgoing",status="Successful",reference=ref)
    r.update(kw);return r

@pytest.mark.parametrize("value,expected",[("₹1,234.56",123456),("INR 2.00",200),("0.01",1)])
def test_amount(value,expected):assert paise(value)==expected

@pytest.mark.parametrize("value",["0","-1","1.001","nan","$10","10.00.00"])
def test_reject_invalid(value):
    with pytest.raises(ValueError):paise(value)

def test_dedup_and_distinct_refs(tmp_path):
    p=tmp_path/"db.sqlite3"
    assert import_expenses([row("A001"),row("A001"),row("A002")],"CSV statement",p)==dict(imported=2,duplicates=1,excluded=0,invalid=0)
    assert len(list_expenses(p))==2
    assert import_expenses([row("A001")],"PDF statement",p)["duplicates"]==1
    assert import_expenses([row()],"CSV statement",p)["duplicates"]==1
    assert duplicate_reason(row("A001"),p)

def test_failed_incoming_invalid_not_saved(tmp_path):
    p=tmp_path/"db"
    rows=[row("x1",direction="Incoming"),row("x2",status="Failed / pending"),row("x3",include=False),row("x4",amount="0"),row("x5",date="invalid")]
    assert import_expenses(rows,"CSV statement",p)==dict(imported=0,duplicates=0,excluded=3,invalid=2)
    assert list_expenses(p)==[]

def test_manual_potential_duplicate_and_export(tmp_path):
    p=tmp_path/"db"
    add_manual("2026-12-26","Food","Coffee shop","120.50",p)
    assert import_expenses([row("A001")],"CSV statement",p)["duplicates"]==1
    add_manual("2026-12-25","Other","=cmd()","1",p)
    data=csv_export(list_expenses(p)).decode()
    assert "'=cmd()" in data and "120.50" in data

def test_imported_reference_tombstone(tmp_path):
    p=tmp_path/"db"
    import_expenses([row("A001")],"CSV statement",p)
    assert delete_expense(list_expenses(p)[0]["id"],p)
    assert import_expenses([row("A001")],"CSV statement",p)["duplicates"]==1
    assert not list_expenses(p)
