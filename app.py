"""Personal Expense Tracker v2 — local statement import and review."""
from __future__ import annotations

import hashlib
import os
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from importers import (MAX_BYTES,candidates_from_pdf_text,candidates_from_table,
                       guess_column,is_gpay_statement,read_csv,read_pdf)
from ledger import (
    DEFAULT_DB, add_manual, category_options, csv_export, delete_expense,
    duplicate_reasons, import_expenses, list_expenses, update_expense_labels,
)
from analytics import (GROUPINGS,TREND_METRICS,TREND_STYLES,CATEGORY_STYLES,filter_rows,trend_rows,
                       breakdown,trend_chart,category_chart,merchant_chart)

DB=Path(os.environ.get("PERSONAL_TRACKER_DB", str(DEFAULT_DB)))
DIRECTIONS=["Outgoing","Incoming","Self-transfer","Refund / cashback","Failed / pending","Unknown"]
STATUSES=["Successful","Failed / pending","Unknown"]
FIELDS=["include","date","category","description","amount","direction","status","reference","review_note","duplicate"]
MAPPINGS={
    "date":("Date","Transaction Date","Transaction date and time","Txn Date","Date/time","Date Time","Time"),
    "description":("Description","Transaction Details","Particulars","Narration","Merchant","Payee","Transaction","Name","Details"),
    "amount":("Amount","Amount INR","Amount (₹)","Transaction Amount","Amount (INR)","Total Amount"),
    "debit":("Debit","Debit Amount","Debit (INR)","Withdrawal","Withdrawals","Money Out","Paid Amount"),
    "credit":("Credit","Credit Amount","Credit (INR)","Deposit","Deposits","Money In","Received Amount"),
    "direction":("Direction","Type","Transaction Type","Credit/Debit","Debit/Credit","DR/CR","Payment Type"),
    "status":("Status","Transaction Status","Payment Status"),
    "reference":("Transaction ID","UPI Transaction ID","UPI Reference","Reference","Reference Number","UTR","RRN","Txn ID","Reference ID"),
    "category":("Category","Expense Category"),
}
LABELS={"date":"Date column","description":"Merchant / description column","amount":"Amount column","debit":"Debit column","credit":"Credit column",
        "direction":"Direction / type column","status":"Status column","reference":"Transaction reference column","category":"Category column"}


def money(value: int):
    return f"₹{value/100:,.2f}"


def present_rows(rows):
    return pd.DataFrame([{"ID":r["id"],"Date":r["date"],"Category":r["category"],"Description":r["description"],
                          "Amount (₹)":r["amount_paise"]/100,"Source":r["source"]} for r in rows])


def reset_preview():
    # Keep the widget generation increasing so different previews cannot reuse edits.
    for key in ("prepared", "source"):
        st.session_state.pop(key,None)


def prepare(rows, source):
    for row, reason in zip(rows, duplicate_reasons(rows, DB)):
        row["duplicate"] = reason
        if row["duplicate"]:
            row["include"]=False
    st.session_state["prepared"]=rows
    st.session_state["source"]=source
    st.session_state["review_version"]=int(st.session_state.get("review_version",0))+1


