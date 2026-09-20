"""Compiles first-order logic (FOL) formulas into executable Narsese, reproducing
the deterministic FOL -> Narsese compiler of Gabriel & Wang's NARS-Reasoning-v0.1
(papers/NARS-Reasoning-v01.pdf, Section 5 / Table 2). This is the "FOL stage"
the DriftScript and Narsese arms of reasoning_pipeline.py delete: with `-l fol`
the LLM emits FOL, this module compiles it to Narsese, and both engines then
score the result exactly as they score the other two languages.

The mapping is the paper's, checked against the dataset's own gold
`narsese_knowledge`/`narsese_question` columns (which that compiler produced):
`translate_knowledge(row.fol_joined)` and `translate_question(row.conclusion_fol)`
reproduce the repaired gold Narsese on every one of the 1,000 rows.

    p(a)                    <{a} --> p>.
    p(x)   (x bound by ∀)   <$1 --> p>.        ∃-bound -> #1; numbered in binding order
    r(a, b)                 <({a} * {b}) --> r>.
    ¬φ                      (-- φ).
    A → B                   <A ==> B>.
    (A ∧ B) → C             <(A && B) ==> C>.
    (A ∨ B) → C             <A ==> C>. <B ==> C>.          antecedent split
    A → (B ∧ C)             <A ==> B>. <A ==> C>.          consequent split
    A → (B ∨ C)             <A ==> B>. <A ==> C>.          the paper's deliberate strengthening
    (A ⊕ B) → C             <A ==> (-- B)>. <B ==> (-- A)>. <A ==> C>. <B ==> C>.
    A → (B ⊕ C)             <B ==> (-- C)>. <C ==> (-- B)>. <A ==> B>. <A ==> C>.
    A ⊕ B   (top level)     <A ==> (-- B)>. <B ==> (-- A)>.
    A ∨ B   (top level)     <(-- A) ==> B>. <(-- B) ==> A>.
    A ∧ B   (top level)     A. B.
    A ↔ B                   <A <=> B>.
    ∀x φ                    φ with x as $n; a quantifier-free variable is universal too

The last two top-level forms and ↔ are not in Table 2 — they are what the
dataset's compiler visibly does with a bare disjunction/XOR fact (e.g.
train_1, train_300), and the one Narsese copula ↔ maps to directly.

Everything the paper calls its "supported subset" compiles; anything outside
it raises `FOLUnsupportedError` (a parse failure raises `FOLSyntaxError`), so a
statement the compiler cannot honour is a *validation failure* on that row —
the same outcome an unparseable DriftScript or Narsese statement gets — rather
than a silently weakened program. The exclusions are the ones the dataset's
compiler visibly had: the operands of a top-level ∨ or ⊕ must be atomic or
negated-atomic (`A ∨ (B ∧ C)` was never compiled, only its first literal asked —
see `translate_question`), ⊕ nested inside a compound has no Narsese connector,
and a quantifier may not sit inside a compound. A ∨ or ∧ *inside* a compound
(`¬(A ∨ B)`, an ∃ body) uses the `||`/`&&` connector directly, since no
splitting rule applies there.

Input is accepted in the dataset's own Unicode notation (`∀x (p(x) ∧ q(x) → r(x))`)
and in the common ASCII spellings (`forall x`, `&`/`and`, `|`/`or`, `~`/`!`/`not`,
`->`, `<->`, `xor`/`^`). A leading `fact3:` / `rule1:` label, surrounding
quotes or bullets, and a trailing `.` are stripped first, as the paper's
compiler does.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Union


class FOLSyntaxError(ValueError):
    """The string is not a well-formed FOL formula in the accepted notation."""


class FOLUnsupportedError(ValueError):
    """The formula is well-formed but outside the compilable subset."""


# ── AST ──────────────────────────────────────────────────────────────────

@dataclass
class Atom:
    predicate: str
    args: List[str]


@dataclass
class Not:
    operand: "Formula"


@dataclass
class Binary:
    op: str            # "and" | "or" | "xor" | "imply" | "iff"
    left: "Formula"
    right: "Formula"


@dataclass
class Quantified:
    quantifier: str    # "forall" | "exists"
    variables: List[str]
    body: "Formula"


Formula = Union[Atom, Not, Binary, Quantified]


# ── Tokenizer ────────────────────────────────────────────────────────────

_LABEL_RE = re.compile(r"^\s*(?:[-*•]\s*)?(?:fact|rule|premise|conclusion|question)\s*\d*\s*:\s*", re.I)

# Multi-character ASCII operators must precede their single-character prefixes.
_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(?P<op><->|<=>|->|=>|⊃|→|↔|⟷|∧|∨|⊕|¬|&&|\|\||&|\||~|!|\^)"
    r"|(?P<quant>∀|∃)"
    r"|(?P<lparen>\()|(?P<rparen>\))"
    r"|(?P<comma>,)|(?P<dot>\.)"
    r"|(?P<word>[A-Za-z_][A-Za-z0-9_'\-]*)"
    r"|(?P<string>\"[^\"]*\"|'[^']*')"
    r")"
)

_WORD_OPS = {
    "and": "and", "or": "or", "xor": "xor", "not": "not",
    "implies": "imply", "iff": "iff",
    "forall": "forall", "all": "forall", "exists": "exists", "some": "exists",
}
_SYMBOL_OPS = {
    "∧": "and", "&": "and", "&&": "and",
    "∨": "or", "|": "or", "||": "or",
    "⊕": "xor", "^": "xor",
    "¬": "not", "~": "not", "!": "not",
    "→": "imply", "->": "imply", "=>": "imply", "⊃": "imply",
    "↔": "iff", "⟷": "iff", "<->": "iff", "<=>": "iff",
    "∀": "forall", "∃": "exists",
}


def normalize(statement: str) -> str:
    """The paper's pre-translation cleanup: drop a `factN:`/`ruleN:` label,
    list bullets and wrapping quotes, and one trailing full stop."""
    s = statement.strip()
    s = _LABEL_RE.sub("", s)
    s = s.strip().strip("`")
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    if s.endswith("."):
        s = s[:-1].rstrip()
    return s


def tokenize(text: str) -> List[tuple[str, str]]:
    tokens: List[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(text, pos)
        if not m:
            raise FOLSyntaxError(f"unexpected character {text[pos]!r} at position {pos} in {text!r}")
        pos = m.end()
        kind = m.lastgroup
        value = m.group(kind)
        if kind == "op" or kind == "quant":
            tokens.append(("op", _SYMBOL_OPS[value]))
        elif kind == "word" and value.lower() in _WORD_OPS:
            tokens.append(("op", _WORD_OPS[value.lower()]))
        elif kind == "string":
            tokens.append(("word", value[1:-1]))
        else:
            tokens.append((kind, value))
    return tokens


# ── Parser ───────────────────────────────────────────────────────────────
#
# Precedence, loosest first:  iff < imply (right-assoc) < or / xor < and < not.
# `∀x φ` takes everything to its right as φ, so the dataset's parenthesised
# `∀x (p(x) → q(x))` and the paper's bare `∀x p(x) → q(x)` parse the same.

class _Parser:
    def __init__(self, tokens: List[tuple[str, str]], source: str):
        self.tokens = tokens
        self.pos = 0
        self.source = source

    def peek(self, kind: Optional[str] = None, value: Optional[str] = None) -> bool:
        if self.pos >= len(self.tokens):
            return False
        k, v = self.tokens[self.pos]
        return (kind is None or k == kind) and (value is None or v == value)

    def take(self) -> tuple[str, str]:
        if self.pos >= len(self.tokens):
            raise FOLSyntaxError(f"unexpected end of formula in {self.source!r}")
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, kind: str, value: Optional[str] = None) -> str:
        if not self.peek(kind, value):
            found = self.tokens[self.pos][1] if self.pos < len(self.tokens) else "end of formula"
            raise FOLSyntaxError(f"expected {value or kind}, found {found!r} in {self.source!r}")
        return self.take()[1]

    def parse(self) -> Formula:
        f = self.iff()
        if self.pos != len(self.tokens):
            raise FOLSyntaxError(f"trailing tokens after formula: {self.tokens[self.pos][1]!r} in {self.source!r}")
        return f

    def iff(self) -> Formula:
        left = self.imply()
        while self.peek("op", "iff"):
            self.take()
            left = Binary("iff", left, self.imply())
        return left

    def imply(self) -> Formula:
        left = self.disjunction()
        if self.peek("op", "imply"):
            self.take()
            return Binary("imply", left, self.imply())
        return left

    def disjunction(self) -> Formula:
        left = self.conjunction()
        while self.peek("op", "or") or self.peek("op", "xor"):
            op = self.take()[1]
            left = Binary(op, left, self.conjunction())
        return left

    def conjunction(self) -> Formula:
        left = self.unary()
        while self.peek("op", "and"):
            self.take()
            left = Binary("and", left, self.unary())
        return left

    def unary(self) -> Formula:
        if self.peek("op", "not"):
            self.take()
            return Not(self.unary())
        if self.peek("op", "forall") or self.peek("op", "exists"):
            quantifier = self.take()[1]
            variables = [self.expect("word")]
            while self.peek("comma"):
                self.take()
                variables.append(self.expect("word"))
            if self.peek("dot"):        # `all x. p(x)` (nltk style)
                self.take()
            # The body extends as far right as possible: the paper's own Card 1
            # writes `∀x p(x) ∧ q(x) → r(x)` with no parentheses around the body.
            return Quantified(quantifier, variables, self.iff())
        if self.peek("lparen"):
            self.take()
            inner = self.iff()
            self.expect("rparen")
            return inner
        return self.atom()

    def atom(self) -> Formula:
        name = self.expect("word")
        args: List[str] = []
        if self.peek("lparen"):
            self.take()
            if not self.peek("rparen"):
                args.append(self.expect("word"))
                while self.peek("comma"):
                    self.take()
                    args.append(self.expect("word"))
            self.expect("rparen")
        return Atom(name, args)


def parse(statement: str) -> Formula:
    source = normalize(statement)
    if not source:
        raise FOLSyntaxError("empty statement")
    return _Parser(tokenize(source), source).parse()


# ── Compiler ─────────────────────────────────────────────────────────────

# A lowercase single letter (optionally numbered) is a variable even without a
# quantifier: `p(x) → q(x)` is the universally-quantified rule it reads as, not
# a fact about an individual called x. Anything else unbound is a constant.
_IMPLICIT_VAR_RE = re.compile(r"^[a-z][0-9]*$")


class _Compiler:
    def __init__(self) -> None:
        self.scope: Dict[str, str] = {}
        self.next_var = 1

    # -- terms (a formula used as an operand: no punctuation, no splitting) --

    def term_arg(self, name: str) -> str:
        if name in self.scope:
            return self.scope[name]
        if _IMPLICIT_VAR_RE.match(name):
            return self.bind(name, "$")
        return "{" + name + "}"

    def bind(self, name: str, sigil: str) -> str:
        self.scope[name] = f"{sigil}{self.next_var}"
        self.next_var += 1
        return self.scope[name]

    def term(self, f: Formula) -> str:
        if isinstance(f, Atom):
            if not f.args:
                raise FOLUnsupportedError(f"propositional atom {f.predicate!r} has no argument to make a subject of")
            if len(f.args) == 1:
                subject = self.term_arg(f.args[0])
            else:
                # Products are binary in both engines; nest right for higher arity.
                parts = [self.term_arg(a) for a in f.args]
                subject = parts[-1]
                for p in reversed(parts[:-1]):
                    subject = f"({p} * {subject})"
            return f"<{subject} --> {f.predicate}>"
        if isinstance(f, Not):
            return f"(-- {self.term(f.operand)})"
        if isinstance(f, Binary):
            if f.op == "and":
                return f"({self.term(f.left)} && {self.term(f.right)})"
            if f.op == "or":
                return f"({self.term(f.left)} || {self.term(f.right)})"
            if f.op == "imply":
                return f"<{self.term(f.left)} ==> {self.term(f.right)}>"
            if f.op == "iff":
                return f"<{self.term(f.left)} <=> {self.term(f.right)}>"
            raise FOLUnsupportedError("exclusive-or nested inside a compound has no Narsese form")
        if isinstance(f, Quantified):
            raise FOLUnsupportedError("a quantifier nested inside a compound is not supported")
        raise TypeError(f"unknown formula node {f!r}")

    # -- statements (top level: the paper's splitting rules) --

    def statements(self, f: Formula) -> List[str]:
        if isinstance(f, Quantified):
            sigil = "$" if f.quantifier == "forall" else "#"
            for v in f.variables:
                self.bind(v, sigil)
            if f.quantifier == "exists":
                # Splitting an ∃ body would sever the shared dependent variable.
                return [self.term(f.body)]
            return self.statements(f.body)
        if isinstance(f, Binary):
            if f.op == "imply":
                return self.implication(f.left, f.right)
            if f.op == "and":
                return self.statements(f.left) + self.statements(f.right)
            if f.op == "or":
                left, right = self.literal(f.left, "∨"), self.literal(f.right, "∨")
                return [f"<(-- {left}) ==> {right}>", f"<(-- {right}) ==> {left}>"]
            if f.op == "xor":
                return self.exclusivity(f.left, f.right)
        return [self.term(f)]

    def literal(self, f: Formula, op: str) -> str:
        """The paper's ∨/⊕ rules rewrite the operands into implications between
        two *statements*, which its compiler only did for atomic or negated-
        atomic operands: `A ∨ (B ∧ C)` was not compiled but fell back to `A`
        (Section 5.3), on every such row in the dataset."""
        if isinstance(f, Atom) or (isinstance(f, Not) and isinstance(f.operand, Atom)):
            return self.term(f)
        raise FOLUnsupportedError(f"{op} operands must be atomic or negated-atomic formulas")

    def exclusivity(self, a: Formula, b: Formula) -> List[str]:
        left, right = self.literal(a, "⊕"), self.literal(b, "⊕")
        return [f"<{left} ==> (-- {right})>", f"<{right} ==> (-- {left})>"]

    def implication(self, antecedent: Formula, consequent: Formula) -> List[str]:
        # Both sides may split into several rules; XOR on either side also
        # contributes its exclusivity pair, emitted first as the paper does.
        extra: List[str] = []
        antecedents = self.alternatives(antecedent, extra)
        consequents = self.parts(consequent, extra)
        return extra + [f"<{a} ==> {c}>" for a in antecedents for c in consequents]

    def alternatives(self, f: Formula, extra: List[str]) -> List[str]:
        """Antecedent alternatives: a disjunctive (or XOR) antecedent becomes
        one rule per disjunct."""
        if isinstance(f, Binary) and f.op in ("or", "xor"):
            if f.op == "xor":
                extra.extend(self.exclusivity(f.left, f.right))
            return self.alternatives(f.left, extra) + self.alternatives(f.right, extra)
        return [self.term(f)]

    def parts(self, f: Formula, extra: List[str]) -> List[str]:
        """Consequent parts: a conjunctive consequent becomes one rule per
        conjunct, and so does a disjunctive one (the paper's strengthening)."""
        if isinstance(f, Binary) and f.op in ("and", "or", "xor"):
            if f.op == "xor":
                extra.extend(self.exclusivity(f.left, f.right))
            return self.parts(f.left, extra) + self.parts(f.right, extra)
        return [self.term(f)]


def _first_literal(f: Formula) -> Optional[Formula]:
    """First atomic or negated-atomic subformula in reading order."""
    if isinstance(f, Atom):
        return f
    if isinstance(f, Not):
        return f if isinstance(f.operand, Atom) else _first_literal(f.operand)
    if isinstance(f, Binary):
        return _first_literal(f.left) or _first_literal(f.right)
    if isinstance(f, Quantified):
        return _first_literal(f.body)
    return None


def compile_statement(statement: str) -> List[str]:
    """One FOL formula -> its Narsese statements, unpunctuated."""
    try:
        return _Compiler().statements(parse(statement))
    except FOLUnsupportedError as e:
        raise FOLUnsupportedError(f"{e} (in {normalize(statement)!r})") from None


def translate_knowledge(statements: Union[str, List[str]]) -> List[str]:
    """FOL premises (a list, or one newline-separated block as in the dataset's
    `fol_joined`) -> Narsese judgments, each ending in `.`.

    Exact duplicates are dropped, keeping the first: two premises that split
    into the same rule (`∀x (p(x) → (q(x) ∨ r(x)))` and `∀x (p(x) → (s(x) ∨ r(x)))`
    both yield `<p ==> r>`) produce it once, as the dataset's compiler did.
    """
    if isinstance(statements, str):
        statements = statements.splitlines()
    narsese: List[str] = []
    for s in statements:
        if not s.strip():
            continue
        for stmt in compile_statement(s):
            if stmt + "." not in narsese:
                narsese.append(stmt + ".")
    return narsese


def translate_question(statement: str) -> str:
    """FOL conclusion -> one Narsese question ending in `?`.

    A Narsese question is a single statement, so a conclusion that compiles to
    several (a top-level conjunction, or a rule that splits) asks the first
    of them, and one outside the supported subset falls back to its first
    atomic or negated-atomic subformula — the paper's Section 5.3 rule, which
    is how `A ∨ (B ∧ C)` becomes `<A>?` in the gold column.
    """
    formula = parse(statement)
    try:
        statements = _Compiler().statements(formula)
    except FOLUnsupportedError as e:
        literal = _first_literal(formula)
        if literal is None:
            raise FOLUnsupportedError(f"{e} (in {normalize(statement)!r})") from None
        statements = _Compiler().statements(literal)
    return statements[0] + "?"
