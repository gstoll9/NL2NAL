# Overview of Non-Axiomatic Logic (NAL)

Non-Axiomatic Logic (NAL) is a formal logic built on the Assumption of Insufficient Knowledge and Resources (AIKR). Because its axioms and truth-values are not static, NAL utilizes an experience-grounded semantic theory where inference is treated as concept construction and substitution rather than traditional theorem proving.  
The object-level categorical language of NAL is Narsese, which represents knowledge through specific syntactical grammar rules. NAL is built in 9 progressive layers, each expanding the grammatical syntax of Narsese and the inferential power of the logic.

## NAL-1: Basic Syntax and Semantics

NAL-1 establishes the fundamental categorical language of the system, using basic subject-predicate statements.

* **Overview:** The primary relation is the **inheritance** copula, which indicates that a subject term is a specialization of a predicate term.


* **Truth-Values:** NAL-1 transitions from binary logic to multi-valued judgments, using a two-factor truth-value $\langle f, c \rangle$ representing *frequency* (proportion of positive evidence) and *confidence* (stability of the belief based on future evidential horizon).


* **Notation:**
* Inheritance: $S \rightarrow P$.


* Judgment with Truth-Value: $S \rightarrow P \langle f, c \rangle$.




* **Examples:**
* **Natural Language:** "Bird is a type of animal".


* **Narsese:** $bird \rightarrow animal$.


* **Natural Language:** "Penguins are birds" (with frequency 0.75 and confidence 0.80).


* **Narsese:** $penguin \rightarrow bird \langle 0.75, 0.80 \rangle$.





---

## NAL-2: Derived Copulas

NAL-2 expands upon the inheritance copula to represent a wider variety of conceptual relationships, allowing for bidirectional substitutability and the categorization of specific instances and properties.

* **Overview:** This level introduces copulas for similarity, instances, properties, and instance-properties.


* **Notation:**
* **Similarity:** $S \leftrightarrow P$ (Symmetric inheritance).


* **Instance:** $S \circ\rightarrow P$ (S is an instance of P).


* **Property:** $S \rightarrow\circ P$ (S has the property P).


* **Instance-Property:** $S \circ\rightarrow\circ P$ (Instance S has property P).




* **Examples:**
* **Natural Language:** "A plantain is a banana".


* **Narsese:** $plantain \leftrightarrow banana$.


* **Natural Language:** "Tweety is a canary".


* **Narsese:** $Tweety \circ\rightarrow canary$.


* **Natural Language:** "A banana is yellow".


* **Narsese:** $banana \rightarrow\circ yellow$.


* **Natural Language:** "Tweety is yellow".


* **Narsese:** $Tweety \circ\rightarrow\circ yellow$.





---

## NAL-3: Set-theoretic Compound Terms

NAL-3 significantly increases expressive power by allowing the system to construct compound terms from existing atomic terms using set-theoretic operations.

* **Overview:** Terms can be combined by merging or splitting their extensions (instances) or intensions (properties).


* **Notation:**
* **Extensional Set:** $\{T1, T2\}$ (Defined by enumerating instances).


* **Intensional Set:** $[T1, T2]$ (Defined by enumerating properties).


* **Intersections:** Extensional Intersection $(T1 \cap T2)$ and Intensional Intersection $(T1 \cup T2)$.


* **Differences:** Extensional Difference $(T1 - T2)$ and Intensional Difference $(T1 \ominus T2)$.




* **Examples:**
* **Natural Language:** "Yellow bird" (Instances that belong to both "yellow thing" and "bird").


* **Narsese:** $([yellow] \cap bird)$.


* **Natural Language:** "Bird that is not yellow".


* **Narsese:** $(bird - [yellow])$.





---

## NAL-4: Relational Terms

While traditional term logic struggles with arbitrary conceptual relations, NAL-4 resolves this by treating relations as terms that interact with products (tuples).

* **Overview:** Relations are represented using the "product" connector, which creates an anonymous ordered relationship between multiple components. Image connectors act as inverse operations, allowing the system to isolate specific terms within a relationship.


* **Notation:**
* **Product:** $(T1 \times T2)$.


* **Extensional Image:** $(/ R \diamond T2)$ or simply $(/ R T2)$.


* **Intensional Image:** $(\backslash R T1 \diamond)$.




* **Examples:**
* **Natural Language:** "Water dissolves salt".


* **Narsese:** $(water \times salt) \rightarrow dissolve$.


* **Natural Language:** "Whatever dissolves salt".


* **Narsese:** $(dissolve / \diamond salt)$.


* **Natural Language:** "A teacher gives a student a book".


* **Narsese:** $\{teacher \times student \times book\} \rightarrow give$.





---

## NAL-5: Statements as Terms

NAL-5 elevates the logic to "higher-order" reasoning by allowing a full statement to be treated as a term inside another statement.

* **Overview:** This level introduces the ability to represent propositions, hypotheses, and "propositional attitudes" (like knowing or believing). It introduces higher-order copulas that indicate substitutability between statements based on truth-value, rather than meaning.


* **Notation:**
* **Implication:** $S1 \Rightarrow S2$ ("If S1, then S2" or "S1 implies S2").


* **Equivalence:** $S1 \Leftrightarrow S2$ (Symmetric implication).


* **Conjunction:** $(S1 \wedge S2)$.


* **Disjunction:** $(S1 \vee S2)$.


* **Negation:** $(\neg S)$.




* **Examples:**
* **Natural Language:** "John knows that the Earth is round".


* **Narsese:** $\{John \times (\{Earth\} \rightarrow [round])\} \rightarrow know$.


* **Natural Language:** "If something is a raven, then it is black".


* **Narsese:** $raven \Rightarrow [black]$ (Note: While standard predicate logic uses implication for this, NAL natively uses simple inheritance $raven \rightarrow [black]$; however, higher-order conditionality can be expressed via implication if conditional events are specified).





---

## NAL-6 to NAL-9: Advanced Architectural Layers

Note: The structural expansion of NAL levels 6 through 9 is outlined based on the definitive architectural roadmap detailed in the Table of Contents of "2025-non-axiomatic-logic.pdf".

* **NAL-6: Variable Terms**

* **Focus:** Introduces independent, dependent, and query variables.


* **Capability:** Enables robust symbolic reasoning and the generalization of concepts beyond specific, constant terms.




* **NAL-7: Events as Statements**

* **Focus:** Incorporates time and events into the logic system.


* **Capability:** Introduces temporal connectors and temporal copulas, allowing the system to perform temporal induction, time projection, and reasoning regarding prediction and causation.




* **NAL-8: Operations and Goals as Events**

* **Focus:** Expands the system into an active agent by bridging logical inference with sensorimotor capabilities.


* **Capability:** Treats operations as "executable events" and goals as "desired events," allowing NARS to execute physical or programmatic actions based on logical conclusions.




* **NAL-9: Mental Operations and Meta-Goals**

* **Focus:** Introduces introspection and internal state management.


* **Capability:** Integrates mental operators and internal experience, treating feelings as a form of perception. It handles emotions, self-awareness, consciousness, and the dynamic management of both knowledge and computational resources.