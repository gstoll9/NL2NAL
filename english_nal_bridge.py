"""Bridge to the paper authors' own reference implementation.

`english-nal` (https://github.com/aosirisj/english-nal) is the Prolog
implementation of the translation rules from Juárez, Godoy-Calderon & Calvo
(2023), "Non-Axiomatic Logic Modeling of English Texts for Knowledge
Discovery and Commonsense Reasoning" - vendored at ./english-nal/, alongside
its own runtime dependencies (a full Stanford Parser install, a symlink to
this repo's already-vendored Stanford NER, and wordnet-prolog).

Rather than re-implementing their rule set in Python (see
`nal_translation.py` for that now-superseded attempt), this module shells
out to a persistent SWI-Prolog subprocess running `english-nal/translate_server.pl`
and compiles its output judgments into DriftScript. A persistent subprocess
is necessary because loading WordNet's ~810K Prolog facts takes tens of
seconds - reloading it per sentence would make translating even the demo set
impractically slow.

Each judgment comes back as `{"subject": ..., "predicate": ..., "freq": F,
"conf": C}`, where `subject`/`predicate` are each either a plain atom-string
or a JSON array of atom-strings (the ×-relation's argument list). Every
atom-string is itself a small string-composed expression using this
sub-grammar (see `english-nal/traduccion/palabras a terminos.pl`, which
builds these via `atomic_list_concat`, not real nested Prolog terms):

    term       := WORD ('-' DIGITS)?      # WORD, position-suffixed
                | '{' term '}'            # instance (-> DriftScript ext-set)
                | '[' term ']'            # property (-> DriftScript int-set)
                | term '&' term           # intersection (-> int-inter),
                                           # or negation when one side is
                                           # the literal property [not]
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import re
import subprocess
import threading
from dataclasses import dataclass
from typing import List, Optional, Union

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ENGLISH_NAL_DIR = os.path.join(_SCRIPT_DIR, "english-nal")
_SERVER_SCRIPT = "translate_server.pl"

_END_SENTINEL = "###END###"
_ERROR_PREFIX = "###ERROR###"

# Most sentences translate in a few seconds; a minority trigger apparent
# non-termination somewhere in english-nal's own Prolog (observed hanging
# indefinitely at ~0% CPU - a real stall, not just slow WordNet/Java work).
# Across the paper's own 49 worked examples (see nal_nlp_pipeline.py's
# DEFAULT_SENTENCES), 7 hang this way: case 8c ("There are children" -
# expletive with no oblique modifier), 9c/9d (concession/condition adverbial
# clauses), 12a (appositional modifier), 14a/14b (clausal modifier of a
# noun - acl/relcl), and 15d (superlative). All involve more elaborate
# grammatical structure than the rest, suggesting expensive/non-terminating
# backtracking somewhere in their dependency-pattern matching - but this
# hasn't been root-caused, since the point of vendoring english-nal is to
# use the paper authors' own implementation as-is rather than rewrite it.
# Rather than hand-debug someone else's Prolog, we bound each sentence and
# restart the server if it's exceeded, so one bad sentence can't wedge a
# whole batch; a bounded reader thread (see _reader_thread) is required for
# this to work reliably, since select() on the pipe plus a buffered
# readline() can still block past the select() check mid-line.
TRANSLATE_TIMEOUT_SECONDS = 45

@dataclass
class _Server:
    proc: subprocess.Popen
    lines: "queue.Queue[Optional[str]]"


_server_state: Optional[_Server] = None


class TranslationError(RuntimeError):
    """Raised when english-nal fails to translate a sentence."""


def _reader_thread(stream, out_queue: "queue.Queue[Optional[str]]") -> None:
    # Runs in a background thread so the blocking readline() calls (which
    # can wait arbitrarily long mid-line, not just between lines) never sit
    # on the main thread's timeout logic - queue.get(timeout=...) is the
    # only thing that needs to time out reliably.
    for line in iter(stream.readline, ""):
        out_queue.put(line)
    out_queue.put(None)  # EOF sentinel


def _start_server() -> _Server:
    if not os.path.isdir(ENGLISH_NAL_DIR):
        raise RuntimeError(
            f"english-nal is not vendored at {ENGLISH_NAL_DIR}. See CLAUDE.md for setup."
        )
    proc = subprocess.Popen(
        ["swipl", "-q", _SERVER_SCRIPT],
        cwd=ENGLISH_NAL_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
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
    """Forcibly kills a wedged server (it won't respond to a graceful
    stdin-close/terminate since it isn't reading input) so the next call
    starts a fresh one. The old reader thread (blocked in readline() on a
    now-dead process) exits on its own once the pipe closes; it's a daemon
    thread so it can't block process exit either way."""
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
                "(english-nal appears to hang on this sentence; server restarted)"
            )
        if line is None:
            raise TranslationError("english-nal server exited unexpectedly")
        line = line.strip()
        if line == _END_SENTINEL:
            return judgments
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
        # else: a bare number/string/array that happens to be valid JSON
        # (e.g. numeric-modifier debug output) but isn't one of our
        # judgment objects - not diagnostic noise we control the shape of,
        # so skip rather than crash.


