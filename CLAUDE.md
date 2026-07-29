# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`wikiScraper` is the knowledge-acquisition pipeline: it scrapes Wikipedia
articles, sends each paragraph to Gemini to translate into **DriftScript** (a Lisp-like DSL for
Non-Axiomatic Logic / NARS), validates the output by compiling it with the `DriftNARS-main` engine, and
writes the validated statements to a fine-tuning-ready JSONL dataset. See [mission-statement.md](mission-statement.md)
for the full architectural vision and the mermaid pipeline diagram.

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

This produces `DriftNARS-main/bin/driftscript`, which `driftscript_pipeline.py`'s `validate_driftscript()`
invokes as a subprocess for every generated statement batch.

## Running the pipeline

```bash
python driftscript_pipeline.py "<Wikipedia Topic>"        # synchronous, one Gemini call per paragraph
python driftscript_pipeline_batch.py "<Wikipedia Topic>"   # async, submits a Gemini Batch API job
```

Both scripts: fetch the article via `wikiScraper.full_parse_wikipedia`, filter out non-content sections
(See also, References, External links, etc.), build a Gemini context cache from
`papers/DriftScript.pdf` + `papers/DriftScript_CheatSheet.md` + the page's logic-object list,
then translate paragraph-by-paragraph (or submit a batch job).

There is no test suite or linter configured for the Python side; validate changes by running the pipeline
against a small Wikipedia topic end-to-end and checking `artifacts/driftscript_output/<Topic>/`.

## Architecture

The pipeline is a straight-line chain, not a framework — reading `driftscript_pipeline.py` top-to-bottom
tells the whole story, but the non-obvious parts are:

1. **`wikiScraper.py`** parses Wikipedia HTML into a DataFrame of `(headers, text, list, links,
   logic_objects)` rows, one per paragraph — merging a paragraph with an immediately-following list into a
   single row. `logic_objects` are Wikipedia-linked terms found in that paragraph/infobox; they seed the
   set of "existing logic objects" the LLM is told to reuse rather than invent duplicates for.
2. **Gemini context caching** (`setup_context_cache` in `driftscript_pipeline.py`) uploads the DriftScript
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
6. **Batch variant** (`driftscript_pipeline_batch.py`) skips per-paragraph validation and rate limiting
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
`driftscript_pipeline.py` — it's the piloting layer for future agent-driven scraping, run and installed
independently (see [mcp/README-MCP.md](mcp/README-MCP.md)). Note `mcp/` is gitignored, so it only exists
locally, not in version control.

`NER/`, and `artifacts/` (which holds `wikipedia_pages/`, `driftscript_batch/`,
`driftscript_output/`, `nal_nlp_output/`, and `nl2logic_output/`) are also gitignored — they hold local run
artifacts (raw HTML/pickled DataFrames per scraped page, batch job inputs, pipeline outputs), not source.

## NL2Logic: alternative FOL-based translation path

`NL2Logic-main/` is a vendored copy of [peng-gao-lab/nl2logic](https://github.com/peng-gao-lab/nl2logic)
(see [papers/NL2Logic.pdf](papers/NL2Logic.pdf) for the paper). It's a second, independent way
to get from natural language to validated DriftScript: instead of asking an LLM to emit DriftScript
directly (the `driftscript_pipeline.py` approach above), NL2Logic recursively parses one sentence at a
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
reusing `driftscript_pipeline.validate_driftscript()` — the same compiled-binary check the Wikipedia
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
DriftNARS `driftscript` compiler binary (the same one `driftscript_pipeline.validate_driftscript()` uses —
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
