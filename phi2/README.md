# phi2 NARS-Reasoning: baseline eval + DriftScript-based training variants

Three experiments around `MinaGabriel/phi2-2.7b-lora-nars-adapter`, a LoRA adapter on
`microsoft/phi-2` released alongside the NARS-Reasoning-v0.1 benchmark
([papers/NARS-Reasoning-v01.pdf](../papers/NARS-Reasoning-v01.pdf), Gabriel & Wang). That
adapter is a **direct A/B/C classifier**: prompt = natural-language context + claim, target =
a single letter (True/False/Uncertain) — no Narsese or DriftScript involved. The paper frames
a symbolic-generation model (LLM emits executable Narsese/FOL, then a NARS engine runs it) as
future "stage 2" work, not something the released adapter does.

See [results.html](results.html) for a visual dashboard of the final numbers (open it directly
in a browser — scoreboard, accuracy-by-difficulty chart, confusion matrices, and real DriftScript
generation transcripts).

- **Phase 1** (`eval_baseline.py`): run the released adapter exactly as trained, pure NL input.
- **Phase 2** (`train_driftscript_target.py` / `eval_driftscript_target.py`): same base
  model/LoRA recipe, but train the model to generate DriftScript instead of a letter — the
  paper's "stage 2" idea, done with DriftScript instead of raw Narsese/FOL. Generated output is
  compiled and run through DriftNARS to get the final answer.
- **Phase 3** (`train_driftscript_input.py` / `eval_driftscript_input.py`): same LoRA recipe
  again, but keeps the letter-classification target and instead augments the *input* prompt
  with the DriftScript translation of the context/claim, to test whether symbolic context
  helps direct classification.

All three reuse `benchmarks/NARS-Reasoning/NARS_Reasoning_v02_{train,test}.pkl` (800/200 rows),
which already carries `driftscript_knowledge`/`driftscript_question` columns (NL translated to
DriftScript via `narsese_to_driftscript.py`, with `narsese_repair.py` fixing malformed
statements — see [benchmarks in CLAUDE.md](../CLAUDE.md)).

## Setup

```bash
pip install -r requirements.txt
```

DriftScript compilation/execution (phase 2 eval) shells out to `DriftNARS-main/bin/{driftscript,driftnars}`
— build once per the root [CLAUDE.md](../CLAUDE.md) if not already built:

```bash
cd ../DriftNARS-main && make driftscript
```

## Known deviations from the original recipe

The released adapter's model card specifies: `microsoft/phi-2` base, LoRA
`r=16, alpha=32, dropout=0.05, target_modules=[q_proj,k_proj,v_proj,o_proj]`, 4-bit NF4
quantization + bf16 compute, prompt-masked answer-only supervision, deterministic (greedy)
decoding. The paper itself gives no learning rate, batch size, epoch count, or scheduler.

- **No 4-bit quantization.** This machine is Apple Silicon; bitsandbytes 4-bit (QLoRA-style)
  requires CUDA. All phases load/train in fp16 on MPS instead of 4-bit NF4 — training initially
  used bf16 (closer to the original recipe's compute dtype), but benchmarking showed fp16 is
  faster on this MPS backend, so `common.TRAIN_DTYPE` was switched to fp16 for phases 2/3 too.
  This is a real deviation from the released adapter's training recipe, not just an
  inference-time detail — phases 2/3's *new* adapters are trained without 4-bit quantization.
- **Training hyperparameters are assumptions, not sourced from the paper.** `train_driftscript_target.py`/
  `train_driftscript_input.py` default to `lr=2e-4, epochs=3, batch_size=4 (grad_accum=4),
  cosine schedule, warmup_ratio=0.03` — standard PEFT/QLoRA-style defaults, since neither the
  paper nor the model card specify these. Override via CLI flags if results suggest otherwise.
- **Tested `batch_size=16, grad_accum=1` (fewer, larger steps) hoping to better use this
  machine's 64GB unified memory and speed up training — it was slower, not faster** (83min vs
  63min for the same 800-row/3-epoch run, ~58s/step vs ~20s/step). Apple Silicon's unified-memory
  GPU appears to be bandwidth- rather than compute-bound for this workload, so it doesn't
  benefit from bigger batches the way a CUDA GPU would; reverted to `batch_size=4, grad_accum=4`.
- **The first Phase 2 training run omitted an EOS token after the target text**, so that adapter
  never learned to stop generating and always ran to `max_new_tokens` regardless of the value —
  raising the eval token budget just delayed the same problem rather than fixing it. Fixed in
  `build_dataset()` in both training scripts (target text now ends with `tokenizer.eos_token`);
  Phase 2 was retrained with this fix.
