:- include('./translation/sentences_to_judgments').
:- working_directory(CWD, CWD), atomic_list_concat([CWD, 'wordnet-prolog-master/wn_load'], WN), consult(WN).

category_atom(Dict, Word, a):- is_category(Dict, Word, adjective).
category_atom(Dict, Word, n):- is_category(Dict, Word, noun).
category_atom(Dict, Word, n):- is_category(Dict, Word, proper_noun).
category_atom(Dict, Word, r):- is_category(Dict, Word, adverb).
category_atom(Dict, Word, v):- is_category(Dict, Word, verb).

lemma_category_sense(Term, Lemma, Category, Sense):- atomic_list_concat([Lemma, Category, Sense], ".", Term).

% first_n(N, L1, L2) is true when the first N elements of L1 are L2.
% N - natural number
% L1, L2 - lists

first_n(N, L1, L2) :- append(L2, _, L1),
                         length(L2, N).

% encode(Term, Id) obtains the WordNet Id of a term Term (nondet, inverse of decode).
% Term - term
% Id - positive integer

encode(_, Term, Id):- lemma_category_sense(Term, Lemma, Category, SenseAtom),
                         atom_number(SenseAtom, Sense),
                         s(Id, _, Lemma, Category, Sense, _).

encode(Dict, Word, Id) :- not(lemma_category_sense(Word, _, _, _)),
                                lemma(Word, Lemma),
                                category_atom(Dict, Word, CG),
                                s(Id, _, Lemma, CG, _, _).

decode(Id, Term):- s(Id, _, Lemma, CG, Sense, _),
                        atomic_list_concat([Lemma, '.', CG, '.', Sense], Term), !.

% intension_all(Term, Int) reads every branch of Term's WordNet hypernyms
% into Int. Order doesn't matter.
% Term - term
% Int - list of terms

intension_all(Dict, Term, []) :- encode(Dict, Term, IdTerm),
                                   not(hyp(IdTerm, _)).

intension_all(Dict, Term, [A|B]) :- encode(Dict, Term, IdTerm),
                                      hyp(IdTerm, HypIdTerm),
                                      decode(HypIdTerm, A),
                                      intension_all(Dict, A, B).

% intension_n(Term, Int, N) reads N hypernyms of WordNet from each branch of
% Term into Int. Order doesn't matter.
% Term - term
% Int - list of terms

intension_n(Dict, Term, Int, N) :- intension_all(Dict, Term, IntAll),
                             first_n(N, IntAll, Int);
                             intension_all(Dict, Term, IntAll),
                             not(first_n(N, IntAll, Int)),
                             Int = IntAll.

% assert_intension_judgment(Ext, L) assumes L is an ordered intension list
% of Ext. Asserts the corresponding inheritance relations, i.e. if
% L=[A1, A2] the knowledge base will end up with Ext->A1 (1.0, 0.9) and
% A1->A2 (1.0, 0.9).
% Ext - atom
% L - list of atoms
assert_intension_judgment(Ext, L) :- L = [Int],
                                    (not(lemma_category_sense(Ext, _, _, _)) -> lemma(Ext, Lemma); Lemma = Ext),
                                    assert(judgment(inheritance(Lemma, Int), [1, 0.9])), !;
                                    L = [].

assert_intension_judgment(Ext, [A|B]) :- B \= [],
                                        assert_intension_judgment(Ext, [A]),
                                        assert_intension_judgment(A, B).

% import_intension_judgment(List, N) obtains a length-N branch of WordNet
% hypernyms for each term of List and asserts the judgments obtained from
% these. Order matters.
% Term - term
% N - positive integer

import_intension_judgment(Dict, [Term], N):- findall(Int, intension_n(Dict, Term, Int, N), Ints),
                                             foreach(member(Int1, Ints), assert_intension_judgment(Term, Int1)).

import_intension_judgment(Dict, [A|B], N) :- B \= [],
                                             import_intension_judgment(Dict, [A], N),
                                             import_intension_judgment(Dict, B, N).

import_intensions(Dict, N):- findall(Word, (lemma(Word, Lemma), not(is_category(Dict, Word, proper_noun)),
                                                  Lemma \= be, Lemma \= have), Ps),
                                (judgment(inheritance(_, 'person.n.1'), _) -> append(Ps, ['person.n.1'], P1); P1 = Ps),
                                (judgment(inheritance(_, 'location.n.1'), _) -> append(P1, ['location.n.1'], P2); P2 = P1),
                                (judgment(inheritance(_, 'organization.n.1'), _) -> append(P2, ['organization.n.1'], Words);
                                                                                  P2 = Words),
                                import_intension_judgment(Dict, Words, N).
