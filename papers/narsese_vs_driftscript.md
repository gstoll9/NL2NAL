# Two Notations, One Logic: Narsese and DriftScript as Translation Targets for NARS

**Draft — not for circulation.** All numbers below are reproducible from
`artifacts/nars_reasoning_output/` at the commit this draft accompanies. Figures marked
`[TODO]` are not yet built. Claims the evidence does not support are marked explicitly
rather than softened.

---

## Abstract

Translating natural language into executable Non-Axiomatic Logic is usually treated as a
single problem. We argue it is two, and that they are separable: producing a *well-formed*
NAL program, and producing one the engine can *reason from*. We separate them by holding
the logic, the compiler, the engine and the evaluation protocol fixed while varying only
the surface notation the translator writes.

Two notations are compared as targets for the same language model on the same rows:
Narsese, and DriftScript — a Lisp-like DSL that compiles to Narsese, so that a valid
DriftScript program and its compiled Narsese are the same object to the engine. Under
few-shot prompting alone, the notation dominates everything upstream of the engine:
DriftScript yields executable programs for 71.9% of rows against Narsese's 21.1% (N=270 per
arm), and the gap *widens* with reasoning depth, from 33 points on easy rows to 66 on hard
ones. The widening replicates on every model tested — three models, one from each of three
providers, at both prompting levels. An error taxonomy attributes ~96% of DriftScript's
failures to notation rather than expressiveness, and a control experiment rules out the
asymmetry in how the two arms are validated as the cause.

Adding a ~2K-token grammar reference to the cached prompt separates the two skills the
translator needs. On the main model it nearly triples Narsese validity (21.1% → 57.4%)
while leaving DriftScript unchanged (71.9% → 67.0%); on the other two it lifts Narsese by
7–8 points and DriftScript by 2–3; and on no model and neither notation does it move the
precision of the answers the engine returns. The reference repairs what the model *knows*
about the notation — terminators, bracket closing, arities — and does nothing for what it
must *execute* — balancing brackets over a six-statement program — or for whether the
program means the right thing. Because the reference is cached, its marginal cost is
0.01–0.05¢ per row across the three providers' price lists. On the weakest model it cuts
Narsese's cost per correct answer by two-thirds and raises DriftScript's by a quarter; on
the strongest of the three it is a wash; on the third it pays for itself for an incidental
reason — its tokens push a prompt over that provider's prompt-cache minimum, which the
few-shot examples alone did not reach. A swap to a stronger, cheaper model dominates all of
these.

A third arm is a non-LLM control: the authors' own Prolog reference implementation of a
rule-based English→NAL translator, run locally in the same harness. It inverts the
picture. It produces valid programs for 94.4% of rows — higher than either LLM arm on the
main model — and the engine derives an answer for **1 of 90**. Syntactic coverage and
derivability are close to independent, which is the paper's main claim and the reason the
two problems must be measured separately. No arm approaches the 98.0% ceiling obtained by
executing the benchmark's own gold Narsese under an identical protocol; on the weakest
model no arm's end-to-end accuracy clears a majority-class baseline by a margin worth
reporting, and the best (64.1%) is still 34 points short of the ceiling.

---

## 1. Introduction

### 1.1 The premise

Getting from English to Narsese is hard, and the difficulty is usually attributed to the
target language. Brady's DriftScript paper opens with precisely this complaint — about
Narsese's *human* ergonomics rather than its expressiveness — citing overloaded angle
brackets, symbolic copulas, set notation, operation prefixes and tense markers as a
barrier to writing nontrivial programs, and proposes a keyword-based S-expression syntax
that compiles to Narsese as the remedy [Brady 2026, §1].

That complaint was made on behalf of human programmers. This paper tests whether it
transfers to machine translators, and finds that it does — but that fixing it is not
sufficient, because well-formedness was never the binding constraint on whether the
resulting program reasons.

### 1.2 The hypothesis, stated falsifiably

If Narsese's difficulty is substantially *notational* rather than *conceptual*, then a
model asked to emit DriftScript instead of Narsese, from identical input under an
identical prompt structure, should produce a higher rate of well-formed, executable
programs — and those programs should support the same conclusions when run.

This is a clean ablation because DriftScript is **not a competing logic**. It compiles to
Narsese through a deterministic compiler that is total on valid input, so a valid
DriftScript program and its compiled Narsese are the same object to the engine. Any
measured difference is attributable to how reliably a translator can *write* the notation,
not to what the notation can express. §2.1 states the assumption this rests on, and §3.9
measures where it fails.

A second, sharper test follows from the first: if the difficulty is notational, then
*telling the model the notation* — a short grammar reference in the prompt, with no new
examples — should recover much of the gap, and should recover it without changing how
well the resulting programs reason. §3.10 runs that test.

### 1.3 Two problems, not one

The experiment separates two questions that are usually collapsed:

1. **Well-formedness.** Does the translator produce a program the compiler accepts and the
   engine ingests?
2. **Derivability.** Given that it does, does the engine actually derive an answer?

These turn out to be nearly independent, and the paper's three arms occupy three different
positions on the pair. The LLM/DriftScript arm is moderate on both. The LLM/Narsese arm is
poor on the first and therefore never reaches the second. The rule-based control is
excellent on the first and essentially zero on the second. Any pipeline reporting only
translation validity — which is what "coverage" numbers in this literature normally
measure — is reporting the axis that turns out to predict the least.

### 1.4 Background

**NAL, NARS, Narsese.** NARS reasons under the Assumption of Insufficient Knowledge and
Resources: every belief is revisable, inference is resource-bounded, and truth is a
⟨frequency, confidence⟩ pair rather than a Boolean. Narsese is its term-logic input
language, layered across NAL 1–9. The three-label output space {True, False, Uncertain}
matters more than it might appear. *Uncertain* is a first-class outcome — the correct
answer when the premises genuinely do not settle the question — and not a fallback for
engine failure. This becomes load-bearing in §3.5, because under the reference protocol an
engine that returns no answer is *also* scored Uncertain, and the two are indistinguishable
in the label alone.

**DriftScript.** DriftScript replaces Narsese's symbolic notation with Lisp-like
S-expressions using keyword operators (`inherit`, `similar`, `imply`, `and`, `not`,
`ext-set`, `product`, …), compiled by a zero-dependency four-stage C99 compiler. Brady's
own motivating example:

```
Narsese:      <(light_on &/ <(*, {SELF}, switch) --> ^press>) =/> light_off>.

DriftScript:  (believe (predict (seq "light_on"
                                     (call ^press (ext-set "SELF") "switch"))
                                "light_off"))
```

Both denote "if the light is on and the agent presses the switch, the light turns off."
The DriftScript form is longer; what it removes is the need to place five kinds of
punctuation correctly in one line.

**Two engines.** ONA (OpenNARS for Applications) and DriftNARS, a stripped and refactored
fork of ONA that hosts the DriftScript compiler. Both expose a Narsese REPL over
stdin/stdout. Running both was originally motivated by a suspected divergence on
model-emitted Narsese; §3.7 reports that the divergence was an instrumentation artifact
and that the engines in fact agree completely.

**Benchmarks.** *NARS-Reasoning-v0.1* [Gabriel & Wang 2026]: 1,000 ProverQA-derived
instances, difficulty-balanced (easy 1–2 inference steps, medium 3–5, hard 6–9), split
800/200 train/test. Each row carries an NL context, an NL question, gold executable
Narsese, and a gold label. Crucially, every retained row was filtered by executing its gold
Narsese in ONA and requiring agreement with the label — which is what makes a ceiling
measurement possible (§2.8). We keep its evaluation protocol, frequency→label thresholds,
20-cycle budget and three-label space unchanged, so that results are comparable to the
benchmark's own validation run. The rows also carry gold first-order-logic forms, and the
pipeline the benchmark accompanies routes through FOL as an intermediate representation;
we do not use that column and do not translate through FOL, because an intermediate stage
common to both arms would not change the comparison and their protocol explicitly makes it
optional. FOL is dataset provenance here, not an experimental axis. *FOLIO* is a
human-authored logical reasoning benchmark whose rows carry no difficulty label. Its
premises are longer and less templated than ProverQA's, and it was not constructed with
NARS in mind; it is added to test whether the effect is a property of one dataset's
generative process.

**Rule-based English→NAL.** Juárez, Godoy-Calderón & Calvo [2023] give a rule-based
translation from English to NAL, implemented in Prolog over a Stanford dependency parse and
WordNet, and released as a reference implementation. It maps dependency structure directly
onto NAL copulas: no learned component, no prompt, no examples, deterministic output. §2.7
describes how it is used here as a control and what was required to run it.

### 1.5 Related work

LogicLLaMA and the NL→FOL translation line; Logic-LM's use of a solver as verifier;
ProverGen/ProverQA as the generative source of NARS-Reasoning-v0.1; NARS-GPT's
integration-oriented framing of LLM+NARS. The classical lineage — Zettlemoyer & Collins,
Bos & Markert — established semantic parsing to logical form long before LLMs, and the
control of §1.4 belongs to it.

This work shares the executable-evaluation philosophy of Logic-LM and Gabriel & Wang, but
asks a *representation-design* question rather than a benchmark-construction or
system-integration one: holding the logic, the engine and the protocol fixed, how much does
the notation cost?

### 1.6 Contributions

1. A controlled comparison of two surface notations for the same logic, holding compiler,
   engine, prompt structure and protocol fixed, across a grid of few-shot difficulty ×
   evaluation difficulty × in-context grounding, on two benchmarks and three models — the
   cheapest current model of each of three providers, every one run at both grounding
   levels.
2. The finding that the notation gap **widens with reasoning depth** — the opposite of what
   one would expect if the difficulty were conceptual — in every model and prompting level
   tested.
3. An error taxonomy separating notational from expressiveness failures, plus a control
   showing that the arms' asymmetric validation standards do not account for the gap.
4. The first execution-based evaluation of a rule-based English→NAL translator, used as a
   non-LLM control, establishing that near-ceiling syntactic coverage does **not** convert
   into derivable structure.
