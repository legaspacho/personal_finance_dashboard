"""Checks for the P&L files written by pnl.py.

A. IB realised per year and asset class vs IB's 'Realized & Unrealized Performance Summary'.
B. IB income per year vs IB's 'Change in NAV' (dividends, withholding tax, interest, fees).
C. IB unrealised at the latest statement date vs the same summary (uses IB's own position
   values, so no Yahoo prices are involved).
D. Overall reconciliation today, both brokers since the first deposit:
   total gain = portfolio value + broker cash - net deposits, split into realised,
   unrealised, income/costs and a residual 'other' (FX on cash and currency conversions,
   cash not tracked, rounding). A large residual means something is missing.

Output: <pnl_dir>/pnl_check.csv (Check, Year, Item, Ours_CHF, Broker_CHF, Diff_CHF, Note).
Standalone:  py -3 pnl_check.py [Person_1] [--pnl-dir DIR]
"""
import os
import re

import numpy as np
import pandas as pd

import pnl

_CAT = {"Stocks": "Stocks", "Equity and Index Options": "Options", "Forex": "Forex"}
_NAV_FIELDS = {"Dividends": "Dividend", "Withholding Tax": "Withholding tax", "Interest": "Interest",
               "Other Fees": "Fee"}


def _rows(check, year, item, ours, broker, note=""):
    diff = (ours - broker) if ours is not None and broker is not None else None
    return {"Check": check, "Year": year, "Item": item, "Ours_CHF": ours, "Broker_CHF": broker,
            "Diff_CHF": diff, "Note": note}


def _statement_year(f):
    return int(re.fullmatch(r"(\d{4})\.csv", os.path.basename(f)).group(1))


def _statement_end(f, read_section=None):
    """End date of the statement period (first lines of the file, which start with a BOM,
    so they are read directly rather than through read_section)."""
    import csv
    with open(f, encoding="utf-8-sig") as fh:
        for row in csv.reader(fh):
            if len(row) >= 4 and row[0] == "Statement" and row[2] == "Period":
                return pd.to_datetime(row[3].split("-")[-1].strip(), format="%B %d, %Y")
    return None


def _perf_totals(f, read_section):
    """{category: (realized_total, unrealized_total)} in base currency (CHF)."""
    d = read_section(f, "Realized & Unrealized Performance Summary")
    out, last = {}, None
    for _, r in d.iterrows():
        cat = str(r["Asset Category"])
        if cat in _CAT:
            last = _CAT[cat]
        elif cat != "Total" and not cat.startswith("Total"):
            last = None  # category not checked (e.g. Bonds): do not mix into the previous one
        elif cat == "Total" and last:
            out[last] = (pnl._num(r["Realized Total"]), pnl._num(r["Unrealized Total"]))
    return out


def check_ib(input_base, pnl_dir, read_section, get_fx):
    realised = pd.read_csv(os.path.join(pnl_dir, "pnl_realised.csv"), parse_dates=["Date"])
    income = pd.read_csv(os.path.join(pnl_dir, "pnl_income.csv"), parse_dates=["Date"])
    ib_r = realised[realised["Broker"] == "IB"]
    ib_i = income[income["Broker"] == "IB"]
    rows = []
    files = pnl._ib_files(input_base)
    for f in files:
        y = _statement_year(f)
        perf = _perf_totals(f, read_section)
        for cat in ("Stocks", "Options"):
            ours = float(ib_r.loc[(ib_r["Date"].dt.year == y) & (ib_r["Category"] == cat), "Realized_CHF"].sum())
            rows.append(_rows("A realised", y, f"IB {cat}", ours, perf.get(cat, (0.0, 0.0))[0]))
        if "Forex" in perf:
            rows.append(_rows("A realised", y, "IB Forex (currency conversions)", None, perf["Forex"][0],
                              "not computed by pnl.py: part of 'other' in check D"))
        nav = read_section(f, "Change in NAV")
        navd = dict(zip(nav["Field Name"], nav["Field Value"])) if not nav.empty else {}
        for field, typ in _NAV_FIELDS.items():
            if field in navd:
                ours = float(ib_i.loc[(ib_i["Date"].dt.year == y) & (ib_i["Type"] == typ), "Amount_CHF"].sum())
                rows.append(_rows("B income", y, f"IB {typ}", ours, pnl._num(navd[field])))

    # C: unrealised at the latest statement end, with IB's own position values
    if files:
        f = files[-1]
        end = _statement_end(f, read_section)
        op = read_section(f, "Open Positions")
        opened = pd.read_csv(os.path.join(pnl_dir, "pnl_open.csv"))
        ours_ib = opened[opened["Broker"] == "IB"]
        perf = _perf_totals(f, read_section)
        if end is None or pd.isna(end):
            rows.append(_rows("C unrealised", None, "skipped", None, None, f"no statement period in {os.path.basename(f)}"))
        elif not op.empty:
            fx = pnl.FxTable(get_fx, end - pd.Timedelta(days=15))
            op = op[op["DataDiscriminator"] == "Summary"]
            for cat_ib, cat in (("Stocks", "Stocks"), ("Equity and Index Options", "Options")):
                sub = op[op["Asset Category"] == cat_ib]
                ours = 0.0
                missing = []
                for _, r in sub.iterrows():
                    sym = r["Symbol"]
                    mine = ours_ib[(ours_ib["Symbol"] == sym) | (ours_ib["Symbol"] == _map_one(sym))]
                    if mine.empty:
                        missing.append(sym)
                        continue
                    ours += (pnl._num(r["Value"]) - float(mine["Cost_local"].sum())) * fx.rate(r["Currency"], end)
                rows.append(_rows("C unrealised", end.year, f"IB {cat} at {end.date()}", ours,
                                  perf.get(cat, (0.0, 0.0))[1],
                                  "IB position values, our FIFO cost" + (f"; not in pnl_open: {missing}" if missing else "")))
    return rows


