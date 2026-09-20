:- consult('wordnet-prolog-master/loader').
% wordnet-prolog-master is a symlink to ../english-nal/wordnet-prolog-master
% (see ../translation/README.md): chdir-ing into it follows the symlink, so
% getcwd() afterwards returns the physical path under english-nal/, not the
% logical nl2narsese/wordnet-prolog-master. A plain working_directory(_,
% '..') would then land in english-nal/ instead of nl2narsese/, breaking
% every relative-CWD :- include/1 downstream (they all resolve against the
% flag source_search_working_directory). Capture the absolute CWD first and
% restore it explicitly instead of relying on '..'.
:- working_directory(OrigCWD, OrigCWD),
   working_directory(_, 'wordnet-prolog-master'),
   consult(wn_load),
   load_wn,
   working_directory(_, OrigCWD).
:- consult('translation/translate.pl').
:- consult('to_driftscript.pl').
:- use_module(library(time)).

% translation/intensions.pl (and, transitively, ner.pl/words_to_terms.pl)
% asserts judgment/2 and entities/1 facts, and consults freshly-generated
% lemma/2 facts from lemmas.py, without ever retracting anything - this
% mirrors english-nal's own translate_server.pl / oraciones a juicios.pl
% design, which was only ever meant to run one sentence per fresh swipl
% process. Run as a persistent server across many sentences (to amortize
% WordNet's ~810K-fact load), these accumulate without bound: every
% sentence would reprocess every previous sentence's words too, and both
% correctness (stale judgments leaking into later sentences) and
% performance would degrade sentence over sentence. reset_state/0 clears
% them back to a fresh-process baseline between sentences.
:- dynamic(judgment/2).
:- dynamic(entities/1).
:- dynamic(lemma/2).

reset_state :-
    retractall(judgment(_, _)),
    retractall(entities(_)),
    retractall(lemma(_, _)),
    retractall(interrogative),
    retractall(quantifier_var(_, _)),
    retractall(var_counter(_)),
    assertz(judgment(inheritance('thing.n.08', 'entity.n.01'), [1, 0.9])).

% Wall-clock budget (seconds) for create_judgments/1, the pure-logic
% judgment-computation step - a handful of grammatically complex sentences
% can still exhaust the mutual-recursion cluster between the copular and
% clausal-subject-finding predicates even after the Bug 1/Bug 2 fixes in
% translation/dependency_categories.pl and translation/sentences_to_judgments.pl
% (see translation/README.md). preprocessing/1 (external Java parser/NER
% shell-outs) always runs first and is never wrapped in a time limit -
% interrupting mid-shell/1 risks orphaning a Java subprocess or leaving
% scratch files half-written, and the hangs this guards against were never
% observed during that phase.
judgment_time_limit_seconds(20).

translate_timed(Sentence, Judgments) :-
    preprocessing(Sentence),
    judgment_time_limit_seconds(Limit),
    call_with_time_limit(Limit, create_judgments(Judgments)).

handle_translation_error(time_limit_exceeded) :- !,
    judgment_time_limit_seconds(Limit),
    format("###ERROR### TIME_LIMIT_EXCEEDED translation exceeded ~wsec~n", [Limit]).
handle_translation_error(E) :-
    format("###ERROR### ~q~n", [E]).

% Line protocol on stdin/stdout (matches english-nal/translate_server.pl):
%   Python writes one sentence per line.
%   For each line, this prints the sentence's judgments as one JSON object
%   per line, then a sentinel line "###END###" (success),
%   "###ERROR### TIME_LIMIT_EXCEEDED ..." (create_judgments/1 exceeded its
%   time budget - distinguishable from other failures), or
%   "###ERROR### <message>" (any other failure) to mark the end of that
%   sentence's output, and flushes. A blank input line or EOF ends the
%   server.

serve :-
    read_line_to_string(user_input, Line),
    ( Line == end_of_file -> true
    ; Line == "" -> true
    % Exactly one terminator line per sentence, on every path. The recovery goal
    % used to print its ###ERROR### line and then fail into the branch below,
    % which printed a second one: the client raises on the first and leaves the
    % second queued, so the next sentence reads a stale terminator and every
    % sentence after it is served the previous one's judgments. A single caught
    % exception desynchronized the rest of the run, attributing one row's
    % translation to another. Binding a marker instead of failing keeps the
    % stream in lockstep with the client.
    ; ( catch(translate_timed(Line, J), E, (handle_translation_error(E), J = error_reported))
      -> ( J == error_reported
         -> true                                  % handle_translation_error/1 printed it
         ;  judgments_to_json_lines(J), format("###END###~n")
         )
      ;  format("###ERROR### translation failed~n")
      ),
      reset_state,
      flush_output,
      serve
    ).

:- serve, halt.
