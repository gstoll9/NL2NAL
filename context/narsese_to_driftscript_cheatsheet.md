# Narsese ↔ DriftScript Cheat Sheet

This is a combined reference for Narsese (NARS's native symbolic input language) and DriftScript (the
Lisp-like DSL that compiles to it), covering every copula and operation across all 9 levels of Non-Axiomatic
Logic (NAL). It supersedes `context/driftscript_cheatsheet.md` (which stops at NAL-7 and mislabels a few
things) and `context/narsese_cheatsheet.md` (which covers NAL 1-9 in outline, but shows LaTeX math notation
instead of real, parseable Narsese from NAL-2 onward, and has no real syntax at all for NAL-6 through NAL-9).

Every example in this document is real, working syntax — verified by actually compiling it (DriftScript via
`DriftNARS-main/bin/driftscript`, or round-tripped through this repo's own `narsese_to_driftscript.py`), not
transcribed by hand from a paper. Source of truth: `papers/DriftScript.pdf` (formal grammar, Tables 3-5, 7,
9) for exact DriftScript syntax, and `DriftNARS-main/docs/narsese_primer.md` for Narsese semantics (tense
rules, truth-value formatting, operation mechanics).

Not carried forward from the old DriftScript cheat sheet: its closing "Few-Shot Examples" section is
Wikipedia-scraping-pipeline prompt scaffolding, not general syntax reference material.

Every construct below is presented as: **Explanation | Narsese syntax | DriftScript syntax | Example**.

---

## Vocabulary at a glance

Six distinct buckets — don't conflate them (in particular: `seq` is a **connector**, not an operation;
operations are a separate, NAL-8-specific mechanism):

| Bucket | Count | What it is | NAL level(s) |
|---|---|---|---|
| Copulas | 6 | Binary relation between two terms; forms a *statement* | 1, 2, 5, 7 |
| Connectors | 14 | Structural/logical compound-term builders (sets, products, images, booleans, sequence) | 3, 4, 5, 8 (`seq` only) |
| Variables | 3 sigils | Quantification inside terms | 6 |
| Operations | `^name` | Agent-executable actions, invoked via `call`, driven by `goal` | 8 |
| Sentence forms | 3 | `believe` / `ask` / `goal` — the punctuation + tense + truth wrapper around a term | (cross-cutting) |
| Meta/engine commands | 5 | Compiler/engine control directives, not logic content | n/a |

---

## Terms

