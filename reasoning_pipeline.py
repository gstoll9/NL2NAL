import os
import json
import pandas as pd
import time
import pickle
from datetime import datetime
from pydantic import BaseModel, Field
from typing import List, Optional, Tuple
from reasoning_eval import validate_narsese, driftscript_to_narsese, narsese_to_driftscript, fol_to_narsese, ona_eval, driftnars_eval
import argparse
from llm_common import is_degenerate, provider_for

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

parser = argparse.ArgumentParser(description="Using Gemini to translate text to DriftScript")
parser.add_argument(
    "-l", "--language",
    type=str, default="driftscript", choices=["driftscript", "narsese", "fol"],
    help="Language for translation. `fol` is the reference paper's two-stage arm: the LLM emits "
         "first-order logic, which fol_to_narsese.py compiles into Narsese before either engine runs it"
)
parser.add_argument(
    "-c", "--context_cache", 
    type=int, default=0, choices=[0, 1, 2], 
    help="What context to include (0 for none, 1 for few shot examples, 2 for few shot examples and predicate context)"
)
parser.add_argument(
    "-s", "--shots", 
    type=int, default=10, choices=[10, 20, 50], 
    help="Number of few-shot examples"
)
parser.add_argument(
    "-m", "--model", 
    type=str, default="gemini-3.5-flash-lite", 
    help="Model to use. The provider is inferred from the id prefix (gemini-*, claude-*, gpt-*) "
         "and also names the output directory"
)
# [ee, em, eh, ex, me, mm, mh, mx, he, hm, hh, hx, xe, xm, xh, xx]
parser.add_argument(
    "-d", "--difficulty", 
    type=str, default="e", choices=['e', 'm', 'h', 'x'], 
    help="The difficulty of the few shot examples and the test evaluation"
)
parser.add_argument(
    "-b", "--benchmarks", 
    type=str, default="folio,nars", 
    help="Comma-separated benchmarks to run (any of: folio, nars)"
)

args = parser.parse_args()
if args.language == "fol" and args.context_cache == 2:
    # context/predicate_context.yaml carries only narsese_*/driftscript_* variants,
    # so context/create_context.ipynb has no FOL predicate context to generate.
    parser.error("-c 2 (predicate context) is not available for -l fol; use -c 0 or -c 1")

# gemini / claude / chatgpt -- all expose setup_context_cache() and prompt() with the
# same signatures, so nothing below cares which one this is.
llm = provider_for(args.model)

#
# benchmark data
#
benchmark_files = {
    "folio": "./benchmarks/FOLIO/folio_testv2.pkl",
    "nars": "./benchmarks/NARS-Reasoning/NARS_Reasoning_v03_test.pkl"
}
used_benchmarks = [b.strip() for b in args.benchmarks.split(",")]
unknown = set(used_benchmarks) - set(benchmark_files)
if unknown: parser.error(f"unknown benchmark(s) {sorted(unknown)}; choose from {sorted(benchmark_files)}")
benchmark_data = {
    k: pd.read_pickle(v)
    for k,v in benchmark_files.items()
    if k in used_benchmarks
}
if "folio" in benchmark_data:
    benchmark_data["folio"] = benchmark_data["folio"].sample(90, random_state=42)

# few-shot example logic complexity strength
context_strength = args.difficulty[0]

# script directory
script_dir = os.path.dirname(os.path.abspath(__file__))
cache_key = f"reasoning_pipeline_{args.language}_{args.shots}_{args.context_cache}_{context_strength}_{args.model}"

# output directories -- one per benchmark, matching the dashboard's BENCHMARKS
# registry: NARS-Reasoning runs sit in the model directory itself, FOLIO runs one
# level down. Mixing both benchmarks' rows into one file would have every NARS
# row scored as FOLIO (or vice versa), since the subdir is the only thing that
# says which benchmark a run belongs to.
benchmark_subdirs = {"nars": "", "folio": "folio"}
run_stem = f"{timestamp}_{args.language}_{args.shots}_{args.context_cache}_{args.difficulty}"
output_dirs = {}
for name in benchmark_data:
    output_dirs[name] = os.path.join(script_dir, "artifacts", "nars_reasoning_output", f"{args.model}", benchmark_subdirs[name])
    os.makedirs(output_dirs[name], exist_ok=True)

