from narsese_to_driftscript import translate
from fol_to_narsese import translate_knowledge, translate_question
import subprocess
import re
from typing import List, Optional
import os

script_dir = os.path.dirname(os.path.abspath(__file__))

# reasoning system directories
driftscript_binary = os.path.join(script_dir, "DriftNARS-main", "bin", "driftscript")
driftnars_binary = os.path.join(script_dir, "DriftNARS-main", "bin", "driftnars")
ona_binary = os.path.join(script_dir, "OpenNARS-for-Applications", "NAR")

def validate_narsese(narsese: List[str], timeout: float = 30.0) -> bool:
    """Validates Narsese by feeding it to `bin/driftnars shell` and checking
    that the engine took in exactly what was sent.

    An empty stderr is not sufficient on its own: driftnars silently drops
    statements it can't parse, and silently rewrites others into something else
    (a prefix-notation `(==> A (\\/ B C))` comes back as `<<A> ==> (B ( \\/)>.`),
    reporting nothing either way. Comparing its `Input:` echoes against the
    input — via `compare_narsese` — is what catches those, so a block only
    passes when nothing was dropped, nothing was rewritten, and something was
    actually ingested.
    """
    if not narsese:
        return False
    try:
        source = "\n".join(narsese) + "\n"
        proc = subprocess.run(
            [driftnars_binary, "shell"],
            input=source,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except Exception as e:
        raise RuntimeError(f"Narsese validation failed for statement: {narsese}. Error: {e}")

    if proc.stderr:
        return False
    ingested, dropped, unexplained = compare_narsese(narsese, proc.stdout)
    return bool(ingested) and not dropped and not unexplained

_INPUT_LINE_RE = re.compile(r"^Input: (.+)$", re.MULTILINE)
_TRUTH_TAIL_RE = re.compile(r" Priority=.*$")


def parse_driftnars_input(stdout: str) -> List[str]:
    """Returns the statements `bin/driftnars shell` actually ingested, in
    submission order and stripped of the engine's own metadata.

    Each accepted statement is echoed on an `Input:` line — beliefs carrying a
    ` Priority=... Stamp=... Truth: ...` tail that questions lack. A statement
    the parser rejects produces *no* `Input:` line, and not always anything on
    stderr, so these echoes are the only reliable evidence of what went in.
    `Selected:`/`Derived:`/`Answer:` lines are the engine's own reasoning
    output rather than input, and are skipped.
    """
    return [_TRUTH_TAIL_RE.sub("", stmt).strip()
            for stmt in _INPUT_LINE_RE.findall(stdout)]


_NEGATION_RE = re.compile(r"\(--,?")
_ATOM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# ATOMIC_TERM_LEN_MAX in DriftNARS-main/src/engine/Config.h (and ONA's Config.h)
# is 32 including the terminator, so both engines keep the first 31 characters
# of an atom and silently drop the rest.
ATOM_LEN_MAX = 31


def normalize_narsese(statement: str) -> str:
    """Canonical form for comparing sent Narsese against driftnars' echo, which
    prints either negation spelling (`(-- X)`, `(--, X)`) as `(! X)`, collapses
    whitespace, and truncates every atom to `ATOM_LEN_MAX` characters. The
    truncation is applied to the sent side too: a long predicate name is
    ingested (and reasoned with, consistently) just fine, so it should not read
    as the engine having rewritten the statement."""
    statement = _ATOM_RE.sub(lambda m: m.group(0)[:ATOM_LEN_MAX], statement)
    return re.sub(r"\s+", " ", _NEGATION_RE.sub("(!", statement)).strip()


def compare_narsese(narsese: List[str], stdout: str) -> tuple[List[str], List[str], List[str]]:
    """Splits `narsese` into the (ingested, dropped, unexplained) statements by
    matching it against `stdout`'s `Input:` echoes.

    Matching is by set membership, not by position or count. Neither of those
    survives contact with the engine: a malformed statement can be mangled into
    *two* `Input:` lines (desynchronizing a positional walk), and an implication
    is legitimately echoed twice — once as an event and once for the declarative
    implication table — so counting echoes would reject nearly every context
    block for statements that went in perfectly well.

    `dropped` is what the engine never took in. `unexplained` is the reverse —
    echoes matching nothing that was sent, i.e. statements the parser silently
    rewrote into something else. Both are corruption signals, and neither
    reliably sets stderr.
    """
    echoed = [normalize_narsese(stmt) for stmt in parse_driftnars_input(stdout)]
    seen, sent = set(echoed), {normalize_narsese(stmt) for stmt in narsese}
    ingested = [stmt for stmt in narsese if normalize_narsese(stmt) in seen]
    dropped = [stmt for stmt in narsese if normalize_narsese(stmt) not in seen]
    unexplained = [stmt for stmt in dict.fromkeys(echoed) if stmt not in sent]
    return ingested, dropped, unexplained


def narsese_to_driftscript(narsese: List[str], timeout: float = 30.0) -> str:
    """Compiles Narsese into DriftScript using `narsese_to_driftscript`."""
    driftscript = []
    for statement in narsese:
        try:
            driftscript.append(translate(statement))
        except Exception as e:
            raise RuntimeError(f"Narsese translation failed for statement: {statement}. Error: {e}")
    
    source = "\n".join(driftscript) + "\n"
    return source

def fol_to_narsese(fol: List[str], question: bool = False) -> str:
    """Compiles first-order logic into Narsese with `fol_to_narsese`, the
    reference paper's deterministic stage. Same contract as the other two
    converters: one statement per output line, raised on the first formula the
    compiler can't parse or doesn't support, naming it.

    Knowledge and questions compile differently (a premise may split into
    several judgments; a question is one `?` statement), so `question` says
    which. Several question formulas are tolerated the way the other arms
    tolerate several `(ask ...)`/`?` lines: each becomes its own question."""
    if question:
        narsese = []
        for statement in fol:
            try:
                narsese.append(translate_question(statement))
            except Exception as e:
                raise RuntimeError(f"FOL compilation failed for statement: {statement}. Error: {e}")
    else:
        try:
            narsese = translate_knowledge(fol)
        except Exception as e:
            raise RuntimeError(f"FOL compilation failed: {e}")
    return "\n".join(narsese) + "\n"


def driftscript_to_narsese(driftscript: List[str], timeout: float = 30.0) -> str:
    """Compiles DriftScript into Narsese using `bin/driftscript`."""
    source = "\n".join(driftscript) + "\n"
    proc = subprocess.run(
        [driftscript_binary],
        input=source,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"driftscript compilation failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout

_ANSWER_LINE_RE = re.compile(r"^Answer: (.+)$", re.MULTILINE)
_FREQUENCY_RE = re.compile(r"frequency=([0-9.]+)")

def parse_answer(stdout: str) -> Optional[float]:
    """Returns the last `Answer:` line's frequency, or None if no answer
    (`Answer: None.`) was found."""
    lines = _ANSWER_LINE_RE.findall(stdout)
    if not lines:
        return None
    last = lines[-1]
    if last.strip() == "None.":
        return None
    match = _FREQUENCY_RE.search(last)
    return float(match.group(1)) if match else None


def label_from_frequency(freq: Optional[float]) -> str:
    """Paper's fixed thresholds (Section 6): >=0.50 -> True, <=0.05 -> False,
    otherwise (including no answer at all) -> Uncertain."""
    if freq is None:
        return "Uncertain"
    if freq >= 0.50:
        return "True"
    if freq <= 0.05:
        return "False"
    return "Uncertain"

def ona_eval(
    knowledge: List[str], 
    question: List[str] = [],
    cycles: int = 20,
    timeout: float = 30.0
) -> tuple[float | None, str]:
    """Pipes `knowledge` statements, a bare cycle-count line, then `question`
    into `ona_binary shell` and returns raw stdout."""
    input_text = "\n".join([*knowledge, str(cycles), *question]) + "\n"
    proc = subprocess.run(
        [ona_binary, "shell"],
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    freq = parse_answer(proc.stdout)
    predicted = label_from_frequency(freq)
    return freq, predicted

def driftnars_eval(
    knowledge: List[str],
    question: List[str] = [],
    cycles: int = 20,
    timeout: float = 30.0
) -> tuple[float | None, str]:
    """
    Validates the logic for a given context and question.
    Returns True if valid, False otherwise.
    """
    cycle_call = f"(cycles {cycles})" # inference cycles
    source = "\n".join([*knowledge, cycle_call, *question]) + "\n"
    proc = subprocess.run(
        [driftnars_binary, "driftscript"],
        input=source,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    freq = parse_answer(proc.stdout)
    predicted = label_from_frequency(freq)
    return freq, predicted