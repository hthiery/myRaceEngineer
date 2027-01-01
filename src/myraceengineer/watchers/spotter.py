"""Spotter: wer gerade neben dir fährt. iRacing meldet das selbst (CarLeftRight, nur Autos auf gleicher Höhe)."""

from __future__ import annotations

# irsdk_CarLeftRight: 0 = aus, 1 = frei
_SIDES = {2: "left", 3: "right", 4: "both", 5: "left2", 6: "right2"}
APPEAR_S = 0.15  # so lange muss jemand neben dir sein, bevor es angesagt wird
CLEAR_S = 0.4  # so lange muss frei sein: ein Flackern soll dich nicht zum Einlenken verleiten
MIN_SPEED = 8.0  # m/s; langsamer (Startaufstellung, Dreher) bleibt der Spotter still


class Spotter:
    def __init__(self) -> None:
        self.side: str | None = None  # sofort, für die Anzeige
        self._said: str | None = None  # zuletzt angesagte Lage
        self._since = 0.0
        self._last_said = 0.0

    def update(self, now: float, code: int | None, active: bool, cfg: dict) -> list[str]:
        """active: fahrend und nicht in der Boxengasse. Liefert die Ansage, z. B. "left", "clear" oder "still_left"."""
        side = _SIDES.get(code) if active and code is not None else None
        if now < self._since:  # neue Session
            Spotter.__init__(self)
        if side != self.side:
            self.side, self._since = side, now
        if not active:
            self._said = None  # in der Boxengasse kein "Frei" mehr
            return []
        if side == self._said:
            if side and cfg["repeat_s"] and now - self._last_said >= cfg["repeat_s"]:
                self._last_said = now
                return [f"still_{side[:5].rstrip('2')}"]
            return []
        if now - self._since < (APPEAR_S if side and not (self._said == "both") else CLEAR_S):
            return []
        before, self._said, self._last_said = self._said, side, now
        if side is None:
            return ["clear"] if cfg["clear"] else []
        if before == "both" and side in ("left", "right"):
            return [f"clear_{'right' if side == 'left' else 'left'}"] if cfg["clear"] else []
        if before == f"{side}2":
            return []
        return [side]
