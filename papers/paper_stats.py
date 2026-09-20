"""Recomputes every per-(model, grounding level, notation) figure in narsese_vs_driftscript.md
(§3.10-§3.12, §4.2) from artifacts/nars_reasoning_output/: pooled over the e/m/h priming
files (mixed excluded), latest file per configuration, scored by DriftNARS.

    python papers/paper_stats.py                      # the three small models
    python papers/paper_stats.py claude-haiku-4-5     # one model
"""
import glob, json, os, re, pickle, sys, statistics
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR); os.chdir(ROOT_DIR)
import pandas as pd
sys.path.insert(0, "dashboard")
from nars_timing_dashboard import PRICING, CACHE_TTL_SECONDS, call_fields

RE = re.compile(r"^(\d{8}_\d{6})_(driftscript|narsese|fol)_(\d+)_([012])_([emhx]{1,2})\.jsonl$")
ROOT = "artifacts/nars_reasoning_output"
v03 = pd.read_pickle("benchmarks/NARS-Reasoning/NARS_Reasoning_v03_test.pkl")
DIFF = dict(zip(v03["id"], v03["difficulty"]))
MODELS = sys.argv[1:] or ["gemini-3.5-flash-lite", "gpt-5.6-luna", "claude-haiku-4-5"]

def load(model, bench, lang, level, fewshots=("e", "m", "h")):
    """All rows + all calls for a (model, bench, lang, level), pooled over the few-shot letters.
    Level-1 flash-lite NARS uses 30-row cells named `ee`,`em`,... — first letter is few-shot."""
    sub = "" if bench == "nars" else "folio"
    rows, calls, files, latest = [], [], [], {}
    for f in sorted(glob.glob(os.path.join(ROOT, model, sub, "*.jsonl"))):
        m = RE.match(os.path.basename(f))
        if not m or m.group(2) != lang or int(m.group(4)) != level: continue
        d = m.group(5)
        if d[0] not in fewshots: continue
        latest[d] = f   # sorted by name = by timestamp, so the last one wins (dashboard's is_latest)
    for d, f in latest.items():
        files.append(f)
        for l in open(f):
            if l.strip():
                r = json.loads(l); r["_fewshot"] = d[0]; rows.append(r)
        tp = f.replace(".jsonl", "_times.pkl")
        if os.path.exists(tp):
            t = pickle.load(open(tp, "rb"))
            run_calls = []
            for e in t["gemini_api_calls"]:
                el, meta = call_fields(e)
                g = lambda k: int(getattr(meta, k, None) or 0) if meta is not None else 0
                run_calls.append((el, g("prompt_token_count"), g("cached_content_token_count"), g("candidates_token_count"), g("thoughts_token_count")))
            calls.append((run_calls, sum(1 for l in open(f) if l.strip())))
    return rows, calls, files

def ok(r, side): return bool(r.get(f"{side}_validation_passed"))
def answered(r): return r.get("driftnars_freq") is not None
def correct(r): return r.get("driftnars_label") == r["answer"]
def generous_correct(r):
    lab = r.get("driftnars_label") or "Uncertain"
    return lab == r["answer"]

def stats(rows):
    n = len(rows)
    if not n: return None
    both = [r for r in rows if ok(r, "context") and ok(r, "question")]
    ans = [r for r in both if answered(r)]
    corr = [r for r in rows if correct(r)]
    derived_correct = [r for r in ans if correct(r)]
    s = dict(n=n, ctx=sum(ok(r, "context") for r in rows), q=sum(ok(r, "question") for r in rows),
             both=len(both), answered=len(ans), precision=(len(derived_correct), len(ans)),
             strict=len(corr), generous=sum(generous_correct(r) for r in rows),
             derived_correct=len(derived_correct), silent_correct=len(corr) - len(derived_correct),
             agree=sum(1 for r in both if r.get("driftnars_label") == r.get("ona_label") and r.get("driftnars_freq") == r.get("ona_freq")),
             unc_answered=sum(1 for r in ans if r["answer"] == "Uncertain"),
             majority=sum(1 for r in rows if r["answer"] == "Uncertain"))
    by = {}
    for d in ("easy", "medium", "hard"):
        sub = [r for r in rows if DIFF.get(r["id"]) == d]
        if sub: by[d] = dict(n=len(sub), ctx=sum(ok(r,"context") for r in sub), both=sum(ok(r,"context") and ok(r,"question") for r in sub))
    s["by_eval"] = by
    byf = {}
    for fs in ("e", "m", "h"):
        sub = [r for r in rows if r["_fewshot"] == fs]
        if sub: byf[fs] = dict(n=len(sub), both=sum(ok(r,"context") and ok(r,"question") for r in sub))
    s["by_fewshot"] = byf
    return s

