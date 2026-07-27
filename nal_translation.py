"""Rule-based NL-to-DriftScript translator.

Superseded by english_nal_bridge.py, which shells out to the paper authors'
own Prolog reference implementation (vendored at english-nal/) instead of
reimplementing their rules from scratch - see that module and CLAUDE.md for
why. This file is kept as a lighter-weight pure-Python alternative (spaCy +
NLTK only, no SWI-Prolog/Java) for environments where the Prolog toolchain
isn't available; nal_nlp_pipeline.py now uses english_nal_bridge.py.

Implements the translation rules from Juárez, Godoy-Calderon & Calvo (2023),
"Non-Axiomatic Logic Modeling of English Texts for Knowledge Discovery and
Commonsense Reasoning" (papers/NALExactTranslation.pdf).

The paper translates English into raw Narsese built from five NAL copulas
(inheritance, similarity, instance, property, instance-property), a
pre-defined four-term relation `(x, subject, object, recipient) -> verb` for
clause structure, and NAL set/intersection connectors. This module emits the
same judgments as DriftScript instead of raw Narsese, reusing DriftScript's
existing primitives:

    NAL (paper)              DriftScript (this module)
    S --> P                  (inherit S P)
    S <-> P                  (similar S P)
    {S} --> P   (instance)   (inherit (ext-set S) P)
    S --> [P]   (property)   (inherit S (int-set P))
    {S} --> [P] (inst-prop)  (inherit (ext-set S) (int-set P))
    (x,a,b,c) --> verb        (inherit (product A (product B C)) "verb")
    T1 ∩ T2                  (ext-inter T1 T2) / (int-inter T1 T2)

DriftScript's own `instance` builtin (`|->`) is NOT used for the paper's
Instance/Property/Instance-property copulas: in the underlying DriftNARS
engine `|->` is a distinct "continuous property" copula (for numeric/sensor
values), unrelated to the paper's set-theoretic Instance notion. The
ext-set/int-set-wrapped `inherit` forms above are the faithful equivalent.

Pipeline (mirrors the paper's Figure 1), using the exact tools the paper
specifies (Section 3.2) except for dependency parsing/PoS tagging, which uses
spaCy instead of the Stanford Parser (see the module-level note below on
tagset differences):
    1. Named entity recognition (Stanford NER, 3-class Person/Organization/
       Location model) -> entity judgments (`{Name} --> person` etc.)
    2. Dependency parsing + POS tagging (spaCy) -> term + text-rule judgments
    3. WordNet hypernym lookup -> "is-a" context judgments

MISSING_CASES lists any of the paper's 24 documented dependency cases still
not covered; the dispatch is structured so any remaining gap can be added the
same way as the existing rules.
"""
from __future__ import annotations

import itertools
import os
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

import spacy
from nltk.corpus import wordnet as wn
from nltk.tag import StanfordNERTagger

MISSING_CASES = (
    "adverbial clause modifier: reason (9f, empty output - no 'since' marker mapping); "
    "purpose/manner (9e/9h validate but mislabel the relation as where*/when* instead of "
    "purpose*/how* - the dedicated marker detection was never added); "
    "nominal modifier (11a-b, validates but silently drops the modifying word - 'Some of the "
    "toys' -> just {some}, 'Toys for children' -> just \"toy\"); "
    "clausal modifier of a noun (14a-b, validates but silently drops the relative/participial "
    "clause entirely - only the base copular/verb judgment is emitted)"
)

_NLP = None


def nlp():
    global _NLP
    if _NLP is None:
        # NER is excluded: entity recognition is handled by Stanford NER
        # instead (see `ner_tagger()` below), per the paper's Section 3.2.
        _NLP = spacy.load("en_core_web_md", exclude=["ner"])
    return _NLP