def import_tab():
    st.subheader("Import a GPay or bank statement")
    st.caption("Upload a local PDF or CSV export. Only successful outgoing payments you approve are recorded. No Google login, live sync, or cloud upload.")
    uploaded=st.file_uploader("Statement file (PDF or CSV)",type=["pdf","csv"],key="stmt")
    if uploaded is None:
        reset_preview()
        for key in ("file_identity", "extracted", "import_result"):
            st.session_state.pop(key, None)
        st.info("Download a statement and select it here. The original CS50P tracker CSV can also be imported manually.")
        fixture=Path(__file__).with_name("fixtures")/"demo_statement.csv"
        st.download_button("Download fictional CSV to test",fixture.read_bytes(),"demo_statement.csv","text/csv")
        return

    content=uploaded.getvalue()
    is_pdf = uploaded.name.lower().endswith(".pdf")
    digest = hashlib.sha256(b"pdf:" if is_pdf else b"csv:")
    digest.update(content)
    identity = digest.hexdigest()
    if st.session_state.get("file_identity") != identity:
        reset_preview()
        st.session_state["file_identity"] = identity
        for key in ("extracted", "import_result"):
            st.session_state.pop(key, None)
    if len(content) > MAX_BYTES:
        st.error("File exceeds the 15 MB limit.")
        return
    try:
        if "extracted" not in st.session_state:
            st.session_state["extracted"]=read_pdf(content) if is_pdf else ([read_csv(content)],"")
        tables,raw_text=st.session_state["extracted"]
    except Exception as exc:
        st.error("This statement could not be read. Check that it is unlocked, text-based and within the file limits.")
        if isinstance(exc,ValueError):st.caption(str(exc))
        return

    if is_pdf and raw_text:
        with st.expander("View extracted PDF text locally"):
            st.text_area("Extracted text",value=raw_text[:100000],height=220,disabled=True)
    table_choices=[f"Extracted table {i+1} ({len(t)} rows)" for i,t in enumerate(tables)]
    choices=list(table_choices)
    gpay_layout = is_pdf and is_gpay_statement(raw_text)
    if is_pdf:
        # Prefer the actual GPay text layout over decorative PDF tables.
        if gpay_layout:choices.insert(0,"GPay-style text extraction")
        else:choices.append("GPay-style text extraction")
    if not choices:
        st.warning("No readable table found. Try a text-based statement or CSV export.");return
    mode=st.radio("Extraction method",choices,horizontal=False,key=f"method-{identity[:12]}")
    if mode=="GPay-style text extraction":
        if gpay_layout:
            st.success("Google Pay e-statement layout recognised.")
        else:
            st.caption("This conservative parser reads dated transaction blocks. Verify extracted fields against the source.")
        completed_pdf=st.checkbox("I have verified this is a completed-transaction statement (use when settlement status is absent)",key=f"pdf-completed-{identity[:12]}")
        st.caption("When status is missing, rows are unselected until you confirm settlement here or individually in the review. Incoming payments and self-transfers remain excluded.")
        if st.button("Prepare review",key="text_prepare",type="primary"):
            rows=candidates_from_pdf_text(raw_text,completed_only=completed_pdf)
            if rows:
                prepare(rows, "PDF statement")
            else:
                reset_preview()
                st.warning("No recognisable dated payment blocks. Try a PDF table or a CSV export instead.")
    else:
        df=tables[table_choices.index(mode)]
        st.write(f"Extracted {len(df):,} rows.")
        with st.expander("Preview the extracted table"):
            st.dataframe(df.head(25),hide_index=True)
        options=[""]+list(df.columns)
        mapping={}
        with st.expander("Map statement columns",expanded=True):
            left,right=st.columns(2)
            for index,(field,aliases) in enumerate(MAPPINGS.items()):
                col=left if index%2==0 else right
                guess=guess_column(df.columns,aliases)
                mapping[field]=col.selectbox(LABELS[field],options,index=options.index(guess),format_func=lambda x:x or "Not present",key=f"map-{identity[:12]}-{mode}-{field}")
            modes=["Use explicit transaction type","Debit / credit columns","Negative amount = outgoing","Positive amount = outgoing","Already filtered to outgoing expenses"]
            default=1 if mapping["debit"] else 0
            amount_mode=st.selectbox("How to identify outgoing payments",modes,index=default,key=f"amount-mode-{identity[:12]}-{mode}")
            completed=st.checkbox("This statement contains completed transactions only (confirm if status column is absent)",key=f"completed-{identity[:12]}-{mode}")
        if st.button("Prepare review",type="primary",key="table_prepare"):
            if not mapping["date"] or not mapping["description"]:
                st.error("Map the date and description columns first.")
            elif amount_mode=="Debit / credit columns" and not (mapping["debit"] or mapping["credit"]):
                st.error("Map the debit or credit amount column first.")
            elif amount_mode!="Debit / credit columns" and not mapping["amount"]:
                st.error("Map the amount column first.")
            else:
                source="PDF statement" if is_pdf else "Existing tracker CSV" if {"id","date","category","description","amount"}.issubset(df.columns) else "CSV statement"
                prepare(candidates_from_table(df,mapping,amount_mode,completed),source)

    if st.session_state.get("import_result"):
        st.success(st.session_state.pop("import_result"))
    if "prepared" not in st.session_state:return
    rows=st.session_state["prepared"]
    if not rows:return
    st.divider()
    st.subheader("Review before importing")
    st.caption("Edit any category, date, description or amount. Unknown, incoming, failed, self-transfer and possible-duplicate rows are not selected automatically. Only select verified payments; a repeated transaction reference will never be inserted twice.")
    frame=pd.DataFrame(rows,columns=FIELDS)
    a,b,c=st.columns(3)
    a.metric("Extracted rows",len(frame))
    b.metric("Preselected expenses",int(frame["include"].sum()))
    c.metric("Possible duplicates",int(frame["duplicate"].astype(bool).sum()))
    edited=st.data_editor(frame,key=f"review-{st.session_state['review_version']}",hide_index=True,num_rows="fixed",
                column_config={"include":st.column_config.CheckboxColumn("Import?"),
                    "date":st.column_config.TextColumn("Date (YYYY-MM-DD)"),
                    "category":st.column_config.TextColumn("Category (type your own)",max_chars=60,required=True),
                    "amount":st.column_config.TextColumn("Amount (₹)"),
                    "direction":st.column_config.SelectboxColumn("Direction",options=DIRECTIONS),
                    "status":st.column_config.SelectboxColumn("Status",options=STATUSES),
                    "review_note":st.column_config.TextColumn("Review notes"),
                    "duplicate":st.column_config.TextColumn("Duplicate check"),
                    "reference":st.column_config.TextColumn("Reference (stored as hash)")},
                disabled=["review_note","duplicate"],height=min(600,100+36*len(frame)))
    selected=edited[edited["include"]==True]
    st.write(f"{len(selected)} rows selected. Rows must be successful and outgoing, with valid dates and amounts, to be saved.")
    if st.button("Import selected expenses",type="primary",disabled=selected.empty,key="commit_import"):
        result=import_expenses(edited.fillna("").to_dict("records"),st.session_state["source"],DB)
        st.session_state["import_result"]=(f"Imported {result['imported']}; skipped {result['duplicates']} duplicates, "
            f"{result['excluded']} unselected/non-expense rows, and {result['invalid']} invalid rows.")
        reset_preview()
        st.session_state["reset_category_filters"]=True
        st.rerun()


