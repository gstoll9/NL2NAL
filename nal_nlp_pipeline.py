import os
import sys
import json
import argparse
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

from english_nal_bridge import translate_sentence, translate_sentence_to_narsese, TranslationError

output_dir = os.path.join(SCRIPT_DIR, "artifacts", "nal_nlp_output")

# The paper's own worked examples (Section 5), labeled by dependency case,
# for direct comparison against the expected NAL formulas quoted in the
# article. Covers all 15 documented case categories.
DEFAULT_SENTENCES = [
    ("1a", "Clinton defeated Dole"),
    ("1b", "Dole was defeated by Clinton"),
    ("1c", "This toy is red"),
    ("1d", "Roses are flowers"),
    ("1e", "We are in the barn"),
    ("1f", "The important thing is to keep calm"),
    ("2a", "Ana teaches Logic"),
    ("3a", "Ana teaches the students Logic"),
    ("4a", "Taking a nap will relax you"),
    ("4b", "That she lied was suspected by everyone"),
    ("4c", "Taking a nap is relaxing"),
    ("4d", "What she said is a proverb"),
    ("4e", "To hike in the mountains is to experience nature"),
    ("5a", "He says you like flowers"),
    ("5b", "Ana is delighted that you could help"),
    ("5c", "The boss said to start digging"),
    ("6a", "I consider her honest"),
    ("6b", "Susan is liable to be arrested"),
    ("7a", "They will arrive in Boston"),
    ("7b", "They will arrive on Friday"),
    ("7c", "Ana teaches Logic to the students"),
    ("7d", "The cat was chased by a dog"),
    ("7e", "He is afraid of sharks"),
    ("7f", "The director is 65 years old"),
    ("8a", "There is a ghost in the room"),
    ("8b", "It is clear that we should decline"),
    ("8c", "There are children"),
    ("9a", "The accident happened as night was falling"),
    ("9b", "They drove beyond where the city ends"),
    ("9c", "He is a teacher, although he no longer teaches"),
    ("9d", "If you know who did it, you should tell the teacher"),
    ("9e", "He talked to you in order to secure the account"),
    ("9f", "I am in my house since I caught a cold"),
    ("9g", "John can speak English as fluently as his teacher can"),
    ("9h", "He spent a lot of money as if he was rich"),
    ("10a", "Ana rarely drinks coffee"),
    ("10b", "About 200 people came"),
    ("10c", "Tom is almost always busy"),
    ("10d", "Tom does not like Italian food"),
    ("11a", "Some of the toys are red"),
    ("11b", "Toys for children are cute"),
    ("12a", "Sam, my brother, arrived"),
    ("13a", "Sam spend forty dollars"),
    ("14a", "My sister has a parakeet named Cookie"),
    ("14b", "He is a teacher whom the students really love"),
    ("15a", "Canaries are yellow"),
    ("15b", "Ana is taller than Tom"),
    ("15c", "Ana is as tall as Tom"),
    ("15d", "Ana is the tallest in the group"),
]


def main():
    parser = argparse.ArgumentParser(
        description="Translate English sentences to Narsese via the vendored english-nal Prolog "
        "reference implementation (Stanford Parser + Stanford NER + wordnet-prolog), compiling "
        "through DriftScript with the DriftNARS compiler."
    )
    parser.add_argument("sentences", nargs="*", help="Sentences to translate. Defaults to the paper's own examples.")
    args = parser.parse_args()

    cases = [(None, s) for s in args.sentences] if args.sentences else DEFAULT_SENTENCES

    results = []
    for case, sentence in cases:
        label = f"[{case}] " if case else ""
        print(f"\n=== {label}{sentence} ===")
        try:
            driftscript = translate_sentence(sentence)
            narsese = translate_sentence_to_narsese(sentence)
        except TranslationError as e:
            result = {"case": case, "sentence": sentence, "error": str(e)}
            print(f"ERROR: {e}")
        except Exception as e:
            # A bug in this bridge's own compiler (as opposed to a
            # TranslationError from english-nal/DriftNARS itself) - record
            # it and keep going rather than aborting the whole batch.
            result = {"case": case, "sentence": sentence, "error": f"{type(e).__name__}: {e}"}
            print(f"UNEXPECTED ERROR: {type(e).__name__}: {e}")
        else:
            for line in narsese:
                print(" ", line)
            status = "PASSED" if narsese else "EMPTY"
            print(f"Translation: {status}")
            result = {
                "case": case,
                "sentence": sentence,
                "driftscript": driftscript,
                "narsese": narsese,
                "validation_passed": bool(narsese),
            }
        results.append(result)

    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(output_dir, f"results_{timestamp}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    passed = sum(1 for r in results if r.get("validation_passed"))
    print(f"\n{passed}/{len(results)} sentences produced valid Narsese.")
    print(f"Results written to {output_path}")


if __name__ == "__main__":
    main()
