"""Parallel extension of english_nal_bridge.py.

The core `english_nal_bridge.py` (project root) implements the paper's
translation pipeline as a single persistent `swipl` server - faithful to how
`english-nal` was designed to run (one sentence at a time, one process).
This module is an *extension*, not part of that faithful implementation: it
runs multiple independent `swipl` servers in parallel to speed up
translating a large batch (e.g. the full NARS-Reasoning-v0.1 test set).

english-nal's own Prolog code reads/writes per-sentence scratch files at
fixed paths relative to the process's current working directory
(`traduccion/sentence.txt`, `traduccion/parsed/parsed.txt`,
`traduccion/ner/parsed.txt`, `traduccion/lemas/parsed.txt`) - it was never
designed for more than one `swipl` process to run at once. Pointing several
workers at the same directory makes them clobber each other's scratch files
mid-translation, so each `EnglishNalWorker` here gets its own private
workspace: a cheap copy of the small (~376KB) `traduccion/` folder, plus
symlinks to the shared, read-only resources (Stanford Parser/NER models,
wordnet-prolog, the server scripts) that are never written to at runtime.

KNOWN UNRESOLVED ISSUE: translating a sentence from within one of these
per-worker workspaces intermittently fails partway through
`preprocesamiento/1` - the Stanford Parser step succeeds (`parsed/parsed.txt`
is written correctly), but the subsequent `shell/1` call running
`traduccion/lemas.py` then fails with a `FileNotFoundError` on
`./traduccion/parsed/parsed.txt`, as if that `shell/1` call's subprocess CWD
were no longer the workspace root. This reproduces inconsistently: an
isolated manual replay of the same command sequence via a bare `swipl -g`
one-liner succeeds, but running the full `translate_server.pl`-equivalent
consult chain (WordNet + traduccion.pl loaded) and then calling
`preprocesamiento/1` reproduces the failure. Not yet root-caused; suspect
SWI-Prolog's `shell/1` on this platform may not give each call a fresh
subshell CWD equal to the *Prolog process's* CWD once earlier `shell/1`
calls have already `cd`-ed elsewhere (the LoadWN step's command literally
embeds `cd stanford-parser-full-2020-11-17/` before invoking the parser) -
but this hasn't been confirmed. Anyone picking this up should start there:
compare `working_directory(CWD,CWD)` immediately before and after a `cd`-
embedding `shell/1` call, in both the minimal-repro and full-load contexts.

Until that's resolved, treat parallel translation via this module as
unreliable - the sequential `english_nal_bridge.translate_sentence*()`
functions remain the supported path.
"""
from __future__ import annotations

import atexit
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from typing import List, Optional

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_SCRIPT_DIR)
sys.path.insert(0, _REPO_ROOT)

# Reuse english_nal_bridge's pure term-parsing/DriftScript-compilation logic
# unchanged - only the process-management layer differs here.
from english_nal_bridge import (  # noqa: E402
    ENGLISH_NAL_DIR,
    TranslationError,
    TRANSLATE_TIMEOUT_SECONDS,
    judgment_to_driftscript,
)
import json as _json  # noqa: E402

_SERVER_SCRIPT = "translate_server.pl"
_END_SENTINEL = "###END###"
_ERROR_PREFIX = "###ERROR###"

# english-nal's own Prolog code reads/writes these fixed-path scratch files;
# everything else under traduccion/ (the .pl source) is read-only and, along
# with these top-level resources, safe to share across workers via symlink.
_SHARED_RESOURCES = [
    "stanford-parser-full-2020-11-17",
    "stanford-ner-4.2.0",
    "wordnet-prolog-master",
    "translate_server.pl",
    "to_driftscript.pl",
]


def _make_worker_workspace() -> str:
    workspace = tempfile.mkdtemp(prefix="nl2narsese_worker_")
    shutil.copytree(
        os.path.join(ENGLISH_NAL_DIR, "traduccion"),
        os.path.join(workspace, "traduccion"),
    )
    for name in _SHARED_RESOURCES:
        os.symlink(os.path.join(ENGLISH_NAL_DIR, name), os.path.join(workspace, name))
    return workspace