# What the prompt calls the language. The few-shot transcripts in context/fewshot/
# use the same wording on their `Translate the following ...` lines.
LANGUAGE_NAMES = {"driftscript": "DriftScript", "narsese": "Narsese", "fol": "first-order logic"}
lang = LANGUAGE_NAMES[args.language]

# The response schema is part of the prompt: Gemini sees the field name and
# description. An earlier version named the field `driftscript` and described it
# as "DriftScript statements" regardless of --language, and narsese runs came
# back as DriftScript, or as Narsese with the terminal `.`/`?` dropped (DriftScript
# has no punctuation), which the engines then refuse to parse.
OUTPUT_DESCRIPTIONS = {
    "driftscript": "List of DriftScript statements, one complete top-level form per item: "
                   "`(believe STATEMENT)` for a judgment, `(ask STATEMENT)` for a question.",
    "narsese": "List of Narsese sentences, one complete sentence per item. Each sentence "
               "ends with `.` for a judgment or `?` for a question.",
    "fol": "List of first-order logic formulas, one complete formula per item, with no labels or "
           "punctuation: predicates applied to individuals (`is_tall(Ben)`) or to variables bound "
           "by `∀`/`∃` (`∀x (is_tall(x) → plays_basketball(x))`), combined with `¬`, `∧`, `∨`, "
           "`⊕`, `→`, `↔`. A question is a single formula: the statement to be evaluated.",
}

class LogicOutput(BaseModel):
    statements: List[str] = Field(..., description=OUTPUT_DESCRIPTIONS[args.language])

# Sent as the system instruction on every call: baked into the context cache when
# there is one, passed directly when there isn't. Before, it was only built along
# with the cache, so a `-c 0` run had no language signal beyond the user prompt.
system_prompt = "You are a logical translation assistant. Translate the user's natural language statements or question into "
if args.language == "narsese":
    system_prompt += "Narsese, the logic language of the Non-Axiomatic Reasoning System (NARS). "
elif args.language == "fol":
    system_prompt += ("first-order logic (FOL), one formula per premise, using predicates over named "
                      "individuals and quantified variables with the connectives ¬, ∧, ∨, ⊕, →, ↔. ")
else:
    system_prompt += "DriftScript, a Lisp-like DSL for Non-Axiomatic Logic. "
system_prompt += f"Output only {lang}"
if args.context_cache > 0:
    system_prompt += ", and use the provided reference documents to inform your translations"
system_prompt += "."

def translate_with_retry(user_prompt: str, cached_content_name: str, times: dict) -> Tuple[LogicOutput, bool]:
    """One translation, retried once if the model degenerates into prose.
    Returns the output plus whether it is still degenerate (i.e. both attempts
    were), so the caller records that verdict rather than recomputing it.

    Degeneration is not a property of the row -- the same row translated cleanly
    on one run and looped on the next -- because temperature 0 is greedy, not
    deterministic: the same prompt can tip into a repetition attractor on one
    call and not the next. So a single retry is usually enough to escape it.

    A loop long enough to hit the model's output ceiling comes back as JSON
    truncated mid-string, which `gemini.prompt` raises on; that is the same
    failure seen later, so it earns the same retry rather than killing the run.
    Both calls are timed and recorded, so the retry's tokens show up in the cost
    tracking rather than going missing.
    """
    result, result_degenerate = None, False
    for attempt in (1, 2):
        start_time = time.time()
        try:
            candidate, metadata = llm.prompt(
                user_prompt,
                cached_content_name=cached_content_name,
                response_schema=LogicOutput,
                model=args.model,
                system_prompt=system_prompt,
            )
        except Exception as e:
            print(f"\033[91mUNUSABLE GENERATION\033[0m: {e}")
            candidate, metadata = LogicOutput(statements=[]), None
        times['gemini_api_calls'].append(
            {"elapsed_time": time.time() - start_time, "model": args.model, "metadata": metadata})

        degenerate = bool(candidate.statements) and is_degenerate(candidate.statements)
        if result is None:
            result, result_degenerate = candidate, degenerate   # keep the first attempt unless a retry beats it
        if candidate.statements and not degenerate:
            return candidate, False
        if attempt == 1:
            print("\033[93mDegenerate generation, retrying once...\033[0m")
    return result, result_degenerate


