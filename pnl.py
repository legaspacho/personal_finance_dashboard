"""Realised gains, open positions and income/costs from the broker files (IB + Degiro).

Method
- FIFO per broker and instrument, in the trade currency, commissions included.
- Realised P&L is converted to CHF at the FX rate of the closing date (IB's method:
  currency gains on the cost stay out of the stock result). A second column gives the
  CHF historic-cost variant (proceeds at closing FX minus cost at opening FX).
- Splits and corporate actions (IB "Corporate Actions" section, Degiro split pairs) adjust
  the lots; stock-for-stock mergers carry the cost to the new shares, cash mergers realise.
- Income and costs (dividends, withholding tax, interest, fees) come from the IB statement
  sections and the Degiro account statement, converted at the booking date FX rate.
  Degiro transaction fees are already in the trades and are not counted again.

Output, in <output_base>: pnl_realised.csv, pnl_open.csv, pnl_income.csv, pnl_issues.csv.
Reads only InputFiles; does not change any other dataset file.

Standalone use (no price download, needs FX from Yahoo):  py -3 pnl.py [Person_1 ...]
"""
import glob
import os
import re

import numpy as np
import pandas as pd

_EPS = 1e-9
# pnl_realised.csv always gets this header, also when nothing was sold yet (readers expect it)
REALISED_COLUMNS = ["Date", "Broker", "Symbol", "Category", "Currency", "Quantity", "Side", "Opened",
                    "Proceeds_local", "Cost_local", "Realized_local", "FX_close", "Realized_CHF",
                    "Realized_CHF_hist"]
_OPTION_RE = re.compile(r"^\S+ \d{2}[A-Z]{3}\d{2} \S+ [CP]$")


