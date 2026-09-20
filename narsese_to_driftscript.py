"""Translates raw Narsese (NARS's symbolic input language) into DriftScript, the
Lisp-like DSL implemented by `DriftNARS-main/src/compiler/driftscript.c` that
compiles the *other* direction (DriftScript -> Narsese). This module is the
reverse: Narsese -> DriftScript.

Grammar reference: papers/DriftScript.pdf (Tables 3, 4, 5, 9 and the formal EBNF
in Section 3.2) and DriftNARS-main/docs/narsese_primer.md, cross-checked against
the live `DriftNARS-main/bin/driftscript` binary during design (see
narsese_to_driftscript_pipeline.py's DEFAULT_STATEMENTS comments for the specific
cases that needed live verification rather than trusting either doc source).

Architecture mirrors english_nal_bridge.py's small term parser (tokenize ->
recursive-descent parse -> dataclass AST -> compile), but table-driven: one dict
(_CONNECTOR_TABLE) maps each of the 14 connector keywords to its Narsese symbol,
structural style, and arity, since they share only two shapes (N-ary prefix,
binary/ternary infix) rather than needing one Python class per construct.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple, Union


class NarseseSyntaxError(ValueError):
    """Raised when a Narsese string can't be parsed."""


# ── AST ──────────────────────────────────────────────────────────────────

@dataclass
class Atom:
    name: str  # bare word, e.g. "bird", "SELF", "_" (an image's gap placeholder
               # is an ordinary atom, not special syntax - confirmed by compiling it)


@dataclass
class Variable:
    sigil: str  # "$" independent, "#" dependent, "?" query
    number: int  # Narsese variables are always numbered ($1, #2, ?3); passed through as-is


@dataclass
class Operation:
    name: str  # includes the caret, e.g. "^goto"


@dataclass
class Copula:
    copula: str  # "inherit" | "similar" | "imply" | "predict" | "equiv" | "instance"
    subject: "Term"
    predicate: "Term"


@dataclass
class Connector:
    connector: str  # a key of _CONNECTOR_TABLE
    args: List["Term"]


Term = Union[Atom, Variable, Operation, Copula, Connector]


@dataclass
class Sentence:
    term: Term
    punctuation: str  # "." | "?" | "!"
    tense: Optional[str] = None  # "now" | "past" | "future" | None
    truth: Optional[Tuple[float, float]] = None
    dt: Optional[int] = None


# ── Copula/connector tables (drive both parsing dispatch and compilation) ──

_COPULA_SYMBOL_TO_KEYWORD = {
    "-->": "inherit",
    "<->": "similar",
    "==>": "imply",
    "=/>": "predict",
    "<=>": "equiv",
    "|->": "instance",
}
_KEYWORD_TO_COPULA_SYMBOL = {v: k for k, v in _COPULA_SYMBOL_TO_KEYWORD.items()}

# keyword: (narsese_symbol, style, min_args, max_args)
# style: "unary" (-- A), "ext_set" ({A, B}), "int_set" ([A, B]), "product" ((*, A, B, ...)),
#        "infix" (A &/ B [&/ C]), "prefix" ((SYM, A, B))
_CONNECTOR_TABLE = {
    "not": ("--", "unary", 1, 1),
    "ext-set": ("{}", "ext_set", 1, None),
    "int-set": ("[]", "int_set", 1, None),
    "product": ("*", "product", 1, None),
    "seq": ("&/", "infix", 2, 3),
    "and": ("&&", "infix", 2, 2),
    "or": ("||", "infix", 2, 2),
    "ext-inter": ("&", "prefix", 2, 2),
    "int-inter": ("|", "prefix", 2, 2),
    "ext-diff": ("-", "prefix", 2, 2),
    "int-diff": ("~", "prefix", 2, 2),
    "ext-image1": ("/1", "prefix", 2, 2),
    "ext-image2": ("/2", "prefix", 2, 2),
    "int-image1": ("\\1", "prefix", 2, 2),
    "int-image2": ("\\2", "prefix", 2, 2),
}
_PREFIX_SYMBOL_TO_KEYWORD = {
    sym: kw for kw, (sym, style, _, _) in _CONNECTOR_TABLE.items() if style == "prefix"
}
_PREFIX_SYMBOL_TO_KEYWORD["*"] = "product"  # product uses the same comma-prefix shape
_INFIX_SYMBOL_TO_KEYWORD = {
    sym: kw for kw, (sym, style, _, _) in _CONNECTOR_TABLE.items() if style == "infix"
}