_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_STANFORD_NER_DIR = os.path.join(_SCRIPT_DIR, "NER", "stanford-ner-2020-11-17")
STANFORD_NER_JAR = os.path.join(_STANFORD_NER_DIR, "stanford-ner.jar")
# 3-class model: exactly Person/Organization/Location, per the paper's own
# tooling description ("...used for this process with only Person,
# Organization, and Location labels").
STANFORD_NER_MODEL = os.path.join(
    _STANFORD_NER_DIR, "classifiers", "english.all.3class.distsim.crf.ser.gz"
)

_NER_TAGGER = None


def ner_tagger() -> StanfordNERTagger:
    global _NER_TAGGER
    if _NER_TAGGER is None:
        _NER_TAGGER = StanfordNERTagger(STANFORD_NER_MODEL, STANFORD_NER_JAR, encoding="utf-8")
    return _NER_TAGGER


# Stanford NER label -> NAL type term. The paper restricts NER to exactly
# these three classes (Section 3.2).
ENTITY_TYPE_TERMS = {
    "PERSON": "person",
    "ORGANIZATION": "organization",
    "LOCATION": "location",
}

# Interrogative/relative pronouns are clause-internal placeholders, not
# specific referents, so they map to the same named-variable roles used
# elsewhere for unstated arguments (case 4d's "What she said") rather than
# to an ext-set-wrapped constant like a normal personal pronoun ("she"/"he").
# When a relative pronoun stands in for a known antecedent (case 14b's
# "whom"), the caller replaces this default via relation_for_verb's
# `overrides` instead of relying on this generic placeholder.
_WH_PRONOUN_VARS = {
    "who": "#Whoever",
    "whom": "#Whoever",
    "what": "#Whatever",
    "which": "#Whatever",
}


def _stanford_entity_spans(doc) -> Dict[int, Tuple[int, int, str]]:
    """Runs Stanford NER once over a spaCy doc's tokens (pre-tokenized, so
    token boundaries line up 1:1 with Stanford's output) and returns a map
    from every entity-token's index to its (span_start, span_end, label).
    Consecutive tokens sharing the same non-"O" label are merged into one
    span, matching Stanford NER's flat (non-IOB) tagging output."""
    tokens = [t.text for t in doc]
    if not tokens:
        return {}
    tagged = ner_tagger().tag(tokens)

    spans: Dict[int, Tuple[int, int, str]] = {}
    i = 0
    n = len(tagged)
    while i < n:
        label = tagged[i][1]
        if label == "O" or label not in ENTITY_TYPE_TERMS:
            i += 1
            continue
        start = i
        j = i + 1
        while j < n and tagged[j][1] == label:
            j += 1
        for k in range(start, j):
            spans[k] = (start, j, label)
        i = j
    return spans

# Verbs whose argument structure includes an object and/or a recipient even
# when neither is stated explicitly (used to decide whether a missing
# object/recipient slot is filled with the named existential #Whatever /
# #To-whomever, per the paper's own worked examples, or the bare anonymous
# #_N otherwise). Both slots get a named existential whenever the verb is in
# this set, regardless of whether the other slot happens to be filled - e.g.
# "That she lied" -> both #Whatever and #To-whomever despite neither being
# expressed, matching the paper's clausal-subject case (4b). The paper
# doesn't fully mechanize this distinction (it requires verb-subcategorization
# /VerbNet knowledge it admits it doesn't have automated - see Section 7.1);
# this hand-curated list is a documented simplification.
DITRANSITIVE_VERBS = {
    "teach", "give", "tell", "say", "show", "send", "offer", "hand",
    "promise", "sell", "write", "read", "grant", "pay", "bring", "lend",
    "buy", "ask", "email", "mail", "notify", "inform", "remind", "warn",
    "lie", "help",
}

# Among DITRANSITIVE_VERBS, a lone bare NP object (no preposition, no second
# NP) fills the *recipient* slot rather than the direct-object slot for
# these verbs ("tell the teacher" addresses the teacher; contrast "teach
# Logic", where the lone NP is the subject matter, not a recipient).
RECIPIENT_PREFERRING_VERBS = {"tell", "notify", "inform", "remind", "warn", "ask"}


