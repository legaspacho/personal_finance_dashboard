"""Debug harness: call every Dash callback of overview_free.py for each person option and
report which ones raise. The data pipeline (main) is disabled, existing datasets are used.
Usage: py -3 debug_callbacks.py [--data DIR] [Person_2 Combined ...]"""
import os, sys, traceback, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_args = sys.argv[1:]
if "--data" in _args:                 # another data folder, e.g. demo
    _i = _args.index("--data"); os.chdir(os.path.abspath(_args[_i + 1])); del _args[_i:_i + 2]
else:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
import main_pandas_exceptions as mpe
mpe.main = lambda cwd: None          # skip the pipeline on import
import overview_free as ov            # noqa: E402

app = ov.app
# default value of every component property in the layout
defaults = {}
def walk(c):
    cid = getattr(c, "id", None)
    if cid is not None:
        for prop in getattr(c, "_prop_names", []):
            v = getattr(c, prop, None)
            if v is not None:
                defaults[(cid, prop)] = v
    ch = getattr(c, "children", None)
    for x in (ch if isinstance(ch, (list, tuple)) else [ch]):
        if hasattr(x, "_prop_names"):
            walk(x)
walk(app.layout() if callable(app.layout) else app.layout)

PERSON_IDS = {"person_selector", "investment_person_selector"}
targets = _args or [p for p in ov._persons if p != ov._persons[0]] + ["Combined", ov._persons[0]]
for person in targets:
    print(f"\n===== {person}")
    ok = bad = 0
    for key, cb in app.callback_map.items():
        if "callback" not in cb:      # clientside (JavaScript) callback
            continue
        fn = cb["callback"]
        fn = getattr(fn, "__wrapped__", fn)
        args = []
        for dep in cb["inputs"] + cb.get("state", []):
            cid, prop = dep["id"], dep["property"]
            args.append(person if cid in PERSON_IDS and prop == "value" else defaults.get((cid, prop)))
        try:
            fn(*args)
            ok += 1
        except Exception as e:
            bad += 1
            tb = traceback.extract_tb(e.__traceback__)
            loc = next((f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in reversed(tb)
                        if f.filename.endswith("overview_free.py")), "?")
            print(f"  FAIL {fn.__name__}: {type(e).__name__}: {str(e)[:110]}  [{loc}]")
    print(f"  {ok} ok, {bad} failed")
