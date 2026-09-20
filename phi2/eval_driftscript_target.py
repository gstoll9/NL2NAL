"""Phase 2 eval: generate DriftScript from NL context+claim using our trained adapter, then
compile+run it through DriftNARS (reusing benchmarks/driftnars_reasoning_eval.py's compile
+run helpers and benchmarks/ona_reasoning_eval.py's frequency thresholds) to get a final
True/False/Uncertain answer, scored against the dataset's own `answer` column.

Generation is sequential (single shared MPS GPU), but the compile+run step per row is an
independent CPU-bound subprocess call, so it's parallelized across a process pool.

Usage:
    python eval_driftscript_target.py --adapter adapters/driftscript-target --limit 200
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from typing import List, Optional, Tuple

import common

sys.path.insert(0, os.path.join(common.REPO_ROOT, "benchmarks"))
from driftnars_reasoning_eval import (  # noqa: E402
    DEFAULT_DRIFTNARS_BINARY,
    DEFAULT_DRIFTSCRIPT_BINARY,
    compile_driftscript,
    run_driftnars,
)
from ona_reasoning_eval import label_from_frequency, parse_answer  # noqa: E402


def split_generated_driftscript(text: str) -> Tuple[List[str], Optional[str]]:
    """Splits the model's generated DriftScript blob into knowledge lines and the trailing
    `(ask ...)` question line. Returns (knowledge, None) if no ask-line is found."""
    lines = [ln.strip() for ln in text.strip().split("\n") if ln.strip()]
    question_idx = None
    for i, ln in enumerate(lines):
        if ln.startswith("(ask"):
            question_idx = i
    if question_idx is None:
        return lines, None
    knowledge = lines[:question_idx] + lines[question_idx + 1:]
    return knowledge, lines[question_idx]


def compile_and_run(knowledge: List[str], question: Optional[str], cycles: int) -> Tuple[str, Optional[float], Optional[str]]:
    """Worker function (runs in a subprocess): compiles+runs one row's DriftScript through
    DriftNARS. Returns (predicted_label, frequency, error)."""
    if question is None:
        return "Uncertain", None, "no (ask ...) line found in generated output"
    try:
        narsese = compile_driftscript(DEFAULT_DRIFTSCRIPT_BINARY, knowledge, question, cycles=cycles)
        stdout = run_driftnars(DEFAULT_DRIFTNARS_BINARY, narsese)
        freq = parse_answer(stdout)
        return label_from_frequency(freq), freq, None
    except Exception as e:
        return "Uncertain", None, str(e)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--adapter", default=os.path.join(common.ADAPTERS_DIR, "driftscript-target"))
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--max-new-tokens", type=int, default=512)
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument("--workers", type=int, default=os.cpu_count(), help="Parallel DriftNARS compile+run workers")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    print(f"Loading {common.BASE_MODEL_ID} + adapter {args.adapter} on {common.DEVICE}...")
    model, tokenizer = common.load_base_and_trained_adapter(args.adapter)

    df = common.load_split("test")
    rows = df.iloc[:args.limit] if args.limit else df

    # Generation is sequential (single shared GPU).
    generations = []
    for _, row in rows.iterrows():
        prompt = common.PROMPT_TEMPLATE_DRIFTSCRIPT_TARGET.format(context=row["context"], question=row["question_raw"])
        generated = common.generate(model, tokenizer, prompt, max_new_tokens=args.max_new_tokens)
        knowledge, question = split_generated_driftscript(generated)
        generations.append((row, generated, knowledge, question))
        if not args.quiet:
            print(f"  generated {row['id']}")

    # Compile+run each row's DriftScript through DriftNARS in parallel (independent, CPU-bound subprocesses).
    print(f"Compiling+running {len(generations)} rows through DriftNARS with {args.workers} workers...")
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(compile_and_run, knowledge, question, args.cycles)
                   for _, _, knowledge, question in generations]
        outcomes = [f.result() for f in futures]

    results = []
    for (row, generated, knowledge, question), (predicted, freq, error) in zip(generations, outcomes):
        correct = predicted == row["answer"]
        result = {
            "id": row["id"],
            "difficulty": row["difficulty"],
            "reference_answer": row["answer"],
            "predicted_label": predicted,
            "frequency": freq,
            "generated_driftscript": generated,
            "correct": correct,
        }
        if error:
            result["error"] = error
        results.append(result)
        if not args.quiet:
            suffix = f" ERROR: {error}" if error else ""
            print(f"  [{'OK' if correct else 'MISS'}] {row['id']} ({row['difficulty']}): "
                  f"predicted={predicted} (freq={freq}) reference={row['answer']}{suffix}")

    summary = common.summarize(results)
    common.save_results("driftscript_target_eval", summary, results)


if __name__ == "__main__":
    main()