def _hyphenate(words: Iterable[str]) -> str:
    return "-".join(w for w in words if w)


class VarCounter:
    """Generates fresh, uniquely-named dependent variables for a single
    statement so that unrelated missing arguments are never accidentally
    unified into the same NAL variable."""

    def __init__(self):
        self._n = itertools.count(1)

    def fresh(self, role: str) -> str:
        return f"#{role}{next(self._n)}"


@dataclass
class Context:
    """Accumulates the auxiliary judgments (entity + hypernym + property
    rules) produced while translating one sentence."""

    entity_statements: List[str] = field(default_factory=list)
    hypernym_statements: List[str] = field(default_factory=list)
    property_statements: List[str] = field(default_factory=list)
    # token.i -> (span_start, span_end, Stanford NER label), populated once
    # per sentence by translate_sentence() via _stanford_entity_spans().
    entities: Dict[int, Tuple[int, int, str]] = field(default_factory=dict)
    _seen: set = field(default_factory=set)

    def _emit_once(self, bucket: List[str], statement: str) -> None:
        if statement not in self._seen:
            self._seen.add(statement)
            bucket.append(statement)


def _believe(expr: str) -> str:
    return f"(believe {expr} :truth 1.0 0.9)"


def _wn_name(synset) -> str:
    return synset.lemmas()[0].name().replace("_", "-")


def _hypernym_chain(word: str, pos, max_hops: int) -> List[tuple]:
    synsets = wn.synsets(word, pos=pos)
    if not synsets:
        return []
    chain = []
    node = synsets[0]
    cur_name = word
    for _ in range(max_hops):
        hypernyms = node.hypernyms()
        if not hypernyms:
            break
        node = hypernyms[0]
        nxt_name = _wn_name(node)
        if nxt_name == cur_name:
            break
        chain.append((cur_name, nxt_name))
        cur_name = nxt_name
    return chain


def _add_noun_hypernyms(ctx: Context, kind_term: str) -> None:
    for a, b in _hypernym_chain(kind_term, wn.NOUN, max_hops=2):
        ctx._emit_once(ctx.hypernym_statements, _believe(f'(inherit "{a}" "{b}")'))


def _add_verb_hypernyms(ctx: Context, verb_lemma: str) -> None:
    for a, b in _hypernym_chain(verb_lemma, wn.VERB, max_hops=1):
        ctx._emit_once(ctx.hypernym_statements, _believe(f'(inherit "{a}" "{b}")'))


def _is_specific(token, ctx: Context) -> bool:
    """A noun phrase refers to a specific individual (-> ext-set instance)
    rather than a generic kind (-> bare term) if it is a pronoun, a
    recognized named entity, or has a determiner/possessive."""
    if token.pos_ == "PRON":
        return True
    if token.i in ctx.entities:
        return True
    for child in token.children:
        if child.dep_ in ("det", "poss"):
            return True
    return False


def _compound_prefix(token) -> List[str]:
    parts = []
    for child in sorted(token.children, key=lambda c: c.i):
        if child.dep_ == "compound":
            parts.append(child.text)
    return parts


def _amod_children(token):
    return [c for c in token.children if c.dep_ == "amod"]


def _nummod_child(token):
    for c in token.children:
        if c.dep_ == "nummod":
            return c
    return None


