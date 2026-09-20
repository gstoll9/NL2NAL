import os
import sys
import json
import argparse
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "NL2Logic-main"))

from pipeline import Pipeline
from ast_rl import to_driftscript
from wiki_driftscript_pipeline import validate_driftscript

DEFAULT_SENTENCES = [
    "Alice sings.",
    "Every student who studies hard passes the exam.",
    "Alice loves Bob and Bob loves Alice.",
    "No one who does not want to be addicted to caffeine is unaware that caffeine is a drug.",
    "John gave Mary a book.",
]

output_folder = os.path.join("artifacts", "nl2logic_output")
output_dir = os.path.join(SCRIPT_DIR, output_folder)


def translate_sentence(pipeline: Pipeline, sentence: str) -> dict:
    """Parse one NL sentence to a FOL AST via NL2Logic, convert it to DriftScript,
    and validate the result by compiling it with DriftNARS-main/bin/driftscript."""
    ast = pipeline.rephrase_and_parse(sentence)
    driftscript = to_driftscript(ast)
    valid, message = validate_driftscript([driftscript])
    return {
        "sentence": sentence,
        "fol": str(ast).strip(),
        "driftscript": driftscript,
        "validation_passed": valid,
        "validation_message": message,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Translate NL sentences to DriftScript via NL2Logic and validate against the DriftNARS compiler."
    )
    parser.add_argument("sentences", nargs="*", help="Sentences to translate. Defaults to a small demo set.")
    parser.add_argument("--llm", default="gemini", choices=["gemini", "openai", "ollama", "vllm"])
    parser.add_argument("--model", default=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"))
    args = parser.parse_args()

    sentences = args.sentences or DEFAULT_SENTENCES
    pipeline = Pipeline(llm=args.llm, model=args.model, logging=True)

    results = []
    for sentence in sentences:
        print(f"\n=== {sentence} ===")
        try:
            result = translate_sentence(pipeline, sentence)
        except Exception as e:
            result = {"sentence": sentence, "error": str(e)}
            print(f"ERROR: {e}")
        else:
            print(f"FOL: {result['fol']}")
            print(f"DriftScript: {result['driftscript']}")
            status = "PASSED" if result["validation_passed"] else "FAILED"
            print(f"Validation: {status}")
            if not result["validation_passed"]:
                print(result["validation_message"])
        results.append(result)

    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(output_dir, f"results_{timestamp}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    passed = sum(1 for r in results if r.get("validation_passed"))
    print(f"\n{passed}/{len(results)} sentences produced valid DriftScript.")
    print(f"Results written to {output_path}")


if __name__ == "__main__":
    main()
