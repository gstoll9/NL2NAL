import os
import sys
import json
import time
import urllib.parse
import re
import requests
from datetime import datetime
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field
from typing import List, Dict, Optional
from google import genai
from google.genai import types
from dotenv import load_dotenv
import subprocess
from wikiScraper import full_parse_wikipedia

# output directory
output_folder = os.path.join("artifacts", "driftscript_output")
output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), output_folder)
os.makedirs(output_dir, exist_ok=True)

# Load environment variables from .env file
load_dotenv()

# Initialize Gemini client
api_key = os.environ.get("GEMINI_API_KEY")
model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")

if not api_key:
    print("Warning: Could not initialize Gemini client. Set GEMINI_API_KEY.", file=sys.stderr)
    client = None
else:
    client = genai.Client(api_key=api_key)

class DriftScriptOutput(BaseModel):
    driftscript: List[str] = Field(..., description="List of DriftScript (Lisp-like NAL) statements for the paragraph.")

def setup_context_cache(topic: str, logic_objects_path: List[str], ttl=1200) -> str:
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
        
    script_dir = os.path.dirname(os.path.abspath(__file__))
    state_file = os.path.join(script_dir, ".gemini_cache_state.json")
    
    # Try to load existing cached content name and verify if it's still alive on the server
    if os.path.exists(state_file):
        try:
            with open(state_file, "r") as f:
                state_data = json.load(f)
            cache_topic = state_data.get("topic")
            if cache_topic == topic:
                cached_name = state_data.get("cache_name")
                if cached_name:
                    print(f"Checking existing context cache: {cached_name}...")
                    # Verify existence with the Gemini server
                    retrieved_cache = client.caches.get(name=cached_name)
                    print(f"Found active existing context cache: {retrieved_cache.name}. Reusing cached session.")
                    return retrieved_cache.name
        except Exception as check_err:
            print(f"Existing cache expired or invalid ({check_err}). Recreating a new one...")
            
    pdf_path = os.path.join(script_dir, "finetuneData", "DriftScript.pdf")
    cheatsheet_path = os.path.join(script_dir, "finetuneData", "DriftScript_CheatSheet.md")
    
    if not os.path.exists(pdf_path) or not os.path.exists(cheatsheet_path):
        raise FileNotFoundError(f"Setup reference files not found ({pdf_path} or {cheatsheet_path}).")
        
    print("Uploading reference documents for context caching...")
    try:
        pdf_file = client.files.upload(file=pdf_path, config=dict(mime_type='application/pdf'))
        cheatsheet_file = client.files.upload(file=cheatsheet_path, config=dict(mime_type='text/markdown'))
        logic_object_files = client.files.upload(file=logic_objects_path, config=dict(mime_type='text/plain'))
        
        print("Creating context cache across uploaded files...")
        cache = client.caches.create(
            model=model,
            config=types.CreateCachedContentConfig(
                contents=[
                    pdf_file,
                    cheatsheet_file,
                    logic_object_files
                ],
                ttl=ttl,  # Cache TTL must be at least 300s (5 minutes) in Gemini/GCP API
                system_instruction="You are a logical translation assistant. Translate the user's natural language statement into DriftScript, a Lisp-like DSL for Non-Axiomatic Logic.  Use the provided reference documents to inform your translations."
            )
        )
        print(f"Context cache successfully created: {cache.name}")
        
        # Save cache name to local state file
        with open(state_file, "w") as f:
            json.dump({"topic": topic, "cache_name": cache.name}, f)
            
        return cache.name
    except Exception as e:
        raise RuntimeError(f"Context cache creation failed: {e}")