def np_term(token, ctx: Context) -> str:
    """Build the DriftScript term fragment for a noun-phrase head token,
    queuing any auxiliary property/hypernym judgments it implies."""
    if token is None:
        return None

    entity = ctx.entities.get(token.i)
    if entity is not None:
        start, end, label = entity
        words = [t.text for t in token.doc[start:end]]
        name = _hyphenate(words)
        type_term = ENTITY_TYPE_TERMS[label]
        ctx._emit_once(
            ctx.entity_statements,
            _believe(f'(inherit (ext-set "{name}") "{type_term}")'),
        )
        _add_noun_hypernyms(ctx, type_term)
        return f'(ext-set "{name}")'

    if token.pos_ == "PRON":
        wh_var = _WH_PRONOUN_VARS.get(token.lemma_.lower())
        if wh_var is not None:
            return wh_var
        return f'(ext-set "{token.lower_}")'

    nummod = _nummod_child(token)
    if nummod is not None:
        kind = token.lemma_.lower()
        _add_noun_hypernyms(ctx, kind)
        return f'(int-inter (int-set "{nummod.text}") "{kind}")'

    specific = _is_specific(token, ctx)
    if specific:
        det = next((c for c in token.children if c.dep_ in ("det", "poss")), None)
        pieces = ([det.lower_] if det is not None else []) + _compound_prefix(token) + [token.text]
        name = _hyphenate(pieces)
        term = f'(ext-set "{name}")'
        kind = token.lemma_.lower()
        if kind != name.lower():
            ctx._emit_once(ctx.hypernym_statements, _believe(f'(inherit {term} "{kind}")'))
            _add_noun_hypernyms(ctx, kind)
    else:
        kind = token.lemma_.lower()
        pieces = _compound_prefix(token) + [kind]
        name = _hyphenate(pieces)
        term = f'"{name}"'
        _add_noun_hypernyms(ctx, kind)

    for adj in _amod_children(token):
        ctx._emit_once(
            ctx.property_statements,
            _believe(f'(inherit {term} (int-set "{adj.lemma_.lower()}"))'),
        )

    return term


def _predicate_term(verb, ctx: Context) -> str:
    adverbs = [c for c in verb.children if c.dep_ == "advmod" and c.lemma_ not in ("as", "how")]
    verb_lemma = verb.lemma_.lower()
    _add_verb_hypernyms(ctx, verb_lemma)
    if not adverbs:
        return f'"{verb_lemma}"'
    adv_terms = " ".join(f'"{a.lemma_.lower()}"' for a in adverbs)
    return f'(int-inter "{verb_lemma}" (int-set {adv_terms}))'


def _find_subject(verb):
    """Returns (subject_token, is_passive). `subject_token.dep_ == "csubj"`
    signals a clausal subject (case 4a/c/d/e) that the caller must translate
    recursively via `_embed_clause` rather than `np_term`."""
    for c in verb.children:
        if c.dep_ == "nsubj":
            return c, False
    for c in verb.children:
        if c.dep_ == "csubj":
            return c, False
    for c in verb.children:
        if c.dep_ == "nsubjpass":
            for agent in verb.children:
                if agent.dep_ == "agent":
                    pobj = next((g for g in agent.children if g.dep_ == "pobj"), None)
                    if pobj is not None:
                        return pobj, True
            return None, True  # agentless passive
    for c in verb.children:
        if c.dep_ == "csubjpass":
            # The clausal subject is the logical *object* under
            # passivization (case 4b); the logical subject/agent, if any,
            # still comes from a `by ...` phrase.
            for agent in verb.children:
                if agent.dep_ == "agent":
                    pobj = next((g for g in agent.children if g.dep_ == "pobj"), None)
                    if pobj is not None:
                        return pobj, True
            return None, True
    return None, False


def _embed_clause(head, ctx: Context, subject_fallback: Optional[str] = None) -> str:
    """Translates a token heading an embedded clause (csubj/csubjpass/ccomp/
    xcomp) into a nested DriftScript term: a simple property statement if
    the head is an adjective (its own nsubj, if any, supplies the subject;
    otherwise `subject_fallback` does - a control structure, e.g. case 6b),
    otherwise a full four-term relation via `relation_for_verb`."""
    if head.pos_ == "ADJ":
        own_subject = next((c for c in head.children if c.dep_ in ("nsubj", "nsubjpass")), None)
        if own_subject is not None:
            subj_term = np_term(own_subject, ctx)
        else:
            subj_term = subject_fallback or "#Whoever"
        return f'(inherit {subj_term} (int-set "{head.lemma_.lower()}"))'
    return relation_for_verb(head, ctx, subject_fallback=subject_fallback)


