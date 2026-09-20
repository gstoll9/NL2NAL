# Paper outline — **UNFINISHED DRAFT**

> Status: skeleton + results that already exist. Sections marked `[TODO]` have **no experiment
> behind them yet**. Numbers marked `[prelim]` come from n=30 samples on a single small model and
> should not be quoted as final. Target: arXiv preprint / workshop length.

**Working title:** *Dropping the Logic Layer: Direct Natural-Language-to-DriftScript Translation for
Executable NARS Reasoning*

Alternates: *Does a Readable Surface Syntax Help LLMs Write Narsese?* · *Skipping FOL: Single-Stage
Symbolic Translation for Non-Axiomatic Reasoning*

---

## 0. Abstract `[TODO — write last]`

Skeleton of the claim, to be filled once the full-test-split run exists:

> Translating natural language into Narsese is widely reported as difficult, and existing
> neuro-symbolic NARS pipelines route through first-order logic as an intermediate representation.
> We test whether a readable surface syntax removes the need for that intermediate stage. We compare
> two single-stage pipelines that differ *only* in the surface language the LLM emits — Narsese
> directly, or DriftScript, a Lisp-like DSL that compiles to the same Narsese — and execute both in
> two NARS engines against NARS-Reasoning-v0.1's gold labels. DriftScript produces substantially
> more executable programs (`[prelim]` 71.9% vs 53.7% of rows), and its advantage widens with
> reasoning depth. However, neither pipeline's end-to-end accuracy exceeds a majority-class
> baseline, and the gap to gold-Narsese execution (98.0%) remains almost entirely a translation gap.
> `[TODO: FOL-arm comparison; larger model; full test split]`

**Honesty constraint for the abstract:** the headline result is *translation validity and derivation
rate*, not accuracy. Do not write an abstract that implies an accuracy win.

---

## 1. Introduction

**1.1 The premise.** NL→Narsese is hard. Brady's DriftScript paper opens with exactly this
complaint about Narsese's *human* ergonomics — overloaded angle brackets, symbolic copulas, set
notation, operation prefixes, tense markers — and proposes a keyword-based S-expression language
that compiles to Narsese to fix it (`papers/DriftScript.pdf` §1).

**1.2 The hypothesis (stated falsifiably).** If Narsese's difficulty is substantially *notational*
rather than *conceptual*, then a language model asked to emit DriftScript instead of Narsese should
produce a higher rate of well-formed, executable programs from the same natural-language input, and
those programs should support the same conclusions. Readability was designed for humans; we test
whether it transfers to LLMs.

**1.3 Why this is a continuation of NARS-Reasoning-v0.1.** Gabriel & Wang
(`papers/NARS-Reasoning-v01.pdf`) define the pipeline

```
(c, q) --NL→FOL--> z_FOL --FOL→Narsese--> z_Nar --ONA--> ŷ
```

and validate every retained benchmark row by executing its gold Narsese in ONA. We keep their
dataset, their execution protocol, their frequency→label thresholds and their three-label space
unchanged, and **delete the FOL stage**, so the LLM emits the executable target directly. That makes
the surface language the only manipulated variable.

**1.4 Contributions.**

1. `[done]` A single-stage NL→executable-symbolic pipeline (`nars_reasoning_pipeline.py`) that emits
   either DriftScript or Narsese, validates by round-tripping into the other language, and executes
   the result in **two** engines (DriftNARS and ONA) under the reference paper's protocol.
2. `[done]` A controlled comparison of the two surface languages across a 16-cell grid of few-shot
   difficulty × evaluation difficulty × context-cache level.
3. `[done]` A negative result: without in-context examples, DriftScript generation fails completely
   (0/105 rows), because the language postdates the model's pretraining. The advantage is entirely
   conditional on in-context grounding.
4. `[partial]` Evidence that DriftScript's validity advantage **widens with reasoning depth**, where
   Narsese generation degrades sharply.
5. `[TODO]` A measured comparison against the FOL-mediated pipeline. **This is currently assumed,
   not measured** — see §11.1. The paper cannot claim "removing FOL is fine" until this exists.

---

## 2. Background

**2.1 NAL, NARS, Narsese.** Reasoning under the Assumption of Insufficient Knowledge and Resources;
term logic; every belief revisable; truth values as ⟨frequency, confidence⟩. NAL levels 1–9
(Brady §2.1 summarises 1–8 concisely). The three-label space {True, False, Uncertain} and why
Uncertain is a first-class outcome rather than a fallback (reference paper §4.3).

