"""Repairs the LLM translations that failed validation in existing run files and
re-scores the repaired rows, writing a parallel tree of run files under a new
artifacts directory.

    python repair_translations.py                       # every LLM run under artifacts/nars_reasoning_output
    python repair_translations.py --models gemini-3.5-flash-lite,claude-sonnet-5
    python repair_translations.py --dry-run             # repair + re-validate, no engine runs, nothing written
    python repair_translations.py --out artifacts/some_other_dir

Nothing here calls an LLM: the input is the `*_output` the model already
emitted, recorded in `artifacts/nars_reasoning_output/{model}/[folio/]*.jsonl`
by reasoning_pipeline.py and its predecessors. For every side (context /
question) that failed validation, the statements go through a fixed list of
*syntactic* repair rules for the run's language, are re-validated exactly the
way the pipeline validates them (`validate_output` below is a port of
reasoning_pipeline.validate_output, which can't be imported because that module
parses sys.argv at import time), and -- when both sides of a row are then valid
-- the row is executed in both engines the same way (`execute_row` mirrors
reasoning_pipeline.validate_logic).

The rules only fix *form*, never content: punctuation, bracket balance, the
top-level keyword, an n-ary connective the engines would silently truncate to
binary, a string literal the model split across a line break. A statement whose
meaning is genuinely missing (truncated output, an implication with one
operand, a FOL formula outside the compiler's subset) stays failed. Each rule
that fired is named in the record, so a run's recovery can be read as "these
rows only failed for want of a `.`" rather than as an unexplained bump.

Output layout mirrors the input (`{out}/{model}/[folio/]{same filename}`),
with the `_times.pkl` copied beside each run file, so either dashboard reads the
repaired tree as a drop-in replacement:

    python dashboard/nars_reasoning_dashboard.py --root artifacts/nars_reasoning_repaired

Record schema is the pipeline's, with the original preserved on every repaired
side: `*_output` / `*_translation` / `*_validation_passed` /
`*_validation_error_message` are overwritten only when the repair validates,
and `*_repair` = {rules, passed, output, error, original_output} is added to
every side a repair was attempted on. `reexecuted` marks rows whose engine
results were recomputed. A `repair_summary.json` at the output root totals the
recovery per run and per rule.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import re
import shutil
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Callable, List, Optional, Tuple

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "benchmarks"))

from narsese_repair import bracket_imbalance, correct_narsese  # noqa: E402
from reasoning_eval import (  # noqa: E402
    validate_narsese, driftscript_to_narsese, narsese_to_driftscript, fol_to_narsese,
    ona_eval, driftnars_eval,
)

DEFAULT_ROOT = os.path.join(PROJECT_ROOT, "artifacts", "nars_reasoning_output")
DEFAULT_OUT = os.path.join(PROJECT_ROOT, "artifacts", "nars_reasoning_repaired")

# Same filename contract the dashboards parse (nars_reasoning_dashboard.RUN_FILENAME_RE):
# the language token is the only thing that says how to repair and validate a file.
RUN_FILENAME_RE = re.compile(r"^(\d{8}_\d{6})_(driftscript|narsese|fol)_(\d+)_(\d)_([emhx]{1,2})\.jsonl$")
# Model directories that are not LLM runs: the rule-based pipeline's records carry
# per-sentence errors, not one `*_output` list to repair, and `old/` is an archive.
SKIP_DIRS_RE = re.compile(r"^(nl2narsese|old)")
BENCHMARK_SUBDIRS = ("", "folio")

SIDES = ("context", "question")

# Characters the model sometimes leaks into a statement that no parser wants:
# zero-width space / joiner, BOM, and Markdown code fences or backticks.
_INVISIBLE_RE = re.compile(r"[​‌‍﻿]")
_FENCE_RE = re.compile(r"```[a-zA-Z]*|`")

Rules = List[str]


# ---------------------------------------------------------------------------
# Narsese
# ---------------------------------------------------------------------------

# A term as it appears in an unwrapped conjunct: atom, variable, or a one-level
# set/list -- enough for `$1 --> A && {B} --> C`, the shape the models emit.
_NARS_TERM = r"(?:[$#?]?\w+|\{[\w, ]+\}|\[[\w, ]+\])"
_NARS_COPULA = r"(?:-->|<->|==>|<=>|=/>|=\|>|=\\>)"
# An operand of `&&`/`||` that is a bare copula statement: preceded by `(` or a
# connective, followed by a connective or `)`, and not already `<...>`-wrapped.
_BARE_CONJUNCT_RE = re.compile(
    rf"(?P<pre>\(|&&\s+|\|\|\s+)(?P<stmt>{_NARS_TERM}\s+{_NARS_COPULA}\s+{_NARS_TERM})(?=\s*(?:&&|\|\||\)))"
)
_INNER_QMARK_RE = re.compile(r"\?(?=\s*[>)])")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.?!])\s+(?=[<(])")
_TRAILING_PUNCT_RE = re.compile(r"([.?!])$")
# Text containing no structural bracket (copulas' own brackets allowed).
_NO_BRACKET = r"(?:-->|<->|==>|<=>|=/>|[^<>])*"
# `(-- <B>>)` -> `(-- <B>)>` and `(-- <B)>>` -> `(-- <B>)>`: the negation's
# closing `>` landed on the wrong side of the `)`.
_NEG_CLOSE_INSIDE_RE = re.compile(rf"\(--\s*<({_NO_BRACKET})>>\)")
_NEG_CLOSE_OUTSIDE_RE = re.compile(rf"\(--\s*<({_NO_BRACKET})\)>>")
# `<($1 --> a> && <$1 --> b>)` -> `(<$1 --> a> && <$1 --> b>)`.
_CONJUNCT_OPEN_RE = re.compile(rf"<\((?={_NARS_TERM}\s+{_NARS_COPULA}\s+[^<>()]*?>\s*(?:&&|\|\|))")
# `)lau>` / `>.hai`: letters the model glued on after a bracket.
_GARBAGE_AFTER_PAREN_RE = re.compile(r"\)\s*[A-Za-z_]+(?=[>)])")
_GARBAGE_AFTER_PUNCT_RE = re.compile(r"([>)])\.[A-Za-z_]+$")

_COPULA_MASK = {"-->": "\x01", "==>": "\x02", "<->": "\x03", "<=>": "\x04", "=/>": "\x05",
                "=|>": "\x06", "=\\>": "\x07", "</>": "\x08", "<|>": "\x09"}
_COPULA_MASK_RE = re.compile("|".join(re.escape(c) for c in sorted(_COPULA_MASK, key=len, reverse=True)))
_OPENERS = {"<": ">", "(": ")", "{": "}", "[": "]"}


def _split_punct(s: str) -> Tuple[str, str]:
    m = _TRAILING_PUNCT_RE.search(s)
    return (s[:m.start()], m.group(1)) if m else (s, "")


def _mask_copulas(body: str) -> str:
    """Same-length copy of `body` with each copula replaced by a placeholder
    run, so every remaining `<`/`>` is structural."""
    return _COPULA_MASK_RE.sub(lambda m: _COPULA_MASK[m.group(0)] * len(m.group(0)), body)


def _match_close(masked: str, i: int) -> int:
    """Index of the bracket closing the one opened at `i`, or -1."""
    stack = []
    for j in range(i, len(masked)):
        c = masked[j]
        if c in _OPENERS:
            stack.append(_OPENERS[c])
        elif stack and c == stack[-1]:
            stack.pop()
            if not stack:
                return j
        elif c in _OPENERS.values():
            return -1
    return -1


def _is_wrapped(masked: str, opener: str = "<") -> bool:
    return bool(masked) and masked[0] == opener and _match_close(masked, 0) == len(masked) - 1


def _top_level(masked: str, needles: Tuple[str, ...]) -> bool:
    """Whether any of `needles` occurs at bracket depth 0."""
    depth = 0
    for j, c in enumerate(masked):
        if c in _OPENERS:
            depth += 1
        elif c in _OPENERS.values():
            depth -= 1
        elif depth == 0 and any(masked.startswith(n, j) for n in needles):
            return True
    return False


_COPULA_PLACEHOLDERS = tuple(_COPULA_MASK.values())
_HIGHER_COPULAS = (_COPULA_MASK["==>"], _COPULA_MASK["<=>"], _COPULA_MASK["=/>"])
_CONNECTIVES = ("&&", "||")
_BRACKET_SPACE_RE = re.compile(r"<\s+|\s+>")


def _top_level_positions(masked: str, needles: Tuple[str, ...]) -> List[int]:
    depth, found = 0, []
    for j, c in enumerate(masked):
        if c in _OPENERS:
            depth += 1
        elif c in _OPENERS.values():
            depth -= 1
        elif depth == 0 and any(masked.startswith(n, j) for n in needles):
            if not found or j > found[-1] + 1:   # a copula is 3 placeholder chars
                found.append(j)
    return found


def _span(s: str, i: int, j: int) -> Tuple[int, int]:
    """(start, end) of s[i:j] with surrounding whitespace trimmed."""
    while i < j and s[i].isspace():
        i += 1
    while j > i and s[j - 1].isspace():
        j -= 1
    return i, j


def _rewrite_group(body: str, masked: str, o: int, c: int, rules: Counter) -> Optional[str]:
    """One structural rewrite of the bracket group body[o..c], or None when the
    group is fine. Callers loop until nothing applies. `masked` and `body`
    share indices."""
    i, j = _span(masked, o + 1, c)
    inner_m = masked[i:j]
    if not inner_m:
        return None
    inner_wrapped_angle = _is_wrapped(inner_m, "<")
    inner_wrapped_paren = _is_wrapped(inner_m, "(")
    has_copula = _top_level(inner_m, _COPULA_PLACEHOLDERS)
    has_connective = _top_level(inner_m, _CONNECTIVES)

    if masked[o] == "<":
        # `<<A ==> B>>`: one `<>` layer too many.
        if inner_wrapped_angle:
            rules["unwrap_double"] += 1
            return body[:o] + body[i:j] + body[c + 1:]
        if not has_copula:
            # `<(<A> && <B>)>` / `<<A> && <B>>`: a connective compound is `(...)`.
            if inner_wrapped_paren:
                rules["unwrap_compound"] += 1
                return body[:o] + body[i:j] + body[c + 1:]
            if has_connective:
                rules["unwrap_compound"] += 1
                return body[:o] + "(" + body[o + 1:c] + ")" + body[c + 1:]
        elif has_connective:
            # `<<A> && <B> ==> <C>>`: the conjunction operand needs its parens.
            # Split on the first higher-order copula and wrap each side that
            # carries a top-level connective.
            pos = _top_level_positions(inner_m, _HIGHER_COPULAS)
            if not pos:
                # `<$1 --> a && $1 --> b>`: bare conjuncts inside `<>`. Wrap
                # each operand that carries a copula and make the outer `()`.
                cuts = [0] + [p for p in _top_level_positions(inner_m, _CONNECTIVES)] + [len(inner_m)]
                parts, k = [], 0
                for idx, cut in enumerate(cuts[1:], 1):
                    a, b = _span(inner_m, k, cut)
                    seg = body[i + a:i + b]
                    parts.append(f"<{seg}>" if _top_level(inner_m[a:b], _COPULA_PLACEHOLDERS) else seg)
                    if cut < len(inner_m):
                        parts.append(" " + inner_m[cut:cut + 2] + " ")
                    k = cut + 2
                rules["wrap_conjuncts"] += 1
                return body[:o] + "(" + "".join(parts) + ")" + body[c + 1:]
            else:
                p = i + pos[0]
                left = _span(masked, i, p)
                right = _span(masked, p + 3, j)
                new = body
                for a, b in (right, left):     # right first so left's indices hold
                    if _top_level(masked[a:b], _CONNECTIVES):
                        new = new[:a] + "(" + new[a:b] + ")" + new[b:]
                if new != body:
                    rules["paren_conjunction"] += 1
                    return new
    else:  # "("
        # `(<A>)`: parentheses around a single statement.
        if inner_wrapped_angle:
            rules["unwrap_single_paren"] += 1
            return body[:o] + body[i:j] + body[c + 1:]
    return None


def _wrap_conjuncts(body: str, rules: Counter) -> str:
    """`($1 --> A && $1 --> B)` -> `(<$1 --> A> && <$1 --> B>)`: both engines
    require every copula statement used as a compound operand to be wrapped."""
    wrapped = body
    while True:
        new = _BARE_CONJUNCT_RE.sub(lambda m: f"{m.group('pre')}<{m.group('stmt')}>", wrapped)
        if new == wrapped:
            break
        wrapped = new
    if wrapped != body:
        rules["wrap_conjuncts"] += 1
    return wrapped


def _fix_narsese_structure(body: str, rules: Counter) -> str:
    """Bracket-structure rules, applied to every `<>`/`()` group at any depth
    until none applies, then to the statement as a whole. They need a balanced
    statement, so an unbalanced one is returned unchanged."""
    if bracket_imbalance(body) != 0 or body.count("(") != body.count(")"):
        return body
    new = _BRACKET_SPACE_RE.sub(lambda m: m.group(0).strip(), body)
    if new != body:
        rules["strip_bracket_space"] += 1
        body = new

    for _ in range(50):
        masked = _mask_copulas(body)
        changed = False
        for o, ch in enumerate(masked):
            if ch not in "<(":
                continue
            c = _match_close(masked, o)
            if c < 0:
                return body
            new = _rewrite_group(body, masked, o, c, rules)
            if new is not None:
                body, changed = new, True
                break
        if not changed:
            break

    masked = _mask_copulas(body)
    if not _is_wrapped(masked, "<") and not _is_wrapped(masked, "("):
        if _top_level(masked, _COPULA_PLACEHOLDERS):
            # `{A} --> B` / `<A> ==> <B>` / `(-- <A>) ==> <B>`: never wrapped.
            body = f"<{body}>"
            rules["wrap_statement"] += 1
        elif _top_level(masked, _CONNECTIVES):
            body = f"({body})"
            rules["wrap_statement"] += 1
    return body


def repair_narsese(statements: List[str], side: str) -> Tuple[List[str], Rules]:
    """Applies the Narsese repair rules, returning the new list and the names of
    the rules that changed something. Statement order is preserved; the only
    rules that change the count are `split_joined` (one item holding two
    sentences, of which driftnars keeps only the first) and `drop_junk` (an
    item with no letters at all, e.g. a lone `>`)."""
    rules: Counter = Counter()
    out: List[str] = []

    for raw in statements:
        s = raw.strip()
        cleaned = _FENCE_RE.sub("", _INVISIBLE_RE.sub("", s)).strip()
        if cleaned != s:
            rules["strip_noise"] += 1
            s = cleaned
        parts = _SENTENCE_SPLIT_RE.split(s)
        if len(parts) > 1:
            rules["split_joined"] += 1
        for part in parts:
            part = part.strip()
            if not re.search(r"[A-Za-z]", part):
                rules["drop_junk"] += 1
                continue
            out.append(part)

    fixed: List[str] = []
    for s in out:
        # A list separator the model carried over from JSON: `<A --> B>.,` / `<A --> B>,`
        stripped = s.rstrip(",; ")
        if stripped != s:
            rules["strip_separator"] += 1
            s = stripped

        # `<A ==> (-- <B --> C>)?>.` / `(-- <A --> B>?)`: the question mark went
        # inside the term. Terminal punctuation is restored below.
        if _INNER_QMARK_RE.search(s):
            s = _INNER_QMARK_RE.sub("", s)
            body, _ = _split_punct(s)
            s = body + "?"
            rules["move_question_mark"] += 1

        body, punct = _split_punct(s)

        for pattern, repl, rule in (
            (_GARBAGE_AFTER_PAREN_RE, ")", "strip_garbage"),
            (_GARBAGE_AFTER_PUNCT_RE, r"\1", "strip_garbage"),
            (_NEG_CLOSE_INSIDE_RE, r"(-- <\1>)>", "fix_negation_close"),
            (_NEG_CLOSE_OUTSIDE_RE, r"(-- <\1>)>", "fix_negation_close"),
            (_CONJUNCT_OPEN_RE, "(<", "fix_conjunct_open"),
        ):
            new = pattern.sub(repl, body)
            if new != body:
                rules[rule] += 1
                body = new

        body = _wrap_conjuncts(body, rules)

        # Structural `<`/`>` balance (the copulas' own brackets don't count).
        imbalance = bracket_imbalance(body)
        if 0 < imbalance <= 3:
            body += ">" * imbalance
            rules["balance_angle"] += 1
        elif -3 <= imbalance < 0:
            trimmed = body
            while bracket_imbalance(trimmed) < 0 and trimmed.endswith(">"):
                trimmed = trimmed[:-1]
            if bracket_imbalance(trimmed) == 0:
                body = trimmed
                rules["balance_angle"] += 1

        # `(`/`)` balance, same policy.
        paren = body.count("(") - body.count(")")
        if 0 < paren <= 3:
            body += ")" * paren
            rules["balance_paren"] += 1
        elif -3 <= paren < 0:
            trimmed = body
            while trimmed.count("(") - trimmed.count(")") < 0 and trimmed.endswith(")"):
                trimmed = trimmed[:-1]
            if trimmed.count("(") == trimmed.count(")"):
                body = trimmed
                rules["balance_paren"] += 1

        body = _fix_narsese_structure(body, rules)
        body = _wrap_conjuncts(body, rules)   # `<$1 --> a && $1 --> b>` only becomes `(...)` above

        # Terminal punctuation: the largest single failure family. A statement
        # without `.`/`?` is a parse error in driftnars, not a judgment.
        if not punct:
            punct = "?" if side == "question" else "."
            rules["add_punctuation"] += 1

        s = body + punct
        # The dataset's own three malformation patterns, for anything left.
        corrected = correct_narsese(s)
        if corrected != s:
            rules["dataset_repair"] += 1
            s = corrected
        fixed.append(s)

    # A question side whose every sentence is a judgment asks nothing, and the
    # engines answer nothing; the prompt asked for the question's translation.
    if side == "question" and fixed and not any(s.endswith("?") for s in fixed):
        fixed = [s[:-1] + "?" if s.endswith(".") else s for s in fixed]
        rules["question_punctuation"] += 1

    return fixed, sorted(rules)


# ---------------------------------------------------------------------------
# DriftScript
# ---------------------------------------------------------------------------

TOP_LEVEL_FORMS = {"believe", "ask", "goal", "cycles", "reset", "def-op", "config", "concurrent"}
# Copulas and connectors from DriftNARS-main/src/compiler/driftscript.c.
TERM_FORMS = {
    "inherit", "similar", "imply", "predict", "equiv", "instance",
    "seq", "and", "or", "not", "product", "ext-set", "int-set",
    "ext-inter", "int-inter", "ext-diff", "int-diff",
    "ext-image1", "ext-image2", "int-image1", "int-image2", "call",
}
# Spellings the models reach for that name an existing form.
FORM_ALIASES = {
    "equivalence": "equiv", "equivalent": "equiv", "iff": "equiv",
    "implies": "imply", "implication": "imply", "implies-that": "imply",
    "inheritance": "inherit", "isa": "inherit", "is-a": "inherit",
    "similarity": "similar", "negation": "not", "neg": "not",
    "conjunction": "and", "disjunction": "or",
    "extset": "ext-set", "intset": "int-set", "ext_set": "ext-set", "int_set": "int-set",
}
BINARY_CONNECTIVES = {"and", "or", "seq"}
_SPLIT_STRING_RE = re.compile(r'\n\s*(?=[^"\s()]+")')
# The same split, but across two list items: `(believe (imply (inherit (ext-set `
# followed by `Maliyah") "pursues_own_vision") ...`.
_SPLIT_ITEM_TAIL_RE = re.compile(r'^[^"\s()]+"')
_VARIABLE_RE = re.compile(r"^[$#?]\w+$")
_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")

Node = "str | list"


class DSParseError(ValueError):
    pass


def ds_tokenize(s: str) -> List[str]:
    tokens, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
        elif c in "()":
            tokens.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            if j >= n:
                raise DSParseError("unterminated string literal")
            tokens.append(s[i:j + 1])
            i = j + 1
        else:
            j = i
            while j < n and not s[j].isspace() and s[j] not in '()"':
                j += 1
            tokens.append(s[i:j])
            i = j
    return tokens


def ds_parse(tokens: List[str]) -> List[Node]:
    """Top-level nodes of a token stream; a node is an atom string (quotes
    kept) or a list of nodes."""
    stack: List[list] = [[]]
    for t in tokens:
        if t == "(":
            stack.append([])
        elif t == ")":
            if len(stack) == 1:
                raise DSParseError("unexpected ')'")
            node = stack.pop()
            stack[-1].append(node)
        else:
            stack[-1].append(t)
    if len(stack) != 1:
        raise DSParseError("unclosed '('")
    return stack[0]


def ds_serialize(node: Node) -> str:
    if isinstance(node, str):
        return node
    return "(" + " ".join(ds_serialize(c) for c in node) + ")"


def _levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _ds_fix_tree(node: Node, rules: Counter) -> Node:
    """Recursive term-level repairs: alias names, left-nest n-ary binary
    connectives, expand `xor`, and fold a sibling atom back into an `inherit`
    that lost it to a misplaced `)`."""
    if isinstance(node, str) or not node:
        return node
    head = node[0]
    if isinstance(head, list):
        # `((inherit ...) ...)` has no head form; fix the children and leave the
        # compiler to reject it.
        return [_ds_fix_tree(c, rules) for c in node]
    if head in FORM_ALIASES:
        node = [FORM_ALIASES[head]] + node[1:]
        rules["alias_form"] += 1
        head = node[0]

    children = [_ds_fix_tree(c, rules) for c in node[1:]]

    if head in TERM_FORMS and head not in ("call", "seq"):
        for i, c in enumerate(children):
            if not isinstance(c, str):
                continue
            if c.startswith('"') and _VARIABLE_RE.match(c.strip('"')):
                children[i] = c.strip('"')        # `"$1"` -> `$1`
                rules["unquote_variable"] += 1
            elif not c.startswith('"') and not _VARIABLE_RE.match(c) and not _NUMBER_RE.match(c) and not c.startswith("^"):
                children[i] = f'"{c}"'            # `(inherit Watson Teacher)`
                rules["quote_atom"] += 1

    # `(or (inherit (ext-set "X")) "p")`: the `"p"` belongs to the inherit.
    merged: List[Node] = []
    for c in children:
        if (merged and isinstance(merged[-1], list) and len(merged[-1]) == 2
                and merged[-1][0] in ("inherit", "similar", "instance") and isinstance(c, str)):
            merged[-1] = merged[-1] + [c]
            rules["absorb_sibling"] += 1
        else:
            merged.append(c)
    children = merged

    if head in BINARY_CONNECTIVES and len(children) > 2:
        # Both engines take `&&`/`||` as strictly binary and drop a third operand
        # without an error; nesting is the form the predicate context prescribes.
        acc = [head, children[0], children[1]]
        for extra in children[2:]:
            acc = [head, acc, extra]
        rules["nest_nary"] += 1
        return acc
    if head == "xor" and len(children) == 2:
        a, b = children
        rules["expand_xor"] += 1
        return ["and", ["or", a, b], ["not", ["and", a, b]]]
    return [head] + children


def _ds_fix_top_level(node: Node, side: str, rules: Counter) -> Optional[Node]:
    """Puts a statement under a valid top-level keyword. Returns None for a
    node that is junk rather than a statement (a bare atom at top level)."""
    if isinstance(node, str):
        return None    # `]}``json` after a form, or a lone `CYC`
    # `((imply ...))` -- one paren layer too many.
    while node and len(node) == 1 and isinstance(node[0], list):
        node = node[0]
        rules["unwrap_extra_parens"] += 1
    if not node or isinstance(node[0], list):
        return None
    head = node[0]
    wanted = "ask" if side == "question" else "believe"
    if head.startswith('"') and head.strip('"') in TOP_LEVEL_FORMS:
        node = [head.strip('"')] + node[1:]
        rules["unquote_keyword"] += 1
        head = node[0]
    if head in TERM_FORMS or head in FORM_ALIASES:
        rules["wrap_top_level"] += 1
        return [wanted, node]
    if head not in TOP_LEVEL_FORMS:
        # `asf`, `asc`, `asah`, `beleive`: a misspelling of the keyword the side
        # calls for (or of the other one -- a typo is a typo either way).
        if min(_levenshtein(head.lower(), "ask"), _levenshtein(head.lower(), "believe")) <= 2:
            rules["fix_keyword"] += 1
            return [wanted] + node[1:]
    return node


def _strip_commas(s: str) -> str:
    """Commas outside string literals become spaces: `(ext-set "A"), (and`."""
    out, in_str, i = [], False, 0
    while i < len(s):
        c = s[i]
        if c == '"':
            in_str = not in_str
        elif c == "\\" and in_str:
            out.append(c)
            i += 1
            c = s[i] if i < len(s) else ""
        elif c == "," and not in_str:
            c = " "
        out.append(c)
        i += 1
    return "".join(out)


def repair_driftscript(statements: List[str], side: str) -> Tuple[List[str], Rules]:
    rules: Counter = Counter()

    # An item left unclosed with balanced quotes, followed by one that opens
    # with the tail of a string literal, is one statement the model broke at
    # the literal's missing opening quote.
    items: List[str] = []
    for raw in statements:
        s = raw.strip()
        if items and _SPLIT_ITEM_TAIL_RE.match(s):
            prev = items[-1]
            if prev.count('"') % 2 == 0 and prev.count("(") > prev.count(")"):
                items[-1] = f'{prev} "{s}'
                rules["join_split_items"] += 1
                continue
        items.append(s)

    fixed: List[str] = []
    for s in items:
        cleaned = _FENCE_RE.sub("", _INVISIBLE_RE.sub("", s)).strip()
        if cleaned != s:
            rules["strip_noise"] += 1
            s = cleaned
        if not s or "(" not in s:
            rules["drop_junk"] += 1
            continue

        # `(ext-set \nMaliyah")`: the opening quote was dropped and the literal
        # continued on the next line.
        if s.count('"') % 2 == 1 and _SPLIT_STRING_RE.search(s):
            s = _SPLIT_STRING_RE.sub(' "', s)
            rules["fix_split_string"] += 1
        if "," in s:
            new = _strip_commas(s)
            if new != s:
                rules["strip_commas"] += 1
                s = new

        try:
            tokens = ds_tokenize(s)
        except DSParseError:
            fixed.append(s)   # nothing safe to do with an unterminated string
            continue

        # Paren balance, only for a statement that looks complete: a truncated
        # `(ask (inherit (ext-set ` has content missing, not brackets.
        depth = tokens.count("(") - tokens.count(")")
        if tokens and (tokens[-1] == ")" or tokens[-1].startswith('"')):
            if 0 < depth <= 4:
                tokens += [")"] * depth
                rules["balance_paren"] += 1
            elif -4 <= depth < 0:
                while tokens.count("(") - tokens.count(")") < 0 and tokens[-1] == ")":
                    tokens.pop()
                if tokens.count("(") == tokens.count(")"):
                    rules["balance_paren"] += 1

        try:
            nodes = ds_parse(tokens)
        except DSParseError:
            fixed.append(s)   # still unbalanced beyond the policy above: leave it to fail
            continue

        for node in nodes:
            top = _ds_fix_top_level(node, side, rules)
            if top is None:
                rules["drop_junk"] += 1
                continue
            top = [top[0]] + [_ds_fix_tree(c, rules) for c in top[1:]]
            fixed.append(ds_serialize(top))

    if side == "question" and fixed and not any(s.startswith("(ask") for s in fixed):
        fixed = ["(ask" + s[len("(believe"):] if s.startswith("(believe ") else s for s in fixed]
        rules["question_keyword"] += 1
    return fixed, sorted(rules)


# ---------------------------------------------------------------------------
# FOL
# ---------------------------------------------------------------------------

def repair_fol(statements: List[str], side: str) -> Tuple[List[str], Rules]:
    """FOL failures are mostly semantic (a formula outside fol_to_narsese's
    subset) and stay failed; what is repaired here is the odd `{...}` wrapper,
    a stray trailing `)` and junk items."""
    rules: Counter = Counter()
    fixed: List[str] = []
    for raw in statements:
        s = raw.strip()
        cleaned = _FENCE_RE.sub("", _INVISIBLE_RE.sub("", s)).strip()
        if cleaned != s:
            rules["strip_noise"] += 1
            s = cleaned
        if not re.search(r"[A-Za-z]", s):
            rules["drop_junk"] += 1
            continue
        if s.startswith("{") and s.endswith("}"):
            s = s[1:-1].strip()
            rules["strip_braces"] += 1
        depth = s.count("(") - s.count(")")
        if -3 <= depth < 0:
            trimmed = s
            while trimmed.count("(") - trimmed.count(")") < 0 and trimmed.endswith(")"):
                trimmed = trimmed[:-1]
            if trimmed.count("(") == trimmed.count(")"):
                s = trimmed
                rules["balance_paren"] += 1
        elif 0 < depth <= 3 and s.endswith(")"):
            s += ")" * depth
            rules["balance_paren"] += 1
        fixed.append(s)
    return fixed, sorted(rules)


REPAIRERS: dict[str, Callable[[List[str], str], Tuple[List[str], Rules]]] = {
    "narsese": repair_narsese,
    "driftscript": repair_driftscript,
    "fol": repair_fol,
}


# ---------------------------------------------------------------------------
# Validation and execution (ported from reasoning_pipeline.py)
# ---------------------------------------------------------------------------

def validate_output(logic: List[str], language: str, side: str) -> Tuple[Optional[str], bool, Optional[str]]:
    """reasoning_pipeline.validate_output, verbatim in behaviour: returns
    (translation, is_valid, error_message)."""
    if language == "driftscript":
        try:
            return driftscript_to_narsese(logic), True, None
        except Exception as e:
            return None, False, str(e)
    if language == "fol":
        try:
            narsese = fol_to_narsese(logic, question=(side == "question"))
        except Exception as e:
            return None, False, str(e)
        try:
            if not validate_narsese(narsese.splitlines()):
                return None, False, "driftnars did not ingest the compiled Narsese as written."
        except Exception as e:
            return None, False, str(e)
        return narsese, True, None
    try:
        if not validate_narsese(logic):
            return None, False, "driftnars did not ingest the Narsese as written."
    except Exception as e:
        return None, False, str(e)
    try:
        return narsese_to_driftscript(logic), True, None
    except Exception as e:
        return None, True, str(e)


def execute_row(record: dict, language: str) -> dict:
    """reasoning_pipeline.validate_logic for a row whose both sides validate."""
    ct, qt = record["context_translation"], record["question_translation"]
    if language == "driftscript":
        c_ds, q_ds = record["context_output"], record["question_output"]
        c_ns, q_ns = ct.splitlines(), qt.splitlines()
    elif language == "fol":
        c_ns, q_ns = ct.splitlines(), qt.splitlines()
        c_ds = record["context_driftscript"].splitlines() if record.get("context_driftscript") else None
        q_ds = record["question_driftscript"].splitlines() if record.get("question_driftscript") else None
    else:
        c_ns, q_ns = record["context_output"], record["question_output"]
        c_ds = ct.splitlines() if ct else None
        q_ds = qt.splitlines() if qt else None

    if c_ds is not None and q_ds is not None:
        record["driftnars_freq"], record["driftnars_label"] = driftnars_eval(c_ds, q_ds)
    else:
        record["driftnars_freq"], record["driftnars_label"] = None, None
    record["ona_freq"], record["ona_label"] = ona_eval(c_ns, q_ns)
    return record


def repair_side(record: dict, side: str, language: str, validate: bool = True) -> bool:
    """Repairs one side of a record in place. Returns True when the side went
    from failed to valid."""
    output = record.get(f"{side}_output")
    if record.get(f"{side}_validation_passed") or not output:
        return False
    repaired, rules = REPAIRERS[language](list(output), side)
    if not rules or repaired == list(output):
        return False

    info = {"rules": rules, "output": repaired, "original_output": output,
            "passed": None, "error": None}
    record[f"{side}_repair"] = info
    if not validate:
        return False

    translation, valid, msg = validate_output(repaired, language, side)
    info["passed"] = valid
    info["error"] = msg
    if not valid:
        return False

    record[f"{side}_output"] = repaired
    record[f"{side}_translation"] = translation
    record[f"{side}_validation_passed"] = True
    record[f"{side}_validation_error_message"] = msg   # a narsese->driftscript note, or None
    if language == "fol":
        try:
            record[f"{side}_driftscript"] = narsese_to_driftscript(translation.splitlines())
        except Exception as e:
            record[f"{side}_driftscript"] = None
            record[f"{side}_validation_error_message"] = str(e)
    return True


def process_run(in_path: str, out_path: Optional[str], language: str, execute: bool) -> dict:
    """Repairs every record of one run file. Writes `out_path` (unless None)
    and returns the run's summary."""
    stats = Counter()
    rule_counts: Counter = Counter()
    records = []
    with open(in_path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            stats["rows"] += 1
            before_valid = bool(record.get("context_validation_passed") and record.get("question_validation_passed"))
            stats["rows_valid_before"] += before_valid
            stats["correct_before"] += _correct_either(record)

            changed = False
            for side in SIDES:
                failed_before = not record.get(f"{side}_validation_passed") and bool(record.get(f"{side}_output"))
                stats[f"{side}_failed_before"] += failed_before
                if repair_side(record, side, language, validate=True):
                    changed = True
                    stats[f"{side}_repaired"] += 1
                    for r in record[f"{side}_repair"]["rules"]:
                        rule_counts[r] += 1
                elif f"{side}_repair" in record:
                    stats[f"{side}_repair_failed"] += 1
                    for r in record[f"{side}_repair"]["rules"]:
                        rule_counts[f"{r} (no effect)"] += 1

            now_valid = bool(record.get("context_validation_passed") and record.get("question_validation_passed"))
            record["reexecuted"] = False
            if changed and now_valid:
                stats["rows_recovered"] += 1
                if execute:
                    record = execute_row(record, language)
                    record["reexecuted"] = True
            stats["rows_valid_after"] += now_valid
            stats["correct_after"] += _correct_either(record)
            records.append(record)

    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")
        times = in_path[:-len(".jsonl")] + "_times.pkl"
        if os.path.exists(times):
            shutil.copy2(times, out_path[:-len(".jsonl")] + "_times.pkl")
    return {"file": os.path.relpath(in_path, PROJECT_ROOT), "language": language,
            "stats": dict(stats), "rules": dict(rule_counts)}


def _correct_either(record: dict) -> bool:
    answer = record.get("answer")
    return answer is not None and (record.get("driftnars_label") == answer or record.get("ona_label") == answer)


def find_runs(root: str, models: Optional[set]) -> List[Tuple[str, str, str]]:
    """(in_path, relative path, language) for every LLM run file under root."""
    runs = []
    for model in sorted(os.listdir(root)):
        model_dir = os.path.join(root, model)
        if not os.path.isdir(model_dir) or SKIP_DIRS_RE.match(model):
            continue
        if models and model not in models:
            continue
        for sub in BENCHMARK_SUBDIRS:
            d = os.path.join(model_dir, sub)
            if not os.path.isdir(d):
                continue
            for name in sorted(os.listdir(d)):
                m = RUN_FILENAME_RE.match(name)
                if m:
                    runs.append((os.path.join(d, name), os.path.join(model, sub, name), m.group(2)))
    return runs


def _worker(args):
    in_path, out_path, language, execute = args
    return process_run(in_path, out_path, language, execute)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=DEFAULT_ROOT, help="directory holding the per-model run folders")
    parser.add_argument("--out", default=DEFAULT_OUT, help="where the repaired tree is written")
    parser.add_argument("--models", default=None, help="comma-separated model directories to include (default: all)")
    parser.add_argument("--limit", type=int, default=None, help="only the first N run files (for a quick check)")
    parser.add_argument("--workers", type=int, default=os.cpu_count(), help="parallel run files (default: CPU count)")
    parser.add_argument("--no-execute", action="store_true", help="re-validate repaired rows but skip the engine runs")
    parser.add_argument("--dry-run", action="store_true", help="report only; write nothing (implies --no-execute)")
    args = parser.parse_args()

    models = set(args.models.split(",")) if args.models else None
    runs = find_runs(args.root, models)
    if args.limit:
        runs = runs[:args.limit]
    if not runs:
        sys.exit(f"No run files found under {args.root}")
    execute = not (args.no_execute or args.dry_run)
    print(f"{len(runs)} run files under {os.path.relpath(args.root, PROJECT_ROOT)}"
          + ("" if args.dry_run else f" -> {os.path.relpath(args.out, PROJECT_ROOT)}"))

    jobs = [(in_path, None if args.dry_run else os.path.join(args.out, rel), language, execute)
            for in_path, rel, language in runs]
    start = time.time()
    results = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(_worker, job): job for job in jobs}
        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            s = res["stats"]
            print(f"  {res['file']}: context {s.get('context_repaired', 0)}/{s.get('context_failed_before', 0)}, "
                  f"question {s.get('question_repaired', 0)}/{s.get('question_failed_before', 0)} repaired; "
                  f"rows valid {s.get('rows_valid_before', 0)} -> {s.get('rows_valid_after', 0)}, "
                  f"correct {s.get('correct_before', 0)} -> {s.get('correct_after', 0)}")
    results.sort(key=lambda r: r["file"])

    # Totals per language, then the rule tally.
    print(f"\nDone in {time.time() - start:.0f}s\n")
    print(f"{'language':<12}{'rows':>7}{'ctx failed':>12}{'ctx fixed':>11}{'q failed':>10}{'q fixed':>9}"
          f"{'rows valid':>18}{'correct (either)':>20}")
    totals: dict[str, Counter] = {}
    all_rules: Counter = Counter()
    for res in results:
        totals.setdefault(res["language"], Counter()).update(res["stats"])
        all_rules.update(res["rules"])
    for language in ("driftscript", "narsese", "fol"):
        s = totals.get(language)
        if not s:
            continue
        print(f"{language:<12}{s['rows']:>7}{s['context_failed_before']:>12}{s['context_repaired']:>11}"
              f"{s['question_failed_before']:>10}{s['question_repaired']:>9}"
              f"{s['rows_valid_before']:>8} -> {s['rows_valid_after']:<7}"
              f"{s['correct_before']:>9} -> {s['correct_after']:<7}")
    print("\nrules fired (on sides that then validated; '(no effect)' = fired but the side still fails):")
    for rule, n in all_rules.most_common():
        print(f"  {n:>6}  {rule}")

    if not args.dry_run:
        summary_path = os.path.join(args.out, "repair_summary.json")
        with open(summary_path, "w") as f:
            json.dump({"root": os.path.relpath(args.root, PROJECT_ROOT), "executed": execute,
                       "totals": {k: dict(v) for k, v in totals.items()}, "rules": dict(all_rules),
                       "runs": results}, f, indent=2)
        print(f"\nSummary written to {os.path.relpath(summary_path, PROJECT_ROOT)}")
        print(f"Dashboard: python dashboard/nars_reasoning_dashboard.py --root {os.path.relpath(args.out, PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
