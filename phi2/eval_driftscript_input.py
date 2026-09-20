"""Phase 3 eval: same protocol as eval_baseline.py (direct A/B/C classification), but with
the DriftScript-augmented prompt (PROMPT_TEMPLATE_LETTER_DRIFTSCRIPT), using our own adapter
trained by train_driftscript_input.py. Compare its accuracy against phase 1's baseline_eval
results to see whether DriftScript context helps.

Usage:
    python eval_driftscript_input.py --adapter adapters/driftscript-input --limit 200
"""
from __future__ import annotations

import argparse
import os

import common


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--adapter", default=os.path.join(common.ADAPTERS_DIR, "driftscript-input"))
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    print(f"Loading {common.BASE_MODEL_ID} + adapter {args.adapter} on {common.DEVICE}...")
    model, tokenizer = common.load_base_and_trained_adapter(args.adapter)

    df = common.load_split("test")
    rows = df.iloc[:args.limit] if args.limit else df

    results = []
    for _, row in rows.iterrows():
        prompt = common.PROMPT_TEMPLATE_LETTER_DRIFTSCRIPT.format(
            context=row["context"],
            driftscript_knowledge=common.join_driftscript_knowledge(row["driftscript_knowledge"]),
            question=row["question_raw"],
            driftscript_question=row["driftscript_question"],
        )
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
        if not args.quiet:
            r = results[-1]
            print(f"  [{'OK' if r['correct'] else 'MISS'}] {r['id']} ({r['difficulty']}): "
                  f"predicted={r['predicted_label']} (raw={generated!r}) reference={r['reference_answer']}")

    summary = common.summarize(results)
    common.save_results("driftscript_input_eval", summary, results)


if __name__ == "__main__":
    main()
