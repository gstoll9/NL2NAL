% The predicates in this module produce dot code for the graphical
% representation of a sentence's universal dependencies.
% The universal dependencies are expected to be written as a single string
% with a newline between each dependency.

:- include('./translation/dependency_categories').

% edge(N1, N2, Rel, Edge) is true when Edge is the dot-code line for the
% directed edge whose head is N1 and whose dependent is N2. The edge's
% arrow is labeled with Rel.
% Nondet
% N1, N2, Rel, Edge - atoms
edge(N1, N2, Rel, Edge):- atomic_list_concat(['\"', N1, '\"', ' -> ', '\"', N2, '\"', ' [label="', Rel, '",len=1.00];'], Edge).

% triplet_to_edge(Triplet, Edge) transforms a universal-dependency triplet
% string Triplet into the dot code for this dependency's edge, using the
% edge/4 predicate.
% Nondet
% Triplet - string with a universal dependency
% Edge - atom
triplet_to_edge(Triplet, Edge):- triplet(Triplet, Head, HeadPos, Rel, Dep, DepPos),
                                      Rel \= "root",
                                      atomic_list_concat([Head, "-", HeadPos], N1),
                                      atomic_list_concat([Dep, "-", DepPos], N2),
                                      edge(N1, N2, Rel, Edge).

% tree(Dependencies, Tree) transforms the universal-dependencies string
% Dependencies into the dot code for the graphical tree of these
% dependencies.
% Nondet
% Dependencies - newline-separated string of universal dependencies
% Tree - atom
tree(Triplets, Tree):- findall(Edge, (member(Triplet, Triplets), triplet_to_edge(Triplet, Edge)), A),
                             append(["digraph{"], A, A1),
                             append(A1, ["} "], A2),
                             atomic_list_concat(A2, Tree).

% id_instance_to_trees(InstanceId) writes a dot file of the graphical tree
% for each parsed sentence in the document with id InstanceId (one file per
% sentence, numbered from 1).
id_instance_to_trees(InstanceId):- find_pos_dependencies_id(InstanceId, _, Deps),
                               working_directory(CWD, CWD),
                               findall(_, (tree(Deps, Dot), atomic_list_concat([CWD,
                                                     "translation/trees/", InstanceId, "/", "1", ".dot"], Path),
                                           open(Path, write, Out), write(Out, Dot), close(Out)), _).
