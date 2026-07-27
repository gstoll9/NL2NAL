# nl2nal

Translating natural language into **DriftScript** — a Lisp-like DSL for Non-Axiomatic Logic (NAL) —
and validating the result against the [DriftNARS](DriftNARS-main) reasoning engine.

## Setup & Usage

### 1. Build the DriftScript compiler (required by every path below)

```bash
cd DriftNARS-main && make driftscript
```

This produces `DriftNARS-main/bin/driftscript`, which every pipeline in this repo shells out to for
validation — build it once before running anything else.

### 2. Wikipedia → Gemini → DriftScript pipeline

```bash
pip install -r requirements-pipeline.txt
```

Create a `.env` file in the repo root with:
- `GEMINI_API_KEY` — required
- `GEMINI_MODEL` — optional, defaults to `gemini-3.5-flash`

Then run:

```bash
python driftscript_pipeline.py "<Wikipedia Topic>"        # synchronous, one Gemini call per paragraph
python driftscript_pipeline_batch.py "<Wikipedia Topic>"  # async, submits a Gemini Batch API job
```

Output lands in `artifacts/driftscript_output/<Topic>/` (a fine-tuning-ready JSONL dataset, plus a
logic-objects snapshot and per-call timing metadata).

### 3. NL2Logic: FOL-based translation (no Wikipedia scraping, one sentence at a time)

Uses the same `GEMINI_API_KEY`/`GEMINI_MODEL` and `requirements-pipeline.txt` install above.

```bash
python nl2logic_pipeline.py "Some sentence." "Another one."   # no args uses a small built-in demo set
```

Results land in `artifacts/nl2logic_output/results_<timestamp>.json`.

### 4. Rule-based translation (no LLM at all)

```bash
brew install swi-prolog
pip install -r requirements-nal.txt
python -c "import nltk; nltk.download('wordnet'); nltk.download('omw-1.4')"
python nal_nlp_pipeline.py
```

No `.env`/API key needed. Also requires `english-nal/` to be vendored with its own runtime dependencies
(full Stanford Parser, wordnet-prolog, a couple of JAXB compatibility jars) — see
[CLAUDE.md](CLAUDE.md#english_nal_bridgepy-rule-based-non-llm-translation-path) for the full setup.
Output lands in `artifacts/nal_nlp_output/`.

## Overview

This repo explores three independent ways to get from natural language to validated DriftScript /
NAL statements, all checked against the same compiled `driftscript` binary so every path's output is
guaranteed to actually parse:

| Path | Entry point | How it works |
|------|-------------|--------------|
| **Gemini / DriftScript** | [`driftscript_pipeline.py`](driftscript_pipeline.py), [`driftscript_pipeline_batch.py`](driftscript_pipeline_batch.py) | Scrapes a Wikipedia article ([`wikiScraper.py`](wikiScraper.py)), sends each paragraph to Gemini with a cached DriftScript reference (PDF + cheat sheet), and asks the LLM to emit DriftScript directly. |
| **NL2Logic (FOL)** | [`nl2logic_pipeline.py`](nl2logic_pipeline.py), [`NL2Logic-main/`](NL2Logic-main) | Parses one sentence at a time into a strict First-Order Logic AST, then deterministically compiles that AST into DriftScript — no LLM involved in the logic step itself (an LLM only helps rephrase/parse the sentence into the AST). |
| **Rule-based (non-LLM)** | [`english_nal_bridge.py`](english_nal_bridge.py), [`nal_nlp_pipeline.py`](nal_nlp_pipeline.py) | Shells out to the paper authors' own vendored Prolog implementation ([`english-nal/`](english-nal)) and compiles its judgments through DriftScript to raw Narsese — fully deterministic, no API key required. |

Every path's generated statements are piped through the compiled `DriftNARS-main/bin/driftscript`
binary; pass/fail plus the compiler's output is recorded alongside each translation, so failed
translations stay in the dataset rather than being silently dropped (useful as a fine-tuning
correction corpus).

### Repo layout

- [`DriftNARS-main/`](DriftNARS-main) — vendored copy of the DriftNARS NAL reasoning engine (its own
  [CLAUDE.md](DriftNARS-main/CLAUDE.md) has full build/architecture docs); treat it as a dependency,
  not code to modify casually.
- [`NL2Logic-main/`](NL2Logic-main) — vendored copy of the [peng-gao-lab/nl2logic](https://github.com/peng-gao-lab/nl2logic)
  FOL parser, extended here with a DriftScript compilation pass and a Gemini backend.
- [`papers/`](papers) — reference PDFs/cheat sheets the pipelines draw on (DriftScript spec, the NAL-NLP
  translation paper, NL2Logic paper, etc.).
- [`mcp/`](mcp) — a standalone (gitignored, local-only) FastMCP server exposing Selenium-driven
  Wikipedia browsing as MCP tools; a piloting layer for future agent-driven scraping, not wired into
  any pipeline yet.
- [`test_notebooks/`](test_notebooks) — incremental/manual-testing notebooks for the pipelines above.
- [`benchmarks/`](benchmarks) — exploratory notebooks evaluating NARS-style reasoning against published QA
  datasets. `benchmarks/triviaqa-rc/` is gitignored; download it yourself from
  [nlp.cs.washington.edu/triviaqa](https://nlp.cs.washington.edu/triviaqa/) or directly via:
  ```bash
  curl -L -o triviaqa-rc.tar.gz https://nlp.cs.washington.edu/triviaqa/data/triviaqa-rc.tar.gz
  mkdir -p benchmarks && tar -xzf triviaqa-rc.tar.gz -C benchmarks
  ```
- `artifacts/` — gitignored output directory for all pipeline runs (Wikipedia HTML/pickles, batch job
  inputs, generated datasets, timing logs).

See [CLAUDE.md](CLAUDE.md) for the full architectural deep-dive (non-obvious implementation decisions,
context-caching behavior, rate limiting, etc.).
