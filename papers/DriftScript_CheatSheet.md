# DriftScript Cheat Sheet: Natural Language Mapping and NAL Levels 1-7

DriftScript replaces dense Narsese symbolic notation with Lisp-like S-expressions using human-readable keywords, making it much easier to express agent reasoning and logic. Below is a cheat sheet breaking down the operations in DriftScript mapped to their natural language meanings, organized by Non-Axiomatic Logic (NAL) levels.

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

* **`product`** (arity = 2)  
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

# Few-Shot Examples
These examples are from the first paragraphs of Wikipedia's Solar System page (https://en.wikipedia.org/wiki/Solar_System)

system:   
You are a logical translation assistant. Translate the user's natural language statement into DriftScript, a Lisp-like DSL for Non-Axiomatic Logic.  
  
user:  
Headers:
['Solar System']

Paragraph Text:
The Solar System is the gravitationally bound system of the Sun and the masses that orbit it, most prominently its eight planets, of which Earth is one. The Solar System is an isolated single-star planetary system (not part of a larger star system) within the Milky Way Galaxy. The system formed about 4.6 billion years ago when a dense region of a molecular cloud collapsed, creating the Sun and a protoplanetary disc from which the orbiting bodies assembled.  

List text:  
None  

Topics with Wikipedia Links in this paragraph:  
['Gravitational', 'Sun', 'Orbit', 'Planet', 'Earth', 'Planetary system', 'Star system', 'Milky Way Galaxy', 'Formation and evolution of the Solar System', 'Molecular cloud', 'Protoplanetary disc']  

CRITICAL CONSTRAINTS:  
1. All DriftScript statements are wrapped in parenthesis ()
2. All DriftScript statements start with believe (believe ...)
3. Do not include logic with numerical facts or measurements including comparisons, such as "90% mass", "5 astronomical units", "more_mass" etc.
4. Use the existing logic objects. Only add to them very sparingly.
5. You must output valid DriftScript statements. Consider the arity of each term. Use variables where appropriate (e.g., $var).
6. Only use Non-Axiomatic Logic (NAL) levels 1-7.

Analyze the paragraph one sentence at a time. Translate the knowledge into DriftScript statements using the provided logic objects as entities. Update the list of all logic objects.  