def analytics_dashboard(rows):
    st.subheader("Custom spending analytics")
    st.caption("All charts below use the same date, category and source filters. Select a graph style; hover over it for values, or zoom the trend chart.")
    if not rows:
        st.info("Add expenses or import a statement to see your spending.")
        return
    # ISO dates sort chronologically; decode only the two boundary values.
    earliest = date.fromisoformat(min(r["date"] for r in rows))
    latest = date.fromisoformat(max(r["date"] for r in rows))
    present_categories=category_options(rows,include_defaults=False)
    present_sources=sorted({r["source"] for r in rows})
    st.markdown("**Filter the dashboard**")
    a,b,c=st.columns([1.3,1.3,1])
    date_range=a.date_input("Date range",value=(earliest,latest),min_value=earliest,max_value=latest,key="analytics-dates")
    categories=b.multiselect("Expense categories",present_categories,default=present_categories,key=f"analytics-categories-{st.session_state.get('category_filter_epoch',0)}")
    sources=c.multiselect("Data sources",present_sources,default=present_sources,key="analytics-sources")
    if not isinstance(date_range,tuple) or len(date_range)!=2:
        st.info("Choose both start and end dates.")
        return
    start,end=date_range
    filtered=filter_rows(rows,start,end,categories,sources)
    total=sum(int(r["amount_paise"]) for r in filtered)
    m1,m2,m3,m4=st.columns(4)
    m1.metric("Filtered spending",money(total))
    m2.metric("Transactions",len(filtered))
    m3.metric("Average transaction",money(total//len(filtered) if filtered else 0))
    m4.metric("Daily average",money(total//((end-start).days+1) if start<=end else 0))
    if not filtered:
        st.info("No expenses match the current filters. Adjust the date range, categories or sources.")
        return
    st.divider()
    st.markdown("**Customise charts**")
    q1,q2,q3,q4,q5=st.columns([1,1,1.2,1.1,.8])
    grouping=q1.selectbox("Time grouping",GROUPINGS,index=2,key="analytics-group")
    style=q2.selectbox("Trend chart",TREND_STYLES,index=0,key="analytics-style")
    metric=q3.selectbox("Trend metric",TREND_METRICS,key="analytics-metric")
    pie_style=q4.selectbox("Category chart",CATEGORY_STYLES,key="analytics-category-style")
    accent=q5.color_picker("Chart colour","#289E91",key="analytics-color")
    st.markdown("### Spending over time")
    try:
        points=trend_rows(filtered,start,end,grouping)
        st.altair_chart(trend_chart(points,metric,style,accent,grouping),width="stretch")
    except ValueError as exc:
        st.warning(str(exc))
    left,right=st.columns(2)
    with left:
        st.markdown("### Category breakdown")
        cats=breakdown(filtered,"category")
        st.altair_chart(category_chart(cats,pie_style,accent),width="stretch")
        st.dataframe(pd.DataFrame([{"Category":r["label"],"Spend (₹)":r["amount_paise"]/100,"Share (%)":round(r["share_percent"],1)} for r in cats]),hide_index=True)
    with right:
        st.markdown("### Top payees")
        top=st.slider("Number of payees",min_value=3,max_value=15,value=8,key="analytics-top")
        st.altair_chart(merchant_chart(breakdown(filtered,"description",limit=top),accent),width="stretch")
        st.caption("Payees are grouped by normalized transaction description. Share is relative to the entire filtered set.")
    st.markdown("### Filtered transactions")
    st.dataframe(present_rows(filtered),hide_index=True)
    st.download_button("Export filtered expenses CSV",csv_export(filtered),"filtered-personal-expenses.csv","text/csv",key="export-analytics")


def labels_saved(count: int):
    st.session_state["notice"] = f"Updated {count} expense{'s' if count!=1 else ''}." if count else "No changes to save."
    st.session_state["ledger_edit_version"] = st.session_state.get("ledger_edit_version",0)+1
    # Reset the category filter on the next run so newly-created categories are visible.
    st.session_state["reset_category_filters"] = True
    st.rerun()


def editable_ledger(rows):
    st.subheader("Saved expenses")
    if not rows:
        st.info("No expenses recorded yet.")
        return
    st.caption("Click a description or category cell to edit it, or use the text boxes for a single expense. Amounts, dates and transaction IDs are protected.")
    a,b=st.columns(2)
    search=a.text_input("Search descriptions",placeholder="Find a transaction")
    options=category_options(rows,include_defaults=False)
    filters=b.multiselect("Filter ledger categories",options,default=options,key=f"ledger-categories-{st.session_state.get('category_filter_epoch',0)}")
    query = search.casefold().strip()
    categories = set(filters)
    visible = [
        r for r in rows
        if r["category"] in categories and query in r["description"].casefold()
    ]
    st.write(f"Showing {len(visible)} of {len(rows)} saved expenses.")
    if not visible:
        st.info("No matching expenses. Change the search or categories.")
        return
    originals={r["id"]:r for r in visible}
    items={r["id"]:f"#{r['id']} • {r['date']} • {r['description']} • {money(r['amount_paise'])}" for r in visible}
    version=int(st.session_state.get("ledger_edit_version",0))
    with st.expander("Edit one expense using text boxes",expanded=True):
        selected=st.selectbox("Expense to edit",list(items),format_func=lambda n:items[n],key=f"selected-edit-{version}")
        original=originals[selected]
        with st.form(f"single-edit-{selected}-{version}"):
            c=st.text_input("Category (custom)",value=original["category"],max_chars=60)
            d=st.text_input("Description (custom)",value=original["description"],max_chars=300)
            if st.form_submit_button("Save selected expense",type="primary"):
                try:
                    count=update_expense_labels([{"id":selected,"category":c,"description":d,"expected_category":original["category"],"expected_description":original["description"]}],DB)
                    labels_saved(count)
                except ValueError as exc:
                    st.error(str(exc))
    with st.expander("Bulk edit descriptions and categories",expanded=True):
        st.caption("Double-click an editable cell, type your category or description, and press Tab to commit it. Save before changing the search/filter.")
        key=hashlib.sha256(",".join(str(r["id"]) for r in visible).encode()).hexdigest()[:12]
        with st.form(f"bulk-label-{key}-{version}"):
            edited=st.data_editor(present_rows(visible),hide_index=True,num_rows="fixed",height=min(620,80+35*len(visible)),
                disabled=["ID","Date","Amount (₹)","Source"],
                column_config={"Category":st.column_config.TextColumn("Category (editable)",max_chars=60,required=True),
                               "Description":st.column_config.TextColumn("Description (editable)",max_chars=300,required=True)},
                key=f"label-grid-{key}-{version}")
            if st.form_submit_button("Save all label changes"):
                changes=[]
                for row in edited.to_dict("records"):
                    original=originals[int(row["ID"])]
                    if (row["Category"],row["Description"])!=(original["category"],original["description"]):
                        changes.append({"id":int(row["ID"]),"category":row["Category"],"description":row["Description"],
                                        "expected_category":original["category"],"expected_description":original["description"]})
                try:
                    labels_saved(update_expense_labels(changes,DB))
                except ValueError as exc:
                    st.error(str(exc))
    st.download_button("Export expenses CSV",csv_export(rows),"personal-expenses.csv","text/csv")
    with st.form("delete"):
        selected=st.selectbox("Expense to delete",list(items),format_func=lambda n:items[n])
        confirmed=st.checkbox("Confirm deletion")
        if st.form_submit_button("Delete selected expense"):
            if not confirmed:st.warning("Confirm the deletion first.")
            elif delete_expense(selected,DB):
                st.session_state["notice"]="Expense deleted."
                st.session_state["ledger_edit_version"]=version+1
                st.session_state["reset_category_filters"]=True
                st.rerun()


def main():
    st.set_page_config(page_title="Personal Expense Tracker",page_icon="💳",layout="wide")
    if st.session_state.pop("reset_category_filters",False):
        st.session_state["category_filter_epoch"]=int(st.session_state.get("category_filter_epoch",0))+1
    st.title("💳 Personal Expense Tracker")
    st.caption("PERSONAL EDITION  •  LOCAL-ONLY  •  GPay / CSV / PDF")
    flash=st.session_state.pop("notice",None)
    if flash:st.success(flash)
    rows=list_expenses(DB)
    total=sum(r["amount_paise"] for r in rows)
    col1,col2,col3=st.columns(3)
    col1.metric("Total spent",money(total))
    col2.metric("Expenses",len(rows))
    col3.metric("Average expense",money(total//len(rows) if rows else 0))
    dashboard,add,importer,ledger=st.tabs(["📊 Overview","➕ Add expense","📥 Import statement","📋 Expense ledger"],key="tracker-navigation",on_change="rerun")
    with dashboard:
        analytics_dashboard(rows)
    with add:
        st.subheader("Record a new expense")
        with st.form("manual",clear_on_submit=True):
            day=st.date_input("Date",date.today())
            category=st.selectbox("Category",category_options(rows))
            custom_category=st.text_input("Custom category (optional)",max_chars=60)
            desc=st.text_input("Description",max_chars=300)
            amount=st.number_input("Amount (₹)",min_value=0.,value=0.,step=0.01,format="%.2f")
            if st.form_submit_button("Save expense",type="primary"):
                try:
                    add_manual(day.isoformat(),custom_category.strip() or category,desc,str(amount),DB)
                    st.session_state["reset_category_filters"]=True
                    st.session_state["notice"]="Expense saved."
                    st.rerun()
                except ValueError as exc:st.error(str(exc))
    with importer:import_tab()
    with ledger:
        editable_ledger(rows)
    with st.sidebar:
        st.header("Privacy")
        st.write("Raw statements are parsed locally in memory. Only reviewed expense fields and hashed references are stored on disk. No bank login or credentials are requested.")
        st.caption("The CS50P coursework files and original expenses.csv are untouched. This personal database is independent.")
        st.caption("Always check statements against your records. Refunds, transfers and failed payments are excluded from spending.")

if __name__ == "__main__":
    main()