**2.2 DriftScript.** Lisp-like S-expressions with keyword operators (`inherit`, `similar`, `imply`,
`and`, `not`, `ext-set`, `product`, …), compiling to Narsese via a zero-dependency four-stage C99
compiler. Use Brady's own side-by-side example verbatim as the motivating figure:

```
Narsese:      <(light_on &/ <(*, {SELF}, switch) --> ^press>) =/> light_off>.
DriftScript:  (believe (predict (seq "light_on"
                                     (call ^press (ext-set "SELF") "switch"))
                                "light_off"))
```

Key point for §4: DriftScript is **not a competing logic**. It compiles to Narsese, so a valid
DriftScript program and its Narsese output are the same object to the engine. This is what makes
the comparison a clean surface-syntax ablation.

**2.3 Two engines.** ONA (OpenNARS for Applications) and DriftNARS, a stripped/refactored fork of
ONA that hosts the DriftScript compiler. Both expose a Narsese REPL over stdin/stdout. Running both
is not redundancy — §6.5 shows they diverge on LLM-emitted Narsese.

**2.4 NARS-Reasoning-v0.1.** 1,000 ProverQA-derived instances, difficulty-balanced (easy 1–2 steps,
medium 3–5, hard 6–9), 800/200 train/test, each row carrying NL context, NL question, gold FOL, gold
executable Narsese, and a gold label. Every retained row was filtered by executing its gold Narsese
in ONA and requiring agreement with the label.

**2.5 Related work.** LogicLLaMA and NL→FOL translation; Logic-LM's solver-as-verifier;
ProverGen/ProverQA; NARS-GPT's integration-oriented framing. Position this work as: same executable
evaluation philosophy, but asking a *representation-design* question rather than a
benchmark-construction or system-integration one.

---

## 3. Problem formulation

Reference pipeline (Gabriel & Wang):

```
(c, q) --NL→FOL--> z_FOL --compile--> z_Nar --ONA--> ŷ
```

Ablated pipeline (this work), for surface language `L ∈ {DriftScript, Narsese}`:

```
(c, q) --NL→L--> z_L --compile--> z_Nar --{DriftNARS, ONA}--> ŷ,   ŷ ∈ {True, False, Uncertain}
```

Because the DriftScript compiler is deterministic and total on valid input, both arms terminate in
the same representation. Any measured difference is attributable to how reliably the LLM can *write*
`L`, not to what `L` can express. State the shared-expressiveness assumption explicitly, and note
its limit: the two compilers cover overlapping but not identical subsets, which §9 revisits.

---

## 4. Method

**4.1 Per-row protocol.** Two Gemini calls per row — one for the context (premises), one for the
question — at `temperature=0.0` with a structured `response_schema` (`LogicOutput`, a single list of
statement strings, used for both languages).

**4.2 Validation as a round-trip.** DriftScript output is compiled by `DriftNARS-main/bin/driftscript`,
whose stdout *is* the Narsese; Narsese output is run through
`benchmarks/narsese_to_driftscript.translate`. Either way both representations of a row exist after
one call, which is what lets a single LLM call feed both engines. "Valid" throughout this paper means
*compiles*, not *is semantically correct* — a distinction §9 does not let the reader forget.

**4.3 Experimental grid.**

| Axis | Values | Note |
|---|---|---|
| Language `-l` | driftscript, narsese | the manipulated variable |
| Context cache `-c` | 0 none, 1 few-shot, 2 few-shot + cheat sheet | `-c 2` incomplete, see §11.7 |
| Shots `-s` | 10 (20/50 available, unused so far) | nested sets |
| Few-shot difficulty | easy / medium / hard / mixed | independent of ↓ |
| Eval difficulty | easy / medium / hard / mixed | |

Few-shot examples are drawn from the **train** split (no test leakage), rendered as flat
`user:`/`assistant:` transcripts. Each configuration evaluates 30 rows sampled with a fixed seed
from the 200-row test split.

**4.4 Execution and labelling.** Knowledge statements are submitted, then 20 inference cycles, then
the question. The final `Answer:` frequency maps to a label with the reference paper's fixed
thresholds: `f ≥ 0.50` → True, `f ≤ 0.05` → False, otherwise → Uncertain; **no answer → Uncertain**.
Thresholds and cycle budget are inherited unchanged so results are directly comparable to the
reference paper's own validation run.

**4.5 The ceiling.** Executing the dataset's *gold* Narsese under this identical protocol reproduces
**196/200 = 98.0%** agreement with gold labels (easy 99/100, medium 49/50, hard 48/50;
`benchmarks/run_ona_reasoning_eval.py`). Any shortfall below 98.0% under the same 20-cycle budget is
therefore a translation failure, not an engine resource bound. This is the single most useful number
in the paper and should appear in every accuracy table as the ceiling row.

