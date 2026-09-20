:- include('./translation/words_to_terms').

np_advmod(Dict, Deps, Predicate, ModT):- find_dep_no_cut(Deps, 'obl:npmod', Predicate, Noun),
                                         mods(Dict, Deps, Noun, _, ModT), !;
                                         find_dep_no_cut(Deps, 'obl:npmod', Predicate, Noun),
                                         word_to_term(Dict, Deps, Noun, ModT).

advcl(Dict, Deps, Action, J):- % comparative, check dependencies
                               find_dep_no_cut(Deps, advcl, AdvMod, Advcl),
                               is_category(Dict, Advcl, modal),
                               find_dep_no_cut(Deps, advmod, AdvMod, As),
                               word_pos(As, 'as', Pos),
                               atom_number(Pos, N),
                               N2 is N + 2,
                               atom_number(Pos2, N2),
                               word_pos(_, 'as', Pos2),
                               (ccomp_judgment_noncopular(Dict, Deps, Action, SubjT);
				ccomp_judgment_copular(Dict, Deps, Action, SubjT);
				xcomp_judgment_noncopular(Dict, Deps, Action, SubjT);
				xcomp_judgment_copular(Dict, Deps, Action, SubjT);
				obl_loc_temp(Dict, Deps, Action, SubjT), !;
				active_to_judgment(Dict, Deps, Action, SubjT);
                                passive_to_judgment(Dict, Deps, Action, SubjT);
                                copular(Dict, Deps, Action, SubjT);
                                expletive(Dict, Deps, Action, SubjT)),
                               find_dep(Deps, nsubj, Advcl, Subj2),
                               SubjT = inheritance([S, O, I], Verb),
                               atomic_list_concat([V|_], ' &', Verb),
                               phrase(Dict, Deps, Subj2, Subj2T),
                               Subj2T = inheritance([S, O, I], V),
                               ObjT = inheritance([Subj2T, O, I], V),
                               atomic_list_concat(['as_', AdvMod], PredicateT),
                               J = inheritance([Subj2T, ObjT], PredicateT), !;
                               % comparative with different objects, check dependencies
                               find_dep_no_cut(Deps, advcl, AdvMod, Advcl),
                               is_category(Dict, Advcl, verb),
                               find_dep_no_cut(Deps, advmod, AdvMod, As),
                               word_pos(As, 'as', Pos),
                               atom_number(Pos, N),
                               N2 is N + 2,
                               atom_number(Pos2, N2),
                               word_pos(_, 'as', Pos2),
                               (ccomp_judgment_noncopular(Dict, Deps, Action, SubjT);
				ccomp_judgment_copular(Dict, Deps, Action, SubjT);
				xcomp_judgment_noncopular(Dict, Deps, Action, SubjT);
				xcomp_judgment_copular(Dict, Deps, Action, SubjT);
				obl_loc_temp(Dict, Deps, Action, SubjT), !;
				active_to_judgment(Dict, Deps, Action, SubjT);
                                passive_to_judgment(Dict, Deps, Action, SubjT);
                                copular(Dict, Deps, Action, SubjT);
                                expletive(Dict, Deps, Action, SubjT)),
                               (ccomp_judgment_noncopular(Dict, Deps, Advcl, ObjT);
		                ccomp_judgment_copular(Dict, Deps, Advcl, ObjT);
				xcomp_judgment_noncopular(Dict, Deps, Advcl, ObjT);
				xcomp_judgment_copular(Dict, Deps, Advcl, ObjT);
				obl_loc_temp(Dict, Deps, Advcl, ObjT), !;
				active_to_judgment(Dict, Deps, Advcl, ObjT);
                                passive_to_judgment(Dict, Deps, Advcl, ObjT);
                                copular(Dict, Deps, Advcl, ObjT);
                                expletive(Dict, Deps, Advcl, ObjT)),
                               SubjT = inheritance([S, O, I], Verb),
                               ObjT = inheritance([S2, O2, I2], Verb2),
                               atomic_list_concat([V|_], ' &', Verb),
                               atomic_list_concat([V2|_], ' &', Verb2),
                               Subj2T = inheritance([S, O, I], V),
                               Obj2T = inheritance([S2, O2, I2], V2),
                               atomic_list_concat(['as_', AdvMod], PredicateT),
                               J = inheritance([Subj2T, Obj2T], PredicateT).


