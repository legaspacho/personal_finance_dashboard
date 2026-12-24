# -*- coding: utf-8 -*-
"""
Created on Mon Mar 22 17:28:20 2021

@author: legaspacho
"""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from datetime import datetime
import dash_bootstrap_components as dbc
from dash import Input, Output, html, dcc, dash
from main_pandas_exceptions import main, _pipeline_messages, detect_persons
import data_tab
from buy_vs_rent import calculate_mortgage_schedule, calculate_property_investment_summary, simulate_rent_vs_investment
from dash.dash_table import DataTable, Format
from scipy.optimize import root
import numpy as np
import math
import os
from pathlib import Path

cwd = os.getcwd()
path = Path(cwd) / "datasets"

print("⏳ Processing bank data (this may take a moment)...")
main(cwd)
print("✅ Data pipeline complete — starting dashboard")

# Detect available persons for the selector
_persons = detect_persons(cwd)
_person_options = [{"label": p, "value": p} for p in _persons] + [{"label": "Combined", "value": "Combined"}]

# Shared constant for investment deposit description filter
INVESTMENT_DESC_FILTER = "degiro|interactive brockers|interactive brokers"  # "brockers": spelling used by Neon

def _load_datasets(person=None):
    """Load spent_all and spent_category for a given person or combined.
    Each person includes their share of COMMON (divided by N persons).
    Combined includes full COMMON."""
    person = person or _persons[0]
    n_persons = len(_persons)

    if person == "Combined":
        dfs_cat, dfs_all = [], []
        for p in _persons:
            p_path = path / p
            if (p_path / "spent_category.csv").exists():
                dfs_cat.append(pd.read_csv(p_path / "spent_category.csv"))
            if (p_path / "spent_all.csv").exists():
                dfs_all.append(pd.read_csv(p_path / "spent_all.csv"))
        # Add full COMMON
        common_path = path / "COMMON"
        if (common_path / "spent_category.csv").exists():
            dfs_cat.append(pd.read_csv(common_path / "spent_category.csv"))
        if (common_path / "spent_all.csv").exists():
            dfs_all.append(pd.read_csv(common_path / "spent_all.csv"))
        df_category = pd.concat(dfs_cat, ignore_index=True).groupby(["year", "month", "category", "fix_variable"], as_index=False)[["Amount"]].sum()
        df_all = pd.concat(dfs_all, ignore_index=True)
    else:
        data_path = path / person
        df_category = pd.read_csv(data_path / "spent_category.csv")
        df_all = pd.read_csv(data_path / "spent_all.csv")
        # Add COMMON share (1/N)
        common_path = path / "COMMON"
        if (common_path / "spent_category.csv").exists():
            df_common_cat = pd.read_csv(common_path / "spent_category.csv")
            df_common_cat["Amount"] = df_common_cat["Amount"] / n_persons
            df_category = pd.concat([df_category, df_common_cat], ignore_index=True)
            df_category = df_category.groupby(["year", "month", "category", "fix_variable"], as_index=False)[["Amount"]].sum()
        if (common_path / "spent_all.csv").exists():
            df_common_all = pd.read_csv(common_path / "spent_all.csv")
            df_common_all["Amount"] = df_common_all["Amount"] / n_persons
            df_all = pd.concat([df_all, df_common_all], ignore_index=True)

    # Typed columns so an empty person (header-only CSVs, no bank data yet) behaves like a
    # normal one: .loc[:, "day"] = 1 raises on a frame without rows, plain assignment does not.
    for df in (df_category, df_all):
        for col in ("year", "month", "day", "Amount"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
    df_category["day"] = 1
    df_category["Date"] = pd.to_datetime(df_category[["year", "month", "day"]])
    df_all["Date"] = pd.to_datetime(df_all[["year", "month", "day"]])
    return df_category, df_all

# Load default person at startup
_df_category_raw, _df_all_raw = _load_datasets(_persons[0])

# create_dashboard()
app = dash.Dash(__name__, prevent_initial_callbacks=False, external_stylesheets=[dbc.themes.BOOTSTRAP])
server = app.server

def apply_dark_theme(fig, **kwargs):
    default_legend = dict(
        x=0.05, y=1, xanchor="left", yanchor="top",
        bgcolor='rgba(255, 255, 255, 0.2)',
        bordercolor='white', borderwidth=1,
        font=dict(color='white')
    )
    if 'legend' in kwargs:
        default_legend.update(kwargs.pop('legend'))
    fig.update_layout(
        paper_bgcolor='#333333',
        plot_bgcolor='#333333',
        font=dict(color='white', family="Arial, sans-serif", size=12),
        hoverlabel=dict(font_size=14, font_color='white'),
        title_font_size=14,
        legend=default_legend,
        **kwargs
    )
    _style_axes(fig)
    return fig

_GRID_COLOR = 'rgba(255, 255, 255, 0.10)'
_AXIS_LINE_COLOR = 'rgba(255, 255, 255, 0.35)'

def _style_axes(fig):
    """Give every axis visible tick labels and a soft gridline, without overriding
    anything a caller set explicitly (only properties still None are filled in)."""
    for axis in list(fig.select_xaxes()) + list(fig.select_yaxes()):
        defaults = {
            'showticklabels': True,
            'ticks': 'outside',
            'tickcolor': _AXIS_LINE_COLOR,
            'gridcolor': _GRID_COLOR,
            'gridwidth': 1,
            'zeroline': True,
            'zerolinecolor': _AXIS_LINE_COLOR,
            'linecolor': _AXIS_LINE_COLOR,
            # a secondary axis drawn over the primary one would double the gridlines
            'showgrid': axis.overlaying is None,
        }
        axis.update({k: v for k, v in defaults.items() if axis[k] is None})
        # tickfont is a compound property (never None), so check its fields
        if axis.tickfont.color is None:
            axis.tickfont.color = 'white'
        if axis.tickfont.size is None:
            axis.tickfont.size = 11

def _pnl_summary(person):
    """Realised / unrealised / income breakdown from the broker-based P&L files written by
    degiro_IB.py (pnl.py), per source with the same weights as the stock data. Open
    positions are valued at the latest price in IB_degiro.csv (unpriced ones at cost).
    Returns None (caller uses the old estimate) unless EVERY source with stock data has the
    complete set of P&L files, so a partly regenerated Combined view never shows a total
    that silently leaves a person out. Any unreadable file also gives None."""
    try:
        return _pnl_summary_unsafe(person)
    except Exception as e:
        print(f"P&L cards fall back to the estimate: {type(e).__name__}: {e}")
        return None


def _pnl_summary_unsafe(person):
    keys = ["real_stocks", "real_options", "real_ib_method", "unreal_stocks", "unreal_options",
            "dividends", "wht", "interest", "fees"]
    s = {k: 0.0 for k in keys}
    other, other_ok = 0.0, True
    used, unpriced, start, as_of = [], [], None, None
    for src, w in _sources_for(person):
        d = path / src
        if not (d / "IB_degiro.csv").exists():
            continue  # no stock data for this source: nothing to cover
        files = [d / f"pnl_{n}.csv" for n in ("realised", "open", "income")]
        if not all(f.exists() and f.stat().st_size > 0 for f in files):
            return None  # this source has stock data but no P&L files: do not mix
        realised, opened, income = (pd.read_csv(f) for f in files)
        px = pd.read_csv(d / "IB_degiro.csv", usecols=["Date", "Symbol", "Close_CHF"])
        px = px.dropna(subset=["Close_CHF"]).sort_values("Date").groupby("Symbol").tail(1).set_index("Symbol")
        used.append(src)
        if len(px):
            last = pd.to_datetime(px["Date"]).max()
            as_of = last if as_of is None else max(as_of, last)
        if not realised.empty:
            first = pd.to_datetime(realised["Opened"], errors="coerce").min()
            if pd.notna(first):
                start = first if start is None else min(start, first)
            r_hist = pd.to_numeric(realised["Realized_CHF_hist"], errors="coerce").fillna(0)
            for cat, key in (("Stocks", "real_stocks"), ("Options", "real_options")):
                s[key] += w * r_hist[realised["Category"] == cat].sum()
            s["real_ib_method"] += w * pd.to_numeric(realised["Realized_CHF"], errors="coerce").fillna(0).sum()
        for r in opened.itertuples():
            qty, cost = pd.to_numeric(r.Quantity, errors="coerce"), pd.to_numeric(r.Cost_CHF_hist, errors="coerce")
            key = "unreal_options" if r.Category == "Options" else "unreal_stocks"
            if r.Symbol in px.index and pd.notna(qty) and pd.notna(cost):
                value = qty * (100 if r.Category == "Options" else 1) * px.loc[r.Symbol, "Close_CHF"]
                s[key] += w * (value - cost)
            else:
                unpriced.append(r.Symbol)
        amt = pd.to_numeric(income["Amount_CHF"], errors="coerce").fillna(0) if not income.empty else pd.Series(dtype=float)
        for typ, key in (("Dividend", "dividends"), ("Withholding tax", "wht"), ("Interest", "interest"), ("Fee", "fees")):
            if not income.empty:
                s[key] += w * amt[income["Type"] == typ].sum()
        o = None
        chk = d / "pnl_check.csv"
        if chk.exists() and chk.stat().st_size > 0:
            c = pd.read_csv(chk)
            hit = c[c["Item"].astype(str).str.startswith("All: Other")]["Ours_CHF"] if "Item" in c.columns else []
            o = float(hit.iloc[0]) if len(hit) and pd.notna(hit.iloc[0]) else None
        if o is None:
            other_ok = False
        else:
            other += w * o
    if not used:
        return None
    s["realised"] = s["real_stocks"] + s["real_options"]
    s["unrealised"] = s["unreal_stocks"] + s["unreal_options"]
    s["income"] = s["dividends"] + s["wht"] + s["interest"] + s["fees"]
    s["total"] = s["realised"] + s["unrealised"] + s["income"]
    s.update(other=other if other_ok else None, used=used, unpriced=sorted(set(unpriced)),
             start=start, as_of=as_of)
    return s


def _pnl_cards(s, fmt):
    """Card contents (total, unrealised, realised) with the breakdown under each number."""
    sub = lambda text: html.Div(text, style={'color': '#aaaaaa', 'fontSize': '11px'})
    since = f" since {s['start']:%b %Y}" if s["start"] is not None and pd.notna(s["start"]) else ""
    asof = f", prices {s['as_of']:%d %b %Y}" if s["as_of"] is not None else ""
    total = [fmt(s["total"]),
             sub(f"realised {s['realised']:,.0f} + unrealised {s['unrealised']:,.0f} + income {s['income']:,.0f}"
                 f"{since}{asof}")]
    if s["other"] is not None:
        total.append(sub(f"value + cash − deposits = {s['total'] + s['other']:,.0f} "
                         f"(this total {s['other']:+,.0f} other: FX, accruals, price sources)"))
    if len(s["used"]) > 1:
        total.append(sub(f"from: {', '.join(s['used'])}"))
    unreal = [fmt(s["unrealised"]),
              sub(f"stocks {s['unreal_stocks']:,.0f} · options {s['unreal_options']:,.0f}")]
    if s["unpriced"]:
        unreal.append(sub(f"no price, at cost: {', '.join(s['unpriced'])}"))
    real = [fmt(s["realised"]),
            sub(f"stocks {s['real_stocks']:,.0f} · options {s['real_options']:,.0f}"),
            sub(f"not in realised, added to total: dividends {s['dividends']:,.0f} · tax {s['wht']:,.0f} · "
                f"interest {s['interest']:,.0f} · fees {s['fees']:,.0f}"),
            sub(f"IB-style (CHF at sale date, not used in total): {s['real_ib_method']:,.0f}")]
    return total, unreal, real


def kpi_color(current, comparison, higher_is_better=True):
    """Return green if improving, red if worsening, white if equal."""
    if higher_is_better:
        return '#00CC66' if current > comparison else '#FF4444' if current < comparison else 'white'
    return '#00CC66' if current < comparison else '#FF4444' if current > comparison else 'white'

KPI_TITLE_STYLE = {'color': '#aaaaaa', 'fontSize': '12px', 'textTransform': 'uppercase', 'letterSpacing': '0.05em', 'marginBottom': '4px'}
KPI_VALUE_STYLE = {'color': 'white', 'fontSize': '26px', 'fontWeight': '600', 'lineHeight': '1.2'}
KPI_SUB_STYLE = {'color': '#aaaaaa', 'fontSize': '12px', 'marginTop': '2px'}

def _kpi_card(title, value_id, sub_ids):
    """KPI card: small title, big headline number, one or more small lines underneath."""
    return dbc.Card(
        dbc.CardBody([
            html.Div(title, style=KPI_TITLE_STYLE),
            html.Div(id=value_id, style=KPI_VALUE_STYLE),
            *[html.Div(id=s, style=KPI_SUB_STYLE) for s in sub_ids],
        ]),
        className="h-100",
        style={'backgroundColor': '#333333'},
    )

def kpi_delta(current, comparison, text, higher_is_better=True):
    """Coloured line with an up/down arrow comparing current to a reference value."""
    arrow = '▲' if current > comparison else '▼' if current < comparison else '='
    return html.Span(f"{arrow} {text}", style={'color': kpi_color(current, comparison, higher_is_better)})

def _chf(value):
    return f"{int(round(value)):,} CHF"

def _axis_range(min_values, max_values, step=5000, tickmarks=5):
    """Axis range rounded to `step` with evenly spaced tick values, ignoring NaN inputs
    (empty series). Returns None when there is nothing to plot so the caller can fall
    back to Plotly's autorange; a flat series still gets a one-step-wide range."""
    lows = [v for v in min_values if pd.notna(v)]
    highs = [v for v in max_values if pd.notna(v)]
    if not lows and not highs:
        return None
    lo = math.floor(min(lows or highs) / step) * step
    hi = math.ceil(max(highs or lows) / step) * step
    if hi <= lo:
        hi = lo + step
    tickvals = [lo + (hi - lo) / tickmarks * i for i in range(tickmarks)] + [lo, hi]
    return dict(range=[lo, hi], tickvals=tickvals)

def _year_marks(months, start, end):
    """Range-slider marks on January of each year, labelled with the year only."""
    marks = {i: {'label': ym[:4], 'style': {'color': 'white'}}
             for i, ym in months.items() if start <= i <= end and ym.endswith("-01")}
    if not marks and start in months:
        marks[start] = {'label': months[start], 'style': {'color': 'white'}}
    return marks

list_columns=["year","month","category","fix_variable","Description","Amount"]
list_columns_type = [
    {"id": "year", "name": "year", "type": "numeric"},
    {"id": "month", "name": "month", "type": "numeric"},
    {"id": "category", "name": "category", "type": "text"},
    {"id": "fix_variable", "name": "fix_variable", "type": "text"},
    {"id": "Description", "name": "Description", "type": "text"},
    {"id": "Amount", "name": "Amount", "type": "numeric"},
]
categories_include = ["all","taxes","investment","holidays","housing","restaurant","insurance","transportation","sport","others","food","entertainment","subscriptions","clothes","health"]

def generate_months():
    current_date = datetime.now()
    current_year = current_date.year
    current_month = current_date.month

    # Derive start date from bank_init.csv "Start Date Dashboard" row
    init_path = Path(cwd) / "InputFiles" / "Person_1" / "Initialisation" / "bank_init.csv"
    start_year, start_month_val = 2021, 9  # fallback
    if init_path.exists():
        try:
            df_init = pd.read_csv(init_path)
            row = df_init[df_init["Description"] == "Start Date Dashboard"]
            if not row.empty:
                dt = pd.to_datetime(row["Date"].iloc[0], format='%d/%m/%Y')
                start_year = dt.year
                start_month_val = dt.month
        except Exception:
            pass

    end_year = current_date.year + 1
    end_month = 12

    months = {}
    index = start_month_val
    for year in range(start_year, end_year + 1):
        for month in range(1, 13):
            if year == start_year and month < start_month_val:
                continue
            if year == end_year and month > end_month:
                continue
            months[index] = f"{year}-{month:02d}"
            index += 1

    max_value = (current_year - start_year) * 12 + (current_month) + 1
    return months, max_value, start_month_val

# Get month labels and maximum value
months, max_value, start_month = generate_months()

# Sorting operators (https://dash.plotly.com/datatable/filtering)

# Buy vs Rent default inputs
BVR_DEFAULTS = {
    'purchase_price': 600000, 'own_funds_ratio': 30, 'interest_rate': 3,
    'insurance_rate': 0.04, 'mortgage_duration_years': 15, 'one_off_fees_ratio': 10,
    'flat_maintenance_rate': 0.5, 'nebenkosten_per_year': 2500, 'annual_growth_rate': 2,
    'monthly_rent': 1800, 'rent_inflation_rate': 1, 'stock_market_return': 6,
    'total_simulation_years': 30,
}

def bvr_input(label, id_name, default_value, step=0.01):
    return html.Div([
        html.Label(label, style={'color': 'white'}),
        dcc.Input(id=id_name, type='number', value=default_value, min=0, step=step,
                  style={'backgroundColor': '#444444', 'color': 'white', 'border': '1px solid #555', 'width': '100%'})
    ], style={'padding': '8px', 'display': 'inline-block', 'width': '30%', 'minWidth': '200px'})

# Build status banner from pipeline messages
def _build_status_banner():
    if not _pipeline_messages:
        return html.Div()
    items = []
    for m in _pipeline_messages:
        color = '#FF4444' if m['level'] == 'warning' else '#aaaaaa'
        items.append(html.Div(m['msg'], style={'color': color, 'fontSize': '11px'}))
    return html.Details([
        html.Summary("📋 Data pipeline log", style={'color': 'white', 'cursor': 'pointer', 'fontSize': '12px'}),
        html.Div(items, style={'padding': '5px 15px'})
    ], style={'backgroundColor': '#2a2a2a', 'padding': '8px', 'borderRadius': '5px', 'marginBottom': '10px'})

tab_finance = html.Div(
    children=[
        html.Div(id="app_init"),
        
        # Dark background for the entire app
        html.Div(style={'backgroundColor': '#1a1a1a', 'padding': '20px'}, children=[
            _build_status_banner(),
            # Person selector
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("View as:", className="text-white"),
                                    dcc.RadioItems(
                                        id="person_selector",
                                        value=_persons[0],
                                        options=_person_options,
                                        inline=True,
                                        className="text-white",
                                        inputStyle={"marginRight": "4px"},
                                        labelStyle={"color": "white", "marginRight": "12px"},
                                    ),
                                ]
                            ),
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=12,
                    ),
                ],
                className="mb-2",
            ),
            # Filter bar: date range first, then categories and aggregation options
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Div(
                                        [
                                            html.Label("Date range", className="text-white"),
                                            html.Span(id="month_slider_label", style={'color': '#aaaaaa'}),
                                        ],
                                        style={'display': 'flex', 'justifyContent': 'space-between'},
                                    ),
                                    dcc.RangeSlider(
                                        id='month_slider',
                                        min=start_month,
                                        max=max_value,
                                        value=[start_month, max_value],
                                        marks=_year_marks(months, start_month, max_value),
                                        step=1,
                                        included=True,
                                    ),
                                ]
                            ),
                            className="h-100",
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=5,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Categories", className="text-white"),
                                    dcc.Dropdown(
                                        id="include_category",
                                        options=[{"label": c, "value": c} for c in categories_include if c != "all"],
                                        value=[],
                                        multi=True,
                                        placeholder="All categories",
                                        style={'backgroundColor': '#444444', 'color': 'black'},
                                    ),
                                ]
                            ),
                            className="h-100",
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=3,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Spending aggregation", className="text-white"),
                                    dcc.RadioItems(
                                        id="spent_aggregation",
                                        value="all",
                                        labelStyle={'display': 'block', 'color': 'white'},
                                        inputStyle={"marginRight": "4px"},
                                        options=[
                                            {"label": "All time", "value": "all"},
                                            {"label": "Yearly avg", "value": "yearly"},
                                            {"label": "Monthly avg", "value": "monthly"},
                                        ],
                                        className="text-white",
                                    ),
                                ]
                            ),
                            className="h-100",
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=2,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Area chart grouping", className="text-white"),
                                    dcc.RadioItems(
                                        id="aggregate_category",
                                        value="yes",
                                        labelStyle={'display': 'block', 'color': 'white'},
                                        inputStyle={"marginRight": "4px"},
                                        options=[
                                            {"label": "By category", "value": "yes"},
                                            {"label": "By merchant", "value": "no"},
                                        ],
                                        className="text-white",
                                    ),
                                ]
                            ),
                            className="h-100",
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=2,
                    ),
                ],
                className="mb-4",
            ),

            # KPI row: big headline number, coloured delta underneath
            dbc.Row(
                [
                    dbc.Col(_kpi_card("Net worth", "networth_value", ["networth_sub", "networth_sub2"]), width=2),
                    dbc.Col(_kpi_card("Portfolio + cash", "portfolio_value", ["portfolio_sub", "portfolio_sub2"]), width=2),
                    dbc.Col(_kpi_card("Saving rate YTD", "saving_rate_value", ["saving_rate_sub"]), width=2),
                    dbc.Col(_kpi_card("Income saved YTD", "saved_ytd_value", ["saved_ytd_sub"]), width=2),
                    dbc.Col(_kpi_card("Dividends YTD", "dividends_YtD_value", ["dividends_YtD_sub", "xirr_value"]), width=2),
                    dbc.Col(
                        _kpi_card(
                            html.Div(
                                [
                                    dcc.Dropdown(
                                        id="kpi_category",
                                        options=[{"label": c, "value": c} for c in categories_include if c not in ("all", "salary")],
                                        value="restaurant",
                                        clearable=False,
                                        style={'width': '150px', 'backgroundColor': '#444444', 'color': 'black', 'textTransform': 'none'},
                                    ),
                                    html.Span("spend YTD"),
                                ],
                                style={'display': 'flex', 'alignItems': 'center', 'gap': '6px'},
                            ),
                            "category_ytd_value",
                            ["category_ytd_sub", "category_month_sub"],
                        ),
                        width=2,
                    ),
                ],
                className="mb-4",
            ),

            # Row with Graphs
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader("Monthly spent (excl. investments)", className="card-title text-white"),
                                dcc.Graph(id="cumulative"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=6,
                    ),
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader([
                                    "IB DEGIRO",
                                    dcc.Dropdown(
                                        id="stock_details",
                                        value="highlevel",
                                        options=[
                                            {"label": "High level", "value": "highlevel"},
                                            {"label": "Details Dividends", "value": "details_dividends"},
                                            {"label": "Details Stocks", "value": "details_stocks"},
                                            {"label": "Deep Finder YTD", "value": 'deepfinder_ytd'},
                                            {"label": "Deep Finder inception", "value": 'deepfinder_inception'},
                                        ],
                                        clearable=False,
                                        style={'width': '220px', 'backgroundColor': '#444444', 'color': 'black'},
                                    ),
                                ], className="card-title text-white", style={'display': 'flex', 'alignItems': 'center', 'justifyContent': 'space-between', 'gap': '10px'}),
                                dcc.Graph(id="stock_market_macro"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=6,
                    ),
                ],
                className="mb-4",
            ),

            # Another row with graphs
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader("History spent breakdown", className="card-title text-white"),
                                dcc.Graph(id="max_overview"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=6,
                    ),
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader("History spent breakdown", className="card-title text-white"),
                                dcc.Graph(id="treemap_graph"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=6,
                    ),
                ],
                className="mb-4",
            ),

            # Last row of graphs
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader("Monthly spent (excl. taxes, investments)", className="card-title text-white"),
                                dcc.Graph(id="line_graph"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=6,
                    ),
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader("Category over time", className="card-title text-white"),
                                dcc.Graph(id="category_time"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=6,
                    ),
                ],
                className="mb-4",
            ),

            # Year-over-year comparison
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            [
                                dbc.CardHeader([
                                    "Year-over-Year comparison: ",
                                    dcc.Dropdown(
                                        id="yoy_category",
                                        options=[{"label": c, "value": c} for c in categories_include if c != "all"],
                                        value="restaurant",
                                        clearable=False,
                                        style={'width': '200px', 'display': 'inline-block', 'backgroundColor': '#444444', 'color': 'black'},
                                    ),
                                ], className="card-title text-white", style={'display': 'flex', 'alignItems': 'center', 'gap': '10px'}),
                                dcc.Graph(id="yoy_graph"),
                            ],
                            style={'backgroundColor': '#333333'},
                        ),
                        width=12,
                    ),
                ],
                className="mb-4",
            ),

            # Individual transactions table
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.H5("Individual transactions", className="card-title text-white"),
                                    DataTable(
                                        id='new_built_table',
                                        columns=list_columns_type,
                                        data=[],  # Dynamically loading data here
                                        editable=False,
                                        filter_action='native',  # Enable column search functionality
                                        filter_options={'case': 'insensitive'},  # typing in lower case also finds UPPER CASE
                                        page_size=18,
                                        sort_action='native',  # Enable user to sort columns interactively
                                        style_header={  # Styling the header row
                                            'backgroundColor': '#444444',  # Dark gray header
                                            'color': 'white',  # White text in header
                                            'fontWeight': 'bold',  # Bold text for clarity
                                        },
                                        style_cell={  # Styling individual cells
                                            'backgroundColor': '#333333',  # Dark gray background
                                            'color': 'white',  # White text
                                            'border': '1px solid #444444',  # Light border for separation
                                            'textAlign': 'left',  # Align text to the left
                                        },
                                        style_table={  # Styling the overall table
                                            'height': 'auto',  # Adjust height to fit data
                                            'overflowY': 'auto',  # Scrollable table
                                        },
                                        style_data={  # Styling the data rows
                                            'backgroundColor': '#333333',  # Same dark background
                                            'color': 'white',  # White text for data
                                        },
                                        style_filter={
                                            'backgroundColor': '#444444',
                                            'color': 'white',
                                            'border': '1px solid #555555',
                                            'fontWeight': 'bold',
                                        },
                                        style_data_conditional=[  # Optional conditional formatting for hovering rows
                                            {
                                                'if': {'state': 'active'},  # Active (hovered) row
                                                'backgroundColor': '#555555',  # Darker gray on hover
                                                'border': '1px solid white',  # White border for hovered rows
                                            }
                                        ]
                                    ),
                                ]
                            ),
                            style={'backgroundColor': '#333333'},
                        ),
                        width=12,
                    ),
                ],
            ),
        ])
    ]
)