# ── Stage 1: peel dt-prefix / punctuation / tense / truth off the raw string ──

_DT_PREFIX_RE = re.compile(r"^dt=(-?\d+)\s+")
_TRUTH_RE = re.compile(r"\s*\{\s*([-+]?[\d.eE]+)\s+([-+]?[\d.eE]+)\s*\}\s*$")
_TENSE_RE = re.compile(r"\s*(:\|:|:\\:|:/:)\s*$")
_PUNCT_CHARS = {".", "?", "!"}
_TENSE_MARKER_TO_NAME = {":|:": "now", ":\\:": "past", ":/:": "future"}
_TENSE_NAME_TO_MARKER = {v: k for k, v in _TENSE_MARKER_TO_NAME.items()}


@dataclass
class _Peeled:
    dt: Optional[int]
    term_text: str
    punctuation: str
    tense: Optional[str]
    truth: Optional[Tuple[float, float]]


def _peel(raw: str) -> _Peeled:
    s = raw.strip()

    dt = None
    m = _DT_PREFIX_RE.match(s)
    if m:
        dt = int(m.group(1))
        s = s[m.end():]

    truth = None
    m = _TRUTH_RE.search(s)
    if m:
        truth = (float(m.group(1)), float(m.group(2)))
        s = s[:m.start()]

    tense = None
    m = _TENSE_RE.search(s)
    if m:
        tense = _TENSE_MARKER_TO_NAME[m.group(1)]
        s = s[:m.start()]

    s = s.rstrip()
    if not s or s[-1] not in _PUNCT_CHARS:
        raise NarseseSyntaxError(f"missing sentence punctuation (./?/!) in: {raw!r}")

    return _Peeled(dt, s[:-1].strip(), s[-1], tense, truth)


# ── Stage 2: tokenize the remaining term text ───────────────────────────────

@dataclass
class Token:
    kind: str
    text: str
    col: int


_TOKEN_SPEC = [
    ("COPULA", r"-->|<->|==>|=/>|<=>|\|->"),
    ("CONN2", r"&/|&&|\|\||--|/1|/2|\\1|\\2"),
    ("LANGLE", r"<"),
    ("RANGLE", r">"),
    ("LPAREN", r"\("),
    ("RPAREN", r"\)"),
    ("LBRACE", r"\{"),
    ("RBRACE", r"\}"),
    ("LBRACK", r"\["),
    ("RBRACK", r"\]"),
    ("COMMA", r","),
    ("SYM1", r"[*&|~-]"),
    ("VAR", r"[$#?][A-Za-z0-9_]+"),
    ("OP", r"\^[A-Za-z_][A-Za-z0-9_]*"),
    # Trailing "*" allowed: nl2narsese's DriftScript compiler emits predicate
    # atoms like "when*"/"where*"/"reason*" (a literal asterisk baked into the
    # atom name, from english_nal_bridge.py's PRE_DEFINED_TERMS convention) -
    # a leading "*" still can't match here (ATOM requires an alnum/underscore
    # first character), so the standalone product-connector "*" in "(*, A, B)"
    # still falls through to SYM1 as expected.
    ("ATOM", r"[A-Za-z0-9_][A-Za-z0-9_\-]*\*?"),
    ("WS", r"\s+"),
]
_MASTER_RE = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in _TOKEN_SPEC))


def tokenize(term_text: str) -> List[Token]:
    tokens: List[Token] = []
    pos = 0
    n = len(term_text)
    while pos < n:
        m = _MASTER_RE.match(term_text, pos)
        if not m:
            raise NarseseSyntaxError(
                f"unexpected character {term_text[pos]!r} at column {pos} in {term_text!r}"
            )
        kind = m.lastgroup
        if kind != "WS":
            tokens.append(Token(kind, m.group(), pos))
        pos = m.end()
    return tokens


# ── Parser ───────────────────────────────────────────────────────────────