5. A negative result on novel-DSL generation: without in-context examples, DriftScript
   generation fails completely (0/105 rows). The advantage is entirely conditional on
   in-context grounding.
6. A separation of *knowing* a notation from *executing* it, via a grammar reference that
   recovers most of Narsese's deficit and none of DriftScript's, with a cost model showing
   the reference is nearly free under prompt caching and that its return depends on which
   notation and which model it is applied to — including one case where the reference's own
   tokens are what make the prompt cacheable at all (§4.1–§4.2).

---

## 2. Methods

### 2.1 Problem formulation and metrics

For surface notation `L`, the pipeline is

```
(c, q) --translate--> z_L --compile--> z_Nar --engine--> ŷ,   ŷ ∈ {True, False, Uncertain}
```

with `L ∈ {DriftScript, Narsese}` for the LLM arms, and `L = DriftScript` for the
rule-based control. Because the DriftScript compiler is deterministic and total on valid
input, all three arms terminate in the same representation and are executed identically.

The comparison rests on a **shared-expressiveness assumption**: that the subset of NAL
reachable through DriftScript and the subset reachable by writing Narsese directly are
close enough that a translation failure indicates a notational problem rather than an
expressive one. That assumption is not exactly true — the two paths cover overlapping but
not identical subsets — and §3.9 measures the discrepancy directly rather than asserting it
away. On FOLIO roughly a third of DriftScript failures are genuine expressiveness limits
(constructs the compiler does not implement, such as `exist` and `iff`); on
NARS-Reasoning it is 4%.

We define two metrics and keep them separate throughout:

- **Validity** — the translation compiles and is ingested by the engine, for both the
  context and the question. This is well-formedness, not correctness.
- **Derivation rate** — the engine returns an answer. This is conditional on validity but,
  as §3.4 shows, not predicted by it.

### 2.2 Per-row protocol

Two model calls per row — one for the context (premises), one for the question — with a
structured `response_schema` (a single list of statement strings, used identically for both
notations). The two calls are independent, which §4.3 identifies as a likely source of
failure. Gemini calls are made at `temperature=0.0`; the OpenAI and Anthropic models
reject the parameter, so those runs are not greedy-decoded. Thinking is off on every
backend, and no run reports a thinking token.

Three models are run, one from each provider's small tier — `gemini-3.5-flash-lite` (the
main grid), `gpt-5.6-luna` and `claude-haiku-4-5` — each at both prompting levels, both
notations, on the same rows. They are chosen to be the cheapest current model of each
provider rather than the strongest, so that the cost comparison of §4.2 is between price
lists at one tier; larger models are deliberately excluded (§4.4).

### 2.3 Validation as a round-trip

DriftScript output is compiled by `bin/driftscript`, whose stdout *is* the Narsese. Narsese
output is submitted to `bin/driftnars shell` and accepted only if the engine echoes back
exactly what was sent — nothing dropped, nothing rewritten — after which a best-effort
translation into DriftScript provides the second engine's input.

The asymmetry here is deliberate and needs stating plainly, because it is the most obvious
threat to the headline comparison. DriftScript is validated by *"the compiler accepts
it"*; Narsese by *"the engine ingests it verbatim"*. The strict identity check exists
because DriftNARS silently drops statements it cannot parse and silently rewrites others —
a prefix-notation `(==> A (\/ B C))` comes back as `<<A> ==> (B ( \/)>.` with no error
reported — so a laxer check would credit the Narsese arm for statements the engine had
mangled. §3.8 measures whether the stricter standard is what produces the gap. It is not.

**Throughout this paper, "valid" means *compiles and is ingested*, not *is semantically
correct*.** A program can compile, execute, and be wrong. §4.4 does not let this go.

### 2.4 Experimental grid

| Axis | Values | Note |
|---|---|---|
| Notation | driftscript, narsese | the manipulated variable |
| In-context grounding | 0 none, 1 few-shot, 2 few-shot + predicate context | §2.5 |
| Shots | 10 | 20/50 available, unused |
| Few-shot difficulty | easy / medium / hard / mixed | independent of ↓ |
| Eval difficulty | easy / medium / hard / mixed | NARS-Reasoning only |
| Model | gemini-3.5-flash-lite (main); gpt-5.6-luna; claude-haiku-4-5 — each at both grounding levels | §2.2 |

Few-shot examples are drawn from the **train** split — no test leakage — and rendered as
flat `user:`/`assistant:` transcripts. Level-1 configurations on the main model evaluate 30
rows per few-shot × eval cell, sampled with a fixed seed from the 200-row test split; the
main grid pools the 3×3 cells, giving N=270 per notation. Level-2 configurations, and every
configuration on the other models, evaluate the same 90 rows (30 easy + 30 medium + 30 hard)
in one run per few-shot difficulty — the union of the level-1 cells, so the two levels
compare row for row — again N=270 per notation when pooled over easy/medium/hard priming.
FOLIO configurations evaluate 50 rows (level 1, main model) or 90 rows (everything else).
The control arm receives the identical row samples, so all three arms are compared row for
row.

### 2.5 In-context grounding material

Level 1 caches the few-shot transcript. The 10-shot file is ~2.7K tokens when the examples
are easy, ~6.3K when medium and ~13.4K when hard (Gemini tokenizer; DriftScript examples are
30–40% longer than the Narsese equivalents), because harder rows carry more premises.

Level 2 adds the **predicate context**: a ~2.1K-token YAML reference generated per notation
from a single source, opening with a list of grammar rules and followed by one entry per
NAL construct with its syntax and usage rules in the target notation. The grammar rules
were verified against the engines rather than the NAL literature, and state the form the
engine *echoes back unchanged* — since that is what the Narsese validator compares
against. The Narsese rules cover exactly the failure modes the level-1 runs exhibit: every
sentence ends in `.` or `?`; the operands of `==>` keep their own brackets and the outer
statement closes last (`<<A> ==> <B>>.`, with the one-short and one-extra forms shown as
wrong); connectives are strictly binary and nest; conjunction operands must be bracketed
because `(a --> b && c --> d)` silently drops the second conjunct; atoms are single tokens
of at most 31 characters; variables are numbered sigils. The DriftScript rules are the
S-expression counterparts — arities, quoting, the `believe`/`ask` top-level forms.

The reference is a description of the notation, not of the task: it contains no benchmark
rows, no additional examples, and nothing about how to map English constructs to logic
beyond what the syntax of each construct implies. This is what makes §3.10 a test of
*knowing the notation* specifically.

### 2.6 Execution and labelling

Knowledge statements are submitted, then 20 inference cycles are run, then the question is
asked. The final `Answer:` frequency maps to a label under the reference paper's fixed
thresholds: `f ≥ 0.50` → True, `f ≤ 0.05` → False, otherwise → Uncertain; **no answer →
Uncertain**. Thresholds and cycle budget are inherited unchanged.

### 2.7 The rule-based control

The control is the reference Prolog implementation released with Juárez, Godoy-Calderón &
Calvo [2023] — the authors' own code, not a reimplementation — run locally against the same
rows, in the same harness, scored by the same protocol. It is a useful control precisely
because it shares nothing with the LLM arms except the target: it is deterministic, has no
prompt, no examples and no learned parameters, and its output depends only on the
dependency parse and WordNet. Where the LLM arms' validity reflects how well a model can
write a notation, the control's reflects how much of English a linguist's rule set covers.

Running it at benchmark scale required substantial work on the released code, all of which
was carried out with **Anthropic's Claude Opus 5** as a coding assistant and validated
against a 49-case regression harness built from the paper's own worked examples. The
original is left untouched; the modified version is a separate English-language rewrite of
the Prolog source (predicate names, variable names, comments and filenames), so the two can
be diffed against a future re-vendoring. We record the changes in full because they bear
on how the control's numbers should be read.

**Operational fixes — making it runnable at scale.**

- Two absolute paths hardcoded to the original author's machine were replaced with
  `working_directory/2`, matching the CWD-relative convention used elsewhere in the code.
- The implementation accumulates state across sentences and never retracts it — `judgment/2`,
  `entities/1` and `lemma/2` all grow monotonically via `assert`/`consult`. It was designed
  for one sentence per fresh interpreter, so at benchmark scale it both leaked judgments
  between sentences and slowed down with each one. A persistent server process with an
  explicit `reset_state/0` restores a fresh-process baseline after every sentence, which is
  what makes reloading WordNet's ~810K facts a one-time cost rather than a per-sentence one.
- The pure-Prolog judgment construction is wrapped in `call_with_time_limit/2` so a
  pathological sentence returns a distinguishable error rather than hanging the batch.

**Correctness fixes — resolving non-termination.** Seven of the paper's own 49 worked
examples do not terminate under the original (cases 8c, 9c, 9d, 12a, 14a, 14b, 15d),
observed stalling at ~0% CPU rather than computing slowly; raising the timeout from 45s to
300s resolved none of them.

- Four predicates handling embedded clauses (`ccomp`/`xcomp`, copular and non-copular) each
  called their early-exit helper on the wrong node — the outer clause's predicate instead of
  the embedded one — and bound the result to an unrelated variable. This disabled the
  intended fast path and forced every embedded clause through an uncut fallback chain,
  amplifying an unguarded mutual recursion between the copular and clausal-subject
  predicates. Correcting the call site resolved **5 of the 7** hanging cases.
- With the hang removed, two cases surfaced a ~9.5M-frame stack overflow: the JSON encoder's
  `inheritance(S, P)` clause unifies against an *unbound* argument, binding fresh unbound
  variables that recurse into themselves forever. Two predicates leave part of their result
  unbound by design. The encoder now special-cases unbound arguments as the blank-slot
  placeholder the term builder already uses.
- Three judgment builders emitted bare terms with no truth value or judgment wrapper, unlike
  every other builder. Because the server iterates inside a committed branch, one such term
  silently failed the entire directive with no error line at all. They are now wrapped with
  the same default truth value the rest of the file uses.
- The remaining two cases (9c, 9d) were not hangs at all once the first fix landed, but a
  judgment *shape* the wire format could not carry: a genuine NAL implication between two
  embedded clauses rather than a single inheritance relation. This is correct output —
  concession and condition adverbial clauses really do translate this way — so the encoder
  gained a second clause and the bridge compiles it to DriftScript's `(imply …)`.