tab_buy_vs_rent = html.Div(style={'backgroundColor': '#1a1a1a', 'padding': '20px'}, children=[
    html.H2("Real Estate: Buy vs. Rent Simulator", className="text-white", style={'textAlign': 'center'}),
    html.Div(style={'border': '1px solid #555', 'padding': '10px', 'borderRadius': '5px', 'backgroundColor': '#333333'}, children=[
        bvr_input("Purchase Price (CHF)", "bvr-purchase-price", BVR_DEFAULTS['purchase_price'], step=10000),
        bvr_input("Own Funds (%)", "bvr-own-funds", BVR_DEFAULTS['own_funds_ratio'], step=1),
        bvr_input("Mortgage Rate (%)", "bvr-interest-rate", BVR_DEFAULTS['interest_rate'], step=0.1),
        bvr_input("Mortgage Duration (Years)", "bvr-duration", BVR_DEFAULTS['mortgage_duration_years'], step=1),
        bvr_input("Notary Fees (%)", "bvr-notary-fees", BVR_DEFAULTS['one_off_fees_ratio'], step=0.5),
        bvr_input("Property Growth (%/yr)", "bvr-growth", BVR_DEFAULTS['annual_growth_rate'], step=0.5),
        bvr_input("Monthly Rent (CHF)", "bvr-rent", BVR_DEFAULTS['monthly_rent'], step=100),
        bvr_input("Rent Inflation (%/yr)", "bvr-rent-inflation", BVR_DEFAULTS['rent_inflation_rate'], step=0.1),
        bvr_input("Stock Return (%/yr)", "bvr-stock-return", BVR_DEFAULTS['stock_market_return'], step=0.5),
        bvr_input("Maintenance (% of price/yr)", "bvr-maintenance", BVR_DEFAULTS['flat_maintenance_rate'], step=0.1),
        bvr_input("Nebenkosten (CHF/yr)", "bvr-nebenkosten", BVR_DEFAULTS['nebenkosten_per_year'], step=100),
        bvr_input("Simulation Years", "bvr-sim-years", BVR_DEFAULTS['total_simulation_years'], step=1),
    ]),
    html.Div(id='bvr-summary-text', style={'color': 'white', 'padding': '15px', 'fontSize': '16px'}),
    dcc.Graph(id='bvr-graph', style={'height': '600px'}),
    dbc.Row([
        dbc.Col(dbc.Card([
            dbc.CardHeader("Property Investment Summary", className="text-white"),
            DataTable(id='bvr-invest-table', columns=[], data=[], page_size=15,
                style_header={'backgroundColor': '#444444', 'color': 'white', 'fontWeight': 'bold'},
                style_cell={'backgroundColor': '#333333', 'color': 'white', 'border': '1px solid #444444'},
                style_table={'overflowX': 'auto'}),
        ], style={'backgroundColor': '#333333'}), width=6),
        dbc.Col(dbc.Card([
            dbc.CardHeader("Rent vs. Investment Summary", className="text-white"),
            DataTable(id='bvr-rent-table', columns=[], data=[], page_size=15,
                style_header={'backgroundColor': '#444444', 'color': 'white', 'fontWeight': 'bold'},
                style_cell={'backgroundColor': '#333333', 'color': 'white', 'border': '1px solid #444444'},
                style_table={'overflowX': 'auto'}),
        ], style={'backgroundColor': '#333333'}), width=6),
    ], className="mb-4"),
])

# Load trade data once at startup for the per-stock buy overlay
_STOCK_DATA_AVAILABLE = False
_cash_float = 0.0

def _load_stock_data(person=None):
    """Load stock data for a person or combined (sum of all persons).
    Each person includes their share of COMMON stock (1/N).
    Combined includes full COMMON stock."""
    persons_to_load = _persons if person == "Combined" else [person or _persons[0]]
    n_persons = len(_persons)
    dfs, cash_total = [], 0.0
    source_names = []
    for p in persons_to_load:
        p_path = path / p
        ib_path = p_path / "IB_degiro.csv"
        cash_path = p_path / "IB_degiro_cash.csv"
        if ib_path.exists():
            df = pd.read_csv(ib_path)
            df["Date"] = pd.to_datetime(df["Date"])
            dfs.append(df)
            source_names.append(p)
        if cash_path.exists():
            try:
                df_c = pd.read_csv(cash_path)
                cash_total += float(df_c["Total"].iloc[0])
            except Exception:
                pass
    # Add COMMON stock data
    common_path = path / "COMMON"
    common_ib = common_path / "IB_degiro.csv"
    common_cash = common_path / "IB_degiro_cash.csv"
    if common_ib.exists():
        df_common = pd.read_csv(common_ib)
        df_common["Date"] = pd.to_datetime(df_common["Date"])
        if person == "Combined":
            dfs.append(df_common)  # full COMMON
        else:
            # 1/N share: scale quantity and value columns
            for col in ["Stock Quantity", "Dividends_tot", "total_chf", "total_chf_constant"]:
                if col in df_common.columns:
                    df_common[col] = df_common[col] / n_persons
            dfs.append(df_common)
        source_names.append("COMMON")
    if common_cash.exists():
        try:
            df_cc = pd.read_csv(common_cash)
            common_cash_val = float(df_cc["Total"].iloc[0])
            if person == "Combined":
                cash_total += common_cash_val
            else:
                cash_total += common_cash_val / n_persons
        except Exception:
            pass
    if dfs:
        df_combined = _align_stock_sources(dfs)
        df_combined.attrs["last_dates"] = {name: d["Date"].max() for name, d in zip(source_names, dfs)}
        return df_combined, cash_total, True
    return pd.DataFrame(columns=["Date","Symbol","Stock Quantity","Close_CHF","Dividends_tot","total_chf","total_chf_constant"]), 0.0, False

def _align_stock_sources(dfs):
    """Concatenate per-source stock frames (persons / COMMON) so every source covers the
    same end date. A source whose data stops earlier has its last daily snapshot carried
    forward onto the later dates of the other sources; otherwise a per-date sum would
    silently drop that source after its last date. Positions sold before a source's last
    date are not extended, because they are not in that last snapshot."""
    if len(dfs) == 1:
        return dfs[0]
    all_dates = pd.Index(sorted(pd.concat([d["Date"] for d in dfs]).dropna().unique()))
    parts = []
    for d in dfs:
        parts.append(d)
        last = d["Date"].max()
        if pd.isna(last):
            continue
        later = all_dates[all_dates > last]
        if len(later) == 0:
            continue
        snapshot = d[d["Date"] == last]
        filled = pd.concat([snapshot.assign(Date=dt) for dt in later], ignore_index=True)
        parts.append(filled)
    return pd.concat(parts, ignore_index=True)

try:
    _df_ib_degiro_raw, _cash_float, _STOCK_DATA_AVAILABLE = _load_stock_data(_persons[0])
except Exception as e:
    print(f"Warning: Could not load stock data: {e}")
    _df_ib_degiro_raw = pd.DataFrame(columns=["Date","Symbol","Stock Quantity","Close_CHF","Dividends_tot","total_chf","total_chf_constant"])

# Load auxiliary stock CSVs once at startup (snp500 from first person that has it);
# refreshed by the "Reload data" button (data_tab).
def _load_snp():
    for _p in _persons:
        _snp_path = path / _p / "snp500.csv"
        if _snp_path.exists():
            try:
                df = pd.read_csv(_snp_path)
                df["Date"] = pd.to_datetime(df["Date"])
                return df
            except Exception:
                pass
    return pd.DataFrame(columns=["Date","stock_chf_tot","stock_usd_tot"])

def _refresh_cached_data():
    global _df_snp_raw
    _df_snp_raw = _load_snp()

_df_snp_raw = _load_snp()

# Broker deposits (exact settle dates from IB/Degiro) and daily IB NAV are per person:
# datasets/<person>/deposits.csv and daily_nav.csv, written by degiro_IB.py.
_EMPTY_DEPOSITS = pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]"), "total_invested_chf": pd.Series(dtype="float")})
_EMPTY_NAV = pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]"), "Cash": pd.Series(dtype="float"), "NAV": pd.Series(dtype="float")})

def _read_dated_csv(file_path):
    try:
        df = pd.read_csv(file_path)
        df["Date"] = pd.to_datetime(df["Date"])
        return df
    except Exception:
        return None

def _sources_for(person):
    """(source folder, weight) pairs: a person gets their own files plus a 1/N share of
    COMMON (same rule as _load_stock_data); Combined gets every person plus full COMMON."""
    names = list(_persons) if person == "Combined" else [person or _persons[0]]
    pairs = [(p, 1.0) for p in names]
    if (path / "COMMON").is_dir():
        pairs.append(("COMMON", 1.0 if person == "Combined" else 1.0 / len(_persons)))
    return pairs

def _load_deposits(person=None):
    """Broker deposits for a person (positive = money in). Empty if none on file."""
    dfs = []
    for src, w in _sources_for(person):
        df = _read_dated_csv(path / src / "deposits.csv")
        if df is not None and not df.empty:
            df["total_invested_chf"] = df["total_invested_chf"] * w
            dfs.append(df)
    if not dfs:
        return _EMPTY_DEPOSITS.copy()
    return pd.concat(dfs, ignore_index=True).sort_values("Date").reset_index(drop=True)

def _load_nav(person=None):
    """Daily IB NAV and cash for a person. For several sources the values are summed per
    day, each source carried forward after its last date (zero before its first date)."""
    dfs = []
    for src, w in _sources_for(person):
        df = _read_dated_csv(path / src / "daily_nav.csv")
        if df is not None and not df.empty:
            df = df.groupby("Date", as_index=False)[["Cash", "NAV"]].sum()
            df[["Cash", "NAV"]] = df[["Cash", "NAV"]] * w
            dfs.append(df)
    return _sum_nav_frames(dfs)

def _load_nav_for(persons):
    """Summed daily NAV of a list of persons (each with their COMMON share)."""
    return _sum_nav_frames([n for n in (_load_nav(p) for p in persons) if not n.empty])

def _sum_nav_frames(dfs):
    if not dfs:
        return _EMPTY_NAV.copy()
    if len(dfs) == 1:
        return dfs[0].sort_values("Date").reset_index(drop=True)
    idx = [d.set_index("Date").sort_index() for d in dfs]
    dates = sorted(set().union(*[d.index for d in idx]))
    total = sum(d.reindex(dates).ffill().fillna(0) for d in idx)
    return total.rename_axis("Date").reset_index()

def _latest_cash(src):
    """Ending settled cash from the latest IB Cash Report (IB_degiro_cash.csv), 0 if none."""
    try:
        return float(pd.read_csv(path / src / "IB_degiro_cash.csv")["Total"].iloc[0])
    except Exception:
        return 0.0

def _cash_by_date(person, dates):
    """Broker cash on each date, same sources and weights as _load_stock_data.
    Dates before the source's last IB NAV date use IB's daily cash (daily_nav.csv),
    carried forward between report days and back-filled before the first one. From
    the last NAV date on, and for sources without NAV history (e.g. Degiro-only), the
    latest settled cash is used, as before: so today's figures do not change."""
    dates = pd.DatetimeIndex(pd.to_datetime(pd.Series(dates)).values)
    uniq = dates.unique()  # reindex below needs unique labels; mapped back at the end
    total = pd.Series(0.0, index=uniq)
    for src, w in _sources_for(person):
        latest = _latest_cash(src) * w
        nav = _read_dated_csv(path / src / "daily_nav.csv")
        if nav is None or nav.empty or "Cash" not in nav.columns:
            total += latest
            continue
        s = nav.groupby("Date")["Cash"].sum().sort_index() * w
        hist = s.reindex(s.index.union(uniq)).ffill().bfill().reindex(uniq)
        total += hist.where(uniq < s.index.max(), latest).fillna(latest)  # NaT dates get latest
    return total.reindex(dates).values

# Cash float already loaded via _load_stock_data above