class Parser:
    def __init__(self, tokens: List[Token], source: str):
        self.tokens = tokens
        self.pos = 0
        self.source = source

    def _peek(self, ahead: int = 0) -> Optional[Token]:
        i = self.pos + ahead
        return self.tokens[i] if i < len(self.tokens) else None

    def _advance(self) -> Token:
        tok = self._peek()
        if tok is None:
            raise NarseseSyntaxError(f"unexpected end of term in: {self.source!r}")
        self.pos += 1
        return tok

    def _expect(self, kind: str) -> Token:
        tok = self._peek()
        if tok is None or tok.kind != kind:
            got = f"{tok.kind} {tok.text!r}" if tok else "end of input"
            raise NarseseSyntaxError(f"expected {kind}, got {got} in: {self.source!r}")
        return self._advance()

    def _expect_eof(self) -> None:
        tok = self._peek()
        if tok is not None:
            raise NarseseSyntaxError(f"unexpected trailing token {tok.text!r} in: {self.source!r}")

    def parse_term(self) -> Term:
        tok = self._peek()
        if tok is None:
            raise NarseseSyntaxError(f"unexpected end of term in: {self.source!r}")
        if tok.kind == "LANGLE":
            return self._parse_copula_statement()
        if tok.kind == "LPAREN":
            return self._parse_paren_form()
        if tok.kind == "LBRACE":
            return self._parse_bracket_list("ext-set", "LBRACE", "RBRACE")
        if tok.kind == "LBRACK":
            return self._parse_bracket_list("int-set", "LBRACK", "RBRACK")
        if tok.kind == "VAR":
            return self._parse_variable()
        if tok.kind == "OP":
            self._advance()
            return Operation(tok.text)
        if tok.kind == "ATOM":
            self._advance()
            return Atom(tok.text)
        raise NarseseSyntaxError(f"unexpected token {tok.text!r} ({tok.kind}) at column {tok.col}")

    def _parse_variable(self) -> Variable:
        tok = self._advance()
        sigil, rest = tok.text[0], tok.text[1:]
        if not rest.isdigit():
            raise NarseseSyntaxError(
                f"Narsese variables must be numbered (e.g. {sigil}1), got {tok.text!r}"
            )
        return Variable(sigil, int(rest))

    def _parse_copula_statement(self) -> Copula:
        self._expect("LANGLE")
        subject = self.parse_term()
        cop_tok = self._expect("COPULA")
        predicate = self.parse_term()
        self._expect("RANGLE")
        return Copula(_COPULA_SYMBOL_TO_KEYWORD[cop_tok.text], subject, predicate)

    def _parse_bracket_list(self, connector: str, open_kind: str, close_kind: str) -> Connector:
        self._expect(open_kind)
        args = [self.parse_term()]
        while self._peek() is not None and self._peek().kind == "COMMA":
            self._advance()
            args.append(self.parse_term())
        self._expect(close_kind)
        return Connector(connector, args)

    def _parse_paren_form(self) -> Term:
        self._expect("LPAREN")
        tok = self._peek()
        if tok is None:
            raise NarseseSyntaxError(f"unexpected end of term in: {self.source!r}")

        # (-- A) unary negation
        if tok.kind == "CONN2" and tok.text == "--":
            self._advance()
            arg = self.parse_term()
            self._expect("RPAREN")
            return Connector("not", [arg])

        # (SYM, A, B, ...) prefix-comma forms: product (*), ext-inter (&), int-inter (|),
        # ext-diff (-), int-diff (~), images (/1 /2 \1 \2)
        symbol_text = None
        if tok.kind == "SYM1" and tok.text in _PREFIX_SYMBOL_TO_KEYWORD:
            symbol_text = tok.text
        elif tok.kind == "CONN2" and tok.text in _PREFIX_SYMBOL_TO_KEYWORD:
            symbol_text = tok.text
        if symbol_text is not None and self._peek(1) is not None and self._peek(1).kind == "COMMA":
            self._advance()  # symbol
            self._advance()  # comma
            args = [self.parse_term()]
            while self._peek() is not None and self._peek().kind == "COMMA":
                self._advance()
                args.append(self.parse_term())
            self._expect("RPAREN")
            connector = _PREFIX_SYMBOL_TO_KEYWORD[symbol_text]
            self._validate_arity(connector, args)
            return Connector(connector, args)

        # (A &/ B [&/ C]) / (A && B) / (A || B) infix forms
        first = self.parse_term()
        sep_tok = self._peek()
        if sep_tok is None or sep_tok.kind != "CONN2" or sep_tok.text not in _INFIX_SYMBOL_TO_KEYWORD:
            got = f"{sep_tok.kind} {sep_tok.text!r}" if sep_tok else "end of input"
            raise NarseseSyntaxError(f"expected an infix connector (&/, &&, ||), got {got}")
        connector = _INFIX_SYMBOL_TO_KEYWORD[sep_tok.text]
        self._advance()
        args = [first, self.parse_term()]
        while connector == "seq" and self._peek() is not None and \
                self._peek().kind == "CONN2" and self._peek().text == "&/":
            self._advance()
            args.append(self.parse_term())
        self._expect("RPAREN")
        self._validate_arity(connector, args)
        return Connector(connector, args)

    @staticmethod
    def _validate_arity(connector: str, args: List[Term]) -> None:
        _, _, min_args, max_args = _CONNECTOR_TABLE[connector]
        if len(args) < min_args or (max_args is not None and len(args) > max_args):
            bound = f"{min_args}" if min_args == max_args else f"{min_args}-{max_args or '+'}"
            raise NarseseSyntaxError(f"{connector} expects {bound} args, got {len(args)}")