One further fix was made and then **reverted**, and is recorded because it is instructive.
A dependency-lookup predicate has a fallback branch that can never unify, so it succeeds
while leaving its output unbound. In isolation this is plainly a bug, and removing it is
plainly the fix. The full regression showed it broke 25 of the 42 previously-passing cases
for zero gain on the 7 targets: the bug is load-bearing, because the term builder's
unconditional final clause turns any unbound argument into a blank slot, and every call
site that treats a dependency as optional — an absent indirect object, an absent oblique
modifier — depends on that chain. Making the predicate fail correctly converts "this
sentence has no indirect object" into "fail the entire judgment". It is kept faithful to
the original, dead branch and all.

**Capability additions — absent from both the paper and the released code.** These are not
bug fixes; they are constructs the method never addressed, and without them the control
cannot be evaluated on this benchmark at all.

- **Interrogatives.** Neither the paper nor the implementation has any notion of a question:
  every sentence becomes a NAL belief. For question answering this is fatal in a way that is
  easy to miss — asserting the queried statement *tells* the engine the answer instead of
  asking for one, so no `Answer:` line is ever printed and every row scores Uncertain
  regardless of what the premises entail. The speech act survives the parse only as the
  final punctuation token, which is now read out and carried through the wire format to
  DriftScript's `(ask …)` and thence to Narsese's trailing `?`. Only the last judgment of a
  sentence is tagged, since the supporting judgments are facts the query refers to.
- **Sentential negation.** Not handled anywhere in the original — the parser attaches it as
  an ordinary adverbial modifier, and the modifier chains lost it in three different ways
  depending on the head's category, in one case silently asserting the opposite of the
  sentence. Negation is now detected, removed from the dependency list so the phrase takes
  exactly the path its positive counterpart takes, and re-attached as a marker the bridge
  lifts into a real NAL negation. Determiner negation ("No professional players…") remains
  unhandled: it is a quantifier scope, not a propositional negation, and encoding it as one
  would be wrong rather than merely lossy.
- **Variable quantification.** Every noun and pronoun compiled to a named constant,
  including indefinite pronouns — "someone" became the literal constant `someone`. A rule
  built that way can never generalize: it asserts a fact about the constant and can never
  fire for "Watson". Indefinite pronouns now receive NAL independent variables (`$q1`, …),
  threaded to later anaphoric back-references in the same sentence by a pre-pass over word
  position — necessarily a pre-pass, because the judgment builders do not visit a sentence
  in reading order. The heuristic is deliberately simple and its limits are documented: it
  is not general coreference resolution, and negative-existential pronouns are excluded on
  purpose.
- **Disjunction.** "Watson is either a traditional academic or a great professor, but not
  both" compiled to a bare assertion of the first disjunct, silently discarding the rest;
  no branch inspected the `conj:or` dependency. This is not a corner case — 115 of 140
  sampled benchmark rows contain a bare "or". It now compiles to two relations sharing a
  subject joined by `or`, with "but not both" given the standard Boolean expansion, both
  forms confirmed against the engine rather than merely checked to compile. Its *placement*
  mattered as much as its content: added as a leading clause of the copular predicate it
  pushed one sentence from 11s to a 60s timeout, by adding a choice point at every level of
  the same unguarded recursion; called once from the top-level dispatch it costs nothing.

After these changes all 49 of the paper's worked examples translate without error, with no
regressions. Two outputs differ from the original's baseline: one is the quantification fix
working as intended, and one is a pre-existing gap, not root-caused.

**How this affects interpretation.** The control is therefore a *strengthened* version of
the published method, not a faithful reproduction of it, and its numbers should be read as
an upper bound on what that rule set achieves rather than as a replication. The additions
were made specifically to remove the obvious blockers to derivation — the interrogative fix
in particular exists solely so that questions are asked rather than asserted, and it fires
on 126 of 140 rows. §3.4 reports what happened anyway.

### 2.8 The ceiling

Executing the dataset's *gold* Narsese under this identical protocol reproduces **196/200 =
98.0%** agreement with the gold labels (easy 99/100, medium 49/50, hard 48/50). Any
shortfall below 98.0% under the same 20-cycle budget is therefore a translation failure,
not an engine resource bound.

This is the single most useful number in the paper. It appears as the ceiling row in every
accuracy table, and it is what licenses the claim that the interesting variance lives in
translation rather than in inference.

### 2.9 Cost accounting

Every call's usage metadata is recorded, and cost is what the run *would* have cost at
paid-tier list prices (USD per 1M tokens: `gemini-3.5-flash-lite` 0.30 input / 2.50 output /
0.03 cache hit / 1.00 per M-token-hour cache storage; `gpt-5.6-luna` 0.20 / 1.20 / 0.02;
`claude-haiku-4-5` 1.00 / 5.00 / 0.10 — the second and third charge no storage, pricing
caching as a write premium plus discounted reads instead). For a run,

```
C = Σ_calls [ cached·p_hit + (prompt − cached)·p_in + (output + thinking)·p_out ]
    + cache_tokens · (TTL / 3600) · p_storage
```

with the cache TTL fixed at 1200s. All figures are reported **per dataset row** (two calls,
plus any retries), so 30-row and 90-row runs share a scale. Three caveats: the runs may
have been made on a free tier, in which case nothing was billed; Anthropic's and OpenAI's
cache-write premiums are not modelled, so those costs are slightly understated; and
tokenizers differ — the reference file is ~2.1K tokens on Gemini, ~2.0K on OpenAI and
~2.3K on Anthropic, and the easy DriftScript few-shot prefix is 2.7K, 2.6K and 3.2K tokens
respectively. Thinking tokens are zero on every run reported here.

One provider rule turns out to matter. Anthropic does not cache a prefix shorter than a
model-specific minimum — 4,096 tokens on `claude-haiku-4-5` — and a request below it is
silently billed at the full input rate on every call. The easy few-shot prefix falls under
that minimum on both notations (3.2K and 2.6K tokens); the medium and hard prefixes, and
every level-2 prefix, are above it. On that model, then, the few-shot-easy baseline is an
*uncached* run and the same configuration with the reference added is a cached one. §4.2
prices both readings.

---

## 3. Results

All results are `gemini-3.5-flash-lite` unless stated. Per-cell N is 30 or 90; only the
pooled N=270 comparisons should be interpreted. Where a 95% binomial interval is given it
is the normal approximation, ±1.96·√(p(1−p)/N) — about ±5.5 points at N=270 for
proportions near one half.

### 3.1 Headline comparison

NARS-Reasoning-v0.1, few-shot grounding, 10-shot, pooled over the 3×3 few-shot × eval grid,
N=270 per notation.

| Metric | DriftScript | Narsese |
|---|---:|---:|
| Context translation valid | **205/270 (75.9%)** | 62/270 (23.0%) |
| Question translation valid | **255/270 (94.4%)** | 226/270 (83.7%) |
| Both valid — row reaches an engine | **194/270 (71.9%)** | 57/270 (21.1%) |
| Engine returned an answer | **54/270 (20.0%)** | 11/270 (4.1%) |
| Answered, given the row was valid | **54/194 (27.8%)** | 11/57 (19.3%) |
| Precision when the engine answered | 45/54 (83.3%) | 10/11 (90.9%) |
| End-to-end accuracy, strict | 119/270 (44.1%) | 27/270 (10.0%) |
| End-to-end accuracy, generous | 159/270 (58.9%) | 124/270 (45.9%) |
| DriftNARS / ONA label agreement | 194/194 (100%) | 57/57 (100%) |
| *Majority-class baseline (always Uncertain)* | *42.2%* | *42.2%* |
| *Ceiling (gold Narsese, same protocol)* | *98.0%* | *98.0%* |

**Read this table in the right order.** DriftScript wins decisively on validity and on
derivation rate. It does **not** win on end-to-end accuracy in any way that clears a
trivial baseline: 44.1% against a 42.2% always-Uncertain predictor. Validity and derivation
rate are the primary metrics here, and §3.5 explains why accuracy is not.

The two accuracy conventions are explained in §3.5; both are reported because choosing one
silently would flatter one arm.

### 3.2 Validity degrades with reasoning depth — and asymmetrically

This is the paper's central quantitative result about notation.

| Eval difficulty | DriftScript ctx-valid | Narsese ctx-valid | gap |
|---|---:|---:|---:|
| Easy (1–2 steps) | 81.1% | 47.8% | 33.3 pt |
| Medium (3–5 steps) | 75.6% | 15.6% | 60.0 pt |
| Hard (6–9 steps) | 71.1% | 5.6% | **65.6 pt** |

| Eval difficulty | DriftScript both-valid | Narsese both-valid |
|---|---:|---:|
| Easy | 77.8% | 46.7% |
| Medium | 72.2% | 12.2% |
| Hard | 65.6% | 4.4% |

DriftScript degrades by 10 points from easy to hard. Narsese degrades by 42, to the point
of near-total collapse: on hard rows it produces a usable context translation for 1 row in
18.

The readability hypothesis predicts exactly this shape. As premises acquire nesting,
quantification and connectives, Narsese's punctuation-dense encoding demands that more
symbols be placed correctly in a single line, and the probability of getting all of them
right falls multiplicatively. S-expressions degrade gracefully because nesting *is* the
syntax's native structure — a deeper premise is a deeper tree, not a denser line.

That the gap *widens* with depth is the strongest available evidence that the difficulty is
notational rather than conceptual: a conceptual difficulty would be expected to hurt both
notations equally, since they encode the same logic.

The shape replicates. Both-valid gap (DriftScript − Narsese, percentage points) by eval
difficulty, every model × grounding level with data on the full 90-row sample, N=90 per
cell:

