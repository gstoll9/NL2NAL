:- include('./translation/ner').

grammatical_category(Dict, Word, Cat):- get_dict(Word, Dict, Cat).

is_category(Dict, Word, Category):- grammatical_category(Dict, Word, Cat),
                                         call(Category, Cat).

property(Dict, WordWithPos, Term):- is_category(Dict, WordWithPos, adjective),
                                          word_pos(WordWithPos, Word, N),
                                          lemma(Word, Lemma),
                                          atomic_list_concat(['[', Lemma, '-', N, ']'], Term).

property(Dict, WordWithPos, Term):- is_category(Dict, WordWithPos, adverb),
                                          word_pos(WordWithPos, Word, N),
                                          lemma(Word, Lemma),
                                          atomic_list_concat(['[', Lemma, '-', N, ']'], Term).

instance(Dict, WordWithPos, Term):- is_category(Dict, WordWithPos, proper_noun),
                                          entities(Ents),
                                          member(Ent, Ents),
                                          sub_atom(Ent, _, _, _, WordWithPos),
                                          atomic_list_concat(['{', Ent, '}'], Term).

instance(Dict, Deps, WordWithPos, Term):- is_category(Dict, WordWithPos, noun),
                                                find_dep_no_cut(Deps, det, WordWithPos, DeterminerWithPos),
                                                word_pos(DeterminerWithPos, Determiner, _),
                                                word_pos(WordWithPos, Word, N),
                                                atomic_list_concat(['{',Determiner, '-', Word, '-', N, '}'], Term),
                                                lemma(Word, Lemma),
                                                assert(judgment(inheritance(Term, Lemma), [1, 0.9])), !;
                                                is_category(Dict, WordWithPos, noun),
                                                find_dep_no_cut(Deps, 'nmod:poss', WordWithPos, DeterminerWithPos),
                                                word_pos(DeterminerWithPos, Determiner, _),
                                                word_pos(WordWithPos, Word, N),
                                                atomic_list_concat(['{',Determiner, '-', Word, '-', N, '}'], Term),
                                                lemma(Word, Lemma),
                                                assert(judgment(inheritance(Term, Lemma), [1, 0.9])).

word_to_term(_, _, Word, Term):- ground(Word), Word = 'PERSON', Term = 'person.n.01', !;
                                          ground(Word), Word = 'ORGANIZATION', Term = 'organization.n.01', !;
                                          ground(Word), Word = 'DATE', Term = 'calendar day.n.01', !;
                                          ground(Word), Word = 'LOCATION', Term = 'location.n.01', !.

word_to_term(_, _, WordPos, Term):- entities(Ents),
                                          ground(WordPos),
                                          word_pos(WordPos, Word, _),
                                          member(Word, Ents),
                                          atomic_list_concat(['{', WordPos, '}'], Term), !.

word_to_term(_, _, PronounWithPos, Term):- ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, _),
                                           PP = 'I',
                                           atomic_list_concat(['{', PronounWithPos, '}'], Term), !;
                                           ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, Pos),
                                           (PP = 'me'; PP = 'Me'),
                                           atomic_list_concat(['{I-', Pos, '}'], Term), !;
                                           ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, Pos),
                                           (PP = 'you'; PP = 'You'),
                                           atomic_list_concat(['{you-', Pos, '}'], Term), !;
                                           ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, Pos),
                                           (PP = 'she'; PP = 'She'; PP = 'her'; PP = 'Her'),
                                           atomic_list_concat(['{she-', Pos, '}'], Term), !;
                                           ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, Pos),
                                           (PP = 'he'; PP = 'He'; PP = 'him'; PP = 'Him'),
                                           atomic_list_concat(['{he-', Pos, '}'], Term), !;
                                           ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, Pos),
                                           (PP = 'we'; PP = 'We'; PP = 'us'; PP = 'Us'),
                                           atomic_list_concat(['{we-', Pos, '}'], Term), !;
                                           ground(PronounWithPos),
                                           word_pos(PronounWithPos, PP, Pos),
                                           (PP = 'they'; PP = 'They'; PP = 'them'; PP = 'Them'),
                                           atomic_list_concat(['{they-', Pos, '}'], Term), !.

word_to_term(Dict, Deps, WordWithPos, Term):- ground(WordWithPos),
                                                property(Dict, WordWithPos, Term), !;
                                                ground(WordWithPos),
                                                instance(Dict, WordWithPos, Term), !;
                                                ground(WordWithPos),
                                                instance(Dict, Deps, WordWithPos, Term), !;
                                                ground(WordWithPos),
                                                word_pos(WordWithPos, Word, N),
                                                lemma(Word, Lemma),
                                                atomic_list_concat([Lemma, '-', N], Term), !;
                                                ground(WordWithPos),
                                                lemma(WordWithPos, Term), !;
                                                Term = ' '.