advcl(Dict, Deps, Action, J):- find_dep_no_cut(Deps, advcl, Action, Advcl),
                                                                 %not(find_dep_no_cut(Deps, ccomp, Action, _)),
								 %not(find_dep_no_cut(Deps, xcomp, Action, _)),
							              (ccomp_judgment_noncopular(Dict, Deps, Action, SubjT);
								       ccomp_judgment_copular(Dict, Deps, Action, SubjT);
								       xcomp_judgment_noncopular(Dict, Deps, Action, SubjT);
								       xcomp_judgment_copular(Dict, Deps, Action, SubjT);
								       obl_loc_temp(Dict, Deps, Action, SubjT), !;
								       active_to_judgment(Dict, Deps, Action, SubjT);
                                                               passive_to_judgment(Dict, Deps, Action, SubjT);
                                                               copular(Dict, Deps, Action, SubjT);
                                                               expletive(Dict, Deps, Action, SubjT)),
                                                              (ccomp_judgment_noncopular(Dict, Deps, Advcl, ObjT);
								       ccomp_judgment_copular(Dict, Deps, Advcl, ObjT);
								       xcomp_judgment_noncopular(Dict, Deps, Advcl, ObjT);
								       xcomp_judgment_copular(Dict, Deps, Advcl, ObjT);
								       obl_loc_temp(Dict, Deps, Advcl, ObjT), !;
								       active_to_judgment(Dict, Deps, Advcl, ObjT);
                                                               passive_to_judgment(Dict, Deps, Advcl, ObjT);
                                                               copular(Dict, Deps, Advcl, ObjT);
                                                               expletive(Dict, Deps, Advcl, ObjT)),
                                                              (find_dep_no_cut(Deps, advmod, Advcl, ModPos);
                                                               find_dep_no_cut(Deps, mark, Advcl, ModPos)),
                                                              word_pos(ModPos, Mod, _),
                                                              ((find_dep_no_cut(Deps, fixed, ModPos, If),
                                                                word_pos(ModPos, 'as', _),
                                                                word_pos(If, 'if', _),
                                                                J = inheritance([SubjT, ObjT], how)), !;
                                                               (find_dep_no_cut(Deps, fixed, ModPos, Order),
                                                                (word_pos(Order, 'order', _), !;
                                                                 word_pos(Order, 'case', _)),
                                                                J = inheritance([SubjT, ObjT], purpose)), !;
                                                               (advcl_place(Mod),
                                                                J = inheritance([SubjT, ObjT], where)), !;
                                                               (advcl_time(Mod),
                                                                J = inheritance([SubjT, ObjT], when)), !;
                                                               (advcl_concession(Mod),
                                                                J = inheritance([SubjT, ObjT], but)), !;
                                                               (advcl_purpose(Mod),
                                                                J = inheritance([SubjT, ObjT], purpose)), !;
                                                               (advcl_reason(Mod),
                                                                J = inheritance([SubjT, ObjT], reason)), !;
                                                               (advcl_manner(Mod),
                                                                J = inheritance([SubjT, ObjT], how)), !;
                                                               J = implication(ObjT, SubjT)).

% ccomp_judgment_noncopular/xcomp_judgment_noncopular/ccomp_judgment_copular/
% xcomp_judgment_copular all build their nested-clause branch (ObjT) from the
% ccomp/xcomp dependent (Sub), matching the other disjuncts in the same
% goal (ccomp_judgment_noncopular(Dict, Deps, Sub, ObjT), etc.) - except the
% obl_loc_temp/4 disjunct, which called it on the outer Action and bound the
% result to SubjT instead. Since SubjT isn't otherwise bound until the
% subject-analysis goal below runs, this silently pre-bound (or mismatched
% and failed) SubjT with an inheritance/2 term meant for the object slot.
% Fixed to call obl_loc_temp(Dict, Deps, Sub, ObjT) like every sibling
% disjunct.
ccomp_judgment_noncopular(Dict, Deps, Action, inheritance(SubjectT, PredicateT)):- not(find_dep_no_cut(Deps, cop, Action, _)),
									     is_category(Dict, Action, verb),
									     word_pos(Action, Pred, _),
                                                                     not(tobe(Pred)),
									     % ccomp object analysis
									     find_dep_no_cut(Deps, ccomp, Action, Sub),
                                                                     (ccomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      ccomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      obl_loc_temp(Dict, Deps, Sub, ObjT), !;
                                                                      active_to_judgment(Dict, Deps, Sub, ObjT);
                                                                      passive_to_judgment(Dict, Deps, Sub, ObjT);
                                                                      copular(Dict, Deps, Sub, ObjT)),
									     % subject analysis
									     (find_csubj(Dict, Deps, Action, SubjT);
									      find_nsubj(Deps, Action, Subj),
									      phrase(Dict, Deps, Subj, SubjT)),
                                                                     % atomic indirect object analysis
                                                                     (find_dep_no_cut(Deps, iobj, Action, Iobj);
                                                                      find_dep(Deps, 'obl:to', Action, Iobj)),
                                                                      phrase(Dict, Deps, Iobj, IobjT),
                                                                     % predicate analysis (inheritance)
                                                                     phrase(Dict, Deps, Action, PredicateT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT, IobjT].

