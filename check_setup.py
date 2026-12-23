"""Check the dashboard setup and explain how to fix each problem.

Read-only: this script never creates or changes files.
Usage:  py -3 check_setup.py               (all checks)
        py -3 check_setup.py --offline     (skip the Yahoo Finance check)
        py -3 check_setup.py --data DIR    (check another data folder, e.g. demo)
Exit code 1 if a problem would stop the pipeline (FAIL), 0 otherwise.
"""
import importlib.metadata as md
import importlib.util
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))   # code folder (requirements.txt)
DATA = ROOT                                         # data folder (InputFiles/, datasets/), see --data
INPUT = os.path.join(DATA, "InputFiles")
BANK_DIRS = ["neon", "ZKB", "swisscard", "Postfinance"]
REQUIRED_DIRS = ["neon", "swisscard", "Degiro", "Degiro_deposit", "IB",
                 "Postfinance", "ZKB", "Flags", "Initialisation", "Exception_csv"]
FLAG_FILES = ["flag_clothes", "flag_drop_row", "flag_entertainment", "flag_food",
              "flag_health", "flag_holidays", "flag_house", "flag_insurance",
              "flag_investments", "flag_other", "flag_pillar2a", "flag_pirates",
              "flag_restaurant", "flag_salary", "flag_sport", "flag_subscriptions", "flag_taxes",
              "flag_transportation", "flag_twint"]
EXCEPTION_COLS = ["description_substring", "amount_min", "amount_max", "year_condition",
                  "year_min", "year_max", "month_condition", "month_min", "month_max",
                  "date_min", "date_max", "new_description", "new_category", "new_month",
                  "new_year", "subject", "category"]
TEMPLATE_BANK_INIT = [("01/10/2021", "Start Date Dashboard"), ("30/09/2021", "salary")]


class Report:
    def __init__(self):
        self.n = {"OK": 0, "WARN": 0, "FAIL": 0}

    def section(self, title):
        print(f"\n== {title}")

    def _p(self, level, msg, fix=None):
        self.n[level] += 1
        print(f"  [{level:<4}] {msg}")
        if fix:
            print(f"         fix: {fix}")

    def ok(self, msg):
        self._p("OK", msg)

    def warn(self, msg, fix=None):
        self._p("WARN", msg, fix)

    def fail(self, msg, fix=None):
        self._p("FAIL", msg, fix)


def files_in(folder, exts=None):
    if not os.path.isdir(folder):
        return []
    out = [f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f)) and f != ".gitkeep"]
    return [f for f in out if exts is None or os.path.splitext(f)[1].lower() in exts]