# Build buy/sell points from split-adjusted trade data
def _load_trade_points(person=None):
    persons_to_load = _persons if person == "Combined" else [person or _persons[0]]
    dfs = []
    for p in persons_to_load:
        trades_path = path / p / "trades_split_adjusted.csv"
        if trades_path.exists():
            df = pd.read_csv(trades_path)
            df["Date"] = pd.to_datetime(df["Date"])
            df["Quantity"] = pd.to_numeric(df["Quantity"], errors="coerce")
            dfs.append(df)
    return pd.concat(dfs, ignore_index=True) if dfs else pd.DataFrame(columns=["Date", "Symbol", "Quantity"])

_df_trades = _load_trade_points(_persons[0])

_OPTION_SYMBOL_RE = r"^\S+ \d{2}[A-Z]{3}\d{2} \S+ [CP]$"  # e.g. "INTC 19MAR27 50 C"

def _load_option_underlying_prices(person=None):
    """Daily CHF close and stock splits of option underlyings, written by degiro_IB.py to
    option_underlyings.csv. Used only by the Stock Price chart. Prices do not depend on
    the person, so every person's file is read and de-duplicated (a person whose
    degiro_IB.py run is older still gets a chart)."""
    dfs = []
    for p in _persons + ["COMMON"]:
        f = path / p / "option_underlyings.csv"
        if f.exists():
            try:
                d = pd.read_csv(f)
                d["Date"] = pd.to_datetime(d["Date"])
                dfs.append(d)
            except Exception:
                pass
    if not dfs:
        return pd.DataFrame(columns=["Date", "Symbol", "Close_CHF", "Stock Splits"])
    df = pd.concat(dfs, ignore_index=True)
    if "Stock Splits" not in df.columns:
        df["Stock Splits"] = 0.0
    return df.sort_values("Date").drop_duplicates(["Date", "Symbol"], keep="last")

def _option_underlyings(symbols):
    """Underlying tickers of option symbols, e.g. 'INTC 19MAR27 50 C' -> 'INTC'."""
    s = pd.Series(list(symbols), dtype="object").dropna().astype(str)
    return sorted(set(s[s.str.match(_OPTION_SYMBOL_RE)].str.split().str[0]))

# Get stock symbols for dropdown, default to largest position
if _STOCK_DATA_AVAILABLE:
    _stock_symbols = sorted(_df_ib_degiro_raw["Symbol"].dropna().unique().tolist())
    _latest_date = _df_ib_degiro_raw["Date"].max()
    _df_latest_pos = _df_ib_degiro_raw[_df_ib_degiro_raw["Date"] == _latest_date].copy()
    _df_latest_pos["value"] = _df_latest_pos["Stock Quantity"].fillna(0) * _df_latest_pos["Close_CHF"].fillna(0)
    _default_stock = _df_latest_pos.groupby("Symbol")["value"].sum().idxmax() if not _df_latest_pos.empty else None
else:
    _stock_symbols = []
    _default_stock = None

tab_investment = html.Div(style={'backgroundColor': '#1a1a1a', 'padding': '20px'}, children=[
    html.H2("Investment Portfolio Analysis", className="text-white", style={'textAlign': 'center'}),

    # Person selector for investment tab
    dbc.Row([
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("View as:", className="text-white"),
            dcc.RadioItems(
                id="investment_person_selector",
                value=_persons[0],
                options=_person_options,
                inline=True,
                className="text-white",
                inputStyle={"marginRight": "4px"},
                labelStyle={"color": "white", "marginRight": "12px"},
            ),
        ]), style={'fontSize': '12px', 'backgroundColor': '#333333'}), width=12),
    ], className="mb-2"),

    # KPI Row
    dbc.Row([
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Total Gain", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_total_gain', className='card-text text-white'),
        ]), style={'backgroundColor': '#333333'}), width=3),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Unrealised Gain", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_unrealised', className='card-text text-white'),
        ]), style={'backgroundColor': '#333333'}), width=2),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Realised Gain (sales, with income below)", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_realised', className='card-text text-white'),
        ]), style={'backgroundColor': '#333333'}), width=2),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Annualised Return (XIRR)", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_xirr_portfolio', className='card-text text-white'),
        ]), style={'backgroundColor': '#333333'}), width=2),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("TWR (vs VT)", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_twr_portfolio', className='card-text text-white'),
        ]), style={'backgroundColor': '#333333'}), width=3),
    ], className="mb-4"),

    # Row 1: IB DEGIRO Overview + Portfolio Details side by side
    dbc.Row([
        dbc.Col(dbc.Card([
            dbc.CardBody([
                html.Label("Stock details:", className="text-white", style={'fontSize': '12px'}),
                dcc.RadioItems(
                    id="portfolio_stock_details",
                    value="highlevel",
                    labelStyle={'display': 'inline-block', 'color': 'white', 'marginRight': '10px', 'fontSize': '11px'},
                    options=[
                        {"label": "High level", "value": "highlevel"},
                        {"label": "Dividends", "value": "details_dividends"},
                        {"label": "Stocks", "value": "details_stocks"},
                        {"label": "Deep YTD", "value": 'deepfinder_ytd'},
                        {"label": "Deep inception", "value": 'deepfinder_inception'},
                    ],
                    className="text-white",
                    inline=True,
                ),
            ], style={'padding': '8px'}),
            dcc.Graph(id="portfolio_ib_degiro_graph"),
        ], style={'backgroundColor': '#333333'}), width=6),
        dbc.Col(dbc.Card([
            dbc.CardBody([
                html.Label("Select view:", className="text-white", style={'fontSize': '12px'}),
                dcc.RadioItems(
                    id="portfolio_view",
                    value="allocation",
                    labelStyle={'display': 'inline-block', 'color': 'white', 'marginRight': '10px', 'fontSize': '11px'},
                    options=[
                        {"label": "Current Allocation", "value": "allocation"},
                        {"label": "Per-Stock Growth", "value": "per_stock_xirr"},
                        {"label": "Monthly Returns %", "value": "monthly_returns"},
                        {"label": "Rolling XIRR", "value": "rolling_xirr"},
                        {"label": "XIRR Contributors", "value": "xirr_contributors"},
                    ],
                    className="text-white",
                    inline=True,
                ),
            ], style={'padding': '8px'}),
            html.Div([
                html.Label("Contributors period:", className="text-white", style={'fontSize': '11px', 'marginRight': '5px'}),
                dcc.DatePickerRange(
                    id="contributors_date_range",
                    start_date=None,
                    end_date=None,
                    start_date_placeholder_text="Start date",
                    end_date_placeholder_text="End date",
                    style={'fontSize': '11px'},
                ),
            ], style={'padding': '4px 8px', 'display': 'flex', 'alignItems': 'center'}),
            dcc.Graph(id="portfolio_detail_graph"),
        ], style={'backgroundColor': '#333333'}), width=6),
    ], className="mb-4"),

    # Row 2.5: Yearly Performance Comparison Table (VT CHF vs Portfolio CHF)
    dbc.Row([
        dbc.Col(dbc.Card([
            dbc.CardHeader("Yearly Performance Comparison — VT CHF vs My Portfolio CHF", className="card-title text-white"),
            DataTable(
                id='yearly_perf_table',
                columns=[
                    {"name": "Year", "id": "Year", "type": "numeric"},
                    {"name": "VT CHF Performance (%)", "id": "VT CHF Perf (%)", "type": "numeric"},
                    {"name": "Portfolio incl. Cash (%)", "id": "Portfolio CHF Perf (%)", "type": "numeric"},
                    {"name": "Portfolio excl. Cash (%)", "id": "Portfolio excl. Cash (%)", "type": "numeric"},
                ],
                data=[],
                page_size=15,
                sort_action='native',
                style_header={
                    'backgroundColor': '#444444', 'color': 'white', 'fontWeight': 'bold',
                },
                style_cell={
                    'backgroundColor': '#333333', 'color': 'white',
                    'border': '1px solid #444444', 'textAlign': 'center',
                },
                style_table={'overflowX': 'auto'},
                style_data_conditional=[
                    {'if': {'filter_query': '{VT CHF Perf (%)} > 0', 'column_id': 'VT CHF Perf (%)'},
                     'color': '#00CC66'},
                    {'if': {'filter_query': '{VT CHF Perf (%)} < 0', 'column_id': 'VT CHF Perf (%)'},
                     'color': '#FF4444'},
                    {'if': {'filter_query': '{Portfolio CHF Perf (%)} > 0', 'column_id': 'Portfolio CHF Perf (%)'},
                     'color': '#00CC66'},
                    {'if': {'filter_query': '{Portfolio CHF Perf (%)} < 0', 'column_id': 'Portfolio CHF Perf (%)'},
                     'color': '#FF4444'},
                    {'if': {'filter_query': '{Portfolio excl. Cash (%)} > 0', 'column_id': 'Portfolio excl. Cash (%)'},
                     'color': '#00CC66'},
                    {'if': {'filter_query': '{Portfolio excl. Cash (%)} < 0', 'column_id': 'Portfolio excl. Cash (%)'},
                     'color': '#FF4444'},
                ],
            ),
        ], style={'backgroundColor': '#333333'}), width=12),
    ], className="mb-4"),

    # Row 3: Per-stock price chart with buy points
    dbc.Row([
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Select stock:", className="text-white"),
            dcc.Dropdown(
                id="stock_selector",
                options=[{"label": s, "value": s} for s in _stock_symbols]
                        + [{"label": f"{u} (options)", "value": u}
                           for u in _option_underlyings(_stock_symbols) if u not in _stock_symbols],
                value=_default_stock,
                clearable=False,
                style={'backgroundColor': '#444444', 'color': 'black'},
            ),
        ]), style={'backgroundColor': '#333333'}), width=2),
        dbc.Col(dbc.Card([
            dbc.CardHeader("Stock Price & Buy Points", className="card-title text-white"),
            dcc.Graph(id="stock_price_graph"),
        ], style={'backgroundColor': '#333333'}), width=10),
    ], className="mb-4"),

    # Row 4: Holdings table
    dbc.Row([
        dbc.Col(dbc.Card([
            dbc.CardHeader("Holdings", className="card-title text-white"),
            DataTable(id='holdings_table', columns=[], data=[], page_size=20,
                style_header={'backgroundColor': '#444444', 'color': 'white', 'fontWeight': 'bold'},
                style_cell={'backgroundColor': '#333333', 'color': 'white', 'border': '1px solid #444444', 'textAlign': 'left'},
                style_table={'overflowX': 'auto'},
                sort_action='native'),
        ], style={'backgroundColor': '#333333'}), width=12),
    ]),
])

app.layout = html.Div(style={'backgroundColor': '#1a1a1a'}, children=[
    dcc.Tabs(id='main-tabs', value='tab-finance', persistence=True, persistence_type='session', children=[
        dcc.Tab(label='Finance Dashboard', value='tab-finance',
            style={'backgroundColor': '#333333', 'color': 'white', 'padding': '10px'},
            selected_style={'backgroundColor': '#1a1a1a', 'color': 'white', 'borderTop': '2px solid #119dff', 'padding': '10px'},
            children=[tab_finance]),
        dcc.Tab(label='Investment Portfolio', value='tab-portfolio',
            style={'backgroundColor': '#333333', 'color': 'white', 'padding': '10px'},
            selected_style={'backgroundColor': '#1a1a1a', 'color': 'white', 'borderTop': '2px solid #119dff', 'padding': '10px'},
            children=[tab_investment]),
        dcc.Tab(label='Buy vs. Rent', value='tab-bvr',
            style={'backgroundColor': '#333333', 'color': 'white', 'padding': '10px'},
            selected_style={'backgroundColor': '#1a1a1a', 'color': 'white', 'borderTop': '2px solid #119dff', 'padding': '10px'},
            children=[tab_buy_vs_rent]),
        dcc.Tab(label='Data & categories', value='tab-data',
            style={'backgroundColor': '#333333', 'color': 'white', 'padding': '10px'},
            selected_style={'backgroundColor': '#1a1a1a', 'color': 'white', 'borderTop': '2px solid #119dff', 'padding': '10px'},
            children=[data_tab.build_tab(cwd, _persons)]),
    ]),
])
data_tab.register_callbacks(app, cwd, _persons, after_reload=_refresh_cached_data)


def _month_start(dates):
    return pd.to_datetime(dates).dt.to_period("M").dt.to_timestamp()

def _value_at(df, col, when):
    """Last value of df[col] on or before `when` (df sorted by Date), 0 if none."""
    past = df[df["Date"] <= when]
    return float(past[col].iloc[-1]) if not past.empty else 0.0

def _wealth_components(person, df_finance_raw, df_finance_raw_all):
    """Cumulative net-worth components over the full history, same definition as the
    'Total wealth' lines of the cumulative graph: bank balance (excl. pillar 2a),
    broker portfolio + broker cash, pillar 3a, and pillar 2a separately."""
    df_bank = df_finance_raw[df_finance_raw["category"] != "pillar2a"]
    df_bank = df_bank.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
    df_bank["value"] = df_bank["Amount"].cumsum()

    df_2a = df_finance_raw[df_finance_raw["category"] == "pillar2a"]
    df_2a = df_2a.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
    df_2a["value"] = df_2a["Amount"].cumsum()

    df_3a = df_finance_raw_all[df_finance_raw_all["Description"].str.lower().str.contains("viac|3a", na=False)].copy()
    df_3a["Date"] = _month_start(df_3a["Date"])
    df_3a = df_3a.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
    df_3a["value"] = (df_3a["Amount"] * -1).cumsum()

    df_ib, cash, stock_avail = _load_stock_data(person)
    if stock_avail:
        df_port = df_ib.groupby("Date", as_index=False)[["total_chf"]].sum().sort_values("Date")
        df_port["value"] = df_port["total_chf"] + _cash_by_date(person, df_port["Date"])
    else:
        df_port = pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]"), "value": pd.Series(dtype="float")})
    return df_bank, df_port, df_3a, df_2a, stock_avail, df_ib.attrs.get("last_dates", {})


def _portfolio_as_of_note(last_dates):
    """'as of <date>' for the stock data, plus which source (person / COMMON) stops
    earlier and is carried forward at its last known value."""
    dates = {k: v for k, v in last_dates.items() if pd.notna(v)}
    if not dates:
        return ""
    latest = max(dates.values())
    note = f"as of {latest:%Y-%m-%d} (latest price data)"
    stale = [f"{k} {v:%Y-%m-%d}" for k, v in sorted(dates.items()) if (latest - v).days > 7]
    if stale:
        note += f"; carried forward from {', '.join(stale)}"
    return note


@app.callback(
    [
        Output("networth_value", "children"),
        Output("networth_sub", "children"),
        Output("networth_sub2", "children"),
        Output("portfolio_value", "children"),
        Output("portfolio_sub", "children"),
        Output("portfolio_sub2", "children"),
        Output("saving_rate_value", "children"),
        Output("saving_rate_sub", "children"),
        Output("saved_ytd_value", "children"),
        Output("saved_ytd_sub", "children"),
    ],
    Input("person_selector", "value"),
)
def update_kpis(person):
    df_finance_raw, df_finance_raw_all = _load_datasets(person)
    today = pd.Timestamp(datetime.today().date())
    year_ago = today - pd.DateOffset(years=1)
    this_year, this_month = today.year, today.month

    # Net worth and portfolio value: today vs 12 months ago
    df_bank, df_port, df_3a, df_2a, stock_avail, stock_last_dates = _wealth_components(person, df_finance_raw, df_finance_raw_all)
    def net_worth(when):
        return _value_at(df_bank, "value", when) + _value_at(df_port, "value", when) + _value_at(df_3a, "value", when)
    nw_now, nw_prev = net_worth(today), net_worth(year_ago)
    nw_2a = nw_now + _value_at(df_2a, "value", today)
    networth_value = _chf(nw_now)
    networth_sub = kpi_delta(nw_now, nw_prev, f"{nw_now - nw_prev:+,.0f} CHF vs 12 months ago")
    networth_sub2 = f"incl. pillar 2a: {_chf(nw_2a)}"

    if stock_avail and not df_port.empty:
        # Compare the latest stock data with 12 months before that date, not before today,
        # so stale price data does not distort the change.
        as_of = df_port["Date"].max()
        pf_now, pf_prev = _value_at(df_port, "value", as_of), _value_at(df_port, "value", as_of - pd.DateOffset(years=1))
        portfolio_value = _chf(pf_now)
        portfolio_sub = kpi_delta(pf_now, pf_prev, f"vs {_chf(pf_prev)} 12 months earlier")
        portfolio_sub2 = _portfolio_as_of_note(stock_last_dates)
    else:
        portfolio_value = "N/A"
        portfolio_sub = "No stock data, run degiro_IB.py"
        portfolio_sub2 = ""

    # Saved YTD vs the same months last year (excl. investments and pillar 2a)
    df_saving = df_finance_raw_all[~df_finance_raw_all["category"].isin(["investment", "pillar2a"])]
    df_salary = df_finance_raw_all[df_finance_raw_all["category"] == "salary"]
    def ytd(df, year):
        return float(df[(df["year"] == year) & (df["month"] <= this_month)]["Amount"].sum())
    saved_now, saved_prev = ytd(df_saving, this_year), ytd(df_saving, this_year - 1)
    saved_ytd_value = _chf(saved_now)
    saved_ytd_sub = kpi_delta(saved_now, saved_prev, f"vs {_chf(saved_prev)} same period last year")

    income_now, income_prev = ytd(df_salary, this_year), ytd(df_salary, this_year - 1)
    if income_now > 0:
        rate_now = saved_now / income_now * 100
        saving_rate_value = f"{rate_now:.0f}%"
        if income_prev > 0:
            rate_prev = saved_prev / income_prev * 100
            saving_rate_sub = kpi_delta(rate_now, rate_prev, f"vs {rate_prev:.0f}% same period last year")
        else:
            saving_rate_sub = "no income last year to compare"
    else:
        saving_rate_value = "N/A"
        saving_rate_sub = "no salary recorded this year"

    return (networth_value, networth_sub, networth_sub2, portfolio_value, portfolio_sub, portfolio_sub2,
            saving_rate_value, saving_rate_sub, saved_ytd_value, saved_ytd_sub)


@app.callback(
    [
        Output("category_ytd_value", "children"),
        Output("category_ytd_sub", "children"),
        Output("category_month_sub", "children"),
    ],
    [Input("kpi_category", "value"), Input("person_selector", "value")],
)
def update_category_kpi(category, person):
    """Spend for the selected category, shown as a positive number (lower is better)."""
    _, df_finance_raw_all = _load_datasets(person)
    df_cat = df_finance_raw_all[df_finance_raw_all["category"] == category]
    today = datetime.today()
    prev_month = today.month - 1 if today.month > 1 else 12
    prev_month_year = today.year if today.month > 1 else today.year - 1

    def spend(mask):
        return -float(df_cat.loc[mask, "Amount"].sum())

    ytd_now = spend((df_cat["year"] == today.year) & (df_cat["month"] <= today.month))
    ytd_prev = spend((df_cat["year"] == today.year - 1) & (df_cat["month"] <= today.month))
    m_now = spend((df_cat["year"] == today.year) & (df_cat["month"] == today.month))
    m_prev = spend((df_cat["year"] == prev_month_year) & (df_cat["month"] == prev_month))

    return (
        _chf(ytd_now),
        kpi_delta(ytd_now, ytd_prev, f"vs {_chf(ytd_prev)} same period last year", higher_is_better=False),
        kpi_delta(m_now, m_prev, f"this month {_chf(m_now)} vs {_chf(m_prev)} last month", higher_is_better=False),
    )


