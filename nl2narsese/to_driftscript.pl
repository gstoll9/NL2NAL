% Hand-rolled compact (single-line) JSON encoding for judgment terms, so the
% Python bridge can read one complete JSON object per stdout line.
% library(http/json)'s json_write/3 pretty-prints across multiple lines,
% which doesn't fit a simple line-based subprocess protocol.

json_escape_atom(Atom, Escaped) :-
    atom_string(Atom, S0),
    re_replace('\\\\'/g, "\\\\\\\\", S0, S1),
    re_replace('"'/g, "\\\\\"", S1, Escaped).

json_string(Atom, Json) :-
    json_escape_atom(Atom, Escaped),
    format(atom(Json), '"~w"', [Escaped]).

% relation_to_json(+Inheritance, -JsonAtom)
% Renders an inheritance(S, P) compound (with no truth value of its own) as
% a bare {"subject":...,"predicate":...} object - used for an embedded
% clause nested inside another judgment's argument list (e.g. case 7a/b's
% oblique modifier: "They will arrive in Boston" nests the "arrive" relation
% as an element of the outer where*-relation's argument list).
relation_to_json(inheritance(S, P), Json) :-
    arg_to_json(S, SJ),
    arg_to_json(P, PJ),
    format(atom(Json), '{"subject":~w,"predicate":~w}', [SJ, PJ]).

% element_to_json(+Element, -JsonAtom)
% An individual argument-list element is either a plain atom-string, or -
% for embedded clauses - a nested inheritance/2 compound term.
element_to_json(Elem, Json) :-
    var(Elem), !,
    json_string(' ', Json).
element_to_json(inheritance(S, P), Json) :- !,
    relation_to_json(inheritance(S, P), Json).
element_to_json(Atom, Json) :-
    json_string(Atom, Json).

% arg_to_json(+Arg, -JsonAtom)
% A judgment's subject/predicate argument is either a plain atom (string
% term, possibly containing literal {}/[]/&  characters baked in by
% atomic_list_concat), a genuine Prolog list (the ×-relation's argument
% list, e.g. [Subject, Object, Recipient] or [Arg1, Arg2], whose elements
% may themselves be nested inheritance/2 terms), or - directly - a nested
% inheritance/2 term.
%
% Some judgment builders (e.g. translation/sentences_to_judgments.pl's
% expletive/4 no-location fallback, superlative_obl/3) leave part of their
% inheritance(...) result an unbound variable by design/omission rather
% than filling it with the blank-slot placeholder ' ' used elsewhere (see
% translation/words_to_terms.pl's word_to_term/4 fallback). Without a
% var/1 guard, an unbound Arg unifies against the inheritance(S, P) clause
% below (binding fresh unbound S/P), which then does the same thing on its
% own fresh unbound arguments - infinite regress, observed as a ~9.5M-frame
% stack overflow rather than a hang. Render it as the same blank-slot
% placeholder word_to_term/4 already uses; english_nal_bridge.py's
% _compile_argument() already turns a blank/whitespace-only string into a
% fresh DriftScript anonymous variable.
arg_to_json(Arg, Json) :-
    var(Arg), !,
    json_string(' ', Json).
arg_to_json(Arg, Json) :-
    is_list(Arg), !,
    maplist(element_to_json, Arg, Items),
    atomic_list_concat(Items, ',', Inner),
    format(atom(Json), '[~w]', [Inner]).
arg_to_json(inheritance(S, P), Json) :- !,
    relation_to_json(inheritance(S, P), Json).
arg_to_json(Arg, Json) :-
    json_string(Arg, Json).

judgment_to_json(judgment(inheritance(S, P), [F, C]), Json) :-
    arg_to_json(S, SJ),
    arg_to_json(P, PJ),
    format(atom(Json), '{"subject":~w,"predicate":~w,"freq":~w,"conf":~w}', [SJ, PJ, F, C]).

% advcl/3's final fallback (translation/sentences_to_judgments.pl) produces
% a genuine implication(Antecedent, Consequent) judgment - two nested
% inheritance/2 clauses related by NAL's ==> copula, e.g. for adverbial
% clauses that don't fit the where/when/but/purpose/reason/how categories -
% not a bug, but a judgment shape the original {"subject","predicate"}
% wire format was never designed to carry. Encoded with dedicated
% "antecedent"/"consequent" keys instead of overloading "subject"/
% "predicate" so the Python side can tell the two shapes apart on sight;
% see bridge.py's judgment_to_driftscript() for the DriftScript (imply ...)
% compilation this feeds.
judgment_to_json(judgment(implication(Antecedent, Consequent), [F, C]), Json) :-
    relation_to_json(Antecedent, AJ),
    relation_to_json(Consequent, CJ),
    format(atom(Json), '{"antecedent":~w,"consequent":~w,"freq":~w,"conf":~w}', [AJ, CJ, F, C]).

% tag_as_question(+Json, -Tagged)
% Splices "question":true into an already-rendered judgment object. Every
% judgment_to_json/2 clause ends its output with '}', so dropping the last
% character and re-closing is enough - and avoids threading the flag through
% both judgment_to_json/2 clauses' format strings.
tag_as_question(Json, Tagged) :-
    sub_atom(Json, 0, _, 1, Body),
    format(atom(Tagged), '~w,"question":true}', [Body]).

% When the sentence was interrogative, its *main* judgment is a question rather
% than a belief, and only that one is marked. A sentence can also produce
% supporting judgments - translation/words_to_terms.pl's instance/4 asserts one
% per determined noun while the terms are still being built - and those are
% facts the query refers to, not things being asked. They are asserted before
% the main judgment is collected, so the main judgment is the last of the list.
% translation/sentences_to_judgments.pl's copular/4 gained a leading clause for
% predicate-position disjunction ("X is A or B[, but not both]") that produces
% disjunction(Subject, PredicateA, PredicateB, Exclusive) instead of the ordinary
% inheritance(S, P) - one subject, two predicates, plus whether "but not both" was
% present. Encoded with dedicated "predicate_a"/"predicate_b"/"exclusive" keys,
% the same way the antecedent/consequent judgment above gets its own keys, so the
% Python side can tell the three shapes apart on sight; see bridge.py's
% judgment_to_driftscript() for the `(or ...)` / `(and (or ...) (not (and ...)))`
% compilation this feeds. Exclusive is the bare atom true/false, which happens to
% already be valid JSON.
judgment_to_json(judgment(disjunction(S, PA, PB, Exclusive), [F, C]), Json) :-
    arg_to_json(S, SJ),
    arg_to_json(PA, PAJ),
    arg_to_json(PB, PBJ),
    format(atom(Json), '{"subject":~w,"predicate_a":~w,"predicate_b":~w,"exclusive":~w,"freq":~w,"conf":~w}',
           [SJ, PAJ, PBJ, Exclusive, F, C]).

judgments_to_json_lines(Judgments) :-
    interrogative,
    append(Supporting, [Main], Judgments), !,
    forall(member(J, Supporting), (judgment_to_json(J, Json), format("~w~n", [Json]))),
    judgment_to_json(Main, MainJson),
    tag_as_question(MainJson, Tagged),
    format("~w~n", [Tagged]).
judgments_to_json_lines(Judgments) :-
    forall(member(J, Judgments), (judgment_to_json(J, Json), format("~w~n", [Json]))).
