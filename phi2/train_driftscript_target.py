"""Phase 2: fine-tune a LoRA adapter on microsoft/phi-2 to generate DriftScript (instead of
the released adapter's A/B/C letter), i.e. the paper's "stage 2: symbolic generation" idea,
using DriftScript instead of raw Narsese/FOL. Same LoRA config as the released adapter
(r=16, alpha=32, dropout=0.05, target q/k/v/o_proj), prompt-masked answer-only supervision
via trl's DataCollatorForCompletionOnlyLM. Trains in bf16 on MPS (no 4-bit quant - see
phi2/README.md for why).

The paper/model card specify no LR/epochs/batch size/scheduler; the defaults below are
standard PEFT/QLoRA-style values, not sourced from the paper.

Usage:
    python train_driftscript_target.py
    python train_driftscript_target.py --epochs 3 --lr 2e-4 --batch-size 4 --grad-accum 4
"""
from __future__ import annotations

import argparse
import os

import common
from datasets import Dataset
from trl import DataCollatorForCompletionOnlyLM, SFTConfig, SFTTrainer


def build_dataset(df, eos_token: str) -> Dataset:
    texts = []
    for _, row in df.iterrows():
        prompt = common.PROMPT_TEMPLATE_DRIFTSCRIPT_TARGET.format(context=row["context"], question=row["question_raw"])
        target = common.join_driftscript_knowledge(row["driftscript_knowledge"]) + "\n" + row["driftscript_question"]
        texts.append(prompt + target + eos_token)
    return Dataset.from_dict({"text": texts})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=float, default=3.0)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--max-seq-length", type=int, default=768)
    parser.add_argument("--limit", type=int, default=None, help="Use only the first N train rows (for smoke tests)")
    parser.add_argument("--dataloader-workers", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--output", default=os.path.join(common.ADAPTERS_DIR, "driftscript-target"))
    args = parser.parse_args()

    df = common.load_split("train")
    if args.limit:
        df = df.iloc[:args.limit]
    df_clean = common.drop_untranslated(df)
    print(f"Train rows: {len(df)} total, {len(df) - len(df_clean)} dropped (untranslated DriftScript), "
          f"{len(df_clean)} used")

    print(f"Loading {common.BASE_MODEL_ID} in {common.TRAIN_DTYPE} on {common.DEVICE}...")
    model, tokenizer = common.load_base_model(dtype=common.TRAIN_DTYPE)

    dataset = build_dataset(df_clean, tokenizer.eos_token)

    collator = DataCollatorForCompletionOnlyLM(
        response_template=common.DRIFTSCRIPT_RESPONSE_TEMPLATE,
        tokenizer=tokenizer,
        mlm=False,
    )

    sft_config = SFTConfig(
        output_dir=args.output,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.03,
        logging_steps=10,
        save_strategy="no",
        report_to="none",
        dataset_text_field="text",
        max_seq_length=args.max_seq_length,
        packing=False,
        group_by_length=True,  # buckets similar-length sequences together to minimize padding waste
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        dataloader_num_workers=args.dataloader_workers,
    )

    trainer = SFTTrainer(
        model=model,
        args=sft_config,
        train_dataset=dataset,
        data_collator=collator,
        peft_config=common.LORA_CONFIG,
        processing_class=tokenizer,
    )

    trainer.train()

    os.makedirs(args.output, exist_ok=True)
    trainer.save_model(args.output)
    print(f"Saved adapter to {args.output}")


if __name__ == "__main__":
    main()
