"""Start the dashboard in one step: check the setup, update stock prices, launch the app.

Usage:  py -3 run.py                  check -> degiro_IB.py (if broker files) -> overview_free.py
        py -3 run.py --skip-prices    do not run degiro_IB.py (faster, uses the last prices)
        py -3 run.py --force          continue even if check_setup.py reports a FAIL
        py -3 run.py --no-browser     do not open the browser
        py -3 run.py --data DIR       use another data folder (InputFiles/, datasets/), e.g. demo
On Windows you can also double-click run.bat.
"""
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))   # code folder
DATA = ROOT                                         # data folder, see --data
URL = f"http://127.0.0.1:{os.getenv('PORT', '8050')}"   # Dash also reads PORT


def is_up():
    try:
        urllib.request.urlopen(URL, timeout=2)
        return True
    except Exception:
        return False


def step(title):
    print(f"\n{'=' * 60}\n{title}\n{'=' * 60}", flush=True)


def run(script, *args):
    """Run a project script with the same Python, from the data folder (the scripts use the cwd)."""
    return subprocess.call([sys.executable, os.path.join(ROOT, script), *args], cwd=DATA)


def has_broker_files():
    base = os.path.join(DATA, "InputFiles")
    if not os.path.isdir(base):
        return False
    skip = {"manual_stock_additions.csv", "isin_to_ticker.csv"}
    for person in os.listdir(base):
        for sub in ("IB", "Degiro"):
            folder = os.path.join(base, person, sub)
            if os.path.isdir(folder) and any(f.endswith(".csv") and f not in skip for f in os.listdir(folder)):
                return True
    return False


def open_browser_when_ready(timeout_s=600):
    """The dashboard first processes the bank data, so wait until it answers before opening it."""
    end = time.time() + timeout_s
    while time.time() < end:
        if is_up():
            webbrowser.open(URL)
            return
        time.sleep(2)


def main():
    global DATA
    argv = sys.argv[1:]
    if "--data" in argv:
        i = argv.index("--data")
        if i + 1 >= len(argv) or not os.path.isdir(argv[i + 1]):
            print("--data needs an existing folder")
            return 2
        DATA = os.path.abspath(argv[i + 1])
        del argv[i:i + 2]
    args = set(argv)
    unknown = args - {"--skip-prices", "--force", "--no-browser"}
    if unknown:
        print(__doc__)
        print(f"Unknown option(s): {' '.join(sorted(unknown))}")
        return 2
    if is_up():
        print(f"A dashboard is already running at {URL}.\n"
              "Close its window (or press Ctrl+C in it) and run again, or open the address in your browser.")
        return 1

    step("1/3 Checking the setup (check_setup.py)")
    if run("check_setup.py", "--data", DATA) != 0 and "--force" not in args:
        print("\nStopped: fix the FAIL items above, then run again (or use --force to continue anyway).")
        return 1

    if "--skip-prices" in args:
        step("2/3 Stock prices: skipped (--skip-prices)")
    elif not has_broker_files():
        step("2/3 Stock prices: skipped (no IB or Degiro files)")
    else:
        step("2/3 Updating stock prices (degiro_IB.py, about a minute)")
        if run("degiro_IB.py") != 0:
            print("\ndegiro_IB.py failed (see above). The dashboard will use the last saved prices.")

    step(f"3/3 Starting the dashboard (overview_free.py) at {URL}  -  press Ctrl+C to stop")
    if "--no-browser" not in args:
        threading.Thread(target=open_browser_when_ready, daemon=True).start()
    try:
        return run("overview_free.py")
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