| Model, grounding | easy | medium | hard |
|---|---:|---:|---:|
| flash-lite, few-shot | 31.1 | 60.0 | 61.2 |
| flash-lite, few-shot + predicate ctx | −6.7 | 17.7 | 17.8 |
| gpt-5.6-luna, few-shot | 21.1 | 34.4 | 51.2 |
| gpt-5.6-luna, few-shot + predicate ctx | 20.0 | 27.7 | 43.3 |
| claude-haiku-4-5, few-shot | 16.7 | 8.9 | 23.3 |
| claude-haiku-4-5, few-shot + predicate ctx | 5.6 | 8.9 | 17.8 |

In every row the gap is larger on hard rows than on easy ones, and in four of six it grows
at each step (flash-lite with the reference is flat from medium to hard; haiku without it
dips at medium before widening on hard). Its *size* varies enormously — from a 60-point
collapse on the weakest model without a grammar reference to under 6 points on easy rows
for haiku with one — which is what §3.10 and §3.11 are about; its *direction with depth*
does not.

### 3.3 A worked row

Row `test_96`, gold label True, easy split. Both arms received identical input.

**Context.** *"For every chicken, it is either free-range or cage-raised, but not both.
Lennox is free-range."*
**Question.** *"Lennox is not cage-raised."*

**DriftScript arm — valid, executed, correct:**

```lisp
(believe (imply (inherit $1 "free_range") (not (inherit $1 "cage_raised"))))
(believe (imply (inherit $1 "cage_raised") (not (inherit $1 "free_range"))))
(believe (inherit (ext-set "Lennox") "free_range"))
(ask (not (inherit (ext-set "Lennox") "cage_raised")))
```

compiled by `bin/driftscript` to:

```
<<$1 --> free_range> ==> (-- <$1 --> cage_raised>)>.
<<$1 --> cage_raised> ==> (-- <$1 --> free_range>)>.
<{Lennox} --> free_range>.
(-- <{Lennox} --> cage_raised>)?
```

→ frequency 1.0 → **True** ✓

**Narsese arm — rejected:**

```
<<$1 --> free_range> ==> (-- <$1 --> cage_raised>)>>
<<$1 --> cage_raised> ==> (-- <$1 --> free_range>)>>
<{Lennox} --> free_range>.
```

The model had the semantics right and the notation wrong: one angle bracket too many on
each of the two rules, and no sentence terminator. The third statement — the simple one —
is correct. This is the failure mode in miniature: *the content was available to the model
in both cases, and only one notation let it be expressed.* Note also that the Narsese the
compiler produces from the DriftScript arm is exactly what the model failed to write by
hand.

### 3.4 The control: validity without derivability

The rule-based control (§2.7) translates by rule, one sentence at a time, with no examples
and no model. It counts a context as failed if *any* premise fails, since running the engine
on an incomplete premise set would yield a label the row could not have supported.

| | NARS-R easy | NARS-R medium | NARS-R hard | NARS-R pooled | FOLIO |
|---|---:|---:|---:|---:|---:|
| N | 30 | 30 | 30 | 90 | 50 |
| Sentence-level coverage | 92.6% | 95.6% | 93.7% | 94.2% | 80.8% |
| Context valid | 96.7% | 100.0% | 100.0% | **98.9%** | 98.0% |
| Both valid | 90.0% | 96.7% | 96.7% | **94.4%** | 82.0% |
| Engine answered | 0/30 | 0/30 | 1/30 | **1/90 (1.1%)** | 0/50 |
| Accuracy (strict) | 30.0% | 43.3% | 50.0% | 41.1% | 32.0% |
| *Majority baseline* | *33.3%* | *43.3%* | *50.0%* | *42.2%* | *42.0%* |

Set beside the LLM arms on the *same rows*:

| | control | LLM / DriftScript | LLM / Narsese |
|---|---:|---:|---:|
| Both valid, NARS-R | **94.4%** | 76.7% | 25.6% |
| Engine answered, NARS-R | 1.1% | **20.0%** | 4.1% |
| Both valid, FOLIO | **82.0%** | 60.0% | 8.0% |
| Engine answered, FOLIO | 0.0% | **2.0%** | 0.0% |

**The arms fail in almost disjoint ways.** The control produces valid NAL for nearly every
row and derivations for one row in ninety. Its accuracy tracks the majority baseline to
within a few points on every split — it is, in effect, an always-Uncertain predictor
implemented in Prolog. The LLM/Narsese arm is the mirror image: when it manages to produce
a valid program at all, that program derives an answer at a rate comparable to the other
arms, but it manages it for only a fifth of rows.

This is not an artifact of the control being under-built for the task. §2.7's additions
were made specifically to unblock derivation, and they are firing: `(ask …)` appears in 126
of 140 rows, NAL variables in 49, disjunction in 26, negation in 100. The speech-act fix
alone was the difference between asserting the query and asking it — a change that, on its
own, would have capped every row at Uncertain. Having removed that blocker, the derivation
rate went to 1 in 90. **The blocker was not the one the syntax suggested.**

Notably the control's validity *rises* with difficulty (90.0% → 96.7%) where both LLM arms
fall. This is the expected signature of a rule system: harder rows in this benchmark have
more premises, not more grammatically complex sentences, and a per-sentence rule translator
is indifferent to how many sentences it is handed. Difficulty here is a property of the
inference, not of the language, and only the LLM arms are sensitive to it.

The mechanism behind the missing derivations is not established, but the shape of the
output points at it: rule-based translation is *locally* faithful — each sentence becomes a
defensible NAL judgement — while being *globally* disconnected, because nothing forces the
term chosen for a concept in one sentence to be the term chosen for it in the next. The
engine receives a set of well-formed statements that never unify. §4.3 proposes the
measurement that would settle this.

The practical conclusion is that **syntactic coverage is a poor proxy for pipeline
utility**. A 97.3% sentence translation rate — which is what was previously known about
this implementation — predicts almost nothing about whether the resulting programs reason.
Coverage numbers reported without an execution result should be treated as measuring
well-formedness only.

### 3.5 Where the accuracy actually comes from

Decomposition of the correct rows (N=270 per notation, few-shot grounding):

| | DriftScript | Narsese |
|---|---:|---:|
| Correct via a genuine derivation | 45 | 10 |
| Correct via engine silence → Uncertain | 74 | 17 |
| Correct among rows that never compiled | 0 | 0 |
| **Total correct** | **119 (44.1%)** | **27 (10.0%)** |

**62% of DriftScript's correct answers are silence.** The engine returned nothing, the
protocol mapped that to Uncertain, and 42.2% of gold labels are Uncertain. This is not a
flaw in the protocol — Uncertain genuinely is the right answer for those rows — but it
means accuracy on this distribution rewards not answering, and any accuracy number here
must be read with the derivation rate beside it. The proportion is stable across
configurations: with the predicate context the split is 38 derived / 70 silent for
DriftScript and 24 / 61 for Narsese.

One structural fact is worth recording: **no gold-Uncertain row ever received an answer, in
either notation.** Every answered row had gold True or False. The label mapping is therefore
behaving sensibly — the engine stays silent exactly when it should — and the 83.3%
precision on answered rows is a real signal about the programs that do fire.

**A metric choice that must be disclosed.** Rows whose translation failed to compile are
scored incorrect under the strict convention, whereas rows that compiled but drew no answer
default to Uncertain. These are treated inconsistently: both are "the system produced no
derivation". Scoring failed translations as Uncertain too — arguably the more faithful
reading of the reference protocol — gives DriftScript 159/270 (58.9%) and Narsese 124/270
(45.9%), both above the 42.2% baseline, because 40 and 97 of the skipped rows respectively
are gold-Uncertain. We report both rather than picking the flattering one, and take the
strict convention as the headline because the generous one *rewards translation failure*:
an arm that translates nothing scores 42.2%.

### 3.6 Zero-shot generation is a clean negative result

| | rows | context valid | both valid |
|---|---:|---:|---:|
| DriftScript | 105 | **0** | 0 |
| Narsese | 60 | **0** | 0 |

Inspected zero-shot DriftScript output is confident, fluent, and entirely invented — e.g.
`(-- (: Watson TraditionalAcademic))`, `(traditional Vincenzo)`,
`(\/ x (= (Human x) (-> (: x GreatProfessor) ...)))` — using none of the actual keywords.
The model produces S-expressions that look like a plausible logic DSL and are not this one.

DriftScript postdates the model's pretraining, so this is unsurprising. What is more
interesting is that **Narsese also scores zero without examples**, despite predating
pretraining and appearing in public corpora: familiarity with a notation at the level of
recognition is not the same as being able to emit it into a strict validator.

**The DriftScript advantage is therefore entirely a property of in-context grounding, not
of the model knowing the notation.** This is a genuine limitation and belongs beside the
positive result: a novel DSL buys structure at the cost of zero prior familiarity, and that
trade-off only pays when examples are available. It also marks the one dimension on which
the rule-based control is unambiguously superior — it needs no examples at all, because its
knowledge of the target is built in.

### 3.7 The two engines do not disagree

On every row that both engines actually ran, DriftNARS and ONA return identical labels
*and* identical frequencies — with one exception in 2,846 such rows across the three
models and both benchmarks (a single luna DriftScript row: False against Uncertain). The
qualification matters for the Narsese arm. DriftNARS runs the best-effort DriftScript
translation of the model's Narsese (§2.3), and when that translation fails only ONA runs:
on 1–6 NARS-Reasoning rows per model and 26–42 FOLIO rows. On all but one of those ONA
returned no answer either, and under the DriftNARS-scored convention used throughout they
count as not derived. The agreement is a property of the engines; the residue is a property
of the translation step between them.

This corrects an earlier reading of these runs. An earlier analysis reported 100% agreement
on DriftScript rows against only 41.4% on Narsese rows, and interpreted the divergence
substantively — either DriftScript's compiler was normalising away engine-specific
fragility, or DriftNARS was simply stricter. Neither was true: the backup files from that
analysis show `ona_freq` null on *every* row, i.e. ONA was not returning answers at all,
and the apparent agreement rate was measuring how often DriftNARS also happened to say
Uncertain. With the invocation fixed, the divergence disappears entirely.

The methodological point survives the retraction of the finding: a two-engine setup caught
an instrumentation fault that a single-engine setup would have reported as a result.

### 3.8 Does the validation asymmetry explain the gap?

