"""Rule-based (nl2narsese) counterpart to nars_reasoning_pipeline.py / folio_reasoning_pipeline.py.

Same translate-then-execute flow -- translate each row's context and question, then run both
representations through DriftNARS and ONA and score against the row's gold answer -- but the
translation comes from nl2narsese's Prolog rewrite instead of an LLM. `nl_to_narsese_ds`
returns both the DriftScript statements and the Narsese they compile to, so one pass feeds
both engines. No Gemini call, no API key and no context cache is involved.

The CLI flags are inherited from the LLM pipelines because the output filename is a contract
shared with nars_reasoning_dashboard.py (`RUN_FILENAME_RE`) -- nothing inside the JSONL says
which config produced it. Only the eval-difficulty split does real work here, selecting which
NARS-Reasoning rows are evaluated; the rest label the file so these runs sit alongside the LLM
ones on the same page.

By default every split the LLM runs have covered (`--splits e,m,h`) is run, one output file
per split, giving a rule-based counterpart for all 90 distinct NARS-Reasoning rows plus
FOLIO's 90 -- the same rows, row for row, that the Gemini runs were scored on.
"""

import argparse
import json
import os
import time
from datetime import datetime
from itertools import product
from typing import Dict, List, Tuple

import pandas as pd

from nl2narsese.bridge import nl_to_narsese_ds
from reasoning_eval import driftnars_eval, ona_eval

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

#
#                    ___________
#                   /   __|__   \
#                __/   (x   x)   \__
#                \      \___/      /
#                 \_______________/
#     ARGS!           |  o o  |
#                     |   <   |
#                     | \___/ |
#                      \_____/
#
parser = argparse.ArgumentParser(
    description="Translate benchmark rows with nl2narsese and score them in DriftNARS and ONA"
)
parser.add_argument(
    "-l", "--language",
    type=str, default="driftscript", choices=["driftscript", "narsese"],
    help="Filename label only -- nl2narsese always emits DriftScript and compiles it to Narsese"
)
parser.add_argument(
    "-c", "--context_cache",
    type=int, default=0, choices=[0, 1, 2],
    help="Filename label only -- there is no LLM here, so nothing is cached"
)
parser.add_argument(
    "-s", "--shots",
    type=int, default=10, choices=[10, 20, 50],
    help="Filename label only -- there is no LLM here, so nothing is primed"
)
parser.add_argument(
    "-m", "--model",
    type=str, default="nl2narsese",
    help="Output subdirectory name under artifacts/nars_reasoning_output/"
)
DIFFICULTY_LETTERS = ['e', 'm', 'h', 'x']
# [ee, em, eh, ex, me, mm, mh, mx, he, hm, hh, hx, xe, xm, xh, xx]
difficulty_choices = [''.join(g) for g in list(product(DIFFICULTY_LETTERS, repeat=2))]
parser.add_argument(
    "-d", "--difficulty",
    type=str, default="ee", choices=difficulty_choices,
    help="Second letter selects the NARS-Reasoning split to evaluate; the first is a filename label"
)
parser.add_argument(
    "--splits",
    type=str, default="e,m,h",
    help="Comma-separated eval-difficulty splits to cover, one output file each "
         "(default e,m,h -- every split the LLM runs have covered). Overrides --difficulty's "
         "second letter. Pass a single letter to run just that split."
)
parser.add_argument(
    "--benchmarks",
    type=str, default="nars_reasoning,folio",
    help="Comma-separated benchmarks to run (default both). FOLIO's rows do not depend on "
         "the split, so it is run once however many --splits are given -- name only the "
         "benchmark you still need when resuming a partly-finished sweep."
)
args = parser.parse_args()

# Which NARS-Reasoning splits to evaluate. Each is a separate run file: the split is
# recorded only in the filename, so folding several into one file would mislabel the rows.
# FOLIO rows carry no difficulty, so its 90 rows are the same set whatever this is.
splits = [letter.strip() for letter in args.splits.split(",") if letter.strip()]
invalid = [letter for letter in splits if letter not in DIFFICULTY_LETTERS]
if invalid or not splits:
    parser.error(f"--splits takes {'/'.join(DIFFICULTY_LETTERS)}, got: {args.splits!r}")

