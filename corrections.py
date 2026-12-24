"""Manual date corrections: move one transaction to another month (optionally another category)
by appending a pinned rule to Exception_csv/categorization_exceptions.csv.

Typical use: you paid for a holiday in March and friends paid you back in April. Moving the
refunds (or the payment) to the same month gives a clean net per month.

Safety design (the file drives your whole categorisation):
- A rule is pinned to one transaction: exact description, amount +/- 0.005 CHF, exact date.
- dry_run() runs the real pipeline twice on temporary copies of the person's input folder
  (current rules vs current rules + the new one) and accepts the rule only if exactly that one
  transaction moves to the target month and nothing else changes.
- save_rule() only appends one line, after a timestamped backup, and only if the rules file
  is byte-identical to the one the dry run used.
Rules are applied in file order and the first matching rule wins, so a transaction that an
older rule already matches cannot be moved by a new rule; the dry run detects this.
"""
import csv
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from datetime import datetime

import pandas as pd

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
RULES_REL = os.path.join("Exception_csv", "categorization_exceptions.csv")
# Columns compared row by row: KEY_COLS identify a transaction as the dashboard shows it; the dry run
# also compares fix_variable and the display Description (both runs use PYTHONHASHSEED=0).
KEY_COLS = ["year", "month", "day", "category", "Amount", "Description_original"]
DIFF_COLS = KEY_COLS + ["fix_variable", "Description"]
_dry_run_lock = threading.Lock()
_save_lock = threading.Lock()


def rules_path(person_dir):
    return os.path.join(person_dir, RULES_REL)