The obvious objection to §3.1 is that the two arms are held to different standards (§2.3):
DriftScript need only compile, while Narsese must be echoed back verbatim by the engine. A
Narsese statement that the engine accepts but *normalises* would be scored a failure where
an equivalent DriftScript program passes.

We re-ran every failing Narsese block in the pooled grid — 527 failing context or question
translations across both benchmarks — through the engine and classified the failure:

| Failure class | count | share |
|---|---:|---:|
| Engine emitted a parse error on stderr | 259 | 49.1% |
| Statements dropped **and** rewritten | 267 | 50.7% |
| Rewritten only — accepted but normalised | **0** | **0.0%** |
| Crash | 1 | 0.2% |

**Not one Narsese block failed solely because the engine normalised it.** Every rejection
involved either a hard parse error or at least one statement silently dropped. The strict
identity check is therefore not what produces the gap; it is catching real failures that a
laxer check would have scored as successes. The asymmetry is real in principle and null in
practice on this data.

### 3.9 Error taxonomy

Failures classified by normalised compiler/translator message, few-shot grounding, both
benchmarks.

**DriftScript, NARS-Reasoning (112 failures)** — dominated by *notational* errors:

| Family | share | kind |
|---|---:|---|
| `inherit` requires exactly 2 arguments | 23.2% | arity |
| Unterminated string literal | 17.0% | lexical |
| Too many children in list node | 15.2% | arity |
| Unclosed `(` | 12.5% | bracketing |
| `imply` requires exactly 2 arguments | 6.2% | arity |
| Unexpected `)` | 6.2% | bracketing |
| `not` requires exactly 1 argument | 5.4% | arity |

Only 4 of 112 involve a construct the compiler does not support. **~96% of the residual
failures are notational**, which is what makes them plausibly addressable by prompting,
constrained decoding or a repair pass. §3.10 tests the prompting route and finds it
addresses only half of this list.

**DriftScript, FOLIO (119 failures)** — a different mix, with real expressiveness limits:

| Family | share | kind |
|---|---:|---|
| Too many children in list node | 16.8% | arity |
| Unknown term form: `exist` | 10.9% | **expressiveness** |
| Unknown term form: `iff` | 8.4% | **expressiveness** |
| Bare atom at top level: `{` | 5.9% | notational |
| Unknown term form: `exists` | 5.9% | **expressiveness** |
| Unknown top-level form: `∀` | 4.2% | **expressiveness** |

Roughly a third of FOLIO DriftScript failures are the model reaching for a construct the
compiler does not implement — existential quantification and biconditionals, both of which
FOLIO's human-authored premises use freely and ProverQA's templated ones do not. This is
the shared-expressiveness assumption of §2.1 failing, and it is a compiler limitation rather
than a translator error.

**Narsese (639 failures across both benchmarks)** — 99.7% fall into a single opaque family,
"the engine did not ingest it as written", because the validator is the engine itself and
it does not report *why*. §3.8 splits that family by mechanism; a finer taxonomy would
require instrumenting the parser.

**Rule-based control (118 failures)** — a third distribution entirely:

| Family | NARS-R | FOLIO |
|---|---:|---:|
| `translation failed` (rule coverage) | 70.2% | 44.3% |
| Produced no statements, no error reported | 29.8% | 34.4% |
| Prolog `duplicate_key` | — | 21.3% |

Nearly a third of control failures are *silent*: the translator returns an empty statement
list without raising. On NARS-Reasoning that plus `translation failed` is the entire failure
population. This matters for anyone building on this implementation — the majority of its
failures cannot be diagnosed from its own output.

### 3.10 Adding the predicate context

The level-2 grid adds the ~2.1K-token grammar reference of §2.5 to the cached prompt, with
the few-shot examples unchanged. Same 270 rows, same three few-shot difficulties, all three
models.

| | flash-lite, few-shot | flash-lite, + ctx | luna, few-shot | luna, + ctx | haiku, few-shot | haiku, + ctx |
|---|---:|---:|---:|---:|---:|---:|
| **DriftScript** | | | | | | |
| Both valid | 71.9% ±5.4 | 67.0% ±5.6 | 90.7% ±3.5 | 93.7% ±2.9 | 77.4% ±5.0 | 79.3% ±4.8 |
| Engine answered | 20.0% | 17.0% | 30.7% | 27.8% | 21.9% | 25.6% |
| Answered, given valid | 27.8% | 25.4% | 33.9% | 29.6% | 28.2% | 32.2% |
| Precision when answered | 83.3% | 82.6% | 88.0% | 88.0% | 88.1% | 91.3% |
| Accuracy, strict | 44.1% | 40.0% | 64.1% | 63.3% | 50.7% | 54.8% |
| **Narsese** | | | | | | |
| Both valid | 21.1% ±4.9 | **57.4% ±5.9** | 55.2% ±5.9 | 63.3% ±5.7 | 61.1% ±5.8 | 68.5% ±5.5 |
| Engine answered | 4.1% | 10.7% | 21.5% | 20.7% | 24.8% | 22.2% |
| Answered, given valid | 19.3% | 18.7% | 38.9% | 32.7% | 40.6% | 32.4% |
| Precision when answered | 90.9% | 82.8% | 87.9% | 87.5% | 91.0% | 93.3% |
| Accuracy, strict | 10.0% | **31.5%** | 39.6% | 43.0% | 45.2% | 46.3% |

Three things are true at once, and each is needed for §4.1.

**The reference recovers most of Narsese's deficit.** On flash-lite it lifts both-valid by
36 points — the intervals do not come close to overlapping — and strict accuracy by 21. Per
eval difficulty the collapse of §3.2 is largely undone: both-valid goes from 46.7 / 12.2 /
4.4% (easy / medium / hard) to 76.7 / 55.6 / 40.0%. On luna, which was already at 55% valid
with examples alone, the gain is 8 points, and on haiku, at 61%, it is 7 — each at the edge
of its interval. The gain is proportional to the deficit: 36 points from a 21% start, 7–8
from a 55–61% one. What the reference recovers is what the examples alone had failed to
teach, and the two stronger models had already learned most of it from the examples.

**It does nothing for DriftScript.** −4.8 points on flash-lite, +3.0 on luna, +1.9 on haiku,
all inside the interval. The DriftScript rules — arities, quoting, top-level forms — describe the same
document that the examples already exhibit ten times over. The error *mix* does move,
though, and in a telling direction. Among flash-lite's DriftScript failures on the nine
few-shot runs the level-2 runs pair with (80 failures, against 102 at level 2), the arity
families the rules address fall (`inherit` arity 20.0% → 8.8%; too-many-children 20.0% →
3.9%) and the bracket-balance families the rules cannot address rise to fill the space
(unclosed `(` 15.0% → 26.5%; unterminated string 10.0% → 20.6%). A new family appears: 12
questions written as `(asc …)` — a one-character keyword slip on `ask` that rejects the
entire question. The reference fixed what the model did not know and left what it could
not execute.

**It does not change what happens after validation.** Precision when answered is flat on all
six arms (83 → 83, 88 → 88, 88 → 91; 91 → 83 on N=11, 88 → 88, 91 → 93). The derivation
rate *conditional on validity* is flat or down on five of the six (27.8 → 25.4; 19.3 → 18.7;
33.9 → 29.6; 38.9 → 32.7; 40.6 → 32.4) and up on one (haiku DriftScript, 28.2 → 32.2, four
points on N≈210). The rows that the reference newly admits to the engine derive answers at
the same rate as the rows that were already getting there, and the answers are right at the
same rate. The reference changes how many programs are *written*; it does not change how
many *reason*.

Two side observations from the same runs. On flash-lite, Narsese validity at level 2
*rises* with few-shot difficulty (50.0 / 58.9 / 63.3% for easy / medium / hard priming)
where at level 1 it fell (25.6 / 18.9 / 18.9%) — with the grammar in hand the harder
examples become usable instead of merely longer. And latency: mean time per DriftScript
call rose from 1.37s to 2.01s on flash-lite and from 2.4s to 5.9s on haiku with the larger
cached prompt (luna: 3.7s to 3.8s), a cost §4.2 does not price.

### 3.11 Secondary axes: few-shot difficulty and model capacity

**Few-shot difficulty.** Under few-shot grounding alone, priming with easy / medium / hard /
mixed examples gives DriftScript both-valid rates of 76.7% / 72.2% / 66.7% / 65.6% and
Narsese 25.6% / 18.9% / 18.9% / 7.8%. Both notations show a weak monotone *decline* as the
priming examples get harder — the opposite of the intuition that harder examples teach
more, and the hard file is five times the size of the easy one. At N=90 per cell this is
suggestive only, and it is a flash-lite property rather than a general one: on luna the
DriftScript rate is flat across priming difficulty (92.2 / 88.9 / 91.1%) and Narsese
*rises* with harder examples (41.1 / 57.8 / 66.7%); on haiku DriftScript is 70.0 / 82.2 /
80.0% and Narsese 61.1 / 67.8 / 54.4%. §3.10 notes that the ordering reverses for Narsese
on flash-lite too once the grammar reference is present.

**Model capacity.** Three models — the cheapest current model of each of three providers —
on the same 270 rows, both notations, both grounding levels:

| Model | grounding | DS both-valid | DS answered | DS accuracy | Nar both-valid | Nar answered | Nar accuracy |
|---|---|---:|---:|---:|---:|---:|---:|
| gemini-3.5-flash-lite | few-shot | 71.9% | 20.0% | 44.1% | 21.1% | 4.1% | 10.0% |
| gemini-3.5-flash-lite | + predicate ctx | 67.0% | 17.0% | 40.0% | 57.4% | 10.7% | 31.5% |
| claude-haiku-4-5 | few-shot | 77.4% | 21.9% | 50.7% | 61.1% | 24.8% | 45.2% |
| claude-haiku-4-5 | + predicate ctx | 79.3% | 25.6% | 54.8% | 68.5% | 22.2% | 46.3% |
| gpt-5.6-luna | few-shot | 90.7% | 30.7% | 64.1% | 55.2% | 21.5% | 39.6% |
| gpt-5.6-luna | + predicate ctx | **93.7%** | 27.8% | 63.3% | 63.3% | 20.7% | 43.0% |
| *Majority baseline* | | | | *42.2%* | | | *42.2%* |
| *Ceiling* | | | | *98.0%* | | | *98.0%* |