mods(Dict, Deps, Mod1, Mod2, ModT):- (find_dep_no_cut(Deps, 'nummod', Mod1, Mod2);
                                        find_dep_with_prep(Dict, Deps, 'nmod', Mod1, Mod2, _);
                                        find_dep_no_cut(Deps, 'nmod', Mod1, Mod2);
                                        find_dep_no_cut(Deps, 'amod', Mod1, Mod2);
                                        find_dep_no_cut(Deps, 'advmod', Mod1, Mod2)),
                                       (mods(Dict, Deps, Mod2, _, Mod2T),
                                        word_pos(Mod1, Mod1P, N),
                                        atomic_list_concat([Mod2T, ' ', Mod1P, '-', N], ModT), !;
                                        word_pos(Mod1, Mod1P, N1),
                                        word_pos(Mod2, Mod2P, N2),
                                        atomic_list_concat([Mod2P, '-', N2, ' ', Mod1P, '-', N1], ModT)).

np_mod(Dict, Deps, Core, Terms):- (is_category(Dict, Core, noun);
                                   is_category(Dict, Core, proper_noun)),
                                  (find_dep_no_cut(Deps, 'nummod', Core, Mod2);
                                   find_dep_with_prep(Dict, Deps, 'nmod', Core, Mod2, _);
                                   find_dep_no_cut(Deps, 'nmod', Core, Mod2);
                                   find_dep_no_cut(Deps, 'amod', Core, Mod2);
                                   find_dep_no_cut(Deps, 'advmod', Core, Mod2)),
                                   mods(Dict, Deps, Mod2, _, Mod2T),
                                   word_to_term(Dict, Deps, Core, CoreT),
                                   atomic_list_concat(['[', Mod2T, '] & ', CoreT], Terms), !;
                                   (is_category(Dict, Core, noun);
                                    is_category(Dict, Core, proper_noun)),
                                   (find_dep_no_cut(Deps, 'nummod', Core, Mod2);
                                    find_dep_no_cut(Deps, 'amod', Core, Mod2);
                                    find_dep_no_cut(Deps, 'advmod', Core, Mod2)),
                                   word_to_term(Dict, Deps, Core, CoreT),
                                   word_pos(Mod2, Mod2P, N),
                                   atomic_list_concat(['[', Mod2P, '-', N, '] & ', CoreT], Terms), !;
                                   (is_category(Dict, Core, noun);
                                    is_category(Dict, Core, proper_noun)),
                                   (find_dep_with_prep(Dict, Deps, 'nmod', Core, Mod2, _);
                                    find_dep_no_cut(Deps, 'nmod', Core, Mod2)),
                                   word_to_term(Dict, Deps, Core, CoreT),
                                   word_pos(Mod2, Mod2P, N),
                                   (is_category(Dict, Mod2, determiner),
                                    atomic_list_concat(['{', Mod2P, '-', N, '_', Core, '}'], Terms);
                                    atomic_list_concat([Mod2P, '-', N, '_', CoreT], Terms)).

vp_mod(Dict, Deps, Core, Terms):- is_category(Dict, Core, verb),
                                  word_to_term(Dict, Deps, Core, CoreT),
                                  find_dep_no_cut(Deps, advmod, Core, Adv),
                                  mods(Dict, Deps, Adv, _, AdvT),
                                  atomic_list_concat([CoreT, ' & [', AdvT, ']'], Terms), !;
                                  is_category(Dict, Core, verb),
                                  word_to_term(Dict, Deps, Core, CoreT),
                                  find_dep_no_cut(Deps, advmod, Core, Adv),
                                  word_to_term(Dict, Deps, Adv, AdvT),
                                  atomic_list_concat([CoreT, ' & ', AdvT], Terms).

ap_mod(Dict, Deps, Core, Terms):- is_category(Dict, Core, adjective),
                                  (find_dep_no_cut(Deps, 'nummod', Core, Mod2);
                                   find_dep_with_prep(Dict, Deps, 'nmod', Core, Mod2, _);
                                   find_dep_no_cut(Deps, 'nmod', Core, Mod2);
                                   find_dep_no_cut(Deps, 'amod', Core, Mod2);
                                   find_dep_no_cut(Deps, 'advmod', Core, Mod2)),
                                  mods(Dict, Deps, Mod2, _, Mod2T),
                                  word_to_term(Dict, Deps, Core, CoreT),
                                  atomic_list_concat(['[', Mod2T, '] & ', CoreT], Terms), !;
                                  is_category(Dict, Core, adjective),
                                  (find_dep_no_cut(Deps, 'nummod', Core, Mod2);
                                   find_dep_with_prep(Dict, Deps, 'nmod', Core, Mod2, _);
                                   find_dep_no_cut(Deps, 'nmod', Core, Mod2);
                                   find_dep_no_cut(Deps, 'amod', Core, Mod2);
                                   find_dep_no_cut(Deps, 'advmod', Core, Mod2)),
                                  word_pos(Mod2, Mod2P, N),
                                  atomic_list_concat(['[', Mod2P, '-', N, ' ', Core, ']'], Terms).

phrase(Dict, Deps, Core, Terms):- ground(Core),
                                  np_mod(Dict, Deps, Core, Terms), !;
                                  ground(Core),
                                  vp_mod(Dict, Deps, Core, Terms), !;
                                  ground(Core),
                                  ap_mod(Dict, Deps, Core, Terms), !;
                                  word_to_term(Dict, Deps, Core, Terms).
