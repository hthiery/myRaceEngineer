"""Letzte Meldungen der Anwendung im Arbeitsspeicher, für die Entwickler-Seite."""

from __future__ import annotations

import sys
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

LINES: deque[dict] = deque(maxlen=500)


class Tee:
    """Schreibt weiter in die ursprüngliche Ausgabe und merkt sich ganze Zeilen."""

    def __init__(self, stream) -> None:
        self._stream = stream
        self._rest = ""

    def write(self, text: str) -> int:
        self._stream.write(text)
        *lines, self._rest = (self._rest + text).split("\n")
        LINES.extend({"time": time.time(), "text": line} for line in lines if line.strip())
        return len(text)

    def __getattr__(self, name: str):
        return getattr(self._stream, name)


@contextmanager
def captured() -> Iterator[None]:
    out, err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = Tee(out), Tee(err)
    try:
        yield
    finally:
        sys.stdout, sys.stderr = out, err
