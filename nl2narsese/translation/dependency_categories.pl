:- include('./translation/base').

% word_category(Pair, Word, POS, Dict) is true when Pair (a "word/POS"
% token from the parser's PoS-tagged output line) decomposes into Word and
% its Penn Treebank POS tag.
word_category(Pair, Word, POS, Dict):- re_matchsub('(.+?)/(.+)', Pair, Dict, []),
                                              get_dict(1, Dict, P),
                                              atom_string(Word, P),
                                              get_dict(2, Dict, Cat),
                                              atom_string(POS, Cat).

category_dict(Line, WordPosDict):- split_string(Line, ' ', '', Pairs),
                                    findall(Word:POS, (member(Pair, Pairs), word_category(Pair, Word, POS, _)),
                                            WordCatPairs),
                                    %list_to_set(CatList, WordCatPairs),
                                    %zip_unzip(Sentence, _, WordCatPairs),
                                    enumerate(WordCatPairs, WordPosDict).
                                    %dict_create(WordPosDict, _, WordCatPairs).

% triplet(Triplet, Head, HeadPos, Rel, Dep, DepPos) decomposes one typed-
% dependency line (e.g. "nsubj(teaches-2, Ana-1)") into its relation label,
% head word + position, and dependent word + position.
triplet(Triplet, Head, HeadPos, Rel, Dep, DepPos):- re_matchsub('(.+)\\((.+?)-(\\d+?), (.+?)-(\\d+?)\\)', Triplet, Dict, []),
                                                   get_dict(1, Dict, R),
                                                   atom_string(Rel, R),
                                                   get_dict(2, Dict, C),
                                                   atom_string(Head, C),
                                                   get_dict(3, Dict, PC),
                                                   atom_string(HeadPos, PC),
                                                   get_dict(4, Dict, D),
                                                   atom_string(Dep, D),
                                                   get_dict(5, Dict, PD),
                                                   atom_string(DepPos, PD).

find_pos_dependencies(InstanceText, Dict, Dependencies):- atomic_list_concat(Content, "\n\n", InstanceText),
                                                             partition(is_odd_element(Content), Content, [SentencePos|_], [FlatDeps]),
                                                             category_dict(SentencePos, Dict),
                                                             atomic_list_concat(Dependencies, "\n", FlatDeps).

find_pos_dependencies_id(InstanceId, SentencePos, Deps):- atomic_list_concat(["./translation/parsed/", InstanceId, ".txt"], Path),
                                                        read_file_to_string(Path, Instance, []),
                                                        find_pos_dependencies(Instance, SentencePos, Deps).

find_nsubj(Triplets, Head, Dependent):- member(T, Triplets),
                                                  triplet(T, HeadWord, HeadPos, nsubj, DepWord, DepPos),
                                                  atomic_list_concat([HeadWord, '-', HeadPos], Head),
                                                  atomic_list_concat([DepWord, '-', DepPos], Dependent).

find_nsubjp(Triplets, Head, Dependent):- member(T, Triplets),
                                                   triplet(T, HeadWord, HeadPos, 'nsubj:pass', DepWord, DepPos),
                                                   atomic_list_concat([HeadWord, '-', HeadPos], Head),
                                                   atomic_list_concat([DepWord, '-', DepPos], Dependent).

find_dep_no_cut(Triplets, Dep, Head, Dependent):- member(T, Triplets),
                                                               triplet(T, HeadWord, HeadPos, Dep, DepWord, DepPos),
                                                               atomic_list_concat([HeadWord, '-', HeadPos], Head),
                                                               atomic_list_concat([DepWord, '-', DepPos], Dependent).

% find_dep(Triplets, Dep, Head, Dependent) - intended to be "same as
% find_dep_no_cut/4 but commits to the first match and fails cleanly when
% no dependency labeled Dep exists on Head." Its actual second branch
% queries triplet/6 with Head already bound to a "Word-Pos" atom (e.g.
% 'teaches-5'), which can never unify against triplet/6's bare-word head
% argument (e.g. 'teaches') - the findall always returns [], so this branch
% trivially "succeeds" on no match rather than failing, leaving Dependent
% unbound.
%
% This looks like a bug in isolation (see git history for an earlier,
% reverted attempt to "fix" it by dropping the dead branch and committing
% to failure via cut) - but it is load-bearing: every call site that treats
% a dependency as optional (e.g. an absent indirect object/oblique
% modifier) relies on this exact succeed-with-unbound behavior, because
% words_to_terms.pl's word_to_term/4 has an *unconditional* final fallback
% clause (`Term = ' '`, no ground/1 guard) that turns an unbound argument
% into the same blank-slot placeholder used elsewhere for genuinely absent
% slots. Reverting find_dep/4 to fail-on-no-match (logically "more
% correct") breaks every one of those optional-slot call sites instead -
% confirmed empirically: it took 25 of the 42 previously-passing
% DEFAULT_SENTENCES cases from a real judgment to an empty judgment list.
% Kept faithful to the original english-nal behavior here; see
% translation/README.md for the full account of what was tried and why it
% was reverted.
find_dep(Triplets, Dep, Head, Dependent):- member(T, Triplets),
                                                     triplet(T, HeadWord, HeadPos, Dep, DepWord, DepPos),
                                                     atomic_list_concat([HeadWord, '-', HeadPos], Head),
                                                     atomic_list_concat([DepWord, '-', DepPos], Dependent), !;
                                                     findall(Dependent, (member(T, Triplets),
                                                                 triplet(T, Head, _, Dep, Dependent, _)), Deps),
                                                      Deps = [].

discard_dep(Triplets, Dep, Head, Dependent):- member(T, Triplets),
                                                     not(triplet(T, Head, _, Dep, Dependent, _)).

find_dep_with_prep(Dict, Deps, Dep, Head, Dependent, Prep):- is_category(Dict, PrepWord, preposition),
                     						    word_pos(PrepWord, Prep, _),
                                                                    atomic_list_concat([Dep, ':', Prep], DepWithPrep),
                                                                    member(T, Deps),
                                                                    triplet(T, HeadWord, HeadPos, DepWithPrep, DepWord, DepPos),
                                                                    atomic_list_concat([HeadWord, '-', HeadPos], Head),
                                                                    atomic_list_concat([DepWord, '-', DepPos], Dependent).

find_csubj(Dict, Deps, Action, SubjT):- find_dep_no_cut(Deps, csubj, Action, Sub),
                                      (ccomp_judgment_noncopular(Dict, Deps, Sub, SubjT);
                                       ccomp_judgment_copular(Dict, Deps, Sub, SubjT);
                                       xcomp_judgment_noncopular(Dict, Deps, Sub, SubjT);
                                       xcomp_judgment_copular(Dict, Deps, Sub, SubjT);
                                       active_to_judgment(Dict, Deps, Sub, SubjT);
                                       passive_to_judgment(Dict, Deps, Sub, SubjT);
                                       copular(Dict, Deps, Sub, SubjT)).

find_csubjp(Dict, Deps, Action, SubjT):- find_dep_no_cut(Deps, 'csubj:pass', Action, Sub),
                                      (ccomp_judgment_noncopular(Dict, Deps, Sub, SubjT);
                                       ccomp_judgment_copular(Dict, Deps, Sub, SubjT);
                                       xcomp_judgment_noncopular(Dict, Deps, Sub, SubjT);
                                       xcomp_judgment_copular(Dict, Deps, Sub, SubjT);
                                       active_to_judgment(Dict, Deps, Sub, SubjT);
                                       passive_to_judgment(Dict, Deps, Sub, SubjT);
                                       copular(Dict, Deps, Sub, SubjT)).
