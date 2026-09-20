% Predicates common to the whole translation pipeline

:- use_module(library(pcre)).
%:- include('./translation/lemmas/parsed.txt').

:- assert(judgment(inheritance('thing.n.08', 'entity.n.01'), [1, 0.9])).

% is_odd_element(List, A) is true when A is at an odd index in List.
% List - list
% A - Any
is_odd_element([A], A).

is_odd_element([A, _|B], X) :- A = X, !;
                               is_odd_element(B, X).

% previous(List, Previous, Element) is true when Previous is the element
% immediately before Element in List.
previous(List, Previous, Element):- append(Before, [Element|_], List),
                    last(Before, Previous).

zip_unzip(Firsts, Seconds, Pairs):- maplist([P, S, P:S] >> true, Firsts, Seconds, Pairs).

print_list(List) :- foreach(member(X, List), writeln(X)).

% enumerate(List, Dict) numbers each Key:Category pair in List by its
% 1-based position, producing a dict keyed by "Key-N" -> Category.
enumerate(List, Dict):- findall(Numbered, (nth1(N, List, Key:Cat), atomic_list_concat([Key, '-', N], Number), Numbered = Number:Cat), Numbered_List),
                       dict_create(Dict, _, Numbered_List).

word_pos(WordWithPos, Word, Pos):- atomic_list_concat([Word, Pos], '-', WordWithPos).

% Penn Treebank PoS tag abbreviations. For our purposes we only need to
% identify the grammatical function of these categories.
adjective(T):- member(T, ['JJ']).

superlative(T):- member(T, ['JJS']).

comparative(T):- member(T, ['JJR']).

% NOTE: named "no_propio" ("not proper") in the original, but its own
% definition includes the proper-noun tags too (NNP/NNPS) alongside the
% common-noun tags (NN/NNS) - i.e. it actually matches "any noun", not
% specifically a non-proper one. Translated here by what it actually checks
% for rather than by a literal (and self-contradicting) rendering of its
% original name; see proper_noun/1 below for the actual proper-noun-only
% check used alongside it elsewhere.
noun(T):- member(T, ['NN', 'NNS', 'NNP', 'NNPS']).

proper_noun(T):- member(T, ['NNP', 'NNPS']).

adverb(T):- member(T, ['RB', 'RBR', 'RBS']).

verb(T):- member(T, ['VB', 'VBD', 'VBG', 'VBN', 'VBP', 'VBZ']).

determiner(T):- member(T, ['DT', 'PDT', 'PRP$', 'WDT', 'WP$']).

preposition(T):- member(T, ['IN']).

modal(T):- member(T, ['MD']).

tobe(T):- member(T, ['am', 'are', 'is', 'was', 'were', 'be', 'been', 'being']).

localization(T):- member(T, ['Boston', 'barn', 'room', 'house', 'party', 'supermarket', 'food market', 'store', 'market']), !;
                  judgment(inheritance(T, 'location.n.01'), [1, 0.9]).

time(T):- member(T, ['Friday']), !;
          judgment(inheritance(T, 'calendar day.n.01'), [1, 0.9]).

advcl_place(T):- member(T, [where, wherever, anywhere, everywhere]).

advcl_time(T):- member(T, [when, before, after, while, until, sooner, later, as]).

advcl_concession(T):- member(T, [although, though, while, but]).

advcl_purpose(T):- member(T, [so]).

advcl_reason(T):- member(T, [because, since, due]).

advcl_manner(T):- member(T, [like]).

advcl_comparison(T):- member(T, [as]).

% quantifier_pronoun(T) - an indefinite pronoun that introduces a NAL
% variable rather than a named constant: "someone", not a specific person.
% Negative-existential pronouns (nobody, no one, nothing) are deliberately
% excluded - see translate.pl's assign_quantifier_vars/1 for why.
quantifier_pronoun(someone). quantifier_pronoun(somebody).
quantifier_pronoun(anyone). quantifier_pronoun(anybody).
quantifier_pronoun(everyone). quantifier_pronoun(everybody).
quantifier_pronoun(something). quantifier_pronoun(anything). quantifier_pronoun(everything).

% anaphoric_pronoun(T) - a pronoun that, later in the same sentence, can
% refer back to a quantifier_pronoun/1 antecedent ("...then THEY..."). Only
% resolved to a variable when a quantifier is actually in scope (see
% assign_quantifier_vars/1); otherwise these fall through to their existing
% word_to_term/4 handling unchanged.
anaphoric_pronoun(they). anaphoric_pronoun(them). anaphoric_pronoun(their). anaphoric_pronoun(theirs).
anaphoric_pronoun(he). anaphoric_pronoun(him). anaphoric_pronoun(his).
anaphoric_pronoun(she). anaphoric_pronoun(her). anaphoric_pronoun(hers).
anaphoric_pronoun(it). anaphoric_pronoun(its).