def validate_output(logic: List[str], language: str, side: str = "context") -> Tuple[Optional[str], bool, Optional[str]]:
    """
    Validates the generated DriftScript, Narsese or FOL output.
    Returns a tuple of (translation, is_valid, error_message).

    `side` ("context" | "question") only matters for FOL, where a premise and a
    conclusion compile differently: knowledge splits into as many judgments as
    the paper's rules produce, a question is one `?` statement.
    """
    if language == "driftscript":
        try:
            narsese = driftscript_to_narsese(logic)
            return narsese, True, None
        except Exception as e:
            return None, False, str(e)
    elif language == "fol":
        # The reference paper's own stage: FOL is compiled to Narsese
        # deterministically, so a formula outside the compiler's subset (or one
        # that doesn't parse) fails the row here, with the compiler's message.
        # The compiled Narsese is then put through the same engine-echo check
        # the narsese arm gets -- the compiler is verified against the dataset,
        # but the engine has the last word on what it ingests (e.g. an atom
        # name it truncates). The DriftScript form is derived from the Narsese
        # in write_validation, as a best-effort step for DriftNARS scoring.
        try:
            narsese = fol_to_narsese(logic, question=(side == "question"))
        except Exception as e:
            return None, False, str(e)
        try:
            if not validate_narsese(narsese.splitlines()):
                return None, False, "driftnars did not ingest the compiled Narsese as written."
        except Exception as e:
            return None, False, str(e)
        return narsese, True, None
    else:
        # Narsese is validated by the engine itself, which is the only thing that
        # can tell whether driftnars took the statements in as written. The
        # DriftScript translation is a separate, best-effort step afterwards:
        # only DriftNARS scoring needs it, so failing it doesn't fail the row.
        try:
            if not validate_narsese(logic):
                return None, False, "driftnars did not ingest the Narsese as written."
        except Exception as e:
            return None, False, str(e)
        try:
            return narsese_to_driftscript(logic), True, None
        except Exception as e:
            return None, True, str(e)

def write_validation(llm_result: LogicOutput, degenerate: bool, record: dict, context_or_question: str = "context") -> dict:
    # validate context
    if llm_result.statements:

        print(f"Validating generated {context_or_question} {lang}...")

        context_translation, valid, validation_msg = validate_output(llm_result.statements, args.language, context_or_question)
        record[f"{context_or_question}_output"] = llm_result.statements
        record[f"{context_or_question}_degenerate"] = degenerate
        record[f"{context_or_question}_translation"] = context_translation
        record[f"{context_or_question}_validation_passed"] = valid
        record[f"{context_or_question}_validation_error_message"] = validation_msg

        # A FOL row has three forms, not two: the FOL emitted, the Narsese it
        # compiled to (`_translation`, what ONA runs) and the DriftScript derived
        # from that for DriftNARS. Valid Narsese can still have no DriftScript
        # translation, and only DriftNARS scoring needs one, so failing it is
        # noted rather than failing the row -- as on the narsese arm.
        if args.language == "fol":
            try:
                record[f"{context_or_question}_driftscript"] = narsese_to_driftscript(context_translation.splitlines()) if valid else None
            except Exception as e:
                record[f"{context_or_question}_driftscript"] = None
                record[f"{context_or_question}_validation_error_message"] = str(e)

        # print validation pass or fail
        if valid: print(f"Validation: \033[92mPASSED!\033[0m Generated {context_or_question} {lang}:")
        else: print(f"Validation: \033[91mFAILED!\033[0m {context_or_question} {lang} compilation error:\n\033[91m{validation_msg}\033[0m")

        # print the generated statements
        for stmt in llm_result.statements: print("  ", stmt)

    else:
        print("\033[91mINVALID GENERATION OUTPUT\033[0m")
        record[f"{context_or_question}_output"] = None
        record[f"{context_or_question}_degenerate"] = False
        record[f"{context_or_question}_translation"] = None
        record[f"{context_or_question}_validation_passed"] = False
        record[f"{context_or_question}_validation_error_message"] = None
        if args.language == "fol":
            record[f"{context_or_question}_driftscript"] = None

    return record