@app.callback(Output("month_slider_label", "children"), Input("month_slider", "value"))
def update_month_slider_label(slider_date):
    return f"{months.get(slider_date[0], '?')} → {months.get(slider_date[1], '?')}"

def _no_bank_data_fig(person):
    """Figure with a setup hint, for Finance-tab charts when a person has no bank data yet."""
    who = person if person and person != "Combined" else "any person"
    folder = f"InputFiles/{person}/&lt;bank&gt;/" if person and person != "Combined" else "InputFiles/&lt;person&gt;/&lt;bank&gt;/"
    fig = go.Figure()
    apply_dark_theme(fig)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.add_annotation(text=f"No bank data for {who} yet:<br>add CSVs to {folder} and run check_setup.py",
                       xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
                       font=dict(color="white", size=15))
    return fig


@app.callback(
        Output("category_time", "figure"),
        Input("person_selector", "value"),

)
def all_graphs(person):

    df_finance_raw, _ = _load_datasets(person)
    if df_finance_raw.empty:
        return _no_bank_data_fig(person)

    df_category_sum = df_finance_raw
    df_category_sum = df_category_sum[~((df_category_sum["category"] == "taxes")
                              | (df_category_sum["category"] == "salary")
                              | (df_category_sum["category"] == "pillar2a")
                                | (df_category_sum["category"] == "investment"))].copy()
    df_category_sum = df_category_sum.groupby(["Date","category"],as_index=False)[["Amount"]].sum()
    df_category_sum = df_category_sum[~((df_category_sum["category"] == "others")&(df_category_sum["Amount"]>=8000))].copy()
    df_category_sum_pivot = pd.pivot(df_category_sum, index=['Date'], columns="category", values="Amount")
    df_category_sum_pivot.reset_index(inplace=True)  # drop frame pivot tables
    df_category_sum_pivot.fillna(0, inplace=True)
    df_category_sum_melt = df_category_sum_pivot.melt(id_vars=["Date"], var_name="category", value_name="Amount")
    df_category_sum = df_category_sum_melt
    df_category_sum['3m_roll'] = df_category_sum.groupby('category')['Amount'].rolling(window=3).mean().reset_index(drop=True)
    df_category_sum['6m_roll'] = df_category_sum.groupby('category')['Amount'].rolling(window=6).mean().reset_index(drop=True)
    df_category_sum['12m_roll'] = df_category_sum.groupby('category')['Amount'].rolling(window=12).mean().reset_index(drop=True)
    df_category_sum['24m_roll'] = df_category_sum.groupby('category')['Amount'].rolling(window=24).mean().reset_index(drop=True)

    unique_dates = df_category_sum['Date'].unique()
    # Find the maximum value in the 'date' column
    unique_dates_sorted = sorted(unique_dates, reverse=True)
    second_highest_unique_date = unique_dates_sorted[1]

    df_category_sum_latest = df_category_sum[df_category_sum["Date"] == second_highest_unique_date].copy()
    df_category_melt = df_category_sum_latest.melt(id_vars=["Date","category"], var_name="timeframe", value_name="value")

    df_category_melt = df_category_melt[~(df_category_melt["timeframe"] == "Amount")].copy()
    df_category_melt["value"] = df_category_melt["value"] * -1
    #df_category_melt = df_category_melt.sort_values(by=['value'], ascending=[False] )

    timeframe_order = ['3m_roll', '6m_roll', '12m_roll', '24m_roll']
    df_category_melt['timeframe'] = pd.Categorical(df_category_melt['timeframe'], categories=timeframe_order, ordered=True)

    df_3m_roll = df_category_melt[df_category_melt['timeframe'] == '3m_roll'].copy()
    sorted_categories = df_3m_roll.sort_values('value', ascending=False)['category'].tolist()

    df_category_melt['category'] = pd.Categorical(df_category_melt['category'], categories=sorted_categories, ordered=True)
    category_exclude = df_category_melt[(df_category_melt["timeframe"] == "3m_roll") & (df_category_melt["value"] < 0)]["category"].tolist()
    df_category_melt = df_category_melt[~(df_category_melt["category"].isin(category_exclude))]
    colors = ['black',"blue", 'green', 'red', 'orange', 'purple', 'brown']
    fig_category = go.Figure()

    i = 0
    for timeframe in df_category_melt["timeframe"].unique():
        df_category_melt_local = df_category_melt[df_category_melt["timeframe"] == timeframe].copy()
        # Sort df_category_melt_local to reflect the sorted order in categories
        df_category_melt_local = df_category_melt_local.sort_values(by='category', key=lambda x: x.map({cat: i for i, cat in enumerate(sorted_categories)}))
        
        fig_category.add_trace(go.Bar(
            name=timeframe,
            x=df_category_melt_local["category"],
            y=df_category_melt_local["value"],
            marker=dict(color=colors[i % len(colors)]),
        ))
        i += 1
    # Change the bar mode

    fig_category.update_layout(barmode='group')
    apply_dark_theme(fig_category,
        hovermode='x',
        xaxis=dict(title='Category', zeroline=False),
        yaxis=dict(title='Rolling Average CHF/month', zeroline=False),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )

    return fig_category


@app.callback(
    [
        Output("max_overview", "figure"),
        Output("cumulative", "figure"),
        Output("treemap_graph", "figure"),
        Output("new_built_table", "data"),
    ],
    [
        Input(component_id="spent_aggregation", component_property="value"),
        Input(component_id="include_category", component_property="value"),
        Input(component_id="month_slider", component_property="value"),
        Input("person_selector", "value"),
    ]
)
def main_graphs( spent_aggregation, catgory_include, slider_date, person):

    start_date_str = months[slider_date[0]] + '-01'
    end_date_str = months[slider_date[1]] + '-01'

    df_finance_raw, df_finance_raw_all = _load_datasets(person)
    if df_finance_raw_all.empty:
        return _no_bank_data_fig(person), _no_bank_data_fig(person), _no_bank_data_fig(person), []

    df_finance = df_finance_raw[(df_finance_raw["Date"] >= start_date_str) & (df_finance_raw["Date"] <= end_date_str)].copy()
    df_finance_all = df_finance_raw_all[(df_finance_raw_all["Date"] >= start_date_str) & (df_finance_raw_all["Date"] <= end_date_str)].copy()

    catgory_include = catgory_include or []  # multi-select dropdown: empty means all categories
    if ("all" not in catgory_include) & (len(catgory_include)>0):
        df_finance = df_finance[df_finance["category"].isin(catgory_include)].copy()
        df_finance_all = df_finance_all[df_finance_all["category"].isin(catgory_include)].copy()

    # Investments are transfers, not spending: hide them in the waterfall and treemap
    # unless the user explicitly ticks the "investment" category.
    show_investment = "investment" in (catgory_include or [])

    #Filtering the datasets
    if spent_aggregation == "all":
        df_finance_max = df_finance.groupby(["category", "fix_variable"], as_index=False)[["Amount"]].sum()  # ,'category_name'
    elif spent_aggregation == "yearly":
        count_year = len(df_finance["year"].unique())
        df_finance_max = df_finance.groupby(["category", "fix_variable"], as_index=False)[["Amount"]].sum()  # ,'category_name'
        df_finance_max["Amount"] = df_finance_max["Amount"] / count_year
    elif spent_aggregation == "monthly":
        count_month = len(df_finance["Date"].unique())
        df_finance_max = df_finance.groupby(["category", "fix_variable"], as_index=False)[["Amount"]].sum()  # ,'category_name'
        df_finance_max["Amount"] = df_finance_max["Amount"] / count_month
        #df_finance_max = df_finance_max.groupby(["category"], as_index=False)[["Amount"]].mean()

    df_waterfall = df_finance_max.sort_values(by='Amount', key=abs, ascending=False)
    df_waterfall = df_waterfall[df_waterfall["category"] != "pillar2a"]
    if not show_investment:
        df_waterfall = df_waterfall[df_waterfall["category"] != "investment"]
    df_waterfall = df_waterfall.groupby("category", as_index=False)[["Amount"]].sum()
    df_waterfall = df_waterfall.sort_values(by='Amount', key=abs, ascending=False)

    # #4 Transaction count per category on waterfall x-axis labels
    df_txn_count = df_finance_all.groupby("category", as_index=False).size().rename(columns={"size": "count"})
    count_map = dict(zip(df_txn_count["category"], df_txn_count["count"]))
    df_waterfall["label"] = df_waterfall["category"].apply(lambda c: f"{c} ({count_map.get(c, 0)})")

    waterfall_finance = go.Figure(go.Waterfall(
        name="20",
        orientation="v",
        x=df_waterfall["label"],
        textposition="outside",
        y=df_waterfall["Amount"],
        connector={"visible": False},
    ))

    apply_dark_theme(waterfall_finance,
        yaxis=dict(title="Amount"),
        xaxis=dict(title="Category"),
    )


    
    df_cum = df_finance[df_finance["category"] != "pillar2a"]
    df_cum = df_cum[df_cum["category"] != "investment"].copy()
    df_cum_2a = df_finance[df_finance["category"] != "investment"].copy()

    df_kontostand = df_finance_raw[df_finance_raw["category"] != "pillar2a"]
    df_kontostand = df_kontostand.groupby(["year", "month","Date"], as_index=False)[["Amount"]].sum()
    df_kontostand["cum"] = df_kontostand['Amount'].cumsum()
    df_kontostand["cum"] = (df_kontostand["cum"]/1000).round(1)*1000
    df_kontostand = df_kontostand[(df_kontostand["Date"] >= start_date_str) & (df_kontostand["Date"] <= end_date_str)].copy()

    df_cum = df_cum.groupby(["year", "month","Date"], as_index=False)[["Amount"]].sum()
    df_cum["cum"] = df_cum['Amount'].cumsum()
    df_cum["cum"] = (df_cum["cum"]/1000).round(1)*1000
    df_cum["Amount"] = df_cum["Amount"].round(0)

    df_cum_2a = df_cum_2a.groupby(["year", "month","Date"], as_index=False)[["Amount"]].sum()
    df_cum_2a["cum"] = df_cum_2a['Amount'].cumsum()
    df_cum_2a["cum"] = (df_cum_2a["cum"] / 1000).round(1) * 1000

    # Total wealth = Konto stand + portfolio value + broker cash + pillar 3a
    # Compute directly from components, not from Income cum
    # Note: portfolio data is from datasets/ root (not per-person yet)
    _person_ib, _person_cash, _person_stock_avail = _load_stock_data(person)
    df_portfolio_daily = _person_ib.groupby("Date", as_index=False)[["total_chf"]].sum().sort_values("Date") if _person_stock_avail else pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]"), "total_chf": pd.Series(dtype="float")})
    df_portfolio_daily["portfolio_plus_cash"] = df_portfolio_daily["total_chf"] + _cash_by_date(person, df_portfolio_daily["Date"])
    df_portfolio_monthly = df_portfolio_daily[["Date", "portfolio_plus_cash"]].set_index("Date").resample("MS").last().reset_index().dropna()

    # Pillar 3a: transactions categorised as "investment" with Viac/3a in description
    df_3a = df_finance_raw_all[df_finance_raw_all["Description"].str.lower().str.contains("viac|3a", case=False, na=False)].copy()
    if not df_3a.empty:
        df_3a["day"] = 1
        df_3a["Date"] = pd.to_datetime(df_3a[["year", "month", "day"]])
        df_3a_monthly = df_3a.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
        df_3a_monthly["pillar3a_cum"] = (df_3a_monthly["Amount"] * -1).cumsum()
    else:
        df_3a_monthly = pd.DataFrame({"Date": pd.Series(dtype="datetime64[ns]"), "pillar3a_cum": pd.Series(dtype="float")})

    df_wealth = pd.merge(df_kontostand[["Date", "cum"]], df_portfolio_monthly, on="Date", how="left")
    df_wealth = pd.merge(df_wealth, df_3a_monthly[["Date", "pillar3a_cum"]], on="Date", how="left")
    df_wealth["portfolio_plus_cash"] = df_wealth["portfolio_plus_cash"].ffill().fillna(0)
    df_wealth["pillar3a_cum"] = df_wealth["pillar3a_cum"].ffill().fillna(0)
    df_wealth["total_wealth"] = df_wealth["cum"] + df_wealth["portfolio_plus_cash"] + df_wealth["pillar3a_cum"]

    # Total wealth incl. 2a: Konto stand + portfolio + cash + pillar 3a + pillar 2a
    df_2a_only = df_finance_raw.copy()
    df_2a_only = df_2a_only[df_2a_only["category"] == "pillar2a"].copy()
    df_2a_only.loc[:, "day"] = 1
    df_2a_only["Date"] = pd.to_datetime(df_2a_only[["year", "month", "day"]])
    df_2a_only = df_2a_only.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
    df_2a_only["pillar2a_cum"] = df_2a_only["Amount"].cumsum()
    df_wealth_2a = pd.merge(df_kontostand[["Date", "cum"]], df_portfolio_monthly, on="Date", how="left")
    df_wealth_2a = pd.merge(df_wealth_2a, df_3a_monthly[["Date", "pillar3a_cum"]], on="Date", how="left")
    df_wealth_2a = pd.merge(df_wealth_2a, df_2a_only[["Date", "pillar2a_cum"]], on="Date", how="left")
    df_wealth_2a["portfolio_plus_cash"] = df_wealth_2a["portfolio_plus_cash"].ffill().fillna(0)
    df_wealth_2a["pillar3a_cum"] = df_wealth_2a["pillar3a_cum"].ffill().fillna(0)
    df_wealth_2a["pillar2a_cum"] = df_wealth_2a["pillar2a_cum"].ffill().fillna(0)
    df_wealth_2a["total_wealth"] = df_wealth_2a["cum"] + df_wealth_2a["portfolio_plus_cash"] + df_wealth_2a["pillar3a_cum"] + df_wealth_2a["pillar2a_cum"]

    graph_cum = go.Figure()
    graph_cum.add_trace(
        go.Bar(
            x=df_cum["Date"],
            y=df_cum["Amount"],
            name="Netto monthly",
            textposition="auto",
            yaxis='y1',
        )
    )

    graph_cum.add_trace(
        go.Scatter(
            x=df_cum["Date"],
            y=df_cum["cum"],
            name="Income cum",
            yaxis='y2',
            line=dict(color="#1f77b4"),
        )
    )
    graph_cum.add_trace(
        go.Scatter(
            x=df_cum_2a["Date"],
            y=df_cum_2a["cum"],
            name="Income cum (incl. 2a)",
            yaxis='y2',
            line=dict(color="#1f77b4", dash="dot"),
        )
    )

    graph_cum.add_trace(
        go.Scatter(
            x=df_kontostand["Date"],
            y=df_kontostand["cum"],
            name="Account balance",
            yaxis='y1',
        )
    )
    graph_cum.add_trace(
        go.Scatter(
            x=df_wealth["Date"],
            y=df_wealth["total_wealth"],
            name="Total wealth",
            yaxis='y2',
            line=dict(color="gold", width=2),
        )
    )
    graph_cum.add_trace(
        go.Scatter(
            x=df_wealth_2a["Date"],
            y=df_wealth_2a["total_wealth"],
            name="Total wealth (incl. 2a)",
            yaxis='y2',
            line=dict(color="gold", width=2, dash="dot"),
        )
    )
    #graph_cum.update_traces(mode="lines", hovertemplate=None, line=dict(width=2))
    y1 = _axis_range(
        [df_kontostand["cum"].min(), df_cum["Amount"].min()],
        [df_kontostand["cum"].max(), df_cum["Amount"].max()],
    )
    y2 = _axis_range(
        [df_cum["cum"].min()],
        [df_cum_2a["cum"].max(), df_wealth["total_wealth"].max(), df_wealth_2a["total_wealth"].max()],
    )
    if y1 is None and y2 is None:
        graph_cum.add_annotation(text="No non-investment transactions for this selection",
            xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=14))
    apply_dark_theme(graph_cum,
        hovermode="x unified",
        yaxis2=dict(overlaying='y', side='right', title="Cumulative worth [CHF]", **(y2 or {})),
        yaxis=dict(title="Monthly [CHF] saved/kontoStand", **(y1 or {})),
    )


    df_treemap = df_finance_all[df_finance_all["category"] !="salary"].copy()
    if not show_investment:
        df_treemap = df_treemap[df_treemap["category"] != "investment"].copy()
    df_treemap = df_treemap.groupby(["category","Description"], as_index=False)[["Amount"]].sum()  # ,'category_name'
    df_treemap = df_treemap[df_treemap["Amount"] <= 0].copy()
    df_treemap["Amount"] = abs(df_treemap["Amount"])
    df_treemap["all"] = "all"  # plain assignment also works on an empty frame (.loc[:, col] raises)
    if df_treemap.empty:
        # px.treemap cannot build a hierarchy from zero rows
        treemap_graph = go.Figure()
        treemap_graph.add_annotation(text="No spending for this selection",
            xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=14))
        treemap_graph.update_xaxes(visible=False)
        treemap_graph.update_yaxes(visible=False)
    else:
        treemap_graph = px.treemap(
            df_treemap,
            path=["all", "category", "Description"],
            values='Amount'
        )

    apply_dark_theme(treemap_graph, margin=dict(l=0, r=0, t=0, b=0))

    return waterfall_finance, graph_cum, treemap_graph, df_finance_all.to_dict('records')


