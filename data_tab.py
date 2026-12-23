"""'Data & categories' tab: data freshness, reload without restarting, and uncategorised
descriptions with one-click "add to flag file".

Wired into overview_free.py with build_tab() and register_callbacks(app, ...).
"""
import contextlib
import io
import os
import re
import subprocess
import sys
import threading
from datetime import datetime

import pandas as pd
from dash import Input, Output, State, dcc, html, no_update
from dash.dash_table import DataTable

import main_pandas_exceptions as mpe

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BANK_SOURCES = [  # (label, folder, reader)
    ("Neon", "neon", lambda d: mpe.read_neon(d)),
    ("ZKB", "ZKB", lambda d: mpe.read_zkb(d, None)),
    ("Swisscard", "swisscard", lambda d: mpe.swisscard(d, None)),
    ("PostFinance", "Postfinance", lambda d: mpe.read_postfinance_csv(d, None)),
]
STALE_DAYS_BANK = 45      # bank data older than this is highlighted
STALE_DAYS_PRICES = 5     # stock prices older than this are highlighted
_reload_lock = threading.Lock()
_state = {"loaded_at": datetime.now()}

CARD = {"backgroundColor": "#333333", "padding": "14px", "borderRadius": "6px", "marginBottom": "16px"}
LABEL = {"color": "white", "fontSize": "13px"}
MUTED = {"color": "#aaaaaa", "fontSize": "12px"}
TABLE_STYLE = dict(
    style_header={"backgroundColor": "#444444", "color": "white", "fontWeight": "bold"},
    style_cell={"backgroundColor": "#333333", "color": "white", "border": "1px solid #444444",
                "textAlign": "left", "fontSize": "12px", "maxWidth": "420px", "overflow": "hidden",
                "textOverflow": "ellipsis"},
    style_filter={"backgroundColor": "#444444", "color": "white"},
)


# ---------------------------------------------------------------- helpers (pure, testable)
def data_persons(cwd, persons):
    """Persons plus COMMON when it has its own folder."""
    out = list(persons)
    if os.path.isdir(os.path.join(cwd, "InputFiles", "COMMON")):
        out.append("COMMON")
    return out


def _files(folder, exts=(".csv",)):
    try:
        return [f for f in os.listdir(folder) if f.lower().endswith(exts)]
    except OSError:
        return []


def _last_date(csv_path, col="Date"):
    try:
        s = pd.to_datetime(pd.read_csv(csv_path, usecols=[col])[col], errors="coerce").dropna()
        return s.max() if not s.empty else None
    except Exception:
        return None


def freshness_rows(cwd, persons, today=None):
    """One row per person and source: number of files, last date in the data, age in days."""
    today = pd.Timestamp(today or datetime.now()).normalize()
    rows = []

    def add(person, source, files, last, stale_after, note=""):
        age = int((today - pd.Timestamp(last).normalize()).days) if last is not None else None
        status = "no data" if last is None else ("stale" if age > stale_after else "ok")
        rows.append({"person": person, "source": source, "files": files,
                     "last_date": pd.Timestamp(last).strftime("%Y-%m-%d") if last is not None else "",
                     "age_days": age if age is not None else "", "status": status, "note": note})

    for p in data_persons(cwd, persons):
        pdir = os.path.join(cwd, "InputFiles", p)
        for label, folder, reader in BANK_SOURCES:
            n = len(_files(os.path.join(pdir, folder)))
            if n == 0:
                continue
            last = None
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    df = reader(pdir)
                if df is not None and "Date" in df.columns:
                    d = pd.to_datetime(df["Date"], errors="coerce").dropna()
                    last = d.max() if not d.empty else None
            except Exception as e:
                add(p, label, n, None, STALE_DAYS_BANK, f"cannot read: {type(e).__name__}")
                continue
            add(p, label, n, last, STALE_DAYS_BANK, "last transaction in the exported files")
        ds = os.path.join(cwd, "datasets", p)
        ib = [f for f in _files(os.path.join(pdir, "IB")) if f[:4].isdigit()]
        deg = [f for f in _files(os.path.join(pdir, "Degiro")) if f != "isin_to_ticker.csv"]
        if ib or deg or os.path.exists(os.path.join(ds, "IB_degiro.csv")):
            add(p, "Stock prices", len(ib) + len(deg), _last_date(os.path.join(ds, "IB_degiro.csv")),
                STALE_DAYS_PRICES, "run degiro_IB.py (or Reload with prices) to update")
        nav = _files(os.path.join(pdir, "IB"))
        nav = [f for f in nav if f.startswith("IB_AssetClass_")]
        if nav:
            add(p, "IB daily NAV", len(nav), _last_date(os.path.join(ds, "daily_nav.csv")), STALE_DAYS_BANK,
                "from IB_AssetClass_<year>.csv")
    return rows