def _find_object_and_recipient(verb, passive_obj):
    """Returns (object_token, recipient_token, prep_used_for_recipient)."""
    if passive_obj is not None:
        return passive_obj, None, None

    ccomp = next((c for c in verb.children if c.dep_ == "ccomp"), None)
    if ccomp is not None:
        # e.g. "He says that you like flowers" -> the object slot is the
        # embedded clause itself; a dative recipient can still co-occur.
        to_prep = next((c for c in verb.children if c.dep_ in ("dative", "prep") and c.lemma_ == "to"), None)
        to_pobj = next((g for g in to_prep.children if g.dep_ == "pobj"), None) if to_prep is not None else None
        return ccomp, to_pobj, to_prep

    xcomp = next((c for c in verb.children if c.dep_ == "xcomp"), None)
    if xcomp is not None:
        # e.g. "The boss said to start digging" -> spaCy tags this
        # catenative-verb chain as xcomp rather than ccomp; treated the same
        # way as a ccomp object clause (case 5c).
        to_prep = next((c for c in verb.children if c.dep_ in ("dative", "prep") and c.lemma_ == "to"), None)
        to_pobj = next((g for g in to_prep.children if g.dep_ == "pobj"), None) if to_prep is not None else None
        return xcomp, to_pobj, to_prep

    dobj = next((c for c in verb.children if c.dep_ in ("dobj", "attr")), None)
    npadvmod = next((c for c in verb.children if c.dep_ == "npadvmod" and c.pos_ in ("NOUN", "PROPN")), None)
    # spaCy tags a dative "to"-phrase as dep_="dative"; a plain locational/
    # other "to"-PP (rare as a verb argument) would show up as dep_="prep".
    to_prep = next((c for c in verb.children if c.dep_ in ("dative", "prep") and c.lemma_ == "to"), None)
    to_pobj = None
    if to_prep is not None:
        to_pobj = next((g for g in to_prep.children if g.dep_ == "pobj"), None)

    if dobj is not None and npadvmod is not None:
        # Double-object dative: "Ana teaches the students Logic"
        # (dobj=students is the recipient, npadvmod=Logic is the object).
        return npadvmod, dobj, None
    if dobj is not None and to_pobj is not None:
        # Dative alternation: "Ana teaches Logic to the students".
        return dobj, to_pobj, to_prep
    if dobj is not None and verb.lemma_.lower() in RECIPIENT_PREFERRING_VERBS:
        # Lone bare object addresses a recipient ("tell the teacher"),
        # rather than naming the direct-object content.
        return None, dobj, None
    return dobj, None, None


def _oblique_modifier(verb, exclude_preps):
    """Finds a locational/temporal `prep`+`pobj` child not already consumed
    by recipient/agent handling."""
    for c in verb.children:
        if c.dep_ == "prep" and c not in exclude_preps and c.lemma_ != "by":
            pobj = next((g for g in c.children if g.dep_ == "pobj"), None)
            if pobj is not None:
                return c, pobj
    return None, None