@app.callback(
        Output("line_graph", "figure"),
    [
        Input(component_id="include_category", component_property="value"),
        Input(component_id="month_slider", component_property="value"),
        Input(component_id="aggregate_category", component_property="value"),
        Input("person_selector", "value"),
    ]
)
def area_category_graph(catgory_include, slider_date, aggregate_category, person):

    start_date_str = months[slider_date[0]] + '-01'
    end_date_str = months[slider_date[1]] + '-01'

    df_finance_raw, df_finance_raw_all = _load_datasets(person)
    if df_finance_raw_all.empty:
        return _no_bank_data_fig(person)

    #Filtering date
    df_finance = df_finance_raw[(df_finance_raw["Date"] >= start_date_str) & (df_finance_raw["Date"] <= end_date_str)].copy()
    df_finance_all = df_finance_raw_all[(df_finance_raw_all["Date"] >= start_date_str) & (df_finance_raw_all["Date"] <= end_date_str)].copy()

    catgory_include = catgory_include or []  # multi-select dropdown: empty means all categories
    if ("all" not in catgory_include) & (len(catgory_include)>0):
        df_finance = df_finance[df_finance["category"].isin(catgory_include)].copy()
        df_finance_all = df_finance_all[df_finance_all["category"].isin(catgory_include)].copy()

    #--------------------------------------------------------Line graph------------------------------------------------------------
    if aggregate_category == "yes":
        df_line_graph = df_finance[(df_finance["category"] != "salary") & (df_finance["category"] != "taxes") & (df_finance["category"] != "investment")].copy()
        color = "category"
        y_axis_legend = "Amount spent (CHF)"
    else:
        df_line_graph = df_finance_all[(df_finance_all["category"] != "salary") & (df_finance_all["category"] != "taxes") & (df_finance_all["category"] != "investment")].copy()
        df_line_graph["day"] = 1
        df_line_graph["Date"] = pd.to_datetime(df_line_graph[["year", "month","day"]])
        df_line_graph = df_line_graph.groupby(["Date","Description","category"],as_index=False)[["Amount"]].sum()
        color = "Description"
        threshold_aggregate = 0.01
        y_axis_legend = f"Amount spent (CHF) - Need to be more than {threshold_aggregate*100} % of total"

        total_amount = df_line_graph["Amount"].sum()
    
        df_desc_sum = df_line_graph.groupby("Description", as_index=False)["Amount"].sum()
        df_desc_sum["Percentage"] = (df_desc_sum["Amount"] / total_amount)
        
        top_descriptions = df_desc_sum[df_desc_sum["Percentage"] >= threshold_aggregate]["Description"].tolist()
        
        df_line_graph = df_line_graph[df_line_graph["Description"].isin(top_descriptions)]

    df_line_graph['HoverText'] = df_line_graph.apply(lambda row: f"{row['Date']}: {row['Amount']:.2f}" if row['Amount'] != 0 else "", axis=1)

    # Apply transformations for lowercase and truncation
    df_line_graph[color] = df_line_graph[color].str.lower()
    df_line_graph[color] = df_line_graph[color].apply(lambda x: x[:16])

    # Filter to negative amounts and convert them to positive for display
    df_line_graph = df_line_graph[df_line_graph["Amount"] < 0]
    df_line_graph["Amount"] = abs(df_line_graph["Amount"])

    # Aggregation and rolling calculations for smoothed data
    df_line_graph_sum = df_line_graph.groupby(["Date"], as_index=False)[["Amount"]].sum()
    df_line_graph_sum['Amount_roll_3'] = df_line_graph_sum["Amount"].rolling(window=3).mean().round()
    df_line_graph_sum['Amount_roll_6'] = df_line_graph_sum["Amount"].rolling(window=6).mean().round()
    df_line_graph_sum['Amount_roll_12'] = df_line_graph_sum["Amount"].rolling(window=12).mean().round()

    # Plotting the line graph using Plotly
    graph_line = px.area(df_line_graph, 
                        x="Date", 
                        y="Amount", 
                        color=color, 
                        line_group=color,
                        labels={
                            "Date": "Date",
                            color: "Legend",
                            "Amount": y_axis_legend
                        },
                        category_orders={
                            color: [
                                "housing",
                                "insurance",
                                "transportation",
                                "sport",
                                "restaurant",
                                "food",
                                "entertainment",
                                "subscriptions",
                                "others",
                                "health",
                                "clothes",
                                "holidays",
                            ]
                        })

    graph_line.add_trace(
        go.Scatter(
            x=df_line_graph_sum["Date"],
            y=df_line_graph_sum["Amount_roll_3"],
            name="3m avg",
            line=dict(color="black"),
        )
    )
    graph_line.add_trace(
        go.Scatter(
            x=df_line_graph_sum["Date"],
            y=df_line_graph_sum["Amount_roll_6"],
            name="6m avg",
            line=dict(color="black", dash="dot"),
        )
    )
    
    graph_line.add_trace(
        go.Scatter(
            x=df_line_graph_sum["Date"],
            y=df_line_graph_sum["Amount_roll_12"],
            name="12m avg",
            line=dict(color="blue", dash="dash"),
        )
    )

    graph_line.update_traces(mode="lines", hovertemplate=None)
    # Assuming you're adding stacked traces, set the opacity to 1
    graph_line.update_traces(opacity=1)

    apply_dark_theme(graph_line,
        hovermode="x unified",
        xaxis=dict(zeroline=False, automargin=True),
        yaxis=dict(zeroline=False, title="CHF/months"),
        legend_traceorder="reversed",
        legend=dict(orientation="v", yanchor="top", y=1, xanchor="right", x=1.3, font=dict(size=10)),
    )

    return graph_line


def load_prep_data_deepfinder(df):

    df = df.dropna(subset=["Close_CHF"]).copy()

    latest_date = df["Date"].max()

    # Compute the latest total value per stock (use absolute quantity)
    df.loc[:, 'Stock Quantity'] = df['Stock Quantity'].fillna(0)
    df['value'] = df['Stock Quantity'] * df['Close_CHF']
    latest_values = df[df["Date"] == latest_date].groupby("Symbol")["value"].sum()

    # Get top 20 stocks by value
    top20_symbols = latest_values.nlargest(20).index
    df_top20 = df[df["Symbol"].isin(top20_symbols)]
    return top20_symbols, df_top20

def compute_growth(df_stock, start_date):
    df_stock["Date"] = pd.to_datetime(df_stock["Date"])
    df_filtered = df_stock[df_stock["Date"] >= start_date]
    if df_filtered.empty:
        return np.nan
    first = df_filtered.sort_values("Date").iloc[0]["Close_CHF"]
    last = df_filtered.sort_values("Date").iloc[-1]["Close_CHF"]
    return (last - first) / first * 100 if first != 0 else np.nan

def compute_xirr(dates, amounts, guess=0.1):
    """Compute XIRR given lists of dates and cash flow amounts.
    Outflows (investments) should be negative, the final portfolio value positive."""
    dates = pd.to_datetime(dates)
    d0 = dates.min()
    years = np.array([(d - d0).days / 365.25 for d in dates])
    amounts = np.array(amounts, dtype=float)

    def npv(rate):
        with np.errstate(invalid='ignore'):
            return np.sum(amounts / (1 + rate) ** years)

    try:
        result = root(npv, guess)
        if result.success:
            return float(result.x[0])
    except Exception:
        pass
    return np.nan


def _xirr_inputs(person):
    """Deposit cash flows (negative) and end value used for the portfolio XIRR, using each
    person's own deposits.csv / daily_nav.csv: broker deposit dates when available,
    otherwise bank transfers to the brokers; end value = IB NAV on or before the latest
    stock data date, else stocks + broker cash. A person with stock data but no deposits
    at all is left out entirely (deposits and end value), because an end value without
    the money that bought it would give a meaningless return. Also returns the included
    and excluded persons."""
    persons_to_calc = _persons if person == "Combined" else [person]
    all_cf_dates, all_cf_amounts = [], []
    portfolio_total = 0
    included, excluded = [], []
    for p in persons_to_calc:
        df, cash_float, stock_avail = _load_stock_data(p)
        if not stock_avail:
            continue

        # Cash flows — broker deposit dates if available, else bank transfers
        df_broker_deps_p = _load_deposits(p)
        if not df_broker_deps_p.empty:
            # Broker deposits: positive amounts = money in, need negative for XIRR (outflows)
            cf_dates = df_broker_deps_p["Date"].tolist()
            cf_amounts = (df_broker_deps_p["total_invested_chf"] * -1).tolist()
        else:
            try:
                _, df_spend_all = _load_datasets(p)
            except Exception:
                df_spend_all = pd.DataFrame(columns=["Description", "year", "month", "day", "Amount"])
            df_invest_cf = df_spend_all[
                df_spend_all["Description"].astype(str).str.lower().str.contains(INVESTMENT_DESC_FILTER, case=False, na=False)
            ].copy()
            if df_invest_cf.empty:
                excluded.append(p)  # no deposits on record: leave this person out
                continue
            df_invest_cf["Date"] = pd.to_datetime(df_invest_cf[["year", "month", "day"]])
            df_invest_sum = df_invest_cf.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
            cf_dates = df_invest_sum["Date"].tolist()
            cf_amounts = df_invest_sum["Amount"].tolist()

        latest_date = df["Date"].max()
        df_latest = df[df["Date"] == latest_date]
        portfolio_value = (df_latest["Stock Quantity"].fillna(0) * df_latest["Close_CHF"].fillna(0)).sum()

        # Use NAV from IB AssetClass if available, otherwise stocks + cash
        df_nav = _load_nav(p)
        if not df_nav.empty and latest_date in df_nav["Date"].values:
            nav_value = df_nav[df_nav["Date"] == latest_date]["NAV"].iloc[0]
        elif not df_nav.empty:
            # Use closest prior NAV date
            prior = df_nav[df_nav["Date"] <= latest_date]
            nav_value = prior["NAV"].iloc[-1] if not prior.empty else portfolio_value + cash_float
        else:
            nav_value = portfolio_value + cash_float

        portfolio_total += nav_value
        all_cf_dates.extend(cf_dates)
        all_cf_amounts.extend(cf_amounts)
        included.append(p)
    return all_cf_dates, all_cf_amounts, portfolio_total, included, excluded


def _portfolio_xirr(person):
    """Portfolio XIRR shared by the Finance and Investment tabs. Starts on 1 January of
    the first calendar year with full daily IB NAV data, treating the NAV on that day as
    the initial investment; falls back to all deposits since the start otherwise."""
    all_cf_dates, all_cf_amounts, portfolio_total, included, excluded = _xirr_inputs(person)
    nav_at_start = pd.DataFrame()

    # Start-NAV method only when every included person has IB NAV data; otherwise the
    # starting value would miss part of the money behind the end value.
    navs = [_load_nav(p) for p in included]
    if navs and all(not n.empty for n in navs):
        df_nav_kpi = _load_nav(person) if person != "Combined" else _load_nav_for(included)
    else:
        df_nav_kpi = _EMPTY_NAV.copy()

    # Determine first full NAV year (for both XIRR and TWR)
    first_full_nav_year = None
    if not df_nav_kpi.empty:
        df_nav_kpi["Year"] = df_nav_kpi["Date"].dt.year
        df_nav_kpi["Month"] = df_nav_kpi["Date"].dt.month
        for yr in sorted(df_nav_kpi["Year"].unique()):
            if df_nav_kpi[df_nav_kpi["Year"] == yr]["Month"].min() == 1:
                first_full_nav_year = yr
                break
    cutoff_date = pd.Timestamp(year=first_full_nav_year, month=1, day=1) if first_full_nav_year else None

    # XIRR from combined cash flows — starting from first full NAV year
    if cutoff_date is not None:
        # Start XIRR from cutoff: initial "investment" = NAV at start of first full year
        nav_at_start = df_nav_kpi[df_nav_kpi["Date"] >= cutoff_date].sort_values("Date")
        if not nav_at_start.empty:
            start_nav_val = nav_at_start["NAV"].iloc[0]
            start_nav_date = nav_at_start["Date"].iloc[0]
            # Filter cash flows to only those from cutoff onward
            xirr_cf_dates = [start_nav_date]
            xirr_cf_amounts = [-start_nav_val]  # treat starting NAV as initial investment
            # all_cf_* hold deposits only (no end value), so every one from the cutoff is used
            for d, a in zip(all_cf_dates, all_cf_amounts):
                if d >= cutoff_date:
                    xirr_cf_dates.append(d)
                    xirr_cf_amounts.append(a)
            xirr_cf_dates.append(pd.Timestamp.now())
            xirr_cf_amounts.append(portfolio_total)
        else:
            xirr_cf_dates = all_cf_dates
            xirr_cf_amounts = all_cf_amounts
    else:
        xirr_cf_dates = all_cf_dates
        xirr_cf_amounts = all_cf_amounts
        # Still need to append final value if not already there
        if not xirr_cf_amounts or xirr_cf_amounts[-1] != portfolio_total:
            xirr_cf_dates.append(pd.Timestamp.now())
            xirr_cf_amounts.append(portfolio_total)

    return {
        "rate": compute_xirr(xirr_cf_dates, xirr_cf_amounts),
        "cf_dates": xirr_cf_dates, "cf_amounts": xirr_cf_amounts,
        "cutoff_date": cutoff_date, "nav_at_start": nav_at_start,
        "first_full_nav_year": first_full_nav_year,
        "included": included, "excluded": excluded,
        "start_year": first_full_nav_year or (min(all_cf_dates).year if all_cf_dates else None),
    }

