"""Shared constants/helpers for the phi2 NARS-Reasoning experiments (see phi2/README.md).

Base model + LoRA config below mirror the released `MinaGabriel/phi2-2.7b-lora-nars-adapter`
model card exactly, except quantization: that adapter was trained 4-bit NF4 (bitsandbytes,
CUDA-only); this machine is Apple Silicon, so everywhere here loads/trains in fp16 on MPS
instead. See phi2/README.md for the full list of deviations from the original recipe.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import List, Optional

import pandas as pd
import torch
from peft import LoraConfig

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(_SCRIPT_DIR)
DATA_DIR = os.path.join(REPO_ROOT, "benchmarks", "NARS-Reasoning")
RESULTS_DIR = os.path.join(_SCRIPT_DIR, "results")
ADAPTERS_DIR = os.path.join(_SCRIPT_DIR, "adapters")

BASE_MODEL_ID = "microsoft/phi-2"
RELEASED_ADAPTER_ID = "MinaGabriel/phi2-2.7b-lora-nars-adapter"

# From the released adapter's HF model card.
LORA_CONFIG = LoraConfig(
    r=16,
    lora_alpha=32,
    lora_dropout=0.05,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
    task_type="CAUSAL_LM",
)

DTYPE = torch.float16  # used for eval (phases 1/3); safest dtype for MPS inference
TRAIN_DTYPE = torch.float16  # used for training (phases 2/3); faster than bf16 on this MPS backend (benchmarked)
DEVICE = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")

# Exact prompt template from the released adapter's model card. `{question}` is filled by
# whichever of the dataset's `question`/`question_raw` columns phase 1's pilot run selects.
PROMPT_TEMPLATE_LETTER = """Premises:
{context}

Claim:
{question}

Choose one option and output its LETTER only.
A) True
B) False
C) Uncertain

Answer:"""

# Phase 3: same shape, with DriftScript sections added alongside the NL ones.
PROMPT_TEMPLATE_LETTER_DRIFTSCRIPT = """Premises (natural language):
{context}

Premises (DriftScript):
{driftscript_knowledge}

Claim:
{question}

Claim (DriftScript):
{driftscript_question}

Choose one option and output its LETTER only.
A) True
B) False
C) Uncertain

Answer:"""

# Phase 2: NL context+claim -> DriftScript program (knowledge statements, then the question).
PROMPT_TEMPLATE_DRIFTSCRIPT_TARGET = """Premises:
{context}

Claim:
{question}

Translate the reasoning above into DriftScript: one statement per line, ending with the DriftScript query.

