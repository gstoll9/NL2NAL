#!/usr/bin/env python3
"""
Build a self-contained HTML dashboard over the translate-then-reason pipeline runs in
``artifacts/nars_reasoning_output/{model}/``.

Two benchmarks write into that tree in the same format — NARS-Reasoning-v0.1
(``nars_reasoning_pipeline.py``, straight into the model directory) and FOLIO
(``folio_reasoning_pipeline.py``, into a ``folio/`` subdirectory). The page shows one
benchmark at a time, chosen with the Benchmark control: the two datasets have different
rows, different row counts and different label semantics, so nothing is ever pooled
across them. See ``BENCHMARKS`` below for how a benchmark is registered.

Not every "model" directory is an LLM: ``nl2narsese_reasoning_pipeline.py`` writes rule-based
Prolog translations of the same rows into the same tree, so the two approaches can be read
side by side. Those runs carry the filename's prompting segments (shots, context cache,
few-shot difficulty) only to satisfy the naming contract — nothing was prompted — so
``TRANSLATORS`` registers them and ``load_run`` nulls those fields out rather than letting
the page group and caption by settings that were never used. They are also the only runs
with per-sentence results, which the sentence-coverage card exists to show.

Each run file is named ``{timestamp}_{language}_{shots}_{context_cache}_{difficulty}.jsonl``
and holds one JSON record per dataset row:

    id, context, question, answer,
    context_output,  context_translation,  context_validation_passed,  context_validation_error_message,
    question_output, question_translation, question_validation_passed, question_validation_error_message,
    driftnars_freq, driftnars_label, ona_freq, ona_label

``context_cache`` is how much reference material the run cached (0 none, 1 few-shot
examples, 2 few-shot examples + the predicate context, ``context/predicate_context_{language}.yaml``).
``difficulty`` is one or two letters: the difficulty of the few-shot examples, then — only
in the older per-split pipelines — the difficulty of the rows evaluated. ``reasoning_pipeline.py``
writes a single letter because it always evaluates the whole test sample (30 easy + 30 medium
+ 30 hard for NARS-Reasoning). On NARS-Reasoning such a file is split back into one run per
difficulty by looking each row up in the sample it was drawn from (``split_full_sample``), so
it compares like for like with the older per-split runs; where no per-row difficulty exists
(FOLIO, or the sample pickle is unavailable) it is shown as the ``mixed`` eval difficulty.

The dashboard covers translation validation, reasoning evaluation for both DriftNARS
and ONA, value counts over the validation errors, and gold-vs-predicted label heatmaps.
All runs are embedded in the page, so filtering/toggling happens client-side with no
rebuild; re-run this script (or use ``--serve``) to pick up new run files.

    python dashboard/nars_reasoning_dashboard.py                 # write artifacts/.../dashboard.html
    python dashboard/nars_reasoning_dashboard.py --serve         # re-scan on every request, port 8000
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re

import common

# This package lives one level down from the repo root; `artifacts/` and every path this
# page prints are relative to the root, not to this directory.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ROOT = os.path.join(PROJECT_ROOT, "artifacts", "nars_reasoning_output")
# `repair_translations.py` writes a mirror of the run tree — same models, subdirs and
# filenames — with the failed translations syntactically repaired and re-scored. The page
# embeds both trees and a "Repaired" toggle swaps between them; nothing is pooled across.
DEFAULT_REPAIRED_ROOT = os.path.join(PROJECT_ROOT, "artifacts", "nars_reasoning_repaired")

RUN_FILENAME_RE = re.compile(
    r"^(?P<timestamp>\d{8}_\d{6})"
    r"_(?P<language>driftscript|narsese|fol)"
    r"_(?P<shots>\d+)"
    r"_(?P<context_cache>[012])"
    r"_(?P<difficulty>[emhx]{1,2})\.jsonl$"
)

# The filename is the only place a run's config is recorded, so this regex is a contract
# shared with nars_timing_dashboard.py (which imports it) — a naming change in the
# pipeline silently hides runs from both pages rather than erroring.

# What each parsed segment means, for axis labels and chip captions. DIFFICULTY_NAMES is
# ordered easy -> medium -> hard -> mixed, and that insertion order *is* the sort order
# everywhere difficulties are listed: alphabetical would read "easy, hard, medium", which
# puts the hardest split in the middle. Both dashboards rank off this one dict — the JS
# reads Object.keys() of the same mapping — so the order is defined in exactly one place.
#
# Level 2 is the few-shot file plus `context/predicate_context_{language}.yaml`, the
# per-language reference `reasoning_pipeline.py` uploads under `-c 2`. The earlier prose
# cheat sheets (`context/{driftscript,narsese}_cheatsheet.md`) are no longer what that level
# sends, and no surviving level-2 run was made with them, so the label names only the
# predicate context.
CONTEXT_CACHE_NAMES = {0: "no context", 1: "few-shot", 2: "few-shot + predicate context"}
DIFFICULTY_NAMES = {"e": "easy", "m": "medium", "h": "hard", "x": "mixed"}
DIFFICULTY_RANK = {letter: index for index, letter in enumerate(DIFFICULTY_NAMES)}

# The eval difficulty a single-letter run is scored as when its rows cannot be told apart.
# `reasoning_pipeline.py` takes only the few-shot letter and always evaluates the whole test
# sample — every difficulty at once — so its filename has no second letter to read; "mixed" is
# the name the page already has for a run spanning all three splits. For a benchmark whose
# rows *do* carry a difficulty, `split_full_sample` slices such a run into one per split
# instead, and this fallback only applies when that lookup is unavailable.
FULL_SAMPLE_EVAL_DIFFICULTY = "x"


def split_difficulty(letters: str) -> tuple[str, str]:
    """``(fewshot_difficulty, eval_difficulty)`` from the filename's difficulty segment.

    Two letters (the older per-split pipelines) name both axes independently. One letter
    (``reasoning_pipeline.py``) names only the few-shot examples: the run evaluated the full
    sample rather than one split, so its eval difficulty is ``mixed``.
    """
    if len(letters) == 2:
        return letters[0], letters[1]
    return letters[0], FULL_SAMPLE_EVAL_DIFFICULTY

# Every benchmark that writes runs into this tree, in the order the page offers them.
# `subdir` is where its runs sit under a model directory — the empty string means the model
# directory itself, which is where the original pipeline has always written. Only these
# names are scanned, so a stray sibling directory (`__pycache__`, `old/`) is not mistaken
# for a benchmark.
#
# `eval_difficulty` says whether the *second* letter of the filename's difficulty pair means
# anything: NARS-Reasoning rows carry an easy/medium/hard label, so that letter names the
# split that was evaluated. FOLIO rows carry no such label, so for FOLIO the letter selected
# nothing, and showing it as a grouping level or a filter would invent a distinction the run
# never had.
#
# `row_difficulties` is where that per-row label lives for a benchmark that has one — the
# very sample the pipeline reads, so its `id`/`difficulty` columns are the ground truth for
# which split each row of a run belongs to. The run files themselves record only the row id.
# It is what lets a full-sample run be sliced into the same three 30-row splits the older
# per-split runs evaluated, rather than shown as one 90-row "mixed" bar that nothing else on
# the page can be compared against.
BENCHMARKS = {
    "nars_reasoning": {
        "name": "NARS-Reasoning v0.1",
        "subdir": "",
        "source": "nars_reasoning_pipeline.py",
        "eval_difficulty": True,
        "row_difficulties": os.path.join(
            PROJECT_ROOT, "benchmarks", "NARS-Reasoning", "NARS_Reasoning_v03_test.pkl"),
    },
    "folio": {
        "name": "FOLIO",
        "subdir": "folio",
        "source": "folio_reasoning_pipeline.py",
        "eval_difficulty": False,
    },
}
DEFAULT_BENCHMARK = "nars_reasoning"

# Model directories the page opens with *deselected* — still listed as chips, one click away,
# but out of every card until asked for. gemini-3.5-flash's runs are few and old (thinking on,
# a different pipeline) and claude-sonnet-5 is a partial grid; both mostly add noise to the
# comparison the page is opened for. A benchmark whose only models are on this list keeps them
# all, since a page with nothing selected would be empty.
DEFAULT_OFF_MODELS = {"gemini-3.5-flash", "claude-sonnet-5"}

# Not every model directory holds an LLM. `nl2narsese_reasoning_pipeline.py` writes into this
# same tree with the same filename contract, because its runs are meant to be read beside the
# Gemini ones — but it is a rule-based Prolog translator, so three of the filename's five
# segments (shots, context cache, few-shot difficulty) are labels it only carries to satisfy
# that contract. Nothing was prompted, primed or cached. Registering it here is what lets the
# page drop those segments for its runs rather than printing "10-shot, few-shot easy" about a
# translator that has never seen an example; a directory not listed here is assumed to be an
# LLM, which is what every earlier run was.
#
# `prompted` is the whole distinction: false means the three prompting segments are fiction
# and are nulled out in `load_run`, so no chip, heading or label can claim they varied.
TRANSLATORS = {
    "nl2narsese": {
        "label": "rule-based",
        "prompted": False,
        "note": "Prolog rewrite of english-nal — one sentence at a time, no LLM",
    },
}
LLM_TRANSLATOR = {"label": None, "prompted": True, "note": None}


def translator_for(model: str) -> dict:
    """The registry entry for a model directory, including its ``-suffix`` variants.

    A backend is usually run more than once under a varied configuration, each into its own
    directory (``nl2narsese-neg`` beside ``nl2narsese``), and every variant of a rule-based
    translator is still rule-based. Matching the family prefix means a new variant is
    described correctly the first time it appears rather than silently falling back to being
    treated as an LLM — while keeping its own directory name in the label, since the variants
    are exactly what the page is there to compare.
    """
    for key, meta in TRANSLATORS.items():
        if model == key or model.startswith(key + "-"):
            return {**meta, "name": f"{model} ({meta['label']})"}
    return {**LLM_TRANSLATOR, "name": model}

# Model output occasionally carries zero-width characters, which would otherwise split
# one error family into several near-identical rows.
INVISIBLE_RE = re.compile("[\\u00ad\\u200b-\\u200f\\u2028\\u2029\\u2060\\ufeff]")

NARSESE_ERROR_RE = re.compile(
    r"^Narsese translation failed for statement: .*?\. Error: (?P<msg>.*?)(?: in: '.*')?$",
    re.S,
)
LINE_COL_RE = re.compile(r"\s*\(line \d+, col \d+\)\s*$")
DRIFTSCRIPT_PREFIX_RE = re.compile(r"^(driftscript compilation failed:\s*)?(driftscript:\s*)?")
# fol_to_narsese's messages, as reasoning_eval.fol_to_narsese relays them: the prefix names
# the stage (and, for a question, echoes the statement), and the compiler itself echoes the
# offending formula — as `(in '...')` for an unsupported shape, as `in '...'` for a parse
# error — which would make every occurrence its own family.
FOL_ERROR_RE = re.compile(
    r"^FOL compilation failed(?: for statement: .*?\. Error)?:\s*(?P<msg>.*?)"
    r"(?:\s*\(in '.*'\)|\s+in '.*'|\s+at position \d+ in '.*')?$",
    re.S,
)

# An uncaught SWI-Prolog exception, as `nl2narsese/bridge.py` relays it:
#   error(duplicate_key('Waldo'),context(system:dict_create/3,_5766))
# Both arguments carry row-specific text — the offending term and a fresh variable number —
# so left alone every occurrence is its own singleton family and the error chart degenerates
# into a list of rows. Only the exception's shape (its formal head and the predicate that
# raised it) names a failure mode, so that is what survives.
PROLOG_ERROR_RE = re.compile(
    r"^error\(\s*(?P<formal>[a-z_]\w*)\s*(?:\(.*\))?\s*,\s*context\(\s*(?P<pred>[^,()]+)",
    re.S,
)


def normalize_error(message: str | None) -> str | None:
    """Collapse a raw validator message into a countable error family.

    Strips the compiler/translator prefix, the ``(line N, col M)`` coordinates, the
    echoed offending statement, and generalizes counts, so that e.g.
    ``"driftscript compilation failed: driftscript: Unclosed '(' (line 9, col 1)"`` and
    the same failure at another position land in one bucket.
    """
    if not message:
        return None
    text = INVISIBLE_RE.sub("", message).strip()
    prolog = PROLOG_ERROR_RE.match(text)
    if prolog:
        return f"Prolog {prolog.group('formal')} raised by {prolog.group('pred').strip()}"
    narsese = NARSESE_ERROR_RE.match(text)
    fol = FOL_ERROR_RE.match(text)
    if narsese:
        text = narsese.group("msg")
    elif fol:
        text = fol.group("msg")
    else:
        text = DRIFTSCRIPT_PREFIX_RE.sub("", text, count=1)
    text = LINE_COL_RE.sub("", text)
    text = re.sub(r"\bgot \d+\b", "got N", text)
    text = re.sub(r"\bat column \d+\b", "at column N", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or "(empty error message)"


# A sentence the rule-based translator declined without raising: `nl_to_narsese_ds` returned
# an empty statement list, which the pipeline counts as a failure but has no message to
# record for. These are the *majority* of its failures on NARS-Reasoning, so treating "no
# message" as "no error" left the error card empty for runs that plainly failed rows. Silence
# is itself a failure mode — and the one that most needs surfacing, since it is the one no
# log explains — so it gets a family of its own rather than being dropped.
SILENT_FAILURE = "translator produced no statements (no error reported)"


def error_kinds(record: dict, side: str) -> list[str]:
    """Every error family one half of a row failed with, most often exactly one.

    An LLM validates a whole context in a single call, so it fails once and the joined
    message *is* the family. The rule-based backend translates sentence by sentence and can
    fail several times in one context; its `..._validation_error_message` is those messages
    joined with "; ", which as a single string is a family no other row can ever share.
    Where the per-sentence breakdown exists, it is read instead, so several sentences failing
    the same way count as several members of one family rather than one bespoke family — and
    the failures it does not explain are counted as `SILENT_FAILURE` rather than vanishing.
    """
    fails = record.get(f"{side}_sentence_fails")
    if fails is not None:
        kinds = [normalize_error(item.get("error"))
                 for item in record.get(f"{side}_sentence_errors") or []]
        kinds = [kind for kind in kinds if kind]
        return kinds + [SILENT_FAILURE] * max(0, int(fails) - len(kinds))
    kind = normalize_error(record.get(f"{side}_validation_error_message"))
    return [kind] if kind else []


def sentence_detail(record: dict) -> dict:
    """Per-sentence translation counts for a row, or empty for a backend that has none.

    Only the rule-based pipeline works a sentence at a time and can therefore report a
    *partial* context — 4 of 5 premises translated. It counts such a row as a failed
    translation (running the engines on missing premises would yield an answer the row
    could not have supported), which makes the row-level bar the whole story for scoring
    but hides how close it came. These fields are what the sentence-coverage card reads;
    an LLM row has none of them and contributes to none of it.
    """
    sentences = record.get("context_sentences")
    if sentences is None:
        return {}
    context_fails = int(record.get("context_sentence_fails") or 0)
    question_fails = int(record.get("question_sentence_fails") or 0)
    failed = []
    for side in ("context", "question"):
        for item in record.get(f"{side}_sentence_errors") or []:
            failed.append({"side": side, "sentence": item.get("sentence", ""),
                           "error": item.get("error", "")})
    return {
        # The question is always exactly one sentence, translated by the same call, so it
        # counts toward the row's coverage; leaving it out would report only part of the row.
        # Kept split as well as totalled, so the row table can say how much of the *context*
        # survived without the question's outcome mixed into the same fraction.
        "sentences": len(sentences) + 1,
        "sentence_fails": context_fails + question_fails,
        "context_sentences": len(sentences),
        "context_sentence_fails": context_fails,
        "failed_sentences": failed,
    }


def load_row_difficulties(benchmark: str) -> dict[str, str] | None:
    """``{row id: difficulty letter}`` for a benchmark, or ``None`` when it has no such label
    or the sample it lives in cannot be read.

    The sample is a pandas pickle (and gitignored — see CLAUDE.md for how it is rebuilt), so
    pandas is imported here rather than at module level: the page must still build, with
    full-sample runs falling back to ``mixed``, on a machine that has neither.
    """
    path = BENCHMARKS[benchmark].get("row_difficulties")
    if not path:
        return None
    try:
        import pandas as pd
        sample = pd.read_pickle(path)
    except Exception as exc:  # missing file, pandas absent, or an unreadable pickle
        print(f"  ! cannot read row difficulties from {os.path.relpath(path, PROJECT_ROOT)} "
              f"({exc}); full-sample runs will show as 'mixed'")
        return None
    letter_for = {name: letter for letter, name in DIFFICULTY_NAMES.items()}
    lookup = {}
    for row_id, name in zip(sample["id"], sample["difficulty"]):
        letter = letter_for.get(name)
        if letter is not None:
            lookup[str(row_id)] = letter
    return lookup


def split_full_sample(run: dict, difficulties: dict[str, str]) -> list[dict]:
    """Slice a full-sample run into one run per eval difficulty its rows belong to.

    ``reasoning_pipeline.py`` evaluates the whole test sample in a single file, but that
    sample is the union of exactly the per-difficulty row sets the older pipelines wrote one
    file each for (30 easy + 30 medium + 30 hard, the same ids). Splitting the file back along
    those lines makes the two directly comparable — a level-2 "easy examples → hard rows" bar
    next to the level-1 one — instead of leaving a single 90-row bar that shares an eval
    difficulty with nothing else on the page. Each slice keeps the parent's identity (file,
    timestamp, prompting) and takes its split as its ``eval_difficulty``; ``difficulty`` is
    recomposed as the two-letter form so the newest-run bookkeeping pairs it with a per-split
    run of the same settings.

    A row the sample does not know is a sign this is not the sample the run was made from,
    so the run is returned unsplit (as ``mixed``) rather than sliced against the wrong labels.
    """
    by_letter: dict[str, list] = {}
    for row in run["rows"]:
        letter = difficulties.get(str(row["id"]))
        if letter is None:
            print(f"  ! {run['file']}: row {row['id']!r} is not in the benchmark sample; "
                  f"leaving the run unsplit")
            return [run]
        by_letter.setdefault(letter, []).append(row)
    parts = []
    for letter in DIFFICULTY_NAMES:  # ranked order, so the slices arrive easy -> hard
        if letter not in by_letter:
            continue
        parts.append({
            **run,
            "rows": by_letter[letter],
            "eval_difficulty": letter,
            "difficulty": run["difficulty"][0] + letter,
            "key": f"{run['key']}#{letter}",
            # The page and the printout can say the slice came from a full-sample file, so
            # nobody goes looking for a per-split file that does not exist.
            "split_from_full_sample": True,
        })
    return parts


def load_run(path: str, model: str, benchmark: str) -> dict | None:
    """Parse one ``{timestamp}_{language}_{shots}_{context_cache}_{difficulty}.jsonl`` file
    into a run dict."""
    match = RUN_FILENAME_RE.match(os.path.basename(path))
    if not match:
        return None

    rows = []
    with open(path, encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"  ! skipping {os.path.basename(path)}:{line_no} — {exc}")
                continue
            context_error = record.get("context_validation_error_message")
            question_error = record.get("question_validation_error_message")
            rows.append(
                {
                    "id": record.get("id"),
                    "context": record.get("context", ""),
                    "question": record.get("question", ""),
                    "answer": record.get("answer"),
                    "context_output": record.get("context_output") or [],
                    "context_ok": bool(record.get("context_validation_passed")),
                    "question_ok": bool(record.get("question_validation_passed")),
                    "context_error": context_error,
                    "question_error": question_error,
                    "context_error_kinds": error_kinds(record, "context"),
                    "question_error_kinds": error_kinds(record, "question"),
                    "driftnars_freq": record.get("driftnars_freq"),
                    "driftnars_label": record.get("driftnars_label"),
                    "ona_freq": record.get("ona_freq"),
                    "ona_label": record.get("ona_label"),
                    **sentence_detail(record),
                }
            )

    timestamp = match.group("timestamp")
    parsed = dt.datetime.strptime(timestamp, "%Y%m%d_%H%M%S")
    language = match.group("language")
    difficulty = match.group("difficulty")

    # A rule-based backend was neither primed nor cached, so the three prompting segments of
    # its filename describe nothing that happened and are dropped rather than passed on as
    # zeroes and letters the page would then group, sort and caption by. `None` is the signal
    # the JS reads for "this axis does not apply to this run" — it is excluded from that
    # filter's chips and always passes it, so a rule-based run can never be hidden by a
    # control over a dimension it does not have.
    translator = translator_for(model)
    prompted = translator["prompted"]
    context_cache = int(match.group("context_cache")) if prompted else None
    fewshot_difficulty, eval_difficulty = split_difficulty(difficulty)

    return {
        "key": os.path.relpath(path, PROJECT_ROOT),
        "benchmark": benchmark,
        "benchmark_name": BENCHMARKS[benchmark]["name"],
        "model": model,
        "model_name": translator["name"],
        "prompted": prompted,
        "translator_note": translator["note"],
        "language": language,
        "shots": int(match.group("shots")) if prompted else None,
        "context_cache": context_cache,
        # The two halves are independent experimental axes — few-shot difficulty is an
        # input to the run, eval difficulty is what the run was scored on — so they are
        # split here rather than left as one opaque "ee" token. Only the second half
        # survives for an unprompted run: it still selected which rows were evaluated.
        "difficulty": difficulty,
        "fewshot_difficulty": fewshot_difficulty if prompted else None,
        "eval_difficulty": eval_difficulty,
        # A single letter means the file holds the whole test sample — see split_full_sample.
        "full_sample": len(difficulty) == 1,
        "split_from_full_sample": False,
        "timestamp": timestamp,
        "datetime": parsed.isoformat(sep=" "),
        "config": f"{model} · {language} · "
                  f"{CONTEXT_CACHE_NAMES[context_cache] if prompted else 'rule-based'}",
        "file": os.path.relpath(path, PROJECT_ROOT),
        "rows": rows,
    }


def scan_tree(root: str, source: str, row_difficulties: dict) -> list[dict]:
    """Every run file under one tree, tagged with which tree it came from and its path
    relative to that tree — the key that pairs an original with its repaired twin."""
    runs = []
    for model_dir in sorted(d for d in glob.glob(os.path.join(root, "*")) if os.path.isdir(d)):
        model = os.path.basename(model_dir)
        for benchmark, meta in BENCHMARKS.items():
            run_dir = os.path.join(model_dir, meta["subdir"]) if meta["subdir"] else model_dir
            if not os.path.isdir(run_dir):
                continue
            for path in sorted(glob.glob(os.path.join(run_dir, "*.jsonl"))):
                run = load_run(path, model, benchmark)
                if run is None:
                    print(f"  ! unrecognized filename, skipping: {os.path.relpath(path, PROJECT_ROOT)}")
                    continue
                run["source"] = source
                run["rel"] = os.path.relpath(path, root)
                # A full-sample file on a benchmark with per-row difficulties becomes one run
                # per split, so it lines up against the per-split runs; on FOLIO (no row
                # difficulty) or without the sample to look rows up in, it stays one run.
                if run["full_sample"] and meta["eval_difficulty"] and row_difficulties[benchmark]:
                    runs.extend(split_full_sample(run, row_difficulties[benchmark]))
                else:
                    runs.append(run)
    return runs


def build_payload(root: str, repaired_root: str | None = None) -> dict:
    """Scan ``root`` (and the repaired mirror, when present) for run files and assemble the
    JSON payload the page renders from."""
    # Read once per benchmark, not per run — the NARS-Reasoning sample is a pandas pickle.
    row_difficulties = {key: load_row_difficulties(key) for key in BENCHMARKS}
    runs = scan_tree(root, "original", row_difficulties)
    has_repaired = bool(repaired_root) and os.path.isdir(repaired_root)
    if has_repaired:
        repaired = scan_tree(repaired_root, "repaired", row_difficulties)
        # The repair pass only rewrites LLM runs, so a rule-based run has no twin; with the
        # toggle on, the page shows the original of any run the repaired tree lacks rather
        # than dropping it — the flag says which originals stand in.
        twinned = {r["rel"] for r in repaired}
        for run in runs:
            run["has_repaired"] = run["rel"] in twinned
        for run in repaired:
            run["has_repaired"] = True
        runs.extend(repaired)
    else:
        for run in runs:
            run["has_repaired"] = False

    # Mark the newest run of each full config, so the page can default to one run per
    # config while keeping repeats one click away. Benchmark is part of the config: the same
    # flags run against FOLIO and against NARS-Reasoning are two runs, not a repeat — and
    # neither is a run's repaired twin, which lives in the other tree.
    def config_key(run: dict) -> tuple:
        return (run["source"], run["benchmark"], run["model"], run["language"], run["shots"],
                run["context_cache"], run["difficulty"])

    newest: dict[tuple, str] = {}
    for run in runs:
        current = newest.get(config_key(run))
        if current is None or run["timestamp"] > current:
            newest[config_key(run)] = run["timestamp"]
    for run in runs:
        run["is_latest"] = run["timestamp"] == newest[config_key(run)]

    # Sorted in the validation card's grouping order — model, context used, language,
    # eval difficulty — so the page can walk the list once and emit the hierarchy. The
    # prompting keys are absent on rule-based runs, which sort as their own group ahead of
    # every cached level rather than being interleaved with them.
    benchmark_rank = {key: index for index, key in enumerate(BENCHMARKS)}
    rank = lambda letter: DIFFICULTY_RANK.get(letter, -1)  # noqa: E731 — None sorts first
    # Within a model: uncached groups first (rule-based, no context), then few-shot difficulty
    # *before* context level, so the runs primed with the same examples sit together and the
    # level varies inside that — the JS `validationTree` comparator orders the same way.
    ctx = lambda r: -1 if r["context_cache"] is None else r["context_cache"]  # noqa: E731
    runs.sort(key=lambda r: (benchmark_rank[r["benchmark"]], r["model"],
                             min(ctx(r), 1), rank(r["fewshot_difficulty"]) if ctx(r) >= 1 else -1,
                             ctx(r), r["language"], rank(r["eval_difficulty"]),
                             r["shots"] or 0, r["timestamp"]))
    return {
        "generated_at": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
        "root": os.path.relpath(root, PROJECT_ROOT),
        "repaired_root": os.path.relpath(repaired_root, PROJECT_ROOT) if has_repaired else None,
        "context_cache_names": {str(k): v for k, v in CONTEXT_CACHE_NAMES.items()},
        "difficulty_names": DIFFICULTY_NAMES,
        "benchmarks": [{"key": key, **meta} for key, meta in BENCHMARKS.items()],
        "default_benchmark": DEFAULT_BENCHMARK,
        "default_off_models": sorted(DEFAULT_OFF_MODELS),
        "runs": runs,
    }


APP_JS = r"""
const DATA = JSON.parse(document.getElementById("viz-data").textContent);
const RUNS = DATA.runs;

