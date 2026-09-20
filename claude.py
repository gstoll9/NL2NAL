"""Claude backend for `reasoning_pipeline.py`, with the same surface as `gemini.py`:
`setup_context_cache()`, `prompt()`, `is_degenerate()`.

The one real difference from Gemini is what a "context cache" is. Gemini keeps a
server-side object that requests reference by name. Claude has **prompt
caching**: a request marks a prefix of its own content with `cache_control`, the
first call writes that prefix to the cache and every later call whose prefix is
byte-identical reads it back at ~10% of the input price. There is no object to
create and nothing that can go missing mid-run -- an expired entry is just
silently re-written by the next call.

So `setup_context_cache()` reads the reference files locally, builds the system
blocks once (instructions first, then one block per document, `cache_control` on
the last one) and files them in `_caches` under the caller's `cache_key`. The
handle it returns *is* that key; `prompt()` looks the blocks up and puts them in
front of every request. `reasoning_pipeline.py` treats the handle as opaque, the
same way it treats Gemini's `cachedContents/...` name.

Anthropic runs safety classifiers on requests, and a benchmark premise about,
say, viruses can trip the `bio` one -- the row comes back as `stop_reason:
"refusal"` with nothing to parse. `fallbacks="default"` (beta
`server-side-fallback-2026-07-01`) has the API re-run a declined request on
Anthropic's recommended substitute for that refusal category, inside the same
call, so the row is answered instead of lost. It is on by default
(`CLAUDE_FALLBACKS=off` disables it); the model that actually answered is kept
in `UsageMetadata.raw["served_by"]` and printed when it differs from the one
requested, since a different model answering is something a benchmark should
know about. A model that rejects the parameter gets it dropped for the run.

Two things the Gemini backend does that this one deliberately does not:

- `temperature=0.0`: rejected with a 400 on Opus 5 / Sonnet 5 (sampling
  parameters were removed from the API), so no temperature is sent.
- A state file: nothing server-side to remember between processes.

Thinking is **off** by default (`thinking: {"type": "disabled"}`), so the run
is not billed for, or shaped by, reasoning tokens -- the same default the other
two backends use. `CLAUDE_THINKING=adaptive` turns it on, and `CLAUDE_EFFORT`
(low/medium/high/xhigh/max) sets `output_config.effort`. Two API rules bind
those together: on Opus 5, `disabled` is only accepted at effort `high` or
below (`xhigh`/`max` with thinking off is a 400), and the Fable/Mythos family
cannot disable thinking at all (`disabled` is a 400; omitting the parameter
runs adaptive) -- `thinking_param()` applies both so the request is valid
rather than failing every row.
"""
import os
import sys
from typing import List, Optional, Tuple, TypeVar

import anthropic
from dotenv import load_dotenv
from pydantic import BaseModel

import llm_common
from llm_common import UsageMetadata, read_reference_files, document_block_text

load_dotenv()

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")
DEFAULT_EFFORT = os.environ.get("CLAUDE_EFFORT")  # unset -> the API's own default
DEFAULT_THINKING = os.environ.get("CLAUDE_THINKING", "disabled")  # "disabled" | "adaptive"
DEFAULT_FALLBACKS = os.environ.get("CLAUDE_FALLBACKS", "default") != "off"
FALLBACK_BETA = "server-side-fallback-2026-07-01"  # the header for the "default" scalar form
MAX_TOKENS = 8192  # translations are a few hundred tokens; this is headroom, not a target

is_degenerate = llm_common.is_degenerate

try:
    # Zero-arg construction resolves ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an
    # `ant auth login` profile, so an unset env var is not by itself a failure.
    client = anthropic.Anthropic()
except Exception as init_err:
    print(f"Warning: Could not initialize Claude client ({init_err}). Set ANTHROPIC_API_KEY.", file=sys.stderr)
    client = None

# cache handle -> {"system": [system blocks], "model": ..., "ttl": ...}
_caches: dict[str, dict] = {}


def _min_cacheable_tokens(model: str) -> int:
    """Below this many tokens a marked prefix is silently not cached (no error,
    just `cache_creation_input_tokens: 0`). Not monotonic across generations."""
    if model.startswith(("claude-opus-5", "claude-fable", "claude-mythos")):
        return 512
    if model.startswith(("claude-opus-4-7",)):
        return 2048
    if model.startswith(("claude-opus-4-6", "claude-opus-4-5", "claude-haiku-4-5")):
        return 4096
    return 1024  # Opus 4.8, Sonnet 5, Sonnet 4.x, ...


