"""Shared evaluation harness for running english-nal-derived translation
backends over the NARS-Reasoning-v0.1 benchmark (HuggingFace dataset
MinaGabriel/NARS-Reasoning-v0.1).

Each row's `context` (one or more premise sentences) and `question` (an
embedded yes/no/uncertain question) are split into individual sentences with
NLTK, since both `english_nal_bridge` and `nl2narsese/bridge.py` translate
one sentence at a time (their underlying Prolog assumes a single parsed
sentence per run).

This measures **translation coverage** (does the backend produce valid
DriftScript/Narsese for these sentences at all), not semantic accuracy
against the dataset's own hand-written `narsese` reference column -
comparing produced Narsese to the reference for logical equivalence would
need a NAL-aware comparison, not a string diff, and is out of scope here.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Callable, List, Optional, Tuple

import pandas as pd
from nltk import sent_tokenize

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(_SCRIPT_DIR)

# Every row's `question` starts with this exact framing boilerplate (verified
# across all 200 test rows) before the actual statement being asked about,
# e.g. "Based on the above information, is the following statement true,
# false, or uncertain? Brecken has never experienced heartbreak." It isn't a
# real assertion, so translation always fails on it - stripped out here so
# only the actual queried statement is evaluated.
_QUESTION_PREAMBLE = re.compile(
    r"^Based on the above information, is the following statement true, false, or uncertain\?\s*"
)

# sentence -> (driftscript_statements, narsese_lines); raises on failure
TranslateFn = Callable[[str], Tuple[List[str], List[str]]]


def load_test_split() -> pd.DataFrame:
    """Downloads (or reuses pandas/fsspec's HF cache for) the
    NARS-Reasoning-v0.1 test split (200 rows) from HuggingFace."""
    return pd.read_parquet(
        "hf://datasets/MinaGabriel/NARS-Reasoning-v0.1/data/test-00000-of-00001.parquet"
    )


def make_nl2narsese_translate_fn() -> TranslateFn:
    """Backend adapter for nl2narsese/bridge.py. Calls translate_sentence()
    once for the DriftScript statements, then compiles those same statements
    to Narsese directly - avoiding a second (expensive: Prolog + Java
    subprocess) translation pass, unlike calling both translate_sentence()
    and translate_sentence_to_narsese() would."""
    nl2narsese_dir = os.path.join(REPO_ROOT, "nl2narsese")
    if nl2narsese_dir not in sys.path:
        sys.path.insert(0, nl2narsese_dir)
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)

    import bridge  # nl2narsese/bridge.py
    from wiki_driftscript_pipeline import validate_driftscript

    def translate_fn(sentence: str) -> Tuple[List[str], List[str]]:
        statements = bridge.translate_sentence(sentence)
        if not statements:
            return statements, []
        valid, output = validate_driftscript(statements)
        if not valid:
            raise bridge.TranslationError(f"DriftScript -> Narsese compilation failed: {output}")
        narsese = [line for line in output.strip().splitlines() if line]
        return statements, narsese

    return translate_fn


def make_english_nal_translate_fn() -> TranslateFn:
    """Backend adapter for the original, vendored english_nal_bridge.py."""
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)

    from wiki_driftscript_pipeline import validate_driftscript
    from english_nal_bridge import translate_sentence, TranslationError

    def translate_fn(sentence: str) -> Tuple[List[str], List[str]]:
        statements = translate_sentence(sentence)
        if not statements:
            return statements, []
        valid, output = validate_driftscript(statements)
        if not valid:
            raise TranslationError(f"DriftScript -> Narsese compilation failed: {output}")
        narsese = [line for line in output.strip().splitlines() if line]
        return statements, narsese

    return translate_fn


def evaluate(df: pd.DataFrame, translate_fn: TranslateFn, start: int = 0, limit: Optional[int] = None,
             verbose: bool = True) -> List[dict]:
    """Runs translate_fn over the dataset's natural-language context+question,
    sentence by sentence, recording DriftScript/Narsese output (or the
    failure) alongside the dataset's own ground-truth `narsese` column.

    `start`/`limit` select a row slice (`df.iloc[start:start+limit]`, or
    `df.iloc[start:]` if `limit` is None) so a run can be resumed/continued
    without repeating already-evaluated rows.

    Returns a list of per-row result dicts:
        {id, difficulty, reference_narsese, sentences, num_sentences, num_passed}
    where `sentences` is a list of
        {sentence, driftscript, narsese, passed, error?}
    """
    rows = df.iloc[start:] if limit is None else df.iloc[start:start + limit]
    results = []
    for _, row in rows.iterrows():
        question = _QUESTION_PREAMBLE.sub("", row["question"])
        sentences = sent_tokenize(row["context"]) + sent_tokenize(question)
        sentence_results = []
        for sentence in sentences:
            try:
                driftscript, narsese = translate_fn(sentence)
                sentence_results.append({
                    "sentence": sentence,
                    "driftscript": driftscript,
                    "narsese": narsese,
                    "passed": bool(driftscript),
                })
            except Exception as e:
                sentence_results.append({
                    "sentence": sentence,
                    "driftscript": None,
                    "narsese": None,
                    "passed": False,
                    "error": str(e),
                })

            if verbose:
                r = sentence_results[-1]
                print(f"  [{'OK' if r['passed'] else 'FAIL'}] {sentence}", flush=True)
                if r["passed"]:
                    for line in r["driftscript"]:
                        print(f"        DS:  {line}", flush=True)
                    for line in r["narsese"]:
                        print(f"        NAL: {line}", flush=True)
                elif "error" in r:
                    print(f"        {r['error']}", flush=True)

        num_passed = sum(r["passed"] for r in sentence_results)
        results.append({
            "id": row["id"],
            "difficulty": row["difficulty"],
            "reference_narsese": row["narsese"],
            "sentences": sentence_results,
            "num_sentences": len(sentences),
            "num_passed": num_passed,
        })
        if verbose:
            print(f"=== {row['id']} ({row['difficulty']}): {num_passed}/{len(sentences)} sentences translated ===\n",
                  flush=True)

    return results


def summarize(results: List[dict]) -> dict:
    total_sentences = sum(r["num_sentences"] for r in results)
    total_passed = sum(r["num_passed"] for r in results)
    fully_translated_rows = sum(1 for r in results if r["num_passed"] == r["num_sentences"])
    summary = {
        "rows": len(results),
        "rows_fully_translated": fully_translated_rows,
        "sentences_total": total_sentences,
        "sentences_passed": total_passed,
    }
    print(f"Rows evaluated: {summary['rows']}")
    print(f"Rows fully translated (every sentence passed): {summary['rows_fully_translated']}/{summary['rows']}")
    print(f"Sentences translated: {summary['sentences_passed']}/{summary['sentences_total']}")
    return summary