# ── Atom-string term parser ──────────────────────────────────────────────
# Turns a term string like '[Italian-5] & food-6' or '{the-barn-5}' into a
# small AST, per the sub-grammar documented in the module docstring.

@dataclass
class Atom:
    word: str  # position suffix already stripped


@dataclass
class Instance:
    inner: "Term"


@dataclass
class Property:
    inner: "Term"


@dataclass
class Intersection:
    left: "Term"
    right: "Term"


Term = Union[Atom, Instance, Property, Intersection]

_POSITION_SUFFIX = re.compile(r"-\d+$")


def _strip_position_suffix(word: str) -> str:
    return _POSITION_SUFFIX.sub("", word)


def _tokenize(s: str) -> List[str]:
    tokens = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c in "{}[]&":
            tokens.append(c)
            i += 1
        elif c.isspace():
            i += 1
        else:
            j = i
            while j < n and s[j] not in "{}[]&" and not s[j].isspace():
                j += 1
            tokens.append(s[i:j])
            i = j
    return tokens


def _parse_term(raw: str) -> Term:
    tokens = _tokenize(raw)
    pos = [0]

    def peek() -> Optional[str]:
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def advance() -> str:
        t = tokens[pos[0]]
        pos[0] += 1
        return t

    def parse_primary() -> Term:
        t = peek()
        if t == "{":
            advance()
            inner = parse_primary()
            if peek() == "}":
                advance()
            return Instance(inner)
        if t == "[":
            advance()
            inner = parse_primary()
            if peek() == "]":
                advance()
            return Property(inner)
        return Atom(_strip_position_suffix(advance()))

    def parse_expr() -> Term:
        left = parse_primary()
        while peek() == "&":
            advance()
            right = parse_primary()
            left = Intersection(left, right)
        return left

    return parse_expr()


# ── DriftScript compilation ──────────────────────────────────────────────
# See nal_translation.py's module docstring for the same NAL-copula ->
# DriftScript mapping this reuses: {S} -> (ext-set S), [P] -> (int-set P),
# T1 ∩ T2 -> (ext-inter T1 T2)/(int-inter T1 T2).

PRE_DEFINED_TERMS = {"where", "when", "but", "purpose", "reason", "how"}


def _bare_word(node: Term) -> Optional[str]:
    return node.word if isinstance(node, Atom) else None


def _is_variable(word: str) -> bool:
    """True for a NAL variable token (`$name` independent, `#name` dependent)
    rather than an ordinary word. nl2narsese's quantifier-variable assignment
    (translation/translate.pl's assign_quantifier_vars/1) is the only producer
    of these; no English word is spelled starting with `$`/`#`, so this can't
    misfire on ordinary vocabulary."""
    return len(word) > 1 and word[0] in "$#"


def _compile_term(node: Term) -> str:
    if isinstance(node, Atom):
        if _is_variable(node.word):
            return node.word  # bare, not quoted -- a variable, not a string constant
        return f'"{node.word}"'
    if isinstance(node, Instance):
        return f'(ext-set "{_bare_word(node.inner) or _compile_term(node.inner)}")'
    if isinstance(node, Property):
        return f'(int-set "{_bare_word(node.inner) or _compile_term(node.inner)}")'
    if isinstance(node, Intersection):
        return f"(int-inter {_compile_term(node.left)} {_compile_term(node.right)})"
    raise TypeError(f"unknown term node: {node!r}")