const CONTEXT_NAMES = DATA.context_cache_names;
const DIFF_NAMES = DATA.difficulty_names;
const DEFAULT_OFF = new Set(DATA.default_off_models || []);

// Three of a run's five filename segments — shots, context cache, few-shot difficulty —
// describe how an LLM was prompted. A rule-based backend was not prompted at all, and its
// pipeline only writes those segments to satisfy the shared filename contract, so Python
// nulls them out. `null` therefore means "this axis does not exist for this run", which is
// different from any value it could take: such a run is never offered as a chip on that
// axis, never hidden by one, and never captioned with a setting that was not used.
const NA = null;
const applies = v => v !== null && v !== undefined;
// Names the *context* axis, not the backend: "rule-based" is already the model's own suffix,
// and repeating it as the heading directly beneath would say the same thing twice where the
// two levels are meant to say different things.
const RULE_LABEL = "no prompting";
const ctxName = v => applies(v) ? (CONTEXT_NAMES[String(v)] || `context ${v}`) : RULE_LABEL;
const diffName = v => applies(v) ? (DIFF_NAMES[v] || v) : "—";

// One benchmark is on screen at a time. NARS-Reasoning and FOLIO are different datasets with
// different rows, different row counts per run and a different notion of row difficulty, so
// every number on this page — tiles, bars, heatmaps, error families — belongs to exactly one
// of them and none of them are ever pooled. Benchmarks with no runs on disk are dropped, so
// the control only offers what can actually be shown.
const BENCHMARKS = DATA.benchmarks.filter(b => RUNS.some(r => r.benchmark === b.key));
const benchMeta = key => BENCHMARKS.find(b => b.key === key) || {};
const benchName = key => benchMeta(key).name || key;
// Whether a second, repaired tree was embedded at all; without it there is no toggle.
const HAS_REPAIRED = Boolean(DATA.repaired_root) && RUNS.some(r => r.source === "repaired");
// The tree in force: with the toggle on, every repaired twin plus any original that has none
// (the rule-based runs, which the repair pass leaves alone); off, the originals only. A run
// is never seen twice, and nothing is pooled across the two trees.
// Kept outside `state` because `filterSets` runs inside state's own initializer, when
// `state` is not yet readable; `setRepaired` is the one place both are written.
let showRepaired = false;
const inActiveTree = r => (showRepaired ? (r.source === "repaired" || !r.has_repaired) : r.source === "original");
const setRepaired = on => { showRepaired = on; state.repaired = on; };
const runsOfBenchmark = key => RUNS.filter(r => r.benchmark === key && inActiveTree(r));
/** Whether the run's second difficulty letter names a real split of the dataset's rows.
 *  FOLIO has no per-row difficulty, so for FOLIO that letter selected nothing and is neither
 *  a grouping level nor a filter. */
const hasEvalAxis = () => benchMeta(state.benchmark).eval_difficulty !== false;

// Difficulty sorts easy -> medium -> hard -> mixed, never alphabetically. The order is the
// key order of DIFFICULTY_NAMES on the Python side, carried through JSON (string keys keep
// their insertion order), so neither side can drift from the other.
const DIFF_ORDER = Object.keys(DIFF_NAMES);
const diffRank = v => { const i = DIFF_ORDER.indexOf(v); return i < 0 ? DIFF_ORDER.length : i; };
const byDifficulty = (a, b) => diffRank(a) - diffRank(b);

