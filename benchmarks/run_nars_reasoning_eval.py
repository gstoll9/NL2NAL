"""CLI runner for nars_reasoning_eval.py - evaluate a translation backend
against the NARS-Reasoning-v0.1 benchmark and save the DriftScript and
Narsese output for every sentence.

Usage:
    python run_nars_reasoning_eval.py --backend nl2narsese --limit 50
    python run_nars_reasoning_eval.py --backend english_nal --limit 50
    python run_nars_reasoning_eval.py --backend nl2narsese --start 50 --limit 150   # continue past row 50
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime

from nars_reasoning_eval import (
    evaluate,
    load_test_split,
    make_english_nal_translate_fn,
    make_nl2narsese_translate_fn,
    summarize,
)

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_SCRIPT_DIR)
_OUTPUT_DIR = os.path.join(_REPO_ROOT, "artifacts", "nal_nlp_output")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["nl2narsese", "english_nal"], default="nl2narsese")
    parser.add_argument("--start", type=int, default=0, help="row offset to start from")
    parser.add_argument("--limit", type=int, default=50, help="number of rows to evaluate")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    print("Loading NARS-Reasoning-v0.1 test split...", flush=True)
    df = load_test_split()
    print(f"Loaded {len(df)} rows.", flush=True)

    translate_fn = (
        make_nl2narsese_translate_fn() if args.backend == "nl2narsese" else make_english_nal_translate_fn()
    )

    t0 = time.time()
    results = evaluate(df, translate_fn, start=args.start, limit=args.limit, verbose=not args.quiet)
    elapsed = time.time() - t0

    summary = summarize(results)
    summary["backend"] = args.backend
    summary["start"] = args.start
    summary["limit"] = args.limit
    summary["elapsed_seconds"] = round(elapsed, 1)
    summary["elapsed_per_row_seconds"] = round(elapsed / max(summary["rows"], 1), 2)
    print(f"\nElapsed: {elapsed:.1f}s ({summary['elapsed_per_row_seconds']:.2f}s/row)", flush=True)

    os.makedirs(_OUTPUT_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(
        _OUTPUT_DIR, f"nars_reasoning_v01_{args.backend}_results_rows{args.start}-{args.start + len(results)}_{timestamp}.json"
    )
    with open(output_path, "w") as f:
        json.dump({"summary": summary, "results": results}, f, indent=2)
    print(f"Saved results to {output_path}", flush=True)


if __name__ == "__main__":
    main()