def relation_for_verb(
    verb,
    ctx: Context,
    subject_fallback: Optional[str] = None,
    object_fallback: Optional[str] = None,
    recipient_fallback: Optional[str] = None,
    overrides: Optional[Dict[int, str]] = None,
) -> str:
    """Builds the DriftScript four-term-relation judgment for a verb-headed
    clause: `(x, subject, object, recipient) -> verb` per Table 7.

    `*_fallback` supplies the term for a slot that has no token of its own
    (e.g. a control structure's understood subject, case 6b/8b, or a clausal
    modifier's antecedent noun, case 14a) - used only when that slot's
    natural token is absent; an ordinary named-existential/anonymous default
    still applies when no fallback is given either.

    `overrides` (token.i -> term string) replaces the term for a slot whose
    token *is* present but stands in for something else - e.g. a relative
    pronoun like "whom" that must resolve to its antecedent noun's term
    instead of being translated on its own (case 14b)."""
    varc = VarCounter()
    subject, is_passive = _find_subject(verb)

    if is_passive:
        # subject is already the logical (agent) subject if found; the
        # grammatical nsubjpass/csubjpass token is the logical object.
        obj_token = next((c for c in verb.children if c.dep_ in ("nsubjpass", "csubjpass")), None)
        recipient_token, recip_prep = None, None
    else:
        obj_token, recipient_token, recip_prep = _find_object_and_recipient(verb, None)

    if subject is None:
        subj_term = subject_fallback or varc.fresh("Whoever")
    elif overrides and subject.i in overrides:
        subj_term = overrides[subject.i]
    elif subject.dep_ == "csubj":
        subj_term = _embed_clause(subject, ctx)
    else:
        subj_term = np_term(subject, ctx)

    if obj_token is None:
        obj_term = object_fallback
    elif overrides and obj_token.i in overrides:
        obj_term = overrides[obj_token.i]
    elif obj_token.dep_ in ("csubjpass", "ccomp", "xcomp"):
        obj_term = _embed_clause(obj_token, ctx)
    else:
        obj_term = np_term(obj_token, ctx)

    if recipient_token is None:
        recip_term = recipient_fallback
    elif overrides and recipient_token.i in overrides:
        recip_term = overrides[recipient_token.i]
    else:
        recip_term = np_term(recipient_token, ctx)

    # A missing object/recipient slot gets a named existential
    # (#Whatever / #To-whomever) when the verb's argument structure implies
    # that role (a small curated DITRANSITIVE_VERBS set), e.g. "Ana teaches
    # Logic" implies an unstated #To-whomever recipient and "That she lied"
    # implies both an unstated #Whatever (content) and #To-whomever
    # (audience); "Clinton defeated Dole" has no recipient role at all
    # (bare #_).
    is_ditransitive = verb.lemma_.lower() in DITRANSITIVE_VERBS
    if obj_term is None:
        obj_term = varc.fresh("Whatever") if is_ditransitive else varc.fresh("_")
    if recip_term is None:
        recip_term = varc.fresh("To-whomever") if is_ditransitive else varc.fresh("_")

    predicate = _predicate_term(verb, ctx)
    relation = f'(inherit (product {subj_term} (product {obj_term} {recip_term})) {predicate})'

    if any(c.dep_ == "neg" for c in verb.children):
        relation = f"(not {relation})"

    exclude = {c for c in verb.children if c.dep_ == "agent"}
    if recip_prep is not None:
        exclude.add(recip_prep)
    prep, pobj = _oblique_modifier(verb, exclude)
    if prep is not None and obj_token is None and recipient_token is None:
        pobj_term = np_term(pobj, ctx)
        pobj_entity = ctx.entities.get(pobj.i)
        if (pobj_entity is not None and pobj_entity[2] == "LOCATION") or prep.lemma_ == "in":
            pre_term = "where*"
        elif prep.lemma_ == "on":
            pre_term = "when*"
        else:
            pre_term = "where*"
        relation = f'(inherit (product {relation} {pobj_term}) "{pre_term}")'

    return relation


_ADVCL_MARKER_RELATION = {
    "as": "when*",
    "when": "when*",
    "although": "but*",
    "though": "but*",
}


def _advcl_statement(root_verb, ctx: Context) -> Optional[str]:
    advcl = next((c for c in root_verb.children if c.dep_ == "advcl"), None)
    if advcl is None:
        return None
    marker = next((c for c in advcl.children if c.dep_ == "mark"), None)
    marker_text = marker.lemma_.lower() if marker is not None else None

    main_relation = relation_for_verb(root_verb, ctx)
    sub_relation = relation_for_verb(advcl, ctx)

    if marker_text == "if":
        return f"(imply {sub_relation} {main_relation})"
    pre_term = _ADVCL_MARKER_RELATION.get(marker_text)
    if pre_term is not None:
        return f'(inherit (product {main_relation} {sub_relation}) "{pre_term}")'
    return None


