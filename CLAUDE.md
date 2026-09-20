# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`wikiScraper` is the knowledge-acquisition pipeline: it scrapes Wikipedia
articles, sends each paragraph to Gemini to translate into **DriftScript** (a Lisp-like DSL for
Non-Axiomatic Logic / NARS), validates the output by compiling it with the `DriftNARS-main` engine, and
writes the validated statements to a fine-tuning-ready JSONL dataset.

`DriftNARS-main/` is a vendored copy of the DriftNARS reasoning engine (forked from OpenNARS for
Applications) — it has its own [CLAUDE.md](DriftNARS-main/CLAUDE.md) with full build/architecture docs for
that C99 codebase. Treat it as a dependency of this pipeline, not as code to modify casually: this repo
only calls into its compiled `driftscript` binary for validation.

## Setup

```bash
pip install -r requirements-pipeline.txt
```

Requires a `.env` file (loaded via `python-dotenv`) with:
- `GEMINI_API_KEY` — required; the pipeline scripts print a warning and disable the LLM client without it
- `GEMINI_MODEL` — optional, defaults to `gemini-3.5-flash`

DriftScript validation shells out to a compiled binary, so build the engine once before running any
pipeline script:

```bash
cd DriftNARS-main && make driftscript
```

This produces `DriftNARS-main/bin/driftscript`, which `wiki_driftscript_pipeline.py`'s `validate_driftscript()`
invokes as a subprocess for every generated statement batch.

## Running the pipeline

```bash
python wiki_driftscript_pipeline.py "<Wikipedia Topic>"        # synchronous, one Gemini call per paragraph
python wiki_driftscript_pipeline_batch.py "<Wikipedia Topic>"   # async, submits a Gemini Batch API job
```

Both scripts: fetch the article via `wikiScraper.full_parse_wikipedia`, filter out non-content sections
(See also, References, External links, etc.), build a Gemini context cache from
`papers/DriftScript.pdf` + `context/driftscript_cheatsheet.md` + the page's logic-object list,
then translate paragraph-by-paragraph (or submit a batch job).

There is no test suite or linter configured for the Python side; validate changes by running the pipeline
against a small Wikipedia topic end-to-end and checking `artifacts/driftscript_output/<Topic>/`.

## Architecture

The pipeline is a straight-line chain, not a framework — reading `wiki_driftscript_pipeline.py` top-to-bottom
tells the whole story, but the non-obvious parts are:

1. **`wikiScraper.py`** parses Wikipedia HTML into a DataFrame of `(headers, text, list, links,
   logic_objects)` rows, one per paragraph — merging a paragraph with an immediately-following list into a
   single row. `logic_objects` are Wikipedia-linked terms found in that paragraph/infobox; they seed the
   set of "existing logic objects" the LLM is told to reuse rather than invent duplicates for.
2. **Gemini context caching** (`setup_context_cache` in `wiki_driftscript_pipeline.py`) uploads the DriftScript
   reference PDF, cheat sheet, and the topic's logic-objects file once per topic and reuses the cache
   across all paragraph calls (state tracked in `.gemini_cache_state.json`) — this is required, not
   optional: `process_paragraph_with_llm` raises if no `cached_content_name` is available.
3. **Global logic-object tracking**: after each paragraph, new quoted strings in the LLM's DriftScript
   output are diffed against the running `all_logic_objects` set and folded back in, so later paragraphs'
   prompts see terms introduced by earlier ones.
4. **Validation loop**: every batch of DriftScript statements for a paragraph is piped as stdin into the
   compiled `bin/driftscript` binary. Pass/fail plus the compiler's stdout/stderr is recorded per-record in
   the output JSONL (`validation_passed`, `validation_error_message`) — failed statements are still written
   out, not discarded, so the JSONL doubles as a fine-tuning corpus for correcting bad translations.
5. **Rate limiting**: the synchronous pipeline enforces `RPM_LIMIT = 15` (4s between calls) and a hard cap
   of `MAX_DAILY_REQUESTS = 500`, halting mid-run rather than exceeding Gemini free-tier quota.
6. **Batch variant** (`wiki_driftscript_pipeline_batch.py`) skips per-paragraph validation and rate limiting
   entirely: it writes all prompts to `artifacts/driftscript_batch/<topic>_batch.jsonl`, uploads it, and
   polls `client.batches.get()` every 30s until the Gemini Batch API job finishes.

Output layout per topic in `artifacts/driftscript_output/<Topic>/`:
- `<Topic>_logicObjects_<timestamp>.txt` — snapshot of all logic objects (written before and after the run)
- `<Topic>_dataset_<timestamp>.jsonl` — fine-tuning records: `{messages: [user paragraph, assistant
  DriftScript], validation_passed, validation_error_message?}`
- `<Topic>_times_<timestamp>.json` — timing/usage metadata per Gemini call, for cost/latency tracking

`mcp/wikiMCP.py` is a separate, standalone FastMCP server exposing Selenium browser control (navigate,
click, type, snapshot) plus Wikipedia-specific flows (search → open first result → snapshot) as MCP tools,
per the "Automation-Ready Integration" tenet in the mission statement. It is not wired into
`wiki_driftscript_pipeline.py` — it's the piloting layer for future agent-driven scraping, run and installed
independently (see [mcp/README-MCP.md](mcp/README-MCP.md)). Note `mcp/` is gitignored, so it only exists
locally, not in version control.

`NER/`, and `artifacts/` (which holds `wikipedia_pages/`, `driftscript_batch/`,
`driftscript_output/`, `nal_nlp_output/`, and `nl2logic_output/`) are also gitignored — they hold local run
artifacts (raw HTML/pickled DataFrames per scraped page, batch job inputs, pipeline outputs), not source.

## NL2Logic: alternative FOL-based translation path

`NL2Logic-main/` is a vendored copy of [peng-gao-lab/nl2logic](https://github.com/peng-gao-lab/nl2logic)
(see [papers/NL2Logic.pdf](papers/NL2Logic.pdf) for the paper). It's a second, independent way
to get from natural language to validated DriftScript: instead of asking an LLM to emit DriftScript
directly (the `wiki_driftscript_pipeline.py` approach above), NL2Logic recursively parses one sentence at a
time into a strict First-Order Logic AST (`NL2Logic-main/ast_rl.py`: `Constant`, `Variable`,
`Relation{Adjective,IntransitiveVerb,TransitiveVerb,DitransitiveVerb}`, `BinaryOperator`, `UnaryOperator`,
`QuantifiedSentence`), then deterministically compiles that AST into target code — upstream only ships a
`convert_to_z3()` pass.

This repo adds a second, hand-written compilation pass — `driftscript_expr()` / `driftscript_term()` on
every AST node class, plus the module-level `to_driftscript(sentence)` helper — right alongside the
upstream `z3*_pass()` methods in `ast_rl.py`, so edit that file (not a separate wrapper) when the mapping
needs to change. The FOL → DriftScript mapping:

- Adjectives and intransitive verbs become NAL properties: `tall(Bob)` → `(inherit "Bob" "tall")`.
- Transitive verbs become binary relations via `product`: `love(Alice, Bob)` →
  `(inherit (product "Alice" "Bob") "love")`.
- Ditransitive verbs nest a second `product`, since DriftScript's is binary-only (NAL level 4): `give(John,
  Mary, book)` → `(inherit (product "John" (product "Mary" "book")) "give")`.
- `And`/`Or`/`Not` map straight to `(and ...)`/`(or ...)`/`(not ...)`; `If` → `(imply ...)`, `IfAndOnlyIf` →
  `(equiv ...)`. `OnlyIf` mirrors the upstream `z3expression_pass()`'s (reversed) `Implies(right, left)`
  rather than the more intuitive `Implies(left, right)`, to keep both backends' semantics consistent for
  the same AST.
- DriftScript has no explicit `∀`/`∃` syntax — quantification is carried by the variable sigil instead.
  `QuantifiedSentence.driftscript_expr()` threads a `var_scope` dict down the recursion so every occurrence
  of a `ForAll`-bound variable renders as `$x` (independent) and every `ThereExists`-bound one as `#x`
  (dependent).

`NL2Logic-main/pipeline.py` also gets a `GeminiWrapper` (not in upstream, which only supports
openai/ollama/vllm) so the FOL parser can share this project's `GEMINI_API_KEY`/`GEMINI_MODEL` instead of
needing a separate OpenAI key. Backend SDK imports in `pipeline.py` are lazy (moved inside each wrapper's
`__init__`/`generate`) specifically so picking one backend doesn't require installing the others.