def process_paragraph_with_llm(headers: list, text: str, lst: list, logic_objects: set, cached_content_name: str = None) -> DriftScriptOutput:
    """
    Calls the LLM to translate a paragraph into DriftScript, maintaining state.
    """
    user_prompt = f"""
Page Title: {headers[0]}
Headers:
{headers[1:] if headers[1:] else ""}

Paragraph Text:
{text}

{f"List text: {str(lst)}" if lst else ""}

Logic objects in this paragraph:
{logic_objects}

CRITICAL CONSTRAINTS:
1. All DriftScript statements are wrapped in parenthesis ()
2. All DriftScript statements start with believe (believe ...)
3. Do not include logic with numerical facts or measurements including comparisons, such as "90% mass", "5 astronomical units", "more_mass" etc.
4. Use the existing logic objects. Only add to them very sparingly.
5. You must output valid DriftScript statements. Consider the arity of each term. Use variables where appropriate (e.g., $var).
6. Only use Non-Axiomatic Logic (NAL) levels 1-7.

Analyze the paragraph one sentence at a time. Translate the knowledge into DriftScript statements using the provided logic objects as entities. Update the list of all logic objects.
"""

    if not client:
        raise RuntimeError("Gemini client is not initialized. Please set the GEMINI_API_KEY environment variable.")

    # Configure caching
    config_kwargs = {
        "response_mime_type": "application/json",
        "response_schema": DriftScriptOutput,
    }
    if cached_content_name:
        config_kwargs["cached_content"] = cached_content_name
    else:
        raise ValueError("cached_content_name is missing or invalid. The context cache is strictly required to execute translation queries.")

    try:
        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config=types.GenerateContentConfig(**config_kwargs)
        )
        return DriftScriptOutput.model_validate_json(response.text), response.usage_metadata
    except Exception as e:
        print(f"Error during Gemini generation: {e}")
        raise e

def validate_driftscript(statements: List[str]) -> tuple[bool, str]:
    """
    Validates a list of DriftScript statements using the compiled bin/driftscript binary.
    Returns (success, message). On success, message is the compiled Narsese output.
    On failure, message is the compiler error.
    """
    if not statements:
        return True, ""
        
    script_dir = os.path.dirname(os.path.abspath(__file__))
    binary_path = os.path.join(script_dir, "DriftNARS-main", "bin", "driftscript")
    
    if not os.path.exists(binary_path):
        return False, f"driftscript executable not found at {binary_path}. Please compile it first."
        
    input_text = "\n".join(statements) + "\n"
    
    try:
        proc = subprocess.run(
            [binary_path],
            input=input_text,
            text=True,
            capture_output=True,
            check=False
        )
        if proc.returncode == 0:
            return True, proc.stdout
        else:
            return False, proc.stderr.strip() or f"Compiler failed with exit code {proc.returncode}"
    except Exception as e:
        return False, f"Exception running driftscript validation: {e}"