def validate_logic(record, answer):
    # validate logic
    if record["context_validation_passed"] and record["question_validation_passed"]:

        print("Validating question against context...")

        # translate between Narsese and DriftScript. The `*_translation` fields
        # are the compiler's raw stdout (one statement per line), and both
        # engines take a list of statements -- so they're split here. Passing the
        # string through would feed the engine one *character* per line.
        context_translation = record["context_translation"]
        question_translation = record["question_translation"]
        if args.language == "driftscript":
            context_driftscript = record["context_output"]
            question_driftscript = record["question_output"]

            context_narsese = context_translation.splitlines()
            question_narsese = question_translation.splitlines()
        elif args.language == "fol":
            # Neither engine runs FOL: the compiled Narsese feeds ONA, and the
            # DriftScript derived from it (when that succeeded) feeds DriftNARS.
            context_narsese = context_translation.splitlines()
            question_narsese = question_translation.splitlines()

            context_driftscript = record["context_driftscript"].splitlines() if record["context_driftscript"] else None
            question_driftscript = record["question_driftscript"].splitlines() if record["question_driftscript"] else None
        else:
            context_narsese = record["context_output"]
            question_narsese = record["question_output"]

            # Valid Narsese can still have no DriftScript translation. Only
            # DriftNARS needs one -- ONA scores from the Narsese either way.
            context_driftscript = context_translation.splitlines() if context_translation else None
            question_driftscript = question_translation.splitlines() if question_translation else None

        # DriftNARS evaluation
        if context_driftscript is not None and question_driftscript is not None:
            freq, label = driftnars_eval(
                context_driftscript,
                question_driftscript,
            )
            record["driftnars_freq"] = freq
            record["driftnars_label"] = label

            if label == answer: print("DriftNARS validation: \033[92mPASSED!\033[0m The question was answered correctly.")
            else: print("DriftNARS validation: \033[91mFAILED!\033[0m The question was NOT answered correctly.")
        else:
            print("\033[93mSkipping\033[0m DriftNARS evaluation: no DriftScript translation.")
            record["driftnars_freq"] = None
            record["driftnars_label"] = None

        # ONA evaluation
        freq, label = ona_eval(
            context_narsese, 
            question_narsese, 
        )
        record["ona_freq"] = freq
        record["ona_label"] = label

        if label == answer: print("ONA validation: \033[92mPASSED!\033[0m The question was answered correctly.")
        else: print("ONA validation: \033[91mFAILED!\033[0m The question was NOT answered correctly.")

    else:
        print("\033[93mSkipping\033[0m logic validation due to \033[91mFAILED!\033[0m context or question validation.")
        record["driftnars_freq"] = None
        record["driftnars_label"] = None
        record["ona_freq"] = None
        record["ona_label"] = None

    return record