def _appositional_statement(root_verb, ctx: Context) -> Optional[str]:
    subject, _ = _find_subject(root_verb)
    if subject is None:
        return None
    appos = next((c for c in subject.children if c.dep_ == "appos"), None)
    if appos is None:
        return None

    base_relation = relation_for_verb(root_verb, ctx)
    subj_term = np_term(subject, ctx)
    appos_term = np_term(appos, ctx)
    return f"(and {base_relation} (inherit {subj_term} {appos_term}))"


def _comparative_surface_to_comparative(word: str) -> str:
    """Best-effort superlative -> comparative surface form (tallest ->
    taller). Irregular forms (best, most, worst, ...) are not handled."""
    if word.endswith("est") and len(word) > 4:
        return word[:-3] + "er"
    return word


def _expletive_statement(root_verb, ctx: Context) -> Optional[str]:
    """Handles existential "there" constructions (case 8a/8c). ("It" in
    extraposition, case 8b, is handled inside `_copular_statement` since it
    keeps the normal nsubj/acomp shape and only swaps in the ccomp clause as
    the subject term.)"""
    expl = next((c for c in root_verb.children if c.dep_ == "expl"), None)
    if expl is None:
        return None
    attr = next((c for c in root_verb.children if c.dep_ == "attr"), None)
    if attr is None:
        return None

    prep = next((c for c in attr.children if c.dep_ == "prep"), None)
    pobj = next((g for g in prep.children if g.dep_ == "pobj"), None) if prep is not None else None

    if prep is not None and pobj is not None:
        # Existential "there" with an oblique modifier (case 8a): "There is
        # a ghost in the room" -> (x, {a-ghost}, {the-room}) -> where*
        attr_term = np_term(attr, ctx)
        pobj_term = np_term(pobj, ctx)
        pobj_entity = ctx.entities.get(pobj.i)
        if (pobj_entity is not None and pobj_entity[2] == "LOCATION") or prep.lemma_ == "in":
            pre_term = "where*"
        elif prep.lemma_ == "on":
            pre_term = "when*"
        else:
            pre_term = "where*"
        return f'(inherit (product {attr_term} {pobj_term}) "{pre_term}")'

    # Existential "there" without an oblique modifier (case 8c): "There are
    # children" -> #Some -> child (a generic instance of the kind exists).
    kind = attr.lemma_.lower()
    _add_noun_hypernyms(ctx, kind)
    return f'(inherit #Some "{kind}")'