# script directory
script_dir = os.path.dirname(os.path.abspath(__file__))

# Where each benchmark's runs live under a model directory, mirroring the `BENCHMARKS`
# registry in nars_reasoning_dashboard.py: the empty string is the model directory itself.
# The dashboard shows one benchmark at a time and never pools the two, so they must not
# share an output file. `eval_difficulty` says whether the rows carry a difficulty label --
# FOLIO's do not, so the whole set is sampled the way folio_reasoning_pipeline.py samples it.
BENCHMARKS: Dict[str, dict] = {
    "nars_reasoning": {
        "path": os.path.join(script_dir, "benchmarks", "NARS-Reasoning", "NARS_Reasoning_v02_test.pkl"),
        "subdir": "",
        "eval_difficulty": True,
    },
    "folio": {
        "path": os.path.join(script_dir, "benchmarks", "FOLIO", "folio_testv2.pkl"),
        "subdir": "folio",
        "eval_difficulty": False,
    },
}

selected_benchmarks = [name.strip() for name in args.benchmarks.split(",") if name.strip()]
unknown = [name for name in selected_benchmarks if name not in BENCHMARKS]
if unknown or not selected_benchmarks:
    parser.error(f"--benchmarks takes {'/'.join(BENCHMARKS)}, got: {args.benchmarks!r}")


def select_rows(spec: dict, split: str) -> pd.DataFrame:
    """The same rows the corresponding LLM pipeline evaluates, so the two are comparable.

    Sampling is positional, so replicating each pipeline's own filter-then-sample gives
    back the identical rows: reasoning_pipeline.py's `sample(90, random_state=42)` over
    the same 226-row folio_testv2.pkl in the same order, and nars_reasoning_pipeline.py's
    difficulty split followed by `sample(30, random_state=42)`.
    """
    data = pd.read_pickle(spec["path"])

    if not spec["eval_difficulty"]:
        return data.sample(90, random_state=42)

    test_easy = data[data["difficulty"] == "easy"]
    test_medium = data[data["difficulty"] == "medium"]
    test_hard = data[data["difficulty"] == "hard"]

    if split == "e":
        test_eval = test_easy
    elif split == "m":
        test_eval = test_medium
    elif split == "h":
        test_eval = test_hard
    else:
        test_eval = pd.concat([
            test_easy.sample(10, random_state=42),
            test_medium.sample(10, random_state=42),
            test_hard.sample(10, random_state=42),
        ], ignore_index=True)

    return test_eval.sample(30, random_state=42)


def translate_sentences(sentences: List[str]) -> Tuple[List[str], List[str], int, List[dict]]:
    """Translate every sentence into one flat DriftScript list and one flat Narsese list.

    `nl_to_narsese_ds` returns *lists* -- a single sentence can compile to several
    statements -- so each result is extended in rather than appended, or the engines would
    be handed a list of lists to join.

    A sentence that raises, or that comes back empty, counts as a failure and contributes
    nothing; the caller decides what a partial translation means.
    """
    driftscript: List[str] = []
    narsese: List[str] = []
    errors: List[dict] = []
    fails = 0

    for sentence in sentences:
        try:
            narsese_statements, driftscript_statements = nl_to_narsese_ds(sentence)
        except Exception as exc:
            narsese_statements, driftscript_statements = [], []
            errors.append({"sentence": sentence, "error": str(exc)})

        if narsese_statements and driftscript_statements:
            narsese.extend(narsese_statements)
            driftscript.extend(driftscript_statements)
        else:
            fails += 1

    return driftscript, narsese, fails, errors