ccomp_judgment_copular(Dict, Deps, Predicate, inheritance(SubjectT, PredicateT)):- find_dep_no_cut(Deps, cop, Predicate, _),
									     % ccomp object analysis
									     find_dep_no_cut(Deps, ccomp, Predicate, Sub),
                                                                     (ccomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      ccomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      obl_loc_temp(Dict, Deps, Sub, ObjT), !;
                                                                      active_to_judgment(Dict, Deps, Sub, ObjT);
                                                                      passive_to_judgment(Dict, Deps, Sub, ObjT);
                                                                      copular(Dict, Deps, Sub, ObjT)),
									     % atomic subject analysis
									     (find_csubj(Dict, Deps, Predicate, SubjT);
									      find_nsubj(Deps, Predicate, Subj),
									     phrase(Dict, Deps, Subj, SubjT)),
                                                                     % predicate analysis (inheritance)
                                                                     phrase(Dict, Deps, Predicate, PredicateT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT].

xcomp_judgment_noncopular(Dict, Deps, Action, inheritance(SubjectT, PredicateT)):- not(find_dep_no_cut(Deps, cop, Action, _)),
									     is_category(Dict, Action, verb),
									     word_pos(Action, Pred, _),
                                                                     not(tobe(Pred)),
									     % xcomp object analysis
									     find_dep_no_cut(Deps, xcomp, Action, Sub),
                                                                     (ccomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      ccomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      obl_loc_temp(Dict, Deps, Sub, ObjT), !;
                                                                      xcomp_analysis_noncopular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_analysis_copular(Dict, Deps, Sub, ObjT)),
									     % atomic subject analysis
									     (find_csubj(Dict, Deps, Action, SubjT);
									      find_nsubj(Deps, Action, Subj),
									     phrase(Dict, Deps, Subj, SubjT)),
                                                                     % atomic indirect object analysis
                                                                     (find_dep_no_cut(Deps, iobj, Action, Iobj);
                                                                      find_dep(Deps, 'obl:to', Action, Iobj)),
                                                                     phrase(Dict, Deps, Iobj, IobjT),
                                                                     % predicate analysis (inheritance)
                                                                     phrase(Dict, Deps, Action, PredicateT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT, IobjT].

xcomp_judgment_copular(Dict, Deps, Predicate, inheritance(SubjectT, PredicateT)):- find_dep_no_cut(Deps, cop, Predicate, _),
									     % ccomp object analysis
									     find_dep_no_cut(Deps, xcomp, Predicate, Sub),
                                                                     (ccomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      ccomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_noncopular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_judgment_copular(Dict, Deps, Sub, ObjT);
                                                                      obl_loc_temp(Dict, Deps, Sub, ObjT), !;
                                                                      xcomp_analysis_noncopular(Dict, Deps, Sub, ObjT);
                                                                      xcomp_analysis_copular(Dict, Deps, Sub, ObjT)),
									     % atomic subject analysis
									     (find_csubj(Dict, Deps, Predicate, SubjT);
									      find_nsubj(Deps, Predicate, Subj),
									     phrase(Dict, Deps, Subj, SubjT)),
                                                                     % predicate analysis (inheritance)
                                                                     phrase(Dict, Deps, Predicate, PredicateT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT].

