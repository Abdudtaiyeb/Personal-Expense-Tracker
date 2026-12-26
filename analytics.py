"""Exact-money aggregation and local interactive chart definitions."""
from __future__ import annotations

from collections import defaultdict
from datetime import date,timedelta
from typing import Iterable

import altair as alt
import pandas as pd

GROUPINGS=("Daily","Weekly","Monthly")
TREND_METRICS=("Spending (₹)","Cumulative spending (₹)","Transactions")
TREND_STYLES=("Bar","Line","Area")
CATEGORY_STYLES=("Donut","Horizontal bars")
MAX_PERIODS=1500


def filter_rows(rows: Iterable[dict], start: date, end: date, categories: Iterable[str], sources: Iterable[str] | None = None) -> list[dict]:
    if start>end: return []
    categories=set(categories)
    sources=None if sources is None else set(sources)
    return [r for r in rows if start<=date.fromisoformat(r["date"])<=end
            and r["category"] in categories and (sources is None or r["source"] in sources)]


def _period(day:date,grouping:str)->date:
    if grouping=="Daily":return day
    if grouping=="Weekly":return day-timedelta(days=day.weekday())
    if grouping=="Monthly":return day.replace(day=1)
    raise ValueError("Unknown grouping")


def _advance(day:date,grouping:str)->date:
    if grouping=="Daily":return day+timedelta(days=1)
    if grouping=="Weekly":return day+timedelta(days=7)
    return date(day.year+(day.month==12),day.month%12+1,1)


def trend_rows(rows:Iterable[dict],start:date,end:date,grouping:str)->list[dict]:
    """Sum in integer paise and include zero-spend periods within the selected range."""
    if grouping not in GROUPINGS:raise ValueError("Unsupported grouping")
    if start>end:return []
    buckets=defaultdict(lambda:[0,0])
    for r in rows:
        day=date.fromisoformat(r["date"])
        if start<=day<=end:
            bucket=buckets[_period(day,grouping)]
            bucket[0]+=int(r["amount_paise"])
            bucket[1]+=1
    day,last=_period(start,grouping),_period(end,grouping)
    result=[];cumulative=0
    while day<=last:
        if len(result)>=MAX_PERIODS:
            raise ValueError("Too many chart points. Choose a shorter date range or a wider grouping.")
        amount,count=buckets[day]
        cumulative+=amount
        result.append({"period":day.isoformat(),"spending_paise":amount,"cumulative_paise":cumulative,"transactions":count})
        if day==last:break
        day=_advance(day,grouping)
    return result


def breakdown(rows:Iterable[dict],by:str,limit:int|None=None)->list[dict]:
    """Group categories exactly and payees by case-insensitive, whitespace-normalized descriptions."""
    if by not in {"category","description"}:raise ValueError("Unsupported breakdown")
    groups={}
    total=0
    for r in rows:
        label=str(r[by]).strip() or "Unknown"
        key=label if by=="category" else " ".join(label.casefold().split())
        v=groups.setdefault(key,{"label":label,"amount_paise":0,"transactions":0})
        value=int(r["amount_paise"]);v["amount_paise"]+=value;v["transactions"]+=1;total+=value
    result=sorted(groups.values(),key=lambda r:(-r["amount_paise"],r["label"].casefold()))
    for r in result:r["share_percent"]=100*r["amount_paise"]/total if total else 0
    return result[:limit] if limit is not None else result


def _base(chart):
    return chart.properties(height=320).configure_view(stroke=None).configure_axis(gridColor="#888888",gridOpacity=0.15,labelFontSize=12,titleFontSize=13)


def trend_chart(data:list[dict],metric:str,style:str,accent:str,grouping:str):
    if metric not in TREND_METRICS or style not in TREND_STYLES:raise ValueError("Unsupported chart option")
    df=pd.DataFrame(data)
    df["Period"]=pd.to_datetime(df["period"])
    df["Spend"]=df["spending_paise"]/100
    df["Cumulative"]=df["cumulative_paise"]/100
    field,title,fmt={"Spending (₹)":("Spend","Spending (₹)",",.2f"),"Cumulative spending (₹)":("Cumulative","Cumulative spending (₹)",",.2f"),"Transactions":("transactions","Transactions",",d")}[metric]
    tick="%d %b" if grouping!="Monthly" else "%b %Y"
    enc=dict(x=alt.X("Period:T",title=f"{grouping} period",axis=alt.Axis(format=tick,labelAngle=-25)),y=alt.Y(f"{field}:Q",title=title,scale=alt.Scale(zero=True)),
             tooltip=[alt.Tooltip("Period:T",title="Period starts",format="%d %b %Y"),alt.Tooltip(f"{field}:Q",title=title,format=fmt),alt.Tooltip("transactions:Q",title="Transactions",format=",d")])
    chart=alt.Chart(df)
    if style=="Bar":chart=chart.mark_bar(color=accent,size=max(2,min(40,720//max(len(data),1)-2)),cornerRadiusTopLeft=3,cornerRadiusTopRight=3)
    elif style=="Line":chart=chart.mark_line(color=accent,strokeWidth=3,point=alt.OverlayMarkDef(filled=True,size=45))
    else:chart=chart.mark_area(color=accent,opacity=.45,line=alt.OverlayMarkDef(color=accent,strokeWidth=2))
    return _base(chart.encode(**enc).interactive())


def category_chart(data:list[dict],style:str,accent:str):
    df=pd.DataFrame(data).assign(Amount=lambda d:d["amount_paise"]/100)
    tips=[alt.Tooltip("label:N",title="Category"),alt.Tooltip("Amount:Q",title="Spending (₹)",format=",.2f"),alt.Tooltip("transactions:Q",title="Transactions"),alt.Tooltip("share_percent:Q",title="Share (%)",format=".1f")]
    base=alt.Chart(df)
    if style=="Donut":
        chart=base.mark_arc(innerRadius=75,outerRadius=130,stroke=None).encode(
            theta=alt.Theta("Amount:Q"),color=alt.Color("label:N",title="Category",scale=alt.Scale(scheme="tableau20")),tooltip=tips)
    elif style=="Horizontal bars":
        chart=base.mark_bar(color=accent,cornerRadiusEnd=4).encode(x=alt.X("Amount:Q",title="Spending (₹)",scale=alt.Scale(zero=True)),y=alt.Y("label:N",title=None,sort="-x"),tooltip=tips)
    else:raise ValueError("Unsupported chart option")
    return _base(chart)


def merchant_chart(data:list[dict],accent:str):
    df=pd.DataFrame(data).assign(Amount=lambda d:d["amount_paise"]/100)
    return _base(alt.Chart(df).mark_bar(color=accent,cornerRadiusEnd=4).encode(
        x=alt.X("Amount:Q",title="Spending (₹)",scale=alt.Scale(zero=True)),y=alt.Y("label:N",title=None,sort="-x",axis=alt.Axis(labelLimit=250)),
        tooltip=[alt.Tooltip("label:N",title="Payee / description"),alt.Tooltip("Amount:Q",title="Spending (₹)",format=",.2f"),alt.Tooltip("transactions:Q",title="Transactions"),alt.Tooltip("share_percent:Q",title="Share of filtered spend (%)",format=".1f")]))
