from typing import List
import os
import sys
import json
from google import genai
from google.genai import types, errors
from dotenv import load_dotenv
from typing import TypeVar
from pydantic import BaseModel

load_dotenv()

T = TypeVar("T", bound=BaseModel)

api_key = os.environ.get("GEMINI_API_KEY")
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
# Thinking is off by default so translations are not billed for (or shaped by)
# reasoning tokens. Gemini 3.x has no true "off": MINIMAL is the floor, and on
# flash-lite it measured 0 thinking tokens across 2,107 pipeline calls, where
# flash's default MEDIUM averaged ~2,000 per call. Set GEMINI_THINKING_LEVEL to
# LOW/MEDIUM/HIGH to turn it up.
DEFAULT_THINKING_LEVEL = os.environ.get("GEMINI_THINKING_LEVEL", "MINIMAL")


if not api_key:
    print("Warning: Could not initialize Gemini client. Set GEMINI_API_KEY.", file=sys.stderr)
    client = None
else:
    client = genai.Client(api_key=api_key)

mime_types = {
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".json": "application/json",
    ".jsonl": "application/json",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".html": "text/html",
    ".htm": "text/html",
    ".xml": "text/xml",
    ".yaml": "text/plain",
    ".yml": "text/plain",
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

# `is_degenerate` lives in llm_common so every backend shares one detector; it is
# re-exported here because the older pipelines import it from this module.
import llm_common
is_degenerate = llm_common.is_degenerate


def check_existing_cache(state_file: str="./.gemini_cache_state.json", cache_key: str=None) -> str | None:
    try:
        with open(state_file, "r") as f:
            state_data = json.load(f)
        old_cache_key = state_data.get("cache_key")
        if cache_key and old_cache_key == cache_key:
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

# How each cache this process knows about was built (`setup_context_cache`'s own
# kwargs), keyed by cache name. A cache can vanish mid-run -- its TTL expires, or
# the server drops it -- and `prompt()` is only ever handed the name, so this is
# what lets it rebuild the same cache rather than fail every remaining row.
_cache_recipes: dict[str, dict] = {}
# stale cache name -> the name it was rebuilt under. Callers keep passing the name
# `setup_context_cache` first returned; `prompt()` resolves it through here so the
# rebuild is transparent to them.
_cache_aliases: dict[str, str] = {}


def resolve_cache_name(cache_name: str | None) -> str | None:
    """Follows `_cache_aliases` to the cache name currently live for `cache_name`."""
    seen = set()
    while cache_name in _cache_aliases and cache_name not in seen:
        seen.add(cache_name)
        cache_name = _cache_aliases[cache_name]
    return cache_name


def _is_missing_cache_error(e: Exception) -> bool:
    """True for the API error a request gets when its `cached_content` no longer
    exists: a 403 PERMISSION_DENIED / 404 NOT_FOUND whose message names the cache
    ("CachedContent not found (or permission denied)"). Anything else -- quota,
    malformed request, server error -- is not a reason to rebuild the cache."""
    if not isinstance(e, errors.APIError) or getattr(e, "code", None) not in (403, 404):
        return False
    return "cache" in str(e).lower()


def remake_context_cache(stale_name: str) -> str:
    """Rebuilds the cache that was known as `stale_name` from its recorded recipe
    and returns the new name, recording the alias so later `prompt()` calls that
    still carry the old name land on the new cache."""
    stale_name = resolve_cache_name(stale_name)
    recipe = _cache_recipes.get(stale_name)
    if recipe is None:
        raise RuntimeError(
            f"Context cache {stale_name} is gone and cannot be rebuilt: it was not created by "
            f"setup_context_cache() in this process, so its files and system prompt are unknown.")
    print(f"\033[93mContext cache {stale_name} no longer exists. Remaking it...\033[0m")
    # `check_existing_cache` would otherwise find the stale name in the state file,
    # ask the server for it and fail -- skip that round trip by dropping it first.
    state_file = recipe["state_file"]
    if os.path.exists(state_file):
        os.remove(state_file)
    new_name = setup_context_cache(**recipe)
    _cache_aliases[stale_name] = new_name
    return new_name


def setup_context_cache(
    file_paths: List[str],
    cache_key: str,
    model: str=DEFAULT_MODEL,
    ttl: int=600,
    system_prompt: str=None,
    state_file: str="./.gemini_cache_state.json") -> str:
    """
    Checks for a valid existing context cache on the server, or uploads
    reference files to the Gemini server and creates a new context cache.
    Returns the cache resource name.
    """
    if not client:
        raise RuntimeError("Gemini client is not initialized. Please set the GEMINI_API_KEY environment variable.")
    recipe = dict(file_paths=list(file_paths), cache_key=cache_key, model=model, ttl=ttl,
                  system_prompt=system_prompt, state_file=state_file)
    if ttl < 300:
        ttl = 300
    ttl = f"{ttl}s"

    # check for existing cache
    if os.path.exists(state_file):
        cache_name = check_existing_cache(state_file, cache_key)
        if cache_name:
            _cache_recipes[cache_name] = recipe
            return cache_name
    
    # upload files to gemini
    try:
        print("Uploading reference documents for context caching...")
        files = []
        for path in file_paths:
            
            if not os.path.exists(path):
                raise FileNotFoundError(f"Reference file not found ({path}).")
            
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
            json.dump({"cache_key": cache_key, "cache_name": cache.name}, f)

        _cache_recipes[cache.name] = recipe
        return cache.name
    except Exception as e:
        raise RuntimeError(f"Context cache creation failed: {e}")

def thinking_config(model: str, level: str = DEFAULT_THINKING_LEVEL) -> types.ThinkingConfig:
    """The request's thinking setting. Gemini 3.x models take `thinking_level`;
    the 2.5 generation predates it and takes a token `thinking_budget` instead
    (0 = off), and a request that sets both is rejected -- so pick by model."""
    if model.startswith("gemini-2"):
        return types.ThinkingConfig(thinking_budget=0 if level.upper() == "MINIMAL" else -1)
    return types.ThinkingConfig(thinking_level=level.upper())


def prompt(
    prompt: str = None,
    response_schema: type[T] = None,
    cached_content_name: str = None,
    model: str = DEFAULT_MODEL,
    system_prompt: str = None,
    thinking_level: str = DEFAULT_THINKING_LEVEL,
) -> tuple[T, types.GenerateContentResponseUsageMetadata]:
    """
    Calls the LLM to translate a paragraph into DriftScript or Narsese.

    If the request fails because `cached_content_name` no longer exists on the
    server (TTL expired mid-run, most commonly), the cache is rebuilt from the
    recipe `setup_context_cache` recorded and the call is retried once against
    the new cache. The caller can keep passing the original name afterwards.

    `system_prompt` is only sent when there is no cache: a cache carries its own
    system instruction, and the API rejects a request that sets both.
    """
    if not client:
        raise RuntimeError("Gemini client is not initialized. Please set the GEMINI_API_KEY environment variable.")

    cached_content_name = resolve_cache_name(cached_content_name)

    def generate(cache_name: str | None):
        config_kwargs = {
            "response_mime_type": "application/json",
            "response_schema": response_schema,
            "thinking_config": thinking_config(model, thinking_level),
        }
        if cache_name:
            config_kwargs["cached_content"] = cache_name
        elif system_prompt:
            config_kwargs["system_instruction"] = system_prompt
        return client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs)
        )

    # LLM call
    try:
        try:
            response = generate(cached_content_name)
        except Exception as e:
            if not (cached_content_name and _is_missing_cache_error(e)):
                raise
            print(f"Error during Gemini generation: {e}")
            response = generate(remake_context_cache(cached_content_name))

        # A blocked prompt or a candidate cut off for anything other than STOP
        # leaves `response.text` as None, which would otherwise surface as an
        # opaque pydantic error on `model_validate_json(None)`.
        if response.text is None:
            feedback = response.prompt_feedback
            finish = response.candidates[0].finish_reason if response.candidates else None
            raise RuntimeError(
                f"Gemini generation returned no text (finish_reason={finish}, "
                f"block_reason={feedback.block_reason if feedback else None})")

        return response_schema.model_validate_json(response.text), response.usage_metadata

    except Exception as e:
        print(f"Error during Gemini generation: {e}")
        raise e