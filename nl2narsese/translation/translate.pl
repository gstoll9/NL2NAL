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

create_judgments(Judgments):- find_pos_dependencies_id(parsed, Dict, Deps),
                         id_judgments_entities(parsed, Dict, Deps),
                         id_instance_to_judgments(parsed, Judgments),
                         import_intensions(Dict, 1).

translate(Sentence, Judgments):- preprocessing(Sentence),
                                create_judgments(Judgments).