def resolve_cache_name(cache_name: Optional[str]) -> Optional[str]:
    """Identity -- kept so callers written against `gemini.py`'s alias map work."""
    return cache_name


def _always_thinks(model: str) -> bool:
    """Model families on which thinking cannot be turned off."""
    return model.startswith(("claude-fable", "claude-mythos"))


def thinking_param(model: str, thinking: str = DEFAULT_THINKING, effort: Optional[str] = DEFAULT_EFFORT) -> Optional[dict]:
    """The `thinking` argument for a request, or None to omit it.

    `disabled` is what the pipeline wants by default. Fable/Mythos reject it
    (thinking is always on there), so for them the parameter is omitted and a
    warning printed once; and on Opus 5 `disabled` pairs only with effort
    `high` or lower, so an `xhigh`/`max` effort is a configuration error rather
    than something to silently downgrade.
    """
    if thinking == "disabled":
        if _always_thinks(model):
            if model not in _warned_always_thinks:
                _warned_always_thinks.add(model)
                print(f"\033[93m{model} cannot disable thinking; running with adaptive thinking.\033[0m")
            return None
        if effort in ("xhigh", "max"):
            raise ValueError(
                f"CLAUDE_EFFORT={effort} requires thinking on: the API rejects thinking=disabled "
                f"above effort high. Set CLAUDE_THINKING=adaptive or lower the effort.")
        return {"type": "disabled"}
    return {"type": thinking}


_warned_always_thinks: set[str] = set()
# models that turned out to reject `fallbacks="default"`, so it is not sent again
_no_fallbacks: set[str] = set()


def _rejects_fallbacks(e: Exception) -> bool:
    """True for the 400 a model returns when it does not accept the `fallbacks`
    parameter; anything else is not a reason to retry without it."""
    return isinstance(e, anthropic.BadRequestError) and "fallback" in str(e).lower()


def setup_context_cache(
    file_paths: List[str],
    cache_key: str,
    model: str = DEFAULT_MODEL,
    ttl: int = 600,
    system_prompt: Optional[str] = None,
    state_file: Optional[str] = None) -> str:
    """Builds the cached system prefix for `file_paths` and returns its handle.

    `ttl` picks the cache entry's lifetime: Anthropic offers 5 minutes (default,
    1.25x write cost) or 1 hour (2x write cost); anything under an hour maps to
    5 minutes, since back-to-back pipeline calls refresh the timer on every read
    and never let it lapse. `state_file` is accepted for signature parity with
    the Gemini backend and ignored.
    """
    if not client:
        raise RuntimeError("Claude client is not initialized. Please set the ANTHROPIC_API_KEY environment variable.")

    documents = read_reference_files(file_paths)
    instructions = system_prompt or (
        "You are a logical translation assistant. Translate the user's natural language statements "
        "or question into DriftScript, a Lisp-like DSL for Non-Axiomatic Logic. Use the provided "
        "reference documents to inform your translations.")

    blocks = [{"type": "text", "text": instructions}]
    for name, text in documents:
        print(f"  Inlining: {name}")
        blocks.append({"type": "text", "text": document_block_text(name, text)})
    cache_control = {"type": "ephemeral"}
    if ttl >= 3600:
        cache_control["ttl"] = "1h"
    blocks[-1]["cache_control"] = cache_control

    # count_tokens is free; it is the only way to know up front whether the prefix
    # is long enough to cache at all, and the pipeline's cost tracking would
    # otherwise show the miss only as a bill that never went down.
    try:
        count = client.messages.count_tokens(
            model=model, system=blocks, messages=[{"role": "user", "content": "x"}])
        prefix_tokens = count.input_tokens
        minimum = _min_cacheable_tokens(model)
        if prefix_tokens < minimum:
            print(f"\033[93mWarning: context prefix is {prefix_tokens} tokens, below {model}'s "
                  f"{minimum}-token minimum -- it will not be cached.\033[0m")
        else:
            print(f"Context prefix: {prefix_tokens} tokens, cache_control={cache_control}.")
    except Exception as count_err:
        print(f"Could not count context tokens ({count_err}); continuing without the check.")

    _caches[cache_key] = {"system": blocks, "model": model, "ttl": cache_control}
    return cache_key