if __name__ == "__main__":
    full_time_start = time.time()

    # context cache files
    context_cache_files = []

    # include cheatsheet
    if args.context_cache == 2:

        # ./context/predicate_context_{language}.yaml
        cheatsheet_path = os.path.join(script_dir, "context", f"predicate_context_{args.language}.yaml")
        if not os.path.exists(cheatsheet_path): raise FileNotFoundError(f"Reference file not found ({cheatsheet_path}).")
        
        # add to context cache
        context_cache_files.append(cheatsheet_path)

    # few-shot examples
    if args.context_cache > 0:
        # {"e": "easy", "m": "medium", "h": "hard", "x": "mixed"}
        cs_map = dict(zip(['e', 'm', 'h', 'x'], ['easy', 'medium', 'hard', 'mixed']))
        
        # ./context/fewshot/FewShot_{ cs_map }_{ shots }_{ language }.txt
        fewshot_path = os.path.join(script_dir, "context", "fewshot", f"FewShot_{cs_map[context_strength]}_{args.shots}_{args.language}.txt")
        if not os.path.exists(fewshot_path): raise FileNotFoundError(f"Reference file not found ({fewshot_path}).")
       
        # add to context cache
        context_cache_files.append(fewshot_path)

        # create context cache (carries `system_prompt` from above)
        context_time_start = time.time()
        # A Gemini cache is bound to the model that created it (and Claude/ChatGPT
        # size their minimum cacheable prefix by model), so the cache must be built
        # under the model the prompts will use, not the backend's DEFAULT_MODEL.
        cached_content_name = llm.setup_context_cache(
            context_cache_files,
            cache_key=cache_key,
            model=args.model,
            system_prompt=system_prompt)
        context_cache_setup = time.time() - context_time_start
    else:
        # nothing
        cached_content_name = None
        context_cache_setup = 0
    
    for benchmark_name, test_data in benchmark_data.items():
        test_eval = test_data.copy()
        output_dir = output_dirs[benchmark_name]
        output_filename = os.path.join(output_dir, f"{run_stem}.jsonl")

        # One timing record per benchmark, so each pickle's token/cost totals
        # describe only the run file it sits beside. The context cache was built
        # once and shared, so its setup time is carried on each.
        benchmark_time_start = time.time()
        times = {
            'timestamp': timestamp,
            'total_execution_time': 0,
            'context_cache_setup': context_cache_setup,
            # Named for the first backend; the timing dashboard reads this key from
            # every _times.pkl, so it stays 'gemini_api_calls' whichever LLM ran.
            'gemini_api_calls': []
        }
        print(f"\n{'#'*60}\nBenchmark: {benchmark_name} ({len(test_eval)} rows) -> {output_filename}\n{'#'*60}")

        for index, row in test_eval.iterrows():
            print(f"\nProcessing row {index}...")

            # data extraction
            context = row["context"]
            question = row["question_raw"]
            answer = row["answer"]
            
            record = { 
                "id": row["id"],
                "context": context, 
                "question": question, 
                "answer": answer 
            }

            # context LLM call
            context_prompt = f"Translate the following text into {lang}:\n{context}"
            context_result, context_degenerate = translate_with_retry(context_prompt, cached_content_name, times)

            # validate context
            record = write_validation(context_result, context_degenerate, record, context_or_question="context")


            # question LLM call
            question_prompt = f"Translate the following question into {lang}:\n{question}"
            question_result, question_degenerate = translate_with_retry(question_prompt, cached_content_name, times)

            # validate question
            record = write_validation(question_result, question_degenerate, record, context_or_question="question")


            # validate logic
            record = validate_logic(record, answer)


            # add results to output file
            with open(output_filename, "a") as f:
                f.write(json.dumps(record) + "\n")
            print(f"> Results for row {index} saved to {output_filename}.")

            print("="*60)

        times['total_execution_time'] = time.time() - benchmark_time_start
        print(f"\n{benchmark_name} execution time: {times['total_execution_time']:.2f} seconds")

        # save times
        times_path = os.path.join(output_dir, f"{run_stem}_times.pkl")
        with open(times_path, "wb") as f:
            pickle.dump(times, f)
        print(f"> Execution times and metadata (tokens) saved to {times_path}.")

    print(f"\nTotal execution time: {time.time() - full_time_start:.2f} seconds")