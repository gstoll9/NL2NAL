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
cd DriftNARS-main && make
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

`sentence_parsing/`, and `artifacts/` (which holds `wikipedia_pages/`, `driftscript_batch/`,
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

## nal_translation.py: rule-based (non-LLM) translation path

`nal_translation.py` implements a subset of the translation rules from Juárez, Godoy-Calderon & Calvo
(2023), "Non-Axiomatic Logic Modeling of English Texts for Knowledge Discovery and Commonsense Reasoning"
(see [papers/NAL_NLP_Translation.pdf](papers/NAL_NLP_Translation.pdf)). Unlike the other two
paths, this one needs no LLM at all: it uses spaCy for dependency parsing/POS tagging/NER and NLTK's
WordNet interface for hypernym lookup, deterministically applying the paper's translation rules to produce
DriftScript. `nal_nlp_pipeline.py` is the test harness (mirrors `nl2logic_pipeline.py`); its default demo
set is the paper's own 21 worked examples, labeled by dependency case (`1a`, `7c`, `15d`, ...) for direct
comparison against the article's stated expected output.

Setup: `pip install -r requirements-nal.txt`, then `python -m spacy download en_core_web_md` and
`python -c "import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')"`. No `.env`/API key needed.

The paper's own five NAL copulas and pre-defined four-term relation map onto DriftScript's existing
primitives (see the mapping table at the top of `nal_translation.py`) — notably, DriftScript's own
`instance` builtin (`|->`) is **not** used for the paper's Instance/Property/Instance-property copulas: in
the underlying DriftNARS engine `|->` is a distinct "continuous property" copula (numeric/sensor values),
unrelated to the paper's set-theoretic Instance notion. The faithful equivalent is built from `inherit` +
`ext-set`/`int-set` instead (e.g. `{S} --> [P]` → `(inherit (ext-set S) (int-set P))`).

Key implementation decisions, since the paper doesn't fully mechanize everything it describes:
- **spaCy's tagset ≠ the paper's Universal Dependencies labels.** spaCy's English models use an older
  ClearNLP-style scheme (`dobj`/`nsubjpass`/`acomp`/`attr`/`prep`+`pobj`) rather than pure UD
  (`obj`/`obl`/`nmod`/`case`). The rule dispatch in `nal_translation.py` is keyed on spaCy's actual labels,
  not the paper's table names — verified empirically against the paper's own example sentences (see
  `_find_subject`, `_find_object_and_recipient`, `_oblique_modifier`).
- **Specific vs. generic noun phrases** (`{the-manual}` instance-wrapped vs. bare `rose` kind term):
  `_is_specific()` wraps a noun in `ext-set` iff it's a pronoun, a named entity recognized by NER, or has a
  determiner/possessive child; bare plural/mass nouns with neither become kind terms. This single heuristic
  reproduces every wrapped-vs-bare judgment call in the paper's 21 examples.
- **The anonymous placeholder `_`**: the paper reuses the literal `_` for every "don't care" argument slot,
  but DriftScript variables unify by name, so reusing one literal name for multiple distinct missing
  arguments in the same judgment would incorrectly treat them as the same entity. `VarCounter` mints a
  fresh `#_N` per missing slot instead (see the class docstring).
- **Named existentials vs. bare `_` for missing object/recipient slots**: `#Whatever`/`#To-whomever` are
  only used when the verb's argument structure implies that role (a small curated `DITRANSITIVE_VERBS` set)
  *and* the slot's counterpart is actually filled — e.g. "Ana teaches Logic" implies an unstated
  `#To-whomever` recipient, but "Clinton defeated Dole" has no recipient role at all (bare `#_`). Verbs like
  "tell"/"ask"/"notify" (`RECIPIENT_PREFERRING_VERBS`) treat a lone bare object as the recipient rather than
  the direct object ("tell the teacher" addresses the teacher; contrast "teach Logic"). The paper's own
  footnote (Section 7.1) admits this level of verb-argument-structure disambiguation would require VerbNet
  roles it doesn't actually have automated either — this is a documented, curated-list simplification, not
  a full solution.
- **NER coverage on short, low-context sentences is genuinely unreliable** (e.g. spaCy's `en_core_web_md`
  fails to recognize "Ana" as a `PERSON` in "Ana teaches Logic" in isolation, though it succeeds with more
  surrounding context) — this mirrors the paper's own Section 7.1 caveat that translation quality depends
  entirely on the underlying linguistic tools, so the translator trusts NER's judgment rather than working
  around it with a name gazetteer.
- Only ~18 of the paper's 24 documented dependency cases are implemented; `nal_translation.MISSING_CASES`
  lists what's left (clausal subject/complement, open clausal complement, expletive, nominal modifier,
  clausal modifier of a noun, and the purpose/reason/comparison/manner adverbial-clause subtypes). The
  dispatch (`translate_sentence` → `relation_for_verb` / `_copular_statement` / `_advcl_statement` /
  `_appositional_statement`) is structured so each remaining case can be added as another branch following
  the same pattern.
