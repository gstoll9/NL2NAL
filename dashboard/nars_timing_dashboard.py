#!/usr/bin/env python3
"""
Build a self-contained HTML dashboard comparing the LLM providers and models behind the
translate-then-reason runs, from the ``_times.pkl`` files ``reasoning_pipeline.py`` (and its
predecessors) write beside each run's ``.jsonl``.

The unit of comparison is the **model** (grouped under its provider), never the individual
run: every card pools the calls of all selected runs of a model, so a model that was run
under twenty prompting configurations and one that was run once sit on the same footing —
latency, throughput, tokens per call, cost per dataset row, and cost per correct answer are
all per-model medians or per-row averages, not per-run totals. The run-level knobs (shots,
context level, few-shot and eval difficulty) remain as filters, and the context level is the
one that gets its own bars, since it is the thing that moves the prompt size.

Each pickle holds::

    {timestamp, total_execution_time, context_cache_setup,
     gemini_api_calls: [{elapsed_time, model, metadata: usage}, ...]}

Runs written before 2026-08-12 carry each call as a bare ``[elapsed, metadata]`` pair
instead of that dict; ``call_fields()`` reads either, so old and new runs render together.

``metadata`` is a live ``google.genai`` pydantic object for Gemini runs, so unpickling those
needs ``google-genai`` importable (already in ``requirements-pipeline.txt``); Claude and
ChatGPT runs (``claude.py`` / ``chatgpt.py`` backends) carry ``llm_common.UsageMetadata``
instead, which exposes the same four count fields — the repo root is put on ``sys.path``
below so pickle can find that class from here. A call that raised has ``metadata: None``
and counts as zero tokens. Calls alternate context then question for each dataset row,
which gives the call-kind dimension.

Each run is paired with its sibling results ``.jsonl`` — same stem without ``_times`` — so
cost can be divided by dataset rows and by *correctly answered* rows rather than summed per
run. Both benchmarks are scanned (NARS-Reasoning in the model directory, FOLIO under
``folio/``, per ``BENCHMARKS`` in ``nars_reasoning_dashboard.py``) and shown one at a time:
their rows differ in length, so pooling their calls would compare prompt sizes that were
never the same.

    python dashboard/nars_timing_dashboard.py                 # write artifacts/.../timing_dashboard.html
    python dashboard/nars_timing_dashboard.py --serve         # re-scan on every request, port 8001

Costs are what these runs *would* have cost at the paid-tier rates in ``PRICING``; if the
runs were made on the free tier, nothing was actually billed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import pickle
import sys

import common
from nars_reasoning_dashboard import (
    BENCHMARKS, CONTEXT_CACHE_NAMES, DEFAULT_BENCHMARK, DIFFICULTY_NAMES, DIFFICULTY_RANK,
    RUN_FILENAME_RE, split_difficulty,
)

# One level down from the repo root; `artifacts/` and printed paths are root-relative.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ROOT = os.path.join(PROJECT_ROOT, "artifacts", "nars_reasoning_output")

# Claude and ChatGPT runs pickle their usage as `llm_common.UsageMetadata`, a class that lives
# at the repo root — which is not on the path when this file runs as a script from
# `dashboard/`. Without this every non-Gemini pickle fails to unpickle and the run is
# silently dropped, which is exactly the run this page most needs to show.
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# The provider is read off the model id the same way `llm_common.provider_name_for` picks a
# backend, but kept as a display registry here rather than imported: that function raises on
# an unrecognised id (or reads LLM_PROVIDER from the environment), and a page should render
# an oddly named directory as "other" rather than fail to build. Order is the order providers
# are listed in on the page; `css` is the series colour every chart uses for that provider,
# so a bar's hue says which company served it before the label does.
PROVIDERS = {
    "gemini":  {"name": "Google Gemini",    "prefixes": ("gemini-",),              "css": "--series-1"},
    "claude":  {"name": "Anthropic Claude", "prefixes": ("claude-",),              "css": "--series-2"},
    "openai":  {"name": "OpenAI",           "prefixes": ("gpt-", "o1", "o3", "o4"), "css": "--series-3"},
    "other":   {"name": "Other",            "prefixes": (),                        "css": "--series-4"},
}


def provider_of(model: str) -> str:
    for key, meta in PROVIDERS.items():
        if any(model.startswith(prefix) for prefix in meta["prefixes"]):
            return key
    return "other"


# Paid-tier list prices, USD per 1M tokens. `storage` is per 1M tokens per hour -- a Gemini
# concept (its context cache is a stored object). Claude and OpenAI price prompt caching as a
# write premium (1.25x input on the first call) plus discounted reads instead; the premium is
# not modelled here, so their cache cost is slightly understated and `storage` is 0.
PRICING = {
    "gemini-3.5-flash":      {"input": 1.50, "output": 9.00, "cache_hit": 0.15, "storage": 1.00},
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cache_hit": 0.03, "storage": 1.00},
    "claude-opus-5":         {"input": 5.00, "output": 25.00, "cache_hit": 0.50, "storage": 0.00},
    "claude-sonnet-5":       {"input": 2.00, "output": 10.00, "cache_hit": 0.20, "storage": 0.00},
    "claude-haiku-4-5":      {"input": 1.00, "output": 5.00, "cache_hit": 0.10, "storage": 0.00},
    "gpt-5.6-sol":           {"input": 4.00, "output": 20.00, "cache_hit": 0.40, "storage": 0.00},
    "gpt-5.6-terra":         {"input": 2.00, "output": 12.00, "cache_hit": 0.20, "storage": 0.00},
    "gpt-5.6-luna":          {"input": 0.20, "output": 1.20, "cache_hit": 0.02, "storage": 0.00},
    "gpt-5-mini":            {"input": 0.25, "output": 2.00, "cache_hit": 0.025, "storage": 0.00},
}
# Used for any model directory without an entry above, so an unpriced run still renders
# (its cost reads as zero and the page says so) instead of breaking the build.
FALLBACK_PRICE = {"input": 0.0, "output": 0.0, "cache_hit": 0.0, "storage": 0.0}

# The pipeline creates one context cache per run at this TTL
# (`setup_context_cache(reference_files, ttl=1200)`). Nothing in the pickle records how long
# a cache actually lived, so storage cost is an estimate pinned to that requested TTL.
CACHE_TTL_SECONDS = 1200


def load_results(jsonl_path: str) -> dict | None:
    """Count rows and correct answers per engine in a run's results file, if it exists."""
    if not os.path.exists(jsonl_path):
        return None
    rows = evaluated = 0
    correct = {"driftnars": 0, "ona": 0}
    with open(jsonl_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            rows += 1
            if record.get("driftnars_label") is not None:
                evaluated += 1
            for engine in correct:
                if record.get(f"{engine}_label") == record.get("answer"):
                    correct[engine] += 1
    return {"rows": rows, "evaluated": evaluated, "correct": correct}


def call_fields(entry) -> tuple[float, object]:
    """One ``gemini_api_calls`` entry as ``(elapsed_seconds, usage_metadata)``.

    The pipeline switched from a bare ``[elapsed, metadata]`` pair to a dict carrying the
    model as well; both shapes exist on disk and neither can be re-derived, so both are read
    rather than migrating the pickles.
    """
    if isinstance(entry, dict):
        return entry["elapsed_time"], entry["metadata"]
    elapsed, meta = entry
    return elapsed, meta


def load_run(path: str, model: str, benchmark: str) -> dict | None:
    """Parse one ``*_times.pkl`` into a run dict with a compact per-call token table."""
    name = os.path.basename(path)
    if not name.endswith("_times.pkl"):
        return None
    stem = name[: -len("_times.pkl")]
    match = RUN_FILENAME_RE.match(stem + ".jsonl")
    if not match:
        return None

    with open(path, "rb") as handle:
        raw = pickle.load(handle)

    # [elapsed, prompt, cached, output, thoughts] — arrays, not objects, to keep the
    # embedded payload small at 60-180 calls per run.
    calls = []
    for entry in raw.get("gemini_api_calls", []):
        elapsed, meta = call_fields(entry)
        # A call that raised (quota, refusal, truncated JSON) is recorded with no
        # metadata; it still took the time, it just moved no tokens.
        tokens = lambda field: int(getattr(meta, field, None) or 0) if meta is not None else 0
        calls.append([
            round(float(elapsed), 4),
            tokens("prompt_token_count"),
            tokens("cached_content_token_count"),
            tokens("candidates_token_count"),
            tokens("thoughts_token_count"),
        ])

    timestamp = match.group("timestamp")
    difficulty = match.group("difficulty")
    # One letter (reasoning_pipeline.py) or two (the older per-split pipelines); the
    # reasoning dashboard owns the rule for what a single letter means. A timing file cannot
    # be split per difficulty the way the results file is — calls are not tagged by row, and
    # a retry adds a third call to some rows — so a full-sample run stays one "mixed" run here.
    fewshot_difficulty, eval_difficulty = split_difficulty(difficulty)
    results = load_results(os.path.join(os.path.dirname(path), stem + ".jsonl"))
    return {
        "benchmark": benchmark,
        "provider": provider_of(model),
        "model": model,
        "language": match.group("language"),
        "shots": int(match.group("shots")),
        "context_cache": int(match.group("context_cache")),
        "difficulty": difficulty,
        "fewshot_difficulty": fewshot_difficulty,
        "eval_difficulty": eval_difficulty,
        "timestamp": timestamp,
        "datetime": dt.datetime.strptime(timestamp, "%Y%m%d_%H%M%S").isoformat(sep=" "),
        "file": os.path.relpath(path, PROJECT_ROOT),
        "wall": round(float(raw.get("total_execution_time", 0.0)), 3),
        "setup": round(float(raw.get("context_cache_setup", 0.0)), 3),
        # cache size = the cached-token count every call reports; storage is billed on this
        "cache_tokens": calls[0][2] if calls else 0,
        "calls": calls,
        "results": results,
        # Dataset rows this run's calls covered — what per-row cost divides by. Two calls per
        # row, so a run whose results file is missing (killed before its first record, or
        # moved) still gets a usable estimate rather than dropping out of the per-row charts.
        "rows": results["rows"] if results else len(calls) // 2,
    }


def build_payload(root: str) -> dict:
    runs = []
    for model_dir in sorted(d for d in glob.glob(os.path.join(root, "*")) if os.path.isdir(d)):
        model = os.path.basename(model_dir)
        for benchmark, meta in BENCHMARKS.items():
            run_dir = os.path.join(model_dir, meta["subdir"]) if meta["subdir"] else model_dir
            if not os.path.isdir(run_dir):
                continue
            for path in sorted(glob.glob(os.path.join(run_dir, "*_times.pkl"))):
                try:
                    run = load_run(path, model, benchmark)
                except Exception as exc:  # a truncated or half-written pickle shouldn't kill the build
                    print(f"  ! could not read {os.path.relpath(path, PROJECT_ROOT)}: {exc}")
                    continue
                if run is None:
                    print(f"  ! unrecognized filename, skipping: {os.path.relpath(path, PROJECT_ROOT)}")
                    continue
                runs.append(run)

    # Newest run per full config, so "latest per config" pools one run per setting rather
    # than counting a repeated run twice. The benchmark is part of the config: the same flags
    # against FOLIO and NARS-Reasoning are two runs.
    def config_key(run: dict) -> tuple:
        return (run["benchmark"], run["model"], run["language"], run["shots"],
                run["context_cache"], run["difficulty"])

    newest: dict[tuple, str] = {}
    for run in runs:
        if config_key(run) not in newest or run["timestamp"] > newest[config_key(run)]:
            newest[config_key(run)] = run["timestamp"]
    for run in runs:
        run["is_latest"] = run["timestamp"] == newest[config_key(run)]

    # Provider order is PROVIDERS' order, then model name; difficulty ranks easy -> medium ->
    # hard -> mixed, never alphabetically (DIFFICULTY_RANK in nars_reasoning_dashboard.py).
    provider_rank = {key: index for index, key in enumerate(PROVIDERS)}
    benchmark_rank = {key: index for index, key in enumerate(BENCHMARKS)}
    runs.sort(key=lambda r: (benchmark_rank[r["benchmark"]], provider_rank[r["provider"]], r["model"],
                             r["language"], r["context_cache"],
                             DIFFICULTY_RANK[r["fewshot_difficulty"]],
                             DIFFICULTY_RANK[r["eval_difficulty"]], r["timestamp"]))

    pricing = {m: PRICING.get(m, FALLBACK_PRICE) for m in {r["model"] for r in runs}}
    return {
        "generated_at": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
        "root": os.path.relpath(root, PROJECT_ROOT),
        "context_cache_names": {str(k): v for k, v in CONTEXT_CACHE_NAMES.items()},
        "difficulty_names": DIFFICULTY_NAMES,
        "providers": [{"key": key, "name": meta["name"], "css": meta["css"]}
                      for key, meta in PROVIDERS.items()],
        "benchmarks": [{"key": key, "name": meta["name"], "eval_difficulty": meta["eval_difficulty"]}
                       for key, meta in BENCHMARKS.items()],
        "default_benchmark": DEFAULT_BENCHMARK,
        "cache_ttl_seconds": CACHE_TTL_SECONDS,
        "pricing": pricing,
        "priced_models": sorted(PRICING),
        "runs": runs,
    }


APP_JS = r"""
const DATA = JSON.parse(document.getElementById("viz-data").textContent);
const RUNS = DATA.runs;
const PRICING = DATA.pricing;
const CACHE_TTL = DATA.cache_ttl_seconds;
const PRICED = new Set(DATA.priced_models);

const CONTEXT_NAMES = DATA.context_cache_names;
const DIFF_NAMES = DATA.difficulty_names;
const ctxName = v => CONTEXT_NAMES[String(v)] || `context ${v}`;
const diffName = v => DIFF_NAMES[v] || v;

// Difficulty sorts easy -> medium -> hard -> mixed, never alphabetically — the key order of
// DIFFICULTY_NAMES on the Python side, carried through JSON.
const DIFF_ORDER = Object.keys(DIFF_NAMES);
const diffRank = v => { const i = DIFF_ORDER.indexOf(v); return i < 0 ? DIFF_ORDER.length : i; };
const byDifficulty = (a, b) => diffRank(a) - diffRank(b);

// Only benchmarks with at least one timing file are offered.
const BENCHMARKS = DATA.benchmarks.filter(b => RUNS.some(r => r.benchmark === b.key));
const benchMeta = key => BENCHMARKS.find(b => b.key === key) || {};
const benchName = key => benchMeta(key).name || key;
const runsOfBenchmark = key => RUNS.filter(r => r.benchmark === key);
// FOLIO rows carry no difficulty, so its eval letter selected nothing (see the reasoning
// dashboard); the chip row for it is dropped rather than offered as a filter over nothing.
const hasEvalAxis = () => benchMeta(state.benchmark).eval_difficulty !== false;

// Providers in registry order; each owns one series colour, used everywhere a bar or point
// stands for a model, so hue reads as "which company" across every card.
const PROVIDERS = DATA.providers;
const providerMeta = key => PROVIDERS.find(p => p.key === key) || PROVIDERS[PROVIDERS.length - 1];
const providerName = key => providerMeta(key).name;
const providerColor = key => css(providerMeta(key).css);
const providerRank = key => PROVIDERS.findIndex(p => p.key === key);

// Model identity is fixed by the full run list, never by what survives a filter, so removing
// one model never repaints or reorders the others. Models sort under their provider.
const PROVIDER_OF = Object.fromEntries(RUNS.map(r => [r.model, r.provider]));
const providerOf = model => PROVIDER_OF[model];
const byModel = (a, b) => providerRank(providerOf(a)) - providerRank(providerOf(b)) || a.localeCompare(b);
const MODELS = [...new Set(RUNS.map(r => r.model))].sort(byModel);
const modelColor = m => providerColor(providerOf(m));

// Output languages in the order the reasoning dashboard lists them — FOL (the reference
// paper's two-stage arm), then the two direct arms — so a model's bars stack the same way on
// both pages. An unknown language sorts last rather than breaking the page.
const LANGUAGE_ORDER = ["fol", "narsese", "driftscript"];
const langRank = key => { const i = LANGUAGE_ORDER.indexOf(key); return i < 0 ? LANGUAGE_ORDER.length : i; };
const byLanguage = (a, b) => langRank(a) - langRank(b);

// Context levels present anywhere in the file, ascending. Level 0 (no cached reference
// material) is the baseline every other level's delta is measured against.
const CONTEXT_LEVELS = [...new Set(RUNS.map(r => String(r.context_cache)))].sort();
const BASELINE_CONTEXT = "0";

// per-call array layout, mirroring load_run()
const C_ELAPSED = 0, C_PROMPT = 1, C_CACHED = 2, C_OUTPUT = 3, C_THOUGHTS = 4;

const CALL_KINDS = [
  { key: "context",  name: "Context call",  css: "--series-1" },
  { key: "question", name: "Question call", css: "--series-2" },
];

// Token stack and cost stack use the same three hues for the same three things, so the
// two charts read as one story. Storage is neutral grey: it is an estimate, not measured.
const TOKEN_PARTS = [
  { key: "prompt",   name: "Prompt",   css: "--series-1" },
  { key: "output",   name: "Output",   css: "--series-3" },
  { key: "thoughts", name: "Thinking", css: "--series-2" },
];
const COST_PARTS = [
  { key: "input",    name: "Input",         css: "--series-1" },
  { key: "output",   name: "Output",        css: "--series-3" },
  { key: "thinking", name: "Thinking",      css: "--series-2" },
  { key: "storage",  name: "Cache storage", css: "--text-muted" },
];

/** Every filter chip set, opened to everything the given benchmark actually has. The other
 *  benchmark's models and settings are not a subset of this one's, so a selection carried
 *  across a switch could silently filter the new benchmark down to nothing. */
const filterSets = key => {
  const runs = runsOfBenchmark(key);
  const set = field => new Set(runs.map(r => String(r[field])));
  return {
    providers: set("provider"),
    models: set("model"),
    languages: set("language"),
    contexts: set("context_cache"),
    fewshots: set("fewshot_difficulty"),
    evals: set("eval_difficulty"),
  };
};

const INITIAL_BENCHMARK =
  (BENCHMARKS.find(b => b.key === DATA.default_benchmark) || BENCHMARKS[0] || { key: null }).key;

const state = {
  benchmark: INITIAL_BENCHMARK,
  ...filterSets(INITIAL_BENCHMARK),
  runMode: "latest",
  engine: "driftnars",
  excludeStalls: true,
  views: {},
};

/* ------------------------------------------------------------------ formatting */
const fmtUSD = v => v >= 1 ? "$" + v.toFixed(2) : "$" + v.toFixed(4);
/** Axis ticks pick one decimal count from the scale's own magnitude, so a single axis
 *  never mixes "$0.0000" with "$1.00". */
const fmtUSDAxis = (v, max) => "$" + v.toFixed(max >= 1 ? 2 : max >= 0.1 ? 3 : 4);
const fmtSec = v => v >= 100 ? v.toFixed(0) + "s" : v >= 10 ? v.toFixed(1) + "s" : v.toFixed(2) + "s";
/** Like fmtSec, but one decimal count per axis chosen from the scale's magnitude. */
const fmtSecAxis = (v, max) => v.toFixed(max >= 10 ? 0 : max >= 1 ? 1 : 2) + "s";
const fmtTokens = n => n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1) + "k" : String(Math.round(n));

/** Round axis ticks to 1/2/5 x a power of ten. */
function niceTicks(max, target) {
  if (!(max > 0)) return [0];
  const raw = max / (target || 5);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const ticks = [];
  for (let t = 0; t <= max * 1.0001; t += step) ticks.push(t);
  return ticks;
}

/* ------------------------------------------------------------------ selection */
function selectedRuns() {
  return RUNS.filter(r =>
    r.benchmark === state.benchmark &&
    state.providers.has(r.provider) &&
    state.models.has(r.model) &&
    state.languages.has(r.language) &&
    state.contexts.has(String(r.context_cache)) &&
    state.fewshots.has(r.fewshot_difficulty) &&
    state.evals.has(r.eval_difficulty) &&
    (state.runMode === "all" || r.is_latest));
}

/** A run's full identity — only for the per-call hover and the call table, where the reader
 *  has deliberately drilled below the model. Nothing else on the page names a run. */
function runSettings(run) {
  const evalPart = hasEvalAxis() ? `→${diffName(run.eval_difficulty)}` : "";
  return `${run.language} · ${ctxName(run.context_cache)} · ${run.shots}-shot · ` +
         `${diffName(run.fewshot_difficulty)}${evalPart} · ${run.timestamp.slice(4, 8)} ${run.timestamp.slice(9, 13)}`;
}
const runLabel = run => `${run.model} · ${runSettings(run)}`;

/* ------------------------------------------------------------------ stalls
 * Latency tracks generated tokens almost perfectly (r ~ 0.99), so a call taking far longer
 * than its own token count predicts is a stall, not work. The reference rate is the median
 * seconds-per-token across every call of that model in the file — computed once over the
 * whole dataset (both benchmarks), so filtering never moves the threshold. */
const MODEL_RATE = {};
for (const model of MODELS) {
  const rates = [];
  for (const run of RUNS) {
    if (run.model !== model) continue;
    for (const c of run.calls) {
      const gen = c[C_OUTPUT] + c[C_THOUGHTS];
      if (gen > 0) rates.push(c[C_ELAPSED] / gen);
    }
  }
  MODEL_RATE[model] = median(rates) || 0;
}
const STALL_FACTOR = 4, STALL_FLOOR_SECONDS = 5;
function isStalled(run, call) {
  const gen = call[C_OUTPUT] + call[C_THOUGHTS];
  const predicted = MODEL_RATE[run.model] * gen;
  return gen > 0 && call[C_ELAPSED] > STALL_FACTOR * predicted && call[C_ELAPSED] > STALL_FLOOR_SECONDS;
}

/** Flatten runs into per-call records, honouring the stall filter. */
function callsOf(runs, { includeStalls = false } = {}) {
  const out = [];
  for (const run of runs) {
    run.calls.forEach((c, i) => {
      const stalled = isStalled(run, c);
      if (stalled && !includeStalls && state.excludeStalls) return;
      out.push({
        run, index: i,
        kind: i % 2 === 0 ? "context" : "question",
        row: Math.floor(i / 2),
        elapsed: c[C_ELAPSED],
        prompt: c[C_PROMPT],
        cached: c[C_CACHED],
        fresh: c[C_PROMPT] - c[C_CACHED],
        output: c[C_OUTPUT],
        thoughts: c[C_THOUGHTS],
        gen: c[C_OUTPUT] + c[C_THOUGHTS],
        stalled,
      });
    });
  }
  return out;
}
const stallCount = runs =>
  runs.reduce((n, run) => n + run.calls.filter(c => isStalled(run, c)).length, 0);

/* ------------------------------------------------------------------ cost */
const priceOf = run => PRICING[run.model] || { input: 0, output: 0, cache_hit: 0, storage: 0 };

/** Cost of one call, split into the buckets the charts stack. */
function callCost(run, call) {
  const p = priceOf(run);
  const cached = call[C_CACHED], fresh = call[C_PROMPT] - cached;
  return {
    cacheHit: cached * p.cache_hit / 1e6,
    fresh: fresh * p.input / 1e6,
    output: call[C_OUTPUT] * p.output / 1e6,
    thinking: call[C_THOUGHTS] * p.output / 1e6,
  };
}

/** Cost of a whole run, including the once-per-run cache storage estimate. */
function runCost(run) {
  const acc = { input: 0, output: 0, thinking: 0, storage: 0, cacheHit: 0, fresh: 0 };
  for (const call of run.calls) {
    const c = callCost(run, call);
    acc.cacheHit += c.cacheHit; acc.fresh += c.fresh;
    acc.output += c.output; acc.thinking += c.thinking;
  }
  acc.input = acc.cacheHit + acc.fresh;
  acc.storage = run.cache_tokens * (CACHE_TTL / 3600) * priceOf(run).storage / 1e6;
  acc.total = acc.input + acc.output + acc.thinking + acc.storage;
  return acc;
}
const sumCost = runs => runs.reduce((acc, run) => {
  const c = runCost(run);
  for (const k of Object.keys(c)) acc[k] = (acc[k] || 0) + c[k];
  return acc;
}, {});
/** The same buckets divided by dataset rows — the figure that survives runs of different
 *  size (30-row per-split runs beside 90-row full-sample ones) and different counts. */
function costPerRow(runs) {
  const rows = sumRows(runs);
  const total = sumCost(runs);
  const out = {};
  for (const k of Object.keys(total)) out[k] = rows ? total[k] / rows : 0;
  out.rows = rows;
  return out;
}

const correctOf = run => run.results ? (run.results.correct[state.engine] || 0) : 0;
const rowsOf = run => run.rows;
const sumRows = runs => runs.reduce((n, r) => n + rowsOf(r), 0);
const sumCorrect = runs => runs.reduce((n, r) => n + correctOf(r), 0);
// Accuracy only over runs whose results file exists; a run with no results has no answers
// to be right or wrong about and must not pull the denominator up.
const scoredRows = runs => runs.filter(r => r.results).reduce((n, r) => n + r.results.rows, 0);

/* ------------------------------------------------------------------ grouping
 * The comparison unit is the model (under its provider), split only by output language —
 * DriftScript and Narsese prompts differ in length and the two are never pooled. Everything
 * else that varies between runs (shots, difficulties, timestamp) is pooled inside the group;
 * the context level keeps its own bars within a group, since caching is what moves the
 * prompt size. */
function modelGroups(runs) {
  const map = new Map();
  for (const run of runs) {
    const key = `${run.model}|${run.language}`;
    if (!map.has(key)) {
      map.set(key, {
        key, model: run.model, provider: run.provider, language: run.language,
        label: `${run.model} · ${run.language}`,
        runs: [],
        byContext: new Map(),
      });
    }
    const group = map.get(key);
    group.runs.push(run);
    const ck = String(run.context_cache);
    if (!group.byContext.has(ck)) group.byContext.set(ck, []);
    group.byContext.get(ck).push(run);
  }
  return [...map.values()].sort((a, b) => byModel(a.model, b.model) || byLanguage(a.language, b.language));
}

/** One model's pooled figures — the row of the comparison table and the tooltip everywhere
 *  else. Latency and token figures are medians over calls; cost is per dataset row. */
function summarize(runs) {
  const calls = callsOf(runs);
  const live = calls.filter(c => c.gen > 0 && !c.stalled);
  const rows = sumRows(runs), correct = sumCorrect(runs), scored = scoredRows(runs);
  const cost = costPerRow(runs);
  // Per-correct divides only the cost of runs that *have* results: a run with no results
  // file spent money but has no answers to be credited with, and charging its cost to the
  // other runs' correct answers would overstate every model that had one killed early.
  const scoredCost = sumCost(runs.filter(r => r.results)).total || 0;
  return {
    runs: runs.length, rows, calls: calls.length, stalls: stallCount(runs),
    p50: median(calls.map(c => c.elapsed)), p90: quantile(calls.map(c => c.elapsed), 0.9),
    rate: median(live.map(c => c.gen / c.elapsed)),
    prompt: median(calls.map(c => c.prompt)), cached: median(calls.map(c => c.cached)),
    output: median(calls.map(c => c.output)), thoughts: median(calls.map(c => c.thoughts)),
    gen: median(calls.map(c => c.gen)),
    costPerRow: cost.total, thinkingShare: cost.total ? cost.thinking / cost.total : 0,
    correct, scored, accuracy: scored ? correct / scored : null,
    perCorrect: correct ? scoredCost / correct : null,
    priced: runs.every(r => PRICED.has(r.model)),
  };
}

/* ------------------------------------------------------------------ controls */
function renderControls() {
  const box = document.getElementById("controls");
  clear(box);
  const inBench = runsOfBenchmark(state.benchmark);
  const uniq = (key, cmp) => [...new Set(inBench.map(r => String(r[key])))].sort(cmp);

  if (BENCHMARKS.length > 1) {
    box.append(radioGroup("Benchmark", BENCHMARKS.map(b => ({ value: b.key, name: b.name })),
      state.benchmark, v => { state.benchmark = v; Object.assign(state, filterSets(v)); }));
  }
  box.append(chipGroup("Provider", uniq("provider", (a, b) => providerRank(a) - providerRank(b)),
    state.providers, providerName));
  box.append(chipGroup("Model", uniq("model", byModel), state.models));
  box.append(chipGroup("Language", uniq("language", byLanguage), state.languages));
  box.append(chipGroup("Context used", uniq("context_cache"), state.contexts, ctxName));
  box.append(chipGroup("Few-shot difficulty", uniq("fewshot_difficulty", byDifficulty), state.fewshots, diffName));
  if (hasEvalAxis()) {
    box.append(chipGroup("Eval difficulty", uniq("eval_difficulty", byDifficulty), state.evals, diffName));
  }
  box.append(radioGroup("Runs pooled", [
    { value: "latest", name: "Latest per config" },
    { value: "all", name: "All runs" },
  ], state.runMode, v => { state.runMode = v; }));
  box.append(radioGroup("Stalled calls", [
    { value: "exclude", name: "Excluded" },
    { value: "include", name: "Included" },
  ], state.excludeStalls ? "exclude" : "include", v => { state.excludeStalls = v === "exclude"; }));
  box.append(radioGroup("Correct answers from", [
    { value: "driftnars", name: "DriftNARS" },
    { value: "ona", name: "ONA" },
  ], state.engine, v => { state.engine = v; }));
}

const providerLegend = runs =>
  legendRow(PROVIDERS.filter(p => runs.some(r => r.provider === p.key))
    .map(p => ({ name: p.name, color: css(p.css) })), "Provider");

/* ------------------------------------------------------------------ tiles */
function renderTiles(runs) {
  const box = document.getElementById("tiles");
  clear(box);
  const s = summarize(runs);
  const models = new Set(runs.map(r => r.model)), providers = new Set(runs.map(r => r.provider));
  const calls = callsOf(runs);
  const tokens = calls.reduce((sum, c) => sum + c.prompt + c.gen, 0);

  box.append(statTile("Models compared", String(models.size),
    `${providers.size} provider${providers.size === 1 ? "" : "s"} · ${runs.length} run${runs.length === 1 ? "" : "s"} pooled`));
  box.append(statTile("API calls", fmtInt(calls.length),
    s.stalls ? `${s.stalls} stalled ${state.excludeStalls ? "excluded" : "included"}` : "no stalls"));
  box.append(statTile("Median call", fmtSec(s.p50), `p90 ${fmtSec(s.p90)}`));
  box.append(statTile("Tokens", fmtTokens(tokens),
    `${fmtTokens(calls.reduce((sum, c) => sum + c.thoughts, 0))} thinking`));
  box.append(statTile("Est. cost per row", fmtUSD(s.costPerRow),
    `${fmtPct(s.thinkingShare, 1)} is thinking · ${fmtUSD(s.costPerRow * s.rows)} in all`));
  box.append(statTile("Per correct answer", s.perCorrect === null ? "—" : fmtUSD(s.perCorrect),
    `${s.correct} correct of ${s.scored} scored`));
}

/* ------------------------------------------------------------------ 0. model comparison */
function renderOverview(runs) {
  const card = document.getElementById("card-overview");
  const engineName = state.engine === "ona" ? "ONA" : "DriftNARS";
  cardHeader(card, "overview", "Models compared",
    `Every selected run pooled per model, under its provider — a provider row is all of its ` +
    `models together. Latency and token figures are medians over API calls; cost is per ` +
    `${benchName(state.benchmark)} row at paid-tier list prices; accuracy is the share of ` +
    `scored rows ${engineName} answered correctly. The provider's colour is the one every ` +
    `chart below uses for its models.`,
    false);
  if (!runs.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  card.append(providerLegend(runs));

  const columns = [
    { name: "Provider / model" }, { name: "Runs", num: true }, { name: "Rows", num: true },
    { name: "Calls", num: true }, { name: "Median call", num: true }, { name: "p90", num: true },
    { name: "Throughput", num: true }, { name: "Prompt / call", num: true },
    { name: "Generated / call", num: true }, { name: "Cost / row", num: true },
    { name: `Accuracy (${engineName})`, num: true }, { name: "Cost / correct", num: true },
  ];
  const cells = (s, priced) => [
    String(s.runs), fmtInt(s.rows), fmtInt(s.calls), fmtSec(s.p50), fmtSec(s.p90),
    s.rate ? fmtInt(s.rate) + " tok/s" : "—", fmtInt(s.prompt), fmtInt(s.gen),
    priced ? fmtUSD(s.costPerRow) : "no price",
    s.accuracy === null ? "—" : fmtPct(s.correct, s.scored),
    !priced ? "no price" : s.perCorrect === null ? "—" : fmtUSD(s.perCorrect),
  ];

  const rows = [];
  for (const provider of PROVIDERS) {
    const own = runs.filter(r => r.provider === provider.key);
    if (!own.length) continue;
    const swatch = el("span", { class: "swatch", style: `background:${css(provider.css)}` });
    const head = el("span", { class: "provider" }, swatch, el("strong", { text: provider.name }));
    rows.push([head, ...cells(summarize(own), own.every(r => PRICED.has(r.model)))]);
    for (const model of MODELS) {
      const mine = own.filter(r => r.model === model);
      if (!mine.length) continue;
      rows.push([el("span", { class: "model", text: model }), ...cells(summarize(mine), PRICED.has(model))]);
    }
  }
  card.append(dataTable(columns, rows));
}

/* ------------------------------------------------------------------ 1. latency vs tokens */
function renderLatency(runs) {
  const card = document.getElementById("card-latency");
  const stalls = stallCount(runs);
  const view = cardHeader(card, "latency", "Call latency vs generated tokens — per model",
    "Every API call, plotted against the tokens it generated (visible output plus thinking). " +
    "Generation is what costs time — prompt size barely registers — so each panel is very close " +
    "to a straight line through the origin, and its slope is the model's throughput. The heavy " +
    "line is the median within each bin. Panels keep their own scales: a model at 3s and one at " +
    "30s would crush each other on a shared axis, so compare slopes and the tokens/s in the title." +
    (stalls ? ` ${stalls} stalled call${stalls === 1 ? "" : "s"} ${state.excludeStalls
      ? "excluded; they generated few tokens but took many seconds, so they would flatten the fit."
      : "included — the points far above the line."}` : ""),
    true);

  const calls = callsOf(runs);
  if (!calls.length) { card.append(el("p", { class: "empty", text: "No calls match the current filters." })); return; }

  // per-model throughput, from the calls actually on screen
  const byModelMap = new Map();
  for (const c of calls) {
    if (!byModelMap.has(c.run.model)) byModelMap.set(c.run.model, []);
    byModelMap.get(c.run.model).push(c);
  }
  const models = [...byModelMap.keys()].sort(byModel);

  if (view === "table") {
    // binned so the table carries the same read as the line, not just one summary row
    const BINS = 6;
    const maxGen = Math.max(...calls.map(c => c.gen), 1);
    const rows = [];
    for (const model of models) {
      const group = byModelMap.get(model);
      for (let b = 0; b < BINS; b++) {
        const lo = maxGen * b / BINS, hi = maxGen * (b + 1) / BINS;
        const inBin = group.filter(c => c.gen >= lo && (c.gen < hi || b === BINS - 1));
        if (!inBin.length) continue;
        const lat = median(inBin.map(c => c.elapsed));
        const gen = median(inBin.map(c => c.gen));
        rows.push([providerName(providerOf(model)), model, `${fmtTokens(lo)}–${fmtTokens(hi)}`,
                   String(inBin.length), fmtInt(gen), fmtSec(lat), lat ? fmtInt(gen / lat) + " tok/s" : "—"]);
      }
    }
    card.append(dataTable(
      [{ name: "Provider" }, { name: "Model" }, { name: "Generated-token bin" }, { name: "Calls", num: true },
       { name: "Median generated", num: true }, { name: "Median latency", num: true },
       { name: "Throughput", num: true }],
      rows));
    return;
  }

  card.append(providerLegend(runs));

  const grid = el("div", { class: "heatgrid" });
  const perRow = Math.min(models.length, 3);
  const panelW = Math.max(300, Math.min(540, (card.clientWidth - 44 - 28 * (perRow - 1)) / perRow));
  const height = 300, padL = 68, padR = 16, padT = 14, padB = 44;  // padL: y ticks + y title

  for (const model of models) {
    const group = byModelMap.get(model);
    const colour = modelColor(model);
    const plotW = panelW - padL - padR, plotH = height - padT - padB;
    const maxX = Math.max(...group.map(c => c.gen), 1);
    const maxY = Math.max(...group.map(c => c.elapsed), 0.1);
    const x = v => padL + plotW * v / maxX;
    const y = v => padT + plotH - plotH * v / maxY;

    const node = svg("svg", { width: panelW, height, role: "img",
      "aria-label": `${model}: API call latency against generated token count` });

    for (const t of niceTicks(maxY, 5)) {
      node.append(svg("line", { x1: padL, y1: y(t), x2: padL + plotW, y2: y(t),
        stroke: css("--grid"), "stroke-width": 1 }));
      node.append(svg("text", { x: padL - 8, y: y(t) + 4, "text-anchor": "end",
        fill: css("--text-muted"), "font-size": 11, text: fmtSecAxis(t, maxY) }));
    }
    for (const t of niceTicks(maxX, 4)) {
      node.append(svg("text", { x: x(t), y: padT + plotH + 20, "text-anchor": "middle",
        fill: css("--text-muted"), "font-size": 11, text: fmtTokens(t) }));
    }
    axisTitle(node, padL + plotW / 2, height - 6, "generated tokens (output + thinking)");
    axisTitle(node, 13, padT + plotH / 2, "call latency", true);
    node.append(svg("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH,
      stroke: css("--axis"), "stroke-width": 1 }));

    for (const c of group) {
      const cx = x(c.gen), cy = y(c.elapsed);
      // 2px surface ring keeps overlapping points legible
      node.append(svg("circle", { cx, cy, r: 3.5, fill: colour,
        stroke: css("--surface-1"), "stroke-width": 2, opacity: c.stalled ? 1 : 0.75 }));
      if (c.stalled) {
        node.append(svg("circle", { cx, cy, r: 7, fill: "none",
          stroke: css("--status-critical"), "stroke-width": 1.5 }));
      }
      // transparent hit area — a 7px dot is a pinpoint nobody lands on
      const hit = svg("circle", { cx, cy, r: 12, fill: "transparent" });
      hoverable(hit, `${runLabel(c.run)} · ${c.kind}`, [
        { value: fmtSec(c.elapsed), label: "elapsed", color: colour },
        { value: fmtInt(c.gen), label: "generated tokens" },
        { value: `${fmtInt(c.output)} + ${fmtInt(c.thoughts)}`, label: "output + thinking" },
        { value: fmtInt(c.prompt), label: "prompt tokens" },
        ...(c.stalled ? [{ value: "stalled", label: "far above its predicted time" }] : []),
      ]);
      node.append(hit);
    }

    // binned median line — the "average time per token count" read
    const BINS = 9;
    const points = [];
    for (let b = 0; b < BINS; b++) {
      const lo = maxX * b / BINS, hi = maxX * (b + 1) / BINS;
      const inBin = group.filter(c => c.gen >= lo && (c.gen < hi || b === BINS - 1));
      if (inBin.length < 3) continue;
      points.push([x(median(inBin.map(c => c.gen))), y(median(inBin.map(c => c.elapsed)))]);
    }
    if (points.length > 1) {
      node.append(svg("polyline", {
        points: points.map(p => p.join(",")).join(" "),
        fill: "none", stroke: colour, "stroke-width": 2,
        "stroke-linejoin": "round", "stroke-linecap": "round",
      }));
    }

    const rate = median(group.filter(c => c.gen > 0 && !c.stalled).map(c => c.gen / c.elapsed));
    grid.append(el("div", { class: "heatblock" },
      el("h3", { text: `${model} — ${fmtInt(rate)} tokens/s` }),
      el("div", { class: "plot" }, node)));
  }

  card.append(grid);
}

/* ------------------------------------------------------------------ shared bar-chart chrome */
/** Left-labelled groups of horizontal stacked bars — the tokens, cost and call-kind cards
 *  are all this shape. `groups` is [{label, bars: [{parts: [[part, value]...], total, ...}]}];
 *  `annotate(bar, group, node, x0, y)` draws whatever trails or leads the bar. */
function groupedBars(card, groups, { barH, gap = 2, groupPad, padL, padR, axisFmt, axisTitleText, ariaLabel, maxTotal, annotate, tooltip }) {
  const padT = 10, axisH = 50;
  const plotH = groups.reduce((s, g) => s + groupPad + g.bars.length * (barH + gap), 0);
  const width = Math.max(560, card.clientWidth - 44);
  const plotW = width - padL - padR;
  const x = v => plotW * v / maxTotal;

  const node = svg("svg", { width, height: padT + plotH + axisH, role: "img", "aria-label": ariaLabel });
  for (const t of niceTicks(maxTotal, 5)) {
    node.append(svg("line", { x1: padL + x(t), y1: padT, x2: padL + x(t), y2: padT + plotH,
      stroke: css("--grid"), "stroke-width": 1 }));
    node.append(svg("text", { x: padL + x(t), y: padT + plotH + 18, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: axisFmt(t, maxTotal) }));
  }
  node.append(svg("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH,
    stroke: css("--axis"), "stroke-width": 1 }));
  axisTitle(node, padL + plotW / 2, padT + plotH + 38, axisTitleText);

  let cursorY = padT;
  for (const group of groups) {
    const top = cursorY + groupPad / 2;
    const spanH = group.bars.length * (barH + gap) - gap;
    // A provider-coloured cap on the label side says whose model this is without a legend
    // lookup per row.
    if (group.provider) {
      node.append(svg("rect", { x: padL - 6, y: top, width: 3, height: spanH, rx: 1.5,
        fill: providerColor(group.provider) }));
    }
    node.append(svg("text", { x: padL - 14, y: top + spanH / 2 + 4, "text-anchor": "end",
      fill: css("--text-secondary"), "font-size": 12, text: group.label }));

    group.bars.forEach((bar, j) => {
      const y = top + j * (barH + gap);
      let cursor = 0;
      const parts = bar.parts.filter(([, v]) => v > 0);
      parts.forEach(([part, value], idx) => {
        const last = idx === parts.length - 1;
        const w = Math.max(0, x(value) - (last ? 0 : 2));
        const fill = part.color || css(part.css);
        const path = svg("path", {
          d: last ? barPath(padL + x(cursor), y, w, barH, 4) : segPath(padL + x(cursor), y, w, barH),
          fill });
        hoverable(path, tooltip.title(bar, group), tooltip.rows(bar, group, part, value, fill));
        node.append(path);
        cursor += value;
      });
      annotate(bar, group, node, padL + x(bar.total), y + barH / 2 + 4, padL, x);
    });
    cursorY += groupPad + group.bars.length * (barH + gap);
  }
  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------------------------ 2. tokens per call */
function renderTokens(runs) {
  const card = document.getElementById("card-tokens");
  const view = cardHeader(card, "tokens", "Tokens per call — by model and context used",
    "Median tokens per API call for each model and output language, with one bar per context " +
    "level (no cached reference material, few-shot examples, few-shot examples plus the predicate " +
    "context). Cached reference material lands entirely in the prompt; how much of the prompt was " +
    "served from cache — and whether that matters for cost — is the next chart down. Thinking " +
    "tokens are the model's own reasoning, billed as output.",
    true);

  card.append(legendRow(TOKEN_PARTS.map(p => ({ name: p.name, color: css(p.css) }))));

  const groups = modelGroups(runs).map(g => ({
    ...g,
    bars: CONTEXT_LEVELS.filter(ck => g.byContext.has(ck)).map(ck => {
      const calls = callsOf(g.byContext.get(ck));
      const bar = {
        context: ck, n: calls.length,
        prompt: median(calls.map(c => c.prompt)),
        cached: median(calls.map(c => c.cached)),
        output: median(calls.map(c => c.output)),
        thoughts: median(calls.map(c => c.thoughts)),
      };
      bar.total = bar.prompt + bar.output + bar.thoughts;
      bar.parts = TOKEN_PARTS.map(p => [p, bar[p.key]]);
      return bar;
    }),
  })).filter(g => g.bars.length);

  if (!groups.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Provider" }, { name: "Model · language" }, { name: "Context used" }, { name: "Calls", num: true },
       { name: "Prompt", num: true }, { name: "of which cached", num: true }, { name: "Output", num: true },
       { name: "Thinking", num: true }, { name: "Total", num: true }],
      groups.flatMap(g => g.bars.map(b => [
        providerName(g.provider), g.label, ctxName(b.context), String(b.n),
        fmtInt(b.prompt), fmtInt(b.cached), fmtInt(b.output), fmtInt(b.thoughts), fmtInt(b.total),
      ]))));
    return;
  }

  groupedBars(card, groups, {
    barH: 18, groupPad: 18, padL: 290, padR: 300,  // fits "few-shot + predicate context 8.5k · +8.4k prompt"
    axisFmt: fmtTokens, axisTitleText: "median tokens per API call",
    ariaLabel: "Stacked bars of median tokens per call, by model and how much context was cached",
    maxTotal: Math.max(...groups.flatMap(g => g.bars.map(b => b.total)), 1),
    tooltip: {
      title: (bar, group) => `${group.label} · ${ctxName(bar.context)}`,
      rows: (bar, group, part, value, fill) => [
        { value: fmtInt(value), label: `median ${part.name.toLowerCase()} tokens`, color: fill },
        { value: fmtInt(bar.total), label: "median total" },
        { value: fmtInt(bar.cached), label: "median prompt tokens served from cache" },
        { value: String(bar.n), label: "calls" },
      ],
    },
    annotate: (bar, group, node, xEnd, yMid) => {
      // Each non-baseline level carries its prompt delta against level 0 — the whole point
      // of the comparison; the baseline itself has nothing to compare to. It trails the
      // value rather than sitting in the label gutter, where a two-bar group's label would
      // land on top of it.
      const base = group.bars.find(b => b.context === BASELINE_CONTEXT);
      const delta = bar.context !== BASELINE_CONTEXT && base
        ? ` · +${fmtTokens(bar.prompt - base.prompt)} prompt` : "";
      trailingLabel(node, xEnd + 9, yMid, `${ctxName(bar.context)} ${fmtTokens(bar.total)}`, delta);
    },
  });
}

/** A bar's value label with an optional muted comparison after it. */
function trailingLabel(node, x, y, text, muted) {
  const label = svg("text", { x, y, fill: css("--text-secondary"), "font-size": 11,
    "font-variant-numeric": "tabular-nums" });
  label.append(svg("tspan", { text }));
  if (muted) label.append(svg("tspan", { fill: css("--text-muted"), "font-size": 10.5, text: muted }));
  node.append(label);
}

/* ------------------------------------------------------------------ 3. cost per row */
function renderCost(runs) {
  const card = document.getElementById("card-cost");
  const view = cardHeader(card, "cost", "Estimated cost per dataset row — by model and context used",
    `What one ${benchName(state.benchmark)} row (two calls, plus any retry) costs at paid-tier ` +
    `list prices, pooled over the selected runs of each model. Per row rather than per run, so ` +
    `30-row per-split runs and 90-row full-sample runs are on one scale. Cache storage assumes ` +
    `one cache per run held for the ${Math.round(CACHE_TTL / 60)}-minute TTL the pipeline ` +
    `requests — the pickles record no cache lifetime, so that segment is the one estimate here, ` +
    `and it is a Gemini concept: Claude and OpenAI price caching as a write premium instead, ` +
    `which is not modelled, so their cached-input cost is slightly understated. Thinking tokens ` +
    `bill at the output rate.`,
    true);

  card.append(legendRow(COST_PARTS.map(p => ({ name: p.name, color: css(p.css) }))));

  const groups = modelGroups(runs).map(g => ({
    ...g,
    bars: CONTEXT_LEVELS.filter(ck => g.byContext.has(ck)).map(ck => {
      const groupRuns = g.byContext.get(ck);
      const cost = costPerRow(groupRuns);
      return { context: ck, runs: groupRuns, cost, total: cost.total,
               parts: COST_PARTS.map(p => [p, cost[p.key] || 0]),
               priced: groupRuns.every(r => PRICED.has(r.model)) };
    }),
  })).filter(g => g.bars.length);

  if (!groups.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Provider" }, { name: "Model · language" }, { name: "Context used" }, { name: "Rows", num: true },
       { name: "Input", num: true }, { name: "Output", num: true }, { name: "Thinking", num: true },
       { name: "Storage", num: true }, { name: "Per row", num: true }],
      groups.flatMap(g => g.bars.map(b => [
        providerName(g.provider), g.label, ctxName(b.context), fmtInt(b.cost.rows),
        fmtUSD(b.cost.input), fmtUSD(b.cost.output), fmtUSD(b.cost.thinking),
        fmtUSD(b.cost.storage), fmtUSD(b.cost.total),
      ]))));
    return;
  }

  groupedBars(card, groups, {
    barH: 18, groupPad: 18, padL: 290, padR: 290,  // fits "few-shot + predicate context $0.0687 · 3.01× no-context"
    axisFmt: fmtUSDAxis, axisTitleText: "estimated cost per dataset row (USD)",
    ariaLabel: "Stacked bars of estimated cost per dataset row by model and cost component",
    maxTotal: Math.max(...groups.flatMap(g => g.bars.map(b => b.total)), 1e-9),
    tooltip: {
      title: (bar, group) => `${group.label} · ${ctxName(bar.context)}`,
      rows: (bar, group, part, value, fill) => [
        { value: fmtUSD(value), label: `${part.name.toLowerCase()} per row`, color: fill },
        { value: fmtPct(value, bar.cost.total), label: "of row cost" },
        { value: `${fmtUSD(bar.cost.cacheHit)} / ${fmtUSD(bar.cost.fresh)}`, label: "cache-hit / fresh input per row" },
        { value: fmtUSD(bar.cost.total), label: "per row" },
        { value: `${fmtInt(bar.cost.rows)} rows · ${bar.runs.length} run${bar.runs.length === 1 ? "" : "s"}`, label: "pooled" },
      ],
    },
    annotate: (bar, group, node, xEnd, yMid, padL) => {
      const base = group.bars.find(b => b.context === BASELINE_CONTEXT);
      const ratio = bar.context !== BASELINE_CONTEXT && base && base.cost.total > 0
        ? ` · ${(bar.cost.total / base.cost.total).toFixed(2)}× no-context` : "";
      trailingLabel(node, xEnd + 9, yMid, `${ctxName(bar.context)} ${fmtUSD(bar.cost.total)}`, ratio);
      if (!bar.priced) {
        node.append(svg("text", { x: padL + 8, y: yMid,
          fill: css("--text-muted"), "font-size": 10.5, text: "no price for this model" }));
      }
    },
  });
}

/* ------------------------------------------------------------------ 4. cost per correct */
function renderValue(runs) {
  const card = document.getElementById("card-value");
  const engineName = state.engine === "ona" ? "ONA" : "DriftNARS";
  const view = cardHeader(card, "value", "Cost per correct answer — by model",
    `Each model's pooled cost divided by the rows ${engineName} answered correctly from its ` +
    "translations, joined from every run's results file. A cheap model that fails translation " +
    "more often is not necessarily cheaper per answer — this is the chart that settles it, and " +
    "the one to read across providers. Runs with no results file contribute cost but no answers, " +
    "so they are left out here.",
    true);

  const rows = modelGroups(runs.filter(r => r.results)).map(g => {
    const s = summarize(g.runs);
    return { group: g, s, perCorrect: s.perCorrect, priced: PRICED.has(g.model) };
  }).sort((a, b) => (a.perCorrect ?? Infinity) - (b.perCorrect ?? Infinity));

  if (!rows.length) { card.append(el("p", { class: "empty", text: "No runs with a matching results file." })); return; }

  card.append(providerLegend(runs));

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Provider" }, { name: "Model · language" }, { name: "Rows", num: true },
       { name: "Correct", num: true }, { name: `Accuracy (${engineName})`, num: true },
       { name: "Per row", num: true }, { name: "Per correct", num: true }],
      rows.map(r => [providerName(r.group.provider), r.group.label, fmtInt(r.s.scored), String(r.s.correct),
                     r.s.accuracy === null ? "—" : fmtPct(r.s.correct, r.s.scored),
                     r.priced ? fmtUSD(r.s.costPerRow) : "no price",
                     !r.priced ? "no price" : r.perCorrect === null ? "—" : fmtUSD(r.perCorrect)])));
    return;
  }

  // padR fits the value label plus the "NN/NN correct" annotation that trails it
  const barH = 18, rowH = 30, padL = 290, padR = 190, padT = 10, axisH = 50;
  const plotH = rows.length * rowH;
  const width = Math.max(560, card.clientWidth - 44);
  const plotW = width - padL - padR;
  const maxV = Math.max(...rows.map(r => r.perCorrect || 0), 1e-9);
  const x = v => plotW * v / maxV;

  const node = svg("svg", { width, height: padT + plotH + axisH, role: "img",
    "aria-label": "Bars of estimated cost per correct answer, per model and language" });
  for (const t of niceTicks(maxV, 5)) {
    node.append(svg("line", { x1: padL + x(t), y1: padT, x2: padL + x(t), y2: padT + plotH,
      stroke: css("--grid"), "stroke-width": 1 }));
    node.append(svg("text", { x: padL + x(t), y: padT + plotH + 18, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: fmtUSDAxis(t, maxV) }));
  }
  node.append(svg("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH,
    stroke: css("--axis"), "stroke-width": 1 }));
  axisTitle(node, padL + plotW / 2, padT + plotH + 38,
    `estimated cost per answer ${engineName} got right (USD)`);

  rows.forEach((r, i) => {
    const y = padT + i * rowH + (rowH - barH) / 2;
    const colour = providerColor(r.group.provider);
    node.append(svg("text", { x: padL - 12, y: y + barH / 2 + 4, "text-anchor": "end",
      fill: css("--text-secondary"), "font-size": 12, text: r.group.label }));
    const value = r.perCorrect || 0;
    const path = svg("path", { d: barPath(padL, y, Math.max(x(value), 0.5), barH, 4), fill: colour });
    hoverable(path, `${providerName(r.group.provider)} · ${r.group.label}`, [
      { value: r.perCorrect === null ? "—" : fmtUSD(r.perCorrect), label: "per correct answer", color: colour },
      { value: fmtUSD(r.s.costPerRow), label: "per row" },
      { value: `${r.s.correct} / ${r.s.scored}`, label: `correct (${engineName})` },
      { value: `${r.s.runs} run${r.s.runs === 1 ? "" : "s"}`, label: "pooled" },
    ]);
    node.append(path);
    node.append(svg("text", { x: padL + x(value) + 9, y: y + barH / 2 + 4,
      fill: css("--text-secondary"), "font-size": 11, "font-variant-numeric": "tabular-nums",
      text: !r.priced ? "no price for this model" : r.perCorrect === null ? "no correct answers" : fmtUSD(r.perCorrect) }));
    if (r.priced && r.perCorrect !== null) {
      node.append(svg("text", { x: padL + x(value) + 66, y: y + barH / 2 + 4,
        fill: css("--text-muted"), "font-size": 10.5, "font-variant-numeric": "tabular-nums",
        text: `${r.s.correct}/${r.s.scored} correct` }));
    }
  });

  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------------------------ 5. latency spread */
function renderSpread(runs) {
  const card = document.getElementById("card-spread");
  const view = cardHeader(card, "spread", "Latency spread — per model",
    "Median and 90th-percentile call latency over every pooled call of the model, with its " +
    "slowest call annotated. The gap between p90 and max is where stalls live — a single call " +
    "can dwarf a model's typical latency. Max always includes stalled calls regardless of the " +
    "filter, so nothing hides here.",
    true);

  card.append(legendRow([
    { name: "Median", color: css("--series-1") },
    { name: "p90", color: css("--series-3") },
  ]));

  const rows = MODELS.map(model => {
    const own = runs.filter(r => r.model === model);
    if (!own.length) return null;
    const kept = callsOf(own).map(c => c.elapsed);
    const all = own.flatMap(r => r.calls.map(c => c[C_ELAPSED]));
    return {
      model, provider: providerOf(model), calls: kept.length,
      p50: median(kept), p90: quantile(kept, 0.9),
      max: Math.max(...all), stalls: stallCount(own),
    };
  }).filter(Boolean);
  if (!rows.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Provider" }, { name: "Model" }, { name: "Calls", num: true }, { name: "Median", num: true },
       { name: "p90", num: true }, { name: "Max", num: true }, { name: "Stalled calls", num: true }],
      rows.map(r => [providerName(r.provider), r.model, fmtInt(r.calls), fmtSec(r.p50), fmtSec(r.p90),
                     fmtSec(r.max), String(r.stalls)])));
    return;
  }

  const barH = 14, gap = 2, groupPad = 16, padL = 290, padR = 150, padT = 10, axisH = 50;
  const plotH = rows.length * (groupPad + 2 * (barH + gap));
  const width = Math.max(560, card.clientWidth - 44);
  const plotW = width - padL - padR;
  const maxV = Math.max(...rows.map(r => r.p90), 0.1);
  const x = v => plotW * Math.min(v, maxV) / maxV;

  const node = svg("svg", { width, height: padT + plotH + axisH, role: "img",
    "aria-label": "Median and p90 call latency per model" });
  for (const t of niceTicks(maxV, 5)) {
    node.append(svg("line", { x1: padL + x(t), y1: padT, x2: padL + x(t), y2: padT + plotH,
      stroke: css("--grid"), "stroke-width": 1 }));
    node.append(svg("text", { x: padL + x(t), y: padT + plotH + 18, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: fmtSecAxis(t, maxV) }));
  }
  node.append(svg("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH,
    stroke: css("--axis"), "stroke-width": 1 }));
  axisTitle(node, padL + plotW / 2, padT + plotH + 38, "call latency");

  rows.forEach((r, i) => {
    const top = padT + i * (groupPad + 2 * (barH + gap)) + groupPad / 2;
    const spanH = 2 * (barH + gap) - gap;
    node.append(svg("rect", { x: padL - 6, y: top, width: 3, height: spanH, rx: 1.5,
      fill: providerColor(r.provider) }));
    node.append(svg("text", { x: padL - 14, y: top + barH + gap / 2 + 4, "text-anchor": "end",
      fill: css("--text-secondary"), "font-size": 12, text: r.model }));
    [["--series-1", r.p50, "median"], ["--series-3", r.p90, "p90"]].forEach(([slot, value, name], j) => {
      const y = top + j * (barH + gap);
      const path = svg("path", { d: barPath(padL, y, Math.max(x(value), 0.5), barH, 4), fill: css(slot) });
      hoverable(path, `${providerName(r.provider)} · ${r.model}`, [
        { value: fmtSec(value), label: name + " call latency", color: css(slot) },
        { value: fmtSec(r.max), label: "slowest call" },
        { value: `${r.stalls} of ${fmtInt(r.calls + (state.excludeStalls ? r.stalls : 0))}`, label: "stalled calls" },
      ]);
      node.append(path);
    });
    node.append(svg("text", { x: padL + plotW + 10, y: top + barH + gap / 2 + 4,
      fill: css("--text-muted"), "font-size": 10.5, "font-variant-numeric": "tabular-nums",
      text: `max ${fmtSec(r.max)}` + (r.stalls ? ` · ${r.stalls} stalled` : "") }));
  });

  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------------------------ 6. call kind */
function renderCallKind(runs) {
  const card = document.getElementById("card-kind");
  const view = cardHeader(card, "kind", "Context calls vs question calls — by model",
    "Each dataset row costs two API calls: one translating the premise text, one the question. " +
    "The context call is the expensive half — it generates far more tokens, and the latency " +
    "follows directly from that. How much more differs by model: a model that thinks at length " +
    "spends it on the context call.",
    true);

  card.append(legendRow(CALL_KINDS.map(k => ({ name: k.name, color: css(k.css) }))));

  const groups = modelGroups(runs).map(g => ({
    ...g,
    bars: CALL_KINDS.map(kind => {
      const calls = callsOf(g.runs).filter(c => c.kind === kind.key);
      const gen = median(calls.map(c => c.gen));
      return {
        kind, n: calls.length, gen, total: gen,
        elapsed: median(calls.map(c => c.elapsed)),
        parts: [[kind, gen]],
      };
    }).filter(b => b.n),
  })).filter(g => g.bars.length);

  if (!groups.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Provider" }, { name: "Model · language" }, { name: "Call kind" }, { name: "Calls", num: true },
       { name: "Median generated", num: true }, { name: "Median latency", num: true }],
      groups.flatMap(g => g.bars.map(b => [
        providerName(g.provider), g.label, b.kind.name, String(b.n), fmtInt(b.gen), fmtSec(b.elapsed)]))));
    return;
  }

  groupedBars(card, groups, {
    barH: 16, groupPad: 16, padL: 290, padR: 150,
    axisFmt: fmtTokens, axisTitleText: "median generated tokens per call",
    ariaLabel: "Median generated tokens for context versus question calls, per model",
    maxTotal: Math.max(...groups.flatMap(g => g.bars.map(b => b.gen)), 1),
    tooltip: {
      title: (bar, group) => `${group.label} · ${bar.kind.name}`,
      rows: (bar, group, part, value, fill) => [
        { value: fmtInt(bar.gen), label: "median generated tokens", color: fill },
        { value: fmtSec(bar.elapsed), label: "median latency" },
        { value: String(bar.n), label: "calls" },
      ],
    },
    annotate: (bar, group, node, xEnd, yMid) => {
      node.append(svg("text", { x: xEnd + 9, y: yMid,
        fill: css("--text-secondary"), "font-size": 11, "font-variant-numeric": "tabular-nums",
        text: `${fmtInt(bar.gen)} tok · ${fmtSec(bar.elapsed)}` }));
    },
  });
}

/* ------------------------------------------------------------------ 7. call table */
function renderCallTable(runs) {
  const card = document.getElementById("card-calls");
  cardHeader(card, "calls", "Calls",
    "Every API call in the selected runs, with its tokens and computed cost — the one place on " +
    "the page that names the run a call came from. Stalled calls are always listed; the cost " +
    "columns use the same prices as the charts above.",
    false);

  const calls = callsOf(runs, { includeStalls: true });
  card.append(el("div", { class: "drillbar" },
    el("span", { text: `${calls.length} calls · stalled calls are always listed here` })));

  const shown = calls.slice(0, 400);
  card.append(dataTable([
    { name: "Model" }, { name: "Run" }, { name: "#", num: true }, { name: "Kind" }, { name: "Elapsed", num: true },
    { name: "Prompt", num: true }, { name: "Cached", num: true }, { name: "Output", num: true },
    { name: "Thinking", num: true }, { name: "Cost", num: true }, { name: "" },
  ], shown.map(c => {
    const cost = callCost(c.run, c.run.calls[c.index]);
    const total = cost.cacheHit + cost.fresh + cost.output + cost.thinking;
    return [
      c.run.model, runSettings(c.run), String(c.index), c.kind, fmtSec(c.elapsed),
      fmtInt(c.prompt), fmtInt(c.cached), fmtInt(c.output), fmtInt(c.thoughts), fmtUSD(total),
      c.stalled ? el("span", { class: "pill bad", text: "stalled" }) : "",
    ];
  })));
  if (calls.length > shown.length) {
    card.append(el("p", { class: "note", style: "margin:12px 0 0",
      text: `Showing the first ${shown.length} of ${calls.length} calls — narrow the filters to see the rest.` }));
  }
}

/* ------------------------------------------------------------------ render */
function render() {
  const runs = selectedRuns();
  withFocusPreserved(renderControls);

  const s = summarize(runs);
  const models = new Set(runs.map(r => r.model)), providers = new Set(runs.map(r => r.provider));
  document.getElementById("summary-line").replaceChildren(
    el("span", { text: `${benchName(state.benchmark)} · ${models.size} model(s) from ${providers.size} provider(s) · ` +
                       `${runs.length} run(s) pooled · ${callsOf(runs, { includeStalls: true }).length} calls · ` }),
    el("strong", { text: fmtUSD(s.costPerRow * s.rows) }),
    el("span", { text: " estimated at paid-tier list prices" }));

  renderTiles(runs);
  renderOverview(runs);
  renderLatency(runs);
  renderTokens(runs);
  renderCost(runs);
  renderValue(runs);
  renderSpread(runs);
  renderCallKind(runs);
  renderCallTable(runs);
}

/* ------------------------------------------------------------------ boot */
document.getElementById("subtitle").textContent =
  `${MODELS.length} models · ${RUNS.length} runs · ${RUNS.reduce((n, r) => n + r.calls.length, 0)} API calls from ${DATA.root} · built ${DATA.generated_at}`;
document.getElementById("footer").textContent =
  "Generated by nars_timing_dashboard.py. Costs are what these runs would have cost at paid-tier " +
  "list prices — if they ran on the free tier, nothing was billed. Cache storage assumes one cache " +
  `per run held for its ${Math.round(CACHE_TTL / 60)}-minute requested TTL.`;

bootChrome(
  "No timing files found. Expected artifacts/nars_reasoning_output/<model>/<timestamp>_<language>_<shots>_<context_cache>_<difficulty>_times.pkl",
  RUNS.length > 0);
"""

# The overview table's first column carries a provider row (swatch + bold name) with its
# models indented beneath it — the only place the page nests, so the styling lives here.
EXTRA_CSS = """
.data td .provider { display: inline-flex; align-items: center; gap: 8px; white-space: nowrap; }
.data td .provider .swatch { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
.data td .model { padding-left: 22px; font-family: var(--mono); font-size: 12px; white-space: nowrap; }
"""


def render_html(payload: dict) -> str:
    return common.render_page(
        title="LLM providers & models — timings, tokens & cost",
        heading="LLM providers &amp; models — timings, tokens &amp; cost",
        cards=["overview", "latency", "tokens", "cost", "value", "spread", "kind", "calls"],
        payload=payload,
        app_js=APP_JS,
        extra_css=EXTRA_CSS,
    )


def serve(root: str, port: int) -> None:
    """Serve the dashboard, re-scanning ``root`` on every request."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib naming
            if self.path not in ("/", "/index.html"):
                self.send_error(404)
                return
            body = render_html(build_payload(root)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            print(f"  {self.address_string()} {fmt % args}")

    server = HTTPServer(("127.0.0.1", port), Handler)
    print(f"Serving {root} at http://127.0.0.1:{port}/ (re-scans on every request) — Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=DEFAULT_ROOT, help="directory holding the per-model run folders")
    parser.add_argument("--out", default=None, help="output HTML path (default: <root>/timing_dashboard.html)")
    parser.add_argument("--serve", action="store_true", help="serve instead of writing, re-scanning per request")
    parser.add_argument("--port", type=int, default=8001, help="port for --serve (default 8001)")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        raise SystemExit(f"No such directory: {root}")

    if args.serve:
        serve(root, args.port)
        return

    payload = build_payload(root)
    out_path = os.path.abspath(args.out or os.path.join(root, "timing_dashboard.html"))
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(render_html(payload))

    runs = payload["runs"]
    calls = sum(len(run["calls"]) for run in runs)
    print(f"Scanned {len(runs)} timing file(s), {calls} API call(s) from {payload['root']}")
    # The page pools per model, so the printout does too: one line per benchmark / provider /
    # model, with how many runs and calls went into it.
    for benchmark, meta in BENCHMARKS.items():
        in_benchmark = [r for r in runs if r["benchmark"] == benchmark]
        if not in_benchmark:
            continue
        print(f"\n{meta['name']} — {len(in_benchmark)} run(s)")
        for provider, pmeta in PROVIDERS.items():
            own = [r for r in in_benchmark if r["provider"] == provider]
            if not own:
                continue
            print(f"  {pmeta['name']}")
            for model in sorted({r["model"] for r in own}):
                mine = [r for r in own if r["model"] == model]
                latest = [r for r in mine if r["is_latest"]]
                contexts = sorted({r["context_cache"] for r in mine})
                languages = sorted({r["language"] for r in mine})
                no_results = sum(1 for r in mine if r["results"] is None)
                price = "" if model in PRICING else "  (no price entry — cost renders as zero)"
                print(f"    {model:<24} {len(mine):>3} run(s), {len(latest):>3} latest, "
                      f"{sum(len(r['calls']) for r in mine):>5} calls  "
                      f"ctx={','.join(map(str, contexts))}  {'/'.join(languages)}"
                      f"{f'  ({no_results} without results file)' if no_results else ''}{price}")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
