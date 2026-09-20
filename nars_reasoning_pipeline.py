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
from gemini import prompt, is_degenerate #, setup_context_cache

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

# Command-line argument parsing (language, cheatsheet, shots)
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

context_strength = args.difficulty[0]
test_strength = args.difficulty[1]

# script directory
script_dir = os.path.dirname(os.path.abspath(__file__))
run_name = f"nars_reasoning_pipeline_{args.language}_{args.shots}_{args.context_cache}_{context_strength}_{args.model}"

# output directory
output_folder = os.path.join("artifacts", "nars_reasoning_output", f"{args.model}")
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

def check_existing_cache(state_file: str) -> str | None:
    try:
        with open(state_file, "r") as f:
            state_data = json.load(f)
        cache_topic = state_data.get("topic")
        if cache_topic == run_name:
            cached_name = state_data.get("cache_name")
            if cached_name:
                print(f"Checking existing context cache: {cached_name}...")
                # Verify existence with the Gemini server
                retrieved_cache = client.caches.get(name=cached_name)
                print(f"Found active existing context cache: {retrieved_cache.name}. Reusing cached session.")
                return retrieved_cache.name
    except Exception as check_err:
        print(f"Existing cache expired or invalid ({check_err}). Recreating a new one...")
    return None

def setup_context_cache(file_paths: List[str], ttl: int=600, system_prompt: str=None) -> str:
    """
    Checks for a valid existing context cache on the server, or uploads 
    reference files to the Gemini server and creates a new context cache.
    Returns the cache resource name.
    """
    if not client:
        raise RuntimeError("Gemini client is not initialized. Please set the GEMINI_API_KEY environment variable.")
    if ttl < 300:
        ttl = 300
    ttl = f"{ttl}s"
        
    state_file = os.path.join(script_dir, ".gemini_cache_state.json")
    
    # Try to load existing cached content name and verify if it's still alive on the server
    if os.path.exists(state_file):
        cache_name = check_existing_cache(state_file)
        if cache_name:
            return cache_name
    
    # upload files to gemini
    try:
        print("Uploading reference documents for context caching...")
        files = []
        for path in file_paths:
            if not os.path.exists(path):
                raise FileNotFoundError(f"Reference file not found ({path}).")
            mime_types = {
                ".md": "text/markdown",
                ".txt": "text/plain",
                ".json": "application/json",
                ".jsonl": "application/json",
                ".csv": "text/csv",
                ".tsv": "text/tab-separated-values",
                ".html": "text/html",
                ".htm": "text/html",
                ".xml": "application/xml",
                ".yaml": "application/x-yaml",
                ".yml": "application/x-yaml",
                ".pdf": "application/pdf",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".bmp": "image/bmp",
                ".webp": "image/webp",
                ".mp3": "audio/mpeg",
                ".wav": "audio/wav",
                ".mp4": "video/mp4",
                ".avi": "video/x-msvideo",
                ".mov": "video/quicktime",
                ".zip": "application/zip",
                ".tar": "application/x-tar",
                ".gz": "application/gzip",
                ".7z": "application/x-7z-compressed",
                ".doc": "application/msword",
                ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ".ppt": "application/vnd.ms-powerpoint",
                ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                ".xls": "application/vnd.ms-excel",
                ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }
            ext = path.split('.')[-1]
            mime_type = mime_types.get(f".{ext}", "text/plain")
            print(f"  Uploading: {path}")
            files.append(
                client.files.upload(file=path, config=dict(mime_type=mime_type))
            )
        
        # create context cache
        print("Creating context cache...")
        cache = client.caches.create(
            model=model,
            config=types.CreateCachedContentConfig(
                contents=files,
                ttl=ttl,  # Cache TTL must be at least 300s (5 minutes) in Gemini/GCP API
                system_instruction=system_prompt or "You are a logical translation assistant. Translate the user's natural language statements or question into DriftScript, a Lisp-like DSL for Non-Axiomatic Logic.  Use the provided reference documents to inform your translations."
            )
        )
        print(f"Context cache successfully created: {cache.name}")
        
        # Save cache name to local state file
        with open(state_file, "w") as f:
            json.dump({"topic": run_name, "cache_name": cache.name}, f)
            
        return cache.name
    except Exception as e:
        raise RuntimeError(f"Context cache creation failed: {e}")


def translation_prompt(text: str, text_or_question: str = "text", cached_content_name: str = None) -> LogicOutput:
    """
    Calls the LLM to translate a paragraph into DriftScript or Narsese.
    """
    lang = args.language.capitalize() if args.language == "narsese" else "DriftScript"
    user_prompt = f"Translate the following {text_or_question} into {lang}:\n{text}"

    if not client:
        raise RuntimeError("Gemini client is not initialized. Please set the GEMINI_API_KEY environment variable.")

    # Configure caching
    config_kwargs = {
        "response_mime_type": "application/json",
        "response_schema": LogicOutput,
        "temperature": 0.0,
    }
    if cached_content_name:
        config_kwargs["cached_content"] = cached_content_name

    # LLM call
    try:
        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config=types.GenerateContentConfig(**config_kwargs)
        )

    except Exception as e:
        print(f"Error during Gemini generation: {e}")
        raise e

    # A row's worth of statements never approaches MAX_OUTPUT_TOKENS, so hitting
    # the ceiling means the model fell into a repetition loop. That comes back as
    # JSON truncated mid-string, which reads like a malformed response unless the
    # finish reason is checked -- and it kills the run at whichever row it lands
    # on. Treat it as an empty generation instead, the same as a refusal: the row
    # records as a failed translation and the remaining rows still run.
    finish_reason = response.candidates[0].finish_reason if response.candidates else None
    try:
        return LogicOutput.model_validate_json(response.text), response.usage_metadata
    except Exception as e:
        print(f"\033[91mUNUSABLE GENERATION\033[0m (finish_reason={finish_reason}): {e}")
        return LogicOutput(driftscript=[]), response.usage_metadata