// A dimension that never varies says nothing, so it stays out of the run labels and the
// filter row; each appears on its own once a second value shows up. Judged within the
// selected benchmark, not across the file — a dimension the other benchmark happens to vary
// on says nothing about this one — so these are functions, not constants fixed at load. The
// validation card's hierarchy is exempt: it always shows every level it has, since that is
// what it is for.
// A run the dimension does not apply to is not a second value of it: a rule-based run
// beside one Gemini config has not made the shot count vary, it has abstained from it.
const valuesOf = key => [...new Set(benchmarkRuns().map(r => r[key]).filter(applies).map(String))];
const varies = key => valuesOf(key).length > 1;
const showShots = () => varies("shots");
const showFewshot = () => varies("fewshot_difficulty");
/** Whether any selected run reports per-sentence translation counts. Only a backend that
 *  translates one sentence at a time can, so this is what gates the coverage card. */
const hasSentences = runs => runs.some(r => r.rows.some(row => applies(row.sentences)));

const LABELS = ["True", "False", "Uncertain"];
const PREDICTED = ["True", "False", "Uncertain", "Skipped"];
const ENGINES = [
  { key: "driftnars", name: "DriftNARS" },
  { key: "ona", name: "ONA" },
];
// The comparison axis. Colour follows the language itself, never its position in the
// current selection, so filtering one out never repaints the other.
// `band` is the alpha of the tint behind that language's heading row. It is a single row,
// not a block, so it needs a good deal more alpha than a full-height wash would to register
// at all. The two are not equal on purpose: a warm tint reads stronger than a cool one at
// the same alpha, so the warm one is backed off to make them look equally present.
// Registry order is display order on every card — tiles, matrix columns, summary bars,
// evaluation subtrees, heatmaps, error stacks — so a language sits in the same place
// everywhere: FOL (the reference paper's own two-stage arm) first, then the two direct arms.
const LANGUAGES = [
  // The LLM writes FOL, fol_to_narsese.py compiles it to Narsese, and both engines run that.
  // A cool green, so it sits at the blue's alpha.
  { key: "fol", name: "FOL", css: "--series-3", band: 0.17 },
  { key: "narsese", name: "Narsese", css: "--series-2", band: 0.12 },
  { key: "driftscript", name: "DriftScript", css: "--series-1", band: 0.17 },
];
const langColor = key => css(LANGUAGES.find(l => l.key === key).css);
const langName = key => LANGUAGES.find(l => l.key === key).name;
const langRank = key => { const i = LANGUAGES.findIndex(l => l.key === key); return i < 0 ? LANGUAGES.length : i; };
const byLanguage = (a, b) => langRank(a) - langRank(b);
const langBand = key => LANGUAGES.find(l => l.key === key).band;
// Validation outcome is a pass/fail state, so it wears the reserved status palette
// (never the categorical slots), always paired with a legend label + icon.
//
// One stack carries two different questions: did the translation compile, and did the
// resulting logic still support the right conclusion. Reasoning-valid rows are a strict
// subset of both-valid ones — a row only reaches an engine once both halves compiled — so
// the deep green is carved out of the green rather than added beside it, and the stack
// still sums to the run's row count. Legend rows are captioned to say which is which.
const REASONING_STATE =
  { key: "reasoning_ok", name: "Reasoning valid", icon: "●", css: "--status-good-deep" };
const TRANSLATION_STATES = [
  { key: "translated_only", name: "Both valid",    icon: "●", css: "--status-good" },
  { key: "ctx_only",        name: "Context only",  icon: "◐", css: "--status-warning" },
  { key: "q_only",          name: "Question only", icon: "◑", css: "--status-serious" },
  { key: "neither",         name: "Neither valid", icon: "○", css: "--status-critical" },
];
// Stack order, best outcome first: the run's successes grow from the axis outward.
const STACK_STATES = [REASONING_STATE, ...TRANSLATION_STATES];

/** Every filter chip set, opened to everything the given benchmark actually has. The other
 *  benchmark's models/languages/difficulties are not a subset of this one's, so carrying a
 *  selection across a benchmark switch would silently filter the new benchmark down to
 *  nothing; switching resets these instead. */
const filterSets = key => {
  const runs = runsOfBenchmark(key);
  // Values a dimension does not apply to are left out of its set entirely; `passes()` lets
  // those runs through unconditionally, so an unprompted run cannot be filtered away by a
  // control over prompting.
  const set = field => new Set(runs.map(r => r[field]).filter(applies).map(String));
  // Models the page opens without (DEFAULT_OFF_MODELS in Python), unless that would leave
  // nothing selected.
  const allModels = new Set(runs.map(r => r.model));
  const defaultModels = new Set([...allModels].filter(m => !DEFAULT_OFF.has(m)));
  return {
    models: defaultModels.size ? defaultModels : allModels,
    languages: new Set(runs.map(r => r.language)),
    contexts: set("context_cache"),
    fewshots: set("fewshot_difficulty"),
    evals: set("eval_difficulty"),
  };
};
/** A chip set filters only the runs the dimension applies to. */
const passes = (set, value) => !applies(value) || set.has(String(value));

const INITIAL_BENCHMARK =
  (BENCHMARKS.find(b => b.key === DATA.default_benchmark) || BENCHMARKS[0] || { key: null }).key;

const state = {
  repaired: false,             // read the repair_translations.py tree instead of the originals
  benchmark: INITIAL_BENCHMARK,  // single-select: the page shows one benchmark at a time
  ...filterSets(INITIAL_BENCHMARK),
  runMode: "latest",           // "latest" | "all"
  engine: "driftnars",         // which engine's labels the reasoning views read
  denom: "validated",          // "validated" | "all"
  heatNorm: "count",           // "count" | "row"
  summaryBy: "level",          // "level" | "group" — how the at-a-glance card buckets context
  matrixHeat: true,            // colour the results matrix's cells by their share
  matrixTF: true,              // show the matrix's True/False sub-column
  views: {},                   // per-card: "chart" | "table"
  drill: null,                 // row-table drill-down filter
};

function pickBenchmark(key) {
  if (key === state.benchmark) return;
  state.benchmark = key;
  Object.assign(state, filterSets(key));
  state.drill = null;          // a drill-down names rows that no longer exist here
}

/* ------------------------------------------------------------------ metrics */
const benchmarkRuns = () => runsOfBenchmark(state.benchmark);

function selectedRuns() {
  return benchmarkRuns().filter(r =>
    state.models.has(r.model) &&
    state.languages.has(r.language) &&
    passes(state.contexts, r.context_cache) &&
    passes(state.fewshots, r.fewshot_difficulty) &&
    passes(state.evals, r.eval_difficulty) &&
    (state.runMode === "all" || r.is_latest));
}

const SUM_KEYS = ["total", "both", "ctx_only", "q_only", "neither", "context_ok",
                  "question_ok", "evaluated", "agree", "correct_either", "tf_both", "tf_correct_either",
                  "sentences", "sentences_ok"];

function runStats(run) {
  const s = {
    total: run.rows.length,
    both: 0, ctx_only: 0, q_only: 0, neither: 0,
    context_ok: 0, question_ok: 0,
    evaluated: 0,
    correct: { driftnars: 0, ona: 0 },
    // Rows at least one engine got right — the engine-agnostic count the results matrix
    // reports, where the per-engine figures above answer to the engine toggle.
    correct_either: 0,
    // The same two counts restricted to rows whose gold answer is True or False — the
    // matrix's True/False column, which leaves the Uncertain rows out of both sides.
    tf_both: 0, tf_correct_either: 0,
    agree: 0,
    // Zero for a backend that does not work sentence by sentence, which is why the card
    // reading these is gated on the fields existing rather than on the counts being > 0.
    sentences: 0, sentences_ok: 0,
  };
  for (const row of run.rows) {
    if (row.context_ok) s.context_ok++;
    if (row.question_ok) s.question_ok++;
    if (applies(row.sentences)) {
      s.sentences += row.sentences;
      s.sentences_ok += row.sentences - row.sentence_fails;
    }
    if (row.context_ok && row.question_ok) s.both++;
    else if (row.context_ok) s.ctx_only++;
    else if (row.question_ok) s.q_only++;
    else s.neither++;
    if (row.driftnars_label !== null || row.ona_label !== null) s.evaluated++;
    for (const e of ENGINES) if (row[e.key + "_label"] === row.answer) s.correct[e.key]++;
    const eitherCorrect = ENGINES.some(e => row[e.key + "_label"] === row.answer);
    if (eitherCorrect) s.correct_either++;
    if (row.answer === "True" || row.answer === "False") {
      if (row.context_ok && row.question_ok) s.tf_both++;
      if (eitherCorrect) s.tf_correct_either++;
    }
    if (row.driftnars_label === row.ona_label && row.driftnars_freq === row.ona_freq) s.agree++;
  }
  return withStackSplit(s);
}

/** Split `both` into the rows the selected engine also got right and the rest, so the
 *  stacked bar can show translation and reasoning outcomes in one run of segments. Depends
 *  on state.engine, so it is recomputed per render rather than cached on the run. */
function withStackSplit(s) {
  s.reasoning_ok = s.correct[state.engine];
  s.translated_only = s.both - s.reasoning_ok;
  return s;
}

function aggregate(runs) {
  const total = { total: 0, both: 0, ctx_only: 0, q_only: 0, neither: 0, context_ok: 0,
                  question_ok: 0, evaluated: 0, correct: { driftnars: 0, ona: 0 }, agree: 0,
                  correct_either: 0, tf_both: 0, tf_correct_either: 0, sentences: 0, sentences_ok: 0 };
  for (const run of runs) {
    const s = runStats(run);
    for (const k of SUM_KEYS) total[k] += s[k];
    for (const e of ENGINES) total.correct[e.key] += s.correct[e.key];
  }
  return withStackSplit(total);
}
const denomOf = s => state.denom === "validated" ? s.evaluated : s.total;
const correctOf = s => s.correct[state.engine];

/** Nest the selected runs model -> context used -> language -> eval difficulty, the
 *  reading order the evaluation card lays out top to bottom. Returns a flat display list
 *  of {depth, label, run} entries: a header row for each level that just changed, then one
 *  bar row per run, so the left gutter reads as an indented tree without repeating a
 *  parent label under every child. */

/** The context level a run actually ran under — which, once anything is cached, includes
 *  the difficulty of the examples that went in: "few-shot" primed with hard examples is a
 *  different setting from the same level primed with easy ones, and grouping them together
 *  averaged the two into one meaningless bar. At level 0 nothing is cached, so the run's
 *  few-shot letter selected a file that was never uploaded and must not split the group. */
// A run that was never prompted gets its own group rather than joining "no context": both
// sent the model nothing extra, but one is an LLM working from the bare instruction and the
// other is a Prolog translator with no prompt to speak of, and averaging them into one bar
// would be comparing a prompting setting against a different system entirely.
const contextGroupKey = run =>
  !applies(run.context_cache) ? "rule"
    : run.context_cache === 0 ? "0"
    : `${run.context_cache}|${run.fewshot_difficulty}`;
const contextGroupLabel = run =>
  !applies(run.context_cache) || run.context_cache === 0
    ? ctxName(run.context_cache)
    : `${ctxName(run.context_cache)} — ${diffName(run.fewshot_difficulty)}`;

const VALIDATION_LEVELS = [
  { id: "model",    value: run => run.model,           label: run => shortModel(run.model) },
  { id: "context",  value: contextGroupKey,            label: contextGroupLabel },
  { id: "language", value: run => run.language,        label: run => langName(run.language) },
  { id: "eval",     value: run => run.eval_difficulty, label: run => diffName(run.eval_difficulty),
    applies: hasEvalAxis },
];
/** The levels this benchmark actually has. A level with an `applies` predicate drops out
 *  when it says nothing here — FOLIO rows have no difficulty, so grouping its runs under an
 *  "easy" heading would name a split that does not exist. */
const activeLevels = () => VALIDATION_LEVELS.filter(l => !l.applies || l.applies());
// Depths are read from the active list, never hardcoded, so both reordering VALIDATION_LEVELS
// and dropping a level move the context rules and the language tint with them.
const depthOf = (levels, id) => levels.findIndex(l => l.id === id);

function validationTree(runs) {
  const LEVELS = activeLevels();
  // -1 for a dimension that does not apply, so rule-based runs sort as their own group
  // ahead of every prompting level rather than interleaving with the zero-context ones.
  const ctxOrder = run => applies(run.context_cache) ? run.context_cache : -1;
  // Within a model, the uncached groups (rule-based, then no context) lead, and the cached
  // ones are ordered by the few-shot examples they were primed with *before* the context
  // level — so "few-shot — hard" sits next to "few-shot + predicate context — hard", and the
  // question the level answers (what did the predicate context add, for the same examples) is
  // read across adjacent groups rather than across the whole model section.
  const ctxTier = run => Math.min(ctxOrder(run), 1);
  const sorted = [...runs].sort((a, b) =>
    a.model.localeCompare(b.model) ||
    ctxTier(a) - ctxTier(b) ||
    // Only meaningful once something is cached; zero-context and rule-based runs compare
    // equal here, and the latter have no few-shot letter to compare anyway.
    (ctxTier(a) < 1 ? 0 : byDifficulty(a.fewshot_difficulty, b.fewshot_difficulty)) ||
    ctxOrder(a) - ctxOrder(b) ||
    byLanguage(a.language, b.language) ||
    byDifficulty(a.eval_difficulty, b.eval_difficulty) ||
    (a.shots || 0) - (b.shots || 0) ||
    a.timestamp.localeCompare(b.timestamp));

  const entries = [];
  (function walk(items, depth) {
    if (depth === LEVELS.length) {
      for (const run of items) entries.push({ kind: "bar", depth, run, siblings: items.length });
      return;
    }
    const level = LEVELS[depth];
    const groups = new Map();  // insertion order === sorted order, so the tree reads sorted
    for (const run of items) {
      const key = String(level.value(run));
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(run);
    }
    const isLast = depth === LEVELS.length - 1;
    for (const group of groups.values()) {
      // A leaf holding one run with nothing left to distinguish it takes the bar onto its
      // own heading row, rather than repeating itself as a nameless child underneath.
      if (isLast && group.length === 1 && !leafLabel(group[0], 1)) {
        entries.push({ kind: "bar", depth, run: group[0], siblings: 1, label: level.label(group[0]) });
        continue;
      }
      // Each header carries its own subtree, so it can show that subtree's aggregate
      // rather than being a bare divider.
      entries.push({ kind: "header", depth, label: level.label(group[0]), runs: group });
      walk(group, depth + 1);
    }
  })(sorted, 0);
  return entries;
}

/** What distinguishes runs that share a full hierarchy path — everything the four grouping
 *  levels do not already say. Empty string when nothing does, which is the signal to fold
 *  the run's bar up onto its parent heading instead of giving it a row of its own. */