@app.callback(
    [
        Output("stock_market_macro", "figure"),
        Output("dividends_YtD_value", "children"),        
        Output("dividends_YtD_sub", "children"),
        Output("xirr_value", "children"),

    ],
    [
        Input(component_id="stock_details", component_property="value"),
        Input(component_id="month_slider", component_property="value"),
        Input("person_selector", "value"),
    ],
)
def update_compare(stock_details, slider_date, person):

    start_date_str = months[slider_date[0]] + '-01'  # First date
    end_date_str = months[slider_date[1]] + '-01'  # Last date

    df_IB_degiro, cash_float, stock_avail = _load_stock_data(person)
    if not stock_avail:
        empty_fig = go.Figure()
        apply_dark_theme(empty_fig)
        empty_fig.add_annotation(text="No stock data available — run degiro_IB.py first",
            xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=16))
        return empty_fig, "N/A", "No stock data", "Annualised return (XIRR): N/A"

    _, df_spend_all = _load_datasets(person)
    df_snp = _df_snp_raw.copy()
    stock_threshold_percent = 0.02

    top20_symbols, df_top20 = load_prep_data_deepfinder(df_IB_degiro)

    df_spend_investment = df_spend_all[
        df_spend_all["Description"].str.lower().str.contains(INVESTMENT_DESC_FILTER, case=False, na=False)
    ].copy()

    df_spend_investment["day"] = 1
    df_spend_investment["Date"] = pd.to_datetime(df_spend_investment[["year", "month","day"]])
    df_snp["Date"] = pd.to_datetime(df_snp["Date"])

    df_spend_investment_sum = df_spend_investment.groupby(["Date"], as_index=False)[['Amount']].sum()  # ,'category_name'        
    df_spend_investment_sum = df_spend_investment_sum.sort_values(by='Date')
    df_spend_investment_sum['Amount'] = df_spend_investment_sum['Amount'] * -1
    df_spend_investment_sum["Amount_cum"] = df_spend_investment_sum['Amount'].cumsum()

    df_snp_sum = df_snp.groupby(["Date"], as_index=False)[['stock_chf_tot','stock_usd_tot']].sum()  # ,'category_name'        
    df_snp_sum = df_snp_sum.sort_values(by='Date')

    df_IB_degiro_sum = df_IB_degiro.groupby(["Date"], as_index=False)[['Dividends_tot',"total_chf",'total_chf_constant']].sum()  # ,'category_name'        
    df_IB_degiro_sum = pd.merge(df_IB_degiro_sum,df_spend_investment_sum, on = ["Date"],how='outer')
    df_IB_degiro_sum = df_IB_degiro_sum.sort_values(by='Date')

    df_IB_degiro_sum[["Amount_cum", "Dividends_tot", "total_chf",'total_chf_constant']] = df_IB_degiro_sum[["Amount_cum", "Dividends_tot", "total_chf",'total_chf_constant']].ffill()
    if df_IB_degiro_sum["Amount_cum"].isna().all():  # no deposits in the bank data (e.g. no bank files yet)
        df_IB_degiro_sum["Amount_cum"] = 0.0
    current_year = pd.Timestamp.now().year
    df_current_year = df_IB_degiro_sum[df_IB_degiro_sum['Date'].dt.year == current_year].copy()

    ytd_deltas = {}
    for col in ["Dividends_tot"]:
        first_value = df_current_year[col].iloc[0] 
        last_value = df_current_year[col].iloc[-1]  
        ytd_deltas[f'{col}_delta_YTD'] = int(round(last_value - first_value,0))
        ytd_deltas[f'{col}_delta_YTD'] = (f"{ytd_deltas[f'{col}_delta_YTD']:,}") + " CHF"
    
    for col in ["Amount_cum", "total_chf"]:
        first_value = df_current_year[col].iloc[0] 
        last_value = df_current_year[col].iloc[-1]  
        ytd_deltas[f'{col}_delta_YTD'] = int(round(last_value - first_value,0))
    market_gain_ytd = ytd_deltas["total_chf_delta_YTD"] - ytd_deltas["Amount_cum_delta_YTD"]
    ytd_deltas["equity_YtD"] = html.Span(
        f"Market gain YTD: {market_gain_ytd:+,.0f} CHF",
        title="Change in portfolio value this year minus new deposits this year",
        style={'color': '#00CC66' if market_gain_ytd > 0 else '#FF4444' if market_gain_ytd < 0 else 'white'},
    )
    
    df_IB_degiro_sum["stocks_chf"] = df_IB_degiro_sum["total_chf"]  # stocks only, for the currency loss line
    df_IB_degiro_sum["total_chf"] = df_IB_degiro_sum["total_chf"] + _cash_by_date(person, df_IB_degiro_sum["Date"])

    # XIRR: same calculation and start date as the Investment tab
    x = _portfolio_xirr(person)
    since = f", since {x['start_year']}" if x["start_year"] else ""
    if x["excluded"]:
        since += f", excl. {', '.join(x['excluded'])}: no deposit data"
    xirr_str = (f"Annualised return (XIRR{since}): {x['rate'] * 100:.1f}%"
                if not np.isnan(x["rate"]) else "Annualised return (XIRR): N/A")

    if stock_details == "highlevel":
        df_IB_degiro_sum = df_IB_degiro_sum[(df_IB_degiro_sum["Date"]>= start_date_str) & (df_IB_degiro_sum["Date"]<= end_date_str)]
        df_snp_sum = df_snp_sum[(df_snp_sum["Date"]>= start_date_str) & (df_snp_sum["Date"]<= end_date_str)]
        df_IB_degiro_sum = pd.merge(df_IB_degiro_sum, df_snp_sum, on =["Date"],how = "left")
        df_IB_degiro_sum["stock_chf_tot"] = df_IB_degiro_sum["stock_chf_tot"].ffill()
        df_IB_degiro_sum["stock_usd_tot"] = df_IB_degiro_sum["stock_usd_tot"].ffill()
        graph_degiro_IB = go.Figure()
        graph_degiro_IB.add_trace(
            go.Scatter(
                x=df_IB_degiro_sum["Date"],
                y=df_IB_degiro_sum["total_chf"],
                name="Degiro_IB_CHF",
                yaxis='y1',
            )
        )
        graph_degiro_IB.add_trace(
            go.Scatter(
                x=df_IB_degiro_sum["Date"],
                # stocks at the first FX rate minus stocks at today's FX; cash is not a currency effect
                y=df_IB_degiro_sum["total_chf_constant"] - df_IB_degiro_sum["stocks_chf"],
                name="Currency loss",
                yaxis='y1',
            )
        )
        graph_degiro_IB.add_trace(
            go.Scatter(
                x=df_IB_degiro_sum["Date"],
                y=df_IB_degiro_sum["Amount_cum"],
                name="invested",
                yaxis='y1',
            )
        )
        
        graph_degiro_IB.add_trace(
            go.Scatter(
                x=df_IB_degiro_sum["Date"],
                y=df_IB_degiro_sum["Dividends_tot"],
                name="Dividends CHF",
                yaxis='y2',
            )
        )

        tickmarks = 5
        fx_loss = df_IB_degiro_sum["total_chf_constant"] - df_IB_degiro_sum["stocks_chf"]
        y1_max = math.ceil(max(df_IB_degiro_sum["total_chf"].max(), df_IB_degiro_sum["Amount_cum"].max(), fx_loss.max()) / 20000) * 20000
        y1_min = math.floor(min(df_IB_degiro_sum["total_chf"].min(), df_IB_degiro_sum["Amount_cum"].min(), fx_loss.min(), 0) / 20000) * 20000
        y1_step = math.ceil((y1_max - y1_min) / tickmarks / 20000) * 20000
        y1_max = y1_min + y1_step * tickmarks
        y1_tickvals = [y1_min + y1_step * i for i in range(tickmarks + 1)]
        y2_max = math.ceil(df_IB_degiro_sum["Dividends_tot"].max() / 10000) * 10000
        y2_min = math.floor(df_IB_degiro_sum["Dividends_tot"].min() / 10000) * 10000
        y2_step = math.ceil((y2_max - y2_min) / tickmarks / 1000) * 1000 if y2_max != y2_min else 1000
        y2_max = y2_min + y2_step * tickmarks
        y2_tickvals = [y2_min + y2_step * i for i in range(tickmarks + 1)]
        apply_dark_theme(graph_degiro_IB,
            hovermode="x unified",
            yaxis2=dict(overlaying='y', side='right', range=[y2_min, y2_max], tickvals=y2_tickvals, title="Dividends"),
            yaxis=dict(range=[y1_min, y1_max], tickvals=y1_tickvals, title="Invested in stocks and Bonds CHF"),
        )
    elif stock_details == "details_dividends":

        df_IB_degiro_sum = df_IB_degiro.groupby(["Date", "Symbol"], as_index=False)[['Dividends_tot',"total_chf"]].sum()  # ,'category_name'        
        df_IB_degiro_sum = df_IB_degiro_sum.sort_values(by=["Symbol", 'Date'])
        df_IB_degiro_sum["Year"] = df_IB_degiro_sum["Date"].dt.year
        df_IB_degiro_sum["Month"] = df_IB_degiro_sum["Date"].dt.month
        df_IB_degiro_sum["Day"] = 1

        df_IB_degiro_sum = df_IB_degiro_sum[df_IB_degiro_sum != 0]

        df_monthly_avg = df_IB_degiro_sum.groupby(["Symbol", "Year","Month","Day"], as_index=False)[["Dividends_tot"]].mean().round(0)  # ,'category_name'
        df_monthly_avg['Date'] = pd.to_datetime(df_monthly_avg[['Year', 'Month', "Day"]])
        df_monthly_avg.dropna(inplace = True)

        df_monthly_avg = df_monthly_avg.sort_values(by="Dividends_tot", ascending=False)
        
        df_monthly_avg = df_monthly_avg[(df_monthly_avg["Date"]>= start_date_str) & (df_monthly_avg["Date"]<= end_date_str)]
        symbols = df_monthly_avg["Symbol"].unique()  # Get unique countries
        total_sum = df_monthly_avg[df_monthly_avg["Date"] == df_monthly_avg["Date"].max()]["Dividends_tot"].sum()

        graph_degiro_IB = go.Figure()
        for symbol in symbols:
            df_IB_degiro_symbol = df_monthly_avg[df_monthly_avg["Symbol"]== symbol].copy()
            symbol_sum = df_IB_degiro_symbol[df_IB_degiro_symbol["Date"] == df_IB_degiro_symbol["Date"].max()]["Dividends_tot"].sum()
            show_in_legend = bool(symbol_sum >= stock_threshold_percent * total_sum)

            graph_degiro_IB.add_trace(
                go.Bar(
                    x=df_IB_degiro_symbol["Date"],
                    y=df_IB_degiro_symbol["Dividends_tot"],
                    name=symbol,
                    showlegend=show_in_legend,
                )
            )
        apply_dark_theme(graph_degiro_IB, hovermode="x unified", barmode='stack')
    elif stock_details == "deepfinder_inception":
        today = datetime.today()
        start_of_year = datetime(today.year, 1, 1)

        growth_data = []
        for symbol in top20_symbols:
            df_symbol = df_top20[df_top20["Symbol"] == symbol].sort_values("Date")
            inception_growth = compute_growth(df_symbol, df_symbol["Date"].min())
            ytd_growth = compute_growth(df_symbol, start_of_year)
            growth_data.append({
                "Symbol": symbol,
                "Inception Growth %": inception_growth,
                "YTD Growth %": ytd_growth
            })

        df_growth = pd.DataFrame(growth_data).set_index("Symbol").sort_values("Inception Growth %", ascending=False)
        df_growth = df_growth.sort_values("Inception Growth %", ascending=False)
        bar_colors = ["seagreen" if val >= 0 else "crimson" for val in df_growth["Inception Growth %"]]

        # Inception growth chart
        graph_degiro_IB = go.Figure()
        graph_degiro_IB.add_trace(go.Bar(
            x=df_growth.index,
            y=df_growth["Inception Growth %"],
            name="Since Inception Growth (%)",
            marker_color=bar_colors
        ))
        graph_degiro_IB.update_layout(
            title="Top 20 Stocks by Value - Growth Since Inception",
            xaxis_title="Symbol",
            yaxis_title="Growth (%)",
            template="plotly_white"
        )
    elif stock_details =="deepfinder_ytd":
        today = datetime.today()
        start_of_year = datetime(today.year, 1, 1)
        
        growth_data = []
        for symbol in top20_symbols:
            df_symbol = df_top20[df_top20["Symbol"] == symbol].sort_values("Date")
            inception_growth = compute_growth(df_symbol, df_symbol["Date"].min())
            ytd_growth = compute_growth(df_symbol, start_of_year)
            growth_data.append({
                "Symbol": symbol,
                "Inception Growth %": inception_growth,
                "YTD Growth %": ytd_growth
            })

        df_growth = pd.DataFrame(growth_data).set_index("Symbol").sort_values("Inception Growth %", ascending=False)

        df_growth = df_growth.sort_values("YTD Growth %", ascending=False)
        bar_colors = ["seagreen" if val >= 0 else "crimson" for val in df_growth["YTD Growth %"]]

        # YTD growth chart
        df_growth_ytd_sorted = df_growth.sort_values("YTD Growth %", ascending=False)
        graph_degiro_IB = go.Figure()
        graph_degiro_IB.add_trace(go.Bar(
            x=df_growth_ytd_sorted.index,
            y=df_growth_ytd_sorted["YTD Growth %"],
            name="YTD Growth (%)",
            marker_color=bar_colors
        ))
        graph_degiro_IB.update_layout(
            title="Top 20 Stocks by Value - YTD Growth",
            xaxis_title="Symbol",
            yaxis_title="Growth (%)",
            template="plotly_white"
        )

    else:
        
        df_IB_degiro_sum = df_IB_degiro.groupby(["Date", "Symbol"], as_index=False)[['Dividends_tot',"total_chf"]].sum()  # ,'category_name'        
        df_IB_degiro_sum = df_IB_degiro_sum.sort_values(by=["Symbol", 'Date'])
        df_IB_degiro_sum["Year"] = df_IB_degiro_sum["Date"].dt.year
        df_IB_degiro_sum["Month"] = df_IB_degiro_sum["Date"].dt.month
        df_IB_degiro_sum["Day"] = 1

        df_IB_degiro_sum = df_IB_degiro_sum[df_IB_degiro_sum != 0]

        df_monthly_avg = df_IB_degiro_sum.groupby(["Symbol", "Year","Month","Day"], as_index=False)[["total_chf"]].mean().round(0)  # ,'category_name'
        df_monthly_avg['Date'] = pd.to_datetime(df_monthly_avg[['Year', 'Month', "Day"]])
        df_monthly_avg.dropna(inplace = True)

        df_monthly_avg = df_monthly_avg.sort_values(by="total_chf", ascending=False)

        df_monthly_avg = df_monthly_avg[(df_monthly_avg["Date"]>= start_date_str) & (df_monthly_avg["Date"]<= end_date_str)]
        symbols = df_monthly_avg["Symbol"].unique()  # Get unique countries
        total_sum = df_monthly_avg[df_monthly_avg["Date"] == df_monthly_avg["Date"].max()]["total_chf"].sum()

        graph_degiro_IB = go.Figure()
        for symbol in symbols:
            df_IB_degiro_symbol = df_monthly_avg[df_monthly_avg["Symbol"]== symbol].copy()
            symbol_sum = df_IB_degiro_symbol[df_IB_degiro_symbol["Date"] == df_IB_degiro_symbol["Date"].max()]["total_chf"].sum()
            show_in_legend = bool(symbol_sum >= stock_threshold_percent * total_sum)

            graph_degiro_IB.add_trace(
                go.Bar(
                    x=df_IB_degiro_symbol["Date"],
                    y=df_IB_degiro_symbol["total_chf"],
                    name=symbol,
                    showlegend=show_in_legend,

                )
            )

    apply_dark_theme(graph_degiro_IB, hovermode="x unified", barmode='stack')

    return graph_degiro_IB, ytd_deltas["Dividends_tot_delta_YTD"], ytd_deltas["equity_YtD"], xirr_str


@app.callback(
    Output("yoy_graph", "figure"),
    [
        Input("yoy_category", "value"),
        Input("person_selector", "value"),
    ],
)
def update_yoy(category, person):
    df, _ = _load_datasets(person)
    if df.empty:
        return _no_bank_data_fig(person)
    df = df[df["category"] == category].copy()
    df = df.groupby(["year", "month"], as_index=False)[["Amount"]].sum()
    df["Amount"] = df["Amount"] * -1

    fig = go.Figure()
    month_labels = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
    for year in sorted(df["year"].unique()):
        df_year = df[df["year"] == year].sort_values("month")
        fig.add_trace(go.Scatter(
            x=[month_labels[m - 1] for m in df_year["month"]],
            y=df_year["Amount"],
            name=str(year),
            mode="lines+markers",
        ))

    # #3 Add average across all years as dotted line
    df_avg = df.groupby("month", as_index=False)["Amount"].mean()
    fig.add_trace(go.Scatter(
        x=[month_labels[m - 1] for m in df_avg["month"]],
        y=df_avg["Amount"],
        name="Avg all years",
        mode="lines",
        line=dict(color="white", dash="dot", width=2),
    ))

    # Overall monthly average as a straight horizontal line
    overall_avg = df["Amount"].mean()
    fig.add_hline(y=overall_avg, line_dash="dash", line_color="yellow", line_width=1,
                  annotation_text=f"Avg: {overall_avg:,.0f} CHF/m",
                  annotation_font_color="yellow")

    apply_dark_theme(fig,
        hovermode="x unified",
        xaxis=dict(title="Month", categoryorder="array", categoryarray=month_labels),
        yaxis=dict(title=f"{category} spend (CHF)"),
    )
    return fig


@app.callback(
    [Output('kpi_total_gain', 'children'),
     Output('kpi_unrealised', 'children'),
     Output('kpi_realised', 'children'),
     Output('kpi_xirr_portfolio', 'children'),
     Output('kpi_twr_portfolio', 'children')],
    Input('investment_person_selector', 'value'),
)
def update_investment_kpis(person):
    # For Combined, compute per-person and sum
    persons_to_calc = _persons if person == "Combined" else [person]
    total_gain_sum, unrealised_sum, realised_sum = 0, 0, 0
    for p in persons_to_calc:
        df, cash_float, stock_avail = _load_stock_data(p)
        if not stock_avail:
            continue
        _, df_spend_all = _load_datasets(p)
        df_trades = _load_trade_points(p)

        df_invest = df_spend_all[
            df_spend_all["Description"].str.lower().str.contains(INVESTMENT_DESC_FILTER, case=False, na=False)
        ].copy()
        total_deposited = df_invest["Amount"].sum() * -1

        latest_date = df["Date"].max()
        df_latest = df[df["Date"] == latest_date].copy()
        df_latest["value"] = df_latest["Stock Quantity"].fillna(0) * df_latest["Close_CHF"].fillna(0)
        portfolio_value = df_latest["value"].sum()

        # total_gain uses stocks + cash (consistent with unrealised which is stock-only)
        total_gain = (portfolio_value + cash_float) - total_deposited
        total_gain_sum += total_gain

        # Unrealised per person
        unrealised = 0
        held_symbols = df_latest[df_latest["value"].abs() > 1]["Symbol"].unique()
        held_symbols = [s for s in held_symbols if " " not in s]
        stock_trades = df_trades
        for symbol in held_symbols:
            sym_trades = stock_trades[stock_trades["Symbol"] == symbol].copy()
            if sym_trades.empty:
                continue
            sym_trades = sym_trades.sort_values("Date")
            df_sym_price = df[df["Symbol"] == symbol].sort_values("Date").dropna(subset=["Close_CHF"])
            if df_sym_price.empty:
                continue
            total_buy_cost = 0
            total_buy_qty = 0
            for _, trade in sym_trades.iterrows():
                if trade["Quantity"] <= 0:
                    continue
                df_before = df_sym_price[df_sym_price["Date"] <= trade["Date"]]
                price = df_before.iloc[-1]["Close_CHF"] if not df_before.empty else df_sym_price.iloc[0]["Close_CHF"]
                total_buy_cost += price * trade["Quantity"]
                total_buy_qty += trade["Quantity"]
            if total_buy_qty == 0:
                continue
            avg_cost = total_buy_cost / total_buy_qty
            held_qty = df_latest[df_latest["Symbol"] == symbol]["Stock Quantity"].iloc[0]
            current_price = df_sym_price.iloc[-1]["Close_CHF"]
            unrealised += (current_price - avg_cost) * held_qty

        unrealised_sum += unrealised
        realised_sum += total_gain - unrealised


    def fmt(val):
        color = '#00CC66' if val >= 0 else '#FF4444'
        return html.Span(f"{val:,.0f} CHF", style={'color': color, 'fontSize': '18px', 'fontWeight': 'bold'})

    x = _portfolio_xirr(person)
    xirr_rate, xirr_cf_dates, xirr_cf_amounts = x["rate"], x["cf_dates"], x["cf_amounts"]
    cutoff_date, nav_at_start, first_full_nav_year = x["cutoff_date"], x["nav_at_start"], x["first_full_nav_year"]

    # VT benchmark XIRR with same cash flows (same period, same deposits)
    df_snp = _df_snp_raw.copy()
    if not df_snp.empty:
        vt_final = df_snp.sort_values("Date")["stock_chf_tot"].iloc[-1] * len(persons_to_calc)
        # Replace portfolio final value with VT final value
        cf_dates_vt = xirr_cf_dates[:-1] + [pd.Timestamp.now()]
        cf_amounts_vt = xirr_cf_amounts[:-1] + [vt_final]
        # If we started from cutoff, the initial "investment" should reflect
        # what VT was worth at that same date with the same prior deposits
        if cutoff_date is not None and not nav_at_start.empty:
            snp_at_start = df_snp[df_snp["Date"] >= cutoff_date].sort_values("Date")
            if not snp_at_start.empty:
                cf_amounts_vt[0] = -snp_at_start["stock_chf_tot"].iloc[0] * len(persons_to_calc)
        xirr_vt = compute_xirr(cf_dates_vt, cf_amounts_vt)
    else:
        xirr_vt = np.nan

    period_str = f" (from {first_full_nav_year})" if first_full_nav_year else ""
    vt_str = f" (VT: {xirr_vt * 100:.1f}%)" if not np.isnan(xirr_vt) else ""
    if not np.isnan(xirr_rate):
        color = '#00CC66' if xirr_rate >= xirr_vt else '#FF4444' if not np.isnan(xirr_vt) else ('#00CC66' if xirr_rate >= 0 else '#FF4444')
        xirr_str = html.Span(f"{xirr_rate * 100:.1f}% p.a.{vt_str}{period_str}", style={'color': color, 'fontSize': '16px', 'fontWeight': 'bold'})
    else:
        xirr_str = html.Span(f"N/A{vt_str}", style={'color': 'white', 'fontSize': '16px'})

    if not any(_load_stock_data(p)[2] for p in persons_to_calc):
        na = html.Span("N/A", style={'color': 'white', 'fontSize': '18px'})
        return na, na, na, na, na

    # TWR (compounded across full NAV years) — Portfolio vs VT
    df_nav = _load_nav(person)
    df_snp_twr = _df_snp_raw.copy()
    df_broker_deps_twr = _load_deposits(person)
    twr_str = html.Span("N/A", style={'color': 'white', 'fontSize': '18px'})

    if not df_nav.empty and not df_snp_twr.empty and "Close_CHF" in df_snp_twr.columns:
        df_nav["Year"] = df_nav["Date"].dt.year
        df_nav["Month"] = df_nav["Date"].dt.month

        # Find first full NAV year (starts in January)
        first_full_yr = None
        for yr in sorted(df_nav["Year"].unique()):
            if df_nav[df_nav["Year"] == yr]["Month"].min() == 1:
                first_full_yr = yr
                break

        if first_full_yr is not None:
            # Portfolio TWR: chain yearly NAV-based TWR from first full year
            port_twr_total = 1.0
            vt_twr_total = 1.0

            for yr in sorted(df_nav["Year"].unique()):
                if yr < first_full_yr:
                    continue
                nav_yr = df_nav[df_nav["Year"] == yr].sort_values("Date").reset_index(drop=True)
                if len(nav_yr) < 2 or nav_yr["NAV"].iloc[0] <= 0:
                    continue

                # Portfolio NAV TWR for this year
                dep_yr = df_broker_deps_twr[df_broker_deps_twr["Date"].dt.year == yr] if not df_broker_deps_twr.empty else pd.DataFrame()
                dep_map = {}
                if not dep_yr.empty:
                    for _, dr in dep_yr.iterrows():
                        d = dr["Date"]
                        dep_map[d] = dep_map.get(d, 0) + dr["total_invested_chf"]

                yr_twr = 1.0
                sub = nav_yr["NAV"].iloc[0]
                for i in range(1, len(nav_yr)):
                    d = nav_yr["Date"].iloc[i]
                    v = nav_yr["NAV"].iloc[i]
                    if d in dep_map and sub > 0:
                        pre = v - dep_map[d]
                        if pre > 0:
                            yr_twr *= (pre / sub)
                        sub = v
                        del dep_map[d]
                if sub > 0:
                    yr_twr *= (nav_yr["NAV"].iloc[-1] / sub)
                port_twr_total *= yr_twr

                # VT CHF return for this year
                df_snp_twr["Date"] = pd.to_datetime(df_snp_twr["Date"])
                vt_yr = df_snp_twr[df_snp_twr["Date"].dt.year == yr].dropna(subset=["Close_CHF"]).sort_values("Date")
                if len(vt_yr) >= 2 and vt_yr["Close_CHF"].iloc[0] > 0:
                    vt_yr_ret = vt_yr["Close_CHF"].iloc[-1] / vt_yr["Close_CHF"].iloc[0]
                    vt_twr_total *= vt_yr_ret

            # Annualise
            current_year = pd.Timestamp.now().year
            n_years = current_year - first_full_yr + (pd.Timestamp.now().timetuple().tm_yday / 365.25)
            if n_years > 0:
                port_ann = (port_twr_total ** (1 / n_years) - 1) * 100
                vt_ann = (vt_twr_total ** (1 / n_years) - 1) * 100
                port_cum = (port_twr_total - 1) * 100
                vt_cum = (vt_twr_total - 1) * 100
                color = '#00CC66' if port_ann >= vt_ann else '#FF4444'
                twr_str = html.Span(
                    f"{port_ann:.1f}% p.a. (VT: {vt_ann:.1f}%)",
                    style={'color': color, 'fontSize': '18px', 'fontWeight': 'bold'}
                )

    pnl_s = _pnl_summary(person)
    if pnl_s is not None:
        card_total, card_unreal, card_real = _pnl_cards(pnl_s, fmt)
    else:  # no P&L files yet (degiro_IB.py not re-run): previous estimate
        card_total, card_unreal, card_real = fmt(total_gain_sum), fmt(unrealised_sum), fmt(realised_sum)
    return card_total, card_unreal, card_real, xirr_str, twr_str


