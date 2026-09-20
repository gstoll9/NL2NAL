"""Builds NARS_Reasoning_v02_{train,test}.pkl from the v01 pickles.

v02 adds three things on top of v01:

1. Repaired Narsese. v01's `narsese_knowledge`/`narsese_question` are the
   dataset's own LLM-generated Narsese, which was never validated against a real
   parser: 45% of statements have unbalanced `<`/`>`, and 2.5% write conjunction
   operands without their own brackets (`(A --> B && C --> D)`), which both
   DriftNARS and ONA silently parse as just the first conjunct. `correct_narsese`
   (narsese_repair.py) fixes all of those, and v02 stores the repaired form in
   `narsese_knowledge`/`narsese_question`. The raw v01 text stays available in the
   untouched `narsese` column.

2. DriftScript columns (`driftscript_knowledge`/`driftscript_question`), compiled
   from the repaired Narsese by narsese_to_driftscript.translate.

3. Re-derived gold labels. The paper (Gabriel & Wang, Section 6) kept a row only
   when executing its Narsese in ONA -- knowledge, 20 cycles, question, and the
   answer's frequency thresholded at >=0.50 True / <=0.05 False / else Uncertain
   -- reproduced the FOL-derived label. That check ran on the *unrepaired*
   Narsese, i.e. with the dropped conjuncts, so a row could pass it with a
   premise missing. Here the same protocol is re-run on the repaired Narsese and
   its verdict becomes `answer`; the v01 label is kept as `answer_v01`, with
   `answer_changed` marking the rows where the two differ, and the engine's raw
   frequency in `ona_freq`. `driftnars_label`/`driftnars_freq` record what
   DriftNARS makes of the same row's DriftScript, which bounds how well a
   DriftNARS-scored translation of that row can ever do -- it does not feed
   `answer`, since the paper's protocol is ONA's.

Run from benchmarks/ (paths are relative to it); needs both engines built:
`cd DriftNARS-main && make` and `cd OpenNARS-for-Applications && ./build.sh`.
"""
import os
import sys

import pandas as pd

from narsese_to_driftscript import translate, NarseseSyntaxError
from narsese_repair import correct_narsese

# reasoning_eval (the engine-invocation layer shared with the pipelines) lives at
# the project root.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from reasoning_eval import ona_eval, driftnars_eval


def translate_or_none(narsese: str, label: str, stats: dict) -> str | None:
    """Translates one (already repaired) Narsese statement. Returns None, and
    prints the failure, if it is still unparseable."""
    try:
        result = translate(narsese)
        stats["ok"] += 1
        return result
    except NarseseSyntaxError as e:
        stats["failed"] += 1
        print(f"Error translating {label} (uncorrectable): {narsese}")
        print(f"Exception: {e}")
        return None


if __name__ == "__main__":
    train = pd.read_pickle("./NARS-Reasoning/NARS_Reasoning_v01_train.pkl")
    test = pd.read_pickle("./NARS-Reasoning/NARS_Reasoning_v01_test.pkl")

    for split_name, df in [("train", train), ("test", test)]:
        stats = {"ok": 0, "failed": 0, "repaired": 0}
        knowledge_col, question_col = [], []
        ds_knowledge_col, ds_question_col = [], []
        ona_freqs, ona_labels, dn_freqs, dn_labels = [], [], [], []

        for _, row in df.iterrows():
            knowledge = [correct_narsese(s) for s in row.narsese_knowledge]
            question = correct_narsese(row.narsese_question)
            stats["repaired"] += sum(a != b for a, b in zip(knowledge, row.narsese_knowledge))
            stats["repaired"] += question != row.narsese_question
            knowledge_col.append(knowledge)
            question_col.append(question)

            ds_question_col.append(translate_or_none(question, "question", stats))
            ds_knowledge_col.append([translate_or_none(s, "statement", stats) for s in knowledge])

            freq, label = ona_eval(knowledge, [question])
            ona_freqs.append(freq)
            ona_labels.append(label)

            if ds_question_col[-1] is None or any(s is None for s in ds_knowledge_col[-1]):
                dn_freqs.append(None)
                dn_labels.append(None)
            else:
                freq, label = driftnars_eval(ds_knowledge_col[-1], [ds_question_col[-1]])
                dn_freqs.append(freq)
                dn_labels.append(label)

        df["narsese_knowledge"] = knowledge_col
        df["narsese_question"] = question_col
        df["driftscript_knowledge"] = ds_knowledge_col
        df["driftscript_question"] = ds_question_col
        df["answer_v01"] = df["answer"]
        df["answer"] = ona_labels
        df["answer_changed"] = df["answer"] != df["answer_v01"]
        df["ona_freq"] = ona_freqs
        df["driftnars_freq"] = dn_freqs
        df["driftnars_label"] = dn_labels

        total = stats["ok"] + stats["failed"]
        print(
            f"{split_name}: {stats['repaired']} statements repaired; "
            f"{stats['ok']} translated to DriftScript, {stats['failed']} uncorrectable, out of {total}; "
            f"answer changed on {int(df['answer_changed'].sum())}/{len(df)} rows "
            f"(v01 -> repaired ONA label): "
            + ", ".join(f"{a}->{b}: {n}" for (a, b), n in
                        df.loc[df.answer_changed].groupby(["answer_v01", "answer"]).size().items())
        )
        print(
            f"{split_name}: DriftNARS agrees with the new label on "
            f"{int((df['driftnars_label'] == df['answer']).sum())}/{len(df)} rows"
        )

    train.to_pickle("./NARS-Reasoning/NARS_Reasoning_v02_train.pkl")
    test.to_pickle("./NARS-Reasoning/NARS_Reasoning_v02_test.pkl")

    # v03_test is the fixed 90-row evaluation sample reasoning_pipeline.py reads:
    # 30 easy + 30 medium + 30 hard drawn from v02_test with a fixed seed (the
    # same `evalSetNARS` as NARS_Reasoning_v01.ipynb). Derived here too so the
    # labels it carries can never lag behind v02's.
    eval_set = pd.concat(
        [test[test.difficulty == d].sample(30, random_state=42) for d in ("easy", "medium", "hard")]
    ).reset_index(drop=True)
    eval_set.to_pickle("./NARS-Reasoning/NARS_Reasoning_v03_test.pkl")
    print(f"v03_test: {len(eval_set)} rows; answer changed on {int(eval_set.answer_changed.sum())}")
