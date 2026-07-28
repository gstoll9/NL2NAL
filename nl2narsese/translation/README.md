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