@app.callback(
    [Output('portfolio_detail_graph', 'figure'),
     Output('holdings_table', 'data'), Output('holdings_table', 'columns')],
    [Input('portfolio_view', 'value'), Input('investment_person_selector', 'value'),
     Input('contributors_date_range', 'start_date'), Input('contributors_date_range', 'end_date')],
)
def update_portfolio(view, person, contrib_start, contrib_end):
    df, cash_float, stock_avail = _load_stock_data(person)
    if not stock_avail:
        empty_fig = go.Figure()
        apply_dark_theme(empty_fig)
        empty_fig.add_annotation(text="No stock data available",
            xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=16))
        return empty_fig, [], []

    latest_date = df["Date"].max()
    df_latest = df[df["Date"] == latest_date].copy()
    df_latest["value"] = df_latest["Stock Quantity"].fillna(0) * df_latest["Close_CHF"].fillna(0)
    df_latest = df_latest[df_latest["value"].abs() > 1].copy()

    if view == "allocation":
        df_alloc = df_latest.groupby("Symbol", as_index=False)["value"].sum()
        df_alloc = df_alloc[df_alloc["value"] > 0].sort_values("value", ascending=False)
        df_alloc.loc[len(df_alloc)] = {"Symbol": "Cash", "value": cash_float}
        total_val = df_alloc["value"].sum()
        df_alloc["pct"] = df_alloc["value"] / total_val * 100
        # Slices under 2% are grouped (their names are listed on hover); labels sit outside
        # the slices with leader lines, so no legend is needed.
        other_label = "Other (<2%)"
        df_alloc["detail"] = ""
        df_small = df_alloc[(df_alloc["pct"] < 2) & (df_alloc["Symbol"] != "Cash")]
        df_alloc = df_alloc[(df_alloc["pct"] >= 2) | (df_alloc["Symbol"] == "Cash")].copy()
        if not df_small.empty:
            names = ", ".join(df_small["Symbol"].astype(str))
            detail = "<br>".join(names[i:i + 60] for i in range(0, len(names), 60))
            df_alloc.loc[len(df_alloc)] = {"Symbol": other_label, "value": df_small["value"].sum(),
                                           "pct": df_small["pct"].sum(), "detail": f"<br>{len(df_small)} positions: {detail}"}
        # Cash and Other last
        sort_order = {"Cash": 1, other_label: 2}
        df_alloc["_sort"] = df_alloc["Symbol"].map(sort_order).fillna(0)
        df_alloc = df_alloc.sort_values(["_sort", "value"], ascending=[True, False]).drop(columns="_sort")
        fig = go.Figure(go.Pie(
            labels=df_alloc["Symbol"], values=df_alloc["value"], customdata=df_alloc["detail"],
            textinfo="label+percent", textposition="outside", texttemplate="%{label} %{percent:.1%}",
            hole=0.45, textfont=dict(size=11, color="white"), automargin=True,
            marker=dict(line=dict(color="#1a1a1a", width=1)),
            sort=False, direction="clockwise", rotation=90,
            hovertemplate="%{label}<br>Value: %{value:,.0f} CHF<br>Share: %{percent:.1%}%{customdata}<extra></extra>",
        ))
        apply_dark_theme(fig)
        _note = _portfolio_as_of_note(df.attrs.get("last_dates", {}))
        fig.update_layout(title="Current Portfolio Allocation" + (f"<br><sup>{_note}</sup>" if _note else ""),
                          showlegend=False, margin=dict(t=60, b=30, l=30, r=30))

    elif view == "per_stock_xirr":
        _, df_spend_all = _load_datasets(person)
        df_invest = df_spend_all[
            df_spend_all["Description"].str.lower().str.contains(INVESTMENT_DESC_FILTER, case=False, na=False)
        ].copy()
        df_invest["day"] = 1
        df_invest["Date"] = pd.to_datetime(df_invest[["year", "month", "day"]])
        total_invested = df_invest["Amount"].sum() * -1
        total_portfolio = df_latest["value"].sum() + cash_float

        # Per-stock growth since first appearance
        growth_data = []
        for symbol in df_latest["Symbol"].unique():
            df_sym = df[df["Symbol"] == symbol].sort_values("Date")
            df_sym = df_sym.dropna(subset=["Close_CHF"])
            if len(df_sym) < 2:
                continue
            first_price = df_sym.iloc[0]["Close_CHF"]
            last_price = df_sym.iloc[-1]["Close_CHF"]
            if first_price == 0:
                continue
            growth = (last_price - first_price) / first_price * 100
            current_val = df_latest[df_latest["Symbol"] == symbol]["value"].sum()
            growth_data.append({"Symbol": symbol, "Growth %": round(growth, 1), "Value CHF": round(current_val, 0)})

        df_growth = pd.DataFrame(growth_data).sort_values("Growth %", ascending=False)
        colors = ["seagreen" if v >= 0 else "crimson" for v in df_growth["Growth %"]]
        fig = go.Figure(go.Bar(x=df_growth["Symbol"], y=df_growth["Growth %"], marker_color=colors))
        apply_dark_theme(fig, xaxis=dict(title="Symbol"), yaxis=dict(title="Growth (%)"))
        fig.update_layout(title="Per-Stock Growth Since First Purchase")

    elif view == "monthly_returns":
        df_monthly = df.groupby("Date", as_index=False)[["total_chf"]].sum()
        df_monthly = df_monthly.sort_values("Date")
        df_monthly["return_pct"] = df_monthly["total_chf"].pct_change() * 100
        df_monthly = df_monthly.dropna()
        # Resample to monthly
        df_monthly = df_monthly.set_index("Date").resample("ME").last().reset_index()
        df_monthly = df_monthly.dropna(subset=["return_pct"])
        colors = ["seagreen" if v >= 0 else "crimson" for v in df_monthly["return_pct"]]
        fig = go.Figure(go.Bar(x=df_monthly["Date"], y=df_monthly["return_pct"], marker_color=colors))
        apply_dark_theme(fig, hovermode="x unified",
            xaxis=dict(title="Date"), yaxis=dict(title="Monthly Return (%)"))
        fig.update_layout(title="Monthly Portfolio Returns (%)")

    elif view == "rolling_xirr":
        _, df_spend_all = _load_datasets(person)
        df_invest = df_spend_all[
            df_spend_all["Description"].str.lower().str.contains(INVESTMENT_DESC_FILTER, case=False, na=False)
        ].copy()

        # Use broker deposit dates if available, fallback to spent_all with real day
        df_broker_deps = _load_deposits(person)
        if not df_broker_deps.empty:
            df_invest_sum = df_broker_deps.rename(columns={"total_invested_chf": "Amount"}).copy()
            df_invest_sum["Amount"] = df_invest_sum["Amount"] * -1  # outflows for XIRR
        else:
            df_invest["Date"] = pd.to_datetime(df_invest[["year", "month", "day"]])
            df_invest_sum = df_invest.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")

        # Use NAV from IB AssetClass if available, otherwise stocks + cash
        df_nav = _load_nav(person)
        if not df_nav.empty:
            df_monthly_val = df_nav[["Date", "NAV"]].set_index("Date").resample("ME").last().reset_index().dropna()
            df_monthly_val = df_monthly_val.rename(columns={"NAV": "total_chf"})
        else:
            df_portfolio = df.groupby("Date", as_index=False)[["total_chf"]].sum().sort_values("Date")
            df_monthly_val = df_portfolio.set_index("Date").resample("ME").last().reset_index().dropna()
            if not df_monthly_val.empty:
                df_monthly_val.loc[df_monthly_val.index[-1], "total_chf"] += cash_float

        # Apply date range filter from contributor period selector
        rolling_start = pd.to_datetime(contrib_start) if contrib_start else None
        rolling_end = pd.to_datetime(contrib_end) if contrib_end else None
        if rolling_start:
            df_invest_sum = df_invest_sum[df_invest_sum["Date"] >= rolling_start]
            df_monthly_val = df_monthly_val[df_monthly_val["Date"] >= rolling_start]

        if rolling_end:
            df_monthly_val = df_monthly_val[df_monthly_val["Date"] <= rolling_end]

        # VT benchmark values
        df_snp = _df_snp_raw.copy()
        df_snp_monthly = df_snp.set_index("Date").resample("ME").last().reset_index().dropna(subset=["stock_chf_tot"])

        xirr_dates, xirr_vals, xirr_vt_vals = [], [], []
        for _, row in df_monthly_val.iterrows():
            eval_date = row["Date"]
            cf_before = df_invest_sum[df_invest_sum["Date"] <= eval_date]
            if len(cf_before) < 2:
                continue
            cf_d = cf_before["Date"].tolist() + [eval_date]
            cf_a = cf_before["Amount"].tolist() + [row["total_chf"]]
            rate = compute_xirr(cf_d, cf_a)
            xirr_dates.append(eval_date)
            xirr_vals.append(rate * 100 if not np.isnan(rate) else np.nan)
            # VT XIRR at same date
            vt_row = df_snp_monthly[df_snp_monthly["Date"] <= eval_date]
            if not vt_row.empty:
                cf_d_vt = cf_before["Date"].tolist() + [eval_date]
                cf_a_vt = cf_before["Amount"].tolist() + [vt_row["stock_chf_tot"].iloc[-1]]
                rate_vt = compute_xirr(cf_d_vt, cf_a_vt)
                xirr_vt_vals.append(rate_vt * 100 if not np.isnan(rate_vt) else np.nan)
            else:
                xirr_vt_vals.append(np.nan)

        # Skip first 4 months — too little data for meaningful XIRR
        if len(xirr_dates) > 4:
            xirr_dates = xirr_dates[4:]
            xirr_vals = xirr_vals[4:]
            xirr_vt_vals = xirr_vt_vals[4:]

        fig = go.Figure()
        fig.add_trace(go.Scatter(x=xirr_dates, y=xirr_vals, name="Portfolio XIRR", mode="lines"))
        fig.add_trace(go.Scatter(x=xirr_dates, y=xirr_vt_vals, name="VT XIRR", mode="lines", line=dict(dash="dot")))
        fig.add_hline(y=0, line_dash="dash", line_color="gray", line_width=1)
        apply_dark_theme(fig, hovermode="x unified",
            xaxis=dict(title="Date"), yaxis=dict(title="XIRR (%)"))
        fig.update_layout(title="Rolling XIRR — Portfolio vs VT Benchmark")

    elif view == "xirr_contributors":
        # Show each stock's contribution to portfolio return over selected period
        if contrib_start:
            cutoff_start = pd.to_datetime(contrib_start)
        else:
            cutoff_start = df["Date"].max() - pd.Timedelta(days=90)
        if contrib_end:
            cutoff_end = pd.to_datetime(contrib_end)
        else:
            cutoff_end = df["Date"].max()
        label = f"{cutoff_start.strftime('%Y-%m-%d')} to {cutoff_end.strftime('%Y-%m-%d')}"
        
        # Get portfolio value at start and end of period per stock
        df_period = df[(df["Date"] >= cutoff_start) & (df["Date"] <= cutoff_end)].copy()
        if df_period.empty:
            fig = go.Figure()
            apply_dark_theme(fig)
            fig.add_annotation(text="Not enough data for contribution analysis",
                xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=16))
        else:
            # Position value per stock and day, summed across sources (persons / COMMON
            # share the same Symbol); rows without a price are skipped. Then take the
            # first and last available day per stock, ordered by date, not by row position.
            df_val = df_period[["Symbol", "Date"]].copy()
            df_val["value"] = df_period["Stock Quantity"].fillna(0) * df_period["Close_CHF"]
            df_val = df_val.dropna(subset=["value"])
            df_val = df_val.groupby(["Symbol", "Date"], as_index=False)["value"].sum().sort_values("Date")
            df_contrib = (df_val.groupby("Symbol")["value"].agg(["first", "last"])
                          .rename(columns={"first": "start_value", "last": "end_value"}).reset_index())
            total_start = df_contrib["start_value"].sum()
            if total_start > 0:
                df_contrib["contribution_pct"] = (df_contrib["end_value"] - df_contrib["start_value"]) / total_start * 100
            else:
                df_contrib["contribution_pct"] = 0
            
            # Filter to meaningful contributions and sort
            df_contrib = df_contrib[df_contrib["start_value"].abs() > 1].copy()
            df_contrib = df_contrib.sort_values("contribution_pct", ascending=False)
            
            colors = ["seagreen" if v >= 0 else "crimson" for v in df_contrib["contribution_pct"]]
            fig = go.Figure(go.Bar(
                x=df_contrib["Symbol"],
                y=df_contrib["contribution_pct"],
                marker_color=colors,
                text=df_contrib["contribution_pct"].apply(lambda x: f"{x:+.1f}%"),
                textposition="outside",
            ))
            apply_dark_theme(fig, xaxis=dict(title="Symbol"), yaxis=dict(title="Contribution to Return (%)"))
            fig.update_layout(title=f"XIRR Contributors — {label}")

    else:
        fig = go.Figure()
        apply_dark_theme(fig)

    # Holdings table
    df_holdings = df_latest.groupby("Symbol", as_index=False).agg(
        {"Stock Quantity": "last", "Close_CHF": "last", "value": "sum", "Dividends_tot": "last"}
    ).sort_values("value", ascending=False)
    df_holdings.columns = ["Symbol", "Quantity", "Price CHF", "Value CHF", "Dividends CHF"]
    df_holdings = df_holdings.round(1)
    total_val = df_holdings["Value CHF"].sum()
    df_holdings["Weight %"] = (df_holdings["Value CHF"] / total_val * 100).round(1)
    cols = [{"name": c, "id": c} for c in df_holdings.columns]

    return fig, df_holdings.to_dict("records"), cols


@app.callback(
    Output('portfolio_ib_degiro_graph', 'figure'),
    [Input('portfolio_stock_details', 'value'), Input('investment_person_selector', 'value')],
)
def update_portfolio_ib(stock_details, person):
    df, cash_float, stock_avail = _load_stock_data(person)
    if not stock_avail:
        empty_fig = go.Figure()
        apply_dark_theme(empty_fig)
        empty_fig.add_annotation(text="No stock data available",
            xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=16))
        return empty_fig

    _, df_spend_all = _load_datasets(person)
    df_snp = _df_snp_raw.copy()

    top20_symbols, df_top20 = load_prep_data_deepfinder(df)

    df_invest = df_spend_all[
        df_spend_all["Description"].str.lower().str.contains(INVESTMENT_DESC_FILTER, case=False, na=False)
    ].copy()
    df_invest["day"] = 1
    df_invest["Date"] = pd.to_datetime(df_invest[["year", "month", "day"]])
    df_snp["Date"] = pd.to_datetime(df_snp["Date"])

    df_invest_sum = df_invest.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
    df_invest_sum["Amount"] = df_invest_sum["Amount"] * -1
    df_invest_sum["Amount_cum"] = df_invest_sum["Amount"].cumsum()

    df_sum = df.groupby("Date", as_index=False)[["Dividends_tot", "total_chf", "total_chf_constant"]].sum()
    df_sum = pd.merge(df_sum, df_invest_sum, on="Date", how="outer").sort_values("Date")
    df_sum[["Amount_cum", "Dividends_tot", "total_chf", "total_chf_constant"]] = df_sum[["Amount_cum", "Dividends_tot", "total_chf", "total_chf_constant"]].ffill()
    df_sum["total_chf"] = df_sum["total_chf"] + _cash_by_date(person, df_sum["Date"])

    if stock_details == "highlevel":
        df_snp_sum = df_snp.groupby("Date", as_index=False)[["stock_chf_tot", "stock_usd_tot"]].sum().sort_values("Date")
        df_merged = pd.merge(df_sum, df_snp_sum, on="Date", how="left")
        df_merged[["stock_chf_tot", "stock_usd_tot"]] = df_merged[["stock_chf_tot", "stock_usd_tot"]].ffill()
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df_merged["Date"], y=df_merged["total_chf"], name="Portfolio CHF"))
        fig.add_trace(go.Scatter(x=df_merged["Date"], y=df_merged["Amount_cum"], name="Invested"))
        fig.add_trace(go.Scatter(x=df_merged["Date"], y=df_merged["stock_chf_tot"], name="VT CHF"))
        fig.add_trace(go.Scatter(x=df_merged["Date"], y=df_merged["Dividends_tot"], name="Dividends", yaxis="y2"))

        tickmarks = 5
        y1_max = math.ceil(max(df_merged["total_chf"].max(), df_merged["stock_chf_tot"].max(), df_merged["Amount_cum"].max()) / 20000) * 20000
        y1_min = math.floor(min(df_merged["total_chf"].min(), df_merged["Amount_cum"].min(), 0) / 20000) * 20000
        y1_step = math.ceil((y1_max - y1_min) / tickmarks / 20000) * 20000
        y1_max = y1_min + y1_step * tickmarks
        y1_tickvals = [y1_min + y1_step * i for i in range(tickmarks + 1)]
        y2_max = math.ceil(df_merged["Dividends_tot"].max() / 10000) * 10000
        y2_min = math.floor(df_merged["Dividends_tot"].min() / 10000) * 10000
        y2_step = math.ceil((y2_max - y2_min) / tickmarks / 1000) * 1000 if y2_max != y2_min else 1000
        y2_max = y2_min + y2_step * tickmarks
        y2_tickvals = [y2_min + y2_step * i for i in range(tickmarks + 1)]
        apply_dark_theme(fig, hovermode="x unified",
            yaxis=dict(title="CHF", range=[y1_min, y1_max], tickvals=y1_tickvals),
            yaxis2=dict(overlaying="y", side="right", title="Dividends", range=[y2_min, y2_max], tickvals=y2_tickvals))
    elif stock_details in ["deepfinder_ytd", "deepfinder_inception"]:
        today = datetime.today()
        growth_data = []
        for symbol in top20_symbols:
            df_sym = df_top20[df_top20["Symbol"] == symbol].sort_values("Date")
            start = datetime(today.year, 1, 1) if stock_details == "deepfinder_ytd" else df_sym["Date"].min()
            g = compute_growth(df_sym, start)
            growth_data.append({"Symbol": symbol, "Growth %": g})
        df_g = pd.DataFrame(growth_data).dropna().sort_values("Growth %", ascending=False)
        colors = ["seagreen" if v >= 0 else "crimson" for v in df_g["Growth %"]]
        fig = go.Figure(go.Bar(x=df_g["Symbol"], y=df_g["Growth %"], marker_color=colors))
        title = "Top 20 - YTD Growth" if stock_details == "deepfinder_ytd" else "Top 20 - Growth Since Inception"
        apply_dark_theme(fig, xaxis=dict(title="Symbol"), yaxis=dict(title="Growth (%)"))
        fig.update_layout(title=title)
    else:
        col = "Dividends_tot" if stock_details == "details_dividends" else "total_chf"
        df_det = df.groupby(["Date", "Symbol"], as_index=False)[[col]].sum().sort_values(["Symbol", "Date"])
        df_det["Year"] = df_det["Date"].dt.year
        df_det["Month"] = df_det["Date"].dt.month
        df_det["Day"] = 1
        df_det = df_det[df_det[col] != 0]
        df_monthly = df_det.groupby(["Symbol", "Year", "Month", "Day"], as_index=False)[[col]].mean().round(0)
        df_monthly["Date"] = pd.to_datetime(df_monthly[["Year", "Month", "Day"]])
        df_monthly = df_monthly.dropna().sort_values(col, ascending=False)
        total = df_monthly[df_monthly["Date"] == df_monthly["Date"].max()][col].sum()
        fig = go.Figure()
        for sym in df_monthly["Symbol"].unique():
            d = df_monthly[df_monthly["Symbol"] == sym]
            sym_val = d[d["Date"] == d["Date"].max()][col].sum()
            fig.add_trace(go.Bar(x=d["Date"], y=d[col], name=sym, showlegend=bool(sym_val >= 0.02 * total)))
        apply_dark_theme(fig, hovermode="x unified", barmode="stack")

    return fig


@app.callback(
    Output('yearly_perf_table', 'data'),
    Input('investment_person_selector', 'value'),
)
def update_yearly_perf_table(person):
    """Compute yearly CHF performance for VT benchmark and portfolio.

    - VT CHF: Simple price return from Close_CHF (VT share price in CHF).
    - Portfolio incl. Cash: Modified Dietz on NAV (stocks + cash), adjusting
      for broker deposits only. Matches IB's TWR methodology.
    - Portfolio excl. Cash: TWR on total_chf (stock holdings only), adjusting
      for stock purchase/sale flows (which are cash→stock reallocations).
      This shows pure stock-picking return.
    """
    df_snp = _df_snp_raw.copy()
    df_portfolio, cash_float, stock_avail = _load_stock_data(person)

    # --- VT yearly performance: simple Close_CHF price return ---
    vt_yearly = {}
    if not df_snp.empty and "Close_CHF" in df_snp.columns:
        df_snp["Date"] = pd.to_datetime(df_snp["Date"])
        df_snp = df_snp.dropna(subset=["Close_CHF"]).sort_values("Date")
        df_snp["Year"] = df_snp["Date"].dt.year
        for year, grp in df_snp.groupby("Year"):
            grp = grp.sort_values("Date")
            first_price = grp["Close_CHF"].iloc[0]
            last_price = grp["Close_CHF"].iloc[-1]
            if first_price > 0:
                vt_yearly[year] = round((last_price - first_price) / first_price * 100, 1)

    port_yearly = {}
    port_excl_cash_yearly = {}
    if stock_avail:
        df_port = df_portfolio.groupby("Date", as_index=False)[["total_chf"]].sum().sort_values("Date")
        df_port["Year"] = df_port["Date"].dt.year

        # Load trade data for stock purchase/sale flows
        df_trades = _load_trade_points(person)
        df_broker_deps = _load_deposits(person)

        for year, grp in df_port.groupby("Year"):
            grp = grp.sort_values("Date").reset_index(drop=True)
            first_val = grp["total_chf"].iloc[0]
            last_val = grp["total_chf"].iloc[-1]

            # ============================================================
            # PORTFOLIO EXCL. CASH: TWR on stock value, adjusted for trades
            # ============================================================
            # total_chf = sum(qty * price) for all stocks.
            # When you buy stock, total_chf jumps by (qty * price) — that's
            # an inflow to the stock portfolio (from cash). We must adjust
            # for these trade flows to get pure market return.
            year_trades = df_trades[df_trades["Date"].dt.year == year].copy() if not df_trades.empty else pd.DataFrame()
            trade_flow_map = {}
            if not year_trades.empty:
                for _, trade in year_trades.iterrows():
                    d = trade["Date"]
                    sym_data = df_portfolio[(df_portfolio["Symbol"] == trade["Symbol"]) & (df_portfolio["Date"] == d)]
                    if not sym_data.empty:
                        price = sym_data["Close_CHF"].iloc[0]
                        val = price * trade["Quantity"]
                        trade_flow_map[d] = trade_flow_map.get(d, 0) + val

            twr = 1.0
            sub_start = first_val
            for i in range(1, len(grp)):
                d = grp["Date"].iloc[i]
                v = grp["total_chf"].iloc[i]
                if d in trade_flow_map and sub_start > 0:
                    flow = trade_flow_map[d]
                    pre_flow = v - flow
                    if pre_flow > 0:
                        twr *= (pre_flow / sub_start)
                    sub_start = v
            if sub_start > 0:
                twr *= (grp["total_chf"].iloc[-1] / sub_start)
            if first_val > 0:
                port_excl_cash_yearly[year] = round((twr - 1) * 100, 1)

            # ============================================================
            # PORTFOLIO INCL. CASH: TWR on IB NAV (if available) or fallback
            # ============================================================
            # If daily_nav.csv exists (from IB AssetClass files), use NAV
            # directly with TWR adjusted for broker deposits. This is exactly
            # what IB computes. Otherwise, fall back to excl. cash value.
            df_nav = _load_nav(person)
            df_broker_deps = _load_deposits(person)
            nav_year = df_nav[df_nav["Date"].dt.year == int(year)].sort_values("Date").reset_index(drop=True) if not df_nav.empty else pd.DataFrame()

            if not nav_year.empty and len(nav_year) >= 2 and nav_year["NAV"].iloc[0] > 0:
                # TWR on NAV with broker deposits as external flows
                dep_year = df_broker_deps[df_broker_deps["Date"].dt.year == int(year)] if not df_broker_deps.empty else pd.DataFrame()
                dep_flow_map = {}
                if not dep_year.empty:
                    for _, dep_row in dep_year.iterrows():
                        d = dep_row["Date"]
                        dep_flow_map[d] = dep_flow_map.get(d, 0) + dep_row["total_invested_chf"]

                nav_twr = 1.0
                nav_sub_start = nav_year["NAV"].iloc[0]
                for i in range(1, len(nav_year)):
                    d = nav_year["Date"].iloc[i]
                    v = nav_year["NAV"].iloc[i]
                    if d in dep_flow_map and nav_sub_start > 0:
                        deposit = dep_flow_map[d]
                        pre_deposit = v - deposit
                        if pre_deposit > 0:
                            nav_twr *= (pre_deposit / nav_sub_start)
                        nav_sub_start = v
                        del dep_flow_map[d]
                if nav_sub_start > 0:
                    nav_twr *= (nav_year["NAV"].iloc[-1] / nav_sub_start)
                port_yearly[year] = round((nav_twr - 1) * 100, 1)
            else:
                # No NAV data: fall back to excl. cash value
                if year in port_excl_cash_yearly:
                    port_yearly[year] = port_excl_cash_yearly[year]

    # Merge years — only show years with full IB AssetClass coverage
    # A "full year" means NAV data starts in January of that year.
    # This excludes years where the IB account was opened mid-year
    # (e.g. Degiro→IB migration) which produce unreliable TWR.
    df_nav_check = _load_nav(person)
    first_full_nav_year = None
    if not df_nav_check.empty:
        df_nav_check["Year"] = df_nav_check["Date"].dt.year
        df_nav_check["Month"] = df_nav_check["Date"].dt.month
        for yr in sorted(df_nav_check["Year"].unique()):
            yr_data = df_nav_check[df_nav_check["Year"] == yr]
            if yr_data["Month"].min() == 1:
                first_full_nav_year = yr
                break
    if first_full_nav_year is None:
        # No full-year NAV data — fall back to year after first deposit
        df_broker_deps_all = _load_deposits(person)
        if not df_broker_deps_all.empty:
            first_full_nav_year = df_broker_deps_all["Date"].min().year + 1
        else:
            first_full_nav_year = min(
                list(vt_yearly.keys()) + list(port_yearly.keys()) + list(port_excl_cash_yearly.keys()),
                default=2020
            )

    all_years = sorted(set(
        list(vt_yearly.keys()) + list(port_yearly.keys()) + list(port_excl_cash_yearly.keys())
    ), reverse=True)
    rows = []
    for year in all_years:
        if year < first_full_nav_year:
            continue
        rows.append({
            "Year": int(year),
            "VT CHF Perf (%)": vt_yearly.get(year, None),
            "Portfolio CHF Perf (%)": port_yearly.get(year, None),
            "Portfolio excl. Cash (%)": port_excl_cash_yearly.get(year, None),
        })

    return rows


@app.callback(
    Output('stock_price_graph', 'figure'),
    [Input('stock_selector', 'value'), Input('investment_person_selector', 'value')],
)
def update_stock_price(symbol, person):
    df_ib, cash_float, stock_avail = _load_stock_data(person)
    if not symbol or not stock_avail:
        empty_fig = go.Figure()
        apply_dark_theme(empty_fig)
        if not stock_avail:
            empty_fig.add_annotation(text="No stock data available",
                xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(color="white", size=16))
        return empty_fig

    df_price = df_ib[df_ib["Symbol"] == symbol].copy()
    df_price = df_price.sort_values("Date").dropna(subset=["Close_CHF"])
    if df_price.empty:
        # Underlying only traded through options: use the display-only price series
        df_und = _load_option_underlying_prices(person)
        df_price = df_und[df_und["Symbol"] == symbol].sort_values("Date").dropna(subset=["Close_CHF"])

    def _price_on(date):
        """Close on or before `date`, else the closest available close."""
        before = df_price[df_price["Date"] <= date]
        if not before.empty:
            return before.iloc[-1]["Close_CHF"]
        if df_price.empty:
            return None
        return df_price.iloc[(df_price["Date"] - date).abs().argsort()[:1]]["Close_CHF"].values[0]

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df_price["Date"], y=df_price["Close_CHF"],
        name=f"{symbol} Price (CHF)", mode="lines",
    ))

    df_all_trades = _load_trade_points(person)
    df_all_trades = df_all_trades[df_all_trades["Symbol"] == symbol].copy()
    if not df_all_trades.empty:
        df_all_trades = df_all_trades.sort_values("Date")

        trade_values = []
        for _, trade in df_all_trades.iterrows():
            df_before = df_price[df_price["Date"] <= trade["Date"]]
            if not df_before.empty:
                price_at_trade = df_before.iloc[-1]["Close_CHF"]
            else:
                closest = df_price.iloc[(df_price["Date"] - trade["Date"]).abs().argsort()[:1]]
                price_at_trade = closest["Close_CHF"].values[0] if not closest.empty else None
            if price_at_trade is not None:
                trade_values.append(price_at_trade * abs(trade["Quantity"]))
            else:
                trade_values.append(None)
        df_all_trades["Value_CHF"] = trade_values
        df_all_trades = df_all_trades.dropna(subset=["Value_CHF"])

        df_buys = df_all_trades[df_all_trades["Quantity"] > 0]
        df_sells = df_all_trades[df_all_trades["Quantity"] < 0]

        if not df_buys.empty:
            fig.add_trace(go.Bar(
                x=df_buys["Date"], y=df_buys["Value_CHF"],
                name="Buy (CHF)", yaxis="y2",
                marker=dict(color="rgba(0, 255, 0, 0.4)"),
                width=5 * 24 * 60 * 60 * 1000,
                hovertemplate="%{x}<br>Buy: %{y:,.0f} CHF<extra></extra>",
            ))
        if not df_sells.empty:
            fig.add_trace(go.Bar(
                x=df_sells["Date"], y=df_sells["Value_CHF"],
                name="Sell (CHF)", yaxis="y2",
                marker=dict(color="rgba(255, 68, 68, 0.4)"),
                width=5 * 24 * 60 * 60 * 1000,
                hovertemplate="%{x}<br>Sell: %{y:,.0f} CHF<extra></extra>",
            ))

    # Option trades on this underlying, shown as the stock-equivalent trade in CHF:
    # shares controlled (trade quantity is already contracts x 100) x underlying close
    # on the trade date. Display only: not used in the average cost line or any KPI.
    df_opt = _load_trade_points(person)
    df_opt = df_opt[df_opt["Symbol"].astype(str).str.match(_OPTION_SYMBOL_RE)
                    & (df_opt["Symbol"].astype(str).str.split().str[0] == symbol)].copy()
    if not df_opt.empty and not df_price.empty:
        # Prices are split-adjusted but option quantities are not: scale each quantity by
        # the splits of the underlying that happened after the trade.
        df_und_all = _load_option_underlying_prices(person)
        splits = df_und_all[(df_und_all["Symbol"] == symbol) & (df_und_all["Stock Splits"].fillna(0) > 0)]
        def _split_factor(date):
            return float(splits.loc[splits["Date"] > date, "Stock Splits"].prod()) if not splits.empty else 1.0
        df_opt["shares_adj"] = [abs(q) * _split_factor(d) for d, q in zip(df_opt["Date"], df_opt["Quantity"])]
        df_opt["Value_CHF"] = [(_price_on(d) or np.nan) * s for d, s in zip(df_opt["Date"], df_opt["shares_adj"])]
        df_opt = df_opt.dropna(subset=["Value_CHF"]).sort_values("Date")
        df_opt["hover"] = [f"{s}<br>{abs(q) / 100:g} contract(s) = {abs(q):g} shares"
                           + (f" ({a:g} split-adjusted)" if a != abs(q) else "")
                           for s, q, a in zip(df_opt["Symbol"], df_opt["Quantity"], df_opt["shares_adj"])]
        for side, mask, color in [("buy", df_opt["Quantity"] > 0, "rgba(0, 200, 255, 0.5)"),
                                  ("sell", df_opt["Quantity"] < 0, "rgba(255, 165, 0, 0.5)")]:
            d = df_opt[mask]
            if d.empty:
                continue
            fig.add_trace(go.Bar(
                x=d["Date"], y=d["Value_CHF"], customdata=d["hover"],
                name=f"Option {side} (stock-equivalent CHF)", yaxis="y2",
                marker=dict(color=color, pattern=dict(shape="/")),
                width=5 * 24 * 60 * 60 * 1000,
                hovertemplate=f"%{{x}}<br>Option {side}: %{{y:,.0f}} CHF stock-equivalent<br>%{{customdata}}<extra></extra>",
            ))

    # Avg cost line from stock trades (split-adjusted quantities)
    sym_trades = _load_trade_points(person)
    sym_trades = sym_trades[sym_trades["Symbol"] == symbol]
    if not sym_trades.empty and not df_price.empty:
        total_cost, total_qty = 0, 0
        for _, t in sym_trades.sort_values("Date").iterrows():
            if t["Quantity"] <= 0:
                continue
            before = df_price[df_price["Date"] <= t["Date"]]
            p = before.iloc[-1]["Close_CHF"] if not before.empty else df_price.iloc[0]["Close_CHF"]
            total_cost += p * t["Quantity"]
            total_qty += t["Quantity"]
        if total_qty > 0:
            avg_cost = total_cost / total_qty
            fig.add_hline(y=avg_cost, line_dash="dash", line_color="yellow", line_width=1,
                          annotation_text=f"Avg cost: {avg_cost:,.1f}",
                          annotation_font_color="yellow", annotation_position="top left")

    apply_dark_theme(fig, hovermode="x unified",
        xaxis=dict(title="Date"),
        yaxis=dict(title="Price (CHF)"),
        yaxis2=dict(overlaying="y", side="right", title="Trade Value (CHF)", showgrid=False))
    fig.update_layout(title=f"{symbol} — Price History & Buy Points")
    return fig


@app.callback(
    [Output('bvr-graph', 'figure'),
     Output('bvr-summary-text', 'children'),
     Output('bvr-invest-table', 'data'), Output('bvr-invest-table', 'columns'),
     Output('bvr-rent-table', 'data'), Output('bvr-rent-table', 'columns')],
    [Input('bvr-purchase-price', 'value'), Input('bvr-own-funds', 'value'),
     Input('bvr-interest-rate', 'value'), Input('bvr-duration', 'value'),
     Input('bvr-notary-fees', 'value'), Input('bvr-growth', 'value'),
     Input('bvr-rent', 'value'), Input('bvr-rent-inflation', 'value'),
     Input('bvr-stock-return', 'value'), Input('bvr-maintenance', 'value'),
     Input('bvr-nebenkosten', 'value'), Input('bvr-sim-years', 'value')],
)
def update_bvr(purchase_price, own_funds_pc, interest_pc, duration, notary_pc,
               growth_pc, rent, rent_infl_pc, stock_pc, maint_pc, nebenkosten, sim_years):
    if not all([purchase_price, own_funds_pc, interest_pc, duration, rent, sim_years]):
        return go.Figure(), "", [], [], [], []

    r = {
        'own_funds': own_funds_pc / 100, 'interest': interest_pc / 100,
        'insurance': 0.04 / 100, 'notary': (notary_pc / 100) * purchase_price,
        'maintenance': maint_pc / 100, 'growth': growth_pc / 100,
        'rent_infl': rent_infl_pc / 100, 'stock': stock_pc / 100,
    }
    mortgage_dur = min(duration, sim_years)

    summary = calculate_property_investment_summary(
        purchase_price, r['own_funds'], r['interest'], r['insurance'],
        r['maintenance'], nebenkosten, 0, mortgage_dur, r['growth'], r['notary'])

    rent_df = simulate_rent_vs_investment(rent, r['rent_infl'], summary.iloc[:sim_years], r['stock'])

    comp = pd.merge(summary, rent_df, on='Year')
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=comp['Year'], y=comp['Net Worth'], mode='lines+markers', name='Net Worth (Buying)'))
    fig.add_trace(go.Scatter(x=comp['Year'], y=comp['Net Remaining'], mode='lines+markers', name='Net Worth (Renting & Investing)'))
    fig.add_trace(go.Scatter(x=comp['Year'], y=comp['Total Invested cum'], mode='lines', name='Total Invested (Cum.)', line=dict(dash='dash')))
    apply_dark_theme(fig, hovermode='x unified',
        xaxis=dict(title='Year'), yaxis=dict(title='Value (CHF)'))

    final = comp.iloc[-1]
    delta = final['Net Remaining'] - final['Net Worth']
    winner = "Renting & Investing" if delta > 0 else "Buying"
    color = '#00CC66' if delta > 0 else '#FF4444'
    summary_text = html.Div([
        html.Span(f"After {sim_years} years: "),
        html.Span(f"Buying: {final['Net Worth']:,.0f} CHF | Renting: {final['Net Remaining']:,.0f} CHF | "),
        html.Span(f"{winner} wins by {abs(delta):,.0f} CHF", style={'color': color, 'fontWeight': 'bold'}),
    ])

    num_fmt = Format.Format(precision=0, group=',', scheme=Format.Scheme.fixed)
    inv_cols = ['Year', 'Net Worth', 'Asset Worth', 'Remaining Debt', 'Total Invested cum', 'Sunk Cost', 'Amortized', 'Own funds']
    inv_df = summary[inv_cols].iloc[:sim_years]
    inv_columns = [{'name': c, 'id': c, 'type': 'numeric', 'format': num_fmt} if c != 'Year' else {'name': c, 'id': c} for c in inv_df.columns]

    rent_cols = ['Year', 'Investment Value', 'Inflated Rent', 'Available to Invest', 'Total invested', 'Yearly sp500']
    r_df = rent_df[rent_cols]
    rent_columns = [{'name': c, 'id': c, 'type': 'numeric', 'format': num_fmt} if c != 'Year' else {'name': c, 'id': c} for c in r_df.columns]

    return fig, summary_text, inv_df.to_dict('records'), inv_columns, r_df.to_dict('records'), rent_columns


if __name__ == "__main__":
    app.run(debug=False)