DriftScript:
"""

DRIFTSCRIPT_RESPONSE_TEMPLATE = "\nDriftScript:\n"

LETTER_RESPONSE_TEMPLATE = "\nAnswer:"  # response_template for DataCollatorForCompletionOnlyLM (phase 3 training)

LETTER_TO_ANSWER = {"A": "True", "B": "False", "C": "Uncertain"}
ANSWER_TO_LETTER = {v: k for k, v in LETTER_TO_ANSWER.items()}

_LETTER_RE = re.compile(r"\b([ABC])\b")


def load_split(name: str) -> pd.DataFrame:
    """Loads benchmarks/NARS-Reasoning/NARS_Reasoning_v02_{name}.pkl (name is 'train' or 'test')."""
    path = os.path.join(DATA_DIR, f"NARS_Reasoning_v02_{name}.pkl")
    return pd.read_pickle(path)


def drop_untranslated(df: pd.DataFrame) -> pd.DataFrame:
    """Drops rows where driftscript_knowledge contains any NaN (untranslated statement),
    since those rows have no clean DriftScript target/context to train or eval on. Returns
    the filtered frame; caller is responsible for reporting how many rows were dropped."""
    mask = df["driftscript_knowledge"].apply(lambda ks: not any(pd.isna(k) for k in ks))
    return df[mask].reset_index(drop=True)


def join_driftscript_knowledge(knowledge: List[str]) -> str:
    return "\n".join(knowledge)


def extract_letter(generated_text: str) -> Optional[str]:
    """Finds the first standalone A/B/C token in generated text."""
    match = _LETTER_RE.search(generated_text)
    return match.group(1) if match else None


def load_base_model(dtype: torch.dtype = DTYPE, device: str = DEVICE):
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL_ID)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    # SFT training truncates from the left: the completion (DriftScript/letter) sits at the end
    # of every training example, and right-truncation on long rows would silently erase it,
    # fully masking the label (DataCollatorForCompletionOnlyLM finds no response_template match)
    # and corrupting training with NaN loss/grad_norm. Left-truncation only trims older prompt
    # context on the rare over-length row, never the target itself.
    tokenizer.truncation_side = "left"

    model = AutoModelForCausalLM.from_pretrained(BASE_MODEL_ID, torch_dtype=dtype)
    model.to(device)
    return model, tokenizer


def load_base_and_released_adapter(dtype: torch.dtype = DTYPE, device: str = DEVICE):
    """Phase 1: base model + the released MinaGabriel adapter, as-is."""
    from peft import PeftModel

    model, tokenizer = load_base_model(dtype=dtype, device=device)
    model = PeftModel.from_pretrained(model, RELEASED_ADAPTER_ID)
    model.eval()
    return model, tokenizer


def load_base_and_trained_adapter(adapter_path: str, dtype: torch.dtype = DTYPE, device: str = DEVICE):
    """Phases 2/3 eval: base model + one of our own locally trained adapters."""
    from peft import PeftModel

    model, tokenizer = load_base_model(dtype=dtype, device=device)
    model = PeftModel.from_pretrained(model, adapter_path)
    model.eval()
    return model, tokenizer


@torch.no_grad()
def generate(model, tokenizer, prompt: str, max_new_tokens: int, device: str = DEVICE) -> str:
    """Deterministic (greedy) decoding, matching the adapter card's inference protocol.
    Returns only the newly generated text (prompt stripped)."""
    inputs = tokenizer(prompt, return_tensors="pt").to(device)
    output_ids = model.generate(
        **inputs,
        max_new_tokens=max_new_tokens,
        do_sample=False,
        pad_token_id=tokenizer.pad_token_id,
    )
    new_tokens = output_ids[0][inputs["input_ids"].shape[1]:]
    return tokenizer.decode(new_tokens, skip_special_tokens=True)


def summarize(results: List[dict]) -> dict:
    """Same shape as benchmarks/ona_reasoning_eval.summarize() (overall + per-difficulty
    accuracy), reimplemented locally so phi2/ doesn't import across directories."""
    total = len(results)
    correct = sum(r["correct"] for r in results)
    by_difficulty = {}
    for difficulty in sorted({r["difficulty"] for r in results}):
        rows = [r for r in results if r["difficulty"] == difficulty]
        by_difficulty[difficulty] = {"total": len(rows), "correct": sum(r["correct"] for r in rows)}

    summary = {
        "rows": total,
        "correct": correct,
        "accuracy": correct / total if total else 0.0,
        "by_difficulty": by_difficulty,
    }
    print(f"Rows evaluated: {summary['rows']}")
    print(f"Correct: {summary['correct']}/{summary['rows']} ({summary['accuracy']:.1%})")
    for difficulty, stats in by_difficulty.items():
        acc = stats["correct"] / stats["total"] if stats["total"] else 0.0
        print(f"  {difficulty}: {stats['correct']}/{stats['total']} ({acc:.1%})")
    return summary


def save_results(prefix: str, summary: dict, results: List[dict]) -> str:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(RESULTS_DIR, f"{prefix}_{timestamp}.json")
    with open(path, "w") as f:
        json.dump({"summary": summary, "results": results}, f, indent=2)
    print(f"Wrote {path}")
    return path