def check_python(r):
    r.section("Python and packages")
    v = sys.version_info
    if v < (3, 11):
        r.fail(f"Python {v.major}.{v.minor} found; the pinned numpy needs 3.11 or newer",
               "install Python 3.11+ and run the scripts with it (py -3.11 ...)")
    else:
        r.ok(f"Python {v.major}.{v.minor}.{v.micro}")
    req = os.path.join(ROOT, "requirements.txt")
    if not os.path.exists(req):
        r.warn("requirements.txt not found, package versions not checked")
        return
    missing, other = [], []
    for line in open(req, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if "==" not in line:
            continue
        name, want = line.split("==", 1)
        try:
            have = md.version(name)
        except md.PackageNotFoundError:
            missing.append(name)
            continue
        if have != want:
            other.append(f"{name} {have} (pinned {want})")
    if missing:
        r.fail(f"missing packages: {', '.join(missing)}", "py -3 -m pip install -r requirements.txt")
    else:
        r.ok("all packages from requirements.txt are installed")
    if other:
        r.warn("installed versions differ from requirements.txt: " + "; ".join(other),
               "usually fine; if something breaks, py -3 -m pip install -r requirements.txt")


def detect_persons():
    """Same rule as main_pandas_exceptions.detect_persons."""
    persons = []
    for name in sorted(os.listdir(INPUT)):
        folder = os.path.join(INPUT, name)
        if os.path.isdir(folder) and name not in ("example_data", "COMMON"):
            if os.path.isdir(os.path.join(folder, "Flags")) or os.path.isdir(os.path.join(folder, "Initialisation")):
                persons.append(name)
    return persons


def check_dates(r, label, values, fmt):
    bad = []
    for v in values:
        try:
            datetime.strptime(str(v).strip(), fmt)
        except ValueError:
            bad.append(str(v))
    if bad:
        r.fail(f"{label}: dates not in {fmt.replace('%d', 'DD').replace('%m', 'MM').replace('%Y', 'YYYY')}: {bad[:3]}",
               f"write dates as {datetime(2024, 1, 31).strftime(fmt)}")
    return not bad


def check_init(r, pdir, has_bank, has_postfinance):
    import pandas as pd
    init = os.path.join(pdir, "Initialisation")
    p = os.path.join(init, "bank_init.csv")
    if not os.path.exists(p):
        if has_bank:
            r.warn("Initialisation/bank_init.csv missing: no start date or starting balances",
                   "copy InputFiles/example_data/bank_init.csv and set your start date and balances")
    else:
        try:
            df = pd.read_csv(p, dtype=str)
        except Exception as e:
            r.fail(f"bank_init.csv cannot be read: {e}")
            df = None
        if df is not None:
            miss = [c for c in ("Date", "Amount", "Description") if c not in df.columns]
            if miss:
                r.fail(f"bank_init.csv lacks columns {miss}", "start from InputFiles/example_data/bank_init.csv")
            elif not (df["Description"] == "Start Date Dashboard").any():
                r.fail("bank_init.csv has no 'Start Date Dashboard' row (the pipeline crashes without it)",
                       "add a row: <DD/MM/YYYY>,,,,,Start Date Dashboard,,,,,,")
            elif check_dates(r, "bank_init.csv", df["Date"].dropna(), "%d/%m/%Y"):
                rows = list(zip(df["Date"].str.strip(), df["Description"].str.strip()))
                if rows == TEMPLATE_BANK_INIT:
                    r.warn("bank_init.csv still holds the template values (salary 5000 on 30/09/2021)",
                           "set the start date and your real balances on that date")
                else:
                    start = df.loc[df["Description"] == "Start Date Dashboard", "Date"].iloc[0]
                    r.ok(f"bank_init.csv: start date {start}, {len(df) - 1} balance rows")
    for name in ("taxes_init.csv", "pillar2a.csv"):
        p = os.path.join(init, name)
        if os.path.exists(p):
            try:
                df = pd.read_csv(p, dtype=str)
                if "Date" in df.columns and len(df):
                    check_dates(r, name, df["Date"].dropna(), "%d/%m/%Y")
            except Exception as e:
                r.fail(f"{name} cannot be read: {e}")
    p = os.path.join(init, "personal_config.csv")
    if os.path.exists(p):
        try:
            cfg = dict(pd.read_csv(p, dtype=str).values)
        except Exception as e:
            r.fail(f"personal_config.csv cannot be read: {e}", "it needs two columns: key,value")
            cfg = {}
        phone = str(cfg.get("phone_number", "")).strip()
        if has_postfinance and phone in ("", "nan", "YOUR_PHONE_NUMBER"):
            r.warn("personal_config.csv: phone_number not set; PostFinance TWINT lines cannot be parsed",
                   "set phone_number exactly as it appears in your PostFinance TWINT descriptions")
        d = cfg.get("drop_row_start_date")
        if d:
            check_dates(r, "personal_config.csv drop_row_start_date", [d], "%Y-%m-%d")


def check_flags(r, pdir):
    import pandas as pd
    fdir = os.path.join(pdir, "Flags")
    missing = [f for f in FLAG_FILES if not os.path.exists(os.path.join(fdir, f + ".csv"))]
    if missing:
        if len(missing) == len(FLAG_FILES):
            r.fail("all flag files are missing: nothing can be categorised",
                   "copy them from InputFiles/example_data/Flags/")
        else:
            r.warn(f"missing flag files (treated as empty): {missing}",
                   "copy them from InputFiles/example_data/Flags/ to use the starter keywords")
    empty, total, problems = [], 0, 0
    for f in FLAG_FILES:
        p = os.path.join(fdir, f + ".csv")
        if f in missing:
            continue
        try:
            items = pd.read_csv(p, header=None)[0].dropna().astype(str).str.strip().tolist()
        except pd.errors.EmptyDataError:
            items = []
        except Exception as e:
            problems += 1
            msg = " ".join(str(e).split())
            m = re.search(r"line (\d+)", msg)
            where = f" (line {m.group(1)})" if m else ""
            r.fail(f"{f}.csv cannot be read{where}: {msg}",
                   "a line probably contains a comma; flags are one keyword per line, without commas")
            continue
        total += len(items)
        if not items:
            empty.append(f)
        for it in items:
            if it.lower().startswith("re:"):
                try:
                    re.compile(it[3:])
                except re.error as e:
                    problems += 1
                    r.fail(f"{f}.csv: invalid regex '{it}': {e}")
    if len(missing) < len(FLAG_FILES) and not problems:
        r.ok(f"{len(FLAG_FILES)} flag files, {total} keywords" + (f" (empty: {', '.join(empty)})" if empty else ""))
    report = os.path.join(pdir, "Exception_csv", "unmatched_descriptions.csv")
    if os.path.exists(report):
        try:
            n = len(pd.read_csv(report))
            if n:
                r.ok(f"{n} uncategorised description patterns listed in Exception_csv/unmatched_descriptions.csv")
        except Exception:
            pass


def check_exceptions(r, pdir):
    import pandas as pd
    p = os.path.join(pdir, "Exception_csv", "categorization_exceptions.csv")
    if not os.path.exists(p):
        return
    try:
        cols = [c.strip() for c in pd.read_csv(p, nrows=0).columns]
    except Exception as e:
        r.fail(f"categorization_exceptions.csv cannot be read: {e}")
        return
    miss = [c for c in EXCEPTION_COLS if c not in cols]
    if miss:
        r.fail(f"categorization_exceptions.csv lacks columns {miss}",
               "keep the header from InputFiles/example_data/categorization_exceptions.csv")


def check_brokers(r, pdir):
    import pandas as pd
    ib = [f for f in files_in(os.path.join(pdir, "IB"), {".csv"}) if f != "manual_stock_additions.csv"]
    nav = [f for f in ib if f.startswith("IB_AssetClass_")]
    trades = [f for f in ib if f not in nav]
    if trades:
        years = [f for f in trades if re.fullmatch(r"\d{4}\.csv", f)]
        r.ok(f"IB: {len(trades)} activity statement(s), {len(nav)} AssetClass (NAV) file(s)")
        if not years:
            r.warn("IB: no statement named <year>.csv; the cash balance is read from the newest one and will be 0",
                   "name IB activity statements by year, e.g. 2025.csv")
        if not nav:
            r.warn("IB: no IB_AssetClass_*.csv; daily NAV and cash history are not available")
    degiro = [f for f in files_in(os.path.join(pdir, "Degiro"), {".csv"}) if f != "isin_to_ticker.csv"]
    if degiro:
        r.ok(f"Degiro: {len(degiro)} file(s)")
        m = os.path.join(pdir, "Degiro", "isin_to_ticker.csv")
        try:
            n = len(pd.read_csv(m)) if os.path.exists(m) else 0
        except Exception:
            n = 0
        if n == 0:
            r.warn("Degiro: isin_to_ticker.csv is empty; Degiro ISINs cannot be matched to Yahoo tickers",
                   "add one row per ISIN: ISIN,Symbol (e.g. US0378331005,AAPL)")
    return bool(trades or degiro)


def check_person(r, name):
    pdir = os.path.join(INPUT, name)
    r.section(f"Person: {name}")
    missing = [d for d in REQUIRED_DIRS if not os.path.isdir(os.path.join(pdir, d))]
    if missing:
        r.fail(f"missing folders (the pipeline crashes on them): {missing}",
               f"create them under InputFiles/{name}/ (same layout as Person_1)")
    counts = {d: files_in(os.path.join(pdir, d), {".csv", ".xml"}) for d in BANK_DIRS}
    for d in BANK_DIRS:
        other = [f for f in files_in(os.path.join(pdir, d)) if f not in counts[d]]
        if other:
            r.warn(f"{d}: ignored files (only .csv{'/.xml' if d == 'Postfinance' else ''} are read): {other[:3]}")
    xml = [f for f in counts["Postfinance"] if f.lower().endswith(".xml")]
    if xml:
        r.fail(f"Postfinance: XML import is currently broken ({len(xml)} .xml file(s))",
               "export PostFinance as CSV instead, or remove the .xml files")
    found = {d: len(v) for d, v in counts.items() if v}
    if found:
        r.ok("bank files: " + ", ".join(f"{d} {n}" for d, n in found.items()))
    else:
        r.warn("no bank files: the Finance tab will be empty for this person",
               f"export statements as CSV into InputFiles/{name}/<bank>/ (neon, ZKB, swisscard, Postfinance)")
    has_brokers = check_brokers(r, pdir)
    check_init(r, pdir, bool(found), bool(counts["Postfinance"]))
    check_flags(r, pdir)
    check_exceptions(r, pdir)
    return bool(found), has_brokers


def check_yahoo(r):
    r.section("Yahoo Finance (stock prices)")
    corp = os.path.join(os.path.expanduser("~"), ".certs", "ca-bundle-corp.pem")
    if os.path.exists(corp):
        os.environ.setdefault("CURL_CA_BUNDLE", corp)  # same as degiro_IB.py
    try:
        import yfinance as yf
        h = yf.Ticker("VT").history(period="5d")
    except Exception as e:
        msg = str(e)
        if "certificate" in msg.lower() or "ssl" in msg.lower():
            r.fail("Yahoo blocked by an SSL error (typical behind a company SSL-inspection proxy)",
                   "build ~/.certs/ca-bundle-corp.pem (certifi + company root CA); see ReadMe.md")
        else:
            r.fail(f"Yahoo request failed: {msg[:150]}")
        return
    if h.empty:
        r.warn("Yahoo returned no prices for VT", "retry later; if it persists: py -3 -m pip install -U yfinance")
    else:
        r.ok(f"Yahoo reachable (VT last close {h.index[-1].date()})")


def main():
    global DATA, INPUT
    offline = "--offline" in sys.argv
    if "--data" in sys.argv:
        i = sys.argv.index("--data")
        if i + 1 >= len(sys.argv):
            print("--data needs a folder")
            return 2
        DATA = os.path.abspath(sys.argv[i + 1])
        INPUT = os.path.join(DATA, "InputFiles")
    r = Report()
    print(f"Setup check for {DATA}")
    check_python(r)
    if importlib.util.find_spec("pandas") is None:
        print("\npandas is missing, cannot check data files. Run: py -3 -m pip install -r requirements.txt")
        return 1
    if not os.path.isdir(INPUT):
        r.section("Folders")
        r.fail("InputFiles/ not found", "run py -3 overview_free.py once; it creates the folders and templates")
        return 1
    persons = detect_persons()
    if not persons:
        r.section("Folders")
        r.fail("no person folders under InputFiles/", "run py -3 overview_free.py once to create InputFiles/Person_1/")
        return 1
    any_brokers = False
    for p in persons:
        _, b = check_person(r, p)
        any_brokers |= b
    common = os.path.join(INPUT, "COMMON")
    if os.path.isdir(common) and any(files_in(os.path.join(common, d), {".csv", ".xml"}) for d in BANK_DIRS + ["IB", "Degiro"]):
        _, b = check_person(r, "COMMON")
        any_brokers |= b
    if not offline:
        check_yahoo(r)
    ds = os.path.join(DATA, "datasets")
    r.section("Summary")
    print(f"  {r.n['OK']} OK, {r.n['WARN']} warnings, {r.n['FAIL']} failures")
    if r.n["FAIL"]:
        print("  Fix the FAIL items first; they stop the pipeline.")
    else:
        steps = []
        if any_brokers and not any(os.path.exists(os.path.join(ds, p, "IB_degiro.csv")) for p in persons):
            steps.append("py -3 degiro_IB.py   (fetch stock prices, ~1 minute)")
        steps.append("py -3 overview_free.py   (then open http://127.0.0.1:8050)")
        print("  Next: " + "\n        ".join(steps))
    return 1 if r.n["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