xcomp_analysis_noncopular(Dict, Deps, Sub, inheritance(SubjectT, PredicateT)):- is_category(Dict, Sub, verb),
									     not(find_dep_no_cut(Deps, cop, Sub, _)),
									     word_pos(Sub, Pred, _),
                                                                     not(tobe(Pred)),
									     find_dep_no_cut(Deps, xcomp, Action, Sub),
									     % atomic subject analysis
									     (find_dep_no_cut(Deps, obj, Action, Subj) ->
                                                                      phrase(Dict, Deps, Subj, SubjT);
                                                                      find_csubj(Dict, Deps, Action, SubjT);
									      find_nsubj(Deps, Action, Subj),
									      phrase(Dict, Deps, Subj, SubjT)),
                                                                      % atomic object analysis
									     find_dep(Deps, obj, Sub, Obj),
                                                                     phrase(Dict, Deps, Obj, ObjT),
									     % atomic indirect object analysis
                                                                     (find_dep_no_cut(Deps, iobj, Sub, Iobj);
                                                                      find_dep(Deps, 'obl:to', Sub, Iobj)),
                                                                     phrase(Dict, Deps, Iobj, IobjT),
                                                                     % atomic predicate analysis (inheritance)
                                                                     phrase(Dict, Deps, Sub, PredicateT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT, IobjT].

xcomp_analysis_copular(Dict, Deps, Sub, inheritance(SubjectT, PredicateT)):- %find_dep_no_cut(Deps, cop, Sub, _),
									     find_dep_no_cut(Deps, xcomp, Action, Sub),
									     % atomic subject analysis
									     (find_dep_no_cut(Deps, obj, Action, Subj) ->
                                                                      phrase(Dict, Deps, Subj, SubjectT);
                                                                     (find_csubj(Dict, Deps, Action, SubjectT);
									      find_dep(Deps, nsubj, Action, Subj),
									      phrase(Dict, Deps, Subj, SubjectT))),
									     % predicate analysis
									     phrase(Dict, Deps, Sub, PredicateT).

obl_loc_temp(Dict, Deps, Action, inheritance(SubjectT, PredicateT)):- (find_dep_no_cut(Deps, obl, Action, ModObl);
                                                                      find_dep_with_prep(Dict, Deps, obl, Action, ModObl, _)),
                                                                     not(find_dep_no_cut(Deps, ccomp, Action, _)),
									     not(find_dep_no_cut(Deps, xcomp, Action, _)),
									     %not(find_dep_no_cut(Deps, cop, Action, _)),
									     %is_category(Dict, Action, verb),
									     word_pos(Action, Pred, _),
									     not(tobe(Pred)),
									     word_pos(ModObl, ModOblWord, _),
									     lemma(ModOblWord, ModOblLemma), %%%% still need to lemmatize everything
									     localization(ModOblLemma),
									     (active_to_judgment(Dict, Deps, Action, SubjT), !;
									      passive_to_judgment(Dict, Deps, Action, SubjT), !;
									      copular(Dict, Deps, Action, SubjT)),
									     phrase(Dict, Deps, ModObl, ObjT),
									     SubjectT = [SubjT, ObjT],
									     PredicateT = where, !;
									     (find_dep_no_cut(Deps, obl, Action, ModObl);
                                                                      find_dep_with_prep(Dict, Deps, obl, Action, ModObl, _)),
                                                                     not(find_dep_no_cut(Deps, ccomp, Action, _)),
									     not(find_dep_no_cut(Deps, xcomp, Action, _)),
									     %not(find_dep_no_cut(Deps, cop, Action, _)),
									     %is_category(Dict, Action, verb),
									     word_pos(Action, Pred, _),
									     not(tobe(Pred)),
									     word_pos(ModObl, ModOblLemma, _),
									     time(ModOblLemma),
									     (active_to_judgment(Dict, Deps, Action, SubjT), !;
									      passive_to_judgment(Dict, Deps, Action, SubjT), !;
									      copular(Dict, Deps, Action, SubjT)),
									     phrase(Dict, Deps, ModObl, ObjT),
									     SubjectT = [SubjT, ObjT],
									     PredicateT = when, !.