function leafLabel(run, siblings) {
  const parts = [];
  // A run with no shot count was never given examples; "10-shot" on it would be reading the
  // filename's padding back as a setting.
  if ((siblings > 1 || showShots()) && applies(run.shots)) parts.push(`${run.shots}-shot`);
  // Few-shot difficulty is a heading level now, so it never needs repeating here. What can
  // still collide is two zero-context runs whose only difference was an unused few-shot
  // file — naming that difference would be misleading, so the timestamp separates them.
  if (siblings > 1 || state.runMode === "all") {
    parts.push(`${run.timestamp.slice(4, 8)} ${run.timestamp.slice(9, 13)}`);
  }
  return parts.join(" · ");
}

/** Every selected run written in one language, regardless of model/context/difficulty. */
const runsInLanguage = (runs, key) => runs.filter(r => r.language === key);
const languagesPresent = runs => LANGUAGES.filter(l => runs.some(r => r.language === l.key));

// A model directory registered as a non-LLM backend carries its own display name; the rest
// are Gemini ids, whose shared prefix is noise once every row on the page has it.
const MODEL_NAMES = Object.fromEntries(RUNS.map(r => [r.model, r.model_name]));
const shortModel = name => (MODEL_NAMES[name] || name).replace(/^gemini-/, "");

function runLabel(run) {
  return `${shortModel(run.model)} · ${run.language} · ${ctxName(run.context_cache)}` +
         (showShots() && applies(run.shots) ? ` · ${run.shots}-shot` : "") +
         (hasEvalAxis() ? ` · ${diffName(run.eval_difficulty)}` : "") +
         (showFewshot() && applies(run.fewshot_difficulty) ? ` ← ${diffName(run.fewshot_difficulty)}` : "") +
         (state.runMode === "all" ? ` · ${run.timestamp.slice(4, 8)} ${run.timestamp.slice(9, 13)}` : "");
}

/* ------------------------------------------------------------------ controls */
/** A single on/off chip in the filter row — the chip styling of `chipGroup`, for a switch
 *  that has one value rather than a set of them. */
function toggleChip(label, name, on, onChange) {
  const input = el("input", { type: "checkbox", id: controlId(label, name) });
  input.checked = on;
  input.addEventListener("change", () => { onChange(input.checked); render(); });
  return el("div", { class: "control" }, el("span", { class: "label", text: label }),
    el("div", { class: "chips" },
      el("label", { class: "chip" + (on ? " on" : "") },
        el("span", { class: "tick", text: "✓" }), input, el("span", { text: name }))));
}

function renderControls() {
  const box = document.getElementById("controls");
  clear(box);

  // Scoped to the selected benchmark: offering the other one's models or difficulties would
  // be offering filters that can only ever empty the page. Values a run abstains from are
  // left out too — there is no "no shots" chip for a translator that takes no examples.
  const uniq = (key, cmp) => valuesOf(key).sort(cmp);
  // A dimension no selectable run has is not a filter — a benchmark whose only runs are
  // rule-based would otherwise show an empty "Few-shot difficulty" heading over no chips.
  const chipsIfAny = (label, key, set, format, cmp) => {
    const values = uniq(key, cmp);
    if (values.length) box.append(chipGroup(label, values, set, format));
  };
  // One chip, on or off: which tree the whole page reads. Leads the row because it changes
  // what every number below means — the originals, or the same runs after the repair pass.
  if (HAS_REPAIRED) box.append(toggleChip("Runs shown", "Repaired", state.repaired, setRepaired));
  // Then the benchmark, since it changes what every other control means.
  if (BENCHMARKS.length > 1) {
    box.append(radioGroup("Benchmark", BENCHMARKS.map(b => ({ value: b.key, name: b.name })),
      state.benchmark, pickBenchmark));
  }
  box.append(chipGroup("Model", uniq("model"), state.models, shortModel));
  chipsIfAny("Context used", "context_cache", state.contexts, ctxName);
  box.append(chipGroup("Language", uniq("language", byLanguage), state.languages, langName));
  if (hasEvalAxis()) {
    chipsIfAny("Eval difficulty", "eval_difficulty", state.evals, diffName, byDifficulty);
  }
  chipsIfAny("Few-shot difficulty", "fewshot_difficulty", state.fewshots, diffName, byDifficulty);
  box.append(radioGroup("Runs", [
    { value: "latest", name: "Latest per config" },
    { value: "all", name: "All runs" },
  ], state.runMode, v => { state.runMode = v; }));
  box.append(radioGroup("Reasoning engine", ENGINES.map(e => ({ value: e.key, name: e.name })),
    state.engine, v => { state.engine = v; }));
  box.append(radioGroup("Accuracy over", [
    { value: "validated", name: "Validated rows" },
    { value: "all", name: "All rows" },
  ], state.denom, v => { state.denom = v; }));
  box.append(radioGroup("Heatmap cells", [
    { value: "count", name: "Counts" },
    { value: "row", name: "Row %" },
  ], state.heatNorm, v => { state.heatNorm = v; }));
}

/* ------------------------------------------------------------------ tiles */
function renderTiles(runs) {
  const box = document.getElementById("tiles");
  clear(box);
  const agg = aggregate(runs);
  const denom = denomOf(agg);
  const denomName = state.denom === "validated" ? "validated rows" : "all rows";

  const tile = statTile;

  box.append(tile("Rows", String(agg.total), `${runs.length} run${runs.length === 1 ? "" : "s"}`));
  box.append(tile("Context valid", fmtPct(agg.context_ok, agg.total), `${agg.context_ok} / ${agg.total}`));
  box.append(tile("Question valid", fmtPct(agg.question_ok, agg.total), `${agg.question_ok} / ${agg.total}`));
  box.append(tile("Both valid", fmtPct(agg.both, agg.total), `${agg.both} / ${agg.total} reached reasoning`));
  // Sits next to "Both valid" on purpose: for a sentence-wise backend the two answer the
  // same question at different grains, and the gap between them is the share of rows lost to
  // a single untranslatable premise rather than to a wholesale failure.
  if (hasSentences(runs)) {
    box.append(tile("Sentences translated", fmtPct(agg.sentences_ok, agg.sentences),
      `${agg.sentences_ok} / ${agg.sentences} sentences`));
  }
  for (const lang of languagesPresent(runs)) {
    const s = aggregate(runsInLanguage(runs, lang.key));
    const d = denomOf(s);
    box.append(tile(`${lang.name} accuracy`, fmtPct(correctOf(s), d),
      `${correctOf(s)} / ${d} ${denomName}`));
  }
}

/* ------------------------------------------------------ 00. results matrix */
/** The whole grid in one table: models across, each split by output language and then by
 *  the two outcomes; few-shot difficulty down, each split by whether the predicate context
 *  was cached. A cell pools every selected run of that model × language × prompting setting
 *  over every eval difficulty, and prints the share with its numerator in parentheses —
 *  "Translated" is both halves compiling out of all rows (count: rows that compiled), "Correct
 *  logic" is rows either engine got right out of whatever the Accuracy-over control names
 *  (count: rows correct in DriftNARS or ONA), and "True/False" is the same either-engine
 *  correctness over the rows that translated, with the Uncertain-gold rows left out of both
 *  sides (parentheses: that fraction). Pooling the engines here is deliberate: the matrix is
 *  the one-glance view, and the engine toggle lower down is for the detail.
 *
 *  Two kinds of run do not fit the few-shot × predicate grid and get rows of their own rather
 *  than being dropped or squeezed into a cell that would misdescribe them: level-0 runs (no
 *  examples at all, so no difficulty to file them under) and rule-based runs (no prompting).
 */
const MATRIX_OUTCOMES = [
  { key: "correct",    name: "Correct logic" },   // either engine, see renderMatrix
  { key: "translated", name: "Translated" },
  { key: "tf",         name: "True/False" },      // correct ÷ translated, Uncertain rows excluded
];

/** The row spec: [{label, cells: [{label, match(run)}]}] — a block per few-shot difficulty
 *  present, each with a no-predicate-context and a predicate-context row, plus the two
 *  out-of-grid blocks when such runs are selected. */
function matrixBlocks(runs) {
  const blocks = [];
  if (runs.some(r => applies(r.context_cache) && r.context_cache === 0)) {
    blocks.push({ label: "no examples", rows: [
      { label: ctxName(0), match: r => applies(r.context_cache) && r.context_cache === 0 }] });
  }
  const difficulties = [...new Set(runs.filter(r => applies(r.context_cache) && r.context_cache > 0)
    .map(r => r.fewshot_difficulty))].sort(byDifficulty);
  for (const d of difficulties) {
    blocks.push({ label: `${diffName(d)} examples`, rows: [
      { label: "no predicate context", match: r => r.context_cache === 1 && r.fewshot_difficulty === d },
      { label: "predicate context",    match: r => r.context_cache === 2 && r.fewshot_difficulty === d },
    ] });
  }
  if (runs.some(r => !applies(r.context_cache))) {
    blocks.push({ label: "rule-based", rows: [
      { label: ctxName(null), match: r => !applies(r.context_cache) }] });
  }
  return blocks;
}

