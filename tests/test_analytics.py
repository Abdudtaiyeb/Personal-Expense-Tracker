from datetime import date
import pytest
from analytics import filter_rows,trend_rows,breakdown,trend_chart,category_chart,merchant_chart

ROWS=[
{"date":"2026-11-01","category":"Food","description":"Cafe","amount_paise":10050,"source":"Manual"},
{"date":"2026-11-02","category":"Food","description":" cafe ","amount_paise":2000,"source":"PDF statement"},
{"date":"2026-11-04","category":"Transport","description":"Metro","amount_paise":4000,"source":"PDF statement"},
{"date":"2026-12-01","category":"Food","description":"Cafe","amount_paise":9900,"source":"CSV statement"},
]
def test_filter_inclusive_and_sources():
    out=filter_rows(ROWS,date(2026,11,1),date(2026,11,2),{"Food"},{"PDF statement"})
    assert out==[ROWS[1]]
    assert filter_rows(ROWS,date(2026,11,1),date(2026,12,31),[])==[]
    assert filter_rows(ROWS,date(2026,12,1),date(2026,11,1),{"Food"})==[]

def test_trend_exact_paise_and_zero_day():
    data=trend_rows(ROWS,date(2026,11,1),date(2026,11,4),"Daily")
    assert [r["spending_paise"] for r in data]==[10050,2000,0,4000]
    assert data[-1]["cumulative_paise"]==16050
    assert sum(r["transactions"] for r in data)==3

def test_week_and_month_boundaries():
    weekly=trend_rows(ROWS,date(2026,11,1),date(2026,11,4),"Weekly")
    assert [(r["period"],r["spending_paise"]) for r in weekly]==[("2026-10-26",10050),("2026-11-02",6000)]
    monthly=trend_rows(ROWS,date(2026,11,1),date(2026,12,1),"Monthly")
    assert [r["spending_paise"] for r in monthly]==[16050,9900]
    with pytest.raises(ValueError):trend_rows([],date(2010,1,1),date(2026,1,1),"Daily")

def test_breakdowns_with_normalized_payee_and_share():
    payees=breakdown(ROWS,"description")
    assert payees[0]["label"]=="Cafe" and payees[0]["transactions"]==3
    assert payees[0]["amount_paise"]==21950
    assert abs(sum(r["share_percent"] for r in payees)-100)<0.001
    assert len(breakdown(ROWS,"description",limit=1))==1
    cats=breakdown(ROWS,"category")
    assert cats[0]["amount_paise"]==21950 and cats[1]["amount_paise"]==4000

@pytest.mark.parametrize("style",["Bar","Line","Area"])
@pytest.mark.parametrize("metric",["Spending (₹)","Cumulative spending (₹)","Transactions"])
def test_trend_chart_spec(style,metric):
    data=trend_rows(ROWS,date(2026,11,1),date(2026,12,1),"Monthly")
    assert trend_chart(data,metric,style,"#289E91","Monthly").to_dict()

@pytest.mark.parametrize("style",["Donut","Horizontal bars"])
def test_category_chart_spec(style):
    assert category_chart(breakdown(ROWS,"category"),style,"#289E91").to_dict()
    assert merchant_chart(breakdown(ROWS,"description"),"#289E91").to_dict()