def append_to_jsonl(filename: str, paragraph_text: str, result: DriftScriptOutput, is_valid: bool, error_msg: str = None):
    """
    Appends the translated paragraph to a jsonl file 
    in the exact finetuning format requested by the user.
    """
    if not result.driftscript:
        return
        
    assistant_content = "\n".join(result.driftscript)
    
    record = {
        "messages": [
            {"role": "user", "content": paragraph_text},
            {"role": "assistant", "content": assistant_content}
        ],
        "validation_passed": is_valid
    }
    if not is_valid and error_msg:
        record["validation_error_message"] = error_msg
    
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    with open(filename, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")

def main():
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    full_time_start = time.time()
    times = {
        'timestamp': timestamp,
        'total_execution_time': 0,
        'context_cache_setup': 0,
        'gemini_api_calls': []
    }
    if len(sys.argv) < 2:
        print("Usage: python driftscript_pipeline.py <Wikipedia_Topic>")
        sys.exit(1)
        
    topic = sys.argv[1]
    print(f"Fetching Wikipedia page for: {topic}...")
    
    _, paragraphs, _, _ = full_parse_wikipedia(topic)
    
    excluded_sections = {"see also", "notes", "references", "external links", "further reading", "works cited", "bibliography", "sources", "footnotes", "citations", "acknowledgments", "acknowledgements"}
    paragraphs = paragraphs[~paragraphs['h2'].str.lower().isin(excluded_sections)]
    
    paragraphs = paragraphs.iloc[:] # For splicing
    
    print(f"Found {len(paragraphs)} paragraphs to process.")
    
    topic = topic.replace(" ", "_")
    topic_output = os.path.join(output_dir, topic)
    os.makedirs(topic_output, exist_ok=True)

    all_logic_objects = set([obj for objects in paragraphs.logic_objects for obj in objects])
    logic_objects_file = os.path.join(topic_output, f"{topic}_logicObjects_{timestamp}.txt")
    os.makedirs(os.path.dirname(logic_objects_file), exist_ok=True)
    with open(logic_objects_file, "w", encoding="utf-8") as f:
        f.write("Existing Logic Objects:\n")
        f.write("\n".join(list(all_logic_objects)))
    print(f"> Initial logic objects saved to {logic_objects_file}.")
    
    # Initialize context caching if reference files are available
    context_time_start = time.time()
    cached_content_name = setup_context_cache(topic, logic_objects_file, ttl=1200)
    times['context_cache_setup'] = time.time() - context_time_start
    
    print(f"Processing {len(paragraphs)} paragraphs through the Gemini pipeline...\n")
    
    jsonl_filename = os.path.join(topic_output, f"{topic}_dataset_{timestamp}.jsonl")

    # Rate limiting tracking
    daily_request_count = 0
    MAX_DAILY_REQUESTS = 500
    RPM_LIMIT = 15
    DELAY_BETWEEN_REQUESTS = 60.0 / RPM_LIMIT # exactly 4 seconds minimum per request

    for i, (_, p) in enumerate(paragraphs.iterrows()):
        if daily_request_count >= MAX_DAILY_REQUESTS:
            print("Reached maximum 500 requests per day limit. Halting.")
            break

        headers = [h for h in [p['h1'], p['h2'], p['h3'], p['h4'], p['h5'], p['h6']] if h is not None]
        text = p['text']
        lst = p['list']
        logic_objects = p['logic_objects']    

        print(f"--- Paragraph {i+1} of {len(paragraphs)} ---")
        print(f"Page Title: {headers[0]}")
        print(f"Headers: {headers[1:] if headers[1:] else ''}")
        print(f"Text: {text}")
        print(f"List: {lst}")
        print(f"Logic Objects: {logic_objects}")
        print("Translating via Gemini...")
        
        start_time = time.time()
        result, metadata = process_paragraph_with_llm(headers, text, lst, logic_objects, cached_content_name=cached_content_name)
        api_time = time.time() - start_time
        times['gemini_api_calls'].append([api_time, metadata])
        print(f"Gemini API call completed in \033[93m{api_time:.2f}\033[0m seconds.")
        daily_request_count += 1
        
        new_logic_objects = []
        if result.driftscript:
            print("Validating generated DriftScript...")
            valid, validation_msg = validate_driftscript(result.driftscript)
            if valid:
                print("Validation: \033[92mPASSED!\033[0m Generated DriftScript:")
                append_to_jsonl(jsonl_filename, text, result, is_valid=True)
            else:
                print(f"Validation: \033[91mFAILED!\033[0m DriftScript compilation error:\n\033[91m{validation_msg}\033[0m")
                append_to_jsonl(jsonl_filename, text, result, is_valid=False, error_msg=validation_msg)
            print(f"> Written to {jsonl_filename}")
            
            # print DriftScript statements
            for stmt in result.driftscript:
                    print("  ", stmt)

            # Get text between quotes to identify new logic objects
            stmt_logic_objects = re.findall(r'"([^"]*)"', ''.join(result.driftscript))
            new_logic_objects = list(set(stmt_logic_objects) - set(all_logic_objects))
            print("New Logic Objects:", new_logic_objects)
        
        # Update global state
        all_logic_objects.update(new_logic_objects)
            
        elapsed_time = time.time() - start_time
        sleep_time = max(0, DELAY_BETWEEN_REQUESTS - elapsed_time)
        if sleep_time > 0:
            print(f"Rate limiting: sleeping for {sleep_time:.2f} seconds...")
            time.sleep(sleep_time)
            
        print("="*60)
        
    # save all logic objects
    with open(logic_objects_file, "w", encoding="utf-8") as f:
        f.write("Existing Logic Objects:\n")
        f.write("\n".join(list(all_logic_objects)))
    print(f"> Final logic objects saved to {logic_objects_file}.")
    
    print("\n--- Final Global State ---")
    print("All Logic Objects:", all_logic_objects)

    times['total_execution_time'] = time.time() - full_time_start
    times_path = os.path.join(topic_output, f"{topic.replace(' ', '_')}_times_{timestamp}.json")
    
    # Convert all numeric values to ensure JSON serializability
    times_serializable = {k: v for k, v in times.items()}
    with open(times_path, "w", encoding="utf-8") as f:
        json.dump(times_serializable, f, indent=4)

if __name__ == "__main__":
    main()