function renderMatrix(runs) {
  const card = document.getElementById("card-matrix");
  const denomName = state.denom === "validated" ? "validated rows" : "all rows";
  cardHeader(card, "matrix", `Results matrix — ${benchName(state.benchmark)}`,
    `Every selected run pooled into one cell per model, output language and prompting setting. ` +
    `"Translated" is the share of rows whose context and question both compiled, over all rows, with ` +
    `that count of rows in parentheses; "Correct logic" is the share of rows that either engine ` +
    `(DriftNARS or ONA) answered correctly, over ${denomName}, with that count in parentheses — this ` +
    `column pools both engines and does not follow the engine toggle. "True/False" drops the rows whose ` +
    `gold answer is Uncertain and asks, of the remaining rows that translated, how many either engine got ` +
    `right — the share, with that fraction in parentheses. Rows are the few-shot examples the run was ` +
    `primed with, split by whether the predicate context was cached alongside them.`,
    false);
  // Checkboxes rather than chips: each is one switch on one card, not a filter over the page.
  const checkbox = (id, key, text) => {
    const input = el("input", { type: "checkbox", id });
    input.checked = state[key];
    input.addEventListener("change", () => { state[key] = input.checked; render(); });
    return el("label", { class: "check", for: id }, input, el("span", { text }));
  };
  card.append(el("div", { class: "cardcontrols" },
    checkbox("matrix-heat", "matrixHeat", "Colour cells by value (deeper yellow = higher share)"),
    checkbox("matrix-tf", "matrixTF", "Show True/False column")));

  if (!runs.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  const models = MODELS_PRESENT(runs);
  const languages = languagesPresent(runs).map(l => l.key);
  const blocks = matrixBlocks(runs);
  const outcomes = MATRIX_OUTCOMES.filter(o => o.key !== "tf" || state.matrixTF);

  const table = el("table", { class: "data matrix" });
  const thead = el("thead");
  // Row 1: models. Row 2: languages under each model. Row 3: outcomes under each language.
  const r1 = el("tr", {}, el("th", { rowspan: 3, colspan: 2, class: "corner", text: "few-shot examples" }));
  const r2 = el("tr");
  const r3 = el("tr");
  for (const model of models) {
    r1.append(el("th", { colspan: languages.length * outcomes.length, class: "model", text: shortModel(model) }));
    for (const lang of languages) {
      const tint = langTint(lang);
      r2.append(el("th", { colspan: outcomes.length, class: "lang", style: `background:${tint}`, text: langName(lang) }));
      for (const outcome of outcomes) {
        r3.append(el("th", { class: "num outcome", style: `background:${tint}`, text: outcome.name }));
      }
    }
  }
  thead.append(r1, r2, r3);
  table.append(thead);

  const tbody = el("tbody");
  blocks.forEach((block, bi) => {
    block.rows.forEach((row, ri) => {
      const tr = el("tr", { class: bi % 2 ? "alt" : "" });
      if (ri === 0) tr.append(el("th", { rowspan: block.rows.length, class: "block", text: block.label }));
      tr.append(el("th", { class: "setting", text: row.label }));
      for (const model of models) {
        for (const lang of languages) {
          const cellRuns = runs.filter(r => r.model === model && r.language === lang && row.match(r));
          const s = cellRuns.length ? aggregate(cellRuns) : null;
          const tint = langTint(lang, 0.5);
          if (!s) {
            outcomes.forEach((_, oi) => tr.append(el("td", {
              class: "num none" + (oi === 0 ? " first" : ""), style: `background:${tint}`, text: "—" })));
            continue;
          }
          const denom = denomOf(s);
          // [numerator, denominator]; the cell prints the share and the numerator.
          // [numerator, denominator, what the parentheses show, what the hover says].
          const cells = {
            translated: [s.both, s.total, `(${s.both})`,
                         "rows translated (context and question)"],
            correct: [s.correct_either, denom, `(${s.correct_either})`,
                      `${denomName} correct in DriftNARS or ONA`],
            tf: [s.tf_correct_either, s.tf_both, `(${s.tf_correct_either}/${s.tf_both})`,
                 "translated True/False rows correct in DriftNARS or ONA (Uncertain rows excluded)"],
          };
          outcomes.forEach((outcome, oi) => {
            const [num, den, paren, what] = cells[outcome.key];
            // With the heat on, the share sets how much yellow is washed over the surface —
            // a translucent tint rather than the heatmap's opaque ramp, so the page's text
            // colours stay as they are and the value still reads at a glance; a cell with no
            // denominator has no share and keeps the language tint instead.
            const heat = state.matrixHeat && den > 0;
            const fill = heat ? heatTint(num / den) : tint;
            const td = el("td", { class: "num" + (oi === 0 ? " first" : "") + (heat ? " heat" : ""),
                                  style: `background:${fill}` });
            td.append(el("span", { class: "pct", text: den ? fmtPct(num, den) : "—" }));
            td.append(el("span", { class: "n", text: ` ${paren}` }));
            td.title = `${shortModel(model)} · ${langName(lang)} · ${block.label}, ${row.label}\n` +
                       `${num} of ${den} ${what} · ${cellRuns.length} run${cellRuns.length === 1 ? "" : "s"}`;
            tr.append(td);
          });
        }
      }
      tbody.append(tr);
    });
  });
  table.append(tbody);
  card.append(el("div", { class: "tablewrap" }, table));
}

/** The models with at least one selected run, in the page's model order. */
const MODELS_PRESENT = runs => [...new Set(runs.map(r => r.model))].sort();
/** The matrix's value wash: the page's yellow (`--series-4`) mixed into the surface by the
 *  share, translucent at every value so the ink keeps its contrast and the fill reads as a
 *  tint, not a swatch. The mapping is not linear, because the values are not spread out: the
 *  cells cluster between 40% and 100%, and a straight ramp gave 50% and 70% almost the same
 *  wash. Shares up to HEAT_FLOOR get no colour, the rest is stretched over the ramp and eased
 *  with a cosine so the slope is steepest through the middle — 50% and 70% land about
 *  fifteen mix-points apart, and only the top end approaches HEAT_MAX. */
const HEAT_FLOOR = 0.2, HEAT_MAX = 42;
const heatTint = share => {
  const t = Math.max(0, Math.min(1, (share - HEAT_FLOOR) / (1 - HEAT_FLOOR)));
  const eased = 0.5 - 0.5 * Math.cos(Math.PI * t);
  return `color-mix(in srgb, ${css("--series-4")} ${Math.round(HEAT_MAX * eased)}%, var(--surface-1))`;
};
/** A language's series colour at a whisper, for tinting a column group. `scale` thins it
 *  further for body cells so the header still reads as the stronger of the two. */
// Mixed into the card surface rather than transparent, so a tinted header stays opaque when
// it is pinned over scrolling body cells.
const langTint = (lang, scale = 1) =>
  `color-mix(in srgb, ${langColor(lang)} ${Math.round(14 * scale)}%, var(--surface-1))`;

/* ------------------------------------------------------ 0. results at a glance */
/** The evaluation card below draws one bar per run, which is the right grain for reading a
 *  single configuration but the wrong one for the question the page is usually opened with —
 *  how do the models compare, and what did the cached reference material buy. This card
 *  answers both first: every selected run pooled per model, with one bar per language and
 *  context level, in the same encoding the detailed card uses — dark green is what reasoned
 *  correctly, light green what translated but did not, and the bar's full extent is every
 *  row — so the summary and the detail read as two grains of one thing. Shares are of all
 *  rows so the stack nests; accuracy over validated rows only is in the hover and the table.
 *
 *  The context bars pool the few-shot difficulties by default, since "did the predicate
 *  context help" is a question about the level. The in-card switch splits them the way the
 *  detailed card's headings do (`contextGroupKey`), for when priming difficulty is the point.
 */
const SUMMARY_MODES = [
  { value: "level", name: "Context level" },
  { value: "group", name: "Context level × few-shot difficulty" },
];

/** Per model: one bar per language × context bucket, ordered language, then context. */
function summaryGroups(runs) {
  const byGroup = state.summaryBy === "group";
  // Bucket identity for a run's context: the raw level, or the level plus its few-shot
  // difficulty. Rule-based runs have no level and form a bucket of their own either way.
  const bucketKey = run => byGroup ? contextGroupKey(run)
    : applies(run.context_cache) ? String(run.context_cache) : "rule";
  const bucketLabel = run => byGroup ? contextGroupLabel(run) : ctxName(run.context_cache);
  const ctxOrder = run => applies(run.context_cache) ? run.context_cache : -1;

  const models = new Map();
  for (const run of runs) {
    if (!models.has(run.model)) {
      models.set(run.model, { model: run.model, label: shortModel(run.model), runs: [], bars: new Map() });
    }
    const g = models.get(run.model);
    g.runs.push(run);
    const key = `${run.language}|${bucketKey(run)}`;
    if (!g.bars.has(key)) {
      g.bars.set(key, {
        lang: LANGUAGES.find(l => l.key === run.language),
        context: bucketLabel(run), ctxOrder: ctxOrder(run), fewshot: run.fewshot_difficulty,
        runs: [],
      });
    }
    g.bars.get(key).runs.push(run);
  }
  const groups = [...models.values()].sort((a, b) => a.model.localeCompare(b.model));
  for (const g of groups) {
    // Same order as the evaluation card: uncached first, then few-shot difficulty before
    // context level, so the two bars that share examples and differ only in the predicate
    // context sit together.
    g.bars = [...g.bars.values()].sort((a, b) =>
      LANGUAGES.indexOf(a.lang) - LANGUAGES.indexOf(b.lang) ||
      Math.min(a.ctxOrder, 1) - Math.min(b.ctxOrder, 1) ||
      // At the level grain a bar pools every few-shot difficulty, so its `fewshot` is just
      // whichever run arrived first and must not order anything.
      (!byGroup || a.ctxOrder < 1 ? 0 : byDifficulty(a.fewshot, b.fewshot)) ||
      a.ctxOrder - b.ctxOrder);
    for (const bar of g.bars) bar.s = aggregate(bar.runs);
  }
  return groups;
}

function renderSummary(runs) {
  const card = document.getElementById("card-summary");
  const engineName = ENGINES.find(e => e.key === state.engine).name;
  const view = cardHeader(card, "summary", `Results at a glance — ${benchName(state.benchmark)}`,
    `Every selected run pooled per model, with one bar for each output language and context ` +
    `level it was run under, so the models compare down the page and the effect of the cached ` +
    `reference material reads within each model. Dark green is the share of rows ${engineName} ` +
    `answered correctly; light green translated (both context and question compiled) but did not ` +
    `reason to the right answer; the rest failed translation. Shares are of all pooled rows. The ` +
    `card below breaks the same numbers down run by run.`,
    true);

  const colors = Object.fromEntries(STACK_STATES.map(s => [s.key, css(s.css)]));
  const controls = el("div", { class: "cardcontrols" });
  controls.append(radioGroup("Context bars", SUMMARY_MODES, state.summaryBy, v => { state.summaryBy = v; }));
  card.append(controls);
  card.append(legendRow([
    { name: `Reasoned correctly (${engineName})`, color: colors[REASONING_STATE.key] },
    { name: "Translated only", color: colors.translated_only },
    { name: "Failed translation", color: css("--grid") },
  ]));

  if (!runs.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }
  const groups = summaryGroups(runs);

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Model" }, { name: "Language" }, { name: "Context used" },
       { name: "Runs", num: true }, { name: "Rows", num: true },
       { name: "Translated", num: true }, { name: `Correct (${engineName})`, num: true },
       { name: "Accuracy, all rows", num: true }, { name: "Accuracy, validated rows", num: true }],
      groups.flatMap(g => g.bars.map(b => [
        g.label, b.lang.name, b.context, String(b.runs.length), String(b.s.total),
        fmtPct(b.s.both, b.s.total), String(b.s.reasoning_ok), fmtPct(b.s.reasoning_ok, b.s.total),
        fmtPct(b.s.reasoning_ok, b.s.evaluated),
      ]))));
    return;
  }

  // One heading row per model, then a short bar per language × context. The language is a
  // coloured cap plus its name on the first bar of its block; the context label sits
  // right-aligned against the axis, so the gutter reads language, then setting.
  const HEAD_H = 26, BAR_ROW = 20, barH = 13, LANG_GAP = 9, GROUP_GAP = 16;
  // Rules mark the two kinds of boundary at two weights: a heavy one between models, a
  // hairline between a model's language blocks, so the eye can tell "next model" from
  // "next language" without reading the labels.
  // Text tokens rather than --axis: the axis grey is tuned to recede behind bars, and in dark
  // mode it all but vanishes against the card; a divider has to be seen.
  const MODEL_RULE = { stroke: css("--text-secondary"), "stroke-width": 3 };
  const LANG_RULE = { stroke: css("--text-muted"), "stroke-width": 1 };
  // Wide enough for "few-shot + predicate context — medium" beside a language name.
  const GUTTER = state.summaryBy === "group" ? 400 : 330, padR = 210, padT = 6, axisH = 44;
  const width = Math.max(560, card.clientWidth - 44);
  const plotW = width - GUTTER - padR;
  const x = v => plotW * v;   // v is a share in [0, 1]
  const langBlocks = g => new Set(g.bars.map(b => b.lang.key)).size;
  const plotH = groups.reduce((sum, g) =>
    sum + HEAD_H + g.bars.length * BAR_ROW + (langBlocks(g) - 1) * LANG_GAP + GROUP_GAP, 0);
  const node = svg("svg", { width, height: padT + plotH + axisH, role: "img",
    "aria-label": "Share of rows translated and reasoned correctly per model, one bar per language and context level" });

  for (const t of [0, 0.25, 0.5, 0.75, 1]) {
    node.append(svg("line", { x1: GUTTER + x(t), y1: padT, x2: GUTTER + x(t), y2: padT + plotH,
      stroke: css("--grid"), "stroke-width": 1 }));
    node.append(svg("text", { x: GUTTER + x(t), y: padT + plotH + 16, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: `${Math.round(t * 100)}%` }));
  }
  node.append(svg("line", { x1: GUTTER, y1: padT, x2: GUTTER, y2: padT + plotH,
    stroke: css("--axis"), "stroke-width": 1 }));
  axisTitle(node, GUTTER + plotW / 2, padT + plotH + 36, "share of pooled dataset rows");

  let cursorY = padT;
  groups.forEach((g, gi) => {
    const pooled = aggregate(g.runs);
    if (gi > 0) {
      // Centred in the gap left by the previous group's GROUP_GAP.
      node.append(svg("line", { x1: 0, y1: cursorY - GROUP_GAP / 2, x2: width, y2: cursorY - GROUP_GAP / 2, ...MODEL_RULE }));
    }
    node.append(svg("text", { x: 4, y: cursorY + HEAD_H / 2 + 5,
      fill: css("--text-primary"), "font-size": 12.5, "font-weight": 600, text: g.label }));
    node.append(svg("text", { x: GUTTER - 10, y: cursorY + HEAD_H / 2 + 5, "text-anchor": "end",
      fill: css("--text-muted"), "font-size": 10.5, "font-variant-numeric": "tabular-nums",
      text: `${g.runs.length} run${g.runs.length === 1 ? "" : "s"} · ${pooled.total} rows` }));
    cursorY += HEAD_H;

    let lastLang = null;
    for (const bar of g.bars) {
      const s = bar.s;
      const firstOfLang = bar.lang.key !== lastLang;
      if (firstOfLang && lastLang !== null) {
        cursorY += LANG_GAP;  // a breath between language blocks, with the hairline centred in it
        node.append(svg("line", { x1: 18, y1: cursorY - LANG_GAP / 2, x2: width, y2: cursorY - LANG_GAP / 2, ...LANG_RULE }));
      }
      const y = cursorY + (BAR_ROW - barH) / 2;
      // Language cap on every bar of the block, the name once, so a block reads as one thing
      // while each bar still carries its colour.
      node.append(svg("rect", { x: 18, y, width: 3, height: barH, rx: 1.5, fill: langColor(bar.lang.key) }));
      if (firstOfLang) {
        node.append(svg("text", { x: 28, y: y + barH / 2 + 4,
          fill: css("--text-secondary"), "font-size": 11.5, "font-weight": 550, text: bar.lang.name }));
      }
      node.append(svg("text", { x: GUTTER - 10, y: y + barH / 2 + 4, "text-anchor": "end",
        fill: css("--text-secondary"), "font-size": 11, text: bar.context }));
      lastLang = bar.lang.key;

      // the untranslated remainder as a quiet track, so 100% is always visible
      node.append(svg("path", { d: barPath(GUTTER, y, plotW, barH, 4), fill: css("--grid") }));
      const segments = [
        [REASONING_STATE, s.reasoning_ok / (s.total || 1)],
        [TRANSLATION_STATES[0], s.translated_only / (s.total || 1)],
      ].filter(([, v]) => v > 0);
      let cursor = 0;
      segments.forEach(([st, share], idx) => {
        const last = idx === segments.length - 1;
        const w = Math.max(0, x(share) - (last ? 0 : 2));
        const path = svg("path", {
          d: last && cursor + share >= 0.999 ? barPath(GUTTER + x(cursor), y, w, barH, 4)
                                               : segPath(GUTTER + x(cursor), y, w, barH),
          fill: colors[st.key] });
        hoverable(path, `${g.label} · ${bar.lang.name} · ${bar.context}`, [
          { value: fmtPct(s.reasoning_ok, s.total), label: `reasoned correctly (${engineName}), of all rows`,
            color: colors[REASONING_STATE.key] },
          { value: fmtPct(s.reasoning_ok, s.evaluated), label: "accuracy over validated rows" },
          { value: fmtPct(s.both, s.total), label: "translated (both halves compiled)", color: colors.translated_only },
          { value: `${s.total} rows · ${bar.runs.length} run${bar.runs.length === 1 ? "" : "s"}`, label: "pooled" },
        ]);
        node.append(path);
        cursor += share;
      });

      const label = svg("text", { x: GUTTER + plotW + 10, y: y + barH / 2 + 4,
        "font-size": 11.5, "font-variant-numeric": "tabular-nums" });
      label.append(svg("tspan", { fill: css("--status-good-deep-ink"), "font-weight": 550,
        text: fmtPct(s.reasoning_ok, s.total) }));
      label.append(svg("tspan", { fill: css("--text-muted"), text: " correct · " }));
      label.append(svg("tspan", { fill: css("--text-secondary"), text: fmtPct(s.both, s.total) }));
      label.append(svg("tspan", { fill: css("--text-muted"), text: " translated" }));
      node.append(label);
      cursorY += BAR_ROW;
    }
    cursorY += GROUP_GAP;
  });

  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------------ 1. translation + reasoning */