active_to_judgment(Dict, Deps, Action, inheritance(SubjectT, PredicateT)):- not(find_dep_no_cut(Deps, ccomp, Action, _)),
										not(find_dep_no_cut(Deps, xcomp, Action, _)),
									     not(find_dep_no_cut(Deps, cop, Action, _)),
									     is_category(Dict, Action, verb),
									     word_pos(Action, Pred, _),
                                                                     not(tobe(Pred)),
									     % subject analysis
									     (find_csubj(Dict, Deps, Action, SubjT);
									      not(find_csubj(Dict, Deps, Action, SubjT)),
									      not(find_csubjp(Dict, Deps, Action, SubjT)),
									      not(find_nsubjp(Deps, Action, Subj)),
									      find_dep(Deps, nsubj, Action, Subj),
									      phrase(Dict, Deps, Subj, SubjT)),
									     % atomic object analysis
									     find_dep(Deps, obj, Action, Obj),
                                                                     phrase(Dict, Deps, Obj, ObjT),
                                                                     % atomic indirect object analysis
                                                                     (find_dep_no_cut(Deps, 'obl:to', Action, Iobj),
                                                                      word_pos(Iobj, IobjNoPos, _),
                                                                      not(localization(IobjNoPos)), !;
                                                                      find_dep(Deps, iobj, Action, Iobj)),
                                                                     phrase(Dict, Deps, Iobj, IobjT),
                                                                     % atomic predicate analysis (inheritance)
                                                                     phrase(Dict, Deps, Action, PredicateT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT, IobjT].

passive_to_judgment(Dict, Deps, Action, inheritance(SubjectT, PredicateT)):- not(find_dep_no_cut(Deps, ccomp, Action, _)),
										not(find_dep_no_cut(Deps, xcomp, Action, _)),
										is_category(Dict, Action, verb),
									     % object analysis
									     (find_csubjp(Dict, Deps, Action, ObjT);
									      not(find_csubjp(Dict, Deps, Action, ObjT)),
									      find_nsubjp(Deps, Action, Obj),
                                                                      phrase(Dict, Deps, Obj, ObjT)),
                                                                     % recipient analysis
                                                                     find_dep(Deps, 'obl:to', Action, Iobj),
                                                                     phrase(Dict, Deps, Iobj, IobjT),
                                                                     % agent analysis
                                                                     find_dep(Deps, 'obl:by', Action, Subj),
                                                                     phrase(Dict, Deps, Subj, SubjT),
                                                                     % subject inheritance analysis
                                                                     SubjectT = [SubjT, ObjT, IobjT],
                                                                     % predicate inheritance analysis
                                                                     phrase(Dict, Deps, Action, PredicateT).

% Predicate-position disjunction: "Watson is A or B[, but not both]". The parser
% attaches the second disjunct via conj:or on the (first) predicate's head, with
% an optional cc:preconj 'either' (not itself required - a bare "X is A or B"
% produces the same conj:or) and an optional conj:negcc 'both' marking
% exclusivity ("but not both"). No branch of copular/4 inspects conj:or, so the
% entire second disjunct - and the disjunction itself - was silently dropped:
% "Watson is either a traditional academic or a great professor, but not both"
% compiled to a bare "Watson is a traditional academic", asserting one arbitrary
% disjunct as settled fact and discarding "or a great professor, but not both"
% completely.
%
% This is a deliberately STANDALONE predicate, not a leading clause of copular/4
% itself, and is only ever called once, from sentence_to_judgment/3's top-level
% dispatch below - not from anywhere inside copular/4's own body. copular/4 is
% one node of a mutual-recursion cluster with find_csubj/4 (copular/4 calls
% find_csubj/4 for a clausal subject; find_csubj/4 calls back into copular/4 for
% the embedded clause; see dependency_categories.pl's find_csubj/4 and this
% file's Bug 2 fix in ../README.md for the same cluster's prior fragility) that
% has no recursion-depth or visited-node guard. Adding this as a leading
% copular/4 clause instead - tried first at every recursive re-entry, not just
% the top level - reintroduced exactly that: a sentence combining an advcl with
% a disjunction in its consequent went from translating in 11s to exceeding the
% 60s server timeout, confirmed by reverting only that one clause and re-timing.
% Keeping it out of copular/4 entirely removes the added choice point from every
% level of the recursion; the trade-off is that a disjunction nested inside an
% advcl/ccomp/xcomp's embedded clause (rather than sitting at the sentence's own
% root) is not specially handled and keeps collapsing to one arbitrary disjunct,
% same as before this fix - a known, narrower scope, not a crash.
%
% Both disjuncts are built via phrase/4, the same modifier-composing machinery
% copular/4's own branches already use for the single-predicate case, so "a
% traditional academic" (with its amod) and "a great professor" (with its own)
% each keep their full modifier chain rather than reducing to a bare head noun.
copular_disjunction(Dict, Deps, Predicate, disjunction(SubjectT, PredicateAT, PredicateBT, Exclusive)):-
                                                                   find_dep_no_cut(Deps, cop, Predicate, _),
                                                                   not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
                                                                   not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
                                                                   find_dep_no_cut(Deps, 'conj:or', Predicate, SecondPredicate),
                                                                   phrase(Dict, Deps, Predicate, PredicateAT),
                                                                   phrase(Dict, Deps, SecondPredicate, PredicateBT),
                                                                   ( find_dep_no_cut(Deps, 'conj:negcc', Predicate, _)
                                                                   -> Exclusive = true
                                                                   ;  Exclusive = false
                                                                   ),
                                                                   (find_csubj(Dict, Deps, Predicate, SubjectT);
                                                                    find_nsubj(Deps, Predicate, Subj),
                                                                    phrase(Dict, Deps, Subj, SubjectT)), !.