---

## 5. Results `[prelim — n=30 per cell, gemini-3.5-flash-lite]`

### 5.1 Headline comparison (`-c 1`, 10-shot, pooled over all 9 difficulty pairs, N=270 per language)

| Metric | DriftScript | Narsese |
|---|---|---|
| Context translation compiles | **75.9%** | 55.9% |
| Question translation compiles | 94.4% | 92.6% |
| Both compile (row reaches an engine) | **71.9%** | 53.7% |
| Engine returned any answer | **20.0%** | 4.1% (DriftNARS) / 9.3% (ONA) |
| End-to-end accuracy | 44.1% | 10.7% (DN) / 25.9% (ONA) |
| Accuracy on gold True/False rows (N=156) | **28.8%** | 13.5% |
| Precision when the engine did answer | 83.3% (45/54) | 84.0% (21/25) |
| DriftNARS/ONA label agreement (rows reaching an engine) | 100% | 41.4% |
| *Majority-class baseline (always Uncertain)* | *42.2%* | *42.2%* |
| *Ceiling (gold Narsese, same protocol)* | *98.0%* | *98.0%* |

**Read this table in the right order.** DriftScript wins decisively on everything upstream of the
engine and on derivation rate. It does **not** win on end-to-end accuracy in any way that clears a
trivial baseline: 44.1% against a 42.2% always-Uncertain predictor. Present derivation rate and
answered-precision as the primary metrics and say why (§5.4).

### 5.2 Validity by reasoning depth — the most interesting result

| Eval difficulty | DriftScript ctx-valid | Narsese ctx-valid | gap |
|---|---|---|---|
| Easy | 81.1% | 71.1% | 10.0 pt |
| Medium | 75.6% | 54.4% | 21.2 pt |
| Hard | 71.1% | 42.2% | **28.9 pt** |