def cost(model, calls):
    p = PRICING.get(model)
    if not p or not calls: return None
    total = 0.0; rows = 0; out_tok = []; lat = []; cache_tok = None
    for run_calls, nrows in calls:
        rows += nrows
        for el, prompt, cached, out, th in run_calls:
            total += cached * p["cache_hit"] / 1e6 + (prompt - cached) * p["input"] / 1e6 + (out + th) * p["output"] / 1e6
            out_tok.append(out); lat.append(el)
        if run_calls:
            total += run_calls[0][2] * (CACHE_TTL_SECONDS / 3600) * p["storage"] / 1e6
            cache_tok = run_calls[0][2]
    return dict(usd=total, rows=rows, cents_per_row=100 * total / rows, mean_out=statistics.mean(out_tok), mean_lat=statistics.mean(lat),
                median_lat=statistics.median(lat), cache_tokens=cache_tok, calls=len(out_tok))

def pct(a, b): return f"{100*a/b:.1f}%" if b else "—"

for model in MODELS:
    print(f"\n{'='*100}\n{model}\n{'='*100}")
    for bench in ("nars", "folio"):
        for level in (1, 2):
            for lang in ("driftscript", "narsese"):
                rows, calls, files = load(model, bench, lang, level)
                s = stats(rows)
                if not s: continue
                c = cost(model, calls)
                print(f"\n[{bench}] level {level} {lang}: N={s['n']} ({len(files)} files)")
                print(f"  ctx valid {s['ctx']}/{s['n']} ({pct(s['ctx'],s['n'])}) | q valid {s['q']}/{s['n']} ({pct(s['q'],s['n'])}) | both {s['both']}/{s['n']} ({pct(s['both'],s['n'])})")
                print(f"  answered {s['answered']}/{s['n']} ({pct(s['answered'],s['n'])}) | answered|valid {pct(s['answered'],s['both'])} | precision {s['precision'][0]}/{s['precision'][1]} ({pct(*s['precision'])})")
                print(f"  strict {s['strict']}/{s['n']} ({pct(s['strict'],s['n'])}) | generous {s['generous']}/{s['n']} ({pct(s['generous'],s['n'])}) | derived-correct {s['derived_correct']} silent-correct {s['silent_correct']} | engines agree {s['agree']}/{s['both']} | gold-Unc answered {s['unc_answered']} | majority {pct(s['majority'],s['n'])}")
                if bench == "nars":
                    print("  by eval:   " + "  ".join(f"{d}: ctx {pct(v['ctx'],v['n'])} both {pct(v['both'],v['n'])}" for d, v in s["by_eval"].items()))
                print("  by fewshot: " + "  ".join(f"{d}: both {pct(v['both'],v['n'])}" for d, v in s["by_fewshot"].items()))
                if c:
                    per_corr = 100 * c["usd"] / s["strict"] if s["strict"] else float("nan")
                    per_der = 100 * c["usd"] / s["answered"] if s["answered"] else float("nan")
                    print(f"  cost: ${c['usd']:.4f} over {c['rows']} rows ({c['calls']} calls) = {c['cents_per_row']:.3f}¢/row | ¢/correct {per_corr:.3f} | ¢/correct-derivation {per_der:.3f} | mean out {c['mean_out']:.0f} tok | mean lat {c['mean_lat']:.2f}s | cache tok {c['cache_tokens']}")
