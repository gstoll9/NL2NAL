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
from wiki_driftscript_pipeline import setup_context_cache, validate_driftscript, append_to_jsonl, DriftScriptOutput

model = "gemini-3.5-flash"

# output directory
output_folder = os.path.join("artifacts", "driftscript_output")
output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), output_folder)
os.makedirs(output_dir, exist_ok=True)

# batch directory
batch_folder = os.path.join("artifacts", "driftscript_batch")
batch_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), batch_folder)
os.makedirs(batch_dir, exist_ok=True)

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

def process_paragraph_for_batch(topic, paragraphs, cached_content_name: str = None) -> str:
    """
    Calls the LLM to translate a paragraph into DriftScript, maintaining state.
    """
    records = []
    for i, (_, p) in enumerate(paragraphs.iterrows()):
        text = p['text']
        lst = p['list']
        logic_objects = p['logic_objects']

        user_prompt = f"""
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
        records.append({
            "key": f"paragraph_{i+1}",
            "request": {
                "contents": [
                    {
                        "parts": [
                            {"text": user_prompt}
                        ]
                    }
                ],
                "generation_config": {
                    "temperature": 1.0
                }
            }
        })
    
    jsonl_filename = os.path.join(batch_dir, f"{topic.replace(' ', '_')}_batch.jsonl")
    with open(jsonl_filename, "a", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record) + "\n")
    print(f"Batch file created at {jsonl_filename}.")

    return jsonl_filename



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

    # Underscore topic and create output directory
    topic = topic.replace(" ", "_")
    topic_output = os.path.join(output_dir, topic)
    os.makedirs(topic_output, exist_ok=True)
    
    excluded_sections = {"see also", "notes", "references", "external links", "further reading", "works cited", "bibliography", "sources", "footnotes", "citations", "acknowledgments", "acknowledgements"}
    paragraphs = paragraphs[~paragraphs['h2'].str.lower().isin(excluded_sections)] # filter out excluded sections
    
    all_logic_objects = set([obj for objects in paragraphs.logic_objects for obj in objects])
    logic_objects_file = os.path.join(topic_output, f"{topic}_logicObjects_{timestamp}.txt")
    with open(logic_objects_file, "w", encoding="utf-8") as f:
        f.write("Existing Logic Objects:\n")
        f.write("\n".join(list(all_logic_objects)))
    print(f"> Initial logic objects saved to {logic_objects_file}.")
    
    # Initialize context caching if reference files are available
    context_time_start = time.time()
    cached_content_name = setup_context_cache(topic, logic_objects_file, ttl=43200)
    times['context_cache_setup'] = time.time() - context_time_start
    
    batch_file = process_paragraph_for_batch(topic, paragraphs, cached_content_name)
    try:
        uploaded_file = client.files.upload(
            file=batch_file,
            config=types.UploadFileConfig(display_name=os.path.basename(batch_file), mime_type='jsonl')
        )
    except Exception as e:
        print(f"Error during file upload: {e}")
        raise e

    print(f"Found {len(paragraphs)} paragraphs to process.")

    # Configure caching
    config_kwargs = {
        "display_name": f"{topic}-{timestamp}",
        "response_mime_type": "application/json",
        "response_schema": DriftScriptOutput,
        "cached_content": cached_content_name
    }
    try:
        file_batch_job = client.batches.create(
            model="gemini-3.5-flash",
            src=uploaded_file.name,
            config=types.GenerateContentConfig(**config_kwargs)
        )
    except Exception as e:
        print(f"Error during Gemini generation: {e}")
        raise e
    
    while True:
        batch_job_inline = client.batches.get(name=file_batch_job.name)
        if batch_job_inline.state.name in ('JOB_STATE_SUCCEEDED', 'JOB_STATE_FAILED', 'JOB_STATE_CANCELLED', 'JOB_STATE_EXPIRED'):
            break
        print(f"Job not finished. Current state: {batch_job_inline.state.name}. Waiting 30 seconds...")
        time.sleep(30)

if __name__ == "__main__":
    main()