DriftScript degrades by 10 points from easy to hard; Narsese degrades by 29. The readability
hypothesis predicts exactly this shape: as premises acquire nesting, quantification and connectives,
Narsese's punctuation-dense encoding becomes harder to emit correctly, while S-expressions
degrade gracefully because nesting is the syntax's native structure. `[TODO: confirm at larger N —
this is the claim most worth being sure of.]`

### 5.3 Zero-shot is a clean negative result (`-c 0`)

| | rows | context compiles | both compile |
|---|---|---|---|
| DriftScript | 105 | **0** | 0 |
| Narsese | 60 | 6 | 3 |

Inspected `-c 0` DriftScript output is confident, fluent, and entirely invented — e.g.
`(-- (: Watson TraditionalAcademic))`, `(traditional Vincenzo)`, `(\/ x (= (Human x) ...))` — using
none of the actual keywords. DriftScript postdates the model's pretraining; Narsese does not, and
its residual 10% is presumably pretraining exposure. **The DriftScript advantage is entirely a
property of in-context grounding, not of the model knowing the language.** This is a genuine
limitation of the approach and should be reported as prominently as the positive result: a novel DSL
buys readability at the cost of zero prior familiarity.

### 5.4 Where the accuracy actually comes from

Exact decomposition of the correct rows:

| | DriftScript | Narsese (ONA) |
|---|---|---|
| Correct via a genuine derivation | 45 | 21 |
| Correct via engine silence → Uncertain | 74 | 49 |
| Correct among rows that never compiled | 0 | 0 |
| **Total correct / 270** | **119 (44.1%)** | **70 (25.9%)** |

Two structural facts fall out. First, **no gold-Uncertain row ever received an answer, in either
language** — every answered row had gold True or False (DriftScript 35 True / 19 False). The label
mapping is therefore behaving sensibly: the engine stays silent exactly when it should. But it also
means accuracy on this Uncertain-heavy distribution rewards silence, and 62% of DriftScript's
correct rows are silence.

Second, per-difficulty accuracy is at or below the majority-class baseline in **all six** language ×
difficulty cells (e.g. DriftScript easy 50.0% vs majority 53.3%). Say this plainly. The correct
conclusion is not "the pipeline works"; it is "the pipeline produces markedly more executable
structure, and executes it correctly when it fires (83%), but fires too rarely to beat a trivial
predictor."

**A metric choice that must be disclosed.** Rows whose translation failed to compile are currently
*skipped* and scored incorrect, whereas rows that compiled but drew no answer default to Uncertain.
These are treated inconsistently: both are "the system produced no derivation". Scoring failed
translations as Uncertain too — arguably the more faithful reading of the reference protocol —
would give DriftScript 159/270 (58.9%) and Narsese 135/270 (50.0%), both above the 42.2% baseline,
because 40 and 65 of the skipped rows respectively are gold-Uncertain. The paper should report
**both** conventions rather than silently picking the one that flatters, and should note that the
generous convention rewards translation failure, which is why it is not the headline.

### 5.5 The two engines disagree on LLM-emitted Narsese

DriftNARS and ONA agree on **100%** of DriftScript-derived rows and only **41.4%** of
Narsese-derived rows (10.7% vs 25.9% end-to-end). Compiler-produced Narsese is uniform; hand-emitted
Narsese lands in the region where the two implementations' parsers/control differ. Two readings, not
yet separable: (a) DriftScript's compiler normalises away engine-specific fragility, or (b) DriftNARS
is simply stricter, and single-engine evaluations of Narsese generation are unreliable. `[TODO:
diff the disagreeing rows to separate these.]`

### 5.6 Few-shot difficulty: a null result

Priming with easy/medium/hard examples yields DriftScript both-valid rates of 77% / 72% / 67% and
Narsese 50% / 49% / 62% — no monotone effect in either language at this N. Report it as null rather
than dropping it.

### 5.7 Model capacity `[prelim — old runs, easy/easy only, n=30]`

On `gemini-3.5-flash` (vs the `flash-lite` used for the grid): DriftScript 29/30 both-valid, 25/30
correct (83%); Narsese 22/30 both-valid, 21/30 correct (70%). The language ordering holds, but both
clear the 42% baseline comfortably and the gap narrows. **The main grid is capacity-limited**, and
the paper must say so rather than presenting flash-lite as the general case. See §11.3.

---

## 6. Analysis `[TODO — no experiment behind this section yet]`

Named slots to fill:

- **6.1 Error taxonomy of failed context translations** (24% for DriftScript, 44% for Narsese).
  Classify: unknown/invented operator, arity error, unbalanced parens, valid-but-unsupported
  construct, truncation. Needed to know whether the residual failures are fixable by prompting or
  are genuine expressiveness limits.
- **6.2 Why do 72–92% of *valid* programs still yield no answer?** Candidate causes: the question
  term never unifies with any premise term (naming drift between the two independent LLM calls);
  premises translated as unconnected facts with the linking rule dropped; over-specific `ext-set`
  wrapping. Since the two calls are independent, **term-name consistency between context and question
  is an obvious suspect and is trivially measurable** — do this first.
- **6.3 Qualitative pairs.** Same row, both languages, side by side, with the engine trace.

---

## 7. Discussion

What the evidence supports: a readable, keyword-based surface syntax measurably improves an LLM's
ability to emit executable symbolic programs, and the benefit grows with structural complexity.

What it does not yet support: that this improves *reasoning* outcomes; that removing the FOL stage is
harmless; that the effect survives at larger model scale.

The deeper tension worth writing honestly: DriftScript's advantage comes from in-context examples,
and the languages an LLM knows *natively* are the ones with mass in pretraining. A DSL designed for
human readability may win on structure but lose on familiarity — §5.3 is that trade-off in its
starkest form. This suggests the interesting long-run question is not "which notation" but "how much
in-context grounding does a novel notation need to beat a familiar bad one", which is measurable
along `-s`.

---

## 8. Threats to validity

- 30 rows per configuration; per-cell differences are not significant. Pooled N=270 comparisons are
  the only ones worth interpreting, and only with binomial CIs `[TODO]`.
- A single model family, and the weakest member of it for the main grid.
- "Valid" = compiles. There is **no semantic comparison against the gold `narsese`/`driftscript`
  columns anywhere in this work yet** — a program can compile, execute, and be wrong.
- The Uncertain-heavy label distribution combined with "no answer → Uncertain" makes accuracy a poor
  primary metric; the paper's own headline avoids it for this reason.
- Dataset is synthetic in origin (ProverGen), inheriting the reference paper's own caveat.
- Both compilers cover a subset of their language; a translation could fail because the *compiler*
  lacks a construct rather than the LLM erring.

---

## 9. Planned expansions `[future work — outlined, not claimed]`

**9.1 A non-LLM coverage bound.** `nl2narsese/` is an English-language rewrite of the Juárez et al.
Prolog reference implementation, fixing 7 sentence shapes that hang the original. It translates
1891/1943 sentences (97.3%) and fully translates 169/200 rows (84.5%) of this same test split —
but has **no reasoning evaluation**, only coverage. Wiring it into the execution harness would give a
rule-based ceiling on syntactic coverage to bracket the LLM results against, and would test whether
high coverage translates into derivable structure.

**9.2 Fine-tuning (the reference paper's "stage 2").** Three Phi-2 LoRA experiments already exist:
direct NL→label classification reproducing the released adapter (87.5%); DriftScript as the
*generation target*, compiled and executed for the answer (72.0%); and DriftScript as *input
augmentation* alongside NL, still classifying (87.0%, statistically tied with the baseline). The
shape of that result — symbolic generation costs ~15 points against direct classification, and
symbolic *input* neither helps nor hurts — is a natural second paper, and directly addresses the
reference paper's proposed `L = L_text + λL_exec` objective. Held out here to keep the present paper
a single controlled comparison.

---

## 10. Next steps, prioritized

1. **Add the FOL arm — highest priority.** The paper's framing is "we removed the FOL stage", but the
   FOL pipeline has never been run *in this setup*; the only comparison available is against the
   reference paper's numbers on a different model with a different prompt. Add `-l fol`
   (NL→FOL→Narsese, reusing the reference paper's compiler patterns) as a third arm. Until this
   exists, §1.4 contribution 5 stays `[TODO]` and the title's claim is unsupported.
2. **Change the primary metrics.** Report derivation rate (fraction of rows the engine answers) and
   answered-precision, with majority-class as an explicit floor and 98.0% as the ceiling, in every
   table. Keep end-to-end accuracy as a secondary number with the baseline printed beside it.
3. **Re-run the grid on a stronger model**, plus one non-Gemini model to show the effect is not
   provider-specific. §5.7 suggests the effect size moves with capacity, and a result that only holds
   on the weakest model is not a result about languages.
4. **Scale N to the full 200-row test split** instead of `sample(30, random_state=42)`, with binomial
   confidence intervals. The pooled validity gap will survive; most per-cell claims will not.
5. **Run the §6.2 diagnostic** — term-name consistency between the independent context and question
   calls. Cheapest possible experiment, and it plausibly explains the majority of the silent-engine
   rows. Consider a single combined call as the fix, and measure it.
6. **Semantic comparison against gold.** `NARS_Reasoning_v02_{train,test}.pkl` already carries
   `driftscript_knowledge`/`driftscript_question` and nothing reads them. Even a structural
   (term-overlap / AST-shape) comparison would separate "compiles" from "means the right thing".
7. **Complete the `-c 2` cells.** The `old/` runs hint the cheat sheet matters more than few-shot
   difficulty does (25/30 both-valid, 20/30 correct vs `-c 1`'s 20/30, 14/30) — and that would be a
   more useful finding than the null in §5.6. Also sweep `-s 20/50`, currently unused.
8. **Cycle-budget ablation** (20 / 100 / 500). Cheap, and it forecloses the "you just needed more
   inference" objection. The 98.0% gold reproduction at 20 cycles already argues the budget is
   sufficient for correct programs, but showing it is better than arguing it.
9. **Error taxonomy** (§6.1), once 4 and 5 are done and the failure population is large enough to
   classify meaningfully.

---

## 11. Figures and tables to build `[TODO]`

- **Fig 1** — the two pipelines side by side (reference: NL→FOL→Narsese; ours: NL→L→Narsese),
  with the deleted stage struck through.
- **Fig 2** — one worked row in all four representations: NL, gold Narsese, LLM DriftScript, compiled
  Narsese, plus the engine's answer. Mirror the reference paper's "Card 1" layout.
- **Fig 3** — validity vs reasoning depth, two lines diverging (§5.2). This is the paper's money
  figure.
- **Fig 4** — stacked outcome bars per configuration: neither valid / question only / both valid /
  both valid *and* answered correctly. The existing `nars_reasoning_dashboard.py` already renders
  exactly this decomposition and can be adapted.
- **Table 1** — the §5.1 comparison, with baseline and ceiling rows.
- **Table 2** — the grid: language × context level × difficulty pair.

## 12. References to pull

Wang (NAL, 2006/2013/2025) · Hammer & Lofthouse (ONA, AGI 2020) · Brady (DriftScript,
arXiv:2604.00043) · Gabriel & Wang (NARS-Reasoning-v0.1, arXiv:2604.18873) · Isaev & Hammer
(NARS-GPT) · Pan et al. (Logic-LM) · Qi et al. (ProverGen/ProverQA) · Yang et al. (LogicLLaMA) ·
Juárez, Godoy-Calderon & Calvo (2023) for §9.1 · Zettlemoyer & Collins, Bos & Markert for the
classical NL→logic lineage.