def _usage_metadata(usage, served_by: Optional[str] = None) -> UsageMetadata:
    """Anthropic's usage -> the dashboard's Gemini-shaped counts.

    `input_tokens` is only the *uncached* remainder, so the whole prompt is the
    sum of the three input fields. Cache writes are billed at a premium the
    dashboard does not model; they are counted as fresh input here (the closest
    of the available buckets) and kept verbatim in `raw`. `output_tokens`
    includes thinking; `output_tokens_details.thinking_tokens` says how much,
    and is split out so the dashboard bills it as `thoughts`, not as answer.
    """
    cache_read = usage.cache_read_input_tokens or 0
    cache_write = usage.cache_creation_input_tokens or 0
    output = usage.output_tokens or 0
    details = getattr(usage, "output_tokens_details", None)
    thinking = (getattr(details, "thinking_tokens", 0) or 0)
    raw = usage.to_dict() if hasattr(usage, "to_dict") else dict(usage)
    raw["served_by"] = served_by
    return UsageMetadata(
        prompt_token_count=(usage.input_tokens or 0) + cache_read + cache_write,
        cached_content_token_count=cache_read,
        candidates_token_count=max(output - thinking, 0),
        thoughts_token_count=thinking,
        raw=raw,
    )


def prompt(
    prompt: str = None,
    response_schema: type[T] = None,
    cached_content_name: str = None,
    model: str = DEFAULT_MODEL,
    effort: Optional[str] = DEFAULT_EFFORT,
    system_prompt: str = None,
    thinking: str = DEFAULT_THINKING,
    fallbacks: bool = DEFAULT_FALLBACKS,
) -> Tuple[T, UsageMetadata]:
    """
    Calls the LLM to translate a paragraph into DriftScript or Narsese.

    With a `cached_content_name`, the system blocks `setup_context_cache` built
    under that handle lead the request, so the call reads (or, the first time,
    writes) the prompt cache. Without one, `system_prompt` (if given) is sent as
    a plain, uncached system prompt -- the same as the Gemini backend's
    zero-context behaviour, so `-c 0` runs are comparable across providers.
    """
    if not client:
        raise RuntimeError("Claude client is not initialized. Please set the ANTHROPIC_API_KEY environment variable.")

    kwargs = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": prompt}],
        "output_format": response_schema,
    }
    thinking_arg = thinking_param(model, thinking, effort)
    if thinking_arg is not None:
        kwargs["thinking"] = thinking_arg
    if effort:
        kwargs["output_config"] = {"effort": effort}
    if cached_content_name:
        entry = _caches.get(cached_content_name)
        if entry is None:
            raise RuntimeError(
                f"Unknown context cache handle {cached_content_name!r}: it was not created by "
                f"setup_context_cache() in this process, so its files and system prompt are unknown.")
        kwargs["system"] = entry["system"]
    elif system_prompt:
        kwargs["system"] = system_prompt

    def generate():
        if fallbacks and model not in _no_fallbacks:
            return client.beta.messages.parse(fallbacks="default", betas=[FALLBACK_BETA], **kwargs)
        return client.messages.parse(**kwargs)

    try:
        try:
            response = generate()
        except Exception as e:
            if not (fallbacks and model not in _no_fallbacks and _rejects_fallbacks(e)):
                raise
            print(f"\033[93m{model} rejects fallbacks=\"default\" ({e}); sending without it for the rest of the run.\033[0m")
            _no_fallbacks.add(model)
            response = generate()

        served_by = getattr(response, "model", None) or model
        if served_by != model:
            print(f"\033[93m{model} declined this request; answered by fallback model {served_by}.\033[0m")

        # A refusal or a response cut off at max_tokens has no parseable output.
        # Raising (rather than returning an empty object) hands the row to
        # translate_with_retry's UNUSABLE GENERATION path, as with Gemini.
        if response.stop_reason == "refusal":
            details = response.stop_details
            raise RuntimeError(
                f"Claude refused (category={details.category if details else None}, "
                f"explanation={details.explanation if details else None})")
        if response.stop_reason == "max_tokens":
            raise RuntimeError(f"Claude output was cut off at max_tokens={MAX_TOKENS}")
        if response.parsed_output is None:
            raise RuntimeError(f"Claude returned no structured output (stop_reason={response.stop_reason})")

        return response.parsed_output, _usage_metadata(response.usage, served_by)

    except Exception as e:
        print(f"Error during Claude generation: {e}")
        raise e