def as_interrogative(question: str) -> str:
    """Punctuate a question row's proposition as an actual question.

    Both datasets store the thing being asked as a *declarative* sentence:
    NARS-Reasoning's `question` column reads "Based on the above information, is the
    following statement true, false, or uncertain? Brecken has never experienced
    heartbreak.", and `question_raw` -- what this pipeline reads -- is that trailing
    proposition with the interrogative framing stripped off.

    Restoring the question mark is enough for nl2narsese to classify the speech act
    from its own parse (the parser tags final punctuation, and translate.pl's
    detect_speech_act/1 reads it), which is what makes the translation come back as
    `(ask ...)` / Narsese `?` rather than an assertion. Asserting it instead would
    tell the engine the answer instead of asking for one, and no engine would ever
    print an `Answer:` line.
    """
    return question.strip().rstrip(".").strip() + "?"


def record_translation(record: dict, sentences: List[str], half: str) -> None:
    """Translate one half of a row (`context` or `question`) into `record`.

    One translated sentence is enough to pass: a row whose context only partly translated
    still exercises the reasoning engines on the premises that did survive, which is the
    point of the benchmark. The engines simply answer `Uncertain` when the missing premise
    was the decisive one, and a partial row is not scored differently from a whole one.

    `<half>_complete` records whether every sentence made it, and `<half>_sentence_fails`
    how many did not, so the partial rows stay identifiable when reading the results -- they
    are just not withheld from the engines.
    """
    driftscript, narsese, fails, errors = translate_sentences(sentences)
    passed = bool(driftscript) and bool(narsese)

    record[f"{half}_output"] = driftscript or None
    record[f"{half}_translation"] = narsese or None
    # No LLM, so no repetition attractor to fall into -- carried only to keep the record
    # shape identical to the LLM runs'.
    record[f"{half}_degenerate"] = False
    record[f"{half}_sentence_fails"] = fails
    record[f"{half}_complete"] = fails == 0
    record[f"{half}_validation_passed"] = passed
    # The dashboard's normalize_error() takes a string, not a list, and collapses a message
    # into an error family with a `^`-anchored prefix regex -- so the message has to start
    # at the translator's own prefix. Naming the offending sentence here would anchor every
    # message to different text and give each row its own one-member family; that detail
    # goes in a field of its own instead, which the dashboard ignores.
    record[f"{half}_validation_error_message"] = (
        "; ".join(error["error"] for error in errors) or None
    )
    record[f"{half}_sentence_errors"] = errors or None

    translated = len(sentences) - fails
    if not passed:
        colour, verdict = "\033[91m", "FAILED!"
    elif fails:
        # still scored -- flagged so a partial row is visible in the log, not withheld
        colour, verdict = "\033[93m", "PARTIAL"
    else:
        colour, verdict = "\033[92m", "PASSED!"
    print(f"{half.capitalize()} translation: {colour}{verdict}\033[0m "
          f"{translated}/{len(sentences)} sentences translated.")


def skip_engines(record: dict, reason: str) -> None:
    print(f"\033[93mSkipping\033[0m logic validation: {reason}")
    record["driftnars_freq"] = None
    record["driftnars_label"] = None
    record["ona_freq"] = None
    record["ona_label"] = None


def run_engines(record: dict, answer: str) -> None:
    """Score the row in both engines. One translated sentence per half is enough."""
    if not (record["context_validation_passed"] and record["question_validation_passed"]):
        print("\033[93mSkipping\033[0m logic validation due to "
              "\033[91mFAILED!\033[0m context or question translation.")
        skip_engines(record, "no usable context or question translation.")
        return

    # The question arrives already in query form -- nl2narsese classified the speech
    # act from the parse (see as_interrogative above), so nothing here rewrites it.
    # A row whose question came back as an assertion anyway can still be run, but it
    # would tell the engine the answer instead of asking, so it is not scored.
    question_driftscript = record["question_output"]
    if not any(statement.lstrip().startswith("(ask ") for statement in question_driftscript):
        skip_engines(record, "question did not translate to a query -- nothing was asked.")
        return

    print("Validating question against context...")

    freq, label = driftnars_eval(record["context_output"], question_driftscript)
    record["driftnars_freq"] = freq
    record["driftnars_label"] = label
    if label == answer:
        print("DriftNARS validation: \033[92mPASSED!\033[0m The question was answered correctly.")
    else:
        print("DriftNARS validation: \033[91mFAILED!\033[0m The question was NOT answered correctly.")

    freq, label = ona_eval(record["context_translation"], record["question_translation"])
    record["ona_freq"] = freq
    record["ona_label"] = label
    if label == answer:
        print("ONA validation: \033[92mPASSED!\033[0m The question was answered correctly.")
    else:
        print("ONA validation: \033[91mFAILED!\033[0m The question was NOT answered correctly.")


