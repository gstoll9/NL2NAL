# translation/ — English rewrite of english-nal/traduccion/

This directory is a fully independent, English-language rewrite of `english-nal/traduccion/` (the Prolog
implementation of Juárez, Godoy-Calderon & Calvo (2023), vendored at `../../english-nal/`). It does not
`:- consult`/`:- include` anything from `english-nal/`; it only shares the large third-party linguistic
resources (Stanford Parser, Stanford NER, wordnet-prolog) via symlinks one level up (see `../to_driftscript.pl`'s
sibling `../translation_server.pl` for how those get loaded).

## File provenance (Spanish original → English rewrite)

| Original (`english-nal/traduccion/`) | Rewrite (`translation/`) |
|---|---|
| `base.pl` | `base.pl` |
| `categorias dependencias.pl` | `dependency_categories.pl` |
| `ner.pl` | `ner.pl` |
| `palabras a terminos.pl` | `words_to_terms.pl` |
| `oraciones a juicios.pl` | `sentences_to_judgments.pl` |
| `intensiones.pl` | `intensions.pl` |
| `traduccion.pl` | `translate.pl` |
| `arbol.pl` | `tree.pl` |
| `lemas.py` | `lemmas.py` |

Every predicate name, variable name, and comment was translated to English; see each file for the
translated identifiers (e.g. `juicio/2` → `judgment/2`, `encontrar_dep_sin_corte/4` → `find_dep_no_cut/4`,
`es_categoria/3` → `is_category/3`). `:- include(...)` directives were updated to point at the new
filenames, and internal `traduccion/...` scratch paths (parser output, NER output, lemma facts) were
renamed to `translation/...` to match.

## Bug fixes applied on top of the translation

Fixing the 7 hanging `DEFAULT_SENTENCES` cases (8c, 9c, 9d, 12a, 14a, 14b, 15d — see
`../run_regression.py`/`../baseline_results.json`) took three real fixes and one attempted fix that turned
out to be wrong and was reverted; all four are recorded here so a future re-vendor of `english-nal` can be
diffed against this history. The Spanish original at `english-nal/` is left untouched throughout — every
fix below exists only in this rewrite.

### Bug 1 (found, "fixed", then reverted) — `dependency_categories.pl`'s `find_dep/4`

`find_dep/4`'s "not found" fallback branch queries the dependency-triplet fact with the head argument
already bound to a `"Word-Pos"` atom (e.g. `'teaches-5'`), but the fact's corresponding argument is always a
bare word (e.g. `'teaches'`) — this can never unify, so the fallback's `findall` always returns `[]`, and
the branch trivially "succeeds" while leaving the caller's output argument **unbound**, rather than making
the predicate fail. In isolation this reads like an obvious bug, and an earlier version of this rewrite
"fixed" it by dropping the dead branch and committing to failure via cut.

That fix was reverted after the full 49-case regression showed it broke 25 of the 42 previously-passing
`DEFAULT_SENTENCES` (all the way to an empty judgment list, not just a different one), for zero net gain on
the 7 target cases. Root cause: the "bug" is load-bearing. `words_to_terms.pl`'s `word_to_term/4` has an
*unconditional* final fallback clause (`Term = ' '`, no `ground/1` guard) that turns any unbound argument
into the same blank-slot placeholder used for genuinely-absent slots elsewhere. Every call site that treats
a dependency as optional (an absent indirect object, an absent oblique modifier, etc.) relies on exactly
this succeed-with-unbound-then-blank-out chain. Making `find_dep/4` fail outright on no match is "more
correct" as an isolated predicate, but it turns "this sentence has no indirect object" (extremely common)
into "fail the entire judgment" instead of "leave that slot blank" (the original's actual, if accidental,
behavior). `find_dep/4` here is kept faithful to the original's behavior, dead branch and all.