def flag_options(person_dir):
    """Dropdown options for the person's flag files: flag_food.csv -> 'food'."""
    names = sorted(f[5:-4] for f in _files(os.path.join(person_dir, "Flags")) if f.startswith("flag_"))
    label = {"drop_row": "drop_row (delete the row)", "twint": "twint (TWINT sub-filter)",
             "pirates": "pirates (website)", "other": "other (others)"}
    return [{"label": label.get(n, n), "value": n} for n in names]


def suggest_keyword(pattern):
    """Flag suggestion for an unmatched pattern. '#' stands for 4+ digits (see the report):
    'swiss#' -> 're:swiss\\d{4}'. Text after a comma (usually the city) is dropped because
    flag lines cannot contain commas."""
    p = str(pattern).split(",")[0].strip()
    if "#" in p:
        parts = [re.escape(x) for x in p.split("#")]
        return "re:" + r"\d{4}".join(parts).replace("\\ ", " ")
    return p


def validate_keyword(keyword):
    """Return (clean keyword, error message or None)."""
    k = (keyword or "").strip()
    if not k:
        return k, "Enter a keyword."
    if "," in k or "\n" in k or '"' in k:
        return k, "Keywords cannot contain commas, quotes or line breaks."
    if k.lower().startswith("re:"):
        try:
            re.compile(k[3:])
        except re.error as e:
            return k, f"Invalid regular expression: {e}"
        if len(k) < 6:
            return k, "Regex too short."
    elif len(k) < 3:
        return k, "Keyword too short (at least 3 characters), it would match too much."
    return k, None


def add_flag(person_dir, flag, keyword):
    """Append keyword to Flags/flag_<flag>.csv. Returns (ok, message). Never rewrites existing lines."""
    k, err = validate_keyword(keyword)
    if err:
        return False, err
    if not re.fullmatch(r"[a-z0-9_]+", flag or ""):
        return False, "Choose a category."
    path = os.path.join(person_dir, "Flags", f"flag_{flag}.csv")
    if not os.path.exists(path):
        return False, f"flag_{flag}.csv does not exist."
    raw = open(path, "rb").read()
    text = raw.decode("utf-8", errors="replace")
    existing = {line.strip().lower() for line in text.splitlines() if line.strip()}
    if k.lower() in existing:
        return False, f"'{k}' is already in flag_{flag}.csv."
    others = []
    for f in _files(os.path.join(person_dir, "Flags")):
        if f != f"flag_{flag}.csv" and f.startswith("flag_"):
            lines = open(os.path.join(person_dir, "Flags", f), encoding="utf-8", errors="replace").read().splitlines()
            if k.lower() in {x.strip().lower() for x in lines}:
                others.append(f[5:-4])
    with open(path, "ab") as fh:
        if raw and not raw.endswith((b"\n", b"\r")):
            fh.write(b"\r\n" if b"\r\n" in raw else b"\n")
        fh.write((k + ("\r\n" if b"\r\n" in raw else "\n")).encode("utf-8"))
    msg = f"Added '{k}' to flag_{flag}.csv. Click 'Reload data' to apply it."
    if others:
        msg += f" Note: it is also in {', '.join(others)}; the first matching category in the pipeline wins."
    return True, msg


