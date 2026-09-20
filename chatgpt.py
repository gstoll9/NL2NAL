"""ChatGPT (OpenAI) backend for `reasoning_pipeline.py`, with the same surface as
`gemini.py`: `setup_context_cache()`, `prompt()`, `is_degenerate()`.

Like Claude (see `claude.py`), OpenAI has no server-side cache object -- it has
**prompt caching** over a byte-identical prefix. It comes in two modes:

- implicit (every supported model): the server caches the longest prefix of each
  request on its own, for prompts of 1,024+ tokens. `prompt_cache_key` is a
  routing hint so requests sharing a prefix land on the same cache.
- explicit (GPT-5.6 and later): `prompt_cache_options: {"mode": "explicit"}` on
  the request plus a `prompt_cache_breakpoint` marker on the last reusable
  content block, so only the stable prefix is ever written (the per-row question
  after it is not), at ~10% of the input price on a hit.

`setup_context_cache()` reads the reference files locally and builds one
`developer` message -- instructions, then one `input_text` block per document,
breakpoint on the last -- filed in `_caches` under the caller's `cache_key`,
which is the handle it returns. `prompt()` prepends that message to every
request and asks for explicit caching; a model that rejects the explicit fields
(anything before GPT-5.6) gets them stripped once and the handle is marked
implicit, since caching still happens there, just without the breakpoint.

No `temperature` is sent: GPT-5 reasoning models reject any value but the
default. Reasoning is **off** by default (`reasoning: {"effort": "none"}`), so
the run is not billed for, or shaped by, reasoning tokens -- the same default
the other two backends use; `OPENAI_REASONING_EFFORT` (none/minimal/low/medium/
high/xhigh/max) turns it up. A model that rejects `none` (GPT-6 Astra returns a
400) is retried once at `minimal`, the lowest level it accepts, and that
downgrade is remembered for the rest of the run.
"""
import os
import sys
from typing import List, Optional, Tuple, TypeVar

import openai
from dotenv import load_dotenv
from pydantic import BaseModel

import llm_common
from llm_common import UsageMetadata, read_reference_files, document_block_text

load_dotenv()

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5.6-terra")
DEFAULT_EFFORT = os.environ.get("OPENAI_REASONING_EFFORT", "none")
MAX_OUTPUT_TOKENS = 8192

is_degenerate = llm_common.is_degenerate

try:
    client = openai.OpenAI()
except Exception as init_err:
    print(f"Warning: Could not initialize OpenAI client ({init_err}). Set OPENAI_API_KEY.", file=sys.stderr)
    client = None

# cache handle -> {"prefix": [developer message], "prompt_cache_key": ..., "explicit": bool}
_caches: dict[str, dict] = {}

_EXPLICIT_FIELDS = ("prompt_cache_options", "prompt_cache_breakpoint")
# models that turned out to reject reasoning.effort="none" -> the effort used instead
_effort_downgrades: dict[str, str] = {}


def resolve_cache_name(cache_name: Optional[str]) -> Optional[str]:
    """Identity -- kept so callers written against `gemini.py`'s alias map work."""
    return cache_name


def setup_context_cache(
    file_paths: List[str],
    cache_key: str,
    model: str = DEFAULT_MODEL,
    ttl: int = 600,
    system_prompt: Optional[str] = None,
    state_file: Optional[str] = None) -> str:
    """Builds the cached developer-message prefix for `file_paths` and returns
    its handle.

    `ttl` and `state_file` are accepted for signature parity with the Gemini
    backend. OpenAI's cache lifetime is fixed (30 minutes from the last use on
    GPT-5.6+, refreshed by every hit), and there is nothing server-side to
    remember between processes.
    """
    if not client:
        raise RuntimeError("OpenAI client is not initialized. Please set the OPENAI_API_KEY environment variable.")

    documents = read_reference_files(file_paths)
    instructions = system_prompt or (
        "You are a logical translation assistant. Translate the user's natural language statements "
        "or question into DriftScript, a Lisp-like DSL for Non-Axiomatic Logic. Use the provided "
        "reference documents to inform your translations.")

    # The instructions go in a developer message rather than the top-level
    # `instructions` field because that field cannot carry a cache breakpoint.
    content = [{"type": "input_text", "text": instructions}]
    for name, text in documents:
        print(f"  Inlining: {name}")
        content.append({"type": "input_text", "text": document_block_text(name, text)})
    content[-1]["prompt_cache_breakpoint"] = {"mode": "explicit"}

    total_chars = sum(len(block["text"]) for block in content)
    print(f"Context prefix: ~{total_chars // 4} tokens (explicit breakpoint on the last block; "
          f"prompts under 1,024 tokens are not cached).")

    _caches[cache_key] = {
        "prefix": [{"role": "developer", "content": content}],
        "prompt_cache_key": cache_key,
        "explicit": True,
    }
    return cache_key


def _strip_explicit(entry: dict) -> None:
    """Downgrades a handle to implicit caching: drops the breakpoint marker from
    its blocks and remembers not to send `prompt_cache_options` again."""
    for message in entry["prefix"]:
        for block in message["content"]:
            block.pop("prompt_cache_breakpoint", None)
    entry["explicit"] = False