The notation ordering holds on every model at both levels: DriftScript is more often valid
than Narsese by 10–16 points on haiku, 30–36 on luna, and 10–51 on flash-lite. On
DriftScript, luna clears the majority baseline by 21–22 points and haiku by 8–13; flash-lite
does not clear it by a margin worth reporting (§3.1). The best arm, luna at 63–64%, is still
34 points short of the ceiling. Validity ranks the models luna > haiku > flash-lite on
DriftScript and haiku > luna > flash-lite on Narsese, at both levels, and within each
notation accuracy follows validity. What does *not* rank them is
the derivation rate conditional on validity: DriftScript sits at 25–34% on all six arms and
Narsese at 19–41%, and neither the model nor the reference orders those numbers. Luna, with
the most valid programs, derives from them at 30–34%; haiku, with fewer, at 28–32%;
flash-lite, with the fewest, at 25–28%. An arm whose validity moves twenty points between
models moves its conditional derivation rate by a handful.

Haiku is the one model on which Narsese comes close to DriftScript in accuracy (45–46%
against 51–55%): it writes Narsese better than the other two do — 61% valid with examples
alone, against luna's 55% and flash-lite's 21% — and its Narsese programs, once valid,
derive answers at the highest conditional rate in the grid (40.6%). Its DriftScript, by
contrast, sits well below luna's (79% against 94% at level 2). The notation gap is
therefore not a fixed property of the notations: it is the difference between two skills
each model has to a different degree, and haiku happens to have the rarer one.

**The main grid is capacity-limited**, and the flash-lite numbers should not be presented as
the general case. But the finding that survives every model is the one the paper is about:
validity moves with model, notation and prompting; derivability barely moves with any of
them.

### 3.12 FOLIO transfer

| | N | context valid | both valid | answered | accuracy |
|---|---:|---:|---:|---:|---:|
| DriftScript, few-shot easy | 50 | 70.0% | 60.0% | 2.0% | 24.0% |
| DriftScript, few-shot pooled | 200 | 52.5% | 48.0% | 1.0% | 19.5% |
| DriftScript, + predicate ctx, pooled | 270 | 80.7% | 54.4% | 1.9% | 21.9% |
| Narsese, few-shot easy | 50 | 8.0% | 8.0% | 0.0% | 0.0% |
| Narsese, few-shot pooled | 200 | 6.0% | 5.5% | 0.0% | 0.5% |
| Narsese, + predicate ctx, pooled | 270 | 42.2% | 38.5% | 0.7% | 11.5% |
| Rule-based control | 50 | 98.0% | 82.0% | 0.0% | 32.0% |
| DriftScript, zero-shot | 50 | 0.0% | 0.0% | 0.0% | 0.0% |
| *Majority baseline* | | | | | *42.0% (50-row) / 37.8% (90-row)* |

The other two models on the same 90-row FOLIO sample, pooled over easy/medium/hard priming
(N=270 per cell; the flash-lite few-shot cells are N=150 without the mixed run):

| Model, grounding | DS both-valid | DS answered | Nar both-valid | Nar answered |
|---|---:|---:|---:|---:|
| flash-lite, few-shot | 46.0% | 1.3% | 6.7% | 0.0% |
| flash-lite, + predicate ctx | 54.4% | 1.9% | 38.5% | 0.7% |
| haiku, few-shot | 70.4% | 4.4% | 27.4% | 2.2% |
| haiku, + predicate ctx | 81.5% | 3.3% | 25.9% | 0.7% |
| luna, few-shot | 80.0% | 4.1% | 25.9% | 0.7% |
| luna, + predicate ctx | 87.4% | 3.0% | 42.2% | 3.3% |

The notation ordering transfers and the magnitude grows: on human-authored premises the
few-shot Narsese arm on the main model essentially cannot produce executable programs at
all, and the predicate context recovers it to 38.5% — the same seven-fold pattern as on
NARS-Reasoning. On the other two models the reference lifts DriftScript by 7–11 points and
Narsese by 16 on luna and not at all on haiku (27.4 → 25.9%), the one arm in either
benchmark where it does nothing for Narsese. But the derivation rate collapses for *every*
arm — 2% at best on the main model, and under 5% on any model (luna 4.1%, haiku 4.4% at
most) — and no arm reaches the majority baseline. FOLIO's premises require
quantification and biconditionals the DriftScript compiler does not implement (§3.9), so a
substantial part of this is a toolchain limit rather than a translation one. FOLIO should
be read as a stress test that the pipeline currently fails, not as a second confirmation of
the main result.

---

## 4. Discussion

### 4.1 Translating meaning versus writing punctuation

The paper's results line up behind a distinction that the phrase "natural language to
logic" hides: a translator has to do two different things, and the evidence says the model
is good at one and unreliable at the other.

The first is *translation proper* — reading "for every chicken, it is either free-range or
cage-raised, but not both" and deciding that it is a universally quantified exclusive
disjunction whose two disjuncts are properties of the same variable. The second is
*transcription* — rendering that decision as a string a particular parser accepts, with the
right terminator, the right number of closing brackets, the right arity for every operator,
and a keyword spelled `ask` rather than `asc`. The first is what a language model is for.
The second is what a compiler is for, and the model is being asked to do the compiler's job
by hand.

Five results bear on this and they point the same way.

**The content survives the notation failure.** In the worked row (§3.3) the Narsese arm got
the quantifier, the disjunction, the negation and the constant all right, and lost the row
to an extra `>` and a missing `.`. The DriftScript arm's compiled output is *exactly* the
Narsese the model failed to write. Nothing about the meaning was missing; what was missing
was punctuation. The error taxonomy (§3.9) says this row is typical: ~96% of DriftScript's
NARS-Reasoning failures are arity, bracketing and quoting — every one of them a fault in
transcription, not in translation.

**Telling the model the notation fixes the notation, and only the notation.** The predicate
context (§3.10) contains nothing about how to translate English; it is a description of
where the punctuation goes. It nearly triples Narsese validity on flash-lite and lifts it on
luna. It does not move precision-when-answered on any arm, and it does not raise the
derivation rate conditional on validity on any arm. A document about punctuation improved
the punctuation and left the reasoning untouched. That is precisely the dissociation the
two-skill account predicts, and precisely what a "the model doesn't understand the logic"
account does not.

**Knowing a rule and executing it are different again.** The same reference did nothing for
DriftScript's validity, and the reason is visible in its error mix. Half of DriftScript's
few-shot failures were arity errors — the model not knowing that `inherit` takes exactly
two arguments — and those fell by more than half once a rule said so. Most of the rest were
unclosed parentheses and unterminated strings, and those *rose*. A rule cannot tell a model
how many parentheses it has opened; that is a running count over a six-statement output,
and it is the kind of thing an autoregressive decoder gets wrong at a rate a reference
document cannot change. Narsese's few-shot failures were mostly of the first kind — the
model genuinely did not know that `<<A> ==> <B>>.` closes with two brackets and a period,
and was prepared to be told. DriftScript's residue is of the second kind. So there are
really three tiers: *what the model can translate* (high), *what it knows about the
notation* (repairable with ~2K tokens), and *what it can transcribe without slipping*
(bounded by decoding, addressable only by constrained decoding, a repair pass, or a
notation with less to slip on). S-expressions score better on the third tier because
depth is structural rather than positional; they do not score perfectly.

**Without examples there is no transcription at all.** Zero-shot (§3.6), both notations
produce 0 valid rows out of 165. The model's translation ability is intact — the invented
output is fluent, structured, and semantically on-target — but it is aimed at a notation
that does not exist. Familiarity at the level of having seen Narsese in pretraining is not
the ability to emit it into a strict validator. Transcription is a learned skill of the
prompt, not of the model.

**Perfect transcription buys nothing by itself.** The rule-based control (§3.4) transcribes
flawlessly by construction — a Prolog program cannot miscount brackets — and derives an
answer for 1 row in 90. The model with the most valid DriftScript (§3.11, luna at 93.7%)
reasons from it no more often than the one with the least (flash-lite at 67.0%): 30%
against 25%, conditional on validity, and haiku between them at 32% with 79% valid. Once
transcription is solved, whether by a compiler, a reference document or a better model, the
derivation rate stays where it was, at 25–35%, on every arm and every model. Whatever
limits it is
upstream of the notation and downstream of the words — the choice of terms, the linking of
premises, the unification of the question with what was asserted — and it is the part that
is actually *translation*.

The practical reading is that the two skills should be handled by two mechanisms. A model
should be asked for the meaning in the notation it slips on least, a compiler should be
responsible for the punctuation, and the residual failures — the ones this paper cannot
yet explain — should be sought in the semantics, where a grammar reference has already been
shown not to reach.

### 4.2 A cost model for the predicate context

The predicate context is the cheapest intervention in the grid, and whether it is worth
its cost depends on which notation it is applied to, on which model, and — on one of the
three providers — on a caching rule that has nothing to do with either. This section prices
it on all three models' list prices.

**Marginal cost per row.** With the reference in the cached prefix, the additional cost of
including it on a row is

```
ΔC_row ≈ 2 · T_ref · p_hit  +  2 · ΔT_out · p_out  +  T_ref · (TTL/3600) · p_storage / N_rows
```

— two calls per row, each paying the cache-hit rate on the ~2.1K reference tokens, plus
whatever extra output the reference induces, plus a per-run storage charge amortised over
the rows. At flash-lite's prices the first term is 2 × 2,100 × $0.03/M = **0.013¢ per row**
and the storage term is 0.0003¢; on luna the first term is 0.008¢, and on haiku 2 × 2,260 ×
$0.10/M = 0.045¢. Observed row costs, pooled over the three priming difficulties:

