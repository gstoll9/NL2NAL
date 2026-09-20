:- include('./translation/intensions').

preprocessing(Sentence):- working_directory(CWD, CWD),
                             atomic_list_concat([CWD, 'translation/sentence.txt'], SentencePath),
                             open(SentencePath, write, Stream),
                             write(Stream,Sentence),
                             close(Stream),
                             atomic_list_concat(['cd ', CWD, 'stanford-parser-full-2020-11-17/\n java -mx500m -cp \"*\" edu.stanford.nlp.parser.lexparser.LexicalizedParser -retainTMPSubcategories -outputFormat \"wordsAndTags,typedDependencies\" ./englishPCFG.ser.gz ', CWD, 'translation/sentence.txt > ', CWD, 'translation/parsed/parsed.txt'], LoadParser),
                             atomic_list_concat(['python3 ', CWD, 'translation/lemmas.py'], LoadLemmas),
                             atomic_list_concat(['cd ', CWD, 'stanford-ner-4.2.0/stanford-ner-2020-11-17/\n java -mx500m -cp \"*:lib/*\" edu.stanford.nlp.ie.NERClassifierCombiner -textFile ', CWD, 'translation/sentence.txt -ner.model classifiers/english.all.3class.distsim.crf.ser.gz,classifiers/english.conll.4class.distsim.crf.ser.gz,classifiers/english.muc.7class.distsim.crf.ser.gz -outputFormat tabbedEntities 2 > ', CWD, 'translation/ner/parsed.txt'], LoadNER),
                             atomic_list_concat([CWD, 'translation/lemmas/parsed.txt'], LemmasPath),
                             shell(LoadParser),
                             shell(LoadLemmas),
                             shell(LoadNER),
                             consult(LemmasPath).

:- dynamic(interrogative/0).

% The parser records a sentence's speech act only in its final punctuation
% ("?/." vs "./."), which survives into the POS dict as an ordinary token. The
% dependency structure is otherwise identical: "Watson is a passionate teacher."
% and "Is Watson a passionate teacher?" produce the same term, and only the
% speech act differs -- a belief in the first case, a query in the second. NAL
% draws that distinction too (`.` vs `?`), so it has to be carried across.
%
% Recorded as a fact, the way entities/1 and lemma/2 already are, rather than
% widening create_judgments/1's arity -- which translation_server.pl wraps in
% call_with_time_limit/2 and would have to change with it. reset_state/0 clears
% it between sentences along with the others.
detect_speech_act(Dict):- ( get_dict(Key, Dict, '.'),
                            word_pos(Key, '?', _)
                          -> assertz(interrogative)
                          ;  true ).

:- dynamic(quantifier_var/2).
:- dynamic(var_counter/1).

% --- Variable quantification --------------------------------------------
%
% words_to_terms.pl otherwise compiles every noun/pronoun to a named
% constant, including indefinite pronouns: "someone" becomes the literal
% word "someone" (an ordinary term, coincidentally shared by every sentence
% that happens to use that word), and "they" becomes a fresh instance
% `{they-N}` unrelated to whatever it refers to. A rule built that way can
% never match a *different* individual: "If someone has X, then they have
% Y" asserts a fact about the specific constant "someone", not a general
% rule, so it can never fire for e.g. "Watson has X". NAL's independent
% variable ($x, shared across an implication's antecedent and consequent -
% see ../../context/driftscript_cheatsheet.md's own "if anything is a bird,
% then it is an animal" example) is exactly what these sentences mean; this
% assigns one per indefinite pronoun and threads it to its anaphoric
% back-reference.
%
% Done as a pre-pass over Dict (word-position -> POS-category) rather than
% inline in the judgment builders, because execution order does not track
% reading order: advcl/3's implication clause computes the *consequent*
% (where "they" typically sits) before the *antecedent* (where "someone"
% sits), so a single "currently active quantifier" flag updated as each
% word is visited would see "they" before "someone" ever ran. Assigning by
% word position instead - which is stable however the judgment builders
% choose to recurse - sidesteps that entirely: every occurrence of a given
% word position resolves to the same variable no matter what order the
% judgment builders visit it in, including a quantifier pronoun's own
% recurrence for a relative clause ("Everyone who sets high goals..." - the
% same "Everyone-1" is nsubj of both the main and relative-clause verbs).
%
% The heuristic itself is deliberately simple: each quantifier pronoun gets
% a fresh variable, and each anaphoric pronoun binds to the *nearest
% preceding* quantifier in word-position order. That covers the dataset's
% dominant "if/when someone X, then they Y" and "everyone who X does Y"
% shapes. It is not general coreference resolution: an anaphor whose real
% antecedent is a plural noun phrase rather than a quantifier pronoun (e.g.
% "them" referring back to "high goals" two clauses earlier) will instead
% bind to whatever quantifier happens to precede it, if any - a pre-existing
% fidelity gap (that pronoun was already compiled as an unrelated orphan
% constant) traded for a different approximation, not a new failure mode.
% Two independent quantifiers in one sentence ("If someone loves someone,
% they are happy") likewise resolve every anaphor to the *second* one,
% since a single "current" antecedent is tracked rather than a stack -
% ambiguous in English too, and out of scope here.
%
% Negative-existential pronouns (nobody, no one, nothing) are excluded from
% quantifier_pronoun/1 on purpose: "Nobody left" is `for all x, not(left(x))`,
% a genuine interaction between quantification and negation scope that this
% pass does not attempt - "no" itself arrives as a `det`, not a pronoun
% token, so it isn't reachable from words_to_terms.pl's negation fix
% (../words_to_terms.pl's `phrase/4`) either. Left untranslated as before
% rather than guessed at.

fresh_quantifier_var(Var):- ( retract(var_counter(N)) -> N1 is N + 1 ; N1 = 1 ),
                            assertz(var_counter(N1)),
                            atomic_list_concat(['$q', N1], Var).

word_position_number(WordPos, N):- word_pos(WordPos, _, NAtom),
                                   atom_number(NAtom, N).

assign_quantifier_vars(Dict):- dict_pairs(Dict, _, Pairs),
                               pairs_keys(Pairs, WordPositions),
                               map_list_to_pairs(word_position_number, WordPositions, Numbered),
                               keysort(Numbered, Sorted),
                               pairs_values(Sorted, Ordered),
                               assign_quantifier_vars_(Ordered, none).

assign_quantifier_vars_([], _).
assign_quantifier_vars_([WordPos|Rest], CurrentVar):-
    word_pos(WordPos, Word, _),
    downcase_atom(Word, Lower),
    ( quantifier_pronoun(Lower)
    -> fresh_quantifier_var(NewVar),
       assertz(quantifier_var(WordPos, NewVar)),
       NextVar = NewVar
    ;  anaphoric_pronoun(Lower), CurrentVar \== none
    -> assertz(quantifier_var(WordPos, CurrentVar)),
       NextVar = CurrentVar
    ;  NextVar = CurrentVar
    ),
    assign_quantifier_vars_(Rest, NextVar).

create_judgments(Judgments):- find_pos_dependencies_id(parsed, Dict, Deps),
                         detect_speech_act(Dict),
                         assign_quantifier_vars(Dict),
                         id_judgments_entities(parsed, Dict, Deps),
                         id_instance_to_judgments(parsed, Judgments),
                         import_intensions(Dict, 1).

translate(Sentence, Judgments):- preprocessing(Sentence),
                                create_judgments(Judgments).