A **term** is the thing that fills a copula's subject/predicate slot, or a connector's argument list. A term
carries no punctuation, tense, or truth value on its own — that's the outer *sentence*'s job (see
[Statements](#statements) below). There are four kinds:

### Atomic term

A bare concept name.

- **Narsese:** unquoted word — `robin`, `SELF`, `light_on`.
- **DriftScript:** double-quoted string — `"robin"`, `"SELF"`, `"light_on"`.
- **Example:** the atom "robin" appears identically in `<robin --> bird>.` and `(believe (inherit "robin" "bird"))`.

`SELF` is a reserved atom meaning "the agent itself" — it shows up constantly in NAL-8 operation examples
(e.g. `<(*, {SELF}, park) --> ^goto>`, "I go to the park").

### Variable term

See [NAL-6](#nal-6-variables) for full treatment.

- **Narsese:** always numbered — `$1`, `#1`, `?1`.
- **DriftScript:** descriptive names allowed — `$x`, `#thing`, `?what` — auto-mapped to numbered Narsese
  variables per top-level form (or you can write numbered forms directly).

### Operation term

See [NAL-8](#nal-8-operations-and-goals-as-events) for full treatment.

- **Narsese:** `^goto` — must start with `^`.
- **DriftScript:** `^goto` — unquoted (operations are never wrapped in quotes).

### Compound term

Built by applying a connector to one or more argument terms.

- **Narsese:** `(*, key, lock)`
- **DriftScript:** `(product "key" "lock")`
- **Example:** "a key and a lock, paired" — `(*, key, lock)` / `(product "key" "lock")`. See NAL-3/4 for the
  full connector list.

### Quoting rule

DriftScript atoms/concept names **must** be double-quoted. Keywords (`inherit`, `and`, ...), operations
(`^op`), and variables (`$1`) must **not** be quoted. Strings support `\"` and `\\` escapes. Narsese has no
quoting at all — every atom is just a bare word.

---

## Statements

A **statement** is a subject + copula + predicate: `<S --> P>` / `(inherit S P)`. A **sentence** is a term
(usually, but not always, a copula statement — see the NAL-5 exception below) wrapped with punctuation, and
optionally tense, a truth value, and a temporal offset (`dt`).

### The three sentence types

| Type | Narsese | DriftScript |
|---|---|---|
| Belief | `<S --> P>.` | `(believe <term>)` |
| Question | `<S --> P>?` | `(ask <term>)` |
| Goal | `<S --> P>! :\|:` (tense **required**) | `(goal <term>)` (compiler always emits present tense) |

### Truth values

Narsese: a trailing `{f c}` — a space before `{`, `f` and `c` space-separated (no comma), default `{1.0
0.9}` when omitted. DriftScript: a trailing `:truth F C` option.

**Example:** `<bird --> animal>. {0.8 0.7}` / `(believe (inherit "bird" "animal") :truth 0.8 0.7)`

### Tense

Narsese: after the punctuation mark, with a leading space — `:|:` (present), `:\:` (past), `:/:` (future).
DriftScript: `:now` / `:past` / `:future` options.

| Sentence type | Allowed tense |
|---|---|
| Belief (`.`) | eternal (none) or `:\|:` only — past/future on a belief is a parse error |
| Goal (`!`) | `:\|:` **required** — an eternal goal is a parse error |
| Question (`?`) | any tense, including none |

**Examples:**
- Belief, present: `light_on. :|:` / `(believe "light_on" :now)`
- Goal (always present): `light_off! :|:` / `(goal "light_off" :now)`
- Question, no tense: `<robin --> animal>?` / `(ask (inherit "robin" "animal"))`
- Question, past: `<food --> visible>? :\:` / `(ask (inherit "food" "visible") :past)`
- Question, future: `<reward --> got>? :/:` / `(ask (inherit "reward" "got") :future)`

### Temporal offset (`dt`)

Narsese: a `dt=N` prefix *before* the whole `<...>` statement. DriftScript: a trailing `:dt N` option.

**Example:** `dt=5 <light_on =/> light_off>. :|:` / `(believe (predict "light_on" "light_off") :now :dt 5)`

### Nested statements

A copula statement used as the subject/predicate of another statement is `<...>`-wrapped at **every**
nesting depth, unconditionally (see [NAL-5](#nal-5-statements-as-terms)). Connector-only compounds used as
the *entire* top-level sentence are the one exception — they don't get extra `<>` wrapping:
`(A && B).` and `(-- A).` are complete, valid sentences on their own.

---

## NAL-1: Inheritance

The foundation: basic subject-predicate reasoning.

| | |
|---|---|
| **`inherit`** | "is a kind of" — a subject is a specialization of a predicate. |
| Narsese | `<S --> P>` |
| DriftScript | `(inherit S P)` |
| Example | `<robin --> bird>.` / `(believe (inherit "robin" "bird"))` |

---

## NAL-2: Similarity, Instance, Property

Expands inheritance with symmetric resemblance and ways to categorize specific instances and properties.

### `similar` — "resembles" (symmetric)

- **Narsese:** `<S <-> P>`
- **DriftScript:** `(similar S P)`
- **Example:** `<cat <-> dog>.` / `(believe (similar "cat" "dog"))`

### `instance` — classical instance relation

- **Narsese:** `<S |-> P>`
- **DriftScript:** `(instance S P)`
- **Example:** `<Tweety |-> bird>.` / `(believe (instance "Tweety" "bird"))`

> `|->` is also used by the DriftNARS engine as a distinct "continuous property" copula for numeric/sensor
> values (e.g. `<temperature |-> hot>`) — it isn't exclusively the classical NAL-2 instance relation.

### Property — "S has property P" (composition, not a separate copula)

- **Narsese:** `<S --> [P]>`
- **DriftScript:** `(inherit S (int-set P))`
- **Example:** `<banana --> [yellow]>.` / `(believe (inherit "banana" (int-set "yellow")))`

### Instance-Property — "instance S has property P" (composition, not a separate copula)

- **Narsese:** `<{S} --> [P]>`
- **DriftScript:** `(inherit (ext-set S) (int-set P))`
- **Example:** `<{Tweety} --> [yellow]>.` / `(believe (inherit (ext-set "Tweety") (int-set "yellow")))`

---

## NAL-3: Set-Theoretic Compound Terms

Terms can be grouped by specific individuals (extensional) or by shared properties (intensional), and
combined via intersection/difference.

| Connector | Narsese | Arity | Explanation | Example |
|---|---|---|---|---|
| **`ext-set`** | `{T1, T2, ...}` | 1+ | Specific individuals, "exactly these things" | `<{SELF} --> agent>.` / `(believe (inherit (ext-set "SELF") "agent"))` |
| **`int-set`** | `[T1, T2, ...]` | 1+ | Shared properties, "having these attributes" | `<x --> [bright]>.` / `(believe (inherit "x" (int-set "bright")))` |
| **`ext-inter`** | `(&, T1, T2)` | 2 | Extensional intersection — instances common to both sets | `<(&, bird, pet) --> creature>.` / `(believe (inherit (ext-inter "bird" "pet") "creature"))` |
| **`int-inter`** | `(\|, T1, T2)` | 2 | Intensional intersection — combined properties of both concepts | `<swan --> (\|, swan, boat)>.` / `(believe (inherit "swan" (int-inter "swan" "boat")))` |
| **`ext-diff`** | `(-, T1, T2)` | 2 | Extensional difference — in T1 but not T2 | `<(-, bird, penguin) --> flyer>.` / `(believe (inherit (ext-diff "bird" "penguin") "flyer"))` |
| **`int-diff`** | `(~, T1, T2)` | 2 | Intensional difference — properties of T1 minus T2's | `<(~, car, engine) --> parts>.` / `(believe (inherit (int-diff "car" "engine") "parts"))` |

---

## NAL-4: Relational Terms

Relations are represented as terms via **products** (ordered tuples); **images** are the inverse operation,
letting you isolate one part of a relation.

### `product` — ordered tuple

- **Narsese:** `(*, T1, T2, ...)` — **N-ary (1+ arguments), not fixed at 2**
- **DriftScript:** `(product T1 T2 ...)`
- **Example:** `<(*, A, B) --> rel>.` / `(believe (inherit (product "A" "B") "rel"))` — or, applied:
  `(inherit (product "key" "lock") "open")` = "a key opens a lock".

### `ext-image1` / `ext-image2` — extensional image

Extracts one component of a relation, given the other.

- **Narsese:** `(/1, R, _)` extracts the first slot; `(/2, R, T2)` extracts the second, given `T2`.
- **DriftScript:** `(ext-image1 R T2)` / `(ext-image2 R T2)`
- **Examples:** "the thing that opens a lock" — `<(/1, open, _) --> key>.` /
  `(believe (inherit (ext-image1 "open" "_") "key"))`; "the thing a key opens" —
  `<(/2, open, key) --> lock>.` / `(believe (inherit (ext-image2 "open" "key") "lock"))`

### `int-image1` / `int-image2` — intensional image

Same idea, operating on the required properties (intension) of the relation instead of instances.

- **Narsese:** `(\1, R, _)` / `(\2, R, T2)`
- **DriftScript:** `(int-image1 R T2)` / `(int-image2 R T2)`
- **Example:** "the properties required to open a lock" — `<(\1, open, _) --> requirement>.` /
  `(believe (inherit (int-image1 "open" "_") "requirement"))`

> `_` is the image's "gap" placeholder — an ordinary atom, not special syntax.

---

## NAL-5: Statements as Terms

"Higher-order" reasoning: a full statement can be used as a term inside another statement. Introduces
implication, equivalence, and traditional logical connectives; implications here are **eternal** (general
rules, no timeline).

| Connector/Copula | Narsese | Arity | Explanation | Example |
|---|---|---|---|---|
| **`imply`** | `<S1 ==> S2>` | 2 | "If S1, then S2" (eternal) | `<rain ==> wet>.` / `(believe (imply "rain" "wet"))` |
| **`equiv`** | `<S1 <=> S2>` | 2 | "S1 if and only if S2" | `<A <=> B>.` / `(believe (equiv "A" "B"))` |
| **`and`** | `(S1 && S2)` | 2 | Conjunction — both hold | `(A && B).` / `(believe (and "A" "B"))` |
| **`or`** | `(S1 \|\| S2)` | 2 | Disjunction — at least one holds | `(A \|\| B).` / `(believe (or "A" "B"))` |
| **`not`** | `(-- S)` | 1 | Negation | `(-- A).` / `(believe (not "A"))` |

### Statements as terms: the unconditional nesting rule

A statement used as another statement's subject/predicate is `<...>`-wrapped at **every** level, with no
exceptions:

**Example:** "For all X: if X is a bird, X is an animal" —
`<<$1 --> bird> ==> <$1 --> animal>>.` / `(believe (imply (inherit $1 "bird") (inherit $1 "animal")))`

(Note both the inner statements *and* the outer implication are each individually wrapped in `<>`.)

---

## NAL-6: Variables

Variable quantification — general rules, unknown entities, and fill-in-the-blank questions.

| Sigil | Narsese | Explanation | Example |
|---|---|---|---|
| **`$`** | `$1`, `$2`, ... | Independent / universal-like — "for all X" | See the bird/animal example above. |
| **`#`** | `#1`, `#2`, ... | Dependent / existential-like — "there exists an X" | `<(*, #1, #2) --> likes>.` / `(believe (inherit (product #1 #2) "likes"))` — "someone likes something" |
| **`?`** | `?1`, `?2`, ... | Query — "what fills this?" | `<?1 --> animal>?` / `(ask (inherit ?1 "animal"))` |

Narsese variables are always numbered; DriftScript lets you write descriptive names (`$x`, `#thing`, `?what`)
which are auto-mapped to numbered Narsese variables per top-level form.

---

## NAL-7: Temporal Reasoning

Time enters the picture: cause-and-effect, timestamped events, and predictive logic.

### `predict` — temporal implication

- **Narsese:** `<S1 =/> S2>`
- **DriftScript:** `(predict S1 S2)`
- **Explanation:** "If S1, then S2" (temporal — S2 follows S1 in time, unlike eternal `imply`)
- **Example:** `<A =/> B>.` / `(believe (predict "A" "B"))`

### Tense markers and `:dt`

Both fully covered in [Statements](#statements) above — see that section for the tense-legality table and
verified examples (`:now`/`:past`/`:future`, and the `dt=5 <light_on =/> light_off>.` example).

> Per the DriftScript paper's own NAL-coverage table, sequential conjunction (`seq`), operation invocation
> (`call`), and the `goal` sentence form are **NAL-8**, not NAL-7 — see the next section.

---

## NAL-8: Operations and Goals as Events

This level covers two *different* things: the `seq` **connector** (structural — sequencing events) and
**operations** (`^name` — the NARS agent-action mechanism, invoked via `call`, driven by `goal`). Don't
confuse the two.

### `seq` — sequential conjunction

- **Narsese:** `(S1 &/ S2 [&/ S3])` — max 3 elements
- **DriftScript:** `(seq S1 S2 [S3])`
- **Explanation:** "S1, then S2" — events in temporal order (unlike `and`, which has no ordering)
- **Example:** `<(a &/ b) =/> c>.` / `(believe (predict (seq "a" "b") "c"))`

### Operations and `call`

An **operation** is a named, agent-executable action (`^goto`, `^grab`, ...). Invoked with arguments via the
`call` shorthand:

- **Narsese:** `<(*, arg1, arg2, ...) --> ^op>`
- **DriftScript:** `(call ^op arg1 arg2 ...)`
- **Example:** "I go to the park" — `<(*, {SELF}, park) --> ^goto>.` /
  `(believe (call ^goto (ext-set "SELF") "park"))`

A bare operation with no arguments is just an ordinary term (only the product+inherit shape gets rewritten
to `call`):

- **Example:** `^press.` / `(believe ^press)`

### `goal` — sentence form

Always present-tense (see the [Statements](#statements) tense table) — `light_off! :|:` /
`(goal "light_off" :now)`.

### Flagship example: goal-driven operation execution

Teach a temporal rule, supply the precondition, then state the goal — the engine decides to execute the
operation on its own:

```
<(see_food &/ ^grab) =/> have_food>.       (believe (predict (seq "see_food" ^grab) "have_food"))
see_food. :|:                              (believe "see_food" :now)
have_food! :|:                             (goal "have_food" :now)
```

> A secondary, more compact Narsese-side goal form (`^goto({SELF} * {target})!`) is documented in
> `DriftNARS-main/CLAUDE.md`'s own quick reference, but was not independently verified against the live
> parser this session — treat the inherit-based `call` form above as the confirmed canonical one.

Operations must be registered before they can fire — `add_operation("^grab")` in Python, or `(def-op ^grab)`
in DriftScript — but that's engine integration, not NAL syntax.

---

## NAL-9: Mental Operations and Meta-Goals

**Neither DriftScript nor DriftNARS implements NAL-9.** There is no real syntax to show in either language.

> "NAL-9: Self-monitoring and introspection (not addressed in this paper)." — `papers/DriftScript.pdf` abstract
>
> "DriftNARS is a C99 Non-Axiomatic Reasoning System (NARS). It implements Non-Axiomatic Logic (NAL) levels
> 1–8..." — `DriftNARS-main/CLAUDE.md`

Conceptually, NAL-9 is meant to introduce introspection and internal state management: mental operators and
internal experience, treating feelings as a form of perception, self-awareness, and the dynamic management
of both knowledge and computational resources. None of this has concrete Narsese or DriftScript syntax in
this implementation.

---

## Closing quick-reference tables

### Copulas

| DriftScript | Narsese | Meaning | NAL level |
|---|---|---|---|
| `inherit` | `-->` | is a kind of | 1 |
| `similar` | `<->` | resembles | 2 |
| `instance` | `\|->` | is an instance of | 2 |
| `imply` | `==>` | if...then (eternal) | 5 |
| `equiv` | `<=>` | if and only if | 5 |
| `predict` | `=/>` | if...then (temporal) | 7 |

### Connectors

| DriftScript | Narsese | Arity | NAL level | Meaning |
|---|---|---|---|---|
| `ext-set` | `{...}` | 1+ | 3 | extensional set |
| `int-set` | `[...]` | 1+ | 3 | intensional set |
| `ext-inter` | `(&, A, B)` | 2 | 3 | extensional intersection |
| `int-inter` | `(\|, A, B)` | 2 | 3 | intensional intersection |
| `ext-diff` | `(-, A, B)` | 2 | 3 | extensional difference |
| `int-diff` | `(~, A, B)` | 2 | 3 | intensional difference |
| `product` | `(*, A, B, ...)` | 1+ (N-ary) | 4 | ordered tuple |
| `ext-image1`/`2` | `(/1, R, _)`/`(/2, R, T)` | 2 | 4 | extensional image |
| `int-image1`/`2` | `(\1, R, _)`/`(\2, R, T)` | 2 | 4 | intensional image |
| `and` | `(A && B)` | 2 | 5 | conjunction |
| `or` | `(A \|\| B)` | 2 | 5 | disjunction |
| `not` | `(-- A)` | 1 | 5 | negation |
| `seq` | `(A &/ B [&/ C])` | 2-3 | 8 | sequential conjunction |

### Variables

| Sigil | Narsese form | NAL role |
|---|---|---|
| `$` | `$1`, `$2`, ... | independent / universal-like |
| `#` | `#1`, `#2`, ... | dependent / existential-like |
| `?` | `?1`, `?2`, ... | query |

### Operation forms (NAL-8)

| Form | Narsese | DriftScript |
|---|---|---|
| Bare operation | `^op` | `^op` |
| Operation with args | `<(*, arg1, arg2) --> ^op>` | `(call ^op arg1 arg2)` |
| Goal (execute) | `<...>! :\|:` | `(goal ...)` |

### Sentence forms and tense

| Type | Narsese | DriftScript | Allowed tense |
|---|---|---|---|
| Belief | `.` | `(believe ...)` | eternal or `:now` only |
| Question | `?` | `(ask ...)` | any |
| Goal | `!` | `(goal ...)` | `:now` required |

Truth value: Narsese ` {f c}` (space before `{`, no comma, default `{1.0 0.9}`); DriftScript `:truth F C`.
Temporal offset: Narsese `dt=N ` prefix before the statement; DriftScript trailing `:dt N`.

---

## Appendix: meta/engine commands

Compiler and engine control directives — not NAL logic content.

| DriftScript | Meaning |
|---|---|
| `(cycles N)` | run N inference cycles |
| `(def-op ^op)` | register an operation |
| `(reset)` | clear all memory |
| `(config key value)` | set a configuration parameter |
| `(concurrent)` | mark the next input as simultaneous |
