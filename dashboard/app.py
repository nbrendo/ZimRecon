"""ZimRecon operations dashboard.

All operational figures are sourced from the ZimRecon API. The dashboard never
substitutes fabricated transaction data when an API request fails.
"""
from __future__ import annotations

import html
import os
from datetime import date
from typing import Any
from urllib.parse import urljoin

import httpx
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

API = os.getenv("ZIMRECON_API_URL", "http://localhost:8000").rstrip("/")
TIMEOUT_SECONDS = 30

# Palette: restrained, high-contrast navy suitable for financial operations.
NAVY = "#0b1b33"
CARD = "#10233f"
BORDER = "#244365"
TEXT = "#e8f0fb"
MUTED = "#9bb0cc"
BLUE = "#4094ff"
CYAN = "#45c4d8"
GREEN = "#31c982"
ORANGE = "#f4b44b"
RED = "#f06b70"
PURPLE = "#a58bfa"

st.set_page_config(
    page_title="ZimRecon | Reconciliation Intelligence",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    f"""
    <style>
    .stApp {{ background:linear-gradient(180deg,#081426 0%,{NAVY} 55%,#09172a 100%); color:{TEXT}; }}
    section[data-testid="stSidebar"] {{ background:#081426; border-right:1px solid {BORDER}; }}
    h1,h2,h3,h4,p,label {{ color:{TEXT}; }}
    .block-container {{ max-width:1680px; padding-top:1.2rem; padding-bottom:2rem; }}
    div[data-testid="stMetric"] {{ background:{CARD}; border:1px solid {BORDER}; border-radius:14px; padding:15px 17px; }}
    div[data-testid="stMetricLabel"] {{ color:{MUTED}!important; }}
    div[data-testid="stMetricValue"] {{ color:{TEXT}!important; font-weight:750; }}
    div[data-testid="stDataFrame"] {{ border:1px solid {BORDER}; border-radius:12px; }}
    .zr-card {{ background:{CARD}; border:1px solid {BORDER}; border-radius:14px; padding:16px 18px; min-height:112px; }}
    .zr-label {{ color:{MUTED}; font-size:.82rem; }}
    .zr-value {{ color:{TEXT}; font-size:1.8rem; font-weight:750; margin-top:5px; }}
    .zr-sub {{ color:{MUTED}; font-size:.88rem; }}
    .zr-pill {{ display:inline-block; border-radius:999px; padding:4px 10px; background:#17385d; color:#a9d1ff; font-size:.78rem; }}
    .zr-title {{ color:{TEXT}; font-size:1.02rem; font-weight:700; margin-bottom:.5rem; }}
    .stButton>button,.stDownloadButton>button {{ border-radius:9px; font-weight:650; }}
    input,textarea {{ color:{TEXT}!important; }}
    </style>
    """,
    unsafe_allow_html=True,
)

PLOT_TEMPLATE = "plotly_dark"


def api_url(path: str) -> str:
    """Join an API path without accidentally dropping a configured URL prefix."""
    return f"{API}/{path.lstrip('/')}"


def api_request(method: str, path: str, **kwargs) -> httpx.Response:
    """Request API data and show actionable errors without inventing fallback data."""
    headers = dict(kwargs.pop("headers", {}) or {})
    key = os.getenv("ZIMRECON_API_KEY", "").strip()
    if key:
        headers["X-API-Key"] = key
    try:
        response = httpx.request(
            method,
            api_url(path),
            headers=headers,
            timeout=TIMEOUT_SECONDS,
            **kwargs,
        )
    except httpx.HTTPError as exc:
        st.error(f"Could not reach the ZimRecon API at `{API}`. Details: {exc}")
        st.caption("Check that the API is running and that ZIMRECON_API_URL points to the correct address for this runtime.")
        st.stop()
    if response.is_error:
        detail = response.text[:800] or response.reason_phrase
        if response.status_code in (401, 403):
            st.error("The API rejected the request. Check that the API key is correct and has permission for this action.")
        else:
            st.error(f"API returned HTTP {response.status_code}: {detail}")
        st.stop()
    return response


