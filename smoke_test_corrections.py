"""Smoke test for manual date corrections (corrections.py + the Data & categories tab).

Safe by design: all writes happen in fresh temporary copies of InputFiles/<person> and
datasets/<person>. The whole real InputFiles/ and datasets/ trees are hashed before and after
and must be unchanged. Test transactions are picked from the data at run time; the output
shows no descriptions or amounts.

Usage: py -3 smoke_test_corrections.py [--data DIR] [--person Person_1]
Exit code 0 = all checks passed (SKIP lines are checks the data could not exercise).
"""
import calendar
import csv
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import pandas as pd  # noqa: E402
import corrections as corr  # noqa: E402

args = sys.argv[1:]
DATA = os.path.abspath(args[args.index("--data") + 1]) if "--data" in args else ROOT
PERSON = args[args.index("--person") + 1] if "--person" in args else "Person_1"
ENV = dict(os.environ, PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8")
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""), flush=True)


def skip(name, why):
    print(f"[SKIP] {name}  ({why})", flush=True)


def tree_hash(folder):
    h = hashlib.sha256()
    for base, dirs, files in sorted(os.walk(folder)):
        dirs.sort()
        h.update(("D:" + os.path.relpath(base, folder)).encode())
        for f in sorted(files):
            p = os.path.join(base, f)
            h.update(("F:" + os.path.relpath(p, folder)).encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def new_workspace():
    ws = tempfile.mkdtemp(prefix="smoke_corr_")
    shutil.copytree(os.path.join(DATA, "InputFiles", PERSON), os.path.join(ws, "InputFiles", PERSON))
    shutil.copytree(os.path.join(DATA, "datasets", PERSON), os.path.join(ws, "datasets", PERSON))
    return ws


def run_pipeline(root):
    code = ("import sys, os; sys.path.insert(0, sys.argv[1]); import main_pandas_exceptions as m; "
            "m._process_person(os.getcwd(), sys.argv[2])")
    r = subprocess.run([sys.executable, "-c", code, ROOT, PERSON], cwd=root, env=ENV, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = os.path.join(root, "datasets", PERSON, "spent_all.csv")
    return (pd.read_csv(out) if r.returncode == 0 and os.path.exists(out) else None), r


def keys(df, cols=corr.DIFF_COLS):
    d = df[cols].copy()
    d["Amount"] = d["Amount"].round(2)
    return Counter(map(tuple, d.astype(str).values.tolist()))


def has(msg, *words):
    return all(w.lower() in str(msg).lower() for w in words)


real_hashes = {n: tree_hash(os.path.join(DATA, n)) for n in ("InputFiles", "datasets")}
workspaces = []
try:
    ws = new_workspace(); workspaces.append(ws)
    pdir = os.path.join(ws, "InputFiles", PERSON)
    rules_file = corr.rules_path(pdir)
    print(f"data: {DATA} | person: {PERSON}")

    # ---- 0. baseline
    base, r = run_pipeline(ws)
    check("baseline pipeline runs on the copy", base is not None, f"{len(base)} rows" if base is not None else (r.stderr or "")[-200:])
    if base is None:
        raise SystemExit(1)
    base2, _ = run_pipeline(ws)
    check("baseline is deterministic incl. displayed description (2 runs)", keys(base) == keys(base2))
    cur = corr.load_transactions(ws, PERSON)
    same = keys(cur, corr.KEY_COLS) == keys(base, corr.KEY_COLS)
    print(f"[INFO] dashboard data {'matches' if same else 'differs from'} a fresh run of the current files"
          + ("" if same else " (Reload data not clicked since the last file change; preview uses the files)"))

    tx_all = corr.load_transactions(ws, PERSON)
    dup = tx_all.duplicated(subset=["year", "month", "day", "Amount", "Description_original"], keep=False)
    plain = tx_all[~dup & (tx_all["day"] <= 28) & (tx_all["Description_original"].str.len() > 3)
                   & (tx_all["category"] != "transportation")]

    # ---- 1. build_rule validation (reasons asserted)
    t = plain.iloc[0].to_dict()
    check("same month without category is rejected", has(corr.build_rule(t, t["year"], t["month"])[1], "current month"))
    check("invalid month is rejected", has(corr.build_rule(t, t["year"], 13)[1], "invalid"))
    check("memo with a line break is rejected", has(corr.build_rule(t, t["year"], t["month"] % 12 + 1, memo="a\nb")[1], "line break"))
    check("missing transaction fields are rejected", has(corr.build_rule({}, 2024, 1)[1], "select"))
    d31 = tx_all[(tx_all["day"] == 31) & ~dup & (tx_all["month"] != 2)]
    if len(d31):
        t31 = d31.iloc[0].to_dict()
        y31 = int(t31["year"])
        r31, e31 = corr.build_rule(t31, y31, 2)
        check("day 31 into February: rule is allowed", r31 is not None and calendar.monthrange(y31, 2)[1] < 31, e31 or "")
        res31 = corr.dry_run(ws, PERSON, t31, r31) if r31 else {"ok": False, "message": e31}
        check("day 31 into February: full pipeline runs and the row lands on the 1st (no crash)", res31["ok"],
              "" if res31["ok"] else res31["message"][:160])
    else:
        skip("day-31 checks", "no unique day-31 transaction outside February")
    rule_fmt, _ = corr.build_rule({"year": 2024, "month": 3, "day": 4, "Amount": -1.0, "Description_original": "x y"}, 2024, 5)
    check("date pin format is DD/MM/YYYY (parsed with dayfirst)", rule_fmt["date_min"] == "04/03/2024" == rule_fmt["date_max"]
          and pd.to_datetime(rule_fmt["date_min"], dayfirst=True) == pd.Timestamp(2024, 3, 4))

    # ---- 2. dry run: normal move of an incoming payment (typical refund)
    cands = plain[plain["Amount"] > 0]
    t = (cands if len(cands) else plain).iloc[len(cands) // 2 if len(cands) else 0].to_dict()
    ty, tm = (int(t["year"]), int(t["month"]) - 1) if int(t["month"]) > 1 else (int(t["year"]) - 1, 12)
    rule, err = corr.build_rule(t, ty, tm, memo="smoke test memo, with comma")
    check("rule built for a normal transaction", rule is not None, err or "")
    hash0 = corr.file_hash(rules_file)
    res = corr.dry_run(ws, PERSON, t, rule)
    check("dry run accepts a normal move", res["ok"], "" if res["ok"] else res["message"][:160])
    check("dry run does not modify the rules file", corr.file_hash(rules_file) == hash0)
    if res["ok"]:
        nets = {m["month"]: m for m in res["months"]}
        src_m, dst_m = f"{int(t['year'])}-{int(t['month']):02d}", f"{ty}-{tm:02d}"
        check("preview: source month net drops by the amount", abs(nets[src_m]["net_before"] - nets[src_m]["net_after"] - float(t["Amount"])) < 0.01)
        check("preview: target month net rises by the amount", abs(nets[dst_m]["net_after"] - nets[dst_m]["net_before"] - float(t["Amount"])) < 0.01)
        same_text = int(base["Description_original"].astype(str).str.lower().str.contains(str(t["Description_original"]).lower(), regex=False).sum()) - 1
        check("preview reports look-alike transactions correctly", res["siblings"] == same_text
              and (("other transaction" in res["message"]) == (same_text > 0)))

    # ---- 3. category-only change (same month)
    t2 = plain.iloc[min(5, len(plain) - 1)].to_dict()
    other_cat = "holidays" if t2["category"] != "holidays" else "others"
    rule2, err2 = corr.build_rule(t2, t2["year"], t2["month"], other_cat)
    res2 = corr.dry_run(ws, PERSON, t2, rule2) if rule2 else {"ok": False, "message": err2}
    check("category-only change passes the dry run (date kept)", res2["ok"], "" if res2["ok"] else res2["message"][:160])
    check("category-only rule writes no new month/year", rule2 is not None and rule2["new_month"] == "" == rule2["new_year"])

    # ---- 4. description with a comma (CSV quoting) and the shortest description
    comma = plain[plain["Description_original"].str.contains(",")]
    if len(comma):
        t3 = comma.iloc[0].to_dict()
        y3, m3 = (int(t3["year"]), int(t3["month"]) + 1) if int(t3["month"]) < 12 else (int(t3["year"]) + 1, 1)
        res3 = corr.dry_run(ws, PERSON, t3, corr.build_rule(t3, y3, m3)[0])
        check("description with a comma: dry run OK", res3["ok"], "" if res3["ok"] else res3["message"][:160])
    else:
        skip("description with a comma", "no such transaction")
    short = plain.assign(n=plain["Description_original"].str.len()).sort_values("n").iloc[0].to_dict()
    ys, ms = (int(short["year"]), int(short["month"]) + 1) if int(short["month"]) < 12 else (int(short["year"]) + 1, 1)
    ress = corr.dry_run(ws, PERSON, short, corr.build_rule(short, ys, ms)[0])
    check("shortest description: dry run is OK or rejects with a reason", ress["ok"] or has(ress["message"], "rejected"),
          f"{len(str(short['Description_original']))} chars, ok={ress['ok']}")

    # ---- 5. save: refused on hash mismatch, then real save
    if res["ok"]:
        raw_before = open(rules_file, "rb").read()
        ok_bad, msg_bad = corr.save_rule(pdir, rule, "0" * 64)
        check("save refuses when the rules file changed since the preview",
              not ok_bad and has(msg_bad, "changed") and open(rules_file, "rb").read() == raw_before)
        expected_line, _, nl = corr.rule_line(pdir, rule)
        ok, msg = corr.save_rule(pdir, rule, res["rules_hash"])
        raw_after = open(rules_file, "rb").read()
        check("save succeeds", ok, "" if ok else msg[:160])
        check("save appends exactly the previewed line, nothing else changes",
              raw_after.startswith(raw_before) and raw_after[len(raw_before):].lstrip(b"\r\n") == expected_line.encode("utf-8")
              or raw_after == raw_before + (nl.encode() if not raw_before.endswith((b"\n", b"\r")) else b"") + expected_line.encode("utf-8"))
        check("appended line uses the file's newline style", expected_line.endswith(nl) and (b"\r\n" in raw_before) == (nl == "\r\n"))
        ok_again, msg_again = corr.save_rule(pdir, rule, res["rules_hash"])
        check("saving the same preview twice is refused", not ok_again and open(rules_file, "rb").read() == raw_after)
        backups = glob.glob(rules_file + ".*.bak")
        check("timestamped backup equals the old file", any(open(b, "rb").read() == raw_before for b in backups))
        df_rules = pd.read_csv(rules_file, dtype=str, keep_default_na=False)
        old_rules = pd.read_csv(pd.io.common.BytesIO(raw_before), dtype=str, keep_default_na=False)
        check("rules file parses: one more rule, same columns, old rules unchanged",
              len(df_rules) == len(old_rules) + 1 and list(df_rules.columns) == list(old_rules.columns)
              and df_rules.iloc[:-1].equals(old_rules))
        memo_col = [c for c in df_rules.columns if c.strip().lower() == "memo"]
        last = df_rules.iloc[-1]
        check("memo lands in the Memo column (incl. comma)", memo_col and last[memo_col[0]] == "smoke test memo, with comma")
        check("saved pin fields are correct",
              last["description_substring"] == str(t["Description_original"]).strip()
              and last["new_month"] == str(tm) and last["new_year"] == str(ty)
              and last["date_min"] == last["date_max"] == f"{int(t['day']):02d}/{int(t['month']):02d}/{int(t['year'])}"
              and float(last["amount_min"]) < float(t["Amount"]) < float(last["amount_max"]))

        # ---- 6. pipeline after save: exactly the selected row moved
        after, r = run_pipeline(ws)
        check("pipeline runs after save", after is not None, "" if after is not None else (r.stderr or "")[-200:])
        if after is not None:
            kb, ka = keys(base), keys(after)
            removed, added = kb - ka, ka - kb
            check("exactly one row changed (all compared columns)", sum(removed.values()) == 1 and sum(added.values()) == 1,
                  f"removed {sum(removed.values())}, added {sum(added.values())}")
            if sum(added.values()) == 1 and sum(removed.values()) == 1:
                o = dict(zip(corr.DIFF_COLS, next(iter(removed)))); n = dict(zip(corr.DIFF_COLS, next(iter(added))))
                check("moved row = selected transaction (amount, description, category kept)",
                      (o["year"], o["month"], o["day"], o["Amount"], o["Description_original"])
                      == (str(int(t["year"])), str(int(t["month"])), str(int(t["day"])), str(round(float(t["Amount"]), 2)), str(t["Description_original"]))
                      and (n["Amount"], n["Description_original"], n["category"], n["Description"])
                      == (o["Amount"], o["Description_original"], o["category"], o["Description"]))
                check("moved row is on the 1st of the target month", (n["year"], n["month"], n["day"]) == (str(ty), str(tm), "1"))
            check("total and row count unchanged", abs(base["Amount"].sum() - after["Amount"].sum()) < 0.005 and len(base) == len(after))

        # ---- 7. a second rule for the same transaction is shadowed by the first -> rejected
        rule_b, _ = corr.build_rule(t, ty - 1, tm)
        res_b = corr.dry_run(ws, PERSON, t, rule_b)
        check("a rule shadowed by an earlier rule is rejected (with the reason and the line number)",
              not res_b["ok"] and has(res_b["message"], "older rule", "line"))
    else:
        skip("save / pipeline-after-save / shadowing", "the normal dry run failed")

    # ---- 8. look-alike: a new row on the same date and amount whose text contains the pinned text
    src_files = glob.glob(os.path.join(DATA, "InputFiles", PERSON, "neon", "*.csv"))
    if src_files:
        ws2 = new_workspace(); workspaces.append(ws2)
        raw = pd.concat([pd.read_csv(f, sep=";", on_bad_lines="skip", dtype=str).assign(_f=f) for f in src_files])
        raw["k"] = raw["Date"].astype(str) + "|" + pd.to_numeric(raw["Amount"], errors="coerce").round(2).astype(str) + "|" + raw["Description"].astype(str)
        tx_all["k"] = tx_all["date"].astype(str) + "|" + tx_all["Amount"].round(2).astype(str) + "|" + tx_all["Description_original"]
        pick = tx_all[tx_all["k"].isin(set(raw["k"])) & ~dup & (tx_all["day"] <= 28)]
        if len(pick):
            tl = pick.iloc[len(pick) // 3].to_dict()
            row = raw[raw["k"] == tl["k"]].iloc[0]
            target = os.path.join(ws2, "InputFiles", PERSON, "neon", os.path.basename(row["_f"]))
            cols = [c for c in raw.columns if c not in ("_f", "k")]
            new = row[cols].copy(); new["Description"] = str(new["Description"]) + " Lookalike"
            with open(target, "a", encoding="utf-8", newline="") as fh:
                if not open(target, "rb").read().endswith((b"\n", b"\r")):
                    fh.write("\n")
                csv.writer(fh, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\n").writerow(
                    ["" if pd.isna(v) else v for v in new.tolist()])
            yl, ml = (int(tl["year"]), int(tl["month"]) + 1) if int(tl["month"]) < 12 else (int(tl["year"]) + 1, 1)
            resl = corr.dry_run(ws2, PERSON, tl, corr.build_rule(tl, yl, ml)[0])
            check("a look-alike row on the same date and amount makes the dry run reject",
                  not resl["ok"] and has(resl["message"], "expected 1 and 1"))
        else:
            skip("look-alike check", "no Neon row matched one-to-one")
    else:
        skip("look-alike check", "no Neon files")

    # ---- 9. dashboard callbacks (all, default inputs) on a copy
    r = subprocess.run([sys.executable, os.path.join(ROOT, "debug_callbacks.py"), "--data", ws, PERSON],
                       env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [line.strip() for line in r.stdout.splitlines() if "ok," in line]
    check("all dashboard callbacks run on the copy", r.returncode == 0 and tail and tail[-1].endswith("0 failed"),
          tail[-1] if tail else (r.stderr or "")[-200:])

    # ---- 10. UI flow with a selected transaction: preview -> invalidate -> save (wrong person) -> save -> save again
    ws3 = new_workspace(); workspaces.append(ws3)
    ui = r'''
import json, os, sys, warnings; warnings.filterwarnings("ignore")
sys.path.insert(0, sys.argv[1]); person, ty, tm, key = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
import main_pandas_exceptions as mpe; mpe.main = lambda c: None
import overview_free as ov
cb = {getattr(c["callback"], "__wrapped__", c["callback"]).__name__: getattr(c["callback"], "__wrapped__", c["callback"])
      for c in ov.app.callback_map.values() if "callback" in c}
rows, _, years, cats, rules = cb["show_corrections"](person, "tab-data", None)
idx = [i for i, x in enumerate(rows) if f'{x["date"]}|{round(float(x["Amount"]), 2)}|{x["Description_original"]}' == key][0]
out = {"prefill": list(cb["prefill_month"]([idx], rows)), "invalidate": list(cb["invalidate"]())}
msg, cand, disabled = cb["preview"](1, person, [idx], rows, ty, tm, None, "ui memo")
out["preview_ok"] = cand is not None and disabled is False
out["preview_no_selection"] = cb["preview"](1, person, [], rows, ty, tm, None, "")[2] is True
s_wrong = cb["save"](1, cand, "Someone_else"); out["wrong_person_refused"] = s_wrong[1] is True and s_wrong[2] is None
p = os.path.join(os.getcwd(), "InputFiles", person, "Exception_csv", "categorization_exceptions.csv")
n0 = len(open(p, "rb").read().splitlines())
s1 = cb["save"](1, cand, person); n1 = len(open(p, "rb").read().splitlines())
s2 = cb["save"](1, cand, person); n2 = len(open(p, "rb").read().splitlines())
out["save_ok"] = "Rule saved" in s1[0] and s1[1] is True and n1 == n0 + 1
out["second_save_refused"] = n2 == n1
rows2, _, _, _, rules2 = cb["show_corrections"](person, "tab-data", "x")
out["rule_listed"] = len(rules2) == len(rules) + 1
out["messages_have_no_question_marks"] = "??" not in msg + s1[0] + s2[0]
print("UIRESULT" + json.dumps(out))
'''
    ty3, tm3 = (int(t["year"]), int(t["month"]) - 1) if int(t["month"]) > 1 else (int(t["year"]) - 1, 12)
    key = f"{t['date']}|{round(float(t['Amount']), 2)}|{t['Description_original']}"
    r = subprocess.run([sys.executable, "-c", ui, ROOT, PERSON, str(ty3), str(tm3), key], cwd=ws3, env=ENV,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    line = [x for x in r.stdout.splitlines() if x.startswith("UIRESULT")]
    if line:
        u = json.loads(line[0][8:])
        check("UI: selecting a row prefills its month", u["prefill"] == [int(t["year"]), int(t["month"])])
        check("UI: changing an input invalidates the preview", u["invalidate"] == [None, True])
        check("UI: preview with a selected row enables Save", u["preview_ok"])
        check("UI: preview without a selection keeps Save disabled", u["preview_no_selection"])
        check("UI: save refused when the person changed", u["wrong_person_refused"])
        check("UI: save writes one line", u["save_ok"])
        check("UI: a second click on Save writes nothing", u["second_save_refused"])
        check("UI: the saved rule appears in the existing-rules table", u["rule_listed"])
        check("UI: messages are not garbled", u["messages_have_no_question_marks"])
    else:
        check("UI flow script ran", False, (r.stderr or "")[-300:])
    # ---- 12. RENAME (fresh copy): validation, one, all, shadowing, broken deletion, unmatched report, UI
    ws5 = new_workspace(); workspaces.append(ws5)
    p5 = os.path.join(ws5, "InputFiles", PERSON); f5 = corr.rules_path(p5)
    base5, _ = run_pipeline(ws5)
    check("rename: name too short is rejected", has(corr.build_rename(t, "x")[1], "at least 2"))
    check("rename: text to match too short is rejected", has(corr.build_rename(None, "Name", "all", "abc")[1], "at least 4"))
    check("rename: line break is rejected", has(corr.build_rename(t, "a\nb")[1], "line break"))
    check("rename: same name is rejected", has(corr.build_rename(t, str(t["Description_original"]))[1], "current name"))
    check("rename one: no selection is rejected", has(corr.build_rename({}, "New name")[1], "select"))
    check("rename: a name read as empty (NA) is rejected", has(corr.build_rename(t, "NA")[1], "empty value"))

    # guards of dry_run_rename, with crafted pipeline outputs (tests the checking logic itself)
    real_pair = corr._run_pair
    def fake_pair(changes):
        b = base5.copy(); c = base5.copy()
        for idx, col, val in changes:
            c.loc[idx, col] = val
        return lambda *a, **k: (b, c, "h", "i", None)
    tg = plain.iloc[2].to_dict()
    ig = base5.index[(base5["Description_original"] == tg["Description_original"]) & (base5["Amount"].round(2) == round(float(tg["Amount"]), 2))
                     & (base5["day"] == int(tg["day"])) & (base5["month"] == int(tg["month"])) & (base5["year"] == int(tg["year"]))]
    other = base5.index[base5.index != ig[0]][0] if len(ig) else None
    rg, _ = corr.build_rename(tg, "Guard Name")
    try:
        corr._run_pair = fake_pair([(ig[0], "Description_original", "Guard Name"), (ig[0], "category", "zz_other")])
        g1 = corr.dry_run_rename(ws5, PERSON, tg, rg)
        check("rename guard: a rename that changes the category is rejected", not g1["ok"] and has(g1["message"], "date, amount or category"))
        corr._run_pair = fake_pair([(ig[0], "Description_original", "Guard Name"), (ig[0], "day", 1 if int(tg["day"]) != 1 else 2)])
        g2 = corr.dry_run_rename(ws5, PERSON, tg, rg)
        check("rename guard: a rename that changes the date is rejected", not g2["ok"] and has(g2["message"], "date, amount or category"))
        corr._run_pair = fake_pair([(ig[0], "Description_original", "Guard Name"), (other, "Description_original", "Guard Name")])
        g3 = corr.dry_run_rename(ws5, PERSON, tg, rg)
        check("rename guard: 'this transaction' renaming 2 rows is rejected", not g3["ok"] and has(g3["message"], "expected exactly the selected one"))
        corr._run_pair = fake_pair([(other, "Description_original", "Guard Name")])
        g4 = corr.dry_run_rename(ws5, PERSON, tg, rg)
        check("rename guard: renaming a different row than the selected one is rejected", not g4["ok"] and has(g4["message"], "expected exactly the selected one"))
        corr._run_pair = fake_pair([(ig[0], "Description_original", "Not The Name")])
        g5 = corr.dry_run_rename(ws5, PERSON, tg, rg)
        check("rename guard: a changed row without the new name is rejected", not g5["ok"] and has(g5["message"], "new name"))
    finally:
        corr._run_pair = real_pair

    # item 1: category-only rule removes a listed row from the report, a date-only rule keeps it
    lst = pd.read_csv(os.path.join(p5, "Exception_csv", "unmatched_descriptions.csv"))
    single = lst[lst["count"] == 1]["pattern"].astype(str)
    cand1 = plain[plain["Description_original"].isin(set(single)) & (plain["category"] == "others")]
    if len(cand1) >= 2:
        ws8 = new_workspace(); workspaces.append(ws8)
        p8 = os.path.join(ws8, "InputFiles", PERSON)
        a8, b8 = cand1.iloc[0].to_dict(), cand1.iloc[1].to_dict()
        ra8, _ = corr.build_rule(a8, a8["year"], a8["month"], "holidays")          # category only
        y8, m8 = (int(b8["year"]), int(b8["month"]) + 1) if int(b8["month"]) < 12 else (int(b8["year"]) + 1, 1)
        rb8, _ = corr.build_rule(b8, y8, m8)                                      # date only
        corr._append(p8, ra8); corr._append(p8, rb8)
        run_pipeline(ws8)
        pats8 = set(pd.read_csv(os.path.join(p8, "Exception_csv", "unmatched_descriptions.csv"))["pattern"].astype(str))
        check("unmatched list: a category-only rule removes the row", a8["Description_original"] not in pats8)
        check("unmatched list: a date-only rule keeps the row listed", b8["Description_original"] in pats8)
    else:
        skip("unmatched list rule types", "fewer than 2 single uncategorised transactions")

    rules_now = pd.read_csv(f5, dtype=str, keep_default_na=False)
    rule_names = {x.strip().lower() for x in rules_now["new_description"] if x.strip()}
    rep_file = os.path.join(p5, "Exception_csv", "unmatched_descriptions.csv")
    listed = set(pd.read_csv(rep_file)["pattern"].astype(str))
    # a row that is on the uncategorised list (so the list check means something), else any plain row
    others = plain[(plain["category"] == "others") & plain["Description_original"].isin(listed)
                   & ~plain["Description_original"].str.lower().isin(rule_names)]
    t5 = (others if len(others) else plain).iloc[0].to_dict()
    t5_listed = len(others) > 0
    rep_before = pd.read_csv(rep_file)["count"].sum()
    shutil.copyfile(rep_file, rep_file + ".before")
    r5, e5 = corr.build_rename(t5, "Smoke Renamed One", memo="smoke rename")
    res5 = corr.dry_run_rename(ws5, PERSON, t5, r5) if r5 else {"ok": False, "message": e5}
    check("rename one: dry run OK, exactly 1 transaction", res5["ok"] and res5.get("count") == 1,
          "" if res5["ok"] else res5["message"][:160])
    if res5["ok"]:
        ok5, m5 = corr.save_rule(p5, r5, res5["rules_hash"], res5["inputs_hash"])
        check("rename one: save succeeds", ok5, "" if ok5 else m5[:120])
        last5 = pd.read_csv(f5, dtype=str, keep_default_na=False).iloc[-1]
        check("rename one: saved rule is pinned and sets only the name",
              last5["new_description"] == "Smoke Renamed One" and last5["date_min"] == last5["date_max"] != ""
              and last5["amount_min"] != "" and last5["new_month"] == last5["new_year"] == last5["new_category"] == "")
        after5, _ = run_pipeline(ws5)
        kb5, ka5 = keys(base5), keys(after5)
        rem, add = kb5 - ka5, ka5 - kb5
        ok_one = sum(rem.values()) == 1 and sum(add.values()) == 1
        if ok_one:
            o5 = dict(zip(corr.DIFF_COLS, next(iter(rem)))); n5 = dict(zip(corr.DIFF_COLS, next(iter(add))))
            ok_one = (all(o5[c] == n5[c] for c in ("year", "month", "day", "category", "fix_variable", "Amount"))
                      and n5["Description_original"] == "Smoke Renamed One"
                      and o5["Description_original"] == str(t5["Description_original"]))
        check("rename one: pipeline renames exactly that row and keeps date/amount/category", ok_one)
        if t5_listed:
            rep_after = pd.read_csv(rep_file)
            cnt_b = dict(zip(pd.read_csv(rep_file + ".before")["pattern"].astype(str), pd.read_csv(rep_file + ".before")["count"])) \
                if os.path.exists(rep_file + ".before") else None
            cnt_a = dict(zip(rep_after["pattern"].astype(str), rep_after["count"]))
            d5 = str(t5["Description_original"])
            exp_left = (cnt_b or {}).get(d5, 1) - 1
            check("unmatched list: a renamed row is no longer listed (that pattern, by one)",
                  rep_after["count"].sum() == rep_before - 1 and cnt_a.get(d5, 0) == exp_left
                  and all(cnt_a.get(k, 0) == v for k, v in (cnt_b or {}).items() if k != d5))
        else:
            skip("unmatched list after rename", "no transaction on the uncategorised list")

    texts = tx_all["Description_original"].value_counts()
    texts = texts[(texts >= 2) & (texts.index.str.len() >= 5) & ~texts.index.str.lower().isin(rule_names)
                  & (texts.index != "Smoke Renamed One")]
    if len(texts):
        pat = texts.index[0]
        latest = after5 if res5["ok"] else base5          # state the dry run starts from
        contains = int(latest["Description_original"].astype(str).str.lower().str.contains(pat.lower(), regex=False).sum())
        ra, _ = corr.build_rename(None, "Smoke Renamed All", "all", pat)
        resa = corr.dry_run_rename(ws5, PERSON, None, ra)
        check("rename all: dry run OK, renamed + kept = rows containing the text",
              resa["ok"] and resa["count"] >= 1 and resa["count"] + resa["shadowed"] == contains,
              f"{resa.get('count')} + {resa.get('shadowed')} vs {contains}" if resa["ok"] else resa["message"][:160])
        if resa["ok"]:
            oka, _ = corr.save_rule(p5, ra, resa["rules_hash"], resa["inputs_hash"])
            aftera, _ = run_pipeline(ws5)
            check("rename all: after save, that many rows carry the new name",
                  oka and int((aftera["Description_original"] == "Smoke Renamed All").sum()) == resa["count"])
            check("rename all: totals and row count unchanged", len(aftera) == len(base5)
                  and abs(aftera["Amount"].sum() - base5["Amount"].sum()) < 0.005)
            rb, _ = corr.build_rename(None, "Smoke Second Name", "all", pat)
            resb = corr.dry_run_rename(ws5, PERSON, None, rb)
            check("rename all: a second rule for the same text is rejected (older rule wins, line named)",
                  not resb["ok"] and has(resb["message"], "older rule", "line"))
    else:
        skip("rename all", "no description occurs twice")

    # a rename that makes a manual deletion stop matching must be rejected
    ws6 = new_workspace(); workspaces.append(ws6)
    p6 = os.path.join(ws6, "InputFiles", PERSON)
    mc = os.path.join(p6, "Exception_csv", "manual_correction.csv")
    safe = plain[~plain["Description_original"].str.contains(r"[()\[\]{}.*+?^$|\\]", regex=True)]
    t6 = safe.iloc[min(8, len(safe) - 1)].to_dict() if len(safe) else None
    if t6 is not None and os.path.exists(mc):
        raw6 = open(mc, "rb").read(); nl6 = "\r\n" if b"\r\n" in raw6 else "\n"
        with open(mc, "a", encoding="utf-8", newline="") as fh:
            if raw6 and not raw6.endswith((b"\n", b"\r")):
                fh.write(nl6)
            csv.writer(fh, lineterminator=nl6).writerow(["delete_row", int(t6["year"]), int(t6["month"]), int(t6["day"]),
                                                          float(t6["Amount"]), str(t6["Description_original"]), "", ""])
        base6, _ = run_pipeline(ws6)
        k6 = (base6["year"] == int(t6["year"])) & (base6["month"] == int(t6["month"])) & (base6["day"] == int(t6["day"])) \
            & (base6["Amount"].round(2) == round(float(t6["Amount"]), 2)) & (base6["Description_original"] == t6["Description_original"])
        check("precondition: the test deletion removes the row", base6 is not None and not k6.any())
        r6, _ = corr.build_rename(t6, "Smoke Breaks Deletion")
        res6 = corr.dry_run_rename(ws6, PERSON, t6, r6)
        check("rename that would undo a manual deletion is rejected", not res6["ok"] and has(res6["message"], "number of transactions"),
              res6["message"][:120])
    else:
        skip("rename vs manual deletion", "no manual_correction.csv or no suitable transaction")

    # UI flow for rename
    ws7 = new_workspace(); workspaces.append(ws7)
    ui_rn = r'''
import json, os, sys, warnings; warnings.filterwarnings("ignore")
sys.path.insert(0, sys.argv[1]); person, key = sys.argv[2], sys.argv[3]
import main_pandas_exceptions as mpe; mpe.main = lambda c: None
import overview_free as ov
cb = {getattr(c["callback"], "__wrapped__", c["callback"]).__name__: getattr(c["callback"], "__wrapped__", c["callback"])
      for c in ov.app.callback_map.values() if "callback" in c}
rows, _, _, _, rules = cb["show_corrections"](person, "tab-data", None)
idx = [i for i, x in enumerate(rows) if f'{x["date"]}|{round(float(x["Amount"]), 2)}|{x["Description_original"]}' == key][0]
out = {"prefill": cb["prefill_pattern"]([idx], rows) == rows[idx]["Description_original"],
       "invalidate": list(cb["invalidate_rename"]()) == [None, True]}
m0, c0, d0 = cb["preview_rename"](1, person, [], rows, "UI Name", "one", "", "")
out["no_selection_blocked"] = c0 is None and d0 is True
msg, cand, dis = cb["preview_rename"](1, person, [idx], rows, "UI Name", "one", "", "ui")
out["preview_ok"] = cand is not None and dis is False
p = os.path.join(os.getcwd(), "InputFiles", person, "Exception_csv", "categorization_exceptions.csv")
n0 = len(open(p, "rb").read().splitlines())
w = cb["save_rename"](1, cand, "Someone_else"); out["wrong_person_refused"] = len(open(p, "rb").read().splitlines()) == n0
s1 = cb["save_rename"](1, cand, person); n1 = len(open(p, "rb").read().splitlines())
s2 = cb["save_rename"](1, cand, person); n2 = len(open(p, "rb").read().splitlines())
out["save_one_line"] = n1 == n0 + 1 and n2 == n1 and s1[1] is True and s1[2] is None
rows2, _, _, _, rules2 = cb["show_corrections"](person, "tab-data", "x")
out["listed"] = any(r.get("new_description") == "UI Name" for r in rules2)
out["not_garbled"] = "??" not in msg + s1[0]
print("UIRESULT" + json.dumps(out))
'''
    key5 = f"{t5['date']}|{round(float(t5['Amount']), 2)}|{t5['Description_original']}"
    r = subprocess.run([sys.executable, "-c", ui_rn, ROOT, PERSON, key5], cwd=ws7, env=ENV,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    line = [x for x in r.stdout.splitlines() if x.startswith("UIRESULT")]
    if line:
        u = json.loads(line[0][8:])
        for k, label in [("prefill", "selecting a row prefills the text to match"), ("invalidate", "changing an input invalidates the preview"),
                         ("no_selection_blocked", "'this transaction' without a selection is blocked"),
                         ("preview_ok", "preview enables Save"), ("wrong_person_refused", "save refused when the person changed"),
                         ("save_one_line", "save writes one line, a second click nothing"), ("listed", "the rule appears in the rules table"),
                         ("not_garbled", "messages are not garbled")]:
            check(f"UI rename: {label}", u[k])
    else:
        check("UI rename flow script ran", False, (r.stderr or "")[-300:])

    # ---- 11. save_rule edge cases on file level (fresh copy, no pipeline needed)
    import threading
    ws4 = new_workspace(); workspaces.append(ws4)
    p4 = os.path.join(ws4, "InputFiles", PERSON); f4 = corr.rules_path(p4)
    r4, _ = corr.build_rule(t, ty, tm, memo="edge")
    try:
        orig = open(f4, "rb").read()
        open(f4, "wb").write(orig.rstrip(b"\r\n"))                       # no trailing newline
        nl4 = "\r\n" if b"\r\n" in orig.rstrip(b"\r\n") else "\n"           # style still detectable in the file
        ok_n, _ = corr.save_rule(p4, r4, corr.file_hash(f4))
        got = open(f4, "rb").read()
        check("save on a file without trailing newline adds the newline first",
              ok_n and got.startswith(orig.rstrip(b"\r\n") + nl4.encode()) and got.endswith(corr.rule_line(p4, r4)[0].encode()))

        open(f4, "wb").write(orig); h = corr.file_hash(f4); outs = []
        ths = [threading.Thread(target=lambda: outs.append(corr.save_rule(p4, r4, h))) for _ in range(2)]
        [x.start() for x in ths]; [x.join() for x in ths]
        check("two simultaneous saves write exactly one line", sum(o[0] for o in outs) == 1
              and len(open(f4, "rb").read().splitlines()) == len(orig.splitlines()) + 1)

        open(f4, "wb").write(orig); h = corr.file_hash(f4)
        real_append = corr._append

        def half_write(person_dir, rule):            # writes part of a line, then fails
            with open(corr.rules_path(person_dir), "ab") as fh:
                fh.write(b"PARTIAL,LINE")
            raise OSError("disk full")
        corr._append = half_write
        try:
            ok_e, msg_e = corr.save_rule(p4, r4, h)
        finally:
            corr._append = real_append
        check("a write error restores the file from the backup", not ok_e and has(msg_e, "restored") and open(f4, "rb").read() == orig)

        open(f4, "wb").write(orig); h = corr.file_hash(f4); hin = corr.inputs_hash(p4)
        neon4 = glob.glob(os.path.join(p4, "neon", "*.csv"))
        if neon4:
            with open(neon4[0], "ab") as fh:
                fh.write(b"\n")
            ok_c, msg_c = corr.save_rule(p4, r4, h, hin)
            check("save refused when a bank file changed after the preview", not ok_c and has(msg_c, "input files")
                  and open(f4, "rb").read() == orig)
        else:
            skip("bank file changed after preview", "no Neon files")

        open(f4, "wb").write(b"")
        ok_z, msg_z = corr.save_rule(p4, r4, corr.file_hash(f4))
        rz = corr.dry_run(ws4, PERSON, t, r4)
        check("an empty rules file is refused (save and preview), not crashed",
              not ok_z and open(f4, "rb").read() == b"" and not rz["ok"] and has(rz["message"], "header"))
    except Exception as e:
        check("save_rule edge cases ran without crashing", False, f"{type(e).__name__}: {str(e)[:120]}")
finally:
    for w in workspaces:
        shutil.rmtree(w, ignore_errors=True)
    for n, h in real_hashes.items():
        check(f"real {n}/ unchanged (all persons)", tree_hash(os.path.join(DATA, n)) == h)
    left = [d for d in os.listdir(tempfile.gettempdir()) if d.startswith(("dash_dryrun_", "smoke_corr_"))]
    check("no temporary folders left", not left, f"{len(left)} left" if left else "")

failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
