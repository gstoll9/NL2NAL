import os
import sys
from itertools import product
import json
import pandas as pd
import time
import urllib.parse
import re
import requests
import pickle
from datetime import datetime
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field
from typing import List, Dict, Optional
from google import genai
from google.genai import types
from dotenv import load_dotenv
import subprocess
from wikiScraper import full_parse_wikipedia
from wiki_driftscript_pipeline import validate_driftscript, append_to_jsonl
from reasoning_eval import validate_narsese, driftscript_to_narsese, narsese_to_driftscript, ona_eval, driftnars_eval
import argparse
from gemini import setup_context_cache, prompt, is_degenerate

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
parser = argparse.ArgumentParser(description="Using Gemini to translate text to DriftScript")
parser.add_argument(
    "-l", "--language", 
    type=str, default="driftscript", choices=["driftscript", "narsese"], 
    help="Language for translation"
)
parser.add_argument(
    "-c", "--context_cache", 
    type=int, default=0, choices=[0, 1, 2], 
    help="What context to include (0 for none, 1 for few shot examples, 2 for few shot examples and cheatsheet)"
)
parser.add_argument(
    "-s", "--shots", 
    type=int, default=10, choices=[10, 20, 50], 
    help="Number of few-shot examples"
)
parser.add_argument(
    "-m", "--model", 
    type=str, default="gemini-3.5-flash-lite", 
    help="Model to use"
)
# [ee, em, eh, ex, me, mm, mh, mx, he, hm, hh, hx, xe, xm, xh, xx]
difficulty_choices = [''.join(g) for g in list(product(['e', 'm', 'h', 'x'], repeat=2))]
parser.add_argument(
    "-d", "--difficulty", 
    type=str, default="ee", choices=difficulty_choices, 
    help="The difficulty of the few shot examples and the test evaluation"
)
args = parser.parse_args()

# few-shot example logic complexity strength
context_strength = args.difficulty[0]

# script directory
script_dir = os.path.dirname(os.path.abspath(__file__))
cache_key = f"folio_reasoning_pipeline_{args.language}_{args.shots}_{args.context_cache}_{context_strength}_{args.model}"

# output directory
output_folder = os.path.join("artifacts", "nars_reasoning_output", f"{args.model}", "folio")
output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), output_folder)
os.makedirs(output_dir, exist_ok=True)
output_filename = os.path.join(output_dir, f"{timestamp}_{args.language}_{args.shots}_{args.context_cache}_{args.difficulty}.jsonl")

# Load environment variables from .env file
load_dotenv()

# Initialize Gemini client
api_key = os.environ.get("GEMINI_API_KEY")
model = args.model

if not api_key:
    print("Warning: Could not initialize Gemini client. Set GEMINI_API_KEY.", file=sys.stderr)
    client = None
else:
    client = genai.Client(api_key=api_key)

class LogicOutput(BaseModel):
    driftscript: List[str] = Field(..., description="List of DriftScript (Lisp-like NAL) statements for the paragraph.")

