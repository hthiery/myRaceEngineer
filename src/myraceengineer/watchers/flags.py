"""Flaggen aus SessionFlags von iRacing: was neu ist, wird angesagt, was gilt, steht im Warnband."""

from __future__ import annotations

# (Flagge, Bits nach irsdk_Flags, Einstellung), wichtigste zuerst
FLAGS = (
    ("dq", 0x20000, "black"),
    ("black", 0x10000, "black"),
    ("repair", 0x100000, "black"),
    ("furled", 0x80000, "black"),
    ("red", 0x10, "red"),
    ("yellow", 0x8 | 0x100 | 0x4000 | 0x8000, "yellow"),
    ("checkered", 0x1, "checkered"),
    ("white", 0x2, "white"),
    ("debris", 0x40, "debris"),
    ("blue", 0x20, "blue"),
    ("green", 0x4 | 0x80000000, "green"),
)
OPTIONS = ("green", "yellow", "blue", "white", "checkered", "black", "red", "debris")
_RACE_ONLY = ("white", "green")
_CAUTION = 0x4000 | 0x8000
_LEVEL = {"dq": "red", "black": "red", "repair": "red", "furled": "red", "red": "red", "yellow": "yellow",
          "debris": "yellow", "blue": "blue", "white": "white", "checkered": "white", "green": "green"}
_SHOW_S = {"green": 5.0, "white": 15.0, "checkered": 15.0}  # die übrigen, solange sie gelten
AGAIN_S = 15.0  # flackert eine Flagge, wird sie nicht jedes Mal neu angesagt
CLEAR_S = 2.0  # so lange muss Gelb weg sein


class FlagWatcher:
    def __init__(self) -> None:
        self._bits: int | None = None
        self._now = 0.0
        self._start: dict[str, float] = {}  # gehisste Flaggen: seit wann
        self._said: dict[str, float] = {}
        self._yellow_gone: float | None = None
        self._caution = False

    @property
    def yellow(self) -> bool:
        return "yellow" in self._start

    @property
    def checkered(self) -> bool:
        return bool((self._bits or 0) & 0x1)

    def update(self, now: float, bits: int | None, race: bool, cfg: dict) -> list[str]:
        """Neue Flaggen, die angesagt werden sollen, dazu "clear", wenn Gelb vorbei ist."""
        if bits is None:
            return []
        if now < self._now:  # neue Session
            FlagWatcher.__init__(self)
        first, before = self._bits is None, self._bits or 0
        self._bits, self._now = bits, now
        events: list[str] = []
        for name, mask, option in FLAGS:
            if not bits & mask or name in _RACE_ONLY and not race:
                self._start.pop(name, None)
                continue
            # beim Start kommt zu einer schon gezeigten grünen Flagge das Signal "los" hinzu
            new = name not in self._start or name == "green" and bits & ~before & 0x80000000
            if not new:
                continue
            # was beim ersten Blick schon gilt, ist keine Neuigkeit
            self._start[name] = now - max(_SHOW_S.values()) if first else now
            if first or not cfg[option] or now - self._said.get(name, -AGAIN_S) < AGAIN_S:
                continue
            if name == "green" and self._yellow_gone is not None and not self._caution:
                continue  # nur eine örtliche gelbe Flagge ist weg, siehe "clear"
            self._said[name] = now
            events.append(name)
        if "yellow" in self._start:
            self._yellow_gone, self._caution = now, self._caution or bool(bits & _CAUTION)
        elif self._yellow_gone is not None and now - self._yellow_gone >= CLEAR_S:
            if cfg["yellow"] and not self._caution and "yellow" in self._said:
                events.append("clear")
            self._yellow_gone, self._caution = None, False
        return events

    def alert(self, cfg: dict) -> dict | None:
        """Wichtigste gezeigte Flagge fürs Warnband."""
        for name, _, option in FLAGS:
            since = self._start.get(name)
            if since is not None and cfg[option] and self._now - since < _SHOW_S.get(name, 1e9):
                return {"kind": f"flag_{name}", "level": _LEVEL[name]}
        return None