def run_benchmark(benchmark: str, spec: dict, split: str) -> dict:
    """Translate and score one benchmark's rows for one split, into its own run file."""
    start = time.time()

    # Each benchmark gets its own directory: the dashboard keys them off the subdir and
    # never pools them. Each split gets its own file, because the split is recorded only in
    # the filename -- one file holding several splits would mislabel most of its rows.
    output_dir = os.path.join(script_dir, "artifacts", "nars_reasoning_output",
                              args.model, spec["subdir"])
    os.makedirs(output_dir, exist_ok=True)
    difficulty = f"{args.difficulty[0]}{split}"
    stem = f"{timestamp}_{args.language}_{args.shots}_{args.context_cache}_{difficulty}"
    output_filename = os.path.join(output_dir, f"{stem}.jsonl")

    test_eval = select_rows(spec, split)
    print(f"\n=== {benchmark} [{split}]: {len(test_eval)} rows -> "
          f"{os.path.relpath(output_filename, script_dir)} ===")

    for index, row in test_eval.iterrows():
        print(f"\nProcessing row {index}...")

        context_sentences = list(row["context_sentences"])
        question = row["question_raw"]
        answer = row["answer"]

        record = {
            "id": row["id"],
            "context": " ".join(context_sentences),
            "context_sentences": context_sentences,
            "question": question,
            "answer": answer,
        }

        record_translation(record, context_sentences, "context")
        record_translation(record, [as_interrogative(question)], "question")
        run_engines(record, answer)

        # appended immediately, so a run killed halfway still leaves a usable file
        with open(output_filename, "a") as f:
            f.write(json.dumps(record) + "\n")
        print(f"> Results for row {index} saved to {output_filename}.")

        print("=" * 60)

    return {
        'rows': len(test_eval),
        'elapsed_time': time.time() - start,
        'output_file': os.path.relpath(output_filename, script_dir),
    }


if __name__ == "__main__":
    full_time_start = time.time()
    times = {
        'timestamp': timestamp,
        'total_execution_time': 0,
        'splits': splits,
        'benchmarks': {},
    }

    for benchmark in selected_benchmarks:
        spec = BENCHMARKS[benchmark]
        # A benchmark whose rows carry no difficulty label samples the same set whatever
        # the split is, so running it once per split would just repeat identical work.
        benchmark_splits = splits if spec["eval_difficulty"] else splits[:1]
        for split in benchmark_splits:
            times['benchmarks'][f"{benchmark}_{split}"] = run_benchmark(benchmark, spec, split)

    times['total_execution_time'] = time.time() - full_time_start
    print(f"\nTotal execution time: {times['total_execution_time']:.2f} seconds")

    # JSON, not the LLM pipelines' `_times.pkl`: there are no Gemini usage-metadata objects
    # to pickle, and a `*_times.pkl` here would show up in nars_timing_dashboard.py as a
    # model with zero tokens and zero cost.
    times_dir = os.path.join(script_dir, "artifacts", "nars_reasoning_output", args.model)
    # One timing file covers the whole invocation, so it is labelled with every split it
    # ran rather than with --difficulty's second letter, which --splits overrides.
    times_path = os.path.join(
        times_dir,
        f"{timestamp}_{args.language}_{args.shots}_{args.context_cache}"
        f"_{args.difficulty[0]}{''.join(splits)}_times.json",
    )
    with open(times_path, "w") as f:
        json.dump(times, f, indent=2)
    print(f"> Execution times saved to {times_path}.")
