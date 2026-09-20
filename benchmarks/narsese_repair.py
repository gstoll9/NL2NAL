"""Repairs a specific, well-characterized class of malformed Narsese found in the
NARS-Reasoning-v0.1 dataset's `narsese`/`narsese_knowledge`/`narsese_question`
columns (LLM-generated, not validated against any real Narsese parser or engine -
see benchmarks/README or the investigation that produced this module).

Every parse failure across both the train and test splits (8,189 statements
total, out of 17,946+ across `narsese_knowledge` and `narsese_question`) reduces
to exactly one of 9 structural "shapes" (words/numbers abstracted away), which
in turn reduce to exactly 3 distinct malformations, all concentrated in
implication statements of the form `<X ==> Y>` combining two sub-statements:

1. Missing outer close: `<<A --> B> ==> <C --> D>.` - the outer `<...>` wrapping
   the whole implication is never closed (only 3 structural `<` vs 2 structural
   `>`). Fix: insert one `>` immediately before the final punctuation.
2. Extra trailing close: `<(-- <A --> B>) ==> <C --> D>>>.` - one `>` too many
   at the very end (4 structural `>` vs 3 structural `<`). Fix: drop one of the
   three trailing `>`.
3. Unwrapped conjunction + extra trailing close:
   `<(A --> B && C --> D) ==> <E --> F>>>.` - the two conjuncts inside the
   leading `(...)` are missing their own `<...>` wrapping (real Narsese, like
   the DriftNARS engine's own parser, requires every copula statement used as a
   compound operand to be `<>`-wrapped), *and* has the same extra trailing `>`
   as pattern 2. Fix: wrap each conjunct in `<...>`, then drop one trailing `>`.

All 8,189 known failures are fixed by this module (100% recovery, verified by
re-parsing every corrected statement with narsese_to_driftscript.parse_sentence).
Statements that don't match any of these 3 shapes are returned unchanged (still
unparseable) rather than guessed at - the fix directions found here are not
generalizable (most malformed statements are missing a `>`, but a meaningful
minority have one *too many*, so there is no safe generic rule).

Both bracket fixes are gated on the statement actually being unbalanced. The
shape tests alone are not enough: `<<A --> B> ==> (-- <C --> D>)>.` starts with
`<<` and does not end with `>>`, yet is perfectly balanced, and pattern 1 used to
add a `>` to it. That never showed while the module was only applied to
statements that had already failed to parse (NARS_Reasoning_v02.py), but
context/create_context.ipynb runs it over every statement.
"""
from __future__ import annotations

import re

_TRAILING_PUNCT_RE = re.compile(r"([.?!])$")
_LEADING_PAREN_RE = re.compile(r"^<\((.*?)\) ==> ")
# Copulas containing angle brackets, removed before counting structural `<`/`>`.
_COPULA_RE = re.compile(r"-->|<->|==>|<=>|=/>|=\|>|=\\>|</>|<\|>")


def bracket_imbalance(body: str) -> int:
    """Structural `<` minus `>` in `body`, ignoring the copulas' own brackets:
    0 for a balanced statement, positive when closes are missing."""
    stripped = _COPULA_RE.sub("", body)
    return stripped.count("<") - stripped.count(">")


def correct_narsese(s: str) -> str:
    """Best-effort repair for the 3 known malformation patterns above. Returns
    the input unchanged if it doesn't match any of them (including if it's
    already well-formed)."""
    s = s.strip()
    m = _TRAILING_PUNCT_RE.search(s)
    if not m:
        return s
    punct = m.group(1)
    body = s[:m.start()]
    imbalance = bracket_imbalance(body)

    # Pattern 1: <<STMT> ==> <STMT>  -- missing outer close (single trailing '>')
    if body.startswith("<<") and not body.endswith(">>") and imbalance == 1:
        return f"{body}>{punct}"

    # Patterns 2/3: <(...) ==> <STMT>>>  -- one extra trailing '>'
    if body.startswith("<(") and body.endswith(">>>") and imbalance == -1:
        body = body[:-1]  # drop the extra trailing '>'
        paren_match = _LEADING_PAREN_RE.match(body)
        if paren_match and "&&" in paren_match.group(1) and "<" not in paren_match.group(1):
            # Pattern 3: wrap each unwrapped "X --> Y" conjunct in <...>
            conjuncts = [c.strip() for c in paren_match.group(1).split("&&")]
            wrapped = " && ".join(f"<{c}>" for c in conjuncts)
            body = body[:paren_match.start(1)] + wrapped + body[paren_match.end(1):]
        return f"{body}{punct}"

    return s