function renderEvaluation(runs) {
  const card = document.getElementById("card-evaluation");
  const engineName = ENGINES.find(e => e.key === state.engine).name;
  const nesting = activeLevels().map(l => ({
    model: "model", context: "context used", language: "language", eval: "eval difficulty",
  })[l.id]).join(" → ");
  const view = cardHeader(card, "evaluation",
    `Translation and reasoning evaluation — ${benchName(state.benchmark)}`,
    `Per run, what became of each dataset row. The warm segments and the light green are ` +
    `translation outcomes: context and question are validated separately, and a row only reaches a ` +
    `reasoning engine when both compile. The dark green carves out of that the rows ${engineName} then ` +
    `answered correctly — so the whole bar is the run, the green region is what translated, and the dark ` +
    `green is what survived end to end. Runs are nested ${nesting}, where "context used" carries the ` +
    `difficulty of the cached examples too — priming with hard examples is a different setting from ` +
    `priming with easy ones. Each heading carries both shares for everything beneath it.`,
    true);

  const colors = Object.fromEntries(STACK_STATES.map(s => [s.key, css(s.css)]));
  card.append(legendRow(
    [{ name: `${REASONING_STATE.name} (${engineName})`, color: colors[REASONING_STATE.key],
       icon: REASONING_STATE.icon }], "Reasoning"));
  card.append(legendRow(
    TRANSLATION_STATES.map(s => ({ name: s.name, color: colors[s.key], icon: s.icon })), "Translation"));
  // The tint is a band, not a mark, so it gets its own legend row rather than a swatch
  // alongside the segment colours it deliberately stays quieter than.
  card.append(legendRow(
    languagesPresent(runs).map(l => ({ name: l.name, color: langColor(l.key) })), "Banded by"));

  if (!runs.length) { card.append(el("p", { class: "empty", text: "No runs match the current filters." })); return; }

  const overall = aggregate(runs);
  if (overall.total) {
    const same = overall.agree === overall.total;
    card.append(el("p", { class: "note", style: "margin:-4px 0 14px",
      text: same
        ? `Reasoning read from ${engineName}. DriftNARS and ONA return identical labels and frequencies on all ${overall.total} selected rows, so the engine choice does not move these numbers.`
        : `Reasoning read from ${engineName}. DriftNARS and ONA agree on ${overall.agree} of ${overall.total} selected rows.` }));
  }

  const entries = validationTree(runs);

  if (view === "table") {
    const evalAxis = hasEvalAxis();
    card.append(dataTable(
      [{ name: "Model" }, { name: "Context used" }, { name: "Language" },
       ...(evalAxis ? [{ name: "Eval difficulty" }] : []),
       { name: "Run" }, { name: "Rows", num: true },
       ...STACK_STATES.map(s => ({ name: s.name, num: true })),
       { name: "Translated %", num: true }, { name: "Reasoned %", num: true }],
      entries.filter(e => e.kind === "bar").map(({ run, siblings }) => {
        const s = runStats(run);
        // The chart can leave a lone run unlabelled under its heading; a table row has no
        // heading to lean on, so it always falls back to something that identifies the run.
        const which = leafLabel(run, siblings) ||
          `${run.timestamp.slice(4, 6)}-${run.timestamp.slice(6, 8)} ${run.timestamp.slice(9, 11)}:${run.timestamp.slice(11, 13)}`;
        return [shortModel(run.model), contextGroupLabel(run), langName(run.language),
                ...(evalAxis ? [diffName(run.eval_difficulty)] : []), which, String(s.total),
                ...STACK_STATES.map(st => String(s[st.key])),
                fmtPct(s.both, s.total), fmtPct(s.reasoning_ok, s.total)];
      })));
    return;
  }

  // Row heights per depth: the four heading levels, then the bar row itself. The model and
  // context rows are taller than their text needs — that slack is the gap the axis breaks
  // across, so the division reads as space between panels rather than a crammed seam. A
  // model boundary carries both rows' slack, which is what makes it read as the larger break
  // without needing a rule of its own.
  const HEAD_H = [36, 34, 23, 22];
  const BAR_ROW = 27, barH = 17;
  // GUTTER fits the longest heading ("few-shot + predicate context — medium") alongside its
  // right-aligned stats; padR carries two percentages per bar row, not one.
  const INDENT = 15, GUTTER = 410, padR = 150, padT = 8, axisH = 50;  // axisH: ticks + title
  const entryH = e => e.kind === "header" ? HEAD_H[e.depth] : BAR_ROW;

  const width = Math.max(560, card.clientWidth - 44);
  const plotH = entries.reduce((sum, e) => sum + entryH(e), 0);
  const height = padT + plotH + axisH;
  const plotW = width - GUTTER - padR;
  const maxTotal = Math.max(...runs.map(r => r.rows.length), 1);
  const x = v => plotW * v / maxTotal;

  const node = svg("svg", { width, height, role: "img",
    "aria-label": `Stacked bars of translation and reasoning outcomes per ` +
                  `${benchName(state.benchmark)} run, grouped by ${nesting.replace(/ → /g, ", ")}` });

  // Layout runs before drawing: the language tint and the per-context plot panels both need
  // a subtree's vertical extent, which is only knowable once every row below it is placed.
  let layoutY = padT;
  const placed = entries.map(entry => {
    const h = entryH(entry);
    const row = { entry, y: layoutY, h };
    layoutY += h;
    return row;
  });
  /** Bottom edge of the subtree rooted at `placed[i]` — every following row deeper than it. */
  const subtreeEnd = i => {
    let end = placed[i].y + placed[i].h;
    for (let k = i + 1; k < placed.length && placed[k].entry.depth > placed[i].entry.depth; k++) {
      end = placed[k].y + placed[k].h;
    }
    return end;
  };

  const LEVELS = activeLevels();
  const CONTEXT_DEPTH = depthOf(LEVELS, "context"), LANG_DEPTH = depthOf(LEVELS, "language");

  // 1. One plot panel per context group. The axis and grid stop and restart at every context
  //    boundary rather than running the height of the card, so each context reads as its own
  //    small plot sharing one scale — the division *is* the axis breaking, with the context's
  //    own heading sitting in the gap above the panel it labels.
  const panels = [];
  placed.forEach(({ entry, y, h }, i) => {
    if (entry.kind === "header" && entry.depth === CONTEXT_DEPTH) {
      panels.push({ top: y + h - 2, bottom: subtreeEnd(i) + 3 });
    }
  });

  for (const panel of panels) {
    // recessive hairline grid, solid
    for (let t = 0; t <= maxTotal; t += 5) {
      const gx = GUTTER + x(t);
      node.append(svg("line", { x1: gx, y1: panel.top, x2: gx, y2: panel.bottom,
        stroke: css("--grid"), "stroke-width": 1 }));
    }
    node.append(svg("line", { x1: GUTTER, y1: panel.top, x2: GUTTER, y2: panel.bottom,
      stroke: css("--axis"), "stroke-width": 1 }));
  }

  // Ticks belong to the shared scale, not to any one panel, so they are drawn once.
  for (let t = 0; t <= maxTotal; t += 5) {
    node.append(svg("text", { x: GUTTER + x(t), y: padT + plotH + 18, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: String(t) }));
  }
  axisTitle(node, GUTTER + plotW / 2, padT + plotH + 38, "dataset rows");

  // 1b. Two weights of rule for the two boundaries a reader scans for: a heavy one across the
  //     top of every model after the first — sitting in the model heading's slack, which is
  //     what that slack is for — and a hairline above every language row that follows another
  //     language's subtree rather than its own context heading. Both are drawn over the panels
  //     and under the bands and bars, so they divide the plot without crossing anything on it.
  const MODEL_DEPTH = depthOf(LEVELS, "model");
  placed.forEach(({ entry, y }, i) => {
    if (i === 0) return;
    if (entry.kind === "header" && entry.depth === MODEL_DEPTH) {
      node.append(svg("line", { x1: 0, y1: y + 3, x2: width, y2: y + 3,
        stroke: css("--text-secondary"), "stroke-width": 3 }));
    } else if (entry.depth === LANG_DEPTH && placed[i - 1].entry.depth >= LANG_DEPTH) {
      // A folded-up lone run (FOLIO) is a bar row at this depth, and still starts a language.
      const indent = 4 + entry.depth * INDENT;
      node.append(svg("line", { x1: indent, y1: y, x2: width, y2: y,
        stroke: css("--text-muted"), "stroke-width": 1 }));
    }
  });

  // 2. Language identity rides the heading row only, as a tinted band with a saturated cap at
  //    the left edge. Drawn after the grid so the band reads as one clean stripe rather than
  //    being crossed by grid lines, and before the bars, which it never sits behind — keeping
  //    the tint off the plot area is what stops the warm one competing with the salmon
  //    "Question only" segment it shares a hue with. On a benchmark where language is the last
  //    level (FOLIO, with no eval-difficulty level below it), a lone run folds its bar onto
  //    that row, which is then a bar row and gets no band — deliberately, since banding it
  //    would put the tint behind the bar. The language name is on the row either way.
  placed.forEach(({ entry, y, h }) => {
    if (entry.kind !== "header" || entry.depth !== LANG_DEPTH) return;
    const lang = entry.runs[0].language;
    const colour = langColor(lang);
    node.append(svg("rect", { x: 2, y: y + 1, width: width - 4, height: h - 2, rx: 5,
      fill: colour, "fill-opacity": langBand(lang) }));
    node.append(svg("rect", { x: 2, y: y + 1, width: 3, height: h - 2, rx: 1.5,
      fill: colour, "fill-opacity": 0.75 }));
  });

  for (const { entry, y: cursorY, h } of placed) {
    const indent = 4 + entry.depth * INDENT;

    if (entry.kind === "header") {
      const agg = aggregate(entry.runs);
      const mid = cursorY + h / 2 + 4;
      node.append(svg("text", {
        x: indent, y: mid,
        fill: css(entry.depth === 0 ? "--text-primary" : "--text-secondary"),
        "font-size": [13, 12.5, 12, 11.5][entry.depth],
        "font-weight": entry.depth === 0 ? 650 : entry.depth === 1 ? 550 : 400,
        text: entry.label,
      }));
      // Two numbers in the same order and the same two colours the bar rows use, so the
      // words "translated"/"reasoned" don't have to be repeated on every heading — they
      // would collide with a label like "few-shot + predicate context — medium".
      const stats = svg("text", {
        x: GUTTER - 10, y: mid, "text-anchor": "end",
        fill: css("--text-muted"), "font-size": 10.5, "font-variant-numeric": "tabular-nums",
      });
      stats.append(svg("tspan", { fill: css("--text-secondary"),
        text: fmtPct(agg.both, agg.total) }));
      stats.append(svg("tspan", { text: " · " }));
      stats.append(svg("tspan", { fill: css("--status-good-deep-ink"),
        text: fmtPct(agg.reasoning_ok, agg.total) }));
      stats.append(svg("tspan", {
        text: ` · ${entry.runs.length} run${entry.runs.length === 1 ? "" : "s"}` }));
      node.append(stats);
      continue;
    }

    const run = entry.run;
    const s = runStats(run);
    const y = cursorY + (h - barH) / 2;
    // A folded-up leaf carries its level's own name (the eval difficulty), which belongs
    // against the bar it measures rather than out at the end of an indent chain — the
    // difficulties then read as one column beside the bars. A genuine child row is a run
    // identifier instead, so it stays in the gutter tree where the indent means something.
    node.append(entry.label
      ? svg("text", { x: GUTTER - 10, y: y + barH / 2 + 4, "text-anchor": "end",
          fill: css("--text-secondary"), "font-size": 11.5, text: entry.label })
      : svg("text", { x: indent, y: y + barH / 2 + 4,
          fill: css("--text-muted"), "font-size": 11, text: leafLabel(run, entry.siblings) }));

    let cursor = 0;
    const present = STACK_STATES.filter(st => s[st.key] > 0);
    present.forEach((st, idx) => {
      const value = s[st.key];
      const x0 = GUTTER + x(cursor);
      const w = Math.max(0, x(value) - (idx < present.length - 1 ? 2 : 0));  // 2px surface gap
      const last = idx === present.length - 1;
      const path = svg("path", {
        d: last ? barPath(x0, y, w, barH, 4) : segPath(x0, y, w, barH),
        fill: colors[st.key],
      });
      hoverable(path, runLabel(run), [
        { value: `${value} rows`, label: st.key === "reasoning_ok"
            ? `${st.name} (${engineName})` : `${st.name} (translation)`, color: colors[st.key] },
        { value: fmtPct(value, s.total), label: "of run", color: null },
        // The two headline shares travel with every segment, so a run can be read without
        // hunting for its row-end labels.
        { value: `${fmtPct(s.both, s.total)} / ${fmtPct(s.reasoning_ok, s.total)}`,
          label: "translated / reasoned" },
      ]);
      node.append(path);
      cursor += value;
    });

    node.append(svg("text", { x: GUTTER + x(s.total) + 10, y: y + barH / 2 + 4,
      fill: css("--text-secondary"), "font-size": 11.5, "font-variant-numeric": "tabular-nums",
      text: fmtPct(s.both, s.total) }));
    node.append(svg("text", { x: GUTTER + x(s.total) + 66, y: y + barH / 2 + 4,
      fill: css("--status-good-deep-ink"), "font-size": 11.5, "font-variant-numeric": "tabular-nums",
      "font-weight": 550, text: fmtPct(s.reasoning_ok, s.total) }));
  }

  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------- 2. sentence-level coverage (rule-based) */
/** How much of each row a sentence-wise backend managed, beside how many rows it finished.
 *
 *  The evaluation card above is the scoring view and is right to be all-or-nothing: a context
 *  missing one premise cannot support the row's conclusion, so it counts as failed. But that
 *  makes a backend that misses one sentence in five look identical to one that parsed nothing,
 *  and for a rule-based translator the difference is the entire diagnosis — a handful of
 *  sentence shapes it cannot yet handle versus a systematic failure. This card is the only
 *  place that gap is visible, so it appears only for backends that report per-sentence
 *  results and stays hidden for the LLM runs, which translate a context in one call and have
 *  no such breakdown to show.
 */
function renderSentences(runs) {
  const card = document.getElementById("card-sentences");
  const eligible = runs.filter(r => r.rows.some(row => applies(row.sentences)));
  // Nothing in the selection works a sentence at a time — not an empty card, no card.
  card.style.display = eligible.length ? "" : "none";
  if (!eligible.length) return;

  const view = cardHeader(card, "sentences",
    `Sentence-level translation coverage — ${benchName(state.benchmark)}`,
    "Only for backends that translate one sentence at a time. Each bar is a run's sentences — " +
    "every context premise plus the question — split into those that produced valid DriftScript " +
    "and those that did not. The percentage pair at the right is sentences translated, then rows " +
    "translated completely: a row needs every one of its sentences, so a few scattered failures " +
    "cost far more rows than sentences. The evaluation card scores the second number; this one " +
    "says how close the first came.",
    true);

  const OK = { name: "Sentence translated", css: "--status-good" };
  const BAD = { name: "Sentence failed", css: "--status-critical" };
  card.append(legendRow([OK, BAD].map(s => ({ name: s.name, color: css(s.css) }))));

  // `runLabel` names every axis the page knows about, which here is mostly repetition: a
  // sentence-wise backend is DriftScript and unprompted by construction, so those two would
  // print identically on every row and push the part that differs off the left edge. Only
  // the dimensions that vary *within this card* earn a place, with the timestamp added when
  // that still leaves two rows indistinguishable.
  const varying = field => new Set(eligible.map(r => r[field])).size > 1;
  const showLang = varying("language"), showCtx = varying("context_cache");
  const shortLabel = run => [
    shortModel(run.model),
    showLang ? langName(run.language) : null,
    showCtx ? ctxName(run.context_cache) : null,
    hasEvalAxis() ? diffName(run.eval_difficulty) : null,
  ].filter(Boolean).join(" · ");
  const seen = {};
  for (const run of eligible) seen[shortLabel(run)] = (seen[shortLabel(run)] || 0) + 1;
  const label = run => shortLabel(run) +
    (seen[shortLabel(run)] > 1 ? ` · ${run.timestamp.slice(4, 8)} ${run.timestamp.slice(9, 13)}` : "");

  const stats = eligible.map(run => ({ run, s: runStats(run) }));

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Run" }, { name: "Sentences", num: true }, { name: "Translated", num: true },
       { name: "Failed", num: true }, { name: "Sentences %", num: true },
       { name: "Rows", num: true }, { name: "Rows complete", num: true },
       { name: "Rows %", num: true }],
      // The table has no left gutter to overflow, so it carries the full run identity.
      stats.map(({ run, s }) => [
        runLabel(run), String(s.sentences), String(s.sentences_ok),
        String(s.sentences - s.sentences_ok), fmtPct(s.sentences_ok, s.sentences),
        String(s.total), String(s.both), fmtPct(s.both, s.total)])));
    return;
  }

  const rowH = 30, barH = 17, padL = 268, padR = 150, padT = 6, axisH = 48;
  const width = Math.max(560, card.clientWidth - 44);
  const height = padT + stats.length * rowH + axisH;
  const plotW = width - padL - padR;
  const max = Math.max(...stats.map(({ s }) => s.sentences), 1);
  const step = max <= 50 ? 10 : max <= 200 ? 25 : 100;
  const x = v => plotW * v / max;

  const node = svg("svg", { width, height, role: "img",
    "aria-label": "Horizontal bars of sentences translated versus failed, per run" });

  for (let t = 0; t <= max; t += step) {
    const gx = padL + x(t);
    node.append(svg("line", { x1: gx, y1: padT, x2: gx, y2: padT + stats.length * rowH,
      stroke: css("--grid"), "stroke-width": 1 }));
    node.append(svg("text", { x: gx, y: padT + stats.length * rowH + 17, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: String(t) }));
  }
  node.append(svg("line", { x1: padL, y1: padT, x2: padL, y2: padT + stats.length * rowH,
    stroke: css("--axis"), "stroke-width": 1 }));
  axisTitle(node, padL + plotW / 2, padT + stats.length * rowH + 37, "sentences (context + question)");

  stats.forEach(({ run, s }, i) => {
    const y = padT + i * rowH + (rowH - barH) / 2;
    // Truncated with the full name on hover, the same way the error card handles a family
    // name too long for its gutter.
    const full = label(run);
    const shown = full.length > 38 ? full.slice(0, 37) + "…" : full;
    const text = svg("text", { x: padL - 12, y: y + barH / 2 + 4, "text-anchor": "end",
      fill: css("--text-secondary"), "font-size": 11.5, text: shown });
    text.append(svg("title", { text: runLabel(run) }));
    node.append(text);

    const segments = [[OK, s.sentences_ok], [BAD, s.sentences - s.sentences_ok]]
      .filter(([, v]) => v > 0);
    let cursor = 0;
    segments.forEach(([kind, value], idx) => {
      const x0 = padL + x(cursor);
      const last = idx === segments.length - 1;
      const w = Math.max(0, x(value) - (last ? 0 : 2));  // 2px surface gap
      const path = svg("path", {
        d: last ? barPath(x0, y, w, barH, 4) : segPath(x0, y, w, barH),
        fill: css(kind.css),
      });
      hoverable(path, runLabel(run), [
        { value: `${value} sentences`, label: kind.name, color: css(kind.css) },
        { value: fmtPct(value, s.sentences), label: "of the run's sentences" },
        { value: `${s.both} / ${s.total}`, label: "rows translated completely" },
      ]);
      node.append(path);
      cursor += value;
    });

    // The same two-number convention the evaluation card uses: the headline share, then the
    // stricter one it implies, in the colour each is measured in.
    node.append(svg("text", { x: padL + x(s.sentences) + 10, y: y + barH / 2 + 4,
      fill: css("--text-secondary"), "font-size": 11.5, "font-variant-numeric": "tabular-nums",
      text: fmtPct(s.sentences_ok, s.sentences) }));
    node.append(svg("text", { x: padL + x(s.sentences) + 66, y: y + barH / 2 + 4,
      fill: css("--status-good-deep-ink"), "font-size": 11.5, "font-variant-numeric": "tabular-nums",
      "font-weight": 550, text: fmtPct(s.both, s.total) }));
  });

  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------------------------ 3. error counts */