def parse_sentence(raw: str) -> Sentence:
    peeled = _peel(raw)
    tokens = tokenize(peeled.term_text)
    parser = Parser(tokens, peeled.term_text)
    term = parser.parse_term()
    parser._expect_eof()
    return Sentence(term, peeled.punctuation, peeled.tense, peeled.truth, peeled.dt)


# ── Compiler: AST -> DriftScript ────────────────────────────────────────

def compile_term(term: Term) -> str:
    if isinstance(term, Atom):
        return f'"{term.name}"'
    if isinstance(term, Variable):
        return f"{term.sigil}{term.number}"
    if isinstance(term, Operation):
        return term.name
    if isinstance(term, Copula):
        shorthand = _try_call_shorthand(term)
        if shorthand is not None:
            return shorthand
        return f"({term.copula} {compile_term(term.subject)} {compile_term(term.predicate)})"
    if isinstance(term, Connector):
        args = " ".join(compile_term(a) for a in term.args)
        return f"({term.connector} {args})"
    raise TypeError(f"unknown term node: {term!r}")


def _try_call_shorthand(cop: Copula) -> Optional[str]:
    """`(call ^op a b)` compiles to `<(*, a, b) --> ^op>` (see driftscript.c's
    compile_call). Only safe to emit when the subject is *literally* a product
    connector and the predicate is an operation - a non-product subject (e.g.
    `(inherit "item" ^grab)` -> `<item --> ^grab>.`) already round-trips fine on
    its own, and rewriting it into `call` form would insert a product wrapper
    that was never in the original Narsese."""
    if cop.copula != "inherit" or not isinstance(cop.predicate, Operation):
        return None
    if not (isinstance(cop.subject, Connector) and cop.subject.connector == "product"):
        return None
    args = " ".join(compile_term(a) for a in cop.subject.args)
    return f"(call {cop.predicate.name} {args})"


def compile_sentence(sentence: Sentence) -> str:
    keyword = {".": "believe", "?": "ask", "!": "goal"}[sentence.punctuation]
    parts = [f"({keyword} {compile_term(sentence.term)}"]
    if sentence.tense:
        parts.append(f":{sentence.tense}")
    if sentence.truth is not None:
        f, c = sentence.truth
        parts.append(f":truth {f} {c}")
    if sentence.dt is not None:
        parts.append(f":dt {sentence.dt}")
    return " ".join(parts) + ")"


def translate(narsese: str) -> str:
    """Parses one Narsese sentence and compiles it to a DriftScript form."""
    return compile_sentence(parse_sentence(narsese))


# ── Structural equivalence (for round-trip validation) ──────────────────

def _terms_equivalent(x: Term, y: Term) -> bool:
    if type(x) is not type(y):
        return False
    if isinstance(x, Atom):
        return x.name == y.name
    if isinstance(x, Variable):
        return x.sigil == y.sigil and x.number == y.number
    if isinstance(x, Operation):
        return x.name == y.name
    if isinstance(x, Copula):
        return (
            x.copula == y.copula
            and _terms_equivalent(x.subject, y.subject)
            and _terms_equivalent(x.predicate, y.predicate)
        )
    if isinstance(x, Connector):
        return (
            x.connector == y.connector
            and len(x.args) == len(y.args)
            and all(_terms_equivalent(p, q) for p, q in zip(x.args, y.args))
        )
    return False


def sentences_equivalent(a: Sentence, b: Sentence) -> bool:
    """Structural AST comparison, not a string diff - the compiler doesn't
    always preserve numeric-literal formatting byte-for-byte (e.g. `{1 0.9}`
    may recompile as `{1.0 0.9}`), so round-trip validation compares parsed
    truth values with math.isclose rather than raw text."""
    if a.punctuation != b.punctuation or a.tense != b.tense or a.dt != b.dt:
        return False
    if (a.truth is None) != (b.truth is None):
        return False
    if a.truth is not None and not all(
        math.isclose(x, y, abs_tol=1e-9) for x, y in zip(a.truth, b.truth)
    ):
        return False
    return _terms_equivalent(a.term, b.term)
