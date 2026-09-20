# DriftScript Cheat Sheet: Natural Language Mapping and NAL Levels 1-7

DriftScript is a domain-specific Lisp-like S-expression language of Non-Axiomatic logic which is used by the Non-Axiomatic Reasoning System (NARS) developed by Dr. Pei Wang of Temple University. DSriftScript can be used in place of Narsese, offering a more human-readable syntax. Below is a cheat sheet breaking down the operations in DriftScript mapped to their natural language meanings, organized by Non-Axiomatic Logic (NAL) levels.

## NAL Level 1: Inheritance
Level 1 establishes the foundation of the reasoning system by allowing it to process basic inheritance and similarity reasoning with truth-value functions.

* **`inherit`** (arity = 2)  
  ("is a kind of" / inheritance): Defines that a subject is a specialization of a predicate. To express that a robin is a kind of bird, write `(inherit "robin" "bird")`. This tells the agent that instances of "robin" are also instances of "bird" and share its properties.

## NAL Level 2: Similarity & Instances
Level 2 expands on inheritance to allow the agent to reason about how concepts resemble one another and to categorize specific instances.

* **`similar`** (arity = 2)  
  ("resembles" / similarity): Expresses that two concepts fundamentally share many properties and instances. To state that a cat resembles a dog, write `(similar "cat" "dog")`. Note that similarity is symmetric: if A is similar to B, B is similar to A.

* **`instance`** (arity = 2)  
  ("is a specific instance of"): Declares that an individual object belongs to a broader conceptual category. To declare that the individual Tweety is an instance of a bird, write `(instance "Tweety" "bird")`.

## NAL Level 3: Set Operations
Level 3 introduces set operations and intersections, allowing the system to handle structured knowledge. Concepts can be grouped by specific individuals (extensional) or by shared properties (intensional).

* **`ext-set`** (arity = 1+)  
  (Extensional set): Groups specific individuals into a set concept. To refer to the specific entity "Tom and Jerry" as a manipulable concept, write `(ext-set "Tom" "Jerry")`.

* **`int-set`** (arity = 1+)  
  (Intensional set): Groups concepts strictly by a shared property. This is used for adjectives and data fields. To define the general concept of "things that are bright", write `(int-set $x "bright")`.

* **`ext-inter`** (arity = 2)  
  (Extensional intersection): Identifies instances common to multiple sets. To find things that are simultaneously birds and pets, write `(ext-inter "bird" "pet")`.

* **`int-inter`** (arity = 2)  
  (Intensional intersection): Combines properties from multiple concepts. To define a concept having the properties of both a "swan" and a "boat" (such as a swan-boat), write `(int-inter "swan" "boat")`.

* **`ext-diff`** (arity = 2)  
  (Extensional difference): Identifies individuals in set A that are explicitly not in set B. For "birds that are not penguins", write `(ext-diff "bird" "penguin")`.

* **`int-diff`** (arity = 2)  
  (Intensional difference): Identifies properties of concept A not found in concept B. For "properties of a car, minus the properties of an engine" (like having wheels, a chassis, etc.), write `(int-diff "car" "engine")`.

## NAL Level 4: Relational Knowledge
Level 4 adds products and images to express structured, multi-part relationships between concepts.

* **`product`** (arity = 1+)  
  (Ordered tuple): Creates a composite relational pair between multiple concepts. To represent the pairing of a key and a lock together, write `(product "key" "lock")`. This is typically used to assign relations, such as `(inherit (product "key" "lock") "open")` to say "a key opens a lock".
* **`ext-image1` / `ext-image2`** (arity = 2)  
  (Extensional image): Extracts a single component from a predefined relation. Expanding on the previous example of "open", to represent "the thing that a key opens", you extract the second part by writing `(ext-image2 "open" "key")`. To represent "the thing that opens a lock", you extract the first part by writing `(ext-image1 "open" "lock")`.

* **`int-image1` / `int-image2`** (arity = 2)  
  (Intensional image): Similar to extensional images but operating on the required properties (intension) of the relation. To represent "the properties required of something in order to open a lock", write `(int-image1 "open" "lock")`.

## NAL Level 5: Logic & Eternal Implication
Level 5 introduces implication, equivalence, and traditional logical connectives. Implications at this level are "eternal," meaning they are assumed to be logically true as general rules, without regard for specific timelines or order of events.