_MAP = None


def _map_one(sym):
    return _MAP(pd.Series([sym])).iloc[0] if _MAP else sym


def _ib_net_deposits(input_base, read_section, get_fx):
    """IB net deposits in CHF (non-CHF transfers at the settle-date rate)."""
    total, fx = 0.0, None
    for f in pnl._ib_files(input_base):
        d = read_section(f, "Deposits & Withdrawals")
        if d.empty:
            continue
        d = d[(d["Currency"] != "Total") & d["Settle Date"].astype(str).str.strip().ne("")]
        for _, r in d.iterrows():
            amt = pnl._num(r["Amount"])
            if r["Currency"] != "CHF":
                fx = fx or pnl.FxTable(get_fx, "2020-01-01")
                amt *= fx.rate(r["Currency"], pd.Timestamp(r["Settle Date"]))
            total += amt
    return total


def _parts(realised, opened, income, px, broker=None):
    """Realised/unrealised/income parts in CHF (historic-cost variant) and position value."""
    if broker:
        realised = realised[realised["Broker"] == broker]
        opened = opened[opened["Broker"] == broker]
        income = income[income["Broker"] == broker]
    value = unreal = 0.0
    unpriced = []
    for _, r in opened.iterrows():
        if r["Symbol"] not in px.index:
            # no price: valued at cost in both the value and the parts (unrealised 0)
            unpriced.append(f"{r['Broker']} {r['Symbol']}")
            value += r["Cost_CHF_hist"]
            continue
        v = r["Quantity"] * (100 if r["Category"] == "Options" else 1) * px.loc[r["Symbol"], "Close_CHF"]
        value += v
        unreal += v - r["Cost_CHF_hist"]
    inc = lambda t: income.loc[income["Type"] == t, "Amount_CHF"].sum()
    parts = {"Realised (historic CHF cost)": realised["Realized_CHF_hist"].sum(),
             "Unrealised (historic CHF cost)": unreal,
             "Dividends": inc("Dividend"), "Withholding tax": inc("Withholding tax"),
             "Interest": inc("Interest"), "Fees": inc("Fee")}
    return parts, value, unpriced