function errorCounts(runs) {
  const map = new Map();
  for (const run of runs) {
    for (const row of run.rows) {
      for (const side of ["context", "question"]) {
        // A list, not a single kind: an LLM fails a half once, but a sentence-wise backend
        // can fail the same context several times over, and each failure is a member of its
        // family. Counting the joined message once instead would both undercount the family
        // and make every multi-failure row its own.
        for (const kind of row[side + "_error_kinds"] || []) {
          if (!map.has(kind)) {
            map.set(kind, { kind, total: 0, context: 0, question: 0, samples: [],
                            ...Object.fromEntries(LANGUAGES.map(l => [l.key, 0])) });
          }
          const entry = map.get(kind);
          entry[side]++; entry[run.language]++; entry.total++;
          if (entry.samples.length < 6) {
            entry.samples.push({ run: runLabel(run), id: row.id, side, raw: row[side + "_error"] });
          }
        }
      }
    }
  }
  return [...map.values()].sort((a, b) => b.total - a.total || a.kind.localeCompare(b.kind));
}

function renderErrors(runs) {
  const card = document.getElementById("card-errors");
  const view = cardHeader(card, "errors", "Validation error counts — by output language",
    "Every failing context or question, bucketed by error family — the compiler/parser message with its " +
    "line/col coordinates, echoed statement, and zero-width characters stripped — and split by the language " +
    "the model was asked to write. Each language fails through its own validator (the DriftScript compiler, " +
    "the driftnars echo check, the FOL→Narsese compiler), so most families " +
    "belong to one language by construction; what the split shows is which failure modes dominate each. " +
    "An LLM row contributes at most one context and one question error, since validation stops at the " +
    "first failure; a sentence-wise backend validates each sentence on its own, so one row can contribute " +
    "several — the counts are failures, not rows.",
    true);

  card.append(legendRow(languagesPresent(runs).map(l => ({ name: l.name, color: langColor(l.key) }))));

  const entries = errorCounts(runs);
  if (!entries.length) {
    card.append(el("p", { class: "empty", text: "No validation errors in the selected runs." }));
    return;
  }

  if (view === "table") {
    card.append(dataTable(
      [{ name: "Error family" }, ...LANGUAGES.map(l => ({ name: l.name, num: true })),
       { name: "Context", num: true }, { name: "Question", num: true },
       { name: "Total", num: true }, { name: "Example raw message" }],
      entries.map(e => [
        el("code", { text: e.kind }), ...LANGUAGES.map(l => String(e[l.key])),
        String(e.context), String(e.question), String(e.total),
        el("details", { class: "row-detail" },
          el("summary", { text: `${e.samples.length} sample${e.samples.length === 1 ? "" : "s"}` }),
          el("pre", { text: e.samples.map(s => `[${s.run} · ${s.id} · ${s.side}]\n${s.raw}`).join("\n\n") })),
      ])));
    return;
  }

  const rowH = 28, barH = 16, padL = 330, padR = 56, padT = 6, axisH = 48;
  const width = Math.max(560, card.clientWidth - 44);
  const height = padT + entries.length * rowH + axisH;
  const plotW = width - padL - padR;
  const max = Math.max(...entries.map(e => e.total), 1);
  const step = max <= 10 ? 2 : max <= 25 ? 5 : 10;
  const x = v => plotW * v / max;

  const node = svg("svg", { width, height, role: "img",
    "aria-label": "Horizontal bars of validation error counts by family" });
  for (let t = 0; t <= max; t += step) {
    const gx = padL + x(t);
    node.append(svg("line", { x1: gx, y1: padT, x2: gx, y2: padT + entries.length * rowH,
      stroke: css("--grid"), "stroke-width": 1 }));
    node.append(svg("text", { x: gx, y: padT + entries.length * rowH + 17, "text-anchor": "middle",
      fill: css("--text-muted"), "font-size": 11, text: String(t) }));
  }
  node.append(svg("line", { x1: padL, y1: padT, x2: padL, y2: padT + entries.length * rowH,
    stroke: css("--axis"), "stroke-width": 1 }));
  axisTitle(node, padL + plotW / 2, padT + entries.length * rowH + 37,
    "failed translations (context + question)");

  entries.forEach((entry, i) => {
    const y = padT + i * rowH + (rowH - barH) / 2;
    const label = entry.kind.length > 46 ? entry.kind.slice(0, 45) + "…" : entry.kind;
    const text = svg("text", { x: padL - 12, y: y + barH / 2 + 4, "text-anchor": "end",
      fill: css("--text-secondary"), "font-size": 11.5, text: label });
    text.append(svg("title", { text: entry.kind }));
    node.append(text);

    const segments = LANGUAGES.map(l => [l, entry[l.key]]).filter(([, v]) => v > 0);
    let cursor = 0;
    segments.forEach(([lang, value], idx) => {
      const x0 = padL + x(cursor);
      const last = idx === segments.length - 1;
      const w = Math.max(0, x(value) - (last ? 0 : 2));
      const path = svg("path", {
        d: last ? barPath(x0, y, w, barH, 4) : segPath(x0, y, w, barH),
        fill: langColor(lang.key),
      });
      hoverable(path, entry.kind, [
        { value: String(value), label: `${lang.name} failures`, color: langColor(lang.key) },
        { value: `${entry.context} / ${entry.question}`, label: "context / question side" },
        { value: String(entry.total), label: "total in family" },
      ]);
      path.addEventListener("click", () => {
        state.drill = { type: "error", kind: entry.kind, language: lang.key,
                        name: `${lang.name} error family "${entry.kind}"` };
        render();
        document.getElementById("card-rows").scrollIntoView({ behavior: "smooth", block: "start" });
      });
      path.style.cursor = "pointer";
      node.append(path);
      cursor += value;
    });

    node.append(svg("text", { x: padL + x(entry.total) + 9, y: y + barH / 2 + 4,
      fill: css("--text-secondary"), "font-size": 11, "font-variant-numeric": "tabular-nums",
      text: String(entry.total) }));
  });

  card.append(el("div", { class: "plot" }, node));
}

/* ------------------------------------------------------------------ 2. heatmaps */
function confusion(runs) {
  const matrix = {};
  for (const gold of LABELS) {
    matrix[gold] = {};
    for (const pred of PREDICTED) matrix[gold][pred] = 0;
  }
  for (const run of runs) {
    for (const row of run.rows) {
      const gold = LABELS.includes(row.answer) ? row.answer : null;
      if (!gold) continue;
      const raw = row[state.engine + "_label"];
      const pred = raw === null || raw === undefined ? "Skipped" : (PREDICTED.includes(raw) ? raw : "Skipped");
      matrix[gold][pred]++;
    }
  }
  return matrix;
}

function renderHeatmaps(runs) {
  const card = document.getElementById("card-heatmap");
  const engineName = ENGINES.find(e => e.key === state.engine).name;
  const view = cardHeader(card, "heatmap",
    `Reasoning label heatmap — by output language · ${benchName(state.benchmark)}`,
    `Rows are the dataset's gold answer, columns the ${engineName} label, one matrix per translation ` +
    "language. \"Skipped\" is set apart in grey on its own scale: those rows failed translation validation " +
    "and never reached the engine, so they are not a prediction — but dropping them would overstate " +
    "coverage, and sharing the answers' colour scale let a bad translation run flatten every real " +
    "prediction. Click a cell to list its rows below.",
    true);

  const matrices = languagesPresent(runs).map(lang => ({
    lang, matrix: confusion(runsInLanguage(runs, lang.key)),
  }));

  if (view === "table") {
    for (const { lang, matrix } of matrices) {
      card.append(el("h3", { style: "font-size:13px;margin:14px 0 8px", text: lang.name }));
      card.append(dataTable(
        [{ name: "Gold \\ predicted" }, ...PREDICTED.map(p => ({ name: p, num: true })), { name: "Total", num: true }],
        LABELS.map(gold => {
          const total = PREDICTED.reduce((sum, p) => sum + matrix[gold][p], 0);
          return [gold, ...PREDICTED.map(p => String(matrix[gold][p])), String(total)];
        })));
    }
    return;
  }

  const grid = el("div", { class: "heatgrid" });
  // rowLabelW/headerH carry an axis title as well as the category names: both axes hold the
  // same three labels, so without titles there is nothing to say which way round it reads.
  // SKIP_GAP sets the Skipped column apart: it is not one of the engine's answers.
  const cell = 74, titleW = 20, rowLabelW = 96, headerH = 44, footerH = 6, SKIP_GAP = 14;
  const isSkip = pred => pred === "Skipped";
  const ANSWERS = PREDICTED.filter(p => !isSkip(p));
  const colX = j => rowLabelW + j * cell + (isSkip(PREDICTED[j]) ? SKIP_GAP : 0);

  for (const { lang, matrix } of matrices) {
    const totals = Object.fromEntries(LABELS.map(g => [g, PREDICTED.reduce((s, p) => s + matrix[g][p], 0)]));
    // Two scales, not one. Skipped rows never reached the engine, so letting them share the
    // answers' maximum meant one bad translation run flattened every real prediction to the
    // pale end of the ramp. Each scale now spans its own column group.
    const maxCount = Math.max(1, ...LABELS.flatMap(g => ANSWERS.map(p => matrix[g][p])));
    const maxSkip = Math.max(1, ...LABELS.map(g => matrix[g]["Skipped"] || 0));

    const width = rowLabelW + PREDICTED.length * cell + SKIP_GAP;
    const height = headerH + LABELS.length * cell + footerH;
    const node = svg("svg", { width, height, role: "img",
      "aria-label": `${lang.name} confusion matrix, gold answer by ${engineName} predicted label` });

    axisTitle(node, rowLabelW + (ANSWERS.length * cell) / 2, 15, `${engineName} predicted label`);
    axisTitle(node, titleW / 2 + 2, headerH + (LABELS.length * cell) / 2, "gold answer", true);

    PREDICTED.forEach((pred, j) => {
      node.append(svg("text", { x: colX(j) + cell / 2, y: headerH - 9, "text-anchor": "middle",
        fill: css(isSkip(pred) ? "--text-muted" : "--text-secondary"), "font-size": 11.5,
        "font-style": isSkip(pred) ? "italic" : "normal", text: pred }));
    });

    LABELS.forEach((gold, i) => {
      node.append(svg("text", { x: rowLabelW - 12, y: headerH + i * cell + cell / 2 + 4, "text-anchor": "end",
        fill: css("--text-secondary"), "font-size": 12, text: gold }));

      PREDICTED.forEach((pred, j) => {
        const count = matrix[gold][pred];
        const rowTotal = totals[gold];
        const share = rowTotal ? count / rowTotal : 0;
        const skip = isSkip(pred);
        const t = state.heatNorm === "row" ? share : count / (skip ? maxSkip : maxCount);
        const fill = count === 0 ? css("--plane") : (skip ? neutralColor(t) : seqColor(t));
        const x0 = colX(j), y0 = headerH + i * cell;
        // 2px surface gap between cells — no borders drawn around marks
        const rect = svg("rect", { x: x0 + 1, y: y0 + 1, width: cell - 2, height: cell - 2,
          rx: 4, fill, style: "cursor:pointer" });
        hoverable(rect, `${lang.name}: ${gold} → ${pred}`, [
          { value: String(count), label: "rows", color: fill },
          { value: rowTotal ? (100 * share).toFixed(1) + "%" : "—", label: `of gold ${gold}` },
          { value: engineName, label: "engine" },
        ]);
        rect.addEventListener("click", () => {
          state.drill = { type: "cell", language: lang.key, gold, pred,
                          name: `${lang.name}: gold ${gold} → ${engineName} predicted ${pred}` };
          render();
          document.getElementById("card-rows").scrollIntoView({ behavior: "smooth", block: "start" });
        });
        node.append(rect);

        if (count > 0) {
          // label inside the fill: white or ink picked by the fill's luminance
          // 0.179 is the luminance where white and black text swap places for contrast
          const ink = relLuminance(fill) > 0.179 ? "#0b0b0b" : "#ffffff";
          node.append(svg("text", { x: x0 + cell / 2, y: y0 + cell / 2 + 1, "text-anchor": "middle",
            fill: ink, "font-size": 15, "font-weight": 600, "pointer-events": "none",
            text: state.heatNorm === "row" ? (100 * share).toFixed(0) + "%" : String(count) }));
          node.append(svg("text", { x: x0 + cell / 2, y: y0 + cell / 2 + 17, "text-anchor": "middle",
            fill: ink, "font-size": 10.5, opacity: 0.72, "pointer-events": "none",
            text: state.heatNorm === "row" ? `${count} rows` : (rowTotal ? (100 * share).toFixed(0) + "%" : "") }));
        }
      });
    });

    // Two scales on the chart means two scales in the legend, or the grey column reads as
    // the pale end of the blue one.
    const rampOf = fn => {
      const bar = el("span", { class: "ramp" });
      for (let s = 0; s < 7; s++) bar.append(el("i", { style: `background:${fn(s / 6)}` }));
      return bar;
    };
    const byRow = state.heatNorm === "row";
    grid.append(el("div", { class: "heatblock" },
      el("h3", { text: lang.name }),
      el("div", { class: "plot" }, node),
      el("div", { class: "scalelegend" },
        el("span", { text: byRow ? "0%" : "0" }), rampOf(seqColor),
        el("span", { text: byRow ? "100% of gold row" : `${maxCount} rows` })),
      el("div", { class: "scalelegend" },
        el("span", { class: "skipnote", text: "skipped" }), rampOf(neutralColor),
        el("span", { text: byRow ? "100% of gold row" : `${maxSkip} rows` }))));
  }

  card.append(grid);
}