def _num(x):
    """IB numbers come as strings, sometimes with thousands separators."""
    if x is None:
        return 0.0
    if isinstance(x, (int, float, np.floating)):
        return 0.0 if pd.isna(x) else float(x)
    s = str(x).replace(",", "").strip()
    if s in ("", "--", "nan"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


class FxTable:
    """CHF per unit of currency on a date (last available rate on or before it)."""

    def __init__(self, get_fx, start):
        self._get_fx = get_fx
        self._start = pd.Timestamp(start).strftime("%Y-%m-%d")
        self._cache = {}
        self.missing = set()

    def rate(self, currency, date):
        cur = str(currency).upper()
        if cur in ("CHF", "", "NAN"):
            return 1.0
        if cur not in self._cache:
            try:
                df = self._get_fx(cur, "CHF", self._start)
                s = pd.Series(df["Rate"].values, index=pd.to_datetime(df.index)).sort_index().dropna()
            except Exception:
                s = pd.Series(dtype=float)
            self._cache[cur] = s
        s = self._cache[cur]
        if s.empty:
            self.missing.add(cur)
            return np.nan
        i = s.index.searchsorted(pd.Timestamp(date).normalize(), side="right") - 1
        return float(s.iloc[max(i, 0)])


class Ledger:
    """Open lots per (broker, instrument). A lot holds a signed quantity (short < 0) and the
    signed cash it cost: negative for a purchase, positive for a short sale."""

    def __init__(self):
        self.lots = {}        # key -> list of dict(qty, cash, cash_chf, opened)
        self.meta = {}        # key -> dict(broker, symbol, category, currency)
        self.realised = []
        self.issues = []

    def _issue(self, key, date, text):
        m = self.meta.get(key, {"broker": key[0], "symbol": key[1]})
        self.issues.append({"Date": pd.Timestamp(date).date(), "Broker": m["broker"], "Symbol": m["symbol"], "Issue": text})

    def register(self, key, broker, symbol, category, currency):
        self.meta.setdefault(key, {"broker": broker, "symbol": symbol, "category": category, "currency": currency})
        self.lots.setdefault(key, [])

    def position(self, key):
        return sum(l["qty"] for l in self.lots.get(key, []))

    def trade(self, key, date, qty, cash, cash_chf, fx_close):
        """qty signed (buy > 0), cash signed local cash incl. fees (buy < 0),
        cash_chf the same in CHF at this trade's rate, fx_close CHF per local unit."""
        if abs(qty) < _EPS:
            if abs(cash) > _EPS:  # cash-only row (e.g. fee correction): realise directly
                self._record(key, date, 0.0, cash, 0.0, cash_chf, 0.0, fx_close, date)
            return
        lots = self.lots[key]
        remaining = qty
        category = self.meta[key]["category"]
        if category == "Stocks" and qty < 0 and self.position(key) + qty < -1e-6:
            self._issue(key, date, f"sold {-qty:g} but held {self.position(key):g}: rest opened as short (missing history?)")
        while abs(remaining) > _EPS and lots and np.sign(lots[0]["qty"]) != np.sign(remaining):
            lot = lots[0]
            take = min(abs(remaining), abs(lot["qty"]))
            f_lot, f_trade = take / abs(lot["qty"]), take / abs(qty)
            self._record(key, date, take * np.sign(lot["qty"]), cash * f_trade, lot["cash"] * f_lot,
                         cash_chf * f_trade, lot["cash_chf"] * f_lot, fx_close, lot["opened"])
            lot["qty"] -= np.sign(lot["qty"]) * take
            lot["cash"] *= 1 - f_lot
            lot["cash_chf"] *= 1 - f_lot
            if abs(lot["qty"]) < _EPS:
                lots.pop(0)
            remaining -= np.sign(remaining) * take
        if abs(remaining) > _EPS:
            f = remaining / qty
            lots.append({"qty": remaining, "cash": cash * f, "cash_chf": cash_chf * f, "opened": pd.Timestamp(date)})

    def _record(self, key, date, qty_closed, close_cash, open_cash, close_chf, open_chf, fx_close, opened):
        m = self.meta[key]
        realised_local = close_cash + open_cash
        self.realised.append({  # keys must match REALISED_COLUMNS
            "Date": pd.Timestamp(date).date(), "Broker": m["broker"], "Symbol": m["symbol"],
            "Category": m["category"], "Currency": m["currency"],
            "Quantity": qty_closed, "Side": "short" if qty_closed < 0 else "long",
            "Opened": pd.Timestamp(opened).date(),
            "Proceeds_local": close_cash, "Cost_local": open_cash, "Realized_local": realised_local,
            "FX_close": fx_close, "Realized_CHF": realised_local * fx_close,
            "Realized_CHF_hist": close_chf + open_chf,
        })

    def split(self, key, ratio):
        for lot in self.lots.get(key, []):
            lot["qty"] *= ratio

    def remove(self, key, qty, date):
        """Take qty (> 0) out of a long position without realising; returns removed cash."""
        lots = self.lots.get(key, [])
        left, cash, cash_chf = qty, 0.0, 0.0
        while left > _EPS and lots and lots[0]["qty"] > 0:
            lot = lots[0]
            take = min(left, lot["qty"])
            f = take / lot["qty"]
            cash += lot["cash"] * f
            cash_chf += lot["cash_chf"] * f
            lot["qty"] -= take
            lot["cash"] *= 1 - f
            lot["cash_chf"] *= 1 - f
            if lot["qty"] < _EPS:
                lots.pop(0)
            left -= take
        if left > 1e-6:
            self._issue(key, date, f"corporate action removed {qty:g} but only {qty - left:g} held")
        return cash, cash_chf

    def add_lot(self, key, date, qty, cash, cash_chf):
        self.lots[key].append({"qty": qty, "cash": cash, "cash_chf": cash_chf, "opened": pd.Timestamp(date)})

    def open_positions(self):
        rows = []
        for key, lots in self.lots.items():
            qty = sum(l["qty"] for l in lots)
            if abs(qty) < 1e-6:
                continue
            m = self.meta[key]
            rows.append({
                "Broker": m["broker"], "Symbol": m["symbol"], "Category": m["category"], "Currency": m["currency"],
                "Quantity": qty, "Cost_local": -sum(l["cash"] for l in lots),
                "Cost_CHF_hist": -sum(l["cash_chf"] for l in lots),
                "First_opened": min(l["opened"] for l in lots).date(),
            })
        return pd.DataFrame(rows, columns=["Broker", "Symbol", "Category", "Currency", "Quantity",
                                           "Cost_local", "Cost_CHF_hist", "First_opened"])


# ---------------------------------------------------------------- IB

def _ib_files(input_base):
    ib_dir = os.path.join(input_base, "IB")
    if not os.path.isdir(ib_dir):
        return []
    return sorted(os.path.join(ib_dir, f) for f in os.listdir(ib_dir)
                  if re.fullmatch(r"\d{4}\.csv", f))


def _ib_events(input_base, read_section, map_symbols, issues):
    """Trades, corporate actions and manual additions as a list of event dicts."""
    events, seen = [], {}
    ca_symbols = []
    for f in _ib_files(input_base):
        t = read_section(f, "Trades")
        if not t.empty:
            if "DataDiscriminator" in t.columns:
                t = t[t["DataDiscriminator"].isin(["Order", "Trade"])]
            t = t[t["Asset Category"].isin(["Stocks", "Equity and Index Options"])]
            for _, r in t.iterrows():
                sig = (r["Symbol"], r["Date/Time"], r["Quantity"], r["Proceeds"])
                if sig in seen and seen[sig] != f:
                    issues.append({"Date": r["Date/Time"][:10], "Broker": "IB", "Symbol": r["Symbol"],
                                   "Issue": f"trade in two statements ({os.path.basename(seen[sig])}, {os.path.basename(f)}): counted once"})
                    continue
                seen[sig] = f
                events.append({
                    "kind": "trade", "ts": pd.to_datetime(r["Date/Time"], format="%Y-%m-%d, %H:%M:%S"),
                    "broker": "IB", "raw": r["Symbol"], "currency": r["Currency"],
                    "category": "Options" if r["Asset Category"] != "Stocks" else "Stocks",
                    "qty": _num(r["Quantity"]), "cash": _num(r["Proceeds"]) + _num(r["Comm/Fee"]),
                })
        ca = read_section(f, "Corporate Actions")
        if not ca.empty:
            ca = ca[ca["Asset Category"].isin(["Stocks", "Equity and Index Options"])]
            for i, r in ca.iterrows():
                desc = str(r["Description"])
                old = desc.split("(")[0].strip()
                tgt = re.search(r"\(([^,()]+),[^()]*\)\s*$", desc)
                target = tgt.group(1).strip() if tgt else old
                m_split = re.search(r"Split (\d+(?:\.\d+)?) for (\d+(?:\.\d+)?)", desc)
                kind = ("split" if m_split else "merger" if "Merged" in desc
                        else "spinoff" if "Spinoff" in desc else "other")
                ts = pd.to_datetime(r["Date/Time"], format="%Y-%m-%d, %H:%M:%S")
                events.append({
                    "kind": "ca", "ca_type": kind, "ts": ts, "order": i, "broker": "IB",
                    "raw": target, "old": old, "currency": r["Currency"], "category": "Stocks",
                    "qty": _num(r["Quantity"]), "proceeds": _num(r["Proceeds"]), "desc": desc,
                    "ratio": float(m_split.group(1)) / float(m_split.group(2)) if m_split else None,
                })
                if _num(r["Quantity"]) > 0:
                    ca_symbols.append((target, ts))
    # Manual additions (positions not in the trade list), unless the same symbol already
    # arrives through a corporate action within 10 days. Cost: optional 'Cost' column in
    # the file (local currency), else zero (flagged; step 2 compares with IB's basis).
    manual = os.path.join(input_base, "IB", "manual_stock_additions.csv")
    if os.path.exists(manual):
        for _, r in pd.read_csv(manual).iterrows():
            ts = pd.Timestamp(r["Date"])
            if any(s == r["Symbol"] and abs((ts - t).days) <= 10 for s, t in ca_symbols):
                continue
            given = "Cost" in r.index and pd.notna(r.get("Cost")) and str(r.get("Cost")).strip() != ""
            cost = _num(r.get("Cost")) if given else 0.0
            events.append({"kind": "manual", "ts": ts, "broker": "IB", "raw": r["Symbol"],
                           "currency": r.get("Currency", "USD"), "category": "Stocks", "qty": float(r["Quantity"]),
                           "cost": cost})
            if not given:  # an explicit Cost of 0 means received for free: no warning
                issues.append({"Date": ts.date(), "Broker": "IB", "Symbol": r["Symbol"],
                           "Issue": f"manual addition of {r['Quantity']:g} shares without a Cost: counted at zero cost"})
    for e in events:
        e["symbol"] = map_symbols(pd.Series([e["raw"]])).iloc[0]
        e["key"] = ("IB", e["symbol"])
    return events


def _apply_ib_corporate_actions(group, ledger, fx):
    """One corporate action (same time and old symbol)."""
    kind = group[0]["ca_type"]
    if kind == "split":
        e = group[0]
        ledger.register(e["key"], "IB", e["symbol"], e["category"], e["currency"])
        ledger.split(e["key"], e["ratio"])
        return
    for e in group:
        ledger.register(e["key"], "IB", e["symbol"], e["category"], e["currency"])
    date = group[0]["ts"]
    if kind == "merger":
        negs = [e for e in group if e["qty"] < 0]
        poss = [e for e in group if e["qty"] > 0]
        cash = cash_chf = 0.0
        for e in negs:
            c, cc = ledger.remove(e["key"], -e["qty"], date)
            cash += c
            cash_chf += cc
        proceeds = sum(e["proceeds"] for e in group)
        if poss:
            total = sum(e["qty"] for e in poss)
            for e in poss:
                ledger.add_lot(e["key"], date, e["qty"], cash * e["qty"] / total, cash_chf * e["qty"] / total)
            if abs(proceeds) > _EPS:
                ledger._issue(poss[0]["key"], date, f"merger with stock and cash ({proceeds:g}): cash counted as realised gain")
        if abs(proceeds) > _EPS or not poss:
            e = negs[0] if negs else group[0]
            r = fx.rate(e["currency"], date)
            ledger._record(e["key"], date, -sum(x["qty"] for x in negs), proceeds, cash,
                           proceeds * r, cash_chf, r, date)
        return
    # spin-off and others: in file order, new shares at zero cost, removals realise at 0
    for e in sorted(group, key=lambda x: x["order"]):
        if e["qty"] > 0:
            ledger.add_lot(e["key"], date, e["qty"], 0.0, 0.0)
            if kind != "spinoff":
                ledger._issue(e["key"], date, f"corporate action '{e['desc'][:60]}': new shares at zero cost")
        elif e["qty"] < 0:
            c, cc = ledger.remove(e["key"], -e["qty"], date)
            r = fx.rate(e["currency"], date)
            ledger._record(e["key"], date, -e["qty"], e["proceeds"], c, e["proceeds"] * r, cc, r, date)


# ---------------------------------------------------------------- Degiro

_DEGIRO_COLS = {6: "Anzahl", 8: "cur", 9: "local", 11: "chf", 13: "Wechselkurs", 14: "fee"}


def _degiro_trades(input_base):
    d_dir = os.path.join(input_base, "Degiro")
    files = sorted(glob.glob(os.path.join(d_dir, "[0-9][0-9][0-9][0-9].csv")))
    if not files:
        return pd.DataFrame()
    parts = []
    for f in files:
        x = pd.read_csv(f)
        # Columns by position: the export repeats unnamed currency columns after each value
        x = x.rename(columns={x.columns[i]: n for i, n in _DEGIRO_COLS.items()})
        parts.append(x)
    df = pd.concat(parts, ignore_index=True)
    for c in ["Anzahl", "local", "chf", "Wechselkurs", "fee"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["ts"] = pd.to_datetime(df["Datum"].astype(str) + " " + df["Uhrzeit"].astype(str), format="%d-%m-%Y %H:%M")
    df["id"] = df["ISIN"].where(df["ISIN"].notna(), df["Produkt"])
    return df.sort_values(["ts", "id"], kind="stable").reset_index(drop=True)


def _degiro_events(input_base, isin_mapping, issues):
    df = _degiro_trades(input_base)
    if df.empty:
        return []
    events, used = [], set()
    # Degiro books a split as a sell of the old and a buy of the new quantity with the same
    # value on the same day (the same rule degiro_IB.read_degiro uses to drop them).
    for _, grp in df.groupby([df["Datum"], df["Produkt"]], sort=False):
        if len(grp) < 2:
            continue
        rows = list(grp.itertuples())
        for a, b in zip(rows, rows[1:]):
            if a.Index in used or b.Index in used:
                continue
            if abs(a.chf) == abs(b.chf) and a.chf != b.chf and a.Anzahl * b.Anzahl < 0:
                buy, sell = (a, b) if a.Anzahl > 0 else (b, a)
                used.update([a.Index, b.Index])
                events.append({"kind": "split", "ts": min(a.ts, b.ts), "broker": "Degiro", "id": buy.id,
                               "ratio": buy.Anzahl / abs(sell.Anzahl), "currency": buy.cur, "produkt": buy.Produkt})
    for r in df.drop(index=list(used)).itertuples():
        cur = r.cur if isinstance(r.cur, str) else "CHF"
        local = 0.0 if pd.isna(r.local) else float(r.local)
        chf = 0.0 if pd.isna(r.chf) else float(r.chf)
        fee_chf = 0.0 if pd.isna(r.fee) else float(r.fee)
        if cur == "CHF":
            fx_rate = 1.0
        elif pd.notna(r.Wechselkurs) and r.Wechselkurs:
            fx_rate = 1.0 / float(r.Wechselkurs)   # Wechselkurs = local units per CHF
        elif abs(local) > _EPS and abs(chf) > _EPS:
            fx_rate = chf / local
        else:
            fx_rate = None                         # resolved from the FX table in build()
        events.append({
            "kind": "trade", "ts": r.ts, "broker": "Degiro", "id": r.id, "produkt": r.Produkt,
            "currency": cur, "qty": float(r.Anzahl), "local": local, "chf": chf, "fee_chf": fee_chf,
            "fx": fx_rate,
        })
    for e in events:
        isin = e["id"] if isinstance(e["id"], str) and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", e["id"]) else None
        sym = isin_mapping.get(isin) if isin else None
        if sym is None:
            sym = e["produkt"]
            if isin:
                issues.append({"Date": e["ts"].date(), "Broker": "Degiro", "Symbol": sym,
                               "Issue": f"ISIN {isin} not in isin_to_ticker.csv: shown under the product name"})
        e["symbol"] = sym
        e["key"] = ("Degiro", e["id"])
        e["category"] = "Stocks" if isin else "Options"
    return events


# ---------------------------------------------------------------- income / costs

_IB_INCOME = {"Dividends": "Dividend", "Withholding Tax": "Withholding tax", "Interest": "Interest", "Fees": "Fee"}


def _ib_income(input_base, read_section, map_symbols, fx):
    rows = []
    for f in _ib_files(input_base):
        for sec, typ in _IB_INCOME.items():
            d = read_section(f, sec)
            if d.empty or "Currency" not in d.columns:
                continue
            d = d[~d["Currency"].astype(str).str.startswith("Total") & (d["Currency"].astype(str) != "")]
            for _, r in d.iterrows():
                if not str(r.get("Date", "")).strip():
                    continue
                date = pd.Timestamp(r["Date"])
                amt = _num(r["Amount"])
                sym = str(r["Description"]).split("(")[0].strip() if typ != "Interest" else ""
                rows.append({"Date": date.date(), "Broker": "IB", "Type": typ,
                             "Symbol": map_symbols(pd.Series([sym])).iloc[0] if sym else "",
                             "Currency": r["Currency"], "Amount_local": amt,
                             "Amount_CHF": amt * fx.rate(r["Currency"], date),
                             "Description": str(r["Description"])[:120]})
    return rows


def _degiro_type(desc):
    d = desc.lower()
    if d == "dividende":
        return "Dividend"
    if d.startswith("dividendensteuer"):
        return "Withholding tax"
    if "zinsen" in d or "interest" in d:
        return "Interest"
    if "barausgleich kapitalmaßnahme" in d:
        return "Corporate action cash"
    if "transaktionsgebühr" in d:
        return None  # already in the trades
    if "gebühr" in d or "handelsmodalitäten" in d or "fee" in d:
        return "Fee"
    return None


def _degiro_account(input_base, issues):
    """Degiro account statement rows with Date / Currency / Amount, or None. The export's
    header is shifted by one: 'Änderung' holds the currency and 'Saldo' the booking amount
    (degiro_IB.read_deposit reads deposits from 'Saldo' too)."""
    d_dir = os.path.join(input_base, "Degiro_deposit")
    files = sorted(glob.glob(os.path.join(d_dir, "*.csv")))
    if not files:
        return None
    a = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    cur_col, amt_col = "Änderung", "Saldo"
    looks_ok = cur_col in a.columns and a[cur_col].dropna().astype(str).str.fullmatch(r"[A-Z]{3}").mean() > 0.95
    if not looks_ok:
        issues.append({"Date": "", "Broker": "Degiro", "Symbol": "",
                       "Issue": "Account.csv layout not recognised: Degiro income/costs skipped"})
        return None
    a = a.assign(Date=pd.to_datetime(a["Datum"], format="%d/%m/%Y"), Cur=a[cur_col],
                 Amount=pd.to_numeric(a[amt_col], errors="coerce"))
    return a


def _degiro_cash_settlements(account):
    """'Barausgleich Kapitalmaßnahme' rows: cash paid for shares removed by a delisting or
    cash merger. Degiro books the share removal separately as a sale at price 0."""
    if account is None:
        return []
    m = account["Beschreibung"].astype(str).str.lower().str.contains("barausgleich kapitalmaßnahme")
    rows = account[m & account["Amount"].notna() & account["ISIN"].notna()]
    return [{"date": r.Date, "isin": r.ISIN, "currency": r.Cur, "amount": float(r.Amount)} for r in rows.itertuples()]


def _degiro_income(account, isin_mapping, fx, matched_settlements):
    if account is None:
        return []
    remaining = list(matched_settlements)   # each matched settlement is skipped once
    rows = []
    for i, r in account.iterrows():
        typ = _degiro_type(str(r["Beschreibung"]))
        if typ is None or pd.isna(r["Amount"]):
            continue
        sig = (r["Date"], r["ISIN"], float(r["Amount"]))
        if typ == "Corporate action cash" and sig in remaining:
            remaining.remove(sig)
            continue  # already added to the proceeds of the matching sale
        isin = r["ISIN"] if isinstance(r["ISIN"], str) else ""
        rows.append({"Date": r["Date"].date(), "Broker": "Degiro", "Type": typ,
                     "Symbol": isin_mapping.get(isin, r["Produkt"] if isinstance(r["Produkt"], str) else ""),
                     "Currency": r["Cur"], "Amount_local": float(r["Amount"]),
                     "Amount_CHF": float(r["Amount"]) * fx.rate(r["Cur"], r["Date"]),
                     "Description": str(r["Beschreibung"])[:120]})
    return rows


def _attach_settlements(events, settlements, issues):
    """Add each cash settlement to the zero-price Degiro sale of the same ISIN within 5 days.
    Returns the matched settlements; unmatched ones stay as income."""
    matched = []
    for s in settlements:
        cands = [e for e in events if e["kind"] == "trade" and e["broker"] == "Degiro" and e["id"] == s["isin"]
                 and e["qty"] < 0 and abs(e["local"]) < _EPS and "settlement" not in e
                 and abs((e["ts"] - s["date"]).days) <= 5]
        if not cands:
            continue
        e = min(cands, key=lambda x: abs((x["ts"] - s["date"]).days))
        if s["currency"] != e["currency"]:
            issues.append({"Date": s["date"].date(), "Broker": "Degiro", "Symbol": e["symbol"],
                           "Issue": f"cash settlement in {s['currency']} but trade in {e['currency']}: kept as income"})
            continue
        e["local"] += s["amount"]
        e["settlement"] = s["amount"]   # CHF side is added in build() at the trade's rate
        matched.append((s["date"], s["isin"], s["amount"]))
    return matched


def _replay_qty(evs, before=None):
    """Share count from trades and splits in date order (optionally only before a date)."""
    held = 0.0
    for x in sorted(evs, key=lambda x: x["ts"]):
        if before is not None and x["ts"] >= before:
            break
        held = held * x["ratio"] if x["kind"] == "split" else held + x["qty"]
    return held


def _missing_degiro_splits(events, get_splits, issues):
    """Split events for Degiro holdings whose split Degiro did not book as a buy/sell pair.
    get_splits(symbol) -> Series of split ratios indexed by date (e.g. yfinance)."""
    if get_splits is None:
        return []
    deg = [e for e in events if e["broker"] == "Degiro" and e.get("category") == "Stocks"]
    booked = {(e["id"], e["ts"].normalize()) for e in deg if e["kind"] == "split"}
    out = []
    for key in {e["id"] for e in deg}:
        evs = sorted([e for e in deg if e["id"] == key], key=lambda e: e["ts"])
        sym = evs[0]["symbol"]
        if sym == evs[0]["produkt"]:
            continue  # no ticker: cannot look up splits
        try:
            splits = get_splits(sym)
            items = [(pd.Timestamp(d), float(v)) for d, v in splits.items()] if splits is not None else []
        except Exception as ex:
            if _replay_qty(evs) > 1e-6:  # a missed split only matters for a position still open
                issues.append({"Date": "", "Broker": "Degiro", "Symbol": sym,
                               "Issue": f"split history lookup failed ({type(ex).__name__}): unbooked splits not checked"})
            continue
        for d, ratio in sorted(items):
            d = d.tz_localize(None).normalize() if d.tzinfo else d.normalize()
            if not ratio or ratio == 1 or d < evs[0]["ts"].normalize():
                continue
            # position before d, with booked and already inserted splits applied in order
            held = _replay_qty(evs + [s for s in out if s["id"] == key], before=d)
            if held < 1e-6:
                continue
            if any(k == key and abs((t - d).days) <= 10 for k, t in booked):
                continue  # Degiro booked it
            out.append({"kind": "split", "ts": d, "broker": "Degiro", "id": key, "ratio": float(ratio),
                        "currency": evs[0]["currency"], "produkt": evs[0]["produkt"], "symbol": sym,
                        "key": ("Degiro", key), "category": "Stocks"})
            issues.append({"Date": d.date(), "Broker": "Degiro", "Symbol": sym,
                           "Issue": f"split {ratio:g}:1 not booked by Degiro: applied from Yahoo split history"})
    return out


def _yahoo_splits(symbol):
    import logging
    import yfinance as yf
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # delisted tickers are expected here
    return yf.Ticker(symbol).splits


# ---------------------------------------------------------------- main entry

def build(input_base, output_base, isin_mapping, get_fx, read_section, map_symbols, verbose=True,
          get_splits=_yahoo_splits):
    """Compute and write the four pnl_*.csv files. Returns a dict of DataFrames."""
    issues = []
    events = _ib_events(input_base, read_section, map_symbols, issues) + _degiro_events(input_base, isin_mapping, issues)
    if not events:
        if verbose:
            print("ℹ️ No trades found: P&L files not written.")
        return {}
    events += _missing_degiro_splits(events, get_splits, issues)
    account = _degiro_account(input_base, issues)
    if account is not None:
        last_trade = max((e["ts"] for e in events if e["broker"] == "Degiro" and e["kind"] == "trade"), default=None)
        last_acc = account["Date"].max()
        if last_trade is not None and (last_trade - last_acc).days > 90:
            issues.append({"Date": last_acc.date(), "Broker": "Degiro", "Symbol": "",
                           "Issue": f"Account.csv ends {last_acc.date()} but Degiro trades run to {last_trade.date()}: "
                                    "later dividends/fees missing, re-export the account statement"})
    matched = _attach_settlements(events, _degiro_cash_settlements(account), issues)
    start = min(e["ts"] for e in events) - pd.Timedelta(days=10)
    fx = FxTable(get_fx, start)
    ledger = Ledger()

    events.sort(key=lambda e: (e["ts"], 0 if e["kind"] in ("split", "ca") else 1, e.get("old", ""), e.get("order", 0)))
    i = 0
    while i < len(events):
        e = events[i]
        if e["kind"] == "ca":
            j = i
            while j < len(events) and events[j]["kind"] == "ca" and events[j]["ts"] == e["ts"] and events[j]["old"] == e["old"]:
                j += 1
            _apply_ib_corporate_actions(events[i:j], ledger, fx)
            i = j
            continue
        ledger.register(e["key"], e["broker"], e["symbol"], e.get("category", "Stocks"), e["currency"])
        if e["kind"] == "split":
            ledger.split(e["key"], e["ratio"])
        elif e["kind"] == "manual":
            r = fx.rate(e["currency"], e["ts"])
            ledger.add_lot(e["key"], e["ts"], e["qty"], -e["cost"], -e["cost"] * r)
        elif e["broker"] == "IB":
            r = fx.rate(e["currency"], e["ts"])
            ledger.trade(e["key"], e["ts"], e["qty"], e["cash"], e["cash"] * r, r)
        else:
            r = e["fx"] if e["fx"] is not None else fx.rate(e["currency"], e["ts"])
            cash_local = e["local"] + (e["fee_chf"] / r if r else 0.0)   # fee converted to local
            cash_chf = e["chf"] + e["fee_chf"] + e.get("settlement", 0.0) * fx.rate(e["currency"], e["ts"])
            ledger.trade(e["key"], e["ts"], e["qty"], cash_local, cash_chf, r)
        i += 1

    income = _ib_income(input_base, read_section, map_symbols, fx) + _degiro_income(account, isin_mapping, fx, matched)
    for cur in sorted(fx.missing):
        issues.append({"Date": "", "Broker": "", "Symbol": "", "Issue": f"no {cur}/CHF rate: amounts in {cur} left without CHF value"})

    out = {
        "pnl_realised": pd.DataFrame(ledger.realised, columns=REALISED_COLUMNS),
        "pnl_open": ledger.open_positions(),
        "pnl_income": pd.DataFrame(income, columns=["Date", "Broker", "Type", "Symbol", "Currency",
                                                    "Amount_local", "Amount_CHF", "Description"]),
        "pnl_issues": pd.DataFrame(ledger.issues + issues, columns=["Date", "Broker", "Symbol", "Issue"]),
    }
    os.makedirs(output_base, exist_ok=True)
    for name, df in out.items():
        df.to_csv(os.path.join(output_base, f"{name}.csv"), index=False)
    if verbose:
        r = out["pnl_realised"]
        by = r.groupby(["Broker", "Category"])["Realized_CHF"].sum().round(0).to_dict() if not r.empty else {}
        inc = out["pnl_income"].groupby("Type")["Amount_CHF"].sum().round(0).to_dict()
        print(f"✅ P&L: realised CHF {by} | open positions {len(out['pnl_open'])} | "
              f"income/costs CHF {inc} | issues {len(out['pnl_issues'])}")
    return out


if __name__ == "__main__":
    import sys
    import degiro_IB as g

    persons = sys.argv[1:] or g.detect_persons(g.cwd)
    for p in persons:
        inp = os.path.join(g.cwd, "InputFiles", p)
        g._input_base = inp
        mapping = g._load_isin_mapping()
        print(f"--- {p}")
        build(inp, os.path.join(g.cwd, "datasets", p), mapping, g.get_exchange_rates,
              g.read_csv_with_identifier, g.map_ib_symbols)