`nl2logic_pipeline.py` (project root) is the test harness: for each input sentence it calls
`Pipeline.rephrase_and_parse()`, converts the resulting AST with `to_driftscript()`, and validates it by
reusing `wiki_driftscript_pipeline.validate_driftscript()` — the same compiled-binary check the Wikipedia
pipeline uses. Run it with `python nl2logic_pipeline.py "Some sentence." "Another one."` (no args uses a
small built-in demo set); results land in `artifacts/nl2logic_output/results_<timestamp>.json`. Since NL2Logic parses
one sentence at a time, this path is for testing/validating the FOL→DriftScript conversion itself, not for
bulk Wikipedia ingestion.

## english_nal_bridge.py: rule-based (non-LLM) translation path

`english_nal_bridge.py` translates via the paper authors' own reference implementation rather than a
from-scratch reimplementation of Juárez, Godoy-Calderon & Calvo (2023), "Non-Axiomatic Logic Modeling of
English Texts for Knowledge Discovery and Commonsense Reasoning" (see
[papers/NALExactTranslation.pdf](papers/NALExactTranslation.pdf)). `english-nal/` vendors their Prolog
implementation ([aosirisj/english-nal](https://github.com/aosirisj/english-nal)) plus its own runtime
dependencies (full Stanford Parser, a symlink to this repo's Stanford NER, and `wordnet-prolog`); this
module shells out to it and compiles its judgments first into DriftScript, then into raw Narsese via the
DriftNARS `driftscript` compiler binary (the same one `wiki_driftscript_pipeline.validate_driftscript()` uses —
its stdout on success *is* the compiled Narsese). `nal_nlp_pipeline.py` is the test harness (mirrors
`nl2logic_pipeline.py`); its default demo set is the paper's own 49 worked examples, labeled by dependency
case (`1a`, `7c`, `15d`, ...) for direct comparison against the article's stated expected output.

`nal_translation.py` is an earlier, from-scratch pure-Python port of a subset of the same rules (spaCy +
NLTK WordNet, no Prolog/Java dependency) — superseded by `english_nal_bridge.py` for fidelity to the
paper's actual translation behavior, but left in place as a lighter-weight alternative when SWI-Prolog/Java
aren't available.

### Setup

```bash
brew install swi-prolog                          # or your platform's SWI-Prolog package
pip install -r requirements-nal.txt
python -m spacy download en_core_web_md          # NL2Logic/nal_translation.py fallback path only
python -c "import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')"
```

`english-nal/` must additionally contain (not fetched by any script — see the vendoring note below):
- `traduccion/` — the `aosirisj/english-nal` repo itself, cloned and renamed
- `stanford-parser-full-2020-11-17/` — the **full** Stanford Parser 4.2.0 package (different from, and
  larger than, the Stanford NER package already vendored at `NER/stanford-ner-2020-11-17/`), with
  `englishPCFG.ser.gz` extracted from `stanford-parser-4.2.0-models.jar` into that directory's root
- `stanford-ner-4.2.0/stanford-ner-2020-11-17` — a symlink to `../../NER/stanford-ner-2020-11-17` (avoids
  vendoring a second ~173MB copy)
- `wordnet-prolog-master/` — [ekaf/wordnet-prolog](https://github.com/ekaf/wordnet-prolog) (branch
  `WNprolog-3.1`), cloned and renamed
- Three small JAXB compatibility jars in `NER/stanford-ner-2020-11-17/lib/` (`jaxb-api-2.3.1.jar`,
  `jaxb-runtime-2.3.1.jar` renamed `jaxb-impl-2.3.1.jar`, `istack-commons-runtime-3.0.7.jar`) — Java 11+
  removed `javax.xml.bind`, which Stanford's `NERClassifierCombiner` needs transitively via its bundled
  SUTime/JollyDayHoliday library

No `.env`/API key needed for this path.

### Architecture

- `english-nal/translate_server.pl` is a persistent SWI-Prolog process (started lazily, kept alive across
  calls) that loads WordNet's ~810K Prolog facts once, then reads one sentence per stdin line and writes
  its judgments as compact single-line JSON (`english-nal/to_driftscript.pl`) followed by a `###END###`/
  `###ERROR###` sentinel. A persistent process is required — `english-nal`'s own code was only ever
  designed for one sentence per fresh `swipl` invocation, and reloading WordNet per sentence would make
  even the demo set impractically slow.
- **english-nal accumulates state across sentences with no retract anywhere in its own code**
  (`juicio/2`, `entidades/1`, `lema/2` all grow via `assert`/`consult` and are never cleared) — running many
  sentences in one persistent process without intervention both leaks stale judgments into later sentences
  and gets slower with each sentence (reprocessing every previous sentence's words too). `translate_server.pl`'s
  `reset_state/0` retracts all three back to a fresh-process baseline after each sentence.
- **Two hardcoded absolute paths from the original author's machine** (`/home/alejandra/...` in
  `ner.pl`/`arbol.pl`) were patched to use `working_directory/2` instead, matching the CWD-relative
  convention the rest of their code already uses.
- Judgment arguments are almost entirely **flat string atoms** built via `atomic_list_concat`, not nested
  Prolog terms (see `english_nal_bridge.py`'s module docstring for the small sub-grammar this implies) —
  except embedded clauses (e.g. case 7a/b's oblique modifier, "They will arrive in Boston"), which nest a
  genuine `inheritance/2` compound as a list element. `to_driftscript.pl`/`english_nal_bridge.py` both
  handle this recursively.
- **A handful of grammatically complex sentences hang indefinitely** somewhere in english-nal's own Prolog
  (observed at ~0% CPU — a real stall, not slow WordNet/Java work): case 8c (expletive with no oblique
  modifier), 9c/9d (concession/condition adverbial clauses), 12a (appositional modifier), 14a/14b (clausal
  modifier of a noun), and 15d (superlative) — all involving more elaborate structure than the rest. Not
  root-caused, since the point of vendoring english-nal is to use it as-is rather than rewrite it. Confirmed
  as genuine non-termination rather than merely slow: the same 7 sentences still hang at the full timeout
  even after raising `TRANSLATE_TIMEOUT_SECONDS` from 45s to 300s (nearly 7×) — none completed in the extra
  time. `english_nal_bridge.py` bounds each sentence via a background reader thread (plain `select()` on the
  pipe isn't sufficient — a buffered `readline()` can still block past the `select()` check mid-line) and
  restarts the server on timeout so one bad sentence can't wedge a batch. 42/49 of the paper's own worked
  examples currently succeed, regardless of which timeout value is configured — see `nl2narsese/` below for
  a fixed rewrite that resolves the remaining 7.
- The paper's own five NAL copulas and pre-defined four-term relation map onto DriftScript's existing
  primitives — notably, DriftScript's own `instance` builtin (`|->`) is **not** used for the paper's
  Instance/Property/Instance-property copulas: in the underlying DriftNARS engine `|->` is a distinct
  "continuous property" copula (numeric/sensor values), unrelated to the paper's set-theoretic Instance
  notion. The faithful equivalent is built from `inherit` + `ext-set`/`int-set` instead (e.g.
  `{S} --> [P]` → `(inherit (ext-set S) (int-set P))`).

## nl2narsese: fixed, English-language rewrite of english-nal

`nl2narsese/` is a fully independent, English-language rewrite of `english-nal/traduccion/`'s own Prolog
source (predicate names, variable names, comments, filenames — not just prose), created to fix the 7
sentences that hang `english_nal_bridge.py` indefinitely (see above) without touching the vendored Spanish
original at all. `nl2narsese/translation/README.md` has the full file-by-file provenance and a detailed
account of every fix applied — including one (dropping `find_dep/4`'s dead fallback branch) that looked
like an obvious bug fix but empirically broke 25 of the 42 previously-passing sentences and was reverted.
Read that file before touching anything under `translation/`.

`nl2narsese/bridge.py` is the drop-in Python interface (`translate_sentence`, `translate_sentence_to_narsese`,
`TranslationError`), mirroring `english_nal_bridge.py`'s API and reusing its term-parsing/DriftScript
compilation functions directly rather than duplicating them. It is not yet wired into `nal_nlp_pipeline.py`
or the benchmark notebook — both still exercise `english_nal_bridge.py` only.

### Setup

Needs the same SWI-Prolog + `english-nal/` vendoring as `english_nal_bridge.py` above, plus three symlinks
(gitignored, not fetched by any script) so `nl2narsese/` can reference `english-nal/`'s large third-party
resources instead of duplicating them:

```bash
cd nl2narsese
ln -s ../english-nal/stanford-parser-full-2020-11-17 stanford-parser-full-2020-11-17
ln -s ../english-nal/stanford-ner-4.2.0 stanford-ner-4.2.0
ln -s ../english-nal/wordnet-prolog-master wordnet-prolog-master
```

### Running

```bash
cd nl2narsese
python run_regression.py --cases 8c,9c,9d,12a,14a,14b,15d   # the 7 previously-hanging cases
python run_regression.py --full                              # all 49 DEFAULT_SENTENCES vs baseline_results.json
```

Each `.pl` edit under `translation/` only takes effect in a freshly started `swipl` process (Prolog consults
its source at process startup), so `run_regression.py` always starts its own fresh `translation_server.pl`
subprocess — there is no persistent dev-loop process to restart by hand between edits.

### Architecture

- `translation_server.pl` (adapted from `english-nal/translate_server.pl`) wraps `create_judgments/1` (pure
  Prolog logic, no I/O) in `call_with_time_limit/2` as a safety net, distinguishing
  `###ERROR### TIME_LIMIT_EXCEEDED` from other failures — not currently known to trigger on any of the 49
  `DEFAULT_SENTENCES`.
- **`working_directory(_, '..')` doesn't undo a `chdir` through a symlink**: `wordnet-prolog-master` is a
  symlink, so `working_directory(_, 'wordnet-prolog-master')` follows it and `getcwd()` afterwards returns
  the physical path under `english-nal/`, not the logical `nl2narsese/wordnet-prolog-master` — a bare
  `working_directory(_, '..')` (what `english-nal/translate_server.pl` uses safely, since its
  `wordnet-prolog-master` is a real directory, not a symlink) then lands one level too high, silently
  breaking every relative-CWD `:- include/1` downstream. `translation_server.pl` captures the absolute CWD
  before entering and restores it explicitly instead of relying on `'..'`.
- `nl2narsese/bridge.py`'s `judgment_to_driftscript` handles one judgment shape
  `english_nal_bridge.judgment_to_driftscript` doesn't: `{"antecedent": {...}, "consequent": {...}, "freq":
  F, "conf": C}`, compiled to DriftScript's `(imply ...)` connector. This comes from `advcl/3`'s fallback
  clause for adverbial clauses (concession, condition) that translate to a genuine NAL implication between
  two embedded clauses rather than a single inheritance judgment — real output, not a bug, but a wire shape
  the original `{"subject", "predicate"}` JSON protocol was never built to carry.

## Benchmarks

`benchmarks/` holds exploratory notebooks and scripts for evaluating NARS/DriftNARS-style reasoning against
published QA datasets. `benchmarks/triviaqa-rc/` is gitignored (not fetched by any script) — download it
yourself:

```bash
curl -L -o triviaqa-rc.tar.gz https://nlp.cs.washington.edu/triviaqa/data/triviaqa-rc.tar.gz
mkdir -p benchmarks && tar -xzf triviaqa-rc.tar.gz -C benchmarks
```

Or browse to [nlp.cs.washington.edu/triviaqa](https://nlp.cs.washington.edu/triviaqa/) for the dataset page
(licensing, format docs, other splits). Extract so the layout is `benchmarks/triviaqa-rc/{qa,evidence}/...`.

### NARS-Reasoning-v0.1: english-nal / nl2narsese translation coverage

`benchmarks/nars_reasoning_eval.py` evaluates a rule-based translation backend (`english_nal_bridge.py` or
`nl2narsese/bridge.py`) against [MinaGabriel/NARS-Reasoning-v0.1](https://huggingface.co/datasets/MinaGabriel/NARS-Reasoning-v0.1)
(a HuggingFace dataset, not vendored — `load_test_split()` fetches its 200-row test split on demand via
`pd.read_parquet("hf://datasets/...")`, no separate download step). Each row's `context` (premise
sentences) and `question` (an embedded yes/no/uncertain question, with a fixed framing preamble stripped)
are split into individual sentences with NLTK, since both backends translate one sentence at a time, then
each is run through the backend and its DriftScript + compiled Narsese (or the failure) is recorded
alongside the dataset's own hand-written `narsese` reference column. This measures **translation
coverage** (does the backend produce valid DriftScript/Narsese at all), not semantic accuracy against the
reference column — that would need a NAL-aware comparison, not a string diff, and is out of scope.

`benchmarks/run_nars_reasoning_eval.py` is the CLI runner:

```bash
cd benchmarks
python run_nars_reasoning_eval.py --backend nl2narsese --limit 50            # first 50 rows
python run_nars_reasoning_eval.py --backend nl2narsese --start 50 --limit 150  # continue from row 50
python run_nars_reasoning_eval.py --backend english_nal --limit 50           # original vendored backend
```

Each sentence costs a few seconds (Stanford Parser/NER Java subprocess startup, not amortized across
sentences the way WordNet's one-time load is) — a full 200-row run takes on the order of hours, not
minutes. Results (per-sentence `sentence`/`driftscript`/`narsese`/`passed`, per-row `reference_narsese`,
and a `summary` with counts and timing) land in `artifacts/nal_nlp_output/nars_reasoning_v01_<backend>_results_rows<start>-<end>_<timestamp>.json`
(gitignored, like every other `artifacts/` output). On the full 200-row test set, the `nl2narsese` backend
translates 1891/1943 sentences (97.3%) and fully translates 169/200 rows (84.5%); `benchmarks/english-nal_evaluation.ipynb`
runs the same style of evaluation notebook-interactively against the original `english_nal_bridge.py`
backend (lower coverage — see its own 42/49 `DEFAULT_SENTENCES` figure above — since it still hangs on the
7 sentence shapes `nl2narsese` fixes).

### NARS-Reasoning-v0.1: ONA execution-based validation

`OpenNARS-for-Applications/` is a vendored, unmodified clone of the upstream
[opennars/OpenNARS-for-Applications](https://github.com/opennars/OpenNARS-for-Applications) engine (ONA) —
committed like `DriftNARS-main` (only its own build artifacts are gitignored via its own `.gitignore`, not
the source). It's kept separate from `DriftNARS-main` (a stripped/refactored fork of ONA) specifically
because the NARS-Reasoning-v0.1 paper ([papers/NARS-Reasoning-v01.pdf](papers/NARS-Reasoning-v01.pdf),
Gabriel & Wang) validated every retained dataset row by executing its own ground-truth Narsese in upstream
ONA, and reproducing that requires the same reference implementation, not a derivative. Build it once with
`cd OpenNARS-for-Applications && ./build.sh`, producing `./NAR` (`./NAR shell` is the Narsese REPL over
stdin/stdout — same protocol convention as `DriftNARS-main`'s `bin/driftnars shell`, since both trace back
to the same shell implementation).

The paper's Section 6 validation protocol — pipe the knowledge statements into `NAR shell`, run 20
inference cycles, ask the question, map the returned answer's frequency to a label with the paper's fixed
thresholds (`>=0.50` -> True, `<=0.05` -> False, otherwise or no answer -> Uncertain) — is implemented once,
as `reasoning_eval.ona_eval`, and used in two places: `reasoning_pipeline.py` scores LLM translations with
it, and `benchmarks/NARS_Reasoning_v02.py` runs it over the dataset's own (repaired) ground-truth Narsese to
derive the `answer` column (see *Dataset* under `nars_reasoning_pipeline.py` below for what that changed).
The earlier standalone runner (`benchmarks/{run_,}ona_reasoning_eval.py`) is gone; against the v01 labels it
reproduced 196/200 on the test split (easy 99/100, medium 49/50, hard 48/50), and those 4 residual rows —
ONA's inference being resource-bounded and priority-order-sensitive, not a protocol bug — are exactly the
test rows whose label v02 now carries as the engine's verdict. ONA is a fast native binary (~0.2s/row), so
the full v02 rebuild of 1,000 rows through both engines takes a few minutes.

## nars_reasoning_pipeline.py: LLM translation → dual-engine reasoning evaluation

`nars_reasoning_pipeline.py` (project root) is the current main experiment, and the only path that closes
the loop end-to-end: Gemini translates each dataset row's natural-language context and question into
DriftScript **or** Narsese, the translation is compiled/validated, and the result is then *executed* in
both reasoning engines (DriftNARS and ONA) and scored against the row's gold `answer`. Everything above it
in this file stops at "does the translation parse"; this one asks "does the translation still support the
right conclusion".

It is a single straight-line script (no functions to call from elsewhere) — the module-level `argparse`
block runs at import time, so importing it from a notebook parses `sys.argv`.

### Dataset

Three generations of pickles in `benchmarks/NARS-Reasoning/`, each derived from the previous one (all
gitignored — rebuild with the v01 notebook, which chains the other two):

- **v01** (`NARS_Reasoning_v01_{train,test}.pkl`, cell 0 of `benchmarks/NARS_Reasoning_v01.ipynb`): the
  HuggingFace parquet plus cleaning — sentence splits, the question with its fixed preamble stripped
  (`question_raw`), and the `narsese` blob split into `narsese_knowledge` (list) / `narsese_question`.
- **v02** (`NARS_Reasoning_v02_{train,test}.pkl`, `benchmarks/NARS_Reasoning_v02.py`, run from
  `benchmarks/`, needs both engines built): the working version. Three things change relative to v01:
  1. `narsese_knowledge`/`narsese_question` hold the **repaired** Narsese (`narsese_repair.correct_narsese`
     on every statement — 6,751 of 15,510 train statements and 1,438 of 3,436 test statements change;
     the raw v01 text stays in the untouched `narsese` column). The dataset's Narsese was LLM-generated and
     never checked against a parser: 45.6% of statements have unbalanced `<`/`>`, and 2.5% write
     conjunction operands without brackets, `(A --> B && C --> D)`, which both DriftNARS and ONA silently
     parse as just the first conjunct — "if A and B then C" executes as "if A then C".
  2. `driftscript_knowledge`/`driftscript_question`, compiled from the repaired Narsese by
     `benchmarks/narsese_to_driftscript.py` (0 uncorrectable in either split).
  3. **Re-derived gold labels.** The paper (Section 6) retained a row only when executing its Narsese in
     ONA — knowledge, 20 cycles, question, frequency thresholded `>=0.50` True / `<=0.05` False / else
     Uncertain — reproduced the FOL-derived label; that check ran on the *unrepaired* Narsese. v02 re-runs
     the same protocol (`reasoning_eval.ona_eval`) on the repaired Narsese and its verdict is `answer`; the
     v01 label is kept as `answer_v01`, `answer_changed` flags the difference, and `ona_freq` is the raw
     frequency. `driftnars_label`/`driftnars_freq` record what DriftNARS makes of the same row's
     DriftScript — the ceiling for any DriftNARS-scored translation of that row — but do not feed `answer`,
     since the paper's protocol is ONA's. Result: **the repair changes no label** (the paper's filter had
     already removed every row where the dropped conjunct mattered, which is exactly what makes it
     invisible in the retained rows); the rows that do change are the ones ONA never reproduced — 23/800
     train (17 hard), 4/200 test (`test_64`, `test_127`, `test_179` False→Uncertain at frequencies
     0.17–0.39, `test_196` False→True at 1.0) — and DriftNARS agrees with ONA on every one of them, so
     the new labels are the engines' consistent verdict rather than one engine's noise. The old 196/200
     ONA-agreement figure is therefore 200/200 against `answer` by construction, and the interesting number
     going forward is `answer_changed`.
- **v03** (`NARS_Reasoning_v03_test.pkl`, written at the end of `NARS_Reasoning_v02.py` and again by the
  notebook's `evalSetNARS`): the fixed 90-row evaluation sample `reasoning_pipeline.py` actually reads —
  30 easy + 30 medium + 30 hard from v02_test, `random_state=42`. Two of its rows changed label
  (`test_127`, `test_196`). It carries every v02 column, so `answer_v01` is available for re-scoring.

Every run under `artifacts/nars_reasoning_output/` records the `answer` it was scored against inside its
JSONL, so runs written before 2026-09-14 hold the v01 label on those rows; the dashboards read the label
from the JSONL, not the pickle, and are not retroactively affected. `phi2/` also trained and evaluated
against the v01 `answer` (see its README's numbers).

The pipeline reads only `id`/`answer`/`context`/`question_raw`/`difficulty`; the ground-truth
`narsese`/`driftscript` columns are deliberately *not* read — they are the reference the LLM is being
measured against, and comparing to them is a separate (unbuilt) step.

### CLI

```bash
python nars_reasoning_pipeline.py -l driftscript -c 2 -s 10 -m gemini-3.5-flash-lite -d em
```

| Flag | Values | Meaning |
|------|--------|---------|
| `-l/--language` | `driftscript` (default), `narsese`, `fol` | Target language the LLM emits. Also selects which few-shot/cheat-sheet files are cached. `fol` is the reference paper's two-stage arm (see *The FOL arm* below) and has no predicate context, so `-l fol -c 2` is rejected. |
| `-c/--context_cache` | `0` (default), `1`, `2` | How much reference material goes into the Gemini context cache: `0` none, `1` few-shot examples only, `2` few-shot examples + the language's cheat sheet. |
| `-s/--shots` | `10` (default), `20`, `50` | Number of few-shot examples. |
| `-m/--model` | any Gemini model id (default `gemini-3.5-flash-lite`) | Also becomes the output subdirectory name. |
| `-d/--difficulty` | two letters from `e`/`m`/`h`/`x` (default `ee`) | **First** letter = difficulty of the few-shot examples, **second** = difficulty of the rows evaluated. `x` = mixed (10 easy + 10 medium + 10 hard). |

The two-letter `--difficulty` is the point of the whole grid: `-d hm` means "prime with *hard* examples,
test on *medium* rows", so few-shot difficulty and test difficulty are varied independently. The 16 pairs
are generated by `itertools.product`, so every combination is accepted.

Each run evaluates 30 rows (`test_eval.sample(30, random_state=42)`, hardcoded) = 60 Gemini calls.

### Few-shot corpus

`context/fewshot/FewShot_{easy|medium|hard|mixed}_{10|20|50}_{driftscript|narsese|fol}.txt`, generated by
cell 1 of `context/create_context.ipynb` from the v02 **train** split (so there's no test leakage),
each as a flat `user:` / `assistant:` transcript of context+question pairs. The sets are nested — the
20-shot file is the 10-shot file plus 10 more — so a bigger `-s` is strictly more context, not a different
sample. `context/nars_reasoning_fewshot/` holds the older, undifferentiated `FewShot{N}_{lang}.txt` files
(no difficulty dimension) and is superseded by `context/fewshot/`.

The FOL files come from the dataset's own `fol_joined`/`conclusion_fol` columns — the gold FOL its
Narsese was compiled from — with the per-premise `fact3:`/`rule1:` labels stripped (a dataset artifact,
not FOL; `fol_to_narsese.normalize` does the same on the way in), so the model learns bare formulas as
it does for the other two languages. All three languages sample the same rows (`random_state=42`), so a
10-shot FOL file and a 10-shot Narsese file show the model the same 10 problems. The prompt line names
the language with `language.capitalize()` for the two older languages and "first-order logic" for FOL;
that leaves the existing DriftScript files reading "Driftscript" where the live prompt says
"DriftScript" — a pre-existing case mismatch kept so regenerating leaves those files byte-identical.

The Narsese side is passed through `benchmarks/narsese_repair.correct_narsese` on the way out. The
dataset's own Narsese was never validated by a parser (see *Dataset* above), and the few-shots built from
the raw column taught the model two things that fail at execution time: unbalanced `<`/`>`, and
`(A --> B && C --> D)` conjunction operands without their own brackets — which **both engines silently
parse as just the first conjunct**, so "if A and B then C" became "if A then C". With the repair, every one
of the 6,099 Narsese statements across the 12 files is ingested by `driftnars shell` exactly as written
(before: 56%). v02 already stores the repaired Narsese, so the call is a no-op there; it stays so the cell
is also correct against an older pickle. Regenerating is deterministic (`random_state=42` throughout) —
the DriftScript files are byte-identical before and after, so a diff of `context/fewshot/` shows only the
repairs.

Applying the repair to *every* statement (rather than only to ones that had already failed to parse, as
`NARS_Reasoning_v02.py` originally did) exposed a bug in it: its pattern-1 test, `startswith("<<") and
not endswith(">>")`, also matched the perfectly balanced `<<A> ==> (-- <B>)>.` and appended a `>`. Both
bracket fixes are now gated on `bracket_imbalance()` actually being non-zero; the recovery numbers on the
v01 splits are unchanged (train 8759 direct / 6751 recovered / 0 uncorrectable; test 1998 / 1438 / 0).

#### Predicate context (`-c 2`)

The `-c 2` reference document is `context/predicate_context_{language}.yaml`, generated by cell 5 of
`context/create_context.ipynb` from the single source `context/predicate_context.yaml`. Every entry in the
source carries a `narsese_*` and a `driftscript_*` variant (`_syntax`, `_rules`); the generator keeps only
the target language's variant, renamed without the prefix, so **anything added to the source must come in
both**. Cell 5 asserts that no other-language key leaks through. The earlier generator renamed *both*
variants to `syntax` in a fixed order, so the DriftScript one always won and `predicate_context_narsese.yaml`
was byte-identical to the DriftScript file — a `narsese -c 2` run was handed a "Narsese" reference that
contained only DriftScript, and 45/65 contexts (64/65 questions) came back as DriftScript.

The file opens with a `grammar.rules` list — one per language, verified against the engines rather than
the NAL literature (`bin/driftnars shell`, `bin/driftscript`, ONA `NAR shell`), and stating the form the
engine *echoes back unchanged*, since that is what `validate_narsese` compares against. The non-obvious
ones: `&&`/`||`/`*`/`&`/`|`/`-`/`~` are strictly binary in both engines and a third operand is dropped
without an error (nest instead); infix `(a * b)` not prefix `(*, a, b)` (accepted, but echoed as infix and
so counted as rewritten); atoms are truncated to 31 characters (`ATOMIC_TERM_LEN_MAX 32`); Narsese
judgments must end in `.` and questions in `?` — a statement without punctuation is a parse error in
driftnars; `!` (goals) is rejected as "Eternal goals are not supported"; two sentences on one line keep
only the first; `$x` is accepted but renumbered to `$1` (so the rules prescribe numbered variables); and
`<<A> ==> <B>>.` — the double `<<` — is *correct* Narsese, the outer bracket opening the implication and
the inner one its antecedent (what goes wrong in practice is the closing side, one `>` too many or too
few). `context/{driftscript,narsese}_cheatsheet.md` are the older prose cheat sheets and are no longer
what `-c 2` uploads.

### Flow per row

1. **Context cache** (`setup_context_cache`, once per run, TTL 1200s) uploads the selected reference files
   under a language-specific system instruction, and stores the cache id in `.gemini_cache_state.json`
   keyed by `run_name` (`nars_reasoning_pipeline_{language}_{shots}_{context_cache}_{difficulty}_{model}`),
   so re-running the same config within the TTL reuses the server-side cache instead of re-uploading.
   The key includes the model because a Gemini cache is bound to the model that created it.
2. Two `translation_prompt()` calls per row — one for the context, one for the question — both at
   `temperature=0.0` with a `response_schema` of `LogicOutput`. **The schema is part of the prompt**: the
   model sees the field name and description. In `reasoning_pipeline.py` the field is `statements` and its
   description is picked per `--language` (`OUTPUT_DESCRIPTIONS`; the Narsese one says each sentence ends
   in `.` or `?`). The older pipelines named it `driftscript` and described it as "DriftScript statements"
   regardless of language, and narsese runs paid for it twice: contexts came back either as DriftScript or
   as Narsese with the terminal punctuation dropped (DriftScript has none), which driftnars rejects
   outright — the reason narsese context validation sat at 0–16/30 across the August runs while questions,
   which still got their `?`, passed ~80%. The language system prompt is likewise built once at module
   level and sent on every call — baked into the cache when there is one, passed as `system_prompt` to
   `llm.prompt()` when there isn't — where before it only existed alongside the cache, so a `-c 0` run had
   no language signal beyond the user prompt (both `narsese_10_0` runs scored 0/30 on contexts).
3. **Validation** (`validate_output`) round-trips the output into the *other* language:
   `driftscript` output goes through `bin/driftscript` (its stdout is the compiled Narsese);
   `narsese` output is first fed to `bin/driftnars shell` by `reasoning_eval.validate_narsese`, which
   passes only if every statement comes back on an `Input:` echo line matching what was sent — driftnars
   drops unparseable statements and silently rewrites others without setting stderr, so the echo is the
   only evidence of what went in — and then translated with `benchmarks/narsese_to_driftscript.translate`
   as a best-effort step (only DriftNARS scoring needs it). `normalize_narsese` truncates atoms to 31
   characters on both sides before comparing, because both engines do that on input and a long predicate
   name is ingested and reasoned with consistently; before that it read as a rewrite and failed the row.
   `fol` output is compiled to Narsese by `reasoning_eval.fol_to_narsese` (raising on the first formula
   that doesn't parse or isn't supported), that Narsese gets the same driftnars echo check, and the
   DriftScript is then derived from it best-effort into a third record field, `*_driftscript`.
   Either way both representations of the same row exist afterwards, which is what lets one LLM call feed
   both engines.

#### The FOL arm (`-l fol`)

The paper this benchmark comes from (Gabriel & Wang) never had the LLM write Narsese: it wrote FOL, and a
deterministic compiler (their Section 5, Table 2) turned that into the Narsese ONA executed. The other two
arms delete that stage; `-l fol` reinstates it so the comparison the paper outline calls for
(`papers/paper_outline.md` §10.1) is measured in this setup rather than assumed. `fol_to_narsese.py`
(project root, beside `narsese_to_driftscript.py`) is that compiler, rebuilt from Table 2 and checked
against the dataset: `translate_knowledge(row.fol_joined)` and `translate_question(row.conclusion_fol)`
reproduce the repaired gold `narsese_knowledge`/`narsese_question` on all 1,000 rows, and on the 90-row v03
sample the compiled Narsese is ingested by driftnars, converts to DriftScript, and both engines reproduce
`answer` 90/90. Three of its behaviours were read off the data rather than the paper, and matter if the
mapping ever changes: the operands of a top-level `∨`/`⊕` must be atomic or negated-atomic — the
dataset's compiler never compiled `A ∨ (B ∧ C)`, it fell back to asking `A?` (Section 5.3's fallback,
which is what `translate_question` does; as knowledge the same formula is a validation failure, since
there is nothing to fall back to); a rule that two premises both produce is emitted once
(`test_192`); and a quantifier scopes over everything to its right, because the paper's own Card 1
writes `∀x A(x) ∧ B(x) → C(x)` without parentheses. A lowercase single-letter argument is a variable
even with no quantifier (`p(x) → q(x)` is a rule, not a fact about "x"); anything else unbound is a
constant. The parser takes the dataset's Unicode notation and the usual ASCII spellings (`forall`,
`&`/`and`, `|`/`or`, `~`/`not`, `->`, `<->`, `xor`), and strips labels, quotes and a trailing `.`.

A formula outside the supported subset fails the row with the compiler's message rather than being
weakened — the same outcome an unparseable DriftScript statement gets — and the reasoning dashboard's
`FOL_ERROR_RE` strips the echoed formula so those messages form countable families. The dashboard's
filename regex and `LANGUAGES` registry both know `fol` (green, `--series-3`); a run file with any other
language token is skipped silently, so a fourth language needs both.
4. **Execution** — only if both the context and the question validated — via `reasoning_eval.py`:
   `driftnars_eval()` pipes DriftScript into `bin/driftnars driftscript` (with a `(cycles 20)` line between
   knowledge and question) or Narsese into `bin/driftnars shell` (with a bare `20`), and `ona_eval()` pipes
   Narsese into `OpenNARS-for-Applications/NAR shell`. Both map the last `Answer:` line's frequency to a
   label with the same thresholds the ONA benchmark above uses (`>=0.50` True, `<=0.05` False, else
   Uncertain), so the three evaluations are directly comparable.

`reasoning_eval.py` is the shared engine-invocation layer for this pipeline (`driftscript_to_narsese`,
`narsese_to_driftscript`, `parse_answer`, `label_from_frequency`, `ona_eval`, `driftnars_eval`) — it is the
successor to the per-benchmark helpers in `benchmarks/*_reasoning_eval.py` and the thing to edit when the
engine protocol changes.

### LLM backends: `gemini.py`, `claude.py`, `chatgpt.py`

`reasoning_pipeline.py` (the successor to `nars_reasoning_pipeline.py`/`folio_reasoning_pipeline.py`, running
both benchmarks in one invocation) is provider-agnostic: `llm_common.provider_for(args.model)` picks the backend
module from the model id prefix — `gemini-*` → `gemini.py`, `claude-*` → `claude.py`, `gpt-*`/`o*` →
`chatgpt.py` (or `LLM_PROVIDER` for an unrecognised id). All three expose the same `setup_context_cache(file_paths,
cache_key, model, ttl, system_prompt, state_file) -> handle` and `prompt(prompt, response_schema,
cached_content_name, model, system_prompt) -> (parsed, usage)`, and share `is_degenerate` and the
`UsageMetadata` record from `llm_common.py`. `prompt()`'s `system_prompt` is used only when there is no
cache handle — a cache already carries its own system instruction (Gemini rejects a request that sets both),
so the two paths send the same instruction rather than the uncached one sending none. Keys come from `.env`:
`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`.

**The "context cache" handle means something different per provider, and the pipeline deliberately doesn't
know which.** Gemini's is a server-side `cachedContents/…` object that can expire mid-run (`gemini.prompt`
detects the resulting 403/404 and rebuilds it from the recipe `setup_context_cache` recorded). Claude and
OpenAI have no cache object — they have *prompt caching* over a byte-identical prefix — so their
`setup_context_cache` reads the reference files locally, builds the prefix once (Claude: system blocks with
`cache_control` on the last; OpenAI: one `developer` message with a `prompt_cache_breakpoint` on the last
block plus `prompt_cache_options: {"mode": "explicit"}`, downgraded to implicit caching once if the model
rejects those fields), files it in a module-level registry under `cache_key`, and returns `cache_key` as the
handle. Nothing can go missing, so there is no remake path and no state file; `context_cache_setup` in
`_times.pkl` is ~0 for these backends because the first real call is what writes the cache. Below a
model-dependent minimum prefix (512 tokens Opus 5, 1024 Sonnet 5 / GPT-5.6, 4096 Haiku 4.5) caching silently
never engages — `claude.py` checks this with the free `count_tokens` endpoint and warns; the 10-shot file is
~2.3K tokens.

**Thinking is off by default on all three backends**, so a run is neither billed for nor shaped by reasoning
tokens unless asked: Gemini sends `thinking_config.thinking_level=MINIMAL` (the 3.x floor — no true off; on
flash-lite it measured 0 thinking tokens over 2,107 calls, where flash's default MEDIUM averaged ~2,000 per
call, 72% of its output; 2.5-generation models get `thinking_budget=0` instead), Claude sends
`thinking: {"type": "disabled"}`, OpenAI sends `reasoning: {"effort": "none"}`. Each provider has a family
that refuses the off-switch and each backend handles it rather than failing every row: Claude Fable/Mythos
cannot disable thinking (`claude.thinking_param` omits the parameter and warns once), and a model that 400s on
effort `none` (GPT-6 Astra) is retried at `minimal` and remembered for the run. Turn thinking on with
`GEMINI_THINKING_LEVEL` (LOW/MEDIUM/HIGH), `CLAUDE_THINKING=adaptive` plus `CLAUDE_EFFORT`
(low…max — `xhigh`/`max` require thinking on and raise a clear error otherwise), or
`OPENAI_REASONING_EFFORT` (minimal…max).

Anthropic also runs **safety classifiers** on requests, and a benchmark premise can trip one (a `bio`-category
refusal was hit on a real row): the call returns `stop_reason: "refusal"` with nothing to parse, and without
intervention the row is lost. `claude.py` therefore sends `fallbacks="default"` (beta
`server-side-fallback-2026-07-01`, via `client.beta.messages.parse`) so the API re-runs a declined request on
Anthropic's category-appropriate substitute inside the same call. The model that actually answered is kept in
`UsageMetadata.raw["served_by"]` and printed when it differs from the requested one — a benchmark should know
when a different model answered a row. `CLAUDE_FALLBACKS=off` disables it; a model that rejects the parameter
has it dropped for the rest of the run. One comparability caveat remains: Claude Opus 5 / Sonnet 5 and GPT-5
reasoning models **reject `temperature`** (400), so those runs are not greedy-decoded the way the
`temperature=0.0` Gemini runs are.

`UsageMetadata` carries Gemini's four field names (`prompt_token_count`, `cached_content_token_count`,
`candidates_token_count`, `thoughts_token_count`) because that is what the timing dashboard reads from every
pickle. The mapping is lossy in two documented ways: Anthropic's cache-write tokens are counted as fresh input
(the dashboard has no write-premium bucket; `raw` keeps the real numbers), and both Anthropic's
`output_tokens_details.thinking_tokens` and OpenAI's `output_tokens_details.reasoning_tokens` are split out of
`output_tokens` into `thoughts` so the dashboard doesn't bill them twice. `PRICING` in
`dashboard/nars_timing_dashboard.py` has entries for the Claude/OpenAI model directories with `storage: 0`
(per-hour storage is a Gemini concept); a model directory without an entry still renders, at zero cost.

### Output

`artifacts/nars_reasoning_output/{model}/{timestamp}_{language}_{shots}_{context_cache}_{difficulty}.jsonl`,
one record per row:

```
id, context, question, answer,
context_output,   context_translation,   context_validation_passed,   context_validation_error_message,
question_output,  question_translation,  question_validation_passed,  question_validation_error_message,
driftnars_freq, driftnars_label, ona_freq, ona_label
```

`*_output` is what the LLM emitted (in `--language`), `*_translation` is the compiled other-language form.
A `fol` run has three forms, so its records carry one more field each side: `*_translation` is the
compiled Narsese (what ONA runs) and `*_driftscript` the DriftScript derived from that (what DriftNARS
runs, `None` when that conversion failed — noted in `*_validation_error_message` without failing the row).
The record is appended immediately after each row, so a run killed halfway still leaves a usable file.

Beside it, `{same stem}_times.pkl` holds `{timestamp, total_execution_time, context_cache_setup,
gemini_api_calls: [...]}` for latency/token/cost tracking — the per-call entries carry the live
`google.genai` usage-metadata object, so unpickling needs `google-genai` importable. Those entries are
`{elapsed_time, model, metadata}` dicts; runs written before 2026-08-12 hold a bare `[elapsed, metadata]`
pair instead, which `nars_timing_dashboard.call_fields()` still reads so old and new runs render together.

### Dashboards

All dashboard code lives in `dashboard/`: `nars_reasoning_dashboard.py`, `nars_timing_dashboard.py`, and
`common.py` (the shared CSS/JS/chart primitives, formerly `dashboard_common.py` at the repo root). Both
pages are run as scripts, which puts `dashboard/` on `sys.path` — hence the plain `import common` and
`from nars_reasoning_dashboard import ...` rather than package-relative imports, and no `__init__.py`.
`PROJECT_ROOT` in each is `dirname(dirname(__file__))`, so `artifacts/` and every path the pages print stay
relative to the repo root, not to `dashboard/`.

Both parse the filename with `nars_reasoning_dashboard.RUN_FILENAME_RE` (the timing one imports it, along
with `CONTEXT_CACHE_NAMES` and `DIFFICULTY_NAMES`), so **the filename format is a shared contract, not just
a label** — changing the naming scheme breaks both silently, as files that fail the regex are skipped with
a warning rather than erroring. The regex is also the only place a run's config is recorded: nothing inside
the JSONL says which language, context level or difficulty produced it.

```bash
python dashboard/nars_reasoning_dashboard.py     # accuracy/validation → artifacts/nars_reasoning_output/dashboard.html
python dashboard/nars_timing_dashboard.py        # providers/models: latency/tokens/cost → .../timing_dashboard.html
```

Both take `--serve` to re-scan on every request instead of writing a static file. Note `--serve` re-scans
the *data* on each request but not the code — the module is imported once at process start, so an edit to
either dashboard needs the server restarted, not just a browser reload.

### Not every model directory is a model

`nl2narsese_reasoning_pipeline.py` writes rule-based runs into this same tree under its own `--model`
directory (`nl2narsese`, plus variants like `nl2narsese-neg`), deliberately reusing the filename contract so
its runs sit beside the Gemini ones on the same page. But three of the filename's five segments — shots,
context cache, few-shot difficulty — describe prompting that never happened; the pipeline only emits them
to satisfy the regex. `TRANSLATORS` + `translator_for()` in `nars_reasoning_dashboard.py` register those
directories (matched by family prefix, so a new `nl2narsese-*` variant is described correctly the first time
it appears instead of silently falling back to being treated as an LLM), and `load_run` sets those three
fields to `None`.

`None` is the page's signal for **"this axis does not exist for this run"**, which is not the same as any
value it could take, and the JS honours it in one place each: `applies()` tests it, `valuesOf()` keeps it out
of a filter's chip list, and `passes()` lets such a run through that filter unconditionally — so a
rule-based run can never be hidden by a control over a dimension it does not have, and no chip, heading or
label ever claims it was primed with 10 easy examples. `contextGroupKey` gives it a group of its own
("no prompting") rather than folding it in with the LLM's zero-context runs: both sent nothing extra, but
one is a prompting setting and the other is a different system, and averaging them into one bar compares
nothing. Anything that indexes `DIFFICULTY_RANK`, `CONTEXT_CACHE_NAMES` or sorts on these fields has to
tolerate `None` — the Python sort uses `rank()`/`-1` fallbacks and the JS comparator uses `ctxOrder()`.

Two consequences specific to a backend that translates **one sentence at a time**:

- **Error families are a list per side, not one string.** An LLM validates a whole context in one call and
  fails once; `nl2narsese` fails per sentence, and its `..._validation_error_message` is those messages
  joined with `"; "` — a string no other row can ever match, which gave every multi-failure row its own
  singleton family. `error_kinds()` reads the structured `..._sentence_errors` instead, so rows carry
  `context_error_kinds`/`question_error_kinds` (plural) and the error card counts *failures, not rows*.
  `normalize_error()` also collapses raw SWI-Prolog exceptions (`PROLOG_ERROR_RE`), whose offending term and
  fresh variable number would otherwise make each occurrence unique.
- **Most of its failures carry no message at all.** `nl_to_narsese_ds` can return an empty statement list
  without raising, which the pipeline counts in `..._sentence_fails` but has nothing to record for — on the
  NARS-Reasoning splits that is *every* failure. Treating "no message" as "no error" left the error card
  reading "No validation errors" for runs that plainly failed rows, so those are counted as the explicit
  `SILENT_FAILURE` family instead. The row-detail pane says how many failed sentences it cannot name, since
  the pipeline records only the count and not which sentence.

The **sentence-level translation coverage** card (`renderSentences`, card id `sentences`) exists only for
these backends and hides itself — `card.style.display = "none"` — when no selected run reports per-sentence
results; the matching "Sentences translated" tile drops out with it. It is the only place the gap between
the two grains is visible, and that gap is large: on FOLIO, 80.5% of sentences translate but only 26% of
rows do, because a row needs *every* one of its sentences and the pipeline rightly counts a context missing
one premise as failed. The evaluation card scores the row number; this card says how close the sentence
number came. Its bar labels are trimmed to the dimensions that vary *within the card* — every run in it is
DriftScript and unprompted by construction, so `runLabel`'s full identity would print the same two segments
on every row and overflow the gutter.

The row table's context cell shows that same partial as `fail 5/7` rather than a bare `fail`, and the
detail pane lists the untranslated sentences with their errors.

The reasoning dashboard covers **two benchmarks** — NARS-Reasoning-v0.1 (written by
`nars_reasoning_pipeline.py` into `{model}/`) and FOLIO (written by `folio_reasoning_pipeline.py`, the same
translate-then-execute flow over `benchmarks/FOLIO/folio_test.jsonl`, into `{model}/folio/`) — and shows
**one at a time**, picked with the Benchmark control:
different datasets, different rows, different row counts and a different notion of row difficulty, so no
tile, bar, heatmap or error family ever pools the two. `BENCHMARKS` in `nars_reasoning_dashboard.py` is the
registry: `subdir` is where a benchmark's runs sit under a model directory (`""` = the model directory
itself, `"folio"` for FOLIO), and only those names are scanned, so a stray `__pycache__` or `old/` sibling
is never mistaken for one. `eval_difficulty` says whether the *second* letter of the filename's difficulty
pair means anything — NARS-Reasoning rows carry an easy/medium/hard label, FOLIO rows do not — and when it
is false the eval-difficulty filter chips and hierarchy level drop out rather than inventing a split the
run never had. Switching benchmarks resets every filter set to the new benchmark's own values (the other's
are not a subset, so a carried-over selection would silently empty the page) and clears any drill-down.

The `difficulty` segment is split on load (`split_difficulty` in `nars_reasoning_dashboard.py`, imported
by the timing page) into `fewshot_difficulty`/`eval_difficulty`, since they are independent experimental
axes, and both dashboards filter on them separately. It is two letters for the older per-split pipelines
and **one letter for `reasoning_pipeline.py`**, whose `-d` names only the few-shot examples because it
always evaluates the whole test sample (30 easy + 30 medium + 30 hard); the regex accepts both. On
NARS-Reasoning the reasoning dashboard **splits such a file into one run per eval difficulty**
(`split_full_sample`), looking each row's `id` up in `benchmarks/NARS-Reasoning/NARS_Reasoning_v03_test.pkl`
(the `row_difficulties` entry in `BENCHMARKS`; pandas is imported lazily for it) — v03 is exactly the union
of the row sets the older per-split runs evaluated, so the three 30-row slices compare like for like with
the `ee`/`em`/`eh` runs, and `difficulty` is recomposed to the two-letter form so `is_latest` pairs them.
The slices are flagged `split_from_full_sample` and the CLI printout marks them. Only when no per-row
difficulty exists — FOLIO, or the pickle is unreadable — does a single-letter run fall back to eval
difficulty `x` ("mixed"). The timing dashboard cannot split a `_times.pkl` (calls are not tagged by row,
and retries add extra calls), so there the same run stays one "mixed" line. Context level `2` is
labelled "few-shot + predicate context": that is what
`reasoning_pipeline.py -c 2` uploads, and no surviving level-2 run was made with the older prose cheat
sheet.

The reasoning dashboard embeds **two run trees**: the originals under `--root` and the mirror
`repair_translations.py` writes under `--repaired-root` (default `artifacts/nars_reasoning_repaired`; the
same models, subdirs and filenames, with failed translations syntactically repaired and re-scored).
`scan_tree` tags every run with `source` (`original`/`repaired`) and `rel` (its path within its tree —
the key pairing an original with its twin, `has_repaired`), and a single **Repaired** chip leads the
filter row (`toggleChip`, one on/off value; hidden when the mirror directory is absent). With it on,
`inActiveTree` shows every repaired twin plus any original with no twin — the rule-based runs, which the
repair pass leaves alone — so nothing disappears, and the summary line says how many such stand-ins are on
screen; off, originals only. Nothing is ever pooled across the trees (`config_key` includes `source`, so
"latest per config" is per tree). The switch lives in `showRepaired`, *outside* `state`, because
`filterSets` runs inside `state`'s own initializer where `state` is still in its temporal dead zone
(`typeof` does not escape it); `setRepaired` is the one writer of both.

The very first card is the **Results matrix** (`renderMatrix`, card id `matrix`): one hand-built table
(it needs `colspan`/`rowspan`, which `dataTable` cannot express) with models across, each split into
FOL / Narsese / DriftScript (`LANGUAGES` registry order, column groups tinted with the language's series
colour via `langTint` — mixed into `--surface-1` rather than transparent so the pinned header stays opaque
over scrolling cells) and each of those into Translated / Correct logic; few-shot difficulty down, each
split into a no-predicate-context (level 1) and a predicate-context (level 2) row, difficulty blocks
alternately shaded. Level-0 runs have no examples to file under and rule-based runs no prompting, so
`matrixBlocks` gives each its own block instead of dropping it. A cell pools every selected run of that
model × language × setting across eval difficulties and prints `share (n)` where `n` is the **numerator**:
for Translated, the rows whose context and question both compiled (share over all rows); for Correct
logic, the rows that **either engine** — DriftNARS or ONA — answered correctly (`correct_either` in
`runStats`; share over whatever the Accuracy-over control names). A third sub-column, **True/False**,
drops the rows whose gold answer is `Uncertain` and prints either-engine correctness over the *translated*
rows among those that remain — `share (correct/translated)` from `tf_correct_either`/`tf_both` — so it is
a cleaner accuracy for the rows that have a definite answer. Those two columns deliberately pool the
engines and ignore the engine toggle: the matrix is the one-glance view, the toggle is for the detail
cards. Two checkboxes sit above the table: `state.matrixTF` (on by default) shows or hides the True/False
sub-column — every colspan and cell loop reads the filtered `outcomes` list, so the language and model
spans shrink with it — and `state.matrixHeat` (on by default) washes each cell with the page's
yellow (`--series-4`) by its share (`heatTint`), still translucent at the top so the ink never needs to
flip. The mapping is deliberately non-linear: cells cluster between 40% and 100%, so shares up to
`HEAT_FLOOR` (20%) get no wash, the rest is stretched over the ramp and cosine-eased so the slope is
steepest through the middle — 50% and 70% come out ~15 mix-points apart, and 100% is only a 42% mix, so even the strongest cell stays a wash; off,
cells fall back to the language tint. With six models it is ~5.5k px wide, so the three header rows
and the two stub columns are `position: sticky` and the table scrolls inside `.tablewrap`.

The next card, **Results at a glance** (`renderSummary`, card id `summary`), is the concise read: every
selected run pooled per model, with **one bar per language × context level** inside each model, so the
models compare down the page and the effect of the cached reference material reads within a model. It
uses the *same* encoding as the detailed card beneath it (dark green reasoned correctly ⊂ light green
translated ⊂ all rows, the untranslated remainder drawn as a quiet `--grid` track so 100% is always
visible). Shares are of all pooled rows so the stack nests; accuracy over validated rows only is in the
hover and the table view. The context bars pool the few-shot difficulties by default (the raw
`context_cache` level — "did the predicate context help" is a question about the level); the in-card
"Context bars" radio (`state.summaryBy`, `level` | `group`, styled by `EXTRA_CSS`'s `.cardcontrols`)
switches them to `contextGroupKey`/`contextGroupLabel` buckets so they match the evaluation card's
`few-shot — hard` headings when priming difficulty is the point. Rule-based runs, which have no level,
form a "no prompting" bar either way. Both this card and the evaluation card draw two weights of
horizontal rule — a 3px `--text-secondary` line between models and a 1px `--text-muted` one between a model's DriftScript and
Narsese blocks — so "next model" and "next language" are distinguishable without reading labels; in the
evaluation card they are a pass between the context panels and the language bands, keyed off
`depthOf(LEVELS, "model")`/`LANG_DEPTH` so they follow any reordering of `VALIDATION_LEVELS`. The **translation
and reasoning evaluation** card nests its runs `model → context used → language → eval difficulty`, one
indented heading per level carrying that subtree's shares; a leaf holding a single run with nothing left to
distinguish it takes the bar onto its own heading row rather than emitting a nameless child.
`VALIDATION_LEVELS` in `nars_reasoning_dashboard.py`'s `APP_JS` is that hierarchy — each level supplies a
`value()` (what to group by), a `label()` (what to print), and optionally an `applies()` saying whether the
level exists for the selected benchmark — so reordering it plus the matching `validationTree` comparator
reorders the nesting. Depths are read from `activeLevels()` via `depthOf(levels, id)`, never hardcoded, so
dropping a level moves the per-context plot panels and the language tint with it.

The timing dashboard globs `*_times.pkl` under each benchmark's `subdir` from the same `BENCHMARKS`
registry, so it covers FOLIO too (a Benchmark radio, one at a time — FOLIO contexts are a different length,
so pooling the two would compare prompt sizes that were never the same). It stays LLM-only: the rule-based
pipeline deliberately writes `_times.json` instead of a pickle (there are no usage-metadata objects to
pickle, and a `_times.pkl` there would render as a model with zero tokens and zero cost), so it is never
picked up. Two loading details: Claude/OpenAI pickles hold `llm_common.UsageMetadata` objects, and
`llm_common` lives at the repo root, which is *not* on `sys.path` when the script runs from `dashboard/` —
the module inserts `PROJECT_ROOT` itself, and without that every non-Gemini pickle failed to unpickle and
was silently skipped; and `PROVIDERS` is a local display registry keyed off the same model-id prefixes
`llm_common.provider_name_for` uses, kept separate because that function raises on an unrecognised id
where the page should render it as "Other".

The "context used" level is a **composite**, not the raw `context_cache`: once anything is cached it also
carries the few-shot difficulty, giving `few-shot — easy` / `few-shot — medium` / `few-shot — hard`
(and `— mixed` once such a run exists) as separate sections. Priming with hard examples is a different
setting from priming with easy ones, and averaging them into one `few-shot` bar hid exactly the comparison
the `-d` grid exists to make. Within a model the groups are ordered uncached first (rule-based, then
`no context`), then by **few-shot difficulty before context level** — `few-shot — easy`, `few-shot +
predicate context — easy`, `few-shot — medium`, … — so the two groups that share examples and differ only
in the predicate context are adjacent (`ctxTier` in `validationTree`; the Python sort and the summary
card's `group` mode follow the same order). At level `0` nothing is cached, so the run's few-shot letter selected a file
that was never uploaded — `contextGroupKey()` deliberately ignores it there, and the two zero-context runs
that differ only in that unused letter fall in one group, separated by timestamp rather than by a few-shot
label that would misrepresent them.

The card draws in passes because two of them need a subtree's vertical extent, which isn't known until every
row below it is placed: a **layout pass** fixes each row's `y`, then the **per-context plot panels** and the
**language heading bands** are drawn, and only then the bars and labels go on top. Each context group gets
its own panel: the axis and grid stop and restart at every context boundary instead of running the height
of the card, so the division between contexts *is* the axis breaking, with the context's heading sitting in
the gap above the panel it labels. Tick labels belong to the shared scale rather than any one panel, so they
are drawn once at the bottom. A model boundary carries both the model and context heading rows' slack, which
is what makes it read as the larger break without needing a rule of its own.

Language identity is a tint on the **heading row only** — a band plus a saturated 3px cap at the left edge,
drawn after the grid so it reads as one clean stripe rather than being crossed by grid lines. Keeping it off
the plot area is deliberate: the warm hue shares a family with the salmon `Question only` segment that
dominates Narsese's bars, and a wash behind those bars turned into another segment colour. Being one row
rather than a block, it needs far more alpha to register (`LANGUAGES[].band`, 0.17 blue / 0.12 orange — the
warm one backed off because a warm tint reads stronger at equal alpha). `depthOf(id)` resolves which depth
carries the panels and which the band, so reordering `VALIDATION_LEVELS` moves them with it rather than
leaving them on stale indices.

That one stacked bar answers both questions the pipeline asks, which is why the two cards it replaced were
merged: each bar spans the run's 30 rows, the warm segments plus the light green are translation outcomes,
and the deep green (`--status-good-deep`) is the subset the selected engine then answered correctly. It is
*carved out of* the both-valid green rather than stacked beside it — a row only reaches an engine once both
halves compiled, so reasoning-correct rows are a strict subset of both-valid ones and the stack still sums
to the row count. `withStackSplit()` does that split, and it depends on `state.engine`, so the deep segment
moves when the engine toggle does. The legend is emitted as two captioned rows ("Reasoning" / "Translation")
via `legendRow(items, label)`, since the swatches alone don't say which segments answer which question.

**Difficulty always sorts easy → medium → hard → mixed, never alphabetically** — alphabetical would read
"easy, hard, medium" and put the hardest split in the middle. `DIFFICULTY_NAMES`'s key order is the single
source of that ordering: `DIFFICULTY_RANK` derives from it for the Python-side sorts (the timing dashboard
imports it), and the JS ranks off `Object.keys()` of the same mapping carried through JSON, so the two
sides cannot drift. Any new list of difficulties should rank through those rather than calling `.sort()`.

The **reasoning label heatmap** splits its `Skipped` column off from the three answer columns: skipped rows
never reached an engine, so they are not a prediction. They get their own grey ramp (`neutralColor()`), their
own maximum, and a gap plus an italic header separating them — sharing the answers' scale meant one bad
translation run flattened every real prediction into the pale end of the ramp. Each theme now carries its
own 13-step `--seq-*` ramp authored low→high, rather than one ramp indexed backwards for dark mode, which
had put the dark theme's low end at a near-black navy indistinguishable from the card behind it. Note the
two language matrices still scale independently, so colour compares within a matrix, not across the pair —
each one's legend states its own maximum.

**Language order is the `LANGUAGES` registry's order — FOL, Narsese, DriftScript — on every card**
(tiles, matrix columns, summary bars, evaluation subtrees via `byLanguage`, heatmap panels, error
stacks, and the Language chips), and `nars_timing_dashboard.py` mirrors it with its own
`LANGUAGE_ORDER`, so a language sits in the same place on both pages. Nothing sorts languages
alphabetically (which would interleave FOL between the other two), and no card title names a fixed
pair of languages — a fourth language needs only a registry entry (plus the filename regex).

The timing dashboard's unit of comparison is the **model, under its provider — never the individual run**.
Every card pools the calls of all selected runs of a model (`modelGroups()` keys on `model|language`;
`summarize()` is the per-model roll-up), so a model run under twenty prompting configurations and one run
once sit on the same footing: latency/throughput/tokens are medians over calls, cost is **per dataset row**
(`costPerRow()`, so 30-row per-split runs and 90-row full-sample runs share one scale — the old "cost per
30-row run" no longer held once run sizes varied), and cost per correct answer divides only the cost of
runs that have a results file. The headline "Models compared" table nests models under provider rows
(a provider row is all of its models pooled), and every chart colours by provider (`PROVIDERS[].css`) with
a 3px provider cap beside each model label. Shots, context level and the two difficulties survive as
filters; the context level is the one that also gets its own bars within a model group, since caching is
what moves the prompt size — level 0 (`no context`) is the baseline the `+N prompt` / `N× no-context`
annotations are measured against. The stall threshold (`MODEL_RATE`) is a per-model median over *both*
benchmarks, so it is a property of the model, not of the selection. Only the per-call hover and the
bottom "Calls" table still name a run.

## phi2: LoRA fine-tuning experiments on NARS-Reasoning-v0.1

`phi2/` holds three experiments around `MinaGabriel/phi2-2.7b-lora-nars-adapter`, a LoRA adapter on
`microsoft/phi-2` released alongside NARS-Reasoning-v0.1. That released adapter is a direct A/B/C
(True/False/Uncertain) classifier from natural language alone — no Narsese/DriftScript involved. Phase 1
(`phi2/eval_baseline.py`) reproduces that adapter's own protocol as a baseline (87.5% on the 200-row test
split); Phase 2 (`phi2/train_driftscript_target.py`/`eval_driftscript_target.py`) instead trains a new
adapter to generate a full DriftScript program that's compiled and run through DriftNARS for the answer
(72.0%); Phase 3 (`phi2/train_driftscript_input.py`/`eval_driftscript_input.py`) keeps direct
classification but augments the prompt with each premise's DriftScript translation (87.0%, statistically
tied with Phase 1). All three reuse `benchmarks/NARS-Reasoning/NARS_Reasoning_v02_{train,test}.pkl`'s
`driftscript_knowledge`/`driftscript_question` columns. See [phi2/README.md](phi2/README.md) for the full
setup, known deviations from the original recipe (this machine trains on Apple Silicon/MPS, not CUDA, so
no 4-bit NF4 quantization), and the bugs hit and fixed along the way (an EOS-token omission and a
truncation-side bug that each silently corrupted an early training run). `phi2/results.html` is a
self-contained visual dashboard of the final numbers — open it directly in a browser.