/* ------------------------------------------------------------------ 4. row table */
function matchesDrill(run, row) {
  const d = state.drill;
  if (!d) return true;
  if (d.language && run.language !== d.language) return false;
  if (d.type === "error") {
    return (row.context_error_kinds || []).includes(d.kind) ||
           (row.question_error_kinds || []).includes(d.kind);
  }
  if (d.type === "cell") {
    const raw = row[state.engine + "_label"];
    const pred = raw === null || raw === undefined ? "Skipped" : raw;
    return row.answer === d.gold && pred === d.pred;
  }
  return true;
}

function renderRows(runs) {
  const card = document.getElementById("card-rows");
  cardHeader(card, "rows", "Rows",
    "Every record in the selected runs. Clicking a heatmap cell or an error bar filters this table. " +
    "Note the pipeline only stores the translated context, not the translated question, so the expansion " +
    "shows context output only.",
    false);

  const bar = el("div", { class: "drillbar" });
  const entries = [];
  for (const run of runs) for (const row of run.rows) if (matchesDrill(run, row)) entries.push({ run, row });

  if (state.drill) {
    bar.append(el("span", { text: `Filtered to ${state.drill.name}` }));
    bar.append(el("button", { type: "button", text: "Clear filter",
      onclick: () => { state.drill = null; render(); } }));
  }
  bar.append(el("span", { text: `${entries.length} row${entries.length === 1 ? "" : "s"}` }));
  card.append(bar);

  if (!entries.length) { card.append(el("p", { class: "empty", text: "No rows match." })); return; }

  const pill = (text, kind) => el("span", { class: "pill " + kind, text });
  /** The context cell. A sentence-wise backend can fail a context by one premise out of
   *  five, which still counts as a failed row — the engines would answer from an incomplete
   *  premise set — but "fail" alone hides how much of it did translate, so the fraction
   *  rides along on the pill. */
  const sentenceCell = row => {
    if (row.context_ok) return pill("pass", "ok");
    if (!applies(row.context_sentences) || !row.context_sentence_fails) return pill("fail", "bad");
    return pill(`fail ${row.context_sentences - row.context_sentence_fails}/${row.context_sentences}`, "bad");
  };
  const labelCell = (value, gold) => {
    if (value === null || value === undefined) return pill("skipped", "skip");
    return pill(value, value === gold ? "ok" : "bad");
  };

  const rows = entries.slice(0, 400).map(({ run, row }) => {
    // Which sentences failed is the whole reason a sentence-wise row failed at all, and the
    // raw joined error message does not say — it lists the errors without the text that
    // produced them. A sentence the translator declined silently leaves no entry here at
    // all, so the count is stated separately and the shortfall is spelt out rather than
    // leaving the list looking complete when it is not.
    const failed = (row.failed_sentences || []).map(
      f => `  [${f.side}] ${f.sentence}\n        ${f.error}`).join("\n");
    const unexplained = (row.sentence_fails || 0) - (row.failed_sentences || []).length;
    const failBlock = row.sentence_fails
      ? `\n\nUNTRANSLATED SENTENCES (${row.sentence_fails} of ${row.sentences})\n` +
        (failed ? failed + "\n" : "") +
        (unexplained > 0
          ? `  ${unexplained} produced no statements and no error — the pipeline records ` +
            `only the count, not which sentence.`
          : "")
      : "";
    const detail = el("details", { class: "row-detail" },
      el("summary", { text: "context / output" }),
      el("pre", { text:
        `CONTEXT\n${row.context}\n\nQUESTION\n${row.question}\n\nCONTEXT OUTPUT\n` +
        (row.context_output.length ? row.context_output.join("\n") : "(none)") +
        failBlock +
        (row.context_error ? `\n\nCONTEXT ERROR\n${row.context_error}` : "") +
        (row.question_error ? `\n\nQUESTION ERROR\n${row.question_error}` : "") }));
    return [
      runLabel(run), String(row.id),
      sentenceCell(row),
      row.question_ok ? pill("pass", "ok") : pill("fail", "bad"),
      String(row.answer),
      labelCell(row.driftnars_label, row.answer),
      labelCell(row.ona_label, row.answer),
      row.driftnars_freq === null || row.driftnars_freq === undefined ? "—" : Number(row.driftnars_freq).toFixed(2),
      row.ona_freq === null || row.ona_freq === undefined ? "—" : Number(row.ona_freq).toFixed(2),
      detail,
    ];
  });

  card.append(dataTable([
    { name: "Run" }, { name: "Id" }, { name: "Ctx" }, { name: "Q" }, { name: "Gold" },
    { name: "DriftNARS" }, { name: "ONA" }, { name: "DN freq", num: true }, { name: "ONA freq", num: true },
    { name: "Detail" },
  ], rows));

  if (entries.length > rows.length) {
    card.append(el("p", { class: "note", style: "margin:12px 0 0",
      text: `Showing the first ${rows.length} of ${entries.length} rows — narrow the filters to see the rest.` }));
  }
}

/* ------------------------------------------------------------------ render */
function render() {
  const runs = selectedRuns();
  withFocusPreserved(renderControls);

  const configs = new Set(runs.map(r => `${r.model}|${r.language}|${r.context_cache}|${r.difficulty}`));
  // With the toggle on, say so where every number's meaning is set — and say how many of
  // the runs on screen are originals standing in for a twin the repair pass never wrote.
  const standIns = state.repaired ? runs.filter(r => r.source === "original").length : 0;
  document.getElementById("summary-line").replaceChildren(
    el("strong", { text: benchName(state.benchmark) }),
    ...(state.repaired ? [el("span", { text: " · " }), el("strong", { text: "repaired translations" }),
      el("span", { text: ` from ${DATA.repaired_root}` +
        (standIns ? ` (${standIns} run${standIns === 1 ? "" : "s"} with no repaired twin shown as original)` : "") })] : []),
    el("span", { text: ` · ${runs.length} run(s) across ${configs.size} config(s) · ` }),
    el("strong", { text: `${aggregate(runs).total} rows` }),
    el("span", { text: state.runMode === "latest" ? " · showing the newest run of each config" : " · showing every run" }));

  renderTiles(runs);
  renderMatrix(runs);
  renderSummary(runs);
  renderEvaluation(runs);
  renderSentences(runs);
  renderHeatmaps(runs);
  renderErrors(runs);
  renderRows(runs);
}

/* ------------------------------------------------------------------ boot */
document.getElementById("subtitle").textContent =
  BENCHMARKS.map(b => `${runsOfBenchmark(b.key).length} ${b.name} runs`).join(" · ") +
  ` from ${DATA.root}` +
  (HAS_REPAIRED ? ` (+ repaired twins from ${DATA.repaired_root})` : "") +
  ` · built ${DATA.generated_at}`;
document.getElementById("footer").textContent =
  `Generated by nars_reasoning_dashboard.py from ${DATA.root}` +
  (HAS_REPAIRED ? ` and ${DATA.repaired_root}` : "") + `. ` +
  `Run files: ${RUNS.filter(r => r.source === "original").map(r => r.file).join(", ")}`;

bootChrome(
  "No run files found. Expected artifacts/nars_reasoning_output/<model>/<timestamp>_<language>_" +
  "<shots>_<context_cache>_<difficulty>.jsonl, or the same under <model>/folio/ for FOLIO runs.",
  RUNS.length > 0);
"""


# The at-a-glance card carries its own grain switch (per model / per model × context), a
# control that belongs with the chart it changes rather than in the page-wide filter row.
EXTRA_CSS = """
/* Results matrix: three header rows (model / language / outcome), a two-column row stub
   (difficulty block / predicate setting), language-tinted column groups and alternately
   shaded difficulty blocks. Header cells are centred over the group they span; the body
   keeps the numeric right-alignment the rest of the page's tables use. */
table.matrix { width: auto; font-size: 11.5px; }
table.matrix th, table.matrix td { padding: 4px 7px; }
/* The row stubs and the three header rows stay put while the 30-odd value columns scroll,
   so a cell far to the right can still be read against its model and its setting. */
table.matrix thead th { position: sticky; top: 0; z-index: 2; background: var(--surface-1); }
table.matrix thead tr:nth-child(2) th { top: 27px; }
table.matrix thead tr:nth-child(3) th { top: 52px; }
table.matrix th.block, table.matrix th.setting, table.matrix th.corner { position: sticky; background: var(--surface-1); z-index: 3; }
table.matrix th.corner, table.matrix th.block { left: 0; width: 104px; min-width: 104px; }
table.matrix th.setting { left: 118px; }  /* = block column width + its padding */
table.matrix thead th.corner { z-index: 4; }
table.matrix th.model, table.matrix th.lang { text-align: center; border-left: 1px solid var(--grid); }
table.matrix th.model { color: var(--text-primary); font-size: 12px; text-transform: none; letter-spacing: 0; }
table.matrix th.lang { text-transform: none; letter-spacing: 0; font-size: 11.5px; color: var(--text-secondary); }
table.matrix th.outcome { font-size: 10px; }
table.matrix th.corner { vertical-align: bottom; }
table.matrix th.block { color: var(--text-primary); text-transform: none; letter-spacing: 0; font-size: 12px; vertical-align: middle; }
table.matrix th.setting { text-transform: none; letter-spacing: 0; font-weight: 500; color: var(--text-secondary); }
table.matrix td { white-space: nowrap; }
table.matrix td .pct { color: var(--text-primary); font-weight: 550; }
table.matrix td .n { color: var(--text-muted); font-size: 11px; }
table.matrix tbody tr.alt td.heat { box-shadow: none; }  /* the fill is the value; no band over it */
.card .cardcontrols label.check { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--text-secondary); cursor: pointer; margin-right: 22px; }
.card .cardcontrols label.check input { accent-color: var(--series-1); width: 14px; height: 14px; margin: 0; }
table.matrix td.none { color: var(--text-muted); }
table.matrix tbody tr.alt th, table.matrix tbody tr.alt td { box-shadow: inset 0 0 0 999px color-mix(in srgb, var(--text-primary) 5%, transparent); }
table.matrix tbody tr:hover { background: transparent; }
table.matrix tbody tr:hover th, table.matrix tbody tr:hover td { box-shadow: inset 0 0 0 999px color-mix(in srgb, var(--text-primary) 9%, transparent); }
/* Every language group opens with a border so the model columns read as groups of groups. */
table.matrix td.first { border-left: 1px solid var(--grid); }
.card .cardcontrols { margin: -4px 0 12px; }
.card .cardcontrols .control { flex-direction: row; align-items: center; gap: 12px; }
.card .cardcontrols .control .label { margin: 0; }
"""


def render_html(payload: dict) -> str:
    """Wrap this dashboard's client code in the shared page shell."""
    return common.render_page(
        title="Translation & reasoning dashboard",
        heading="Translation &amp; reasoning benchmarks",
        # "sentences" hides itself when no selected run reports per-sentence results.
        cards=["matrix", "summary", "evaluation", "sentences", "heatmap", "errors", "rows"],
        payload=payload,
        app_js=APP_JS,
        extra_css=EXTRA_CSS,
    )


def serve(root: str, port: int, repaired_root: str | None = None) -> None:
    """Serve the dashboard, re-scanning ``root`` on every request so in-flight runs show up."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib naming
            if self.path not in ("/", "/index.html"):
                self.send_error(404)
                return
            body = render_html(build_payload(root, repaired_root)).encode("utf-8")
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
    parser.add_argument("--repaired-root", default=DEFAULT_REPAIRED_ROOT,
                        help="mirror tree written by repair_translations.py; the page's Repaired toggle "
                             "swaps to it (skipped, and the toggle hidden, when the directory is absent)")
    parser.add_argument("--out", default=None, help="output HTML path (default: <root>/dashboard.html)")
    parser.add_argument("--serve", action="store_true", help="serve instead of writing, re-scanning per request")
    parser.add_argument("--port", type=int, default=8000, help="port for --serve (default 8000)")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        raise SystemExit(f"No such directory: {root}")
    repaired_root = os.path.abspath(args.repaired_root) if args.repaired_root else None

    if args.serve:
        serve(root, args.port, repaired_root)
        return

    payload = build_payload(root, repaired_root)
    out_path = os.path.abspath(args.out or os.path.join(root, "dashboard.html"))
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(render_html(payload))

    originals = [r for r in payload["runs"] if r["source"] == "original"]
    repaired = [r for r in payload["runs"] if r["source"] == "repaired"]
    rows = sum(len(run["rows"]) for run in originals)
    print(f"Scanned {len(originals)} run file(s), {rows} row(s) from {payload['root']}")
    if payload["repaired_root"]:
        print(f"  + {len(repaired)} repaired twin(s) from {payload['repaired_root']} "
              f"({sum(1 for r in originals if not r['has_repaired'])} original(s) without one)")
    for benchmark, meta in BENCHMARKS.items():
        in_benchmark = [r for r in originals if r["benchmark"] == benchmark]
        if not in_benchmark:
            continue
        print(f"\n{meta['name']} — {len(in_benchmark)} run(s), "
              f"{sum(len(r['rows']) for r in in_benchmark)} row(s)")
        for run in in_benchmark:
            marker = "" if run["is_latest"] else "  (superseded)"
            if run["split_from_full_sample"]:
                marker += "  (split from full-sample file)"
            # FOLIO rows have no difficulty label, so its eval letter selected nothing and
            # is not printed as if it named a split.
            evaluated = (f"{DIFFICULTY_NAMES[run['eval_difficulty']]:<6} rows"
                         if meta["eval_difficulty"] else "all rows   ")
            # Nothing was prompted for a rule-based run, so the shots/cache/few-shot columns
            # would be reporting filename padding as if it were configuration.
            if run["prompted"]:
                config = (f"shots={run['shots']:<3} "
                          f"ctx={run['context_cache']} "
                          f"({CONTEXT_CACHE_NAMES[run['context_cache']]:<22}) "
                          f"{DIFFICULTY_NAMES[run['fewshot_difficulty']]:>6} examples")
            else:
                config = f"{'rule-based, no prompting':<49}"
            print(f"  {run['model']:<24} {run['language']:<11} {config} -> {evaluated}  "
                  f"{run['datetime']}  {len(run['rows'])} rows{marker}")
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()
