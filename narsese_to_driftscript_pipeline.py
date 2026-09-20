import os
import sys
import json
import argparse
from datetime import datetime

from narsese_to_driftscript import (
    parse_sentence,
    compile_sentence,
    sentences_equivalent,
    NarseseSyntaxError,
)
from wiki_driftscript_pipeline import validate_driftscript

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Table 9's 20 DriftScript<->Narsese translation examples (papers/DriftScript.pdf,
# Appendix A), Narsese column, used here as the ground-truth demo/test set for the
# reverse direction. Rows 15, 16, and 17 are corrected from the paper's own text:
# the paper shows DriftScript source truncated with "..." for rows 15/16 (space
# constraints), and row 17 bare with no sentence punctuation - all three were
# re-derived by compiling the full, unabbreviated DriftScript equivalent via
# DriftNARS-main/bin/driftscript directly and using its actual output as ground
# truth, rather than trusting the paper table's abbreviated text for these three.
DEFAULT_STATEMENTS = [
    "<robin --> bird>.",                                # 1
    "<cat <-> dog>.",                                    # 2
    "<rain ==> wet>.",                                   # 3
    "<A =/> B>.",                                        # 4
    "<A <=> B>.",                                        # 5
    "<Tweety |-> bird>.",                                # 6
    "light_on. :|:",                                     # 7
    "light_off! :|:",                                    # 8
    "<robin --> animal>?",                               # 9
    "<?1 --> animal>?",                                  # 10
    "<(a &/ b) =/> c>.",                                 # 11
    "<{SELF} --> agent>.",                               # 12
    "<x --> [bright]>.",                                 # 13
    "<(*, A, B) --> rel>.",                              # 14
    "<<$1 --> bird> ==> <$1 --> animal>>.",               # 15 (corrected, verified live)
    "<(light_on &/ ^press) =/> light_off>.",              # 16 (corrected, verified live)
    "<(*, {SELF}, park) --> ^goto>.",                    # 17 (punctuation added)
    "(A && B).",                                         # 18
    "(-- A).",                                           # 19
    "(A || B).",                                         # 20
]

output_folder = os.path.join("artifacts", "narsese_to_driftscript_output")
output_dir = os.path.join(SCRIPT_DIR, output_folder)


def translate_statement(narsese: str) -> dict:
    """Parses one Narsese sentence, compiles it to DriftScript, validates the
    DriftScript by recompiling it with DriftNARS-main/bin/driftscript (via
    driftscript_pipeline.validate_driftscript, one statement at a time since the
    binary aborts its whole stdin batch on the first compile error), then
    re-parses the compiler's own recompiled Narsese and checks it's structurally
    equivalent to the original - catching a translation that compiles
    successfully but isn't actually equivalent to the input."""
    result = {"narsese_input": narsese}

    try:
        sentence = parse_sentence(narsese)
    except NarseseSyntaxError as e:
        result.update(
            driftscript_output=None,
            validation_passed=False,
            validation_message=f"parse error: {e}",
            recompiled_narsese=None,
            round_trip_passed=False,
        )
        return result

    driftscript = compile_sentence(sentence)
    result["driftscript_output"] = driftscript

    valid, message = validate_driftscript([driftscript])
    result["validation_passed"] = valid
    result["validation_message"] = message

    if not valid:
        result["recompiled_narsese"] = None
        result["round_trip_passed"] = False
        return result

    recompiled = next((line for line in message.splitlines() if line.strip()), "")
    result["recompiled_narsese"] = recompiled
    try:
        result["round_trip_passed"] = sentences_equivalent(sentence, parse_sentence(recompiled))
    except NarseseSyntaxError as e:
        result["round_trip_passed"] = False
        result["round_trip_error"] = str(e)
    return result


def run_corpus_regression(corpus_path: str) -> list:
    """Optional larger, organic stress test: every Narsese line already produced
    by the nl2narsese pipeline's NARS-Reasoning-v0.1 benchmark run (compiler-
    validated when it was generated, but not hand-verified against the paper the
    way DEFAULT_STATEMENTS is) - gated behind --corpus, never run by default."""
    with open(corpus_path) as f:
        data = json.load(f)
    narsese_lines = [
        n
        for row in data["results"]
        for s in row["sentences"]
        for n in (s.get("narsese") or [])
    ]
    return [translate_statement(n) for n in narsese_lines]


def main():
    parser = argparse.ArgumentParser(
        description="Translate Narsese to DriftScript and validate by round-tripping through the DriftNARS compiler."
    )
    parser.add_argument(
        "statements", nargs="*", help="Narsese sentences to translate. Defaults to Table 9's 20 examples."
    )
    parser.add_argument(
        "--corpus",
        action="store_true",
        help="Also run the large nars_reasoning_v01_nl2narsese_results_full200.json regression corpus.",
    )
    args = parser.parse_args()

    statements = args.statements or DEFAULT_STATEMENTS

    results = []
    for statement in statements:
        print(f"\n=== {statement} ===")
        result = translate_statement(statement)
        if result.get("driftscript_output"):
            print(f"DriftScript: {result['driftscript_output']}")
        status = "PASSED" if result.get("validation_passed") else "FAILED"
        print(f"Compile: {status}")
        if not result.get("validation_passed"):
            print(result.get("validation_message"))
        else:
            rt_status = "PASSED" if result.get("round_trip_passed") else "FAILED"
            print(f"Round-trip: {rt_status} (recompiled: {result.get('recompiled_narsese')})")
        results.append(result)

    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(output_dir, f"results_{timestamp}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    passed = sum(1 for r in results if r.get("validation_passed") and r.get("round_trip_passed"))
    print(f"\n{passed}/{len(results)} statements round-tripped successfully.")
    print(f"Results written to {output_path}")

    if args.corpus:
        corpus_path = os.path.join(
            SCRIPT_DIR, "artifacts", "nal_nlp_output", "nars_reasoning_v01_nl2narsese_results_full200.json"
        )
        print(f"\nRunning corpus regression from {corpus_path} ...")
        corpus_results = run_corpus_regression(corpus_path)
        corpus_output_path = os.path.join(output_dir, f"corpus_results_{timestamp}.json")
        with open(corpus_output_path, "w", encoding="utf-8") as f:
            json.dump(corpus_results, f, indent=2)
        c_passed = sum(1 for r in corpus_results if r.get("validation_passed") and r.get("round_trip_passed"))
        print(f"corpus: {c_passed}/{len(corpus_results)} statements round-tripped successfully.")
        print(f"Corpus results written to {corpus_output_path}")


if __name__ == "__main__":
    main()
