"""Phase 3: fine-tune a LoRA adapter on microsoft/phi-2 with the same A/B/C letter target as
the released adapter, but with DriftScript translations of the context/claim added alongside
the natural-language text in the prompt, to test whether symbolic context helps direct
classification. Same LoRA config/masking approach as phase 2 (see train_driftscript_target.py).

Usage:
    python train_driftscript_input.py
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
        prompt = common.PROMPT_TEMPLATE_LETTER_DRIFTSCRIPT.format(
            context=row["context"],
            driftscript_knowledge=common.join_driftscript_knowledge(row["driftscript_knowledge"]),
            question=row["question_raw"],
            driftscript_question=row["driftscript_question"],
        )
        letter = common.ANSWER_TO_LETTER[row["answer"]]
        texts.append(prompt + " " + letter + eos_token)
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
    parser.add_argument("--output", default=os.path.join(common.ADAPTERS_DIR, "driftscript-input"))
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
        response_template=common.LETTER_RESPONSE_TEMPLATE,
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