* **`imply`** (arity = 2)  
  ("if... then" eternal): States a logical condition. To state that an animal being a dog implies that the animal barks, write `(imply (inherit "animal" "dog") (inherit "animal" "barker"))`.

* **`equiv`** (arity = 2)  
  ("if and only if"): Establishes strict equivalence between two statements. For example, `(equiv (inherit "shape" "triangle") (inherit "shape" "three_sided"))`.

* **`and`** (arity = 2)  
  (Conjunction / Both hold): Specifies that multiple statements must be true at the same time. Write `(and (inherit "sky" "blue") (inherit "grass" "green"))`.

* **`or`** (arity = 2)  
  (Disjunction / At least one holds): Indicates that at least one of the presented statements holds true. Write `(or (inherit "weather" "rainy") (inherit "weather" "cloudy"))`.

* **`not`** (arity = 1)  
  (Negation): Asserts the falsity of a statement. To say a whale is definitely not a fish, write `(not (inherit "whale" "fish"))`.

## NAL Level 6: Variables
Level 6 adds variable quantification, allowing the system to form sweeping rules, represent unknown entities, and ask fill-in-the-blank questions.

* **`$`**  
  (Universal-like / Independent): Creates a general rule applying to any given entity `x`. For example, to state "If anything is a bird, then it is an animal", you would write: `(imply (inherit $x "bird") (inherit $x "animal"))`.

* **`#`**  
  (Existential-like / Dependent): Refers to a specific, unnamed entity that exists without assigning it a constant label. For example, to state "There is some entity out there that is a cat", write `(inherit #some_entity "cat")`.

* **`?`**  
  ("What fills this?" / Query): Asks the system to find what specifically fills a variable and resolves the statement. To ask "What exactly is an animal?", query the system using `(ask (inherit ?x "animal"))`.

## NAL Level 7: Temporal Reasoning
Level 7 equips the agent with an understanding of time, allowing it to process cause-and-effect relationships, timestamped events, and predictive logic flows.

* **`predict`** (arity = 2)  
  ("if... then" temporal implication): Asserts that one event happening will lead to another event happening shortly after. To state "If lightning strikes, thunder will predictably follow", write `(predict "lightning" "thunder")`.

* **`:now`, `:past`, `:future`**  
  (Tense markers): Attaches a specific temporal context to an event or state. To declare the state of the light being on right at this moment, you append the present tense marker: `(believe "light_on" :now)`.

* **`:dt`**  
  (Temporal offset): Specifies a strictly measured time delay between events. To say an event happens with exactly a 5-unit time delay, include the offset parameter: `(believe (predict "A" "B") :dt 5)`.

## Complex Examples: Translating Full Sentences into DriftScript

Below are several examples of complex English sentences mapped to detailed DriftScript expressions, combining variables, relations, and operations across multiple NAL Levels:

**Sentence:** "If a person is holding an umbrella and it starts raining, they will probabilistically stay dry afterwards."
**DriftScript:**
`(predict (and (inherit $person "holding_umbrella") (inherit "weather" "raining")) (inherit $person "dry"))`
*Explanation:* We use `predict` to reflect the temporal cause-and-effect structure ("afterwards"). `and` groups the two required preconditions. The independent variable `$person` is used systematically to ensure the same individual holding the umbrella is the one who stays dry.

**Sentence:** "There is some secret code that unlocks the safe right now, but I don't know what it is."
**DriftScript:**
`(believe (inherit (product #secret_code "safe") "unlock") :now)`
*Explanation:* We use the dependent variable `#secret_code` to declare the definitive existence of an unlocking constituent, even without knowing its exact constant value. The `:now` tense marker grounds the statement temporally.

**Sentence:** "A platypus is similar to a duck, and it is a mammal, but it is definitively not a bird."
**DriftScript:**
`(and (similar "platypus" "duck") (and (inherit "platypus" "mammal") (not (inherit "platypus" "bird"))))`
*Explanation:* DriftScript allows chaining `and` statements. Here, the structure combines NAL Level 2 similarity (`similar`), standard Level 1 inheritance (`inherit`), and Level 5 mathematical negation (`not`), creating a fully constrained and explicit knowledge definition object.