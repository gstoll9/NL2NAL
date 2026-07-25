"""Rule-based NL-to-DriftScript translator.

Implements a subset of the translation rules from Juárez, Godoy-Calderon &
Calvo (2023), "Non-Axiomatic Logic Modeling of English Texts for Knowledge
Discovery and Commonsense Reasoning" (finetuneData/NAL_NLP_Translation.pdf).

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

Pipeline (mirrors the paper's Figure 1):
    1. Named entity recognition -> entity judgments (`{Name} --> person` etc.)
    2. Dependency parsing + POS tagging (spaCy) -> term + text-rule judgments
    3. WordNet hypernym lookup -> "is-a" context judgments

Only a subset of the paper's 24 documented dependency cases is implemented
(see MISSING_CASES below); the dispatch is structured so the rest can be
added the same way.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Iterable, List, Optional

import spacy
from nltk.corpus import wordnet as wn

MISSING_CASES = (
    "clausal subject (4a-e), clausal complement (5a-c), open clausal complement (6a-b), "
    "adverbial clause modifier: purpose/reason/comparison/manner (9e-h), expletive (8a-c), "
    "nominal modifier (11a-b), clausal modifier of a noun (14a-b)"
)

_NLP = None


def nlp():
    global _NLP
    if _NLP is None:
        _NLP = spacy.load("en_core_web_md")
    return _NLP


# Entity rules: spaCy NER label -> NAL type term (paper restricts NER to
# Person/Organization/Location; NORP is included as a practical extension).
ENTITY_TYPE_TERMS = {
    "PERSON": "person",
    "ORG": "organization",
    "GPE": "location",
    "LOC": "location",
    "FAC": "location",
    "NORP": "group",
}

LOCATION_ENT_TYPES = {"GPE", "LOC", "FAC"}
TIME_ENT_TYPES = {"DATE", "TIME"}

# Verbs whose argument structure includes a recipient even when not stated
# explicitly (used to decide whether a missing recipient slot is filled with
# the named existential #To-whomever, per the paper's own worked examples,
# or the bare anonymous #_N otherwise). The paper doesn't fully mechanize
# this distinction (it requires verb-subcategorization/VerbNet knowledge it
# admits it doesn't have automated - see Section 7.1); this hand-curated list
# is a documented simplification.
DITRANSITIVE_VERBS = {
    "teach", "give", "tell", "say", "show", "send", "offer", "hand",
    "promise", "sell", "write", "read", "grant", "pay", "bring", "lend",
    "buy", "ask", "email", "mail", "notify", "inform", "remind", "warn",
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


def _is_specific(token) -> bool:
    """A noun phrase refers to a specific individual (-> ext-set instance)
    rather than a generic kind (-> bare term) if it is a pronoun, a
    recognized named entity, or has a determiner/possessive."""
    if token.pos_ == "PRON":
        return True
    if token.ent_type_ in ENTITY_TYPE_TERMS:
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

    if token.ent_type_ in ENTITY_TYPE_TERMS:
        ent_span = next((e for e in token.doc.ents if e.start <= token.i < e.end), None)
        words = [t.text for t in ent_span] if ent_span else [token.text]
        name = _hyphenate(words)
        type_term = ENTITY_TYPE_TERMS[token.ent_type_]
        ctx._emit_once(
            ctx.entity_statements,
            _believe(f'(inherit (ext-set "{name}") "{type_term}")'),
        )
        _add_noun_hypernyms(ctx, type_term)
        return f'(ext-set "{name}")'

    if token.pos_ == "PRON":
        return f'(ext-set "{token.lower_}")'

    nummod = _nummod_child(token)
    if nummod is not None:
        kind = token.lemma_.lower()
        _add_noun_hypernyms(ctx, kind)
        return f'(int-inter (int-set "{nummod.text}") "{kind}")'

    specific = _is_specific(token)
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
    for c in verb.children:
        if c.dep_ == "nsubj":
            return c, False
    for c in verb.children:
        if c.dep_ == "nsubjpass":
            for agent in verb.children:
                if agent.dep_ == "agent":
                    pobj = next((g for g in agent.children if g.dep_ == "pobj"), None)
                    if pobj is not None:
                        return pobj, True
            return None, True  # agentless passive
    return None, False


def _find_object_and_recipient(verb, passive_obj):
    """Returns (object_token, recipient_token, prep_used_for_recipient)."""
    if passive_obj is not None:
        return passive_obj, None, None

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


def relation_for_verb(verb, ctx: Context) -> str:
    """Builds the DriftScript four-term-relation judgment for a verb-headed
    clause: `(x, subject, object, recipient) -> verb` per Table 7."""
    varc = VarCounter()
    subject, is_passive = _find_subject(verb)

    if is_passive:
        # subject is already the logical (agent) subject if found; the
        # grammatical nsubjpass token is the logical object.
        nsubjpass = next((c for c in verb.children if c.dep_ == "nsubjpass"), None)
        obj_token = nsubjpass
        recipient_token, recip_prep = None, None
    else:
        obj_token, recipient_token, recip_prep = _find_object_and_recipient(verb, None)

    subj_term = np_term(subject, ctx) if subject is not None else varc.fresh("Whoever")
    obj_term = np_term(obj_token, ctx) if obj_token is not None else None
    recip_term = np_term(recipient_token, ctx) if recipient_token is not None else None

    # A missing object/recipient slot only gets a named existential
    # (#Whatever / #To-whomever) when the verb's argument structure implies
    # that role AND its counterpart slot is actually filled - e.g. "Ana
    # teaches Logic" implies an unstated #To-whomever recipient, but
    # "Clinton defeated Dole" has no recipient role at all (bare #_). The
    # "filled" check must look at the original tokens, not the (possibly
    # already-defaulted) term strings.
    is_ditransitive = verb.lemma_.lower() in DITRANSITIVE_VERBS
    obj_was_present = obj_token is not None
    recip_was_present = recipient_token is not None
    if obj_term is None:
        obj_term = varc.fresh("Whatever") if (is_ditransitive and recip_was_present) else varc.fresh("_")
    if recip_term is None:
        recip_term = varc.fresh("To-whomever") if (is_ditransitive and obj_was_present) else varc.fresh("_")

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
        if pobj.ent_type_ in TIME_ENT_TYPES:
            pre_term = "when*"
        elif pobj.ent_type_ in LOCATION_ENT_TYPES or prep.lemma_ == "in":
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


def _copular_statement(root_verb, ctx: Context) -> Optional[str]:
    subject, _ = _find_subject(root_verb)
    if subject is None:
        return None
    complement = next((c for c in root_verb.children if c.dep_ in ("acomp", "attr")), None)
    if complement is None:
        return None

    subj_term = np_term(subject, ctx)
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

    if complement.pos_ == "ADJ":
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

    ctx = Context()
    main_statement = None

    if root.lemma_ == "be" or root.pos_ == "AUX":
        main_statement = _copular_statement(root, ctx)
        if main_statement is None:
            verb = next((c for c in root.children if c.dep_ in ("xcomp", "ccomp")), None)
            if verb is not None:
                main_statement = relation_for_verb(verb, ctx)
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