def _rejects_effort_none(e: Exception) -> bool:
    """True for the 400 a model returns when it does not support
    `reasoning.effort: "none"` (GPT-6 Astra, per the docs)."""
    if not isinstance(e, openai.BadRequestError):
        return False
    # Either "reasoning.effort ..." or the generic "Unsupported value: 'none' is
    # not supported with this model" -- the latter never names the parameter.
    message = str(e).lower()
    return "effort" in message or "reasoning" in message or ("'none'" in message and "support" in message)


def _rejects_explicit_caching(e: Exception) -> bool:
    """True for the 400 an older model returns for the explicit-caching fields;
    anything else (quota, malformed prompt, server error) is not a reason to
    retry without them."""
    if not isinstance(e, openai.BadRequestError):
        return False
    message = str(e).lower()
    return any(field in message for field in _EXPLICIT_FIELDS)


def _usage_metadata(usage) -> UsageMetadata:
    """OpenAI's usage -> the dashboard's Gemini-shaped counts.

    `input_tokens` already includes the cached portion, matching Gemini's
    `prompt_token_count`; `input_tokens_details.cache_write_tokens` (billed at a
    1.25x premium the dashboard does not model) stays in `raw`. `output_tokens`
    includes reasoning tokens; the
    dashboard bills `candidates` and `thoughts` separately at the output rate,
    so reasoning is split out to avoid counting it twice.
    """
    input_details = getattr(usage, "input_tokens_details", None)
    output_details = getattr(usage, "output_tokens_details", None)
    cached = (getattr(input_details, "cached_tokens", 0) or 0)
    reasoning = (getattr(output_details, "reasoning_tokens", 0) or 0)
    output = usage.output_tokens or 0
    return UsageMetadata(
        prompt_token_count=usage.input_tokens or 0,
        cached_content_token_count=cached,
        candidates_token_count=max(output - reasoning, 0),
        thoughts_token_count=reasoning,
        raw=usage.model_dump() if hasattr(usage, "model_dump") else dict(usage),
    )


def prompt(
    prompt: str = None,
    response_schema: type[T] = None,
    cached_content_name: str = None,
    model: str = DEFAULT_MODEL,
    effort: Optional[str] = DEFAULT_EFFORT,
    system_prompt: str = None,
) -> Tuple[T, UsageMetadata]:
    """
    Calls the LLM to translate a paragraph into DriftScript or Narsese.

    With a `cached_content_name`, the developer message `setup_context_cache`
    built under that handle leads the input. Without one, `system_prompt` (if
    given) is sent as a plain developer message -- the same as the Gemini
    backend's zero-context behaviour, so `-c 0` runs are comparable across
    providers.
    """
    if not client:
        raise RuntimeError("OpenAI client is not initialized. Please set the OPENAI_API_KEY environment variable.")

    entry = None
    if cached_content_name:
        entry = _caches.get(cached_content_name)
        if entry is None:
            raise RuntimeError(
                f"Unknown context cache handle {cached_content_name!r}: it was not created by "
                f"setup_context_cache() in this process, so its files and system prompt are unknown.")
        prefix = entry["prefix"]
    elif system_prompt:
        prefix = [{"role": "developer", "content": system_prompt}]
    else:
        prefix = []

    def generate():
        kwargs = {
            "model": model,
            "input": prefix + [{"role": "user", "content": prompt}],
            "text_format": response_schema,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        }
        used_effort = _effort_downgrades.get(model, effort)
        if used_effort:
            kwargs["reasoning"] = {"effort": used_effort}
        if entry:
            kwargs["prompt_cache_key"] = entry["prompt_cache_key"]
            if entry["explicit"]:
                kwargs["prompt_cache_options"] = {"mode": "explicit"}
        return client.responses.parse(**kwargs)

    try:
        try:
            response = generate()
        except Exception as e:
            if entry and entry["explicit"] and _rejects_explicit_caching(e):
                print(f"\033[93m{model} rejects explicit prompt caching ({e}); falling back to implicit caching.\033[0m")
                _strip_explicit(entry)
                response = generate()
            elif effort == "none" and model not in _effort_downgrades and _rejects_effort_none(e):
                print(f"\033[93m{model} rejects reasoning.effort=none ({e}); using minimal for the rest of the run.\033[0m")
                _effort_downgrades[model] = "minimal"
                response = generate()
            else:
                raise

        # An incomplete response (cut off at max_output_tokens) or a refusal has
        # no parseable output. Raising hands the row to translate_with_retry's
        # UNUSABLE GENERATION path, as with Gemini.
        if getattr(response, "status", None) == "incomplete":
            details = getattr(response, "incomplete_details", None)
            raise RuntimeError(f"OpenAI response incomplete (reason={getattr(details, 'reason', None)})")
        if response.output_parsed is None:
            refusal = next(
                (item.refusal for msg in response.output if getattr(msg, "type", None) == "message"
                 for item in msg.content if getattr(item, "type", None) == "refusal"), None)
            raise RuntimeError(f"OpenAI returned no structured output (refusal={refusal!r})")

        return response.output_parsed, _usage_metadata(response.usage)

    except Exception as e:
        print(f"Error during OpenAI generation: {e}")
        raise e
