"""Provider-neutral pieces shared by the LLM backends (`gemini.py`, `claude.py`,
`chatgpt.py`).

Each backend exposes the same three-function surface that `reasoning_pipeline.py`
calls -- `setup_context_cache()`, `prompt()`, `is_degenerate()` -- so the pipeline
picks a backend with `provider_for(model)` and never learns which one it holds.
What lives here is everything that does not depend on a specific SDK:

- `is_degenerate`: the prose-drift detector, originally in `gemini.py`.
- `UsageMetadata`: the per-call token record. Its four count fields carry the
  names of Gemini's `GenerateContentResponseUsageMetadata`, because that is what
  `dashboard/nars_timing_dashboard.py` reads out of every `_times.pkl` -- a new
  backend that fills these in renders on the timing page unchanged. It is a
  plain pydantic model defined at module top level so a pickle of it unpickles
  without any provider SDK importable.
- `read_reference_files`: the local-read counterpart of Gemini's Files-API
  upload, for backends whose "context cache" is an inlined prompt prefix.
- `provider_for`: model-id prefix -> backend module.
"""
import importlib
import os
import re
from types import ModuleType
from typing import Any, List, Optional, Tuple

from pydantic import BaseModel

_FENCE_RE = re.compile(r"```")
# chatty filler the model falls into once it stops emitting logic
_FILLER_RE = re.compile(
    r"\b(Note:|Please note|Thank you|Let me know|Good luck|Self-Correction|"
    r"I hope|Ensure this|adjustments|wonderful day)\b", re.I)
# six consecutive plain English words is prose, not a logic term
_PROSE_RE = re.compile(r"(?:\b[A-Za-z]{2,}\b[ ,]+){6,}")


def is_degenerate(statements: List[str]) -> bool:
    """True when the model stopped emitting logic and drifted into prose.

    Under a repetition loop the model finishes a statement, closes the JSON,
    opens a markdown fence and carries on in English — sometimes arguing with
    itself ("wait, I will give the exact answer"). All of that lands inside the
    still-open last string, so the response can still parse as JSON and the row
    then fails validation looking like an ordinary translation error. Flagging
    it keeps the two apart. Rare (~0.7% of rows) but not self-announcing.
    """
    for statement in statements or []:
        if _FENCE_RE.search(statement) or _FILLER_RE.search(statement):
            return True
        match = _PROSE_RE.search(statement)
        if match and len(match.group(0)) > 40:
            return True
    return False


class UsageMetadata(BaseModel):
    """Token counts for one call, in the field names the timing dashboard reads.

    `prompt_token_count` is the *whole* prompt including whatever was served from
    cache (Gemini's convention; the dashboard bills `prompt - cached` at the fresh
    rate). `thoughts_token_count` is reasoning output that is billed as output but
    is not part of the answer -- zero for providers that fold it into
    `candidates_token_count`. `raw` keeps the provider's own usage object as a
    dict for anything the dashboard does not model (cache-write premiums, etc.).
    """
    prompt_token_count: int = 0
    cached_content_token_count: int = 0
    candidates_token_count: int = 0
    thoughts_token_count: int = 0
    raw: Optional[dict[str, Any]] = None


def read_reference_files(file_paths: List[str]) -> List[Tuple[str, str]]:
    """Reads each reference file as text, returning `(basename, contents)` pairs
    in the given order. Raises FileNotFoundError like the Gemini upload loop."""
    documents = []
    for path in file_paths:
        if not os.path.exists(path):
            raise FileNotFoundError(f"Reference file not found ({path}).")
        with open(path, "r", encoding="utf-8") as f:
            documents.append((os.path.basename(path), f.read()))
    return documents


def document_block_text(name: str, text: str) -> str:
    """How an inlined reference file is framed in a prompt prefix, so the model
    can tell one document from the next (and from the instructions)."""
    return f'<document name="{name}">\n{text}\n</document>'


# Model-id prefix -> backend module name. The model id already names the output
# directory a run writes into, so it names the backend too; no separate flag.
_PROVIDER_PREFIXES = (
    ("gemini-", "gemini"),
    ("claude-", "claude"),
    ("gpt-", "chatgpt"),
    ("o1", "chatgpt"),
    ("o3", "chatgpt"),
    ("o4", "chatgpt"),
)


def provider_name_for(model: str) -> str:
    """Backend module name for a model id, or `LLM_PROVIDER` from the environment
    when the id has no recognisable prefix (a custom/aliased deployment)."""
    for prefix, name in _PROVIDER_PREFIXES:
        if model.startswith(prefix):
            return name
    override = os.environ.get("LLM_PROVIDER")
    if override:
        return override
    raise ValueError(
        f"Cannot infer the LLM provider from model id {model!r}: expected a gemini-*, "
        f"claude-*, gpt-* or o-series id, or set LLM_PROVIDER to one of gemini/claude/chatgpt.")


def provider_for(model: str) -> ModuleType:
    """The backend module (`gemini`, `claude` or `chatgpt`) for a model id.
    Imported lazily so a run only needs the one SDK it actually uses."""
    return importlib.import_module(provider_name_for(model))