copular(Dict, Deps, Predicate, inheritance(SubjectT, PredicateT)):- % adjective relation
                                                                   find_dep_no_cut(Deps, cop, Predicate, _),
								     not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
								     not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
								     (is_category(Dict, Predicate, adjective),
					                              find_dep_with_prep(Dict, Deps, obl, Predicate, Dependent, Prep),
					                              atomic_list_concat(['[', Predicate, ' ', Prep, ']'], PredicateT),
					                              phrase(Dict, Deps, Dependent, ObjT),
					                              (find_csubj(Dict, Deps, Predicate, SubjT);
								      find_nsubj(Deps, Predicate, Subj),
								      phrase(Dict, Deps, Subj, SubjT)),
					                             SubjectT = [SubjT, ObjT]), !;
					                             % comparative adjective relation
                                                             find_dep_no_cut(Deps, cop, Predicate, _),
								     not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
								     not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
								     (is_category(Dict, Predicate, comparative),
					                              find_dep_with_prep(Dict, Deps, obl, Predicate, Dependent, _),
					                              phrase(Dict, Deps, Predicate, PredicateT),
					                              phrase(Dict, Deps, Dependent, ObjT),
					                              (find_csubj(Dict, Deps, Predicate, SubjT);
								      find_nsubj(Deps, Predicate, Subj),
								      phrase(Dict, Deps, Subj, SubjT)),
					                             SubjectT = [SubjT, ObjT]), !;
					                             % superlative adjective relation
                                                             find_dep_no_cut(Deps, cop, Predicate, _),
								     not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
								     not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
								     (is_category(Dict, Predicate, superlative),
					                              %find_dep_with_prep(Dict, Deps, obl, Predicate, Dependent, _),
					                              phrase(Dict, Deps, Predicate, PredicateT),
					                              %phrase(Dict, Deps, Dependent, ObjT),
					                              (find_csubj(Dict, Deps, Predicate, SubjT);
								      find_nsubj(Deps, Predicate, Subj),
								      phrase(Dict, Deps, Subj, SubjT)),
					                             SubjectT = [SubjT, _]), !;
					                             % adverbial modifier
					                             find_dep_no_cut(Deps, cop, Predicate, _),
								     not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
								     not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
								     (find_csubj(Dict, Deps, Predicate, SubjectT);
								      find_nsubj(Deps, Predicate, Subj),
								      phrase(Dict, Deps, Subj, SubjectT)),
								     np_advmod(Dict, Deps, Predicate, AdvMod),
								     atomic_list_concat(['[', AdvMod, ']'], AdvModT),
								     word_to_term(Dict, Deps, Predicate, PredT),
								     atomic_list_concat([PredT, ' & ', AdvModT], PredicateT), !;
								     % location
								     find_dep_no_cut(Deps, cop, Predicate, _),
								     find_dep_no_cut(Deps, case, Predicate, _),
								     not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
								     not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
								     word_pos(Predicate, Pred, _),
								     localization(Pred),
								     (find_csubj(Dict, Deps, Predicate, SubjectT);
								      find_nsubj(Deps, Predicate, Subj),
								      phrase(Dict, Deps, Subj, SubjT)),
								     phrase(Dict, Deps, Predicate, ObjT),
								     SubjectT = [SubjT, ObjT],
								     PredicateT = where, !;
								     % other
								     find_dep_no_cut(Deps, cop, Predicate, _),
								     not(find_dep_no_cut(Deps, ccomp, Predicate, _)),
								     not(find_dep_no_cut(Deps, xcomp, Predicate, _)),
								     (find_csubj(Dict, Deps, Predicate, SubjectT);
								      find_nsubj(Deps, Predicate, Subj),
								      phrase(Dict, Deps, Subj, SubjectT)),
								     phrase(Dict, Deps, Predicate, PredicateT).

adjective_to_judgment(Dict, Deps, judgment(inheritance(SubjectT, PredicateT), [1,0.9])):- find_dep_no_cut(Deps, amod, Subject, Predicate),
                                                                      not(is_category(Dict, Predicate, superlative)),
                                                                      not(is_category(Dict, Predicate, comparative)),
                                                                      (mods(Dict, Deps, Predicate, _, ModT),
                                                                       atomic_list_concat(['[', ModT, ']'], PredicateT);
                                                                      phrase(Dict, Deps, Predicate, PredicateT)),
                                                                      phrase(Dict, Deps, Subject, SubjectT),
                                                                      sub_atom(SubjectT, 0, 1, _, '{').

expletive(Dict, Deps, Predicate, inheritance(SubjectT, PredicateT)):- find_dep_no_cut(Deps, expl, Predicate, _),
                                                            word_pos(Predicate, Pred, _),
                                                            tobe(Pred),
                                                            find_nsubj(Deps, Predicate, Subject),
                                                            find_dep_with_prep(Dict, Deps, obl, Predicate, ModPos, _),
                                                            word_pos(ModPos, Mod, _),
                                                            localization(Mod),
                                                            phrase(Dict, Deps, Subject, SubjT),
                                                            phrase(Dict, Deps, ModPos, ObjT),
                                                            SubjectT = [SubjT, ObjT],
                                                            PredicateT = where, !;
                                                            find_dep_no_cut(Deps, expl, Predicate, _),
                                                            word_pos(Predicate, Pred, _),
                                                            tobe(Pred),
                                                            find_nsubj(Deps, Predicate, Subject),
                                                            find_dep_with_prep(Dict, Deps, nmod, Subject, ModPos, _),
                                                            word_pos(ModPos, Mod, _),
                                                            localization(Mod),
                                                            word_to_term(Dict, Deps, Subject, SubjT),
                                                            phrase(Dict, Deps, ModPos, ObjT),
                                                            SubjectT = [SubjT, ObjT],
                                                            PredicateT = where, !;
                                                            find_dep_no_cut(Deps, expl, Predicate, _),
                                                            word_pos(Predicate, Pred, _),
                                                            tobe(Pred),
                                                            find_nsubj(Deps, Predicate, Subject),
                                                            phrase(Dict, Deps, Subject, PredicateT).


sentence_to_judgment(Dict, Deps, judgment(Inheritance, [1,0.9])):- member(Root, Deps),
							  triplet(Root, _, 0, root, RootWord, RootPos),
							  atomic_list_concat([RootWord, '-', RootPos], Head),
							  (advcl(Dict, Deps, Head, Inheritance), !;
							   ccomp_judgment_noncopular(Dict, Deps, Head, Inheritance), !;
							   ccomp_judgment_copular(Dict, Deps, Head, Inheritance), !;
							   xcomp_judgment_noncopular(Dict, Deps, Head, Inheritance), !;
							   xcomp_judgment_copular(Dict, Deps, Head, Inheritance), !;
							   obl_loc_temp(Dict, Deps, Head, Inheritance), !;
							   active_to_judgment(Dict, Deps, Head, Inheritance), !;
                                                           passive_to_judgment(Dict, Deps, Head, Inheritance), !;
                                                           copular_disjunction(Dict, Deps, Head, Inheritance), !;
                                                           copular(Dict, Deps, Head, Inheritance), !;
                                                           expletive(Dict, Deps, Head, Inheritance)).

appos(Dict, Deps, inheritance(SubjectT, PredicateT)):- find_dep_no_cut(Deps, appos, Head, Appos),
                                                              phrase(Dict, Deps, Head, PredicateT),
                                                              phrase(Dict, Deps, Appos, SubjectT).

superlative_obl(Dict, Deps, inheritance(_, PredicateT)):- (is_category(Dict, Predicate, superlative),
                                                                 find_dep_no_cut(Deps, obl, Predicate, Obl),
                                                                 phrase(Dict, Deps, Obl, PredicateT));
                                                                (is_category(Dict, Predicate, superlative),
                                                                 find_dep_with_prep(Dict, Deps, nmod, Predicate, Obl, _),
                                                                 word_to_term(Dict, Deps, Obl, PredicateT)).

acl(Dict, Deps, inheritance(SubjectT, PredicateT)):- (find_dep_no_cut(Deps, acl, Nominal, Head), !;
                                                     find_dep_no_cut(Deps, 'acl:relcl', Nominal, Head)),
                                                    phrase(Dict, Deps, Nominal, NominalT),
                                                    (%advcl(Dict, Deps, Head, Inheritance), !;
					             %ccomp_judgment_noncopular(Dict, Deps, Head, Inheritance), !;
						     %ccomp_judgment_copular(Dict, Deps, Head, Inheritance), !;
						     %xcomp_judgment_noncopular(Dict, Deps, Head, Inheritance), !;
						     %xcomp_judgment_copular(Dict, Deps, Head, Inheritance), !;
						     %obl_loc_temp(Dict, Deps, Head, Inheritance), !;
						     (active_to_judgment(Dict, Deps, Head, inheritance(Subject, PredicateT)), !;
						      passive_to_judgment(Dict, Deps, Head, inheritance(Subject, PredicateT))),
						     Subject = [Subj, Obj, Iobj],
						     (Subj = ' ',
						      SubjectT = [NominalT, Obj, Iobj], !;
						      SubjectT = [Subj, NominalT, Iobj]), !;
                                                     copular(Dict, Deps, Head, inheritance(Subject, PredicateT)),
                                                     Subject = [Subj, Obj],
						     (Subj = ' ',
						      SubjectT = [NominalT, Obj], !;
						      SubjectT = [Subj, NominalT]), !;
						     copular(Dict, Deps, Head, inheritance(Subject, PredicateT)),
                                                     not(ground(Subject)),
						     SubjectT = NominalT).%, !;
                                                     %expletive(Dict, Deps, Head, Inheritance)).


% appos/3, superlative_obl/3, and acl/3 each produce a bare inheritance/2
% term with no truth value or judgment/2 wrapper (unlike every other
% judgment builder in this file, e.g. sentence_to_judgment/3,
% adjective_to_judgment/3), so wrap them here with the same default truth
% value ([1, 0.9]) everything else uses. Without this, the unwrapped terms
% both fail to match to_driftscript.pl's judgment_to_json/2 (which only
% pattern-matches judgment(inheritance(S,P), [F,C])) and, if asserted
% directly via id_instance_to_judgments/2's maplist(assert, Judgments),
% would assert bogus inheritance/2 facts instead of judgment/2 facts.
additional_judgments(Dict, Deps, Judgments):- findall(Appos, appos(Dict, Deps, Appos), InheritancesAppos),
                                            findall(Obl, superlative_obl(Dict, Deps, Obl), InheritancesObls),
                                            findall(Acl, acl(Dict, Deps, Acl), InheritancesAcl),
                                            append([InheritancesAppos, InheritancesObls, InheritancesAcl], Inheritances),
                                            maplist([I, judgment(I, [1, 0.9])]>>true, Inheritances, Judgments).

id_instance_to_judgments(InstanceId, Judgments):- find_pos_dependencies_id(InstanceId, Dict, Deps),
                                        findall(Property, (adjective_to_judgment(Dict, Deps, Property)), Adjs),
                                        findall(Judgment, sentence_to_judgment(Dict, Deps, Judgment), Sentences),
                                        append(Adjs, Sentences, JudgmentsMid),
                                        additional_judgments(Dict, Deps, Additional),
                                        append(JudgmentsMid, Additional, Judgments),
                                        maplist(assert, Judgments).
