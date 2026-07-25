import os
import sys
import json
import argparse
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "NL2Logic-main"))

from nal_translation import translate_sentence, MISSING_CASES
from driftscript_pipeline import validate_driftscript

output_dir = os.path.join(SCRIPT_DIR, "artifacts", "nal_nlp_output")

# Paper's own worked examples (Section 5), labeled by dependency case, for
# direct comparison against the expected NAL formulas quoted in the article.
DEFAULT_SENTENCES = [
    ("1a", "Clinton defeated Dole"),
    ("1b", "Dole was defeated by Clinton"),
    ("1c", "This toy is red"),
    ("1d", "Roses are flowers"),
    ("2a", "Ana teaches Logic"),
    ("3a", "Ana teaches the students Logic"),
    ("7a", "They will arrive in Boston"),
    ("7b", "They will arrive on Friday"),
    ("7c", "Ana teaches Logic to the students"),
    ("7d", "The cat was chased by a dog"),
    ("7e", "He is afraid of sharks"),
    ("9c", "He is a teacher, although he no longer teaches"),
    ("9d", "If you know who did it, you should tell the teacher"),
    ("10a", "Ana rarely drinks coffee"),
    ("10d", "Tom does not like Italian food"),
    ("12a", "Sam, my brother, arrived"),
    ("13a", "Sam spend forty dollars"),
    ("15a", "Canaries are yellow"),
    ("15b", "Ana is taller than Tom"),
    ("15c", "Ana is as tall as Tom"),
    ("15d", "Ana is the tallest in the group"),
]


def main():
    parser = argparse.ArgumentParser(
        description="Translate English sentences to DriftScript via the rule-based NAL_NLP_Translation "
        "pipeline (dependency parsing + NER + WordNet hypernyms) and validate against the DriftNARS compiler."
    )
    parser.add_argument("sentences", nargs="*", help="Sentences to translate. Defaults to the paper's own examples.")
    args = parser.parse_args()

    cases = [(None, s) for s in args.sentences] if args.sentences else DEFAULT_SENTENCES

    results = []
    for case, sentence in cases:
        label = f"[{case}] " if case else ""
        print(f"\n=== {label}{sentence} ===")
        try:
            statements = translate_sentence(sentence)
        except Exception as e:
            result = {"case": case, "sentence": sentence, "error": str(e)}
            print(f"ERROR: {e}")
        else:
            valid, message = validate_driftscript(statements)
            for s in statements:
                print(" ", s)
            status = "PASSED" if valid else "FAILED"
            print(f"Validation: {status}")
            if not valid:
                print(message)
            result = {
                "case": case,
                "sentence": sentence,
                "driftscript": statements,
                "validation_passed": valid,
                "validation_message": message,
            }
        results.append(result)

    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(output_dir, f"results_{timestamp}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    passed = sum(1 for r in results if r.get("validation_passed"))
    print(f"\n{passed}/{len(results)} sentences produced valid DriftScript.")
    print(f"Not yet implemented (see nal_translation.MISSING_CASES): {MISSING_CASES}")
    print(f"Results written to {output_path}")


if __name__ == "__main__":
    main()