def translate_with_retry(text: str, text_or_question: str, cached_content_name: str, times: dict) -> LogicOutput:
    """One translation, retried once if the model degenerates into prose.

    Degeneration is not a property of the row -- the same row translated cleanly
    on one run and looped on the next -- because temperature 0 is greedy, not
    deterministic: the same prompt can tip into a repetition attractor on one
    call and not the next. So a single retry is usually enough to escape it.

    An unusable generation counts as degenerate too: a loop long enough to hit
    the model's output ceiling comes back as JSON truncated mid-string, which is
    the same failure caught earlier. Both calls are timed and recorded, so the
    retry's tokens show up in the cost tracking rather than going missing.
    """
    result = None
    for attempt in (1, 2):
        start_time = time.time()
        candidate, metadata = translation_prompt(
            text, text_or_question=text_or_question, cached_content_name=cached_content_name)
        times['gemini_api_calls'].append(
            {"elapsed_time": time.time() - start_time, "model": args.model, "metadata": metadata})

        if result is None:
            result = candidate           # keep the first attempt unless a retry beats it
        if candidate.driftscript and not is_degenerate(candidate.driftscript):
            return candidate
        if attempt == 1:
            print(f"\033[93mDegenerate generation, retrying once...\033[0m")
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

if __name__ == "__main__":
    full_time_start = time.time()
    times = {
        'timestamp': timestamp,
        'total_execution_time': 0,
        'context_cache_setup': 0,
        'gemini_api_calls': []
    }

    # capital Narsese or DriftScript
    lang = args.language.capitalize() if args.language == "narsese" else "DriftScript"

    # context cache files
    context_cache_files = []

    if args.context_cache == 2:
        # include cheatsheet
        cheatsheet_path = os.path.join(script_dir, "context", f"{args.language}_cheatsheet.md")
        if not os.path.exists(cheatsheet_path):
            raise FileNotFoundError(f"Reference file not found ({cheatsheet_path}).")
        context_cache_files.append(cheatsheet_path)

    if args.context_cache > 0:
        # fewshot examples
        cs_map = dict(zip(['e', 'm', 'h', 'x'], ['easy', 'medium', 'hard', 'mixed']))
        fewshot_path = os.path.join(script_dir, "context", "fewshot", f"FewShot_{cs_map[context_strength]}_{args.shots}_{args.language}.txt")
        if not os.path.exists(fewshot_path):
            raise FileNotFoundError(f"Reference file not found ({fewshot_path}).")
        context_cache_files.append(fewshot_path)

        # system prompt
        system_prompt = "You are a logical translation assistant. Translate the user's natural language statements or question into "
        if args.language == "narsese":
            system_prompt += f"Narsese, the logic language of the Non-Axiomatic Reasoning System (NARS). "
        else:
            system_prompt += f"DriftScript, a Lisp-like DSL for Non-Axiomatic Logic. "
        if args.context_cache > 0:
            system_prompt += "Use the provided reference documents to inform your translations."
        
        context_time_start = time.time()
        cached_content_name = setup_context_cache(context_cache_files, ttl=1200, system_prompt=system_prompt)
        times['context_cache_setup'] = time.time() - context_time_start
    else:
        cached_content_name = None
        times['context_cache_setup'] = 0

    # load dataset
    test_data = pd.read_pickle("./benchmarks/NARS-Reasoning/NARS_Reasoning_v02_test.pkl")
    test_data = test_data[["id", "answer", "context", "question_raw", "difficulty"]]  # limit to a subset for testing
    
    test_easy = test_data[test_data["difficulty"] == "easy"]
    test_medium = test_data[test_data["difficulty"] == "medium"]
    test_hard = test_data[test_data["difficulty"] == "hard"]

    if test_strength == "e":
        test_eval = test_easy
    elif test_strength == "m":
        test_eval = test_medium
    elif test_strength == "h":
        test_eval = test_hard
    elif test_strength == "x":
        test_eval = pd.concat([
            test_easy.sample(10, random_state=42), 
            test_medium.sample(10, random_state=42),
            test_hard.sample(10, random_state=42)
        ], ignore_index=True)

    for index, row in test_eval.sample(30, random_state=42).iterrows():
        print(f"\nProcessing row {index}...")

        # data extraction
        context = row["context"]
        question = row["question_raw"]
        answer = row["answer"]
        record = { "id": row["id"], "context": context, "question": question, "answer": answer }

        # context LLM call
        user_prompt = f"Translate the following text into {lang}:\n{context}"
        context_result = translate_with_retry(context, "text", cached_content_name, times)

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
        question_result = translate_with_retry(
            question, "question", cached_content_name, times)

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

        

        