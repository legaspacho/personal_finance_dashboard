"""Build a demo data folder with synthetic data and start the dashboard on it.

The demo lives in ./demo (its own InputFiles/ and datasets/), so it never mixes with your
own data, and runs on port 8060 so it can run next to your own dashboard.
All names and amounts are made up. Stock prices are real (fetched from Yahoo by degiro_IB.py).

Usage:  py -3 make_demo.py                 build demo/ and start the dashboard on it
        py -3 make_demo.py --build-only    only build demo/
        py -3 make_demo.py --skip-prices   start without fetching prices (charts of the
                                           Investment tab stay empty on the first run)
Rebuilding deletes and recreates demo/ (only if it was created by this script).
"""
import csv
import os
import random
import shutil
import subprocess
import sys
from datetime import date, timedelta

import holidays

ROOT = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.join(ROOT, "demo")
MARKER = os.path.join(DEMO, ".demo_marker")
PERSON = "Person_1"
PORT = "8060"

TODAY = date.today()
START = date(TODAY.year - 1, 1, 1)          # two calendar years: last year and this year
END = TODAY - timedelta(days=1)
US_HOLIDAYS = holidays.US(years=range(START.year, END.year + 2))

NEON_COLS = ["Date", "Amount", "Original amount", "Original currency", "Exchange rate",
             "Description", "Subject", "Category", "Tags", "Wise", "Spaces"]
# approximate prices for the synthetic trades (USD); the dashboard values holdings at real prices
PRICES = {"VT": 120.0, "AAPL": 220.0, "MSFT": 420.0, "GOOGL": 175.0}
ISIN = {"VT": "US9220427424", "AAPL": "US0378331005", "MSFT": "US5949181045", "GOOGL": "US02079K3059"}


def days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def month_starts(start, end):
    d = date(start.year, start.month, 1)
    while d <= end:
        yield d
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def bank_rows(rng):
    """Neon-style transactions: (date, amount, original currency, description, category)."""
    rows = []
    for m in month_starts(START, END):
        def on(day):
            d = date(m.year, m.month, min(day, 28))
            return d if START <= d <= END else None
        fixed = [
            (25, 6500.0, "Lohn Musterfirma AG", "income"),
            (1, -1950.0, "Hausverwaltung Muster AG Miete", "housing"),
            (5, -59.9, "Swisscom (Schweiz) AG", "bills"),
            (10, -385.4, "Helsana Versicherungen AG", "insurance"),
            (3, -12.95, "Spotify AB", "entertainment"),
            (3, -17.9, "Netflix.com", "entertainment"),
            (27, -1000.0, "Interactive Brokers LLC", "transfers"),
        ]
        for day, amt, desc, cat in fixed:
            d = on(day)
            if d:
                rows.append((d, amt, "", desc, cat))
        if m.month in (3, 6, 9, 12):
            d = on(20)
            if d:
                rows.append((d, -2100.0, "", "Steueramt Zuerich", "taxes"))
    shops = [("Migros", 25, 120), ("Coop", 20, 110), ("Denner", 10, 60)]
    eat = [("Restaurant Bahnhof", 25, 90), ("Starbucks", 6, 15), ("Pizzeria Da Mario", 20, 70),
           ("Sushi Shin", 30, 80)]
    other = [("SBB CFF FFS", 4, 80, "transport"), ("Zalando", 40, 150, "shopping"),
             ("Decathlon", 20, 120, "sport"), ("Amavita Apotheke", 8, 45, "health"),
             ("Galaxus", 30, 300, "shopping"), ("Kiosk Seefeld", 3, 15, "shopping"),
             ("Velo Werkstatt Kreis 5", 40, 160, "transport"), ("Buchhandlung am Platz", 15, 45, "shopping")]
    for d in days(START, END):
        if d.weekday() in (1, 4, 5):
            name, lo, hi = rng.choice(shops)
            rows.append((d, -round(rng.uniform(lo, hi), 2), "", name, "groceries"))
        if rng.random() < 0.25:
            name, lo, hi = rng.choice(eat)
            rows.append((d, -round(rng.uniform(lo, hi), 2), "", name, "restaurants"))
        if rng.random() < 0.12:
            name, lo, hi, cat = rng.choice(other)
            rows.append((d, -round(rng.uniform(lo, hi), 2), "", name, cat))
    # holidays: flights and bookings, plus card payments abroad in EUR (counted as holidays)
    for year in range(START.year, END.year + 1):
        for (mo, da), (desc, amt) in zip([(4, 12), (7, 20), (10, 5)],
                                         [("easyJet", -210.0), ("Airbnb", -640.0), ("Booking.com", -420.0)]):
            d = date(year, mo, da)
            if START <= d <= END:
                rows.append((d, amt, "", desc, "travel"))
                for k in range(4):
                    dd = d + timedelta(days=10 + k)
                    if dd <= END:
                        rows.append((dd, -round(rng.uniform(20, 90), 2), "EUR", "E.Leclerc", "travel"))
    return sorted(rows)


def write_neon(folder, rows):
    for year in sorted({r[0].year for r in rows}):
        path = os.path.join(folder, f"{year}_account_statements.csv")
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter=";", quoting=csv.QUOTE_ALL)
            w.writerow(NEON_COLS)
            for d, amt, cur, desc, cat in rows:
                if d.year == year:
                    w.writerow([d.isoformat(), f"{amt:.2f}", "", cur, "", desc, "", cat, "", "no", "no"])