def unmatched_rows(person_dir):
    p = os.path.join(person_dir, "Exception_csv", "unmatched_descriptions.csv")
    try:
        df = pd.read_csv(p)
    except Exception:
        return []
    df["suggestion"] = df["pattern"].map(suggest_keyword)
    return df.fillna("").to_dict("records")


def run_reload(cwd, with_prices, after_reload=None):
    """Rerun the pipeline in this process (bank data), optionally degiro_IB.py first (prices).
    Returns a short log."""
    if not _reload_lock.acquire(blocking=False):
        return "A reload is already running."
    log = []
    try:
        if with_prices:
            r = subprocess.run([sys.executable, os.path.join(CODE_DIR, "degiro_IB.py")], cwd=cwd,
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            tail = [l for l in r.stdout.splitlines() if l.strip()][-4:]
            log.append(("Prices updated." if r.returncode == 0 else f"degiro_IB.py failed (exit {r.returncode}).")
                       + (" " + " | ".join(tail) if tail else ""))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mpe.main(cwd)
        done = [l for l in buf.getvalue().splitlines() if "complete" in l or "No bank data" in l]
        log.append("Bank data reprocessed. " + " | ".join(x.strip() for x in done))
        if after_reload:
            after_reload()
        _state["loaded_at"] = datetime.now()
        return " ".join(log)
    except Exception as e:
        return " ".join(log + [f"Reload failed: {type(e).__name__}: {e}"])
    finally:
        _reload_lock.release()


# ---------------------------------------------------------------- layout
def build_tab(cwd, persons):
    plist = data_persons(cwd, persons)
    return html.Div(style={"backgroundColor": "#1a1a1a", "padding": "20px"}, children=[
        dcc.Store(id="dt_reload_done"),
        html.Div(id="dt_reload_js", style={"display": "none"}),
        html.Div(style=CARD, children=[
            html.Div(style={"display": "flex", "justifyContent": "space-between", "alignItems": "center"}, children=[
                html.H5("Data freshness", className="text-white", style={"margin": 0}),
                html.Div(style={"display": "flex", "alignItems": "center", "gap": "12px"}, children=[
                    dcc.Checklist(id="dt_with_prices", options=[{"label": " also update stock prices (~1 min)", "value": "prices"}],
                                  value=[], inputStyle={"marginRight": "4px"}, labelStyle=LABEL),
                    html.Button("Reload data", id="dt_reload_btn", n_clicks=0,
                                style={"backgroundColor": "#119dff", "color": "white", "border": "none",
                                       "padding": "6px 14px", "borderRadius": "4px"}),
                ]),
            ]),
            html.Div(id="dt_loaded_at", style=MUTED),
            dcc.Loading(html.Div(id="dt_reload_log", style={**MUTED, "marginTop": "6px"}), type="dot"),
            html.Div(style={"marginTop": "10px"}, children=[DataTable(
                id="dt_freshness", data=[], page_size=30, sort_action="native",
                columns=[{"name": n, "id": i} for n, i in [("Person", "person"), ("Source", "source"), ("Files", "files"),
                                                          ("Last date", "last_date"), ("Age (days)", "age_days"),
                                                          ("Status", "status"), ("Note", "note")]],
                style_data_conditional=[
                    {"if": {"filter_query": '{status} = "stale"'}, "backgroundColor": "#5a4400"},
                    {"if": {"filter_query": '{status} = "no data"'}, "backgroundColor": "#5a2020"}],
                **TABLE_STYLE)]),
        ]),
        html.Div(style=CARD, children=[
            html.H5("Uncategorised descriptions", className="text-white"),
            html.Div("Descriptions that matched no flag file (category 'others'), most frequent first. "
                     "Select a row, check the keyword, choose a category and add it. "
                     "'#' in a pattern stands for 4+ digits; the suggestion turns it into a regex (re:...).", style=MUTED),
            html.Div(style={"display": "flex", "gap": "10px", "alignItems": "center", "margin": "10px 0"}, children=[
                html.Label("Person:", style=LABEL),
                dcc.Dropdown(id="dt_person", options=[{"label": p, "value": p} for p in plist],
                             value=plist[0] if plist else None, clearable=False, style={"width": "160px", "color": "black"}),
            ]),
            DataTable(id="dt_unmatched", data=[], page_size=15, sort_action="native", filter_action="native",
                      row_selectable="single", selected_rows=[],
                      columns=[{"name": n, "id": i} for n, i in [("Pattern", "pattern"), ("Count", "count"),
                                                                ("Total CHF", "total_amount"), ("Last date", "last_date"),
                                                                ("Example", "example"), ("Suggested keyword", "suggestion")]],
                      **TABLE_STYLE),
            html.Div(style={"display": "flex", "gap": "10px", "alignItems": "center", "marginTop": "12px"}, children=[
                html.Label("Keyword:", style=LABEL),
                dcc.Input(id="dt_keyword", type="text", value="", debounce=False, style={"width": "320px"}),
                html.Label("Category:", style=LABEL),
                dcc.Dropdown(id="dt_flag", options=[], value=None, placeholder="choose", style={"width": "260px", "color": "black"}),
                html.Button("Add to flag file", id="dt_add_btn", n_clicks=0,
                            style={"backgroundColor": "#00a86b", "color": "white", "border": "none",
                                   "padding": "6px 14px", "borderRadius": "4px"}),
            ]),
            html.Div(id="dt_add_msg", style={**MUTED, "marginTop": "8px"}),
        ]),
    ])


# ---------------------------------------------------------------- callbacks
def register_callbacks(app, cwd, persons, after_reload=None):
    pdir = lambda p: os.path.join(cwd, "InputFiles", p)

    @app.callback(Output("dt_freshness", "data"), Output("dt_loaded_at", "children"),
                  Input("main-tabs", "value"), Input("dt_reload_done", "data"))
    def show_freshness(tab, _done):
        if tab != "tab-data":
            return no_update, no_update
        loaded = _state["loaded_at"].strftime("%Y-%m-%d %H:%M")
        return freshness_rows(cwd, persons), f"Dashboard data loaded at {loaded}."

    @app.callback(Output("dt_unmatched", "data"), Output("dt_flag", "options"), Output("dt_unmatched", "selected_rows"),
                  Input("dt_person", "value"), Input("main-tabs", "value"), Input("dt_add_msg", "children"))
    def show_unmatched(person, tab, _msg):
        if tab != "tab-data" or not person:
            return no_update, no_update, no_update
        return unmatched_rows(pdir(person)), flag_options(pdir(person)), []

    @app.callback(Output("dt_keyword", "value"), Input("dt_unmatched", "selected_rows"), State("dt_unmatched", "data"))
    def fill_keyword(selected, rows):
        if not selected or not rows or selected[0] >= len(rows):
            return no_update
        return rows[selected[0]].get("suggestion", "")

    @app.callback(Output("dt_add_msg", "children"), Input("dt_add_btn", "n_clicks"),
                  State("dt_person", "value"), State("dt_flag", "value"), State("dt_keyword", "value"))
    def add_keyword(n, person, flag, keyword):
        if not n or not person:
            return no_update
        ok, msg = add_flag(pdir(person), flag, keyword)
        return ("✅ " if ok else "⚠️ ") + msg

    @app.callback(Output("dt_reload_log", "children"), Output("dt_reload_done", "data"),
                  Input("dt_reload_btn", "n_clicks"), State("dt_with_prices", "value"))
    def reload(n, opts):
        if not n:
            return no_update, no_update
        msg = run_reload(cwd, "prices" in (opts or []), after_reload)
        return msg + " The page reloads in a moment.", datetime.now().isoformat()

    # Reload the page so every chart, dropdown and the slider use the new data
    app.clientside_callback(
        "function(d){ if(d){ setTimeout(function(){ window.location.reload(); }, 2500); } return ''; }",
        Output("dt_reload_js", "children"), Input("dt_reload_done", "data"))