### Bug 2 (fixed) — `sentences_to_judgments.pl`'s four `*comp_judgment_*` predicates (was `oraciones a juicios.pl`, lines 127, 151, 174, 197)

Inside `ccomp_judgment_noncopular/4`, `ccomp_judgment_copular/4`, `xcomp_judgment_noncopular/4`, and
`xcomp_judgment_copular/4`, each predicate's disjunction of ways to compute the embedded clause's judgment
(`ObjT`) includes a cut-guarded early-exit call to `obl_loc_temp/4`. In the original, all four sites called
`obl_loc_temp/4` on the wrong node (the outer clause's `Accion`/`Predicado` instead of the embedded `Sub`)
and bound the result to the wrong variable (`SujT`, an unrelated variable not otherwise bound until later in
the clause, instead of `ObjT`) — disabling the intended fast-path and forcing every embedded clause through
the full uncut fallback chain, amplifying the mutual-recursion cycle between the copular and
clausal-subject-finding predicates (`find_csubj`/`find_csubjp` and friends, `dependency_categories.pl:87-103`,
which has no recursion-depth or visited-node guard). All four sites here call `obl_loc_temp(Dict, Deps,
Sub, ObjT)`, matching the sibling disjuncts immediately above each site. This fix alone resolved 5 of the 7
hanging cases (8c, 12a, 14a, 14b, 15d).

### Bug 3 (fixed) — `to_driftscript.pl`'s `arg_to_json/2` recursing forever on an unbound argument

Once Bug 2 stopped masking things behind an infinite hang, two of the resolved cases (8c, 15d) still
crashed with a ~9.5M-frame stack overflow instead of producing output. Root cause: `expletive/4`'s
no-oblique-modifier fallback clause and `superlative_obl/3` both leave part of their `inheritance(...)`
result an unbound Prolog variable by design (the latter literally writes `inheritance(_, PredicateT)`,
anonymous first argument, in the original Spanish source too). `arg_to_json/2`'s
`arg_to_json(inheritance(S, P), Json)` clause unifies *any* unbound argument against that pattern,
binding fresh unbound `S`/`P` — which then do the same thing to their own fresh unbound arguments,
forever. `arg_to_json/2` (and `element_to_json/2`) now special-case `var/1` up front, rendering an unbound
argument as the same blank-slot placeholder `word_to_term/4` already uses.

### Bug 4 (fixed) — `sentences_to_judgments.pl`'s `additional_judgments/3` producing unwrapped judgments

`appos/3`, `superlative_obl/3`, and `acl/3` each produce a bare `inheritance(...)` term with no truth value
or `judgment/2` wrapper, unlike every other judgment builder in the file. Case 12a ("Sam, my brother,
arrived") is exactly the appositive-modifier pattern that hits `appos/3`, and once Bug 2 stopped masking it
behind a hang, the resulting bare `inheritance(...)` term failed `to_driftscript.pl`'s
`judgment_to_json/2` outright (it only matches `judgment(inheritance(S,P), [F,C])`) — which, since it runs
inside a `forall/2` inside a committed `->` branch in `../translation_server.pl`'s `serve/0`, silently
failed the *entire* server directive with no `###ERROR###` line at all. `additional_judgments/3` now wraps
every collected term with the same default truth value (`[1, 0.9]`) every other judgment builder uses.

### A fifth, non-bug gap — `implication(...)`-shaped judgments

After the above four fixes, `advcl/3`'s final fallback clause (`J = implication(ObjT, SubjT)`) turned out
to be exactly what resolves 9c and 9d — not a hang at all once Bug 2 was fixed (`create_judgments/1`
returns in well under a second for both), but a judgment shape `to_driftscript.pl`'s wire format was never
designed to carry: a genuine NAL implication (`==>`) between two embedded clauses, not a single
subject/predicate inheritance relation. This isn't a bug — some adverbial clauses (concession, condition)
really do translate to an implication between two clauses rather than one inheritance judgment — so rather
than "fixing" `advcl/3`, `judgment_to_json/2` gained a second clause for
`judgment(implication(Antecedent, Consequent), [F, C])`, encoding it as
`{"antecedent": {...}, "consequent": {...}, "freq": F, "conf": C}` (each nested object shaped like
`relation_to_json/2`'s existing embedded-clause encoding). `../bridge.py`'s `judgment_to_driftscript`
recognizes this shape and compiles it to DriftScript's `(imply ...)` connector instead of `(inherit ...)`,
delegating every other judgment shape to the unmodified `english_nal_bridge.judgment_to_driftscript`.

### Negation (fixed) — `words_to_terms.pl`'s `phrase/4`

Neither the paper nor the Spanish original handles sentential negation anywhere: `grep -n "neg" translation/*.pl`
matched nothing before this fix. The parser attaches it as an ordinary `advmod`
(`advmod(academic-6, not-3)` for "Watson is not a traditional academic"), and the modifier chains in
`words_to_terms.pl` lost it three different ways depending on the core's category:

| Core | Path | Before | Cause |
|---|---|---|---|
| noun | `np_mod/4` | `<{Watson} --> (\|, [traditional], {a-academic})>` | the `amod` disjunct matches and cuts before the `advmod` one is reached — negation dropped silently, asserting the opposite of the sentence |
| adjective | `ap_mod/4` | `<{Mary} --> [not]>` | builds `[not-3 happy-4]`, and `_parse_term`'s `[` branch reads a single primary, so **the adjective is discarded** and "not" becomes the predicate |
| verb | `vp_mod/4` | `(-- <... --> run>)` | already correct |

The verb path was already right: it encodes the advmod as `run & [not]`, which
`english_nal_bridge._extract_negation/1` recognizes and lifts into a real NAL negation. So rather than
teaching each modifier chain about negation, `phrase/4` gained a leading clause that detects a negating
advmod, removes that one triplet from the dependency list, rebuilds the term through the *unchanged*
chains, and re-attaches the negation as `& [not-N]`.

Removing the triplet is what makes this safe: the chains never see the negation, so a negated phrase takes
exactly the path its positive counterpart takes, and the recursive `phrase/4` call terminates because the
list it recurses on is strictly shorter. The marker is appended at the **end** because `_parse_term/1`
builds intersections left-associatively — `A & B & [not]` parses as `(A & B) & [not]`, which puts the
negation at the top-level right where `_extract_negation/1` looks for it.

Two deliberate limits:

- The marker is normalized to `[not-N]` whatever word triggered it (`not`, `n't`, `never`), because
  `_extract_negation/1` matches the literal word "not". Widening that matcher would mean editing
  `english_nal_bridge.py`, which the vendored backend shares, so the normalization lives here instead.
  "never" consequently keeps only its polarity and loses its temporal reading — sound, since "never P"
  entails "not P", but weaker.
- **Determiner negation is not handled.** "No professional soccer players play basketball" still
  translates affirmatively. It arrives as a `det` dependency and is a quantifier (∀x ¬) rather than a
  propositional negation, so encoding it as `(--, ...)` would be wrong rather than merely lossy. It is
  common in FOLIO and is the obvious next gap.

`run_regression.py --full` after this change: 49/49 pass, 41 match baseline, 0 regressions, and the one
mismatch is the pre-existing 9g gap below, byte-identical to what it produced before.

### Interrogatives (added) — `translate.pl`'s `detect_speech_act/1`

Neither the paper nor the Spanish original has any notion of a question: every sentence became a
`judgment(...)`, i.e. a NAL belief. That is fine for the paper's 49 declarative examples but not for
question-answering, where asserting the queried statement *tells* the engine the answer instead of
asking for one — no `Answer:` line is printed, so every row scores `Uncertain` no matter what the
premises entail.

The parser already carries the signal. A sentence's speech act survives into the dependency output
only as its final punctuation token (`?/.` vs `./.`); the structure is otherwise identical, and
"Watson is a passionate teacher." and "Is Watson a passionate teacher?" produce the same term. NAL
draws the same distinction with `.` vs `?`, so the flag just has to be carried across:

- `translate.pl`'s `detect_speech_act/1` reads the `?` token out of the POS dict and asserts
  `interrogative/0`. It is carried as a fact, the way `entities/1` and `lemma/2` already are, rather
  than widening `create_judgments/1`'s arity — `../translation_server.pl` wraps that call in
  `call_with_time_limit/2` and would have to change with it. `reset_state/0` retracts it alongside
  the others, so a question cannot leak into the next sentence.
- `../to_driftscript.pl`'s `judgments_to_json_lines/1` tags the judgment `"question":true` on the wire,
  and `../bridge.py` compiles that to DriftScript's `(ask ...)`, which the `driftscript` binary turns
  into Narsese's trailing `?`.

Only the **last** judgment is tagged. A sentence can also produce supporting judgments —
`words_to_terms.pl`'s `instance/4` asserts one per determined noun while the terms are still being
built — and those are facts the query refers to, not things being asked; they are asserted before the
main judgment is collected, so the main one is last.

```
Is Watson a passionate teacher?  ->  (ask (inherit ...))       ->  <{Watson} --> (|, [passionate], {a-teacher})>?
Watson is a passionate teacher.  ->  (believe ... :truth 1 0.9) -> <{Watson} --> (|, [passionate], {a-teacher})>. {1 0.9}
Is Mary not happy?               ->  (ask (not (inherit ...)))  -> (-- <{Mary} --> [happy]>)?
```

`run_regression.py --full` after this change: 49/49 pass, 41 match baseline, 0 regressions, and no
`(ask ...)` is emitted for any of the 49 (all declarative), so the path does not fire spuriously.

### Variable quantification (added) — `translate.pl`'s `assign_quantifier_vars/1`

Every noun and pronoun previously compiled to a *named constant*, including indefinite pronouns:
"someone" became the literal word `"someone"` (a constant coincidentally shared by every sentence
using that word), and "they" became a fresh instance `{they-N}` unrelated to whatever it referred
to. A rule built that way can never generalize: "If someone has X, then they have Y" asserts a fact
about the specific constant "someone" — it can never fire for "Watson has X", because "Watson" and
"someone" are different constants. Confirmed directly: feeding DriftNARS the rule compiled the old
way alongside a fact about "Watson" produces no answer at all; the same rule compiled the new way
(below) answers correctly.

NAL's independent variable — `$x`, shared across an implication's antecedent and consequent — is
exactly what these sentences mean; see `../../context/driftscript_cheatsheet.md`'s own worked
example, "if anything is a bird, then it is an animal" → `(imply (inherit $x "bird") (inherit $x
"animal"))`. `assign_quantifier_vars/1` assigns one such variable per indefinite pronoun
(`base.pl`'s `quantifier_pronoun/1`: someone, somebody, anyone, anybody, everyone, everybody,
something, anything, everything) and threads it to any later anaphoric back-reference in the same
sentence (`base.pl`'s `anaphoric_pronoun/1`: they/them/their, he/him/his, she/her, it/its).

This is a **pre-pass over word position**, not a flag updated live as judgments are built, because
execution order does not track reading order: `sentences_to_judgments.pl`'s `advcl/3` computes its
*consequent* (`SubjT`, from `Action` — where "they" usually sits) before its *antecedent* (`ObjT`,
from `Advcl` — where "someone" usually sits), so a single "currently active quantifier" flag would
see "they" before "someone" ever ran. Assigning by word position instead — stable no matter what
order the judgment builders visit it in — sidesteps this: `words_to_terms.pl`'s new leading
`word_to_term/4` clause is a pure lookup (`quantifier_var(WordWithPos, Term)`), checked first so it
pre-empts every other clause including the hardcoded pronoun clauses. It also handles "Everyone who
sets high goals..." for free — "Everyone-1" is the *same word position* referenced as `nsubj` of both
the main and relative-clause verbs, so both occurrences resolve identically without any anaphora
tracking at all.

The heuristic is deliberately simple: each quantifier pronoun gets a fresh variable (`$q1`, `$q2`,
...), and each anaphoric pronoun binds to the *nearest preceding* quantifier by word position. Known
limits, both documented in `translate.pl`:

- Not general coreference resolution. An anaphor whose real antecedent is a plural noun phrase
  rather than a quantifier pronoun (e.g. "them" referring back to "high goals", not to "Everyone",
  in the sentence above) binds to whatever quantifier precedes it instead — a different
  approximation of a pronoun that was already an orphan constant before this fix, not a new failure.
- Two independent quantifiers in one sentence ("If someone loves someone, they are happy") resolve
  every anaphor to the *second* one, since one "current" antecedent is tracked, not a stack. Verified
  to still compile and validate cleanly (no crash), just with the expected coarser binding.
- **Negative-existential pronouns are excluded on purpose**: `quantifier_pronoun/1` deliberately
  omits nobody/no one/nothing. "Nobody left" is `for all x, not(left(x))` — a genuine interaction
  between quantifier and negation scope this pass doesn't attempt. "No" itself arrives as a `det`,
  not a pronoun token, so it isn't reachable from the negation fix above either; left untranslated,
  same as before this change.

On the Python side, `english_nal_bridge.py`'s `_compile_term` gained a check for a leading `$`/`#` —
the only two characters that could start a real English word's Prolog rendering never occur there, so
a token like `$q1` is unambiguously a NAL variable and is now emitted bare (`$q1`) rather than quoted
as a string constant (`"$q1"`). This function is shared with the unmodified vendored backend
(`english_nal_bridge.py` used directly by `english_nal_pipeline.py`), which never produces a `$`/`#`
token, so the new branch is dead code there — confirmed unchanged output on that path after this
change.

`run_regression.py --full` after this change: 49/49 translate without error, 0 regressions (nothing
that passed before now errors). Two mismatches vs. baseline: the pre-existing 9g gap (unchanged), and
a *new* one on 4b ("That she lied was suspected by everyone") — "everyone" now compiles to `$1`
instead of the literal constant `everyone`, which is the fix working as intended on a single-pronoun
sentence, not a regression.

### Disjunction (added) — `sentences_to_judgments.pl`'s `copular_disjunction/4`

"Watson is either a traditional academic or a great professor, but not both" compiled to a bare
`<{Watson} --> ...academic>`, silently discarding "or a great professor, but not both" — no branch
of `copular/4` inspected `conj:or`, the dependency label the parser attaches the second disjunct
with. Verified this wasn't rare: 115 of 140 rows sampled from `benchmarks/NARS-Reasoning/` contain a
bare "or" in their premises. `Everyone is methodical or creative` shows the same loss even without
"either": `conj:or(methodical-3, creative-5)` on the copular predicate, "or creative" dropped.

The parse shape is consistent across every example checked: `conj:or(Head, SecondDisjunct)` on the
(first) predicate's own head, an optional `cc:preconj(Head, either)` (not required — a bare "X is A
or B" produces the same `conj:or`), and an optional `conj:negcc(Head, both)` marking exclusivity
("but not both"). DriftScript's connectors are statement-level, not term-level — there is no
term-union primitive alongside `ext-inter`/`int-inter` (which mean the *opposite*: membership in
*both*) — so this compiles to two full `(inherit ...)` relations sharing one subject, joined by `or`
(arity-2 inclusive disjunction, per `../../context/driftscript_cheatsheet.md`). There is no `xor`
connector either; "but not both" is the standard Boolean expansion over what DriftScript does have:
`(and (or A B) (not (and A B)))`. Both forms confirmed with DriftNARS directly, not just checked to
compile: given `NOT rainy` and `(or rainy cloudy)`, asking `cloudy?` answers True at confidence 0.81;
given `NOT academic` and the XOR-expanded form, asking `professor?` still answers True (confidence
0.729 — the extra `(not (and ...))` conjunct doesn't block NARS from using the `or` half alone for
disjunctive syllogism).

Both disjuncts are built via `phrase/4`, the same modifier-composing machinery every `copular/4`
branch already uses for the single-predicate case, so "a traditional academic" and "a great
professor" each keep their full modifier chain rather than reducing to a bare head noun.

**This is a standalone predicate, not a leading `copular/4` clause — that distinction mattered in
practice, not just in principle.** `copular/4` is one node of a mutual-recursion cluster with
`find_csubj/4` (`copular/4` calls `find_csubj/4` for a clausal subject; `find_csubj/4` calls back into
`copular/4` for the embedded clause) that has no recursion-depth or visited-node guard — the same
class of fragility Bug 2 above had to work around. The first version of this fix added disjunction
detection as `copular/4`'s own leading clause; a sentence combining an `advcl` with a disjunction in
its consequent went from translating in 11s to exceeding the 60s server timeout. Confirmed by
reverting only that one clause and re-timing: 11s clean. Adding it as a new top-priority choice at
*every* level of an already-fragile recursive cluster, not just the sentence's own root, was the
difference. `copular_disjunction/4` is instead called exactly once, from `sentence_to_judgment/3`'s
top-level dispatch, before it ever tries plain `copular/4` — zero added choice points anywhere inside
the recursion. The trade-off: a disjunction nested inside an `advcl`/`ccomp`/`xcomp`'s own embedded
clause (rather than sitting at the sentence's root) isn't specially handled and keeps collapsing to
one arbitrary disjunct, same as before this fix — a known, narrower scope, not a crash.

`run_regression.py --full` after this change: 49/49 translate without error, 0 regressions, no new
timeouts, same two pre-existing mismatches as the quantification fix above (4b, 9g) — none of the 49
`DEFAULT_SENTENCES` contain a disjunction, so this path doesn't fire on any of them.

### Safety net

`../translation_server.pl` wraps `create_judgments/1` (pure Prolog logic, no I/O — the external Java
parser/NER shell-outs happen earlier in `preprocessing/1` and are never implicated) in
`call_with_time_limit/2`, so a sentence that still exhausts the mutual-recursion cluster despite the fixes
above returns a distinguishable `###ERROR### TIME_LIMIT_EXCEEDED` instead of hanging the server
indefinitely. Not currently known to trigger on any of the 49 `DEFAULT_SENTENCES`.

## Known remaining gap

One of the 42 previously-passing `DEFAULT_SENTENCES` (9g, "John can speak English as fluently as his
teacher can") produces a different, still-valid-looking judgment than `../baseline_results.json`
(`<(*, {John}, (*, {English}, #1)) --> (|, speak, [as])>` here vs. baseline's fuller two-clause
`as_fluently` comparative). Not root-caused — likely `advcl/3`'s "as X as Y" comparative-detection arithmetic
(`atom_number(Pos, N), N2 is N + 2, ...`) interacting with `find_dep/4`'s reverted-to-original behavior for
this specific sentence's dependency positions. Confirmed to still produce a plausible, non-crashing
judgment either way; see `../run_regression.py --cases 9g` to reproduce.

## Runtime scratch (gitignored, not part of this rewrite's source)

`sentence.txt`, `parsed/`, `ner/`, `lemmas/`, `trees/` are written and read at translation time by
`translate.pl`/`tree.pl` (parser/NER subprocess output, lemma facts, optional dependency-tree dot files).
They are gitignored (see `../.gitignore`) — regenerated per sentence, not committed.
