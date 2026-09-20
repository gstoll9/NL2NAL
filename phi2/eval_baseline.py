"""Phase 1: evaluate the released MinaGabriel/phi2-2.7b-lora-nars-adapter as-is, on pure
natural-language input, replicating the original inference protocol exactly (no DriftScript).

The model card's prompt template has a `{question}` slot that's ambiguous between the
dataset's `question` column (interrogative, includes boilerplate) and `question_raw` (the
bare declarative claim, matching the paper's own wording "context and claim"). Run --pilot
first to decide which one to use for the full run.

Usage:
    python eval_baseline.py --pilot                          # 20-row pilot, both fields
    python eval_baseline.py --field question_raw              # full 200-row test run
"""
from __future__ import annotations

import argparse

import common


def run(model, tokenizer, df, field: str, limit: int, verbose: bool = True) -> list[dict]:
    results = []
    rows = df.iloc[:limit] if limit else df
    for _, row in rows.iterrows():
        prompt = common.PROMPT_TEMPLATE_LETTER.format(context=row["context"], question=row[field])
        generated = common.generate(model, tokenizer, prompt, max_new_tokens=5)
        letter = common.extract_letter(generated)
        predicted = common.LETTER_TO_ANSWER.get(letter, "Uncertain")
        correct = predicted == row["answer"]
        results.append({
            "id": row["id"],
            "difficulty": row["difficulty"],
            "reference_answer": row["answer"],
            "predicted_label": predicted,
            "raw_generation": generated,
            "correct": correct,
        })
        if verbose:
            r = results[-1]
            print(f"  [{'OK' if r['correct'] else 'MISS'}] {r['id']} ({r['difficulty']}): "
                  f"predicted={r['predicted_label']} (raw={generated!r}) reference={r['reference_answer']}")
    return results


def label_distribution(results: list[dict]) -> dict:
    dist: dict[str, int] = {}
    for r in results:
        dist[r["predicted_label"]] = dist.get(r["predicted_label"], 0) + 1
    return dist


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", action="store_true", help="Run a 20-row pilot with both question fields")
    parser.add_argument("--field", choices=["question", "question_raw"], default="question_raw",
                         help="Which dataset column fills the prompt's {question} slot for a full run")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    print(f"Loading {common.BASE_MODEL_ID} + {common.RELEASED_ADAPTER_ID} on {common.DEVICE}...")
    model, tokenizer = common.load_base_and_released_adapter()

    df = common.load_split("test")

    if args.pilot:
        for field in ("question", "question_raw"):
            print(f"\n=== Pilot: field={field} ===")
            results = run(model, tokenizer, df, field, limit=20, verbose=not args.quiet)
            dist = label_distribution(results)
            summary = common.summarize(results)
            print(f"  label distribution: {dist}")
        return

    print(f"\n=== Full run: field={args.field}, limit={args.limit} ===")
    results = run(model, tokenizer, df, args.field, limit=args.limit, verbose=not args.quiet)
    dist = label_distribution(results)
    print(f"label distribution: {dist}")
    summary = common.summarize(results)
    summary["field"] = args.field
    common.save_results("baseline_eval", summary, results)


if __name__ == "__main__":
    main()