@dataclass
class _Server:
    proc: subprocess.Popen
    lines: "queue.Queue[Optional[str]]"


def _reader_thread(stream, out_queue: "queue.Queue[Optional[str]]") -> None:
    for line in iter(stream.readline, ""):
        out_queue.put(line)
    out_queue.put(None)  # EOF sentinel


def _start_server(cwd: str) -> _Server:
    proc = subprocess.Popen(
        ["swipl", "-q", _SERVER_SCRIPT],
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    lines: "queue.Queue[Optional[str]]" = queue.Queue()
    threading.Thread(target=_reader_thread, args=(proc.stdout, lines), daemon=True).start()
    return _Server(proc, lines)


class EnglishNalWorker:
    """One independent persistent english-nal Prolog server, in its own
    private workspace, plus the translation/compilation methods that use
    it. See the module docstring for the known unresolved bug affecting
    reliability. Construct one instance per thread/process to parallelize;
    each pays WordNet's ~10-30s one-time load independently."""

    def __init__(self):
        if not os.path.isdir(ENGLISH_NAL_DIR):
            raise RuntimeError(
                f"english-nal is not vendored at {ENGLISH_NAL_DIR}. See CLAUDE.md for setup."
            )
        self._server_state: Optional[_Server] = None
        self._workspace: Optional[str] = None
        atexit.register(self.close)

    def _server(self) -> _Server:
        if self._workspace is None:
            self._workspace = _make_worker_workspace()
        if self._server_state is None or self._server_state.proc.poll() is not None:
            self._server_state = _start_server(self._workspace)
        return self._server_state

    def close(self) -> None:
        """Stops this worker's server process (if running) and removes its
        private workspace directory."""
        if self._server_state is not None and self._server_state.proc.poll() is None:
            try:
                self._server_state.proc.stdin.close()
            except Exception:
                pass
            self._server_state.proc.terminate()
        self._server_state = None
        if self._workspace is not None:
            shutil.rmtree(self._workspace, ignore_errors=True)
            self._workspace = None

    def _kill_after_timeout(self) -> None:
        if self._server_state is not None:
            try:
                self._server_state.proc.kill()
                self._server_state.proc.wait(timeout=5)
            except Exception:
                pass
        self._server_state = None

    def translate_raw(self, sentence: str) -> List[dict]:
        server = self._server()
        assert server.proc.stdin is not None
        server.proc.stdin.write(sentence.replace("\n", " ").strip() + "\n")
        server.proc.stdin.flush()

        judgments = []
        while True:
            try:
                line = server.lines.get(timeout=TRANSLATE_TIMEOUT_SECONDS)
            except queue.Empty:
                self._kill_after_timeout()
                raise TranslationError(
                    f"translation timed out after {TRANSLATE_TIMEOUT_SECONDS}s "
                    "(english-nal appears to hang on this sentence; server restarted)"
                )
            if line is None:
                raise TranslationError("english-nal server exited unexpectedly")
            line = line.strip()
            if line == _END_SENTINEL:
                return judgments
            if line.startswith(_ERROR_PREFIX):
                raise TranslationError(line[len(_ERROR_PREFIX):].strip())
            if not line:
                continue
            try:
                parsed = _json.loads(line)
            except _json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                judgments.append(parsed)

    def translate_sentence(self, text: str) -> List[str]:
        judgments = self.translate_raw(text)
        return [judgment_to_driftscript(j) for j in judgments]

    def translate_sentence_to_narsese(self, text: str) -> List[str]:
        from wiki_driftscript_pipeline import validate_driftscript

        statements = self.translate_sentence(text)
        if not statements:
            return []
        valid, output = validate_driftscript(statements)
        if not valid:
            raise TranslationError(f"DriftScript -> Narsese compilation failed: {output}")
        return [line for line in output.strip().splitlines() if line]