assistant: 
(believe (inherit "Solar_System" "system"))
(believe (inherit (product (and "Sun" (ext-inter "mass" "Orbit")) "Solar_System") "part_of"))
(believe (inherit "Solar_System" (int-set "Gravitational" "isolated" "single_star" "Planetary_system")))
(believe (inherit (product #planet "Solar_System") "Orbit"))
(believe (inherit "Earth" "Planet"))
(believe (inherit (product "Earth" "Solar_System") "Orbit"))
(believe (not (inherit (product "Solar_System" "Star_system") "part_of")))
(believe (inherit (product "Solar_System" "Milky_Way_Galaxy") "part_of"))
(believe (inherit "Solar_System_formation" (predict "molecular_cloud_collapse" (and "Sun" "Protoplanetary_disc"))) :past)

user:  
Headers:
['Solar System']

Paragraph Text:
The Sun accounts for 99.86% of the Solar System's total mass. Inside the Sun's core, hydrogen is fused into helium, releasing energy that is emitted through the Sun's photosphere. This creates the heliosphere and a decreasing temperature gradient across the Solar System.  

List text:  
None  

Topics with Wikipedia Links in this paragraph:  
['Solar core', 'Stellar nucleosynthesis', 'Helium', 'Photosphere', 'Heliosphere', 'Gradient']  

CRITICAL CONSTRAINTS:  
1. All DriftScript statements are wrapped in parenthesis ()
2. All DriftScript statements start with believe (believe ...)
3. Do not include logic with numerical facts or measurements including comparisons, such as "90% mass", "5 astronomical units", "more_mass" etc.
4. Use the existing logic objects. Only add to them very sparingly.
5. You must output valid DriftScript statements. Consider the arity of each term. Use variables where appropriate (e.g., $var).
6. Only use Non-Axiomatic Logic (NAL) levels 1-7.

Analyze the paragraph one sentence at a time. Translate the knowledge into DriftScript statements using the provided logic objects as entities. Update the list of all logic objects.  
  
assistant:  
(believe (inherit (product "Solar_core" "Sun") "part_of"))
(believe (inherit (product "Stellar_nucleosynthesis" "Solar_core") "part_of"))
(believe (predict "Stellar_nucleosynthesis" "Helium"))
(believe (inherit (product "Photosphere" "Sun") "part_of"))
(believe (predict "Stellar_nucleosynthesis" "Photosphere"))
(believe (predict "Photosphere" (and "Heliosphere" (ext-inter "temperature" "Gradient" "decreasing"))))
(believe (inherit (product "Heliosphere" "Solar_System") "part_of"))
(believe (inherit (product (ext-inter "temperature" "Gradient" "decreasing") "Solar_System") "part_of"))
  
user:  
Headers:
['Solar System']

Paragraph Text:
The next most massive objects of the system are the eight planets, which by definition dominate the orbits they occupy. Closest to the Sun in order of increasing distance are the terrestrial planets Mercury, Venus, Earth and Mars. These four planets are part of the inner Solar System. Earth and Mars are the only planets that orbit within the Sun's habitable zone, in which sunlight can keep surface water liquid under atmospheric pressure. Beyond the frost line at about five astronomical units (AU), are the planets of the outer Solar System: two gas giants (Jupiter and Saturn) and two ice giants (Uranus and Neptune). Jupiter and Saturn possess nearly 90% of the non-stellar mass of the Solar System.  

List text:  
None  

Topics with Wikipedia Links in this paragraph:  
['List of Solar System objects by size', 'Clearing the neighbourhood', 'Terrestrial planet', 'Mercury (planet)', 'Venus', 'Mars', 'Inner Solar System', 'Habitable zone', 'Frost line (astrophysics)', 'Astronomical unit', 'Outer Solar System', 'Gas giant', 'Jupiter', 'Saturn', 'Ice giant', 'Uranus', 'Neptune']  

CRITICAL CONSTRAINTS:  
1. All DriftScript statements are wrapped in parenthesis ()
2. All DriftScript statements start with believe (believe ...)
3. Do not include logic with numerical facts or measurements including comparisons, such as "90% mass", "5 astronomical units", "more_mass" etc.
4. Use the existing logic objects. Only add to them very sparingly.
5. You must output valid DriftScript statements. Consider the arity of each term. Use variables where appropriate (e.g., $var).
6. Only use Non-Axiomatic Logic (NAL) levels 1-7.

Analyze the paragraph one sentence at a time. Translate the knowledge into DriftScript statements using the provided logic objects as entities. Update the list of all logic objects.  
  
assistant:  
(believe (inherit "Planet" "Clearing_the_neighbourhood"))
(believe (inherit "Mercury" "Terrestrial_planet"))
(believe (inherit "Venus" "Terrestrial_planet"))
(believe (inherit "Earth" "Terrestrial_planet"))
(believe (inherit "Mars" "Terrestrial_planet"))
(believe (inherit "Terrestrial_planet" "Planet"))
(believe (inherit (product "Terrestrial_planet" "Inner_Solar_System") "part_of"))

(believe (inherit (product "Earth" "Habitable_zone") "Orbit"))
(believe (inherit (product "Mars" "Habitable_zone") "Orbit"))
(believe (predict "Habitable_zone" "liquid_water"))

(believe (inherit (product "Outer_Solar_System" "Frost_line") "beyond"))

(believe (inherit "Jupiter" "Gas_giant"))
(believe (inherit "Saturn" "Gas_giant"))
(believe (inherit "Uranus" "Ice_giant"))
(believe (inherit "Neptune" "Ice_giant"))
(believe (inherit "Gas_giant" "Planet"))
(believe (inherit "Ice_giant" "Planet"))

(believe (inherit (product "Gas_giant" "Outer_Solar_System") "part_of"))
(believe (inherit (product "Ice_giant" "Outer_Solar_System") "part_of"))

user:  
Headers:
['Solar System']

Paragraph Text:
Planetary-mass_object that do not dominate their orbit but directly orbit the Sun are called Dwarf_planet. The International_Astronomical_Union's Minor Planet Center lists Ceres_(dwarf_planet), Pluto, Eris_(dwarf_planet), Makemake, and Haumea as dwarf planets.[12] Four other Solar_System_object are generally identified as such: Orcus_(dwarf_planet), Quaoar, Gonggong_(dwarf_planet), and Sedna_(dwarf_planet).[13] Less massive than the dwarf planets are the vast number of Small_Solar_System_body, such as Asteroid, Comet, Centaur_(minor_planet), Meteoroid, and Interplanetary_dust_cloud.[e] The dwarf planet Ceres and many of these smaller bodies are located in the Asteroid_belt (between Mars's and Jupiter's orbit), while all other dwarf planets are members of populations of Trans-Neptunian_object, which may be found in the Kuiper_belt just outside Neptune or in the further Scattered_disc.  

List text:  
None  

Topics with Wikipedia Links in this paragraph:  
['Planetary-mass_object', 'Dwarf_planet', 'International_Astronomical_Union', 'Ceres', 'Pluto', 'Eris', 'Makemake', 'Haumea', 'Solar_System_object', 'Orcus', 'Quaoar', 'Gonggong', 'Sedna', 'Small_Solar_System_body', 'Asteroid', 'Comet', 'Centaur', 'Meteoroid', 'Interplanetary_dust_cloud', 'Asteroid_belt', 'Trans-Neptunian_object', 'Kuiper_belt', 'Scattered_disc']  

CRITICAL CONSTRAINTS:  
1. All DriftScript statements are wrapped in parenthesis ()
2. All DriftScript statements start with believe (believe ...)
3. Do not include logic with numerical facts or measurements including comparisons, such as "90% mass", "5 astronomical units", "more_mass" etc.
4. Use the existing logic objects. Only add to them very sparingly.
5. You must output valid DriftScript statements. Consider the arity of each term. Use variables where appropriate (e.g., $var).
6. Only use Non-Axiomatic Logic (NAL) levels 1-7.

Analyze the paragraph one sentence at a time. Translate the knowledge into DriftScript statements using the provided logic objects as entities. Update the list of all logic objects.  

assistant:  
(believe (inherit "Dwarf_planet" "Planetary-mass_object"))
(believe (not (inherit "Dwarf_planet" "Clearing_the_neighbourhood")))
(believe (inherit (product "Dwarf_planet" "Sun") "Orbit"))

(believe (inherit "Ceres" "Dwarf_planet"))
(believe (inherit "Pluto" "Dwarf_planet"))
(believe (inherit "Eris" "Dwarf_planet"))
(believe (inherit "Makemake" "Dwarf_planet"))
(believe (inherit "Haumea" "Dwarf_planet"))

(believe (inherit "Dwarf_planet" "Solar_System_object"))
(believe (inherit "Orcus" "Dwarf_planet"))
(believe (inherit "Quaoar" "Dwarf_planet"))
(believe (inherit "Gonggong" "Dwarf_planet"))
(believe (inherit "Sedna" "Dwarf_planet"))

(believe (inherit "Asteroid" "Small_Solar_System_body"))
(believe (inherit "Comet" "Small_Solar_System_body"))
(believe (inherit "Centaur" "Small_Solar_System_body"))
(believe (inherit "Meteoroid" "Small_Solar_System_body"))
(believe (inherit "Interplanetary_dust_cloud" "Small_Solar_System_body"))
(believe (inherit (product "Small_Solar_System_body" "Dwarf_planet") "less_massive_than"))

(believe (inherit (product "Ceres" "Asteroid_belt") "located_in"))
(believe (inherit (product "Small_Solar_System_body" "Asteroid_belt") "located_in"))
(believe (inherit (product "Asteroid_belt" (ext-inter "Orbit" (and "Mars" "Jupiter"))) "located_between"))

(believe (imply (and (inherit $x "Dwarf_planet") (not (equiv $x "Ceres"))) (inherit $x "Trans-Neptunian_object")))
(believe (inherit (product "Trans-Neptunian_object" (or "Kuiper_belt" "Scattered_disc")) "located_in"))
(believe (inherit (product "Kuiper_belt" "Neptune") "outside_orbit"))