def reconcile(input_base, pnl_dir, datasets_dir, read_section, get_fx):
    """D: today's total gain vs the sum of the parts (CHF, historic-cost variant), overall
    and for IB alone (IB total from its own NAV, so the IB residual is independent of Yahoo
    prices); the Degiro line is the difference."""
    realised = pd.read_csv(os.path.join(pnl_dir, "pnl_realised.csv"))
    opened = pd.read_csv(os.path.join(pnl_dir, "pnl_open.csv"))
    income = pd.read_csv(os.path.join(pnl_dir, "pnl_income.csv"))
    px = pd.read_csv(os.path.join(datasets_dir, "IB_degiro.csv"), parse_dates=["Date"])
    px = px.dropna(subset=["Close_CHF"]).sort_values("Date").groupby("Symbol").tail(1).set_index("Symbol")
    as_of = px["Date"].max()
    cash = pd.read_csv(os.path.join(datasets_dir, "IB_degiro_cash.csv"))["Total"].iloc[0]
    deposits = pd.read_csv(os.path.join(datasets_dir, "deposits.csv"))["total_invested_chf"].sum()

    rows = []
    has_degiro = (opened["Broker"] == "Degiro").any() or (realised["Broker"] == "Degiro").any()
    dg_cash, cash_note = _degiro_cash(input_base, get_fx, as_of) if has_degiro else (0.0, "")
    parts, value, unpriced = _parts(realised, opened, income, px)
    total_gain = value + cash + dg_cash - deposits
    for k, v in parts.items():
        rows.append(_rows("D reconciliation", as_of.year, f"All: {k}", float(v), None))
    rows.append(_rows("D reconciliation", as_of.year,
                      "All: Other (Yahoo vs IB prices/FX, IB accruals and currency conversions, rounding)",
                      float(total_gain - sum(parts.values())), None))
    note = (f"value {value:,.0f} plus IB cash {cash:,.0f} plus Degiro cash {dg_cash:,.0f} minus net deposits "
            f"{deposits:,.0f}, prices as of {as_of.date()}")
    if unpriced:
        note += f"; no price, valued at cost: {', '.join(unpriced)}"
    rows.append(_rows("D reconciliation", as_of.year, "All: Total gain", float(total_gain), None, note))

    # IB alone: total gain from IB's NAV on the price date
    ib_files = pnl._ib_files(input_base)
    ib_dep = 0.0
    nav_path = os.path.join(datasets_dir, "daily_nav.csv")
    if ib_files and os.path.exists(nav_path):
        nav = pd.read_csv(nav_path, parse_dates=["Date"]).sort_values("Date")
        nav = nav[nav["Date"] <= as_of]
        ib_parts, _, _ = _parts(realised, opened, income, px, broker="IB")
        ib_dep = _ib_net_deposits(input_base, read_section, get_fx)
        ib_gain = float(nav["NAV"].iloc[-1]) - ib_dep
        rows.append(_rows("D reconciliation", as_of.year, "IB: realised + unrealised + income",
                          float(sum(ib_parts.values())), ib_gain,
                          f"broker = IB NAV {nav['NAV'].iloc[-1]:,.0f} on {nav['Date'].iloc[-1].date()} minus IB net "
                          f"deposits {ib_dep:,.0f}; see check E for the IB split of the difference"))
        rows += _ib_nav_breakdown(input_base, read_section, ib_parts, as_of)
    elif ib_files:
        ib_dep = _ib_net_deposits(input_base, read_section, get_fx)

    # Degiro alone: positions + Degiro cash (last Account.csv balance + trade cash after it)
    # minus Degiro net deposits (all deposits minus IB's)
    if has_degiro:
        dg_parts, dg_value, dg_unpriced = _parts(realised, opened, income, px, broker="Degiro")
        dg_dep = deposits - ib_dep
        dg_gain = dg_value + dg_cash - dg_dep
        rows.append(_rows("D reconciliation", as_of.year, "Degiro: realised + unrealised + income",
                          float(sum(dg_parts.values())), float(dg_gain),
                          f"broker = Degiro positions {dg_value:,.0f} plus cash {dg_cash:,.0f} ({cash_note}) minus "
                          f"Degiro net deposits {dg_dep:,.0f}; diff = FX spread, Yahoo vs Degiro prices, rounding"
                          + (f"; no price, at cost: {', '.join(dg_unpriced)}" if dg_unpriced else "")))
    return rows


def _degiro_cash(input_base, get_fx, as_of):
    """Degiro cash estimate: balance per currency at the end of Account.csv, plus the net
    cash of Degiro trades after that date (sales minus purchases, fees included)."""
    acc = pnl._degiro_account(input_base, [])
    trades = pnl._degiro_trades(input_base)
    fx = pnl.FxTable(get_fx, "2020-01-01")
    cash, note = 0.0, "no account statement"
    last = None
    if acc is not None and "currency" in acc.columns and "Unnamed: 10" in acc.columns:
        acc = acc.sort_values("Date", kind="stable")
        last = acc["Date"].max()
        bal = acc.dropna(subset=["Unnamed: 10"]).groupby("currency")["Unnamed: 10"].last()
        bal = bal[bal.abs() > 0.005]
        cash = 0.0
        for c, v in bal.items():
            r = fx.rate(c, last)
            if pd.isna(r):
                note_fx = f"; no {c}/CHF rate for balance {v:,.2f}"
                continue
            cash += float(v) * r
        note = f"balance {cash:,.0f} on {last.date()}" + (note_fx if "note_fx" in locals() else "")
    if not trades.empty and last is not None:
        after = trades[trades["ts"].dt.normalize() > last]
        extra = float((after["chf"].fillna(0) + after["fee"].fillna(0)).sum())
        if len(after):
            cash += extra
            note += f", trades after it {extra:+,.0f}"
    return cash, note


def _ib_nav_breakdown(input_base, read_section, ib_parts, as_of):
    """IB's own 'Change in NAV' summed over all statements, next to our IB parts, so the
    IB difference in check D can be traced to a line (FX translation, accruals, prices)."""
    tot, restate, prev_end = {}, 0.0, None
    for f in pnl._ib_files(input_base):
        nav = read_section(f, "Change in NAV")
        navd = {r["Field Name"]: pnl._num(r["Field Value"]) for _, r in nav.iterrows()}
        if prev_end is not None and "Starting Value" in navd:
            restate += navd["Starting Value"] - prev_end
        prev_end = navd.get("Ending Value", prev_end)
        for k, v in navd.items():
            tot[k] = tot.get(k, 0.0) + v
    g = lambda *k: sum(tot.get(x, 0.0) for x in k)
    ours_pos = ib_parts["Realised (historic CHF cost)"] + ib_parts["Unrealised (historic CHF cost)"]
    rows = [
        _rows("E IB NAV breakdown", as_of.year, "Positions: our realised + unrealised vs IB mark-to-market + commissions + grants",
              ours_pos, g("Mark-to-Market", "Commissions", "Grant Activity"),
              "IB MTM includes currency conversions (Forex); grants = shares received free, our cost 0"),
        _rows("E IB NAV breakdown", as_of.year, "Dividends incl. change in accruals",
              ib_parts["Dividends"], g("Dividends", "Change in Dividend Accruals"), "accruals: declared, not yet paid"),
        _rows("E IB NAV breakdown", as_of.year, "Withholding tax", ib_parts["Withholding tax"], g("Withholding Tax")),
        _rows("E IB NAV breakdown", as_of.year, "Interest incl. change in accruals",
              ib_parts["Interest"], g("Interest", "Change in Interest Accruals")),
        _rows("E IB NAV breakdown", as_of.year, "Fees", ib_parts["Fees"], g("Other Fees")),
        _rows("E IB NAV breakdown", as_of.year, "Other FX translations (cash held in other currencies)",
              None, g("Other FX Translations"), "not computed by pnl.py"),
    ]
    other = {k: v for k, v in tot.items() if k not in (
        "Starting Value", "Ending Value", "Mark-to-Market", "Commissions", "Deposits & Withdrawals", "Dividends",
        "Change in Dividend Accruals", "Withholding Tax", "Interest", "Change in Interest Accruals", "Other Fees",
        "Other FX Translations", "Grant Activity")}
    if other:
        rows.append(_rows("E IB NAV breakdown", as_of.year, "Other IB lines", None, float(sum(other.values())),
                          ", ".join(f"{k} {v:,.0f}" for k, v in other.items())))
    if abs(restate) > 0.5:
        rows.append(_rows("E IB NAV breakdown", as_of.year, "Opening NAV vs previous closing NAV (IB restatements)",
                          None, restate))
    lines = sum(v for k, v in tot.items() if k not in ("Starting Value", "Ending Value", "Deposits & Withdrawals"))
    rows.append(_rows("E IB NAV breakdown", as_of.year, "Total: sum of IB lines (gain since the first statement)",
                      None, lines + restate,
                      f"= last ending NAV {prev_end or 0:,.0f} minus deposits {tot.get('Deposits & Withdrawals', 0):,.0f}; "
                      "statements run to the last statement date, our parts to the price date"))
    return rows


def run(input_base, pnl_dir, datasets_dir, read_section, get_fx, map_symbols, verbose=True):
    global _MAP
    _MAP = map_symbols
    rows = []
    for name, fn in (("A-C IB statements", lambda: check_ib(input_base, pnl_dir, read_section, get_fx)),
                     ("D reconciliation", lambda: reconcile(input_base, pnl_dir, datasets_dir, read_section, get_fx))):
        try:
            rows += fn()
        except Exception as e:
            rows.append(_rows(name, None, "skipped", None, None, f"{type(e).__name__}: {e}"))
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(pnl_dir, "pnl_check.csv"), index=False)
    if verbose:
        _print(df)
    return df


def _print(df):
    fmt = lambda v: "" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:,.0f}"
    for check, grp in df.groupby("Check", sort=False):
        print(f"\n=== {check}")
        for r in grp.itertuples():
            line = f"{str(r.Year or ''):5} {r.Item:58} ours {fmt(r.Ours_CHF):>10}   broker {fmt(r.Broker_CHF):>10}   diff {fmt(r.Diff_CHF):>8}"
            print(line + (f"   ({r.Note})" if isinstance(r.Note, str) and r.Note else ""))


if __name__ == "__main__":
    import sys
    import degiro_IB as g

    args = sys.argv[1:]
    pnl_dir = None
    if "--pnl-dir" in args:
        i = args.index("--pnl-dir")
        pnl_dir = args[i + 1]
        del args[i:i + 2]
    for p in args or g.detect_persons(g.cwd):
        inp = os.path.join(g.cwd, "InputFiles", p)
        ds = os.path.join(g.cwd, "datasets", p)
        print(f"--- {p}")
        run(inp, pnl_dir or ds, ds, g.read_csv_with_identifier, g.get_exchange_rates, g.map_ib_symbols)
