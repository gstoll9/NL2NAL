"""Bridge to nl2narsese's translated-and-fixed english-nal rewrite.

Drop-in counterpart to `english_nal_bridge.py`, but shells out to
`translation_server.pl` (this package's own English-language, bugfixed
rewrite of `english-nal/translate_server.pl` - see `translation/README.md`
for the file-by-file provenance and the bug fixes applied) instead of the
vendored Spanish original. Most judgments keep the original wire shape
(`{"subject": ..., "predicate": ..., "freq": F, "conf": C}`), so this module
reuses `english_nal_bridge`'s term-parsing/DriftScript-compilation logic
directly rather than duplicating it. One judgment shape is new: advcl/3's
implication fallback (see translation/sentences_to_judgments.pl) produces
`{"antecedent": {...}, "consequent": {...}, "freq": F, "conf": C}` - two
nested subject/predicate relations related by NAL's ==> copula - which
`english_nal_bridge.judgment_to_driftscript` was never built to accept.
`judgment_to_driftscript` here handles that shape and delegates everything
else to the original.
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import List, Optional

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_SCRIPT_DIR)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from english_nal_bridge import (
    TranslationError,
    _compile_relation,
)
from english_nal_bridge import judgment_to_driftscript as _base_judgment_to_driftscript

NL2NARSESE_DIR = _SCRIPT_DIR
_SERVER_SCRIPT = "translation_server.pl"

_END_SENTINEL = "###END###"
_ERROR_PREFIX = "###ERROR###"
_TIME_LIMIT_ERROR_PREFIX = "###ERROR### TIME_LIMIT_EXCEEDED"

# Generous outer bound on top of translation_server.pl's own internal
# judgment_time_limit_seconds(20) budget for create_judgments/1 - this is
# the total wall-clock allowance for preprocessing/1 (external Java
# parser/NER shell-outs) *plus* the time-limited judgment computation, so it
# must exceed 20s by a comfortable margin rather than matching it exactly.
TRANSLATE_TIMEOUT_SECONDS = 60

_STDERR_LOG = os.path.join(_SCRIPT_DIR, "translation_server.stderr.log")


@dataclass
class _Server:
    proc: subprocess.Popen
    lines: "queue.Queue[Optional[str]]"


_server_state: Optional[_Server] = None


def _reader_thread(stream, out_queue: "queue.Queue[Optional[str]]") -> None:
    # Same rationale as english_nal_bridge._reader_thread: runs in a
    # background thread so blocking readline() calls never sit on the main
    # thread's timeout logic - queue.get(timeout=...) is what needs to time
    # out reliably, not select() (which a buffered readline() can still
    # block past mid-line).
    for line in iter(stream.readline, ""):
        out_queue.put(line)
    out_queue.put(None)  # EOF sentinel


def _start_server() -> _Server:
    if not os.path.isdir(NL2NARSESE_DIR):
        raise RuntimeError(f"nl2narsese directory not found at {NL2NARSESE_DIR}")
    for required in (
        "stanford-parser-full-2020-11-17",
        "stanford-ner-4.2.0",
        "wordnet-prolog-master",
    ):
        if not os.path.exists(os.path.join(NL2NARSESE_DIR, required)):
            raise RuntimeError(
                f"{required} symlink is missing under {NL2NARSESE_DIR} - "
                "see translation/README.md for setup."
            )
    stderr_log = open(_STDERR_LOG, "w")
    proc = subprocess.Popen(
        ["swipl", "-q", _SERVER_SCRIPT],
        cwd=NL2NARSESE_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr_log,
        text=True,
        bufsize=1,
    )
    lines: "queue.Queue[Optional[str]]" = queue.Queue()
    threading.Thread(target=_reader_thread, args=(proc.stdout, lines), daemon=True).start()
    atexit.register(_stop_server)
    return _Server(proc, lines)


def _server() -> _Server:
    """Lazily starts (or restarts, if the previous one died) the persistent
    translation server. Startup pays WordNet's one-time ~810K-fact load."""
    global _server_state
    if _server_state is None or _server_state.proc.poll() is not None:
        _server_state = _start_server()
    return _server_state


def _stop_server() -> None:
    global _server_state
    if _server_state is not None and _server_state.proc.poll() is None:
        try:
            _server_state.proc.stdin.close()
        except Exception:
            pass
        _server_state.proc.terminate()
    _server_state = None


def _kill_server_after_timeout() -> None:
    """Forcibly kills a wedged server so the next call starts a fresh one.
    Not expected to trigger often now that translation_server.pl bounds
    create_judgments/1 itself with call_with_time_limit/2, but preprocessing/1
    (the external Java shell-outs) is unbounded, so this remains the outer
    safety net."""
    global _server_state
    if _server_state is not None:
        try:
            _server_state.proc.kill()
            _server_state.proc.wait(timeout=5)
        except Exception:
            pass
    _server_state = None


def _translate_raw(sentence: str) -> List[dict]:
    """Sends one sentence to the persistent server and returns its parsed
    JSON judgments. Non-JSON lines (Prolog/Java diagnostic noise, which
    shares the same stdout stream as the JSON since SWI-Prolog's `format/2`
    defaults to it) are silently skipped."""
    server = _server()
    assert server.proc.stdin is not None
    server.proc.stdin.write(sentence.replace("\n", " ").strip() + "\n")
    server.proc.stdin.flush()

    judgments = []
    while True:
        try:
            line = server.lines.get(timeout=TRANSLATE_TIMEOUT_SECONDS)
        except queue.Empty:
            _kill_server_after_timeout()
            raise TranslationError(
                f"translation timed out after {TRANSLATE_TIMEOUT_SECONDS}s "
                "(server restarted)"
            )
        if line is None:
            raise TranslationError("nl2narsese translation server exited unexpectedly")
        line = line.strip()
        if line == _END_SENTINEL:
            return judgments
        if line.startswith(_TIME_LIMIT_ERROR_PREFIX):
            raise TranslationError(line[len(_ERROR_PREFIX):].strip())
        if line.startswith(_ERROR_PREFIX):
            raise TranslationError(line[len(_ERROR_PREFIX):].strip())
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue  # diagnostic noise line, not JSON
        if isinstance(parsed, dict):
            judgments.append(parsed)