def write_ib(folder, rng):
    """One IB activity statement per year (<year>.csv) with the sections the code reads."""
    symbols = list(PRICES)
    by_year = {}
    for i, m in enumerate(month_starts(START, END)):
        dep = date(m.year, m.month, 28)
        if dep > END:
            continue
        y = by_year.setdefault(m.year, {"dep": [], "trades": [], "div": []})
        y["dep"].append(["CHF", dep.isoformat(), "Electronic Fund Transfer", "1000"])
        sym = symbols[i % len(symbols)]
        price = PRICES[sym] * (1 + 0.004 * i) * rng.uniform(0.97, 1.03)
        qty = max(1, int(1100 // price))
        t = dep + timedelta(days=3)
        while t.weekday() >= 5 or t in US_HOLIDAYS:      # US market closed
            t += timedelta(days=1)
        if t <= END:
            y["trades"].append(["Order", "Stocks", "USD", sym, f"{t.isoformat()}, 15:30:00", str(qty),
                                f"{price:.2f}", f"{price:.2f}", f"{-qty * price:.2f}", "-1", f"{qty * price + 1:.2f}",
                                "0", "0", "0", "O"])
        if m.month in (3, 6, 9, 12) and date(m.year, m.month, 25) <= END:
            y["div"].append(["USD", date(m.year, m.month, 25).isoformat(),
                             f"VT({ISIN['VT']}) Cash Dividend USD 0.45 per Share (Ordinary Dividend)", f"{4 * i + 5:.2f}"])
    for year, y in by_year.items():
        rows = [["Statement", "Header", "Field Name", "Field Value"],
                ["Statement", "Data", "Title", "Activity Statement"],
                ["Statement", "Data", "Period", f"January 1, {year} - December 31, {year}"],
                ["Trades", "Header", "DataDiscriminator", "Asset Category", "Currency", "Symbol", "Date/Time", "Quantity",
                 "T. Price", "C. Price", "Proceeds", "Comm/Fee", "Basis", "Realized P/L", "Realized P/L %", "MTM P/L", "Code"]]
        rows += [["Trades", "Data", *r] for r in y["trades"]]
        rows += [["Deposits & Withdrawals", "Header", "Currency", "Settle Date", "Description", "Amount"]]
        rows += [["Deposits & Withdrawals", "Data", *r] for r in y["dep"]]
        rows += [["Dividends", "Header", "Currency", "Date", "Description", "Amount"]]
        rows += [["Dividends", "Data", *r] for r in y["div"]]
        rows += [["Withholding Tax", "Header", "Currency", "Date", "Description", "Amount", "Code"]]
        rows += [["Withholding Tax", "Data", r[0], r[1], r[2].replace("Cash Dividend", "US Tax"),
                  f"{-0.15 * float(r[3]):.2f}", ""] for r in y["div"]]
        rows += [["Cash Report", "Header", "Currency Summary", "Currency", "Total", "Securities", "Futures", ""],
                 ["Cash Report", "Data", "Ending Settled Cash", "Base Currency Summary", "850.00", "850.00", "0", ""]]
        with open(os.path.join(folder, f"{year}.csv"), "w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(rows)


def build():
    if os.path.exists(DEMO):
        if not os.path.exists(MARKER):
            print(f"{DEMO} exists and was not created by make_demo.py: not touching it.")
            return False
        shutil.rmtree(DEMO)
    os.makedirs(DEMO)
    open(MARKER, "w").write("created by make_demo.py; safe to delete\n")
    # folders, templates and starter flags, exactly as a new user gets them
    subprocess.check_call([sys.executable, "-c", "import main_pandas_exceptions"], cwd=DEMO,
                          env=dict(os.environ, PYTHONPATH=ROOT), stdout=subprocess.DEVNULL)
    p = os.path.join(DEMO, "InputFiles", PERSON)
    rng = random.Random(42)
    rows = bank_rows(rng)
    write_neon(os.path.join(p, "neon"), rows)
    write_ib(os.path.join(p, "IB"), rng)
    init = os.path.join(p, "Initialisation")
    head = "Date,Amount,Original amount,Original currency,Exchange rate,Description,Subject,Category,Tags,Wise,Spaces,category\n"
    start_txt = START.strftime("%d/%m/%Y")
    before = (START - timedelta(days=1)).strftime("%d/%m/%Y")
    open(os.path.join(init, "bank_init.csv"), "w").write(
        head + f"{start_txt},,,,,Start Date Dashboard,,,,,,\n{before},12000,,,,salary,,salary,,no,no,salary\n")
    open(os.path.join(init, "pillar2a.csv"), "w").write(head + f"{start_txt},450,,,,pillar2a,,taxes,,,,pillar2a\n")
    print(f"Demo built in {DEMO}: {len(rows)} bank transactions {START} to {END}, IB statements "
          f"{', '.join(sorted(f for f in os.listdir(os.path.join(p, 'IB')) if f[:4].isdigit()))}")
    return True


def main():
    args = sys.argv[1:]
    unknown = set(args) - {"--build-only", "--skip-prices", "--no-browser"}
    if unknown:
        print(__doc__)
        print(f"Unknown option(s): {' '.join(sorted(unknown))}")
        return 2
    if not build():
        return 1
    if "--build-only" in args:
        print(f"Start it with:  py -3 run.py --data demo   (set PORT={PORT} to run next to your own dashboard)")
        return 0
    passthrough = [a for a in args if a in ("--skip-prices", "--no-browser")]
    return subprocess.call([sys.executable, os.path.join(ROOT, "run.py"), "--data", DEMO, *passthrough],
                           env=dict(os.environ, PORT=os.environ.get("PORT", PORT)))


if __name__ == "__main__":
    sys.exit(main())