def get(path: str, **params) -> Any:
    """GET JSON while omitting empty filters."""
    clean = {key: value for key, value in params.items() if value is not None and value != ""}
    response = api_request("GET", path, params=clean)
    try:
        return response.json()
    except ValueError:
        st.error(f"The API endpoint `{path}` returned invalid JSON.")
        st.stop()


def as_records(payload: Any) -> list[dict]:
    """Normalize common API list envelopes to a list of row dictionaries."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("items", "results", "data", "records", "rows"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
    return []


def as_frame(payload: Any) -> pd.DataFrame:
    if isinstance(payload, dict) and not any(isinstance(payload.get(k), list) for k in ("items", "results", "data", "records", "rows")):
        return pd.DataFrame([payload])
    return pd.DataFrame(as_records(payload))


def safe_num(value: Any, default: float = 0) -> float:
    try:
        number = pd.to_numeric(value, errors="coerce")
        return default if pd.isna(number) else float(number)
    except (TypeError, ValueError):
        return default


def fmt_int(value: Any) -> str:
    return f"{int(safe_num(value)):,}"


def fmt_pct(value: Any, digits: int = 2) -> str:
    number = safe_num(value, float("nan"))
    return "—" if pd.isna(number) else f"{number:.{digits}f}%"


def table(payload: Any, empty: str = "No records returned for this selection.") -> None:
    frame = as_frame(payload)
    if frame.empty:
        st.info(empty)
    else:
        st.dataframe(frame, width="stretch", hide_index=True)


def style_fig(fig, height: int = 330):
    fig.update_layout(
        template=PLOT_TEMPLATE,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=TEXT, family="Inter, Segoe UI, sans-serif"),
        margin=dict(l=12, r=12, t=52, b=12),
        height=height,
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color=MUTED)),
        hoverlabel=dict(bgcolor=CARD, font_color=TEXT),
    )
    fig.update_xaxes(gridcolor="rgba(36,67,101,.55)", zeroline=False)
    fig.update_yaxes(gridcolor="rgba(36,67,101,.55)", zeroline=False)
    return fig


def section(title: str, subtitle: str | None = None) -> None:
    st.markdown(f'<div class="zr-title">{html.escape(title)}</div>', unsafe_allow_html=True)
    if subtitle:
        st.caption(subtitle)


def kpi(col, label: str, value: str, help_text: str | None = None) -> None:
    with col:
        st.metric(label, value, help=help_text)


def download_csv(frame: pd.DataFrame, filename: str, label: str = "Download CSV") -> None:
    st.download_button(
        label,
        data=frame.to_csv(index=False).encode("utf-8-sig"),
        file_name=filename,
        mime="text/csv",
    )


# Sidebar
with st.sidebar:
    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:11px;margin:4px 0 14px">
          <div style="width:40px;height:40px;border-radius:11px;background:linear-gradient(135deg,{BLUE},{PURPLE});display:flex;align-items:center;justify-content:center;font-weight:900;color:white;font-size:1.25rem">Z</div>
          <div><div style="font-size:1.22rem;font-weight:800;color:{TEXT}">ZimRecon</div>
          <div style="font-size:.72rem;color:{MUTED}">RECONCILIATION INTELLIGENCE</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.caption("Synthetic data only. No real banking systems or customers.")
    page = st.radio(
        "Workspace",
        ["Executive overview", "Reconciliation", "Exceptions", "Data quality"],
        label_visibility="collapsed",
    )
    st.divider()
    st.markdown("**Reporting**")
    report_name = st.selectbox("Export report", ["exceptions", "matches", "rejected", "settlements", "breakdown", "runs"])
    if st.button("Prepare report", use_container_width=True):
        try:
            response = api_request("GET", f"/reports/{report_name}.csv")
            st.download_button(
                "Download report",
                data=response.content,
                file_name=f"zimrecon_{report_name}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        except Exception as exc:
            st.error(f"Report could not be prepared: {exc}")
    st.divider()
    st.caption(f"API endpoint: {API}")

# Global page header and filters
head_left, head_period, head_currency = st.columns([3.2, 1, 1])
with head_left:
    st.title(page)
    st.markdown('<div class="zr-sub">Operational control, reconciliation performance and exception intelligence</div>', unsafe_allow_html=True)
with head_period:
    period = st.selectbox("Reporting window", ["Last 7 days", "Last 30 days", "Last 90 days"])
with head_currency:
    global_currency = st.selectbox("Currency", ["All currencies", "USD", "ZWG", "ZAR"])

st.divider()

# Executive overview
if page == "Executive overview":
    summary = get("/summary")
    if not isinstance(summary, dict):
        st.error("The summary endpoint returned an unexpected response.")
        st.stop()

    rate = summary.get("reconciliation_rate_pct")
    k1, k2, k3, k4 = st.columns(4)
    kpi(k1, "Files received", fmt_int(summary.get("files_received")))
    kpi(k2, "Reconciliation rate", fmt_pct(rate), "API-reported reconciliation rate")
    kpi(k3, "Matched records", fmt_int(summary.get("matched_records")))
    kpi(k4, "Open exceptions", fmt_int(summary.get("open_exceptions_count")))
    st.caption(
        f"Failed files: {fmt_int(summary.get('files_failed'))} · "
        f"Late files: {fmt_int(summary.get('files_late'))} · "
        f"API calculation timestamp: {summary.get('generated_at', 'not supplied')}. "
        "Only API-reported values are displayed; comparison deltas are omitted when the API does not supply them."
    )

    left, right = st.columns([1.8, 1])
    with left:
        with st.container(border=True):
            section("Reconciliation performance trend", "Daily matched records divided by reported records; 95% is a reference target.")
            params = {"currency": "" if global_currency == "All currencies" else global_currency}
            trend_frame = as_frame(get("/breakdown/business_date", **params))
            required = {"business_date", "records", "matched"}
            if not trend_frame.empty and required.issubset(trend_frame.columns):
                trend_frame["business_date"] = pd.to_datetime(trend_frame["business_date"], errors="coerce")
                trend_frame["records"] = pd.to_numeric(trend_frame["records"], errors="coerce")
                trend_frame["matched"] = pd.to_numeric(trend_frame["matched"], errors="coerce")
                trend_frame = trend_frame.dropna(subset=["business_date", "records", "matched"])
                days = {"Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90}[period]
                trend_frame = trend_frame[trend_frame["business_date"] >= pd.Timestamp.today().normalize() - pd.Timedelta(days=days)]
                trend_frame = trend_frame.sort_values("business_date")
                trend_frame["rate_pct"] = trend_frame["matched"].div(trend_frame["records"].where(trend_frame["records"] != 0)).mul(100)
                trend_frame = trend_frame.dropna(subset=["rate_pct"])
                if not trend_frame.empty:
                    fig = go.Figure()
                    fig.add_trace(go.Scatter(x=trend_frame["business_date"], y=trend_frame["rate_pct"], mode="lines+markers", name="Reconciliation rate", line=dict(color=BLUE, width=3), marker=dict(size=6)))
                    fig.add_hline(y=95, line_dash="dash", line_color=GREEN, annotation_text="95% reference")
                    fig.update_yaxes(title="Rate", ticksuffix="%", range=[0, 100])
                    fig.update_xaxes(title=None)
                    st.plotly_chart(style_fig(fig, 330), width="stretch", config={"displaylogo": False})
                else:
                    st.info("No records fall within the selected reporting window.")
            else:
                st.info("The API has not supplied the fields needed for a dated trend.")

    with right:
        with st.container(border=True):
            section("Open exceptions by severity")
            exceptions = summary.get("open_exceptions", [])
            exc_frame = as_frame(exceptions)
            if not exc_frame.empty and {"severity", "count"}.issubset(exc_frame.columns):
                exc_frame["count"] = pd.to_numeric(exc_frame["count"], errors="coerce").fillna(0)
                fig = px.pie(exc_frame, names="severity", values="count", hole=.62,
                             color="severity", color_discrete_map={"HIGH": RED, "MEDIUM": ORANGE, "LOW": BLUE})
                total = int(exc_frame["count"].sum())
                fig.add_annotation(text=f"<b>{total:,}</b><br>Open", showarrow=False, font=dict(size=17, color=TEXT))
                st.plotly_chart(style_fig(fig, 330), width="stretch", config={"displaylogo": False})
            else:
                st.info("Severity counts are not available from the summary endpoint.")

    lower_a, lower_b = st.columns(2)
    with lower_a:
        with st.container(border=True):
            section("Matched vs unmatched by source", "Counts are compared; monetary amounts are not combined across currencies.")
            source_frame = as_frame(summary.get("by_source_currency", []))
            if not source_frame.empty and {"source", "matched", "unmatched"}.issubset(source_frame.columns):
                for col in ("matched", "unmatched"):
                    source_frame[col] = pd.to_numeric(source_frame[col], errors="coerce").fillna(0)
                grouped = source_frame.groupby("source", as_index=False)[["matched", "unmatched"]].sum().sort_values("matched", ascending=False)
                melted = grouped.melt(id_vars="source", var_name="outcome", value_name="records")
                fig = px.bar(melted, x="source", y="records", color="outcome", barmode="group",
                             color_discrete_map={"matched": BLUE, "unmatched": ORANGE})
                fig.update_layout(xaxis_title=None, yaxis_title="Records", legend_title=None)
                st.plotly_chart(style_fig(fig, 330), width="stretch", config={"displaylogo": False})
            else:
                st.info("Source-level matched/unmatched counts are unavailable.")

    with lower_b:
        with st.container(border=True):
            section("Source and currency breakdown")
            if not source_frame.empty:
                st.dataframe(source_frame, width="stretch", hide_index=True)
                if "currency" in source_frame.columns and "matched" in source_frame.columns:
                    by_currency = source_frame.copy()
                    by_currency["matched"] = pd.to_numeric(by_currency["matched"], errors="coerce").fillna(0)
                    fig = px.bar(by_currency, x="source", y="matched", color="currency", barmode="group",
                                 labels={"matched": "Matched records", "source": "Source"})
                    st.plotly_chart(style_fig(fig, 300), width="stretch", config={"displaylogo": False})
            else:
                st.info("No source/currency breakdown is available.")

    with st.container(border=True):
        section("Recent audit activity")
        try:
            audit_frame = as_frame(get("/audit", limit=10))
            if audit_frame.empty:
                st.info("No audit activity returned.")
            else:
                st.dataframe(audit_frame, width="stretch", hide_index=True)
        except Exception:
            st.info("The audit endpoint is unavailable or not enabled for this API key.")

# Reconciliation explorer
elif page == "Reconciliation":
    st.caption("Explore API-backed reconciliation results. Monetary measures require a single currency to avoid invalid cross-currency totals.")
    f1, f2, f3 = st.columns(3)
    dimension = f1.selectbox("Group by", ["source", "branch", "channel", "currency", "outcome", "business_date"],
                             format_func=lambda x: {"source":"Source system","branch":"Branch","channel":"Payment channel","currency":"Currency","outcome":"Outcome","business_date":"Business date"}[x])
    currency = f2.selectbox("Currency filter", ["All currencies", "USD", "ZWG", "ZAR"])
    source = f3.selectbox("Source filter", ["All sources", "core", "zipit", "zimswitch", "card", "mobile_money"])
    f4, f5, f6 = st.columns(3)
    branch = f4.text_input("Branch (exact match)")
    date_from = f5.date_input("From date", value=None)
    date_to = f6.date_input("To date", value=None)
    outcome_filter = st.text_input("Outcome (exact match)")

    c1, c2, c3 = st.columns(3)
    chart_type = c1.selectbox("Visualisation", ["Bar", "Stacked bar", "Line", "Pie", "Doughnut"])
    measure = c2.selectbox("Measure", ["Records", "Matched records", "Unmatched records", "Matched value", "Unmatched value"])
    sort_by = c3.selectbox("Sort", ["Largest first", "Smallest first", "Category name"])

    if date_from and date_to and date_from > date_to:
        st.error("From date must be on or before To date.")
        st.stop()

    data = get(
        f"/breakdown/{dimension}",
        currency="" if currency == "All currencies" else currency,
        source="" if source == "All sources" else source,
        branch=branch.strip(),
        status=outcome_filter.strip(),
        date_from=date_from.isoformat() if date_from else "",
        date_to=date_to.isoformat() if date_to else "",
    )
    frame = as_frame(data)
    columns = {"Records":"records", "Matched records":"matched", "Unmatched records":"unmatched",
               "Matched value":"matched_value", "Unmatched value":"unmatched_value"}
    value_col = columns[measure]
    is_money = measure in ("Matched value", "Unmatched value")

    if frame.empty:
        st.info("No records match the selected filters.")
    elif value_col not in frame.columns:
        st.warning(f"The API response does not contain `{value_col}`. Available columns: {', '.join(frame.columns.astype(str))}")
        st.dataframe(frame, width="stretch", hide_index=True)
    else:
        frame[value_col] = pd.to_numeric(frame[value_col], errors="coerce").fillna(0)
        if sort_by == "Largest first":
            frame = frame.sort_values(value_col, ascending=False)
        elif sort_by == "Smallest first":
            frame = frame.sort_values(value_col, ascending=True)
        elif dimension in frame.columns:
            frame = frame.sort_values(dimension, key=lambda x: x.astype(str))
        if is_money and currency == "All currencies":
            st.warning("Choose USD, ZWG or ZAR before charting a monetary value. Different currencies are never added together.")
        else:
            plot_frame = frame.copy()
            if dimension == "business_date" and dimension in plot_frame.columns:
                plot_frame[dimension] = pd.to_datetime(plot_frame[dimension], errors="coerce")
                plot_frame = plot_frame.dropna(subset=[dimension])
            title = f"{measure} by {dimension.replace('_', ' ').title()}"
            if chart_type in ("Pie", "Doughnut"):
                names = dimension
                if currency == "All currencies" and "currency" in plot_frame.columns:
                    plot_frame["_category"] = plot_frame[dimension].astype(str) + " · " + plot_frame["currency"].astype(str)
                    names = "_category"
                fig = px.pie(plot_frame, names=names, values=value_col,
                             hole=.58 if chart_type == "Doughnut" else 0, title=title)
            elif chart_type == "Line":
                if dimension != "business_date":
                    st.info("Choose Business date as the grouping dimension for a line chart.")
                    fig = None
                else:
                    fig = px.line(plot_frame, x=dimension, y=value_col,
                                  color="currency" if currency == "All currencies" and "currency" in plot_frame.columns else None,
                                  markers=True, title=f"{measure} over time")
            else:
                fig = px.bar(plot_frame, x=dimension, y=value_col,
                             color="currency" if currency == "All currencies" and "currency" in plot_frame.columns else None,
                             barmode="stack" if chart_type == "Stacked bar" else "group",
                             title=title)
                fig.update_xaxes(categoryorder="total descending")
            if fig is not None:
                st.plotly_chart(style_fig(fig, 430), width="stretch", config={"displaylogo": False})
        st.subheader("Filtered data")
        st.dataframe(frame, width="stretch", hide_index=True)
        download_csv(frame, "zimrecon_filtered_breakdown.csv", "Download filtered breakdown")

    st.divider()
    with st.expander("Settlement batches"):
        settlements = get("/settlements", limit=200)
        settlement_frame = as_frame(settlements)
        if "evidence" in settlement_frame.columns:
            settlement_frame = settlement_frame.drop(columns=["evidence"])
        table(settlement_frame.to_dict("records"))
    with st.expander("Reconciliation run history"):
        table(get("/runs"))

# Exceptions
elif page == "Exceptions":
    f1, f2, f3, f4, f5 = st.columns(5)
    status = f1.selectbox("Status", ["OPEN", "", "ASSIGNED", "INVESTIGATING", "ESCALATED", "REOPENED", "RESOLVED_WITH_EVIDENCE", "CLOSED_BY_ENGINE"])
    severity = f2.selectbox("Severity", ["", "HIGH", "MEDIUM", "LOW"])
    category = f3.text_input("Category contains")
    txn_search = f4.text_input("Source transaction ID")
    page_num = f5.number_input("Page", min_value=1, step=1)
    cases = as_records(get("/exceptions", status=status, severity=severity, category=category.strip(),
                           search=txn_search.strip(), limit=100, offset=(int(page_num)-1)*100))
    if not cases:
        st.info("No exceptions match these filters.")
    else:
        display_fields = ["id", "category", "severity", "status", "currency", "amount", "counterpart_amount", "reason", "assignee", "first_seen"]
        st.dataframe(pd.DataFrame([{k: row.get(k) for k in display_fields} for row in cases]), width="stretch", hide_index=True)
        chosen = st.selectbox("Inspect exception", [row.get("id") for row in cases])
        detail = get(f"/exceptions/{chosen}")
        st.subheader("Source record comparison")
        records = as_records(detail.get("records", [])) if isinstance(detail, dict) else []
        if records:
            record_frame = pd.DataFrame(records).astype(str)
            if "source_txn_id" in record_frame.columns:
                record_frame = record_frame.set_index("source_txn_id", drop=False)
            st.dataframe(record_frame.T, width="stretch")
        else:
            st.info("No source records were included in this exception detail.")
        if isinstance(detail, dict):
            with st.expander("Evidence", expanded=False):
                st.json(detail.get("exception", {}).get("evidence", {}), expanded=False)
            for title, key in [("Candidate scores","candidates"),("Matches","matches"),("Decision history","decisions"),("Original source rows","raw_records"),("Audit timeline","audit")]:
                with st.expander(title):
                    table(detail.get(key, []))
        with st.form("exception_action", clear_on_submit=True):
            action = st.selectbox("Action", ["assign", "investigate", "escalate", "resolve", "reopen"])
            assignee = st.text_input("Assignee (for assign)")
            note = st.text_area("Investigation note")
            evidence = st.text_input("Evidence reference (required for resolve where configured)")
            submitted = st.form_submit_button("Apply exception action")
            if submitted:
                result = api_request("POST", f"/exceptions/{chosen}/actions",
                                     json={"action":action,"assignee":assignee.strip(),"note":note.strip(),"evidence":evidence.strip()}).json()
                st.success(f"Exception {result.get('id', chosen)} updated. Status: {result.get('status', 'response received')}")

# Data quality
else:
    batches = get("/batches", limit=200)
    st.subheader("Recent ingestion batches")
    batch_frame = as_frame(batches)
    table(batch_frame.to_dict("records"))
    if not batch_frame.empty:
        numeric_cols = [c for c in ("total_rows", "accepted_rows", "rejected_rows") if c in batch_frame.columns]
        if numeric_cols:
            for col in numeric_cols:
                batch_frame[col] = pd.to_numeric(batch_frame[col], errors="coerce").fillna(0)
            q1, q2, q3 = st.columns(3)
            if "total_rows" in batch_frame:
                kpi(q1, "Rows received", fmt_int(batch_frame["total_rows"].sum()))
            if "accepted_rows" in batch_frame:
                kpi(q2, "Rows accepted", fmt_int(batch_frame["accepted_rows"].sum()))
            if "rejected_rows" in batch_frame:
                kpi(q3, "Rows rejected", fmt_int(batch_frame["rejected_rows"].sum()))
    d1, d2 = st.columns(2)
    with d1:
        with st.container(border=True):
            section("Suspected duplicate transactions")
            table(get("/breakdown/source", status="DUPLICATE_SUSPECTED"), "No suspected duplicates returned.")
    with d2:
        with st.container(border=True):
            section("Duplicate file submissions")
            table(get("/audit", action="DUPLICATE_FILE"), "No duplicate-file audit events returned.")
    st.subheader("Rejected rows")
    table(get("/rejected", limit=200), "No rejected rows returned.")