def judgment_to_driftscript(judgment: dict) -> str:
    """Compiles one judgment dict into a DriftScript statement string.

    Handles the implication-shaped judgment translation/sentences_to_judgments.pl's
    advcl/3 can produce (`{"antecedent": {...}, "consequent": {...}, "freq": F,
    "conf": C}` - two nested subject/predicate relations, not the ordinary
    top-level subject/predicate a single inherit relation has) by compiling
    to DriftScript's `(imply ...)` connector, and the disjunction-shaped judgment
    translation/sentences_to_judgments.pl's copular/4 can produce (`{"subject":
    ..., "predicate_a": ..., "predicate_b": ..., "exclusive": bool, "freq": F,
    "conf": C}` - one subject, two predicates - for "X is A or B") by compiling
    to `(or ...)`, or `(and (or ...) (not (and ...)))` for "but not both".
    Everything else is delegated unchanged to english_nal_bridge.judgment_to_driftscript.
    """
    if "antecedent" in judgment and "consequent" in judgment:
        antecedent = _compile_relation(
            judgment["antecedent"]["subject"], judgment["antecedent"]["predicate"]
        )
        consequent = _compile_relation(
            judgment["consequent"]["subject"], judgment["consequent"]["predicate"]
        )
        freq, conf = judgment["freq"], judgment["conf"]
        statement = f"(believe (imply {antecedent} {consequent}) :truth {freq} {conf})"
    elif "predicate_a" in judgment and "predicate_b" in judgment:
        # Built from two full (inherit ...) relations sharing one subject, rather than a
        # term-level union of the two predicates: DriftScript has no such union connector
        # (only ext-inter/int-inter, which mean the opposite -- membership in *both*), and
        # `or` over statements is exactly what the cheatsheet's own worked example ("if
        # anything is a bird, then it is an animal" style disjunction) uses.
        relation_a = _compile_relation(judgment["subject"], judgment["predicate_a"])
        relation_b = _compile_relation(judgment["subject"], judgment["predicate_b"])
        disjunction = f"(or {relation_a} {relation_b})"
        if judgment.get("exclusive"):
            # DriftScript has no xor connector; "A or B, but not both" is the standard
            # Boolean expansion over the two it does have. Confirmed this still supports
            # disjunctive syllogism end-to-end (NOT A, (A xor B) |- B), not just that it
            # compiles -- the extra (not (and ...)) conjunct doesn't block NARS from using
            # the (or ...) half on its own.
            disjunction = f"(and {disjunction} (not (and {relation_a} {relation_b})))"
        freq, conf = judgment["freq"], judgment["conf"]
        statement = f"(believe {disjunction} :truth {freq} {conf})"
    else:
        statement = _base_judgment_to_driftscript(judgment)
    if judgment.get("question"):
        return _as_query(statement)
    return statement


_BELIEF_RE = re.compile(r"^\(believe\s+(?P<term>.+?)\s*:truth\s+[\d.]+\s+[\d.]+\)$", re.S)


def _as_query(statement: str) -> str:
    """Turns a compiled belief into DriftScript's query form.

    The judgment builders only ever produce `(believe ...)`; an interrogative
    sentence differs from its declarative twin in speech act, not in term, so
    the query is that same statement re-wrapped rather than compiled a second
    way. `(ask ...)` is what the driftscript compiler turns into Narsese's
    trailing `?`, which is what makes an engine answer rather than be told.

    A statement that somehow isn't belief-shaped is returned unchanged: losing
    the interrogative marking degrades the row to the old behaviour rather than
    failing the whole translation.
    """
    match = _BELIEF_RE.match(statement.strip())
    if not match:
        return statement
    return f"(ask {match.group('term')})"


def translate_sentence(text: str) -> List[str]:
    """Translates one English sentence into a list of DriftScript
    `(believe ...)` statement strings, via nl2narsese's translated-and-fixed
    rewrite of english-nal."""
    judgments = _translate_raw(text)
    return [judgment_to_driftscript(j) for j in judgments]


def nl_to_narsese(text: str) -> List[str]:
    """Translates one English sentence all the way to raw Narsese: through
    nl2narsese's Prolog rewrite to DriftScript (english_nal_bridge's
    compiler, reused as-is), then through the DriftNARS `driftscript`
    binary."""
    from wiki_driftscript_pipeline import validate_driftscript

    statements = translate_sentence(text)
    if not statements:
        return []
    valid, output = validate_driftscript(statements)
    if not valid:
        raise TranslationError(f"DriftScript -> Narsese compilation failed: {output}")
    return [line for line in output.strip().splitlines() if line]

def nl_to_narsese_ds(text: str) -> Tuple[List[str], List[str]]:
    """Translates one English sentence all the way to raw Narsese: through
    nl2narsese's Prolog rewrite to DriftScript (english_nal_bridge's
    compiler, reused as-is), then through the DriftNARS `driftscript`
    binary."""
    from wiki_driftscript_pipeline import validate_driftscript

    statements = translate_sentence(text)
    if not statements:
        return [], []
    valid, output = validate_driftscript(statements)
    if not valid:
        raise TranslationError(f"DriftScript -> Narsese compilation failed: {output}")
    return [line for line in output.strip().splitlines() if line], statements