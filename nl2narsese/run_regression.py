"""Dev-loop + regression harness for nl2narsese/bridge.py.

Runs the paper's DEFAULT_SENTENCES (imported read-only from
nal_nlp_pipeline.py at the project root - never edited by this script)
through nl2narsese's translated-and-fixed rewrite, and diffs the result
against nl2narsese/baseline_results.json (captured once from the
unmodified, vendored english_nal_bridge.py - see translation/README.md).

Each edit to a .pl file under translation/ only takes effect in a freshly
started swipl process (Prolog consults its source at process startup), so
every invocation of this script starts its own fresh translation_server.pl
subprocess via bridge.py - there is no persistent dev-loop process to
restart by hand between edits.

Usage:
    python run_regression.py --cases 8c,9c,9d,12a,14a,14b,15d   # fast pass
    python run_regression.py --full                             # all 49
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_SCRIPT_DIR)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

try:  # the harness was renamed; keep working against either name
    from english_nal_pipeline import DEFAULT_SENTENCES  # noqa: E402
except ModuleNotFoundError:  # pragma: no cover - pre-rename checkouts
    from nal_nlp_pipeline import DEFAULT_SENTENCES  # noqa: E402

import bridge  # noqa: E402
from bridge import TranslationError  # noqa: E402

BASELINE_PATH = os.path.join(_SCRIPT_DIR, "baseline_results.json")


def load_baseline() -> dict:
    with open(BASELINE_PATH) as f:
        return json.load(f)


def run_cases(cases: list[tuple[str, str]], baseline: dict) -> dict:
    results = {}
    matched = mismatched = newly_passing = newly_failing = errored = 0

    for case, sentence in cases:
        base = baseline.get(case)
        print(f"=== [{case}] {sentence}", flush=True)
        try:
            narsese = bridge.nl_to_narsese(sentence)
            results[case] = {"sentence": sentence, "status": "pass", "narsese": narsese}
            print("  PASS:", narsese, flush=True)
            if base is not None and base["status"] == "pass":
                if narsese == base["narsese"]:
                    matched += 1
                else:
                    mismatched += 1
                    print(f"  MISMATCH vs baseline: {base['narsese']}", flush=True)
            elif base is not None and base["status"] == "error":
                newly_passing += 1
                print(f"  (previously errored in baseline: {base['error']})", flush=True)
        except TranslationError as e:
            results[case] = {"sentence": sentence, "status": "error", "error": str(e)}
            print("  ERROR:", e, flush=True)
            errored += 1
            if base is not None and base["status"] == "pass":
                newly_failing += 1
                print("  REGRESSION: previously passed in baseline", flush=True)

    print()
    print(f"{len(cases)} cases run: {len(cases) - errored} passed, {errored} errored")
    print(f"  matched baseline: {matched}")
    print(f"  mismatched vs baseline: {mismatched}")
    print(f"  newly passing (baseline had errored): {newly_passing}")
    print(f"  regressions (baseline passed, now errors): {newly_failing}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--cases", help="comma-separated case ids, e.g. 8c,9c,9d")
    group.add_argument("--full", action="store_true", help="run all DEFAULT_SENTENCES")
    parser.add_argument("--out", help="write results JSON to this path")
    args = parser.parse_args()

    baseline = load_baseline()
    sentence_by_case = dict(DEFAULT_SENTENCES)

    if args.full:
        cases = list(DEFAULT_SENTENCES)
    else:
        ids = [c.strip() for c in args.cases.split(",") if c.strip()]
        missing = [c for c in ids if c not in sentence_by_case]
        if missing:
            raise SystemExit(f"unknown case id(s): {missing}")
        cases = [(c, sentence_by_case[c]) for c in ids]

    results = run_cases(cases, baseline)

    if args.out:
        with open(args.out, "w") as f:
            json.dump(results, f, indent=2)


if __name__ == "__main__":
    main()