def _extract_negation(node: Term) -> tuple[Term, bool]:
    """english-nal represents negation as `verb & [not]` (intersecting the
    predicate with the property "not") rather than wrapping the whole
    statement; this recovers DriftScript's actual `(not ...)` connector."""
    if isinstance(node, Intersection):
        if isinstance(node.right, Property) and _bare_word(node.right.inner) == "not":
            return node.left, True
        if isinstance(node.left, Property) and _bare_word(node.left.inner) == "not":
            return node.right, True
    return node, False


class VarCounter:
    """Mirrors nal_translation.VarCounter: fresh per-statement anonymous
    variables for the blank argument slots english-nal leaves empty."""

    def __init__(self):
        self._n = 0

    def fresh(self) -> str:
        self._n += 1
        return f"#_{self._n}"


def _compile_predicate(raw: str) -> tuple[str, bool]:
    node = _parse_term(raw)
    node, negated = _extract_negation(node)
    word = _bare_word(node)
    if word is not None and word in PRE_DEFINED_TERMS:
        term = f'"{word}*"'
    else:
        term = _compile_term(node)
    return term, negated


def _compile_argument(raw: Union[str, dict], varc: VarCounter) -> str:
    """Compiles one subject/object/recipient slot. Usually a term string,
    but for an embedded clause (case 7a/b's oblique modifier, e.g. "They
    will arrive in Boston") it's a nested judgment dict (no truth value of
    its own) that compiles to a bare `(inherit ...)` relation instead of a
    leaf term."""
    if isinstance(raw, dict):
        return _compile_relation(raw["subject"], raw["predicate"])
    if raw.strip() == "":
        return varc.fresh()
    return _compile_term(_parse_term(raw))


def _compile_relation(subject: Union[str, list, dict], predicate: str) -> str:
    """Compiles a subject/predicate pair into a bare DriftScript `(inherit
    ...)` relation (no `believe`/truth wrapper) - shared by both top-level
    judgments and nested embedded-clause arguments."""
    varc = VarCounter()
    predicate_term, negated = _compile_predicate(predicate)

    if isinstance(subject, list):
        parts = [_compile_argument(raw, varc) for raw in subject]
        if len(parts) == 3:
            arg_term = f"(product {parts[0]} (product {parts[1]} {parts[2]}))"
        elif len(parts) == 2:
            arg_term = f"(product {parts[0]} {parts[1]})"
        else:
            arg_term = "(product " + " ".join(parts) + ")"
        relation = f"(inherit {arg_term} {predicate_term})"
    else:
        subj_term = _compile_argument(subject, varc)
        relation = f"(inherit {subj_term} {predicate_term})"

    if negated:
        relation = f"(not {relation})"
    return relation


def judgment_to_driftscript(judgment: dict) -> str:
    """Compiles one english-nal judgment dict into a DriftScript `(believe
    ...)` statement string."""
    relation = _compile_relation(judgment["subject"], judgment["predicate"])
    freq, conf = judgment["freq"], judgment["conf"]
    return f"(believe {relation} :truth {freq} {conf})"


def translate_sentence(text: str) -> List[str]:
    """Translates one English sentence into a list of DriftScript
    `(believe ...)` statement strings, via the vendored english-nal Prolog
    reference implementation."""
    judgments = _translate_raw(text)
    return [judgment_to_driftscript(j) for j in judgments]


def translate_sentence_to_narsese(text: str) -> List[str]:
    """Translates one English sentence all the way to raw Narsese: through
    english-nal (Prolog) to DriftScript (this module's compiler), then
    through the DriftNARS `driftscript` binary, which does the actual
    DriftScript -> Narsese compilation (the same one
    wiki_driftscript_pipeline.validate_driftscript() uses for validation - its
    stdout on success *is* the compiled Narsese)."""
    from wiki_driftscript_pipeline import validate_driftscript

    statements = translate_sentence(text)
    if not statements:
        return []
    valid, output = validate_driftscript(statements)
    if not valid:
        raise TranslationError(f"DriftScript -> Narsese compilation failed: {output}")
    return [line for line in output.strip().splitlines() if line]
