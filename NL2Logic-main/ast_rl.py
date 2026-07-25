from typing import List, Union, Literal, Optional, Dict
from pydantic import BaseModel, Field, PrivateAttr

def _ds_token(name: str) -> str:
    """DriftScript concept names are underscore_joined, no surrounding whitespace."""
    return name.strip().replace(" ", "_")

class Constant(BaseModel):
    name : str
    def __str__(self):
        return self.name

    def to_dict(self):
        return {
            "node_type": "Constant",
            "name": self.name
        }

    def getChild(self):
        return []

    def z3declaration_pass(self):
        return f"{self.name} = Const('{self.name}', Entity)\n"

    def z3expression_pass(self):
        return self.name

    def driftscript_term(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        return f'"{_ds_token(self.name)}"'

class Variable(BaseModel):
    _id : int = PrivateAttr()
    name : str
    def __str__(self):
        return self.name

    def to_dict(self):
        return {
            "node_type": "Variable",
            "name": self.name
        }

    def getChild(self):
        return []

    def z3declaration_pass(self):
        return f"{self.name} = Const('{self.name}', Entity)\n"

    def z3expression_pass(self):
        return self.name

    def driftscript_term(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        # DriftScript has no explicit quantifier syntax: $x is an independent
        # (universal-like) variable, #x a dependent (existential-like) one.
        # The sigil is determined by the nearest enclosing QuantifiedSentence.
        sigil = (var_scope or {}).get(self.name, "$")
        return f"{sigil}{_ds_token(self.name)}"

Term = Union[Constant, Variable]

class RelationAdjective(BaseModel):
    adjective : str
    obj : Term
    def __str__(self):
        return f"{self.adjective}({self.obj})"
    
    def to_dict(self):
        return {
            "node_type": "RelationAdjective",
            "adjective": self.adjective,
            "obj": self.obj
        }

    def getChild(self):
        return [self.obj]
    
    def z3declaration_pass(self):
        result = self.obj.z3declaration_pass()
        result += f"{self.adjective} = Function('{self.adjective}', Entity, BoolSort())\n"
        return result
    
    def z3expression_pass(self):
        return f"{self.adjective}({self.obj.z3expression_pass()})"

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        return f'(inherit {self.obj.driftscript_term(var_scope)} "{_ds_token(self.adjective)}")'

class RelationIntransitiveVerb(BaseModel):
    verb : str
    subject : Term

    def __str__(self):
        return f"{self.verb}({self.subject})"
    
    def to_dict(self):
        return {
            "node_type": "RelationIntransitiveVerb",
            "verb": self.verb,
            "subject": self.subject
        }

    def getChild(self):
        return [self.subject]
    
    def z3declaration_pass(self):
        result = self.subject.z3declaration_pass()
        result += f"{self.verb} = Function('{self.verb}', Entity, BoolSort())\n"
        return result
    
    def z3expression_pass(self):
        return f"{self.verb}({self.subject.z3expression_pass()})"

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        return f'(inherit {self.subject.driftscript_term(var_scope)} "{_ds_token(self.verb)}")'

class RelationTransitiveVerb(BaseModel):
    verb : str
    subject : Term
    obj : Term

    def __str__(self):
        return f"{self.verb}({self.subject},{self.obj})"
    
    def to_dict(self):
        return {
            "node_type": "RelationTransitiveVerb",
            "verb": self.verb,
            "subject": self.subject,
            "obj" : self.obj
        }

    def getChild(self):
        return [self.subject, self.obj]
    
    def z3declaration_pass(self):
        result = self.subject.z3declaration_pass()
        result += self.obj.z3declaration_pass()
        result += f"{self.verb} = Function('{self.verb}', Entity, Entity, BoolSort())\n"
        return result
    
    def z3expression_pass(self):
        return f"{self.verb}({self.subject.z3expression_pass()},{self.obj.z3expression_pass()})"

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        pair = f"(product {self.subject.driftscript_term(var_scope)} {self.obj.driftscript_term(var_scope)})"
        return f'(inherit {pair} "{_ds_token(self.verb)}")'

class RelationDitransitiveVerb(BaseModel):
    verb : str
    subject : Term
    direct_obj : Term
    indirect_obj : Term

    def __str__(self):
        return f"{self.verb}({self.subject},{self.indirect_obj},{self.direct_obj})"
    
    def to_dict(self):
        return {
            "node_type": "RelationDitransitiveVerb",
            "verb": self.verb,
            "subject": self.subject,
            "direct_obj" : self.direct_obj,
            "indirect_obj" : self.indirect_obj
        }

    def getChild(self):
        return [self.subject, self.indirect_obj, self.direct_obj] 
    
    def z3declaration_pass(self):
        result = self.subject.z3declaration_pass()
        result += self.indirect_obj.z3declaration_pass()
        result += self.direct_obj.z3declaration_pass()
        result += f"{self.verb} = Function('{self.verb}', Entity, Entity, Entity, BoolSort())\n"
        return result
    
    def z3expression_pass(self):
        return f"{self.verb}({self.subject.z3expression_pass()},{self.indirect_obj.z3expression_pass()},{self.direct_obj.z3expression_pass()})"

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        # DriftScript's `product` is binary (NAL level 4), so a ditransitive
        # relation nests the indirect/direct object pair inside the subject pair.
        inner = f"(product {self.indirect_obj.driftscript_term(var_scope)} {self.direct_obj.driftscript_term(var_scope)})"
        pair = f"(product {self.subject.driftscript_term(var_scope)} {inner})"
        return f'(inherit {pair} "{_ds_token(self.verb)}")'

RelationalSentence = Union[RelationIntransitiveVerb, RelationAdjective, RelationTransitiveVerb, RelationDitransitiveVerb]

class BinaryOperator(BaseModel):
    left : "Sentence"
    right : "Sentence"
    operator : Literal["And", "Or", "If", "OnlyIf", "IfAndOnlyIf"]
    def __str__(self):
        op_map = {
            "And": "∧",
            "Or": "∨",
            "If": "→",
            "OnlyIf": "←",
            "IfAndOnlyIf": "↔"
        }
        return f"({self.left}) {op_map[self.operator]} ({self.right})"
    
    def to_dict(self):
        return {
            "node_type": "BinaryOperator",
            "operator": self.operator,
            "left": self.left.to_dict(),
            "right": self.right.to_dict()
        }

    def getChild(self):
        return [self.left, self.right]
    
    def z3declaration_pass(self):
        result = self.left.z3declaration_pass()
        result += self.right.z3declaration_pass()
        return result
    
    def z3expression_pass(self):
        if self.operator == "And":
            return f"And({self.left.z3expression_pass()}, {self.right.z3expression_pass()})"
        elif self.operator == "Or":
            return f"Or({self.left.z3expression_pass()}, {self.right.z3expression_pass()})"
        elif self.operator == "If":
            return f"Implies({self.left.z3expression_pass()}, {self.right.z3expression_pass()})"
        elif self.operator == "OnlyIf":
            return f"Implies({self.right.z3expression_pass()}, {self.left.z3expression_pass()})"
        elif self.operator == "IfAndOnlyIf":
            return f"{self.left.z3expression_pass()} == {self.right.z3expression_pass()}"
        else:
            raise ValueError(f"Unknown operator: {self.operator}")

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        l = self.left.driftscript_expr(var_scope)
        r = self.right.driftscript_expr(var_scope)
        if self.operator == "And":
            return f"(and {l} {r})"
        elif self.operator == "Or":
            return f"(or {l} {r})"
        elif self.operator == "If":
            return f"(imply {l} {r})"
        elif self.operator == "OnlyIf":
            # Mirrors z3expression_pass's Implies(right, left) for this operator.
            return f"(imply {r} {l})"
        elif self.operator == "IfAndOnlyIf":
            return f"(equiv {l} {r})"
        else:
            raise ValueError(f"Unknown operator: {self.operator}")

class UnaryOperator(BaseModel):
    sentence : "Sentence"
    operator : Literal["Not"]

    def __str__(self):
        return f"¬({self.sentence})"
    
    def to_dict(self):
        return {
            "node_type": "UnaryOperator",
            "operator": self.operator,
            "sentence": self.sentence.to_dict()
        }

    def getChild(self):
        return [self.sentence]
    
    def z3declaration_pass(self):
        return self.sentence.z3declaration_pass()
    
    def z3expression_pass(self):
        if self.operator == "Not":
            return f"Not({self.sentence.z3expression_pass()})"
        else:
            raise ValueError(f"Unknown operator: {self.operator}")

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        if self.operator == "Not":
            return f"(not {self.sentence.driftscript_expr(var_scope)})"
        else:
            raise ValueError(f"Unknown operator: {self.operator}")

LogicalSentence = Union[BinaryOperator, UnaryOperator]

class QuantifiedSentence(BaseModel):
    quantifier : Literal["ForAll", "ThereExists"]
    variable : Variable
    sentence : "Sentence"
    
    def __str__(self):
        if self.quantifier == "ForAll":
            c = "∀"
        elif self.quantifier == "ThereExists":
            c = "∃"
        return f"{c}{self.variable}. ({self.sentence})"
    
    def to_dict(self):
        return {
            "node_type": "QuantifiedSentence",
            "quantifier": self.quantifier,
            "variable": self.variable.to_dict(),
            "sentence": self.sentence.to_dict()
        }

    def getChild(self):
        return [self.variable, self.sentence]
    
    def z3declaration_pass(self):
        result = self.variable.z3declaration_pass()
        result += self.sentence.z3declaration_pass()
        return result
    
    def z3expression_pass(self):
        if self.quantifier == "ForAll":
            return f"ForAll([{self.variable.z3expression_pass()}], {self.sentence.z3expression_pass()})"
        elif self.quantifier == "ThereExists":
            return f"Exists([{self.variable.z3expression_pass()}], {self.sentence.z3expression_pass()})"
        else:
            raise ValueError(f"Unknown quantifier: {self.quantifier}")

    def driftscript_expr(self, var_scope: Optional[Dict[str, str]] = None) -> str:
        sigil = "$" if self.quantifier == "ForAll" else "#"
        scoped = dict(var_scope or {})
        scoped[self.variable.name] = sigil
        return self.sentence.driftscript_expr(scoped)

Sentence = Union[RelationalSentence, LogicalSentence, QuantifiedSentence]

for m in (UnaryOperator, BinaryOperator, QuantifiedSentence):
    m.model_rebuild()

class RelationalLogic(BaseModel):
    original_sentence : str
    sentences : List[Sentence]
    def __str__(self):
        result = ""
        for s in self.sentences:
            result += str(s)
            result += "\n"
        return result
    
    def to_dict(self):
        return {
            "node_type": "RelationalLogic",
            "original_sentence" : self.original_sentence,
            "sentences": [s.to_dict() for s in self.sentences],
            "text" : str(self)
        }
    
    def getChild(self):
        return self.sentences
    
    def z3declaration_pass(self):
        result = []
        for s in self.sentences:
            decl = s.z3declaration_pass()
            result.append(decl)
        result.sort()
        return "Entity = DeclareSort('Entity')\n\n" + "".join(result) + "\n\n"
    

    def z3expression_pass(self):
        result = []
        for s in self.sentences:
            expr = s.z3expression_pass()
            result.append(f"s.add({expr})\n")
        return "".join(result)
    
    def convert_to_z3(self):
        z3_code = "# Auto-generated Z3 code\n\n"
        z3_code += "from z3 import *\n\n"
        z3_code += "Entity = DeclareSort('Entity')\n\n"
        z3_code += "s = Solver()\n\n"
        z3_code += "# --- Declarations ---\n\n"
        z3_code += self.z3declaration_pass()
        z3_code += "# --- Expressions ---\n\n"       
        z3_code += self.z3expression_pass()
        z3_code += "print(f'Checking satisfiability...')\n"
        z3_code += "result = s.check()\n"
        z3_code += "print(f'Result: {result}')\n"
        return z3_code

    def driftscript_statements(self) -> List[str]:
        return [f"(believe {s.driftscript_expr()})" for s in self.sentences]

    def convert_to_driftscript(self) -> str:
        return "\n".join(self.driftscript_statements())


def to_driftscript(sentence: "Sentence") -> str:
    """Wrap a single parsed Sentence (e.g. Pipeline.rephrase_and_parse's return
    value) in a DriftScript `believe` statement."""
    return f"(believe {sentence.driftscript_expr()})"