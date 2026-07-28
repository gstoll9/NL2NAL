:- include('./translation/dependency_categories').

% entity_intension(Line, Entity, Intension) decomposes one tab-separated NER
% output line ("entity<TAB>wordnet-sense<TAB>...") into the entity string and
% its intension (the WordNet sense used to characterize it).
entity_intension(Line, Entity, Intension):- re_matchsub('(.+?)\t(.+)\t.*', Line, Dict, []),
                                              get_dict(1, Dict, E),
                                              atom_string(Entity, E),
                                              get_dict(2, Dict, I),
                                              atom_string(Intension, I).

sentence_ner(Text, Entities):- atomic_list_concat(Content, "\n", Text),
                                findall(Entity:Intension, (member(Line, Content),
                                                            entity_intension(Line, Entity, Intension)), List),
                                dict_create(Entities, _, List),
                                dict_keys(Entities, Ents),
                                assert(entities(Ents)).

id_ner(InstanceId, Entities):- working_directory(CWD, CWD),
                                               atomic_list_concat([CWD,
                                               "translation/ner/", InstanceId, ".txt"], Path),
                                               read_file_to_string(Path, Instance, []),
                                               sentence_ner(Instance, Entities).

id_judgments_entities(InstanceId, Dict, Deps):- id_ner(InstanceId, Entities),
                                         findall(_, (get_dict(E, Entities, I), word_to_term(Dict, Deps, E, S),
                                                     word_to_term(Dict, Deps, I, P), assert(judgment(inheritance(S, P), [1,0.9]))), _).