def file_hash(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def inputs_hash(person_dir):
    """Hash of all input files of a person (bank exports, flags, rules...), excluding files that
    the pipeline or save_rule write themselves (unmatched report, backups)."""
    h = hashlib.sha256()
    for base, dirs, files in os.walk(person_dir):
        dirs.sort()
        for f in sorted(files):
            if f == "unmatched_descriptions.csv" or f.endswith(".bak"):
                continue
            p = os.path.join(base, f)
            h.update(os.path.relpath(p, person_dir).encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def load_transactions(cwd, person):
    """Transactions as shown in the dashboard (datasets/<person>/spent_all.csv)."""
    p = os.path.join(cwd, "datasets", person, "spent_all.csv")
    if not os.path.exists(p):
        return pd.DataFrame(columns=KEY_COLS)
    d = pd.read_csv(p)
    d["date"] = pd.to_datetime(dict(year=d["year"], month=d["month"], day=d["day"]), errors="coerce").dt.strftime("%Y-%m-%d")
    d["Description_original"] = d["Description_original"].astype(str)
    return d


def existing_date_rules(person_dir):
    """Rules that move a date (new_month / new_year) or rename (new_description), in file order."""
    p = rules_path(person_dir)
    if not os.path.exists(p):
        return []
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    df.columns = [c.strip() for c in df.columns]
    df.insert(0, "line", range(2, len(df) + 2))
    mv = df[(df.get("new_month", "") != "") | (df.get("new_year", "") != "") | (df.get("new_description", "") != "")]
    return mv.to_dict("records")


def rules_with_text(person_dir, text):
    """Line numbers (as in a spreadsheet, header = 1) of existing rules whose text occurs in `text`."""
    p = rules_path(person_dir)
    if not os.path.exists(p) or not text:
        return []
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    t = str(text).lower()
    return [i + 2 for i, sub in enumerate(df["description_substring"]) if sub.strip() and sub.strip().lower() in t]


def _older_rule_hint(cwd, person, text):
    lines = rules_with_text(os.path.join(cwd, "InputFiles", person), text)
    if not lines:
        return " Most likely an older rule in the file already matches this transaction (the first matching rule wins)."
    return (f" An older rule already matches it (the first matching rule wins): line(s) {', '.join(map(str, lines[:5]))} "
            "of categorization_exceptions.csv. Edit that rule in the file instead.")


def build_rule(tx, target_year, target_month, new_category=None, memo=""):
    """Rule dict for one transaction, or (None, error)."""
    try:
        y0, m0, d0 = int(tx["year"]), int(tx["month"]), int(tx["day"])
        amount = float(tx["Amount"])
        desc = str(tx["Description_original"]).strip()
        ty, tm = int(target_year), int(target_month)
    except (KeyError, TypeError, ValueError):
        return None, "Select a transaction and a target month."
    if not desc or desc.lower() == "nan":
        return None, "This transaction has no description; it cannot be pinned safely."
    if not (2000 <= ty <= 2100 and 1 <= tm <= 12):
        return None, "Invalid target month."
    category = (new_category or "").strip()
    if (ty, tm) == (y0, m0) and not category:
        return None, "The target month is the transaction's current month."
    if any(ch in (memo or "") for ch in "\r\n"):
        return None, "The memo cannot contain line breaks."
    rule = {
        "description_substring": desc,
        "amount_min": f"{amount - 0.005:.3f}", "amount_max": f"{amount + 0.005:.3f}",
        "date_min": f"{d0:02d}/{m0:02d}/{y0}", "date_max": f"{d0:02d}/{m0:02d}/{y0}",
        # only a real move sets new_month/new_year (the pipeline then puts it on the 1st of that month)
        "new_month": str(tm) if (ty, tm) != (y0, m0) else "", "new_year": str(ty) if (ty, tm) != (y0, m0) else "",
        "new_category": category,
        "memo": (memo or "").strip() or f"moved from {y0}-{m0:02d} (dashboard)",
    }
    return rule, None


def rule_line(person_dir, rule):
    """The exact CSV line (with the file's newline) that save_rule appends."""
    p = rules_path(person_dir)
    raw = open(p, "rb").read()
    nl = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8-sig").splitlines()
    if not lines or "description_substring" not in lines[0]:
        raise ValueError(f"{RULES_REL} has no header line")
    header = next(csv.reader([lines[0]]))
    values = []
    for h in header:
        key = h.strip().lower()
        values.append(rule.get("memo", "") if key == "memo" else rule.get(h.strip(), ""))
    buf = io.StringIO()
    csv.writer(buf, lineterminator=nl).writerow(values)
    return buf.getvalue(), raw, nl


def _append(person_dir, rule):
    line, raw, nl = rule_line(person_dir, rule)
    with open(rules_path(person_dir), "ab") as fh:
        if raw and not raw.endswith((b"\n", b"\r")):
            fh.write(nl.encode())
        fh.write(line.encode("utf-8"))
    return line


def _run_pipeline(root, person):
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8")
    code = ("import sys, os; sys.path.insert(0, sys.argv[1]); import main_pandas_exceptions as m; "
            "m._process_person(os.getcwd(), sys.argv[2])")
    return subprocess.Popen([sys.executable, "-c", code, CODE_DIR, person], cwd=root, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")


def _keys(df, cols=KEY_COLS):
    d = df[cols].copy()
    d["Amount"] = d["Amount"].round(2)
    return Counter(map(tuple, d.astype(str).values.tolist()))


def dry_run(cwd, person, tx, rule):
    """Run the pipeline on copies with and without the rule. Returns a dict with ok, message,
    the hash of the rules file used, and month totals before/after."""
    if not _dry_run_lock.acquire(blocking=False):
        return {"ok": False, "message": "Another preview is running; try again in a moment."}
    roots = []
    try:
        src = os.path.join(cwd, "InputFiles", person)
        if not os.path.exists(rules_path(src)):
            return {"ok": False, "message": f"{RULES_REL} does not exist for {person}."}
        used_hash = file_hash(rules_path(src))
        used_inputs = inputs_hash(src)
        try:
            rule_line(src, rule)
        except ValueError as e:
            return {"ok": False, "message": str(e)}
        for _ in range(2):
            r = tempfile.mkdtemp(prefix="dash_dryrun_")
            roots.append(r)
            shutil.copytree(src, os.path.join(r, "InputFiles", person))
        if file_hash(rules_path(os.path.join(roots[0], "InputFiles", person))) != used_hash:
            return {"ok": False, "message": "The rules file changed while copying; try again."}
        _append(os.path.join(roots[1], "InputFiles", person), rule)
        procs = [_run_pipeline(r, person) for r in roots]
        errs = [p.communicate()[1] for p in procs]
        outs = [os.path.join(r, "datasets", person, "spent_all.csv") for r in roots]
        for label, p, e, o in zip(("current rules", "with the new rule"), procs, errs, outs):
            if p.returncode != 0 or not os.path.exists(o):
                tail = (e or "").strip().splitlines()[-1:] or ["no output"]
                return {"ok": False, "message": f"The pipeline failed ({label}): {tail[0][:200]}"}
        base, cand = pd.read_csv(outs[0]), pd.read_csv(outs[1])
        kb, kc = _keys(base, DIFF_COLS), _keys(cand, DIFF_COLS)
        removed, added = kb - kc, kc - kb
        desc = str(tx["Description_original"])
        amt = f"{round(float(tx['Amount']), 2)}"
        exp_cat = rule["new_category"] or str(tx["category"])
        problems = []
        if sum(removed.values()) != 1 or sum(added.values()) != 1:
            problems.append(f"{sum(removed.values())} row(s) left and {sum(added.values())} row(s) appeared (expected 1 and 1)")
        else:
            r_old = dict(zip(DIFF_COLS, next(iter(removed))))
            r_new = dict(zip(DIFF_COLS, next(iter(added))))
            src = (str(int(tx["year"])), str(int(tx["month"])), str(int(tx["day"])), amt, desc)
            if (r_old["year"], r_old["month"], r_old["day"], r_old["Amount"], r_old["Description_original"]) != src:
                problems.append("the row that moved is not the selected transaction")
            # a moved transaction lands on the 1st of the target month; a category-only rule keeps the date
            moves = bool(rule["new_month"])
            exp = ((rule["new_year"], rule["new_month"], "1") if moves
                   else (str(int(tx["year"])), str(int(tx["month"])), str(int(tx["day"]))))
            if (r_new["year"], r_new["month"], r_new["day"], r_new["Amount"], r_new["Description_original"]) != (*exp, amt, desc):
                problems.append("the moved row did not land in the target month")
            if r_new["category"] != exp_cat:
                problems.append(f"category after the move is {r_new['category']}, expected {exp_cat}")
            if r_new["Description"] != r_old["Description"]:
                problems.append("the displayed description changed")
        if abs(base["Amount"].sum() - cand["Amount"].sum()) > 0.005:
            problems.append("the total of all transactions changed")
        if problems:
            hint = "" if sum(added.values()) else _older_rule_hint(cwd, person, tx["Description_original"])
            return {"ok": False, "message": "Rule rejected: " + "; ".join(problems) + "." + hint}

        def month_net(df, y, m):
            return round(float(df[(df["year"] == y) & (df["month"] == m)]["Amount"].sum()), 2)
        y0, m0 = int(tx["year"]), int(tx["month"])
        ty, tm = (int(rule["new_year"]), int(rule["new_month"])) if rule["new_month"] else (y0, m0)
        months = [(y0, m0)] + ([(ty, tm)] if (ty, tm) != (y0, m0) else [])
        current = load_transactions(cwd, person)
        stale = _keys(current) != _keys(base) if not current.empty else False
        # Other transactions with the same text (any date): the rule only stays unique through
        # its exact date and amount, so say so (a later export could add a look-alike row).
        siblings = int(base["Description_original"].astype(str).str.lower().str.contains(desc.lower(), regex=False).sum()) - 1
        if inputs_hash(os.path.join(cwd, "InputFiles", person)) != used_inputs:
            return {"ok": False, "message": "Your input files changed during the preview; run it again."}
        return {"ok": True, "rules_hash": used_hash, "inputs_hash": used_inputs,
                "months": [{"month": f"{y}-{m:02d}", "net_before": month_net(base, y, m), "net_after": month_net(cand, y, m)}
                           for y, m in months],
                "siblings": siblings,
                "message": "Dry run OK: exactly this transaction moves, nothing else changes."
                           + (f" {siblings} other transaction(s) contain the same text; the rule is pinned to this exact"
                              " date and amount." if siblings > 0 else "")
                           + (" Note: the dashboard data is older than your current files (click Reload data later);"
                              " the preview uses the current files." if stale else "")}
    finally:
        for r in roots:
            shutil.rmtree(r, ignore_errors=True)
        _dry_run_lock.release()


def save_rule(person_dir, rule, rules_hash, inputs_hash_=None):
    """Append the rule if the rules file is unchanged since the dry run. Returns (ok, message)."""
    p = rules_path(person_dir)
    if not _save_lock.acquire(blocking=False):
        return False, "A save is already running."
    try:
        if not os.path.exists(p):
            return False, f"{RULES_REL} does not exist."
        if file_hash(p) != rules_hash:
            return False, "The rules file changed since the preview (or the rule was already saved). Run the preview again."
        if inputs_hash_ is not None and inputs_hash(person_dir) != inputs_hash_:
            return False, "Your input files (bank exports or flags) changed since the preview. Run the preview again."
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = f"{p}.{stamp}.bak"
        if os.path.exists(backup):
            return False, "Backup name already exists; try again."
        shutil.copyfile(p, backup)
        before = open(backup, "rb").read()
        try:
            expected, _, _ = rule_line(person_dir, rule)
            _append(person_dir, rule)
            after = open(p, "rb").read()
            check = pd.read_csv(p, dtype=str, keep_default_na=False)
            ok = (after.startswith(before) and after.endswith(expected.encode("utf-8"))
                  and check.iloc[-1]["description_substring"] == rule["description_substring"])
        except Exception as e:  # anything went wrong while writing: put the old file back
            shutil.copyfile(backup, p)
            return False, f"Save failed ({type(e).__name__}); the file was restored from the backup."
        if not ok:
            shutil.copyfile(backup, p)
            return False, "Write check failed; the file was restored from the backup."
        return True, (f"Rule saved (line {len(check) + 1}); backup: {os.path.basename(backup)}. "
                      "Click 'Reload data' to apply it.")
    finally:
        _save_lock.release()


# ---------------------------------------------------------------- rename
IDENT_COLS = ["year", "month", "day", "category", "fix_variable", "Amount"]   # a rename must not change these


try:
    from pandas._libs.parsers import STR_NA_VALUES as _NA_WORDS
except Exception:  # pragma: no cover
    _NA_WORDS = {"NA", "N/A", "NULL", "NaN", "nan", "null", "None", "n/a", "#N/A", "<NA>"}


def build_rename(tx, new_name, scope="one", pattern="", memo=""):
    """Rule that renames one transaction (scope 'one', pinned like a move) or every transaction whose
    description contains `pattern` (scope 'all'). Only new_description is set. Returns (rule, error)."""
    name = (new_name or "").strip()
    if len(name) < 2:
        return None, "Enter the new name (at least 2 characters)."
    if any(ch in name + (memo or "") + (pattern or "") for ch in "\r\n"):
        return None, "Name, text and memo cannot contain line breaks."
    if name in _NA_WORDS or (scope == "all" and (pattern or "").strip() in _NA_WORDS):
        return None, f"'{name}' is read as an empty value in the rules file; choose another name."
    if scope == "all":
        pat = (pattern or "").strip()
        if len(pat) < 4:
            return None, "The text to match must have at least 4 characters (shorter text matches too much)."
        if pat.lower() == name.lower():
            return None, "The new name is the same as the text to match."
        return {"description_substring": pat, "new_description": name, "scope": "all",
                "memo": (memo or "").strip() or f"renamed all '{pat}' (dashboard)"}, None
    try:
        y0, m0, d0 = int(tx["year"]), int(tx["month"]), int(tx["day"])
        amount = float(tx["Amount"])
        desc = str(tx["Description_original"]).strip()
    except (KeyError, TypeError, ValueError):
        return None, "Select a transaction first."
    if not desc or desc.lower() == "nan":
        return None, "This transaction has no description; it cannot be pinned safely."
    if desc == name:
        return None, "The new name is the transaction's current name."
    return {"description_substring": desc,
            "amount_min": f"{amount - 0.005:.3f}", "amount_max": f"{amount + 0.005:.3f}",
            "date_min": f"{d0:02d}/{m0:02d}/{y0}", "date_max": f"{d0:02d}/{m0:02d}/{y0}",
            "new_description": name, "scope": "one",
            "memo": (memo or "").strip() or "renamed (dashboard)"}, None


def _run_pair(cwd, person, rule):
    """Run the pipeline on two copies (current rules / + rule). Returns (base, cand, rules_hash, inputs_hash, error)."""
    if not _dry_run_lock.acquire(blocking=False):
        return None, None, None, None, "Another preview is running; try again in a moment."
    roots = []
    try:
        src = os.path.join(cwd, "InputFiles", person)
        if not os.path.exists(rules_path(src)):
            return None, None, None, None, f"{RULES_REL} does not exist for {person}."
        used_hash, used_inputs = file_hash(rules_path(src)), inputs_hash(src)
        try:
            rule_line(src, rule)
        except ValueError as e:
            return None, None, None, None, str(e)
        for _ in range(2):
            r = tempfile.mkdtemp(prefix="dash_dryrun_")
            roots.append(r)
            shutil.copytree(src, os.path.join(r, "InputFiles", person))
        if file_hash(rules_path(os.path.join(roots[0], "InputFiles", person))) != used_hash:
            return None, None, None, None, "The rules file changed while copying; try again."
        _append(os.path.join(roots[1], "InputFiles", person), rule)
        procs = [_run_pipeline(r, person) for r in roots]
        errs = [pr.communicate()[1] for pr in procs]
        outs = [os.path.join(r, "datasets", person, "spent_all.csv") for r in roots]
        for label, pr, e, o in zip(("current rules", "with the new rule"), procs, errs, outs):
            if pr.returncode != 0 or not os.path.exists(o):
                tail = (e or "").strip().splitlines()[-1:] or ["no output"]
                return None, None, None, None, f"The pipeline failed ({label}): {tail[0][:200]}"
        if inputs_hash(src) != used_inputs:
            return None, None, None, None, "Your input files changed during the preview; run it again."
        return pd.read_csv(outs[0]), pd.read_csv(outs[1]), used_hash, used_inputs, None
    finally:
        for r in roots:
            shutil.rmtree(r, ignore_errors=True)
        _dry_run_lock.release()


def dry_run_rename(cwd, person, tx, rule):
    """Accept the rename only if every changed row keeps date, amount and category, now carries the new
    name, and (scope 'one') exactly the selected transaction changes."""
    base, cand, used_hash, used_inputs, err = _run_pair(cwd, person, rule)
    if err:
        return {"ok": False, "message": err}
    name = rule["new_description"]
    problems = []
    if len(base) != len(cand) or abs(base["Amount"].sum() - cand["Amount"].sum()) > 0.005:
        problems.append("the number of transactions or their total changed (e.g. a manual deletion no longer matches)")
    if _keys(base, IDENT_COLS) != _keys(cand, IDENT_COLS):
        problems.append("a date, amount or category changed; a rename may only change the name")
    kb, kc = _keys(base, DIFF_COLS), _keys(cand, DIFF_COLS)
    removed, added = kb - kc, kc - kb
    n_old, n_new = sum(removed.values()), sum(added.values())
    olds = [dict(zip(DIFF_COLS, k)) for k, n in removed.items() for _ in range(n)]
    news = [dict(zip(DIFF_COLS, k)) for k, n in added.items() for _ in range(n)]
    if n_old != n_new:
        problems.append(f"{n_old} row(s) left and {n_new} appeared")
    elif n_new == 0:
        problems.append("no transaction was renamed (or the text does not occur)."
                        + _older_rule_hint(cwd, person, tx["Description_original"] if rule.get("scope") == "one"
                                           else rule["description_substring"]).rstrip("."))
    else:
        if Counter(tuple(r[c] for c in IDENT_COLS) for r in olds) != Counter(tuple(r[c] for c in IDENT_COLS) for r in news):
            problems.append("renamed rows do not keep their date, amount and category")
        if any(r["Description_original"] != name for r in news):
            problems.append("not every changed row carries the new name")
        if rule.get("scope") == "one":
            o = olds[0]
            want = (str(int(tx["year"])), str(int(tx["month"])), str(int(tx["day"])),
                    f"{round(float(tx['Amount']), 2)}", str(tx["Description_original"]))
            if n_new != 1 or (o["year"], o["month"], o["day"], o["Amount"], o["Description_original"]) != want:
                problems.append(f"{n_new} row(s) would be renamed, expected exactly the selected one")
        else:
            pat = rule["description_substring"].lower()
            if any(pat not in str(r["Description_original"]).lower() for r in olds):
                problems.append("a renamed row did not contain the text")
    if problems:
        return {"ok": False, "message": "Rename rejected: " + "; ".join(problems) + "."}
    shadowed = 0
    if rule.get("scope") == "all":
        pat = rule["description_substring"].lower()
        shadowed = int(base["Description_original"].astype(str).str.lower().str.contains(pat, regex=False).sum()) - n_new
    total = round(sum(float(r["Amount"]) for r in news), 2)
    shown = sorted({r["Description"] for r in news})
    msg = (f"Dry run OK: {n_new} transaction(s) renamed to '{name}' (total {total:,.2f} CHF); "
           "dates, amounts and categories unchanged.")
    if shown and shown != [name]:
        msg += f" The dashboard will display them as: {', '.join(shown)[:120]} (matched to a flag keyword)."
    if shadowed > 0:
        msg += f" {shadowed} other transaction(s) contain the text but keep their name (an older rule handles them)."
    if rule.get("scope") == "all":
        msg += " Future transactions containing the text will be renamed too."
    return {"ok": True, "rules_hash": used_hash, "inputs_hash": used_inputs, "count": n_new, "total": total,
            "shadowed": shadowed, "message": msg}