| | flash-lite few-shot | + ctx | Δ | luna few-shot | + ctx | Δ | haiku few-shot | + ctx | Δ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DriftScript, ¢/row | 0.233 | 0.264 | +0.031 (+13%) | 0.111 | 0.117 | +0.006 (+5%) | 0.743 | 0.591 | **−0.152 (−20%)** |
| Narsese, ¢/row | 0.153 | 0.166 | +0.013 (+8%) | 0.073 | 0.081 | +0.008 (+11%) | 0.550 | 0.438 | **−0.112 (−20%)** |

Three of the four Gemini and OpenAI deltas match the cache-hit term within rounding. The
fourth — flash-lite DriftScript — is larger because the reference lengthened its output
(351 → 390 tokens per call; 2 × 39 × $2.50/M ≈ 0.020¢), which accounts for the remainder.
Had the reference been sent uncached, the first term would be 2 × 2,100 × $0.30/M = 0.126¢
per row on flash-lite — ten times more, and a 54% increase in the DriftScript row cost
rather than 13%. Prompt caching is what makes the reference close to free; the cost model
below assumes it.

**On haiku the reference makes the run cheaper, and the reason is §2.9's cache minimum.**
The haiku deltas are negative because they pool three priming difficulties of which one —
easy — was never cached at level 1. Per priming difficulty, DriftScript costs 0.993 / 0.543 /
0.693¢ per row (easy / medium / hard) with examples alone and 0.453 / 0.582 / 0.736¢ with the
reference. The medium and hard deltas are +0.039 and +0.043¢ — the cache-hit term, as on the
other providers. The easy delta is −0.540¢: the 3.2K-token few-shot prefix is under the
model's 4,096-token minimum and was billed in full on all 180 calls, and adding 2.3K tokens
of reference put the prompt over the threshold and switched caching on. Narsese is the same
shape (0.777 → 0.343¢ on easy priming, +0.047 and +0.048¢ on the other two). Re-pricing the
two uncached runs *as if* they had cached — which is what they would cost on a model with a
lower minimum, or with a longer few-shot file — gives 0.554¢ and 0.394¢ per row, and the
pooled haiku deltas become +0.037¢ (+7%) and +0.044¢ (+11%): the cache-hit term, five times
flash-lite's because Anthropic's cached-read price is. Both readings are reported below.
The observed one is what this configuration costs on this model; the normalised one is
what the reference itself costs.

**Return.** Cost per correct row (strict) and per genuine derivation — the latter being the
number not inflated by silent Uncertains (§3.5):

| | few-shot | + predicate ctx | change |
|---|---:|---:|---:|
| flash-lite, Narsese, ¢ per correct | 1.53 | **0.53** | −66% |
| flash-lite, Narsese, ¢ per derivation | 4.14 | **1.87** | −55% |
| flash-lite, DriftScript, ¢ per correct | 0.53 | 0.66 | +25% |
| flash-lite, DriftScript, ¢ per derivation | 1.40 | 1.88 | +34% |
| luna, Narsese, ¢ per correct | 0.185 | 0.188 | +2% |
| luna, Narsese, ¢ per derivation | 0.39 | 0.44 | +13% |
| luna, DriftScript, ¢ per correct | 0.174 | 0.184 | +6% |
| luna, DriftScript, ¢ per derivation | 0.41 | 0.48 | +17% |
| haiku, Narsese, ¢ per correct — observed / cache-normalised | 1.22 / 0.87 | 0.95 | −22% / +8% |
| haiku, Narsese, ¢ per derivation — observed / normalised | 2.44 / 1.74 | 2.11 | −13% / +21% |
| haiku, DriftScript, ¢ per correct — observed / normalised | 1.46 / 1.09 | 1.08 | −26% / −1% |
| haiku, DriftScript, ¢ per derivation — observed / normalised | 3.86 / 2.88 | 2.53 | −34% / −12% |

On flash-lite Narsese, the reference buys 58 additional correct rows (of 270) for $0.035,
or **0.06¢ per additional correct row** — about a tenth of what a correct row costs on
average even after the reference is in place — and it does so by nearly tripling the number
of rows that reach the engine. On the two Gemini/OpenAI DriftScript arms and on luna Narsese
it buys nothing (−11, −2 and +9 correct rows, all within noise) and therefore raises the
cost per correct row by exactly its own overhead. Haiku splits the difference. Observed, the
reference lowers every haiku figure, but that is the cache minimum being cleared, not the
reference working. Normalised, it is a wash on DriftScript (+11 correct rows and +11
derivations for $0.10, so cost per correct is flat and cost per derivation falls 12%) and
overhead on Narsese (+3 correct rows for $0.12, so +8% per correct). The pattern across the
three models is the one §4.1 explains: the reference repairs errors of *knowledge*, the
return is proportional to how many of those the arm was making, and only flash-lite Narsese
was making enough for the repair to pay for itself outright.

**Against the alternatives.** The reference should be priced against the other two levers
available at the same decision point:

| Lever | from | to | Δ accuracy | Δ ¢/row | ¢ per correct after |
|---|---|---|---:|---:|---:|
| Add reference | flash-lite Narsese few-shot | flash-lite Narsese + ctx | +21.5 | +0.013 | 0.53 |
| Switch notation | flash-lite Narsese few-shot | flash-lite DriftScript few-shot | +34.1 | +0.080 | 0.53 |
| Switch model | flash-lite DriftScript few-shot | luna DriftScript few-shot | +20.0 | −0.122 | 0.17 |
| Switch model | flash-lite Narsese + ctx | luna Narsese few-shot | +8.1 | −0.093 | 0.19 |
| Switch provider | luna DriftScript few-shot | haiku DriftScript + ctx | −9.3 | +0.480 | 1.08 |

The first two rows arrive at the same cost per correct answer (0.53¢) by different routes —
Narsese with a grammar reference and DriftScript without one are, on this model, equally
efficient — and the third row dominates both: the model swap is cheaper *and* more
accurate, with a cost per correct answer a third of either. The third provider does not
pay: haiku's best arm is 9 points less accurate than luna's cheapest at five times the cost
per row and six times the cost per correct answer, because its list price is five times
luna's and nothing in its validity or derivation numbers earns that back. The reference is
therefore best understood as a fix for a weak model on the harder notation — where it is
remarkably cost-effective — as a cheap way of clearing a provider's cache minimum where a
short prompt would otherwise miss it, and as pure overhead everywhere else.

**What the model does not price.** Latency (flash-lite DriftScript calls slowed by 47% with
the larger prefix, haiku's by 140%, luna's by 3%); the Anthropic and OpenAI cache-write
premiums (§2.9); and the cost of the rows the pipeline cannot answer at all, which is the
same under every lever here. That
last point is the caveat on the whole table: at 20–30% derivation against 70–90% validity,
between half and two-thirds of every dollar spent is buying a valid program the engine then
does nothing with, and no lever in the grid changes that fraction.

### 4.3 Why do valid programs still yield no answer? `[TODO — highest value]`

This is the largest unexplained quantity in the paper, and the control makes it sharper:
94.4% valid against 1.1% answered means validity and derivability are close to independent.
§3.10 and §3.11 make it sharper still: neither a grammar reference nor a stronger model
moves the derivation rate conditional on validity, so whatever limits it is not a
transcription problem.

The leading hypothesis is **term-name drift**. In the LLM arms the context and question are
translated in two independent calls, with nothing tying the term chosen for a concept in
one to the term chosen in the other; the control has the same problem sentence to sentence,
which would explain why the arm with the *best* validity has the worst derivation rate. If
the question's terms never unify with any premise term, the engine has nothing to derive
from and correctly says nothing.

This is trivially measurable — compare the term sets of context and question translations
on rows that were valid but produced no answer — and should be done before anything else in
§4.6. If confirmed, the fix (a single combined call for the LLM arms; a shared term glossary
for the control) is cheap and testable. The control is the better test case, because it has
no prompt to confound the result.

Competing hypotheses worth separating: premises translated as unconnected facts with the
linking rule dropped; over-specific `ext-set` wrapping preventing unification; a cycle
budget too small for the derivation depth (§4.6 item 7 forecloses this one).

A systematic set of qualitative pairs — same row, all three arms, with engine traces — is
needed for this section to stand on its own; §3.3 gives one. The control's outputs are the
most informative here, since they are locally defensible and globally inert.

### 4.4 Threats to validity

**Statistical power.** 30 or 90 rows per configuration. Per-cell differences are not
significant, and only the pooled N=270 comparisons should be interpreted; the binomial
intervals in §3.10 are the normal approximation and per-cell intervals are `[TODO]`.

**Small models only, and the weakest of them for the main grid.** All three models are the
cheapest current model of their provider, chosen so that the cost comparison of §4.2 is
between price lists at one tier. §3.11 shows the effect size moves with capacity even
within that tier, and nothing here says what a frontier-tier model does with either
notation; larger models were not run to completion at both grounding levels and are
excluded rather than half-reported. The predicate-context result and the cost model rest on
three models from three providers, each at both levels — three price lists, three
tokenizers and, as §4.2 found, three caching rules.

**"Valid" means compiles.** There is no semantic comparison against the gold Narsese
anywhere in this work. A program can compile, execute, and be wrong — and precision on
answered rows (83–95% across models, on samples of 11 to 83) is the only evidence bearing
on this.

**The accuracy metric is weak on this distribution.** 42.2% of gold labels are Uncertain,
"no answer" maps to Uncertain, and 62% of correct answers are silence. This is why the
headline metrics are validity and derivation rate, and why §4.2 prices derivations as well
as correct rows.

**Asymmetric validation** (§2.3). Measured in §3.8 and found not to account for the gap,
but the two LLM arms are still not held to a literally identical standard.

**Unequal compiler coverage.** §3.9 shows ~32% of FOLIO DriftScript failures are constructs
the compiler lacks. A translation can fail because the *toolchain* is incomplete rather than
because the translator erred, and the two are only separable through the taxonomy.

**The control is modified.** §2.7 documents substantial changes to the released
implementation, including four capability additions absent from the original method. Its
numbers are an upper bound on that rule set, not a replication of published results, and the
comparison in §3.4 should be read accordingly. The direction of the modification is
favourable to the control, which strengthens rather than weakens the §3.4 conclusion.