def translate_with_retry(user_prompt: str, cached_content_name: str, times: dict) -> LogicOutput:
    """One translation, retried once if the model degenerates into prose.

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
    result = None
    for attempt in (1, 2):
        start_time = time.time()
        try:
            candidate, metadata = prompt(
                user_prompt,
                cached_content_name=cached_content_name,
                response_schema=LogicOutput,
                model=args.model
            )
        except Exception as e:
            print(f"\033[91mUNUSABLE GENERATION\033[0m: {e}")
            candidate, metadata = LogicOutput(driftscript=[]), None
        times['gemini_api_calls'].append(
            {"elapsed_time": time.time() - start_time, "model": args.model, "metadata": metadata})

        if result is None:
            result = candidate           # keep the first attempt unless a retry beats it
        if candidate.driftscript and not is_degenerate(candidate.driftscript):
            return candidate
        if attempt == 1:
            print("\033[93mDegenerate generation, retrying once...\033[0m")
    return result


def validate_output(logic: List[str], language: str) -> (str | None, bool, str | None):
    """
    Validates the generated DriftScript or Narsese output.
    Returns a tuple of (is_valid, error_message).
    """
    if language == "driftscript":
        try:
            narsese = driftscript_to_narsese(logic)
            return narsese, True, None
        except Exception as e:
            return None, False, str(e)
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

def write_validation(llm_result, record={}, context_or_question="context"):
    # validate context
    if llm_result.driftscript:

        print(f"Validating generated {context_or_question} {args.language.capitalize()}...")

        context_translation, valid, validation_msg = validate_output(llm_result.driftscript, args.language)
        record[f"{context_or_question}_output"] = llm_result.driftscript
        record[f"{context_or_question}_degenerate"] = is_degenerate(llm_result.driftscript)
        record[f"{context_or_question}_translation"] = context_translation
        record[f"{context_or_question}_validation_passed"] = valid
        record[f"{context_or_question}_validation_error_message"] = validation_msg
        
        # print validation pass or fail
        if valid: print(f"Validation: \033[92mPASSED!\033[0m Generated {context_or_question} {args.language.capitalize()}:")
        else: print(f"Validation: \033[91mFAILED!\033[0m {context_or_question} {args.language.capitalize()} compilation error:\n\033[91m{validation_msg}\033[0m")
        
        # print DriftScript statements
        for stmt in llm_result.driftscript: print("  ", stmt)

    else:
        print("\033[91mINVALID GENERATION OUTPUT\033[0m")
        record[f"{context_or_question}_output"] = None
        record[f"{context_or_question}_degenerate"] = False
        record[f"{context_or_question}_translation"] = None
        record[f"{context_or_question}_validation_passed"] = False
        record[f"{context_or_question}_validation_error_message"] = None
        
    return record

def validate_logic(record):
    # validate logic
    if record["context_validation_passed"] and record["question_validation_passed"]:
        
        print("Validating question against context...")    

        # translate between Narsese and DriftScript
        if args.language == "driftscript":
            context_driftscript = record["context_output"]
            question_driftscript = record["question_output"]

            context_narsese = record["context_translation"]
            question_narsese = record["question_translation"].splitlines()
        else:
            context_narsese = context_result.driftscript
            question_narsese = question_result.driftscript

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

if __name__ == "__main__":
    full_time_start = time.time()
    times = {
        'timestamp': timestamp,
        'total_execution_time': 0,
        'context_cache_setup': 0,
        'gemini_api_calls': []
    }

    # capital Narsese or DriftScript
    lang = "Narsese" if args.language == "narsese" else "DriftScript"

    # context cache files
    context_cache_files = []

    # include cheatsheet
    if args.context_cache == 2:
        cheatsheet_path = os.path.join(script_dir, "context", f"{args.language}_cheatsheet.md")
        if not os.path.exists(cheatsheet_path):
            raise FileNotFoundError(f"Reference file not found ({cheatsheet_path}).")
        # add to context cache
        context_cache_files.append(cheatsheet_path)

    # few-shot examples
    if args.context_cache > 0:
        # {"e": "easy", "m": "medium", "h": "hard", "x": "mixed"}
        cs_map = dict(zip(['e', 'm', 'h', 'x'], ['easy', 'medium', 'hard', 'mixed']))
        # ./ context / fewshot / FewShot_{ cs_map }_{ shots }_{ language }.txt
        fewshot_path = os.path.join(script_dir, "context", "fewshot", f"FewShot_{cs_map[context_strength]}_{args.shots}_{args.language}.txt")
        if not os.path.exists(fewshot_path):
            raise FileNotFoundError(f"Reference file not found ({fewshot_path}).")
        # add to context cache
        context_cache_files.append(fewshot_path)

        # system prompt
        system_prompt = "You are a logical translation assistant. Translate the user's natural language statements or question into "
        if args.language == "narsese":
            system_prompt += f"Narsese, the logic language of the Non-Axiomatic Reasoning System (NARS). "
        else:
            system_prompt += f"DriftScript, a Lisp-like DSL for Non-Axiomatic Logic. "
        if args.context_cache > 0:
            system_prompt += "Use the provided reference documents to inform your translations."
        
        # create context cache
        context_time_start = time.time()
        cached_content_name = setup_context_cache(
            context_cache_files, 
            cache_key=cache_key, 
            system_prompt=system_prompt)
        times['context_cache_setup'] = time.time() - context_time_start
    else:
        # nothing
        cached_content_name = None
        times['context_cache_setup'] = 0

    # load dataset
    test_data = pd.read_json("./benchmarks/FOLIO/folio_test.jsonl", lines=True)
    test_data = test_data[["example_id", "story_id", "label", "premises", "conclusion"]]
    
    test_eval = test_data.copy()
    test_eval = test_eval.sample(50, random_state=42)

    # prompts
    # for story_id in test_eval["story_id"].unique():
        
    #     test_data = test_eval[test_eval["story_id"] == story_id]
    #     record = {}
        
    #     # context LLM call
    #     context = test_data["premises"].iloc[0]
    #     context_prompt = f"Translate the following text into {lang}:\n{context}"
    #     context_result = translate_with_retry(context_prompt, cached_content_name, times)
    #     record = write_validation(context_result, record, context_or_question="context")

    #     # multiple questions per context
    #     for question in test_data["conclusion"]:
            
    #         # question LLM call
    #         question_prompt = f"Translate the following question into {lang}:\n{question}"
    #         question_result = translate_with_retry(question_prompt, cached_content_name, times)
    #         record = write_validation(question_result, record, context_or_question="question")


    for index, row in test_eval.iterrows():
        print(f"\nProcessing row {index}...")

        # data extraction
        context = row["premises"]
        question = row["conclusion"]
        answer = row["label"]
        
        record = { 
            "id": row["example_id"],
            "context_id": row["story_id"],
            "context": context, 
            "question": question, 
            "answer": answer 
        }

        # context LLM call
        context_prompt = f"Translate the following text into {lang}:\n{context}"
        context_result = translate_with_retry(context_prompt, cached_content_name, times)

        # validate context
        if context_result.driftscript:

            print(f"Validating generated {args.language.capitalize()}...")

            context_translation, valid, validation_msg = validate_output(context_result.driftscript, args.language)
            record["context_output"] = context_result.driftscript
            record["context_degenerate"] = is_degenerate(context_result.driftscript)
            record["context_translation"] = context_translation
            record["context_validation_passed"] = valid
            record["context_validation_error_message"] = validation_msg
            
            # print validation pass or fail
            if valid: print(f"Validation: \033[92mPASSED!\033[0m Generated {args.language.capitalize()}:")
            else: print(f"Validation: \033[91mFAILED!\033[0m {args.language.capitalize()} compilation error:\n\033[91m{validation_msg}\033[0m")
            
            # print DriftScript statements
            for stmt in context_result.driftscript: print("  ", stmt)

        else:
            print("\033[91mINVALID GENERATION OUTPUT\033[0m")
            record["context_output"] = None
            record["context_degenerate"] = False
            record["context_translation"] = None
            record["context_validation_passed"] = False
            record["context_validation_error_message"] = None

        # question LLM call
        question_prompt = f"Translate the following question into {lang}:\n{question}"
        question_result = translate_with_retry(question_prompt, cached_content_name, times)

        # validate question
        if question_result.driftscript:
            print(f"Validating generated {args.language.capitalize()}...")
            
            question_translation, valid, validation_msg = validate_output(question_result.driftscript, args.language)
            record["question_output"] = question_result.driftscript
            record["question_degenerate"] = is_degenerate(question_result.driftscript)
            record["question_translation"] = question_translation
            record["question_validation_passed"] = valid
            record["question_validation_error_message"] = validation_msg
            
            # print validation pass or fail
            if valid: print(f"Validation: \033[92mPASSED!\033[0m Generated {args.language.capitalize()}:")
            else: print(f"Validation: \033[91mFAILED!\033[0m {args.language.capitalize()} compilation error:\n\033[91m{validation_msg}\033[0m")
            
            # print DriftScript statements
            for stmt in question_result.driftscript: print("  ", stmt)

        else:
            print("\033[91mINVALID GENERATION OUTPUT\033[0m")
            record["question_output"] = None
            record["question_degenerate"] = False
            record["question_translation"] = None
            record["question_validation_passed"] = False
            record["question_validation_error_message"] = None

        # validate logic
        if record["context_validation_passed"] and record["question_validation_passed"]:
            
            print("Validating question against context...")    

            # translate between Narsese and DriftScript
            if args.language == "driftscript":
                context_driftscript = context_result.driftscript
                question_driftscript = question_result.driftscript

                context_narsese = context_translation.splitlines()
                question_narsese = question_translation.splitlines()
            else:
                context_narsese = context_result.driftscript
                question_narsese = question_result.driftscript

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
        
        # add results to output file
        with open(output_filename, "a") as f:
            f.write(json.dumps(record) + "\n")
        print(f"> Results for row {index} saved to {output_filename}.")

        print("="*60)

    times['total_execution_time'] = time.time() - full_time_start
    print(f"\nTotal execution time: {times['total_execution_time']:.2f} seconds")

    # save times
    times_path = os.path.join(output_dir, f"{timestamp}_{args.language}_{args.shots}_{args.context_cache}_{args.difficulty}_times.pkl")
    with open(times_path, "wb") as f:
        pickle.dump(times, f)
    print(f"> Execution times and metadata (tokens) saved to {times_path}.")

        

        