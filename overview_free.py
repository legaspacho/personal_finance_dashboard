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
INVESTMENT_DESC_FILTER = "degiro|interactive brockers"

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

    df_category.loc[:, "day"] = 1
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
    return fig

def kpi_color(current, comparison, higher_is_better=True):
    """Return green if improving, red if worsening, white if equal."""
    if higher_is_better:
        return '#00CC66' if current > comparison else '#FF4444' if current < comparison else 'white'
    return '#00CC66' if current < comparison else '#FF4444' if current > comparison else 'white'

list_columns=["year","month","category","fix_variable","Description","Amount"]
list_columns_type = [
    {"id": "year", "name": "year", "type": "numeric"},
    {"id": "month", "name": "month", "type": "numeric"},
    {"id": "category", "name": "category", "type": "text"},
    {"id": "fix_variable", "name": "fix_variable", "type": "text"},
    {"id": "Description", "name": "Description", "type": "text"},
    {"id": "Amount", "name": "Amount", "type": "numeric"},
]
categories_include = ["all","taxes","investment","holidays","housing","restaurant","insurance","transportation","sport","others","food","entertainment","clothes","health"]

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
            # First row with controls
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Select categories to include:", className="text-white"),
                                    dcc.Checklist(
                                        id="include_category",
                                        value=["all"],
                                        options=[{"label": i, "value": i} for i in categories_include],
                                        inline=True,
                                        className="text-white",
                                        inputStyle={"marginRight": "4px"},
                                        labelStyle={"color": "white", "marginRight": "8px"},
                                    ),
                                ]
                            ),
                            className="h-100",  # Make card take full height
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=3,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Select Aggregation method:", className="text-white"),
                                    dcc.RadioItems(
                                        id="spent_aggregation",
                                        value="all",
                                        labelStyle={'display': 'block', 'color': 'white'},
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
                        width=1,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Stock details:", className="text-white"),
                                    dcc.RadioItems(
                                        id="stock_details",
                                        value="highlevel",
                                        labelStyle={'display': 'block', 'color': 'white'},
                                        options=[
                                            {"label": "High level", "value": "highlevel"},
                                            {"label": "Details Dividends", "value": "details_dividends"},
                                            {"label": "Details Stocks", "value": "details_stocks"},
                                            {"label": "Deep Finder YTD", "value": 'deepfinder_ytd'},
                                            {"label": "Deep Finder inception", "value": 'deepfinder_inception'},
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
                                    html.Label("Aggregate per category?:", className="text-white"),
                                    dcc.RadioItems(
                                        id="aggregate_category",
                                        value="yes",
                                        labelStyle={'display': 'block', 'color': 'white'},
                                        options=[
                                            {"label": "yes", "value": "yes"},
                                            {"label": "no", "value": "no"},
                                        ],
                                        className="text-white",
                                    ),
                                ]
                            ),
                            className="h-100",  # Make card take full height
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=1,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Select Date from/to:", className="text-white"),
                                    dcc.RangeSlider(
                                        id='month_slider',
                                        min=start_month,
                                        max=max_value,
                                        value=[start_month, max_value],
                                        marks={
                                            i: {
                                                'label': month,
                                                'style': {
                                                    'color': 'white',
                                                    'transform': 'rotate(45deg)',
                                                    'whiteSpace': 'nowrap',
                                                    'marginLeft': '0px',
                                                    'position': 'absolute',
                                                    'left': f'{(i - 10) / (max_value - 10) * 100}%',
                                                    'transformOrigin': 'left bottom',
                                                }
                                            } for i, month in months.items() if i % 2 == 0
                                        },
                                        step=1,
                                        included=True,
                                    ),
                                ]
                            ),
                            className="h-100",  # Make card take full height
                            style={'fontSize': '12px', 'backgroundColor': '#333333'},
                        ),
                        width=5,
                    ),
                ],
                className="mb-4",  # Add margin-bottom to separate the row
            ),

            # KPI Row 1
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Income saved YTD (saving rate)", className="text-white"),
                                    html.Div(id='saved_ytd_value', className='card-text text-white'),  # Placeholder for value
                                    html.Div(id='saved_ytd_sub', className='card-subtext text-white'),  # Placeholder for sub
                                ]
                            ),
                            style={'backgroundColor': '#333333'},
                        ),
                        width=3,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Restaurant YTD", className="text-white"),
                                    html.Div(id='restaurant_YTD_value', className='card-text text-white'),  # Placeholder for value
                                    html.Div(id='restaurant_YTD_sub', className='card-subtext text-white'),  # Placeholder for sub
                                ]
                            ),
                            style={'backgroundColor': '#333333'},
                        ),
                        width=3,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Restaurant current month", className="text-white"),
                                    html.Div(id='restaurant_month_value', className='card-text text-white'),  # Placeholder for value
                                    html.Div(id='restaurant_month_sub', className='card-subtext text-white'),  # Placeholder for sub
                                ]
                            ),
                            style={'backgroundColor': '#333333'},
                        ),
                        width=3,
                    ),
                    dbc.Col(
                        dbc.Card(
                            dbc.CardBody(
                                [
                                    html.Label("Dividends YtD (equity YtD)", className="text-white"),
                                    html.Div(id='dividends_YtD_value', className='card-text text-white'),
                                    html.Div(id='dividends_YtD_sub', className='card-subtext text-white'),
                                    html.Div(id='xirr_value', className='card-subtext text-white'),
                                ]
                            ),
                            style={'backgroundColor': '#333333'},
                        ),
                        width=3,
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
                                dbc.CardHeader("IB DEGIRO", className="card-title text-white"),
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
    for p in persons_to_load:
        p_path = path / p
        ib_path = p_path / "IB_degiro.csv"
        cash_path = p_path / "IB_degiro_cash.csv"
        if ib_path.exists():
            df = pd.read_csv(ib_path)
            df["Date"] = pd.to_datetime(df["Date"])
            dfs.append(df)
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
        df_combined = pd.concat(dfs, ignore_index=True)
        return df_combined, cash_total, True
    return pd.DataFrame(columns=["Date","Symbol","Stock Quantity","Close_CHF","Dividends_tot","total_chf","total_chf_constant"]), 0.0, False

try:
    _df_ib_degiro_raw, _cash_float, _STOCK_DATA_AVAILABLE = _load_stock_data(_persons[0])
except Exception as e:
    print(f"Warning: Could not load stock data: {e}")
    _df_ib_degiro_raw = pd.DataFrame(columns=["Date","Symbol","Stock Quantity","Close_CHF","Dividends_tot","total_chf","total_chf_constant"])

# Load auxiliary stock CSVs once at startup (snp500 from first person that has it)
_df_snp_raw = pd.DataFrame(columns=["Date","stock_chf_tot","stock_usd_tot"])
for _p in _persons:
    _snp_path = path / _p / "snp500.csv"
    if _snp_path.exists():
        try:
            _df_snp_raw = pd.read_csv(_snp_path)
            _df_snp_raw["Date"] = pd.to_datetime(_df_snp_raw["Date"])
            break
        except Exception:
            pass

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
        ]), style={'backgroundColor': '#333333'}), width=3),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Realised Gain (incl. options, dividends)", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_realised', className='card-text text-white'),
        ]), style={'backgroundColor': '#333333'}), width=3),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Annualised Return (XIRR)", className="text-white", style={'fontSize': '12px'}),
            html.Div(id='kpi_xirr_portfolio', className='card-text text-white'),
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

    # Row 3: Per-stock price chart with buy points
    dbc.Row([
        dbc.Col(dbc.Card(dbc.CardBody([
            html.Label("Select stock:", className="text-white"),
            dcc.Dropdown(
                id="stock_selector",
                options=[{"label": s, "value": s} for s in _stock_symbols],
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
    dcc.Tabs(id='main-tabs', value='tab-finance', children=[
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
    ]),
])


@app.callback(
    [
        Output("saved_ytd_value", "children"),
        Output("saved_ytd_sub", "children"),
        Output("restaurant_YTD_value", "children"),
        Output("restaurant_YTD_sub", "children"),
        Output("restaurant_month_value", "children"),
        Output("restaurant_month_sub", "children"),
    ],
    Input("person_selector", "value"),

)
def update_kpis(person):

    df_finance_raw, df_finance_raw_all = _load_datasets(person)

    #KPIS figures
    df_ytd = df_finance_raw_all[(df_finance_raw_all["category"] != "investment") & (df_finance_raw_all["category"] != "pillar2a") & (df_finance_raw_all["year"] == datetime.today().year)].copy()
    saved_ytd_raw = int(df_ytd["Amount"].sum().round())
    KPI_saved_value = f"{saved_ytd_raw:,} CHF"

    # Savings rate: saved / income
    income_ytd = df_finance_raw_all[(df_finance_raw_all["category"] == "salary") & (df_finance_raw_all["year"] == datetime.today().year)]["Amount"].sum()
    savings_rate = f" ({saved_ytd_raw / income_ytd * 100:.0f}% saved)" if income_ytd > 0 else ""
    KPI_saved_value = KPI_saved_value + savings_rate

    df_ytd_y1 = df_finance_raw_all[(df_finance_raw_all["category"] != "investment") & (df_finance_raw_all["category"] != "pillar2a") & (df_finance_raw_all["year"] == datetime.today().year -1)].copy()
    saved_y1_raw = int(df_ytd_y1["Amount"].sum().round())
    color_saved = kpi_color(saved_ytd_raw, saved_y1_raw, higher_is_better=True)
    df_KPI_saved_Y1 = html.Span(f"vs {saved_y1_raw:,} CHF last year", style={'color': color_saved})

    #KPI restaurant
    rest_ytd_raw = int(df_finance_raw_all[(df_finance_raw_all["category"] == "restaurant") & (df_finance_raw_all["year"] == datetime.today().year)]["Amount"].sum().round())
    KPI_restaurant_value = f"{rest_ytd_raw:,} CHF"
    rest_y1_raw = int(df_finance_raw_all[(df_finance_raw_all["category"] == "restaurant") & (df_finance_raw_all["year"] == datetime.today().year -1)]["Amount"].sum().round())
    color_rest = kpi_color(rest_ytd_raw, rest_y1_raw, higher_is_better=False)
    KPI_restaurant_value_Y1 = html.Span(f"vs {rest_y1_raw:,} CHF last year", style={'color': color_rest})

    #KPIs restaurant Monthly
    rest_m_raw = int(df_finance_raw_all[(df_finance_raw_all["category"] == "restaurant") & (df_finance_raw_all["year"] == datetime.today().year) \
        & (df_finance_raw_all["month"] == datetime.today().month)]["Amount"].sum().round())
    KPI_restaurant_M_value = f"{rest_m_raw:,} CHF/m"
    prev_month = datetime.today().month - 1 if datetime.today().month > 1 else 12
    prev_month_year = datetime.today().year if datetime.today().month > 1 else datetime.today().year - 1
    rest_m1_raw = int(df_finance_raw_all[(df_finance_raw_all["category"] == "restaurant") & (df_finance_raw_all["year"] == prev_month_year) \
        & (df_finance_raw_all["month"] == prev_month)]["Amount"].sum().round())
    color_rest_m = kpi_color(rest_m_raw, rest_m1_raw, higher_is_better=False)
    KPI_restaurant_value_M1 = html.Span(f"vs {rest_m1_raw:,} CHF last month", style={'color': color_rest_m})

    return KPI_saved_value, df_KPI_saved_Y1, KPI_restaurant_value, KPI_restaurant_value_Y1, KPI_restaurant_M_value, KPI_restaurant_value_M1

@app.callback(
        Output("category_time", "figure"),
        Input("person_selector", "value"),

)
def all_graphs(person):

    df_finance_raw, _ = _load_datasets(person)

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
        xaxis=dict(title='Category', showgrid=True, gridcolor='lightgray', zeroline=False),
        yaxis=dict(title='Rolling Average CHF/month', showgrid=True, gridcolor='lightgray', zeroline=False),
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

    df_finance = df_finance_raw[(df_finance_raw["Date"] >= start_date_str) & (df_finance_raw["Date"] <= end_date_str)].copy()
    df_finance_all = df_finance_raw_all[(df_finance_raw_all["Date"] >= start_date_str) & (df_finance_raw_all["Date"] <= end_date_str)].copy()

    if ("all" not in catgory_include) & (len(catgory_include)>0):
        df_finance = df_finance[df_finance["category"].isin(catgory_include)].copy()
        df_finance_all = df_finance_all[df_finance_all["category"].isin(catgory_include)].copy()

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
    df_portfolio_daily["portfolio_plus_cash"] = df_portfolio_daily["total_chf"] + _person_cash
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
    y1_max = math.ceil(max([df_kontostand["cum"].max(), df_cum["Amount"].max()]) / 5000) * 5000
    y1_min = math.floor(min([df_kontostand["cum"].min(), df_cum["Amount"].min()]) / 5000) * 5000
    tickmarks = 5
    y1_tickvals = [y1_min + (y1_max - y1_min) / tickmarks * i for i in range(len([0] * tickmarks))]
    y1_tickvals.append(y1_min)
    y1_tickvals.append(y1_max)
    y2_max = math.ceil(max([df_cum_2a["cum"].max(), df_wealth["total_wealth"].max(), df_wealth_2a["total_wealth"].max()]) / 5000) * 5000
    y2_min = math.floor(df_cum["cum"].min() / 5000) * 5000
    y2_tickvals = [y2_min + (y2_max - y2_min) / tickmarks * i for i in range(len([0] * tickmarks))]
    y2_tickvals.append(y2_min)
    y2_tickvals.append(y2_max)
    apply_dark_theme(graph_cum,
        hovermode="x unified",
        yaxis2=dict(overlaying='y', side='right', range=[y2_min, y2_max], tickvals=y2_tickvals, title="Cumulative worth [CHF]"),
        yaxis=dict(range=[y1_min, y1_max], tickvals=y1_tickvals, title="Monthly [CHF] saved/kontoStand"),
    )


    df_treemap = df_finance_all[df_finance_all["category"] !="salary"].copy()
    df_treemap = df_treemap.groupby(["category","Description"], as_index=False)[["Amount"]].sum()  # ,'category_name'
    df_treemap = df_treemap[df_treemap["Amount"] <= 0].copy()
    df_treemap["Amount"] = abs(df_treemap["Amount"])
    df_treemap.loc[:,"all"] = "all"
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

    #Filtering date
    df_finance = df_finance_raw[(df_finance_raw["Date"] >= start_date_str) & (df_finance_raw["Date"] <= end_date_str)].copy()
    df_finance_all = df_finance_raw_all[(df_finance_raw_all["Date"] >= start_date_str) & (df_finance_raw_all["Date"] <= end_date_str)].copy()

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
        xaxis=dict(showgrid=True, gridcolor='lightgray', zeroline=False, automargin=True),
        yaxis=dict(showgrid=True, gridcolor='lightgray', zeroline=False, title="CHF/months"),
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
        return empty_fig, "N/A", "N/A", "XIRR: N/A"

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
    ytd_deltas["equity_YtD"] = "(" + "{:,.0f}".format(round(ytd_deltas["total_chf_delta_YTD"] - ytd_deltas["Amount_cum_delta_YTD"], 0)).replace(",", "'") + " CHF)"
    
    df_IB_degiro_sum["total_chf"] = df_IB_degiro_sum["total_chf"] + float(cash_float)

    # XIRR: cash flows are deposits (negative) + current portfolio value (positive)
    cf_dates = df_spend_investment_sum["Date"].tolist()
    cf_amounts = (df_spend_investment_sum["Amount"] * -1).tolist()  # deposits as negative outflows
    latest_portfolio = df_IB_degiro_sum["total_chf"].iloc[-1]
    cf_dates.append(pd.Timestamp.now())
    cf_amounts.append(latest_portfolio)
    xirr_rate = compute_xirr(cf_dates, cf_amounts)
    xirr_str = f"XIRR: {xirr_rate * 100:.1f}%" if not np.isnan(xirr_rate) else "XIRR: N/A"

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
                y=df_IB_degiro_sum["total_chf_constant"],
                name="Degiro_IB_USD",
                yaxis='y1',
            )
        )
        graph_degiro_IB.add_trace(
            go.Scatter(
                x=df_IB_degiro_sum["Date"],
                y=df_IB_degiro_sum["total_chf_constant"] - df_IB_degiro_sum["total_chf"],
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
        y1_max = math.ceil(max(df_IB_degiro_sum["total_chf"].max(), df_IB_degiro_sum["total_chf_constant"].max(), df_IB_degiro_sum["Amount_cum"].max()) / 20000) * 20000
        y1_min = math.floor(min(df_IB_degiro_sum["total_chf"].min(), df_IB_degiro_sum["Amount_cum"].min(), 0) / 20000) * 20000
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
            yaxis2=dict(overlaying='y', side='right', range=[y2_min, y2_max], tickvals=y2_tickvals, title="Dividends", gridcolor='gray'),
            yaxis=dict(range=[y1_min, y1_max], tickvals=y1_tickvals, title="Invested in stocks and Bonds CHF", gridcolor='gray'),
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
     Output('kpi_xirr_portfolio', 'children')],
    Input('investment_person_selector', 'value'),
)
def update_investment_kpis(person):
    # For Combined, compute per-person and sum
    persons_to_calc = _persons if person == "Combined" else [person]
    total_gain_sum, unrealised_sum, realised_sum = 0, 0, 0
    all_cf_dates, all_cf_amounts = [], []
    portfolio_total = 0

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
        total_gain = (portfolio_value + cash_float) - total_deposited
        total_gain_sum += total_gain
        portfolio_total += portfolio_value + cash_float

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

        # Collect cash flows for XIRR
        df_invest["day"] = 1
        df_invest["Date"] = pd.to_datetime(df_invest[["year", "month", "day"]])
        df_invest_sum = df_invest.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")
        all_cf_dates.extend(df_invest_sum["Date"].tolist())
        all_cf_amounts.extend(df_invest_sum["Amount"].tolist())

    def fmt(val):
        color = '#00CC66' if val >= 0 else '#FF4444'
        return html.Span(f"{val:,.0f} CHF", style={'color': color, 'fontSize': '18px', 'fontWeight': 'bold'})

    # XIRR from combined cash flows
    all_cf_dates.append(pd.Timestamp.now())
    all_cf_amounts.append(portfolio_total)
    xirr_rate = compute_xirr(all_cf_dates, all_cf_amounts)

    # VT benchmark XIRR
    df_snp = _df_snp_raw.copy()
    if not df_snp.empty:
        vt_final = df_snp.sort_values("Date")["stock_chf_tot"].iloc[-1] * len(persons_to_calc)
        cf_dates_vt = all_cf_dates[:-1] + [pd.Timestamp.now()]
        cf_amounts_vt = all_cf_amounts[:-1] + [vt_final]
        xirr_vt = compute_xirr(cf_dates_vt, cf_amounts_vt)
    else:
        xirr_vt = np.nan

    vt_str = f" (VT: {xirr_vt * 100:.1f}%)" if not np.isnan(xirr_vt) else ""
    if not np.isnan(xirr_rate):
        color = '#00CC66' if xirr_rate >= 0 else '#FF4444'
        xirr_str = html.Span(f"{xirr_rate * 100:.1f}% p.a.{vt_str}", style={'color': color, 'fontSize': '18px', 'fontWeight': 'bold'})
    else:
        xirr_str = html.Span(f"N/A{vt_str}", style={'color': 'white', 'fontSize': '18px'})

    if not any(_load_stock_data(p)[2] for p in persons_to_calc):
        na = html.Span("N/A", style={'color': 'white', 'fontSize': '18px'})
        return na, na, na, na

    return fmt(total_gain_sum), fmt(unrealised_sum), fmt(realised_sum), xirr_str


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
        df_small = df_alloc[df_alloc["pct"] < 1]
        df_alloc = df_alloc[df_alloc["pct"] >= 1].copy()
        if not df_small.empty:
            df_alloc.loc[len(df_alloc)] = {"Symbol": "Other (<1%)", "value": df_small["value"].sum(), "pct": df_small["pct"].sum()}
        # Ensure Cash and Other appear last in the pie
        sort_order = {"Cash": 1, "Other (<1%)": 2}
        df_alloc["_sort"] = df_alloc["Symbol"].map(sort_order).fillna(0)
        df_alloc = df_alloc.sort_values(["_sort", "value"], ascending=[True, False]).drop(columns="_sort")
        fig = go.Figure(go.Pie(
            labels=df_alloc["Symbol"], values=df_alloc["value"],
            textinfo="label+percent", hole=0.4,
            textfont=dict(size=9),
            domain=dict(x=[0, 0.6]),
            sort=False,
            hovertemplate="%{label}<br>Value: %{value:,.0f}<br>Share: %{percent:.0%}<extra></extra>",
        ))
        apply_dark_theme(fig,
            legend=dict(x=0.62, y=0.5, xanchor="left", yanchor="middle",
                        orientation="v", font=dict(size=9)),
        )
        fig.update_layout(title="Current Portfolio Allocation",
                          margin=dict(t=40, b=20, l=20, r=20))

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
        df_invest["day"] = 1
        df_invest["Date"] = pd.to_datetime(df_invest[["year", "month", "day"]])
        df_invest_sum = df_invest.groupby("Date", as_index=False)[["Amount"]].sum().sort_values("Date")

        df_portfolio = df.groupby("Date", as_index=False)[["total_chf"]].sum().sort_values("Date")
        # Resample to monthly for performance
        df_monthly_val = df_portfolio.set_index("Date").resample("ME").last().reset_index().dropna()
        # Only add cash_float to the latest month (we don't know historical cash balances)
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
            # Start values: first available date per stock in period
            df_start = df_period.groupby("Symbol").first().reset_index()
            df_start["start_value"] = df_start["Stock Quantity"].fillna(0) * df_start["Close_CHF"].fillna(0)
            # End values: last date
            df_end = df_period.groupby("Symbol").last().reset_index()
            df_end["end_value"] = df_end["Stock Quantity"].fillna(0) * df_end["Close_CHF"].fillna(0)
            
            df_contrib = pd.merge(
                df_start[["Symbol", "start_value"]],
                df_end[["Symbol", "end_value"]],
                on="Symbol"
            )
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
    df_sum["total_chf"] = df_sum["total_chf"] + cash_float

    if stock_details == "highlevel":
        df_snp_sum = df_snp.groupby("Date", as_index=False)[["stock_chf_tot", "stock_usd_tot"]].sum().sort_values("Date")
        df_merged = pd.merge(df_sum, df_snp_sum, on="Date", how="left")
        df_merged[["stock_chf_tot", "stock_usd_tot"]] = df_merged[["stock_chf_tot", "stock_usd_tot"]].ffill()
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df_merged["Date"], y=df_merged["total_chf"], name="Portfolio CHF"))
        fig.add_trace(go.Scatter(x=df_merged["Date"], y=df_merged["total_chf_constant"], name="Portfolio USD"))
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
        yaxis2=dict(overlaying="y", side="right", title="Buy Value (CHF)", showgrid=False))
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