- **The first Phase 3 training run silently corrupted the adapter** (loss/`grad_norm` were
  exactly `0.0`/`NaN` from step 1 onward): Phase 3's prompt is roughly 2x longer than Phase 1/2's
  (it embeds both the NL and DriftScript versions of the context), so 428/800 rows exceeded
  `max_seq_length=768`. With the default right-side truncation, long rows lost their trailing
  `Answer: X` entirely — `DataCollatorForCompletionOnlyLM` found no response template to unmask,
  contributing a fully-masked (NaN) loss to that micro-batch, which poisoned the accumulated
  gradient (and then the LoRA weights) for the rest of training. **Fixed by setting
  `tokenizer.truncation_side = "left"`** in `common.load_base_model()` — truncation now trims
  older prompt context instead of ever touching the trailing completion. Phase 2's response
  template sits near the *start* of its target, not the end, so it wasn't hit by this bug (only
  a milder version: right-truncation on its longest rows just cut the target short mid-statement,
  contributing to its "Unclosed '('" eval errors documented above) — Phase 2 was not retrained
  again for this fix, since it isn't broken the same way, but a further retrain could reduce
  those truncation-related errors if better results are wanted.
- **Prompt template's `{question}` slot**: resolved empirically. A 20-row pilot
  (`eval_baseline.py --pilot`) showed identical accuracy (90%) and label distribution whether
  filling it with the dataset's `question` column (full interrogative, with boilerplate) or
  `question_raw` (bare declarative claim) — so this is not actually ambiguous in practice.
  All scripts default to `question_raw`, matching the paper's own wording ("context and claim").
- **Environment fixes required**: the shared Python environment's original `peft==0.14.0` and
  `transformers==5.0.0rc3` were incompatible with each other and with `huggingface_hub`. Fixed
  by upgrading `peft` to `0.20.0` and pinning `transformers` to the latest stable 4.x
  (`4.57.6`) — `peft` doesn't yet support `transformers` 5.x.

## Running

```bash
# Phase 1
python eval_baseline.py --pilot                          # only needed once, to sanity-check the prompt
python eval_baseline.py --field question_raw --limit 200  # full test set

# Phase 2
python train_driftscript_target.py                                    # trains adapters/driftscript-target
python eval_driftscript_target.py --adapter adapters/driftscript-target --limit 200

# Phase 3
python train_driftscript_input.py                                     # trains adapters/driftscript-input
python eval_driftscript_input.py --adapter adapters/driftscript-input --limit 200
```

Results land in `results/*.json` (gitignored, `{summary, results}` shape matching
`artifacts/nal_nlp_output/*.json`'s convention). Trained adapters land in `adapters/`
(gitignored — LoRA weights only, not merged into the base model).

## Results

_Filled in as each phase completes a full run — see `results/` for the underlying JSON._

| Phase | Accuracy (200-row test) | Notes |
|---|---|---|
| 1 — baseline (released adapter, NL only) | 175/200 (87.5%) — easy 91.0%, medium 86.0%, hard 82.0% | `results/baseline_eval_20260806T063856Z.json`; label distribution `{False: 43, True: 80, Uncertain: 77}` |
| 2 — DriftScript target (ours) | 144/200 (72.0%) — easy 78.0%, medium 68.0%, hard 64.0% | `results/driftscript_target_eval_20260806T134743Z.json`; after EOS fix (was 60.5% before, on the buggy no-EOS adapter). 102/200 rows still fail to compile/parse (41 truncation, 61 malformed DriftScript), scored Uncertain |
| 3 — DriftScript-augmented input (ours) | 174/200 (87.0%) — easy 91.0%, medium 82.0%, hard 84.0% | `results/driftscript_input_eval_20260806T160241Z.json`; statistically indistinguishable from Phase 1's 87.5% (1 row apart) — adding DriftScript context alongside the NL prompt neither helped nor hurt direct classification accuracy on this benchmark |

### Takeaways

- The released adapter's pure-NL direct classification (87.5%) is hard to beat with this amount
  of data/training: neither DriftScript variant surpassed it. Phase 3 (DriftScript-augmented
  input, still classifying) matched it almost exactly; Phase 2 (DriftScript as the generation
  target) trails at 72.0%, which is expected — generating a full multi-line symbolic program and
  running it through an external compiler+reasoner is a much harder task than picking one of
  three letters, and 102/200 Phase 2 rows still fail to compile/parse cleanly.
- Phase 2's ceiling is likely still rising: it was only trained for 3 epochs on 800 rows with a
  `max_seq_length=768` cap that still truncates ~38% of targets (median target length is 529
  tokens, but the tail reaches 2773). More epochs, a higher `max_seq_length`, or filtering out
  the longest training rows instead of truncating them are the most promising next steps if this
  is picked back up.