def _copular_statement(root_verb, ctx: Context) -> Optional[str]:
    subject, _ = _find_subject(root_verb)
    if subject is None:
        return None

    # "It" in extraposition constructions (case 8b): the dummy "it" subject
    # is discarded in favor of the sibling ccomp clause, e.g. "It is clear
    # that we should decline" -> the "decline" clause becomes the subject of
    # the [clear] property.
    extraposed_ccomp = None
    if subject.pos_ == "PRON" and subject.lemma_ == "it":
        extraposed_ccomp = next((c for c in root_verb.children if c.dep_ == "ccomp"), None)

    if extraposed_ccomp is not None:
        subj_term = _embed_clause(extraposed_ccomp, ctx)
    elif subject.dep_ == "csubj":
        # Clausal subject (case 4c/d/e, 1f): "Taking a nap is relaxing".
        subj_term = _embed_clause(subject, ctx)
    else:
        subj_term = np_term(subject, ctx)

    complement = next((c for c in root_verb.children if c.dep_ in ("acomp", "attr", "xcomp")), None)
    if complement is None:
        return None

    if complement.dep_ == "xcomp":
        # Copular sentence with clausal complement, outer (case 1f, 4e):
        # "The important thing is to keep calm" / "To hike in the mountains
        # is to experience nature" - no separate adjective, the infinitival
        # clause itself is the predicate.
        return f"(inherit {subj_term} {_embed_clause(complement, ctx)})"

    prep = next((c for c in complement.children if c.dep_ == "prep"), None)

    if prep is not None:
        pobj = next((g for g in prep.children if g.dep_ == "pobj"), None)
        if pobj is None:
            prep = None

    if prep is not None:
        pobj_term = np_term(pobj, ctx)
        if complement.tag_ == "JJS":
            comparative = _comparative_surface_to_comparative(complement.text.lower())
            var = "$Whatever"
            group_stmt = f"(inherit {var} {pobj_term})"
            return f'(and (inherit (product {subj_term} {var}) "{comparative}") {group_stmt})'
        if complement.tag_ == "JJR":
            relation_name = complement.text.lower()
            return f'(inherit (product {subj_term} {pobj_term}) "{relation_name}")'
        as_advmod = next((c for c in complement.children if c.dep_ == "advmod" and c.lemma_ == "as"), None)
        if as_advmod is not None and prep.lemma_ == "as":
            relation_name = f"as-{complement.lemma_.lower()}-as"
            return f'(inherit (product {subj_term} {pobj_term}) "{relation_name}")'
        relation_name = f"{complement.lemma_.lower()}-{prep.lemma_.lower()}"
        return f'(inherit (product {subj_term} {pobj_term}) "{relation_name}")'

    if complement.pos_ == "ADJ" or complement.dep_ == "acomp":
        # dep_ == "acomp" also catches deverbal/participial adjectives
        # spaCy tags pos_ == VERB (e.g. "relaxing" in "Taking a nap is
        # relaxing", case 4c) - the acomp dependency itself is the reliable
        # signal of adjectival use here, not the POS tag.
        #
        # Adjective complement with its own embedded clause (Table 7's
        # 2-arg "adjective" relation): a ccomp (own explicit subject, e.g.
        # "Ana is delighted that you could help", case 5b) nests as a full
        # relation, while an xcomp (control, no subject of its own, e.g.
        # "Susan is liable to be arrested", case 6b) collapses to the bare
        # verb term - matching Table 7's own citation of case 6b as the
        # worked example for this simpler form.
        comp_ccomp = next((c for c in complement.children if c.dep_ == "ccomp"), None)
        if comp_ccomp is not None:
            nested = _embed_clause(comp_ccomp, ctx)
            return f'(inherit (product {subj_term} {nested}) "{complement.lemma_.lower()}")'
        comp_xcomp = next((c for c in complement.children if c.dep_ == "xcomp"), None)
        if comp_xcomp is not None:
            verb_lemma = comp_xcomp.lemma_.lower()
            _add_verb_hypernyms(ctx, verb_lemma)
            relation_name = f"{complement.lemma_.lower()}-to"
            return f'(inherit (product {subj_term} "{verb_lemma}") "{relation_name}")'
        return f'(inherit {subj_term} (int-set "{complement.lemma_.lower()}"))'
    if complement.pos_ in ("NOUN", "PROPN"):
        comp_term = np_term(complement, ctx)
        return f"(inherit {subj_term} {comp_term})"
    return None


def translate_sentence(text: str) -> List[str]:
    """Translates one English sentence into a list of DriftScript
    `(believe ...)` statement strings (entity + hypernym + property
    judgments, followed by the main text-rule judgment)."""
    doc = nlp()(text)
    root = next((t for t in doc if t.dep_ == "ROOT"), None)
    if root is None:
        return []

    ctx = Context(entities=_stanford_entity_spans(doc))
    main_statement = None

    if root.lemma_ == "be" or root.pos_ == "AUX":
        main_statement = _expletive_statement(root, ctx) or _copular_statement(root, ctx)
    else:
        main_statement = (
            _advcl_statement(root, ctx)
            or _appositional_statement(root, ctx)
            or relation_for_verb(root, ctx)
        )

    statements = list(ctx.entity_statements) + list(ctx.hypernym_statements) + list(ctx.property_statements)
    if main_statement is not None:
        statements.append(_believe(main_statement))
    return statements