**Decoding is not uniform across models.** The Gemini runs are greedy (`temperature=0.0`);
the OpenAI and Anthropic models reject the parameter. Cross-model comparisons in §3.11 and
§4.2 therefore compare a deterministic run against sampled ones.

**Costs are list prices.** §2.9's caveats apply: the runs may not have been billed, the
Anthropic and OpenAI cache-write premiums are omitted, the reference file is a different
token count on each provider's tokenizer, and on haiku the few-shot-easy baseline is an
uncached run because of that provider's cache minimum — which is why §4.2 reports the haiku
deltas both as observed and cache-normalised.

**Dataset origin.** NARS-Reasoning-v0.1 is synthetically generated (ProverGen), inheriting
the reference paper's caveat about templated language. FOLIO is human-authored and partly
addresses this — and the pipeline performs much worse on it.

**Out of scope.** We do not compare against translation routed through an intermediate
logical form. That is a separate axis from the one manipulated here — an intermediate stage
would apply to both notations equally — and no claim about it is made or implied.

### 4.5 Deliberately held out

**Fine-tuning.** Three Phi-2 LoRA experiments exist: direct NL→label classification
reproducing the released adapter (87.5% on the 200-row test split); DriftScript as the
*generation target*, compiled and executed for the answer (72.0%); and DriftScript as
*input augmentation* alongside NL, still classifying (87.0%, statistically tied with the
baseline). The shape of that result — symbolic generation costs ~15 points against direct
classification, and symbolic *input* neither helps nor hurts — is a natural second paper. It
is held out here to keep this paper a single controlled comparison.

Worth noting as calibration, though: 87.5% direct classification against 64.1% for the best
LLM arm here. The symbolic route is far behind end-to-end, and §2.8's 98.0% ceiling says the
deficit is translation, not reasoning.

### 4.6 Next steps, prioritised

1. **Run the term-drift diagnostic** (§4.3). Cheapest possible experiment; plausibly
   explains the majority of silent-engine rows, which is the largest unexplained quantity in
   the paper. Run it on the control first, where there is no prompt to confound it, then
   test the single-combined-call fix on the LLM arms.
2. **Scale to the full 200-row test split** with binomial CIs. The pooled validity gap will
   survive; most per-cell claims will not.
3. **Run a frontier-tier model at both grounding levels.** Every model here is a
   small-tier one; whether the predicate-context effect and the flat conditional derivation
   rate hold at the top of a provider's range is untested, and the cost comparison of §4.2
   has no data point above 1¢ per row.
4. **Semantic comparison against gold.** `NARS_Reasoning_v02_*.pkl` already carries gold
   DriftScript and nothing reads it. Even a structural comparison (term overlap, AST shape)
   would separate "compiles" from "means the right thing" — currently the largest blind spot.
5. **Implement `exist` and `iff` in the DriftScript compiler**, then re-run FOLIO. §3.9
   makes this a concrete, bounded piece of work that would convert a toolchain limit into a
   real measurement.
6. **A repair pass or constrained decoding for the transcription residue.** §4.1 argues the
   remaining DriftScript failures are bracket-counting slips no reference can fix; a
   bracket-balancing post-processor, or grammar-constrained decoding, is the direct test of
   that claim, and would put a price on the third tier the way §4.2 prices the second.
7. **Cycle-budget ablation** (20 / 100 / 500). The 98.0% gold reproduction at 20 cycles
   already argues the budget is sufficient for correct programs, but showing it forecloses
   the "you just needed more inference" objection.
8. **Instrument the DriftNARS parser** to report *why* a Narsese statement was rejected, so
   the 99.7% opaque family in §3.9 can be broken down and the level-2 Narsese residue
   classified the way the DriftScript residue is in §3.10.
9. **Sweep 20/50 shots.** The few-shot file, not the reference, dominates the cached prefix
   (§2.5); whether more examples buy anything at the reference's price is untested.
10. **Determiner negation and quantifier scope in the control** (§2.7). The two documented
    gaps most likely to matter on FOLIO.

---

## 5. References

- Wang, P. *Rigid Flexibility: The Logic of Intelligence* (2006); *Non-Axiomatic Logic*
  (2013).
- Hammer, P. & Lofthouse, T. *OpenNARS for Applications*. AGI 2020.
- Brady, S. *DriftScript: A Domain-Specific Language for Programming Non-Axiomatic Reasoning
  Agents*. arXiv:2604.00043, 2026.
- Gabriel, M. & Wang, P. *From Natural Language to Executable Narsese: A Neuro-Symbolic
  Benchmark and Pipeline for Reasoning with NARS*. arXiv:2604.18873, 2026.
- Juárez, A., Godoy-Calderón, S. & Calvo, H. *Non-Axiomatic Logic Modeling of English Texts
  for Knowledge Discovery and Commonsense Reasoning*. 2023.
- Isaev, P. & Hammer, P. *NARS-GPT: An Integrated Reasoning System for Natural Language*.
- Pan, L. et al. *Logic-LM: Empowering Large Language Models with Symbolic Solvers*.
- Qi, C. et al. *ProverGen / ProverQA*.
- Yang, Y. et al. *LogicLLaMA*.
- Zettlemoyer, L. & Collins, M. Semantic parsing to logical form.
- Bos, J. & Markert, K. Recognising textual entailment with logical inference.

---

## Appendix A — Reproducing every number

| Claim | Source |
|---|---|
| Ceiling 196/200 | `artifacts/nal_nlp_output/nars_reasoning_v01_ona_results_rows0-200_*.json` |
| Main grid, few-shot (§3.1, §3.2, §3.5, §3.6, §3.9, §3.11) | `artifacts/nars_reasoning_output/gemini-3.5-flash-lite/*_10_1_??.jsonl` |
| Predicate context, flash-lite (§3.2, §3.10, §3.12, §4.2) | `artifacts/nars_reasoning_output/gemini-3.5-flash-lite/20260914_*_10_2_?.jsonl` |
| gpt-5.6-luna, both levels (§3.2, §3.10, §3.11, §3.12, §4.2) | `artifacts/nars_reasoning_output/gpt-5.6-luna/` (runs of 2026-09-15) |
| claude-haiku-4-5, both levels (§3.2, §3.10, §3.11, §3.12, §4.2) | `artifacts/nars_reasoning_output/claude-haiku-4-5/` (level 2 runs of 2026-09-15, level 1 of 2026-09-17; the medium-priming DriftScript level-1 run exists twice and the later one is used) |
| Haiku's uncached few-shot-easy runs (§2.9, §4.2) | `claude-haiku-4-5/20260917_203636_driftscript_10_1_e_times.pkl` and its narsese sibling — `cached_content_token_count` is 0 on every call; the cache-normalised figures re-price those calls' prefix at the cache-hit rate |
| Per-model, per-level pooled statistics (§3.10–§3.12, §4.2) | `papers/paper_stats.py` — pooled over the `e`/`m`/`h` priming files (mixed excluded), latest file per configuration, scored by DriftNARS; a row whose Narsese has no DriftScript translation counts as not derived (§3.7) |
| Control arm (§3.4) | `artifacts/nars_reasoning_output/nl2narsese/` (runs of 2026-08-24) |
| Token counts and cost (§2.9, §4.2) | the `*_times.pkl` beside each run; prices from `dashboard/nars_timing_dashboard.py: PRICING` |
| Error taxonomy (§3.9, §3.10) | `dashboard/nars_reasoning_dashboard.py: normalize_error, error_kinds` |
| Engine agreement retraction (§3.7) | `*.jsonl.bak` beside the current run files |
| Validation asymmetry (§3.8) | re-run of failing blocks through `reasoning_eval.compare_narsese` |
| Predicate context file (§2.5) | `context/predicate_context_{driftscript,narsese}.yaml`, generated from `context/predicate_context.yaml` |
| Control modifications (§2.7) | `nl2narsese/translation/README.md` — full file-by-file account |

Interactive views of all runs: `python dashboard/nars_reasoning_dashboard.py --serve`
(outcomes) and `python dashboard/nars_timing_dashboard.py --serve` (tokens, latency, cost).

**Note on the control's provenance.** The control arm's numbers come from runs dated
2026-08-24, which post-date the disjunction fix described in §2.7. Earlier runs of the same
arm, before that fix, gave materially identical validity (94.4% both-valid) and a slightly
higher derivation rate (2/90); the conclusion of §3.4 is unchanged under either.

**Note on level-2 row counts.** Level-2 runs evaluate the 90-row full sample in one file per
few-shot difficulty and are split per eval difficulty by looking each row's `id` up in
`NARS_Reasoning_v03_test.pkl`; the level-1 main grid evaluated the same rows as nine 30-row
files. The FOLIO level-2 sample is 90 rows against 50 for level 1, so the two FOLIO
baselines in §3.12 differ.

## Appendix B — Figures to build `[TODO]`

- **Fig 1** — the two notations side by side on one statement, with the compiler arrow
  showing they terminate in the same object. Establishes the ablation is clean.
- **Fig 2** — §3.3's worked row in all representations. Draft prose exists; needs layout.
- **Fig 3** — validity vs reasoning depth, two diverging lines (§3.2), with the level-2 and
  other-model lines faint behind them. The money figure.
- **Fig 4** — validity against derivation rate, one point per arm and model, showing the
  control high on one axis and at zero on the other, and every LLM arm on a horizontal band
  at 20–30% derivation regardless of validity (§3.4, §3.11). This is the figure that makes
  the paper's main claim land.
- **Fig 5** — stacked outcome bars per configuration: neither valid / question only / both
  valid / both valid and answered correctly. `dashboard/nars_reasoning_dashboard.py` already
  renders exactly this decomposition and can be adapted directly.
- **Fig 6** — the cost model of §4.2: cost per correct answer against accuracy, one point per
  (model, notation, grounding), with the predicate-context arrows drawn from the few-shot
  point to the level-2 point. The flash-lite Narsese arrow is the only long one on the
  accuracy axis; haiku's two are long on the cost axis, and should be drawn twice — observed
  and cache-normalised — since the gap between the two drawings *is* §4.2's point about the
  cache minimum.
