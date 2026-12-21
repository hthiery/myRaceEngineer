"""Gemeinsame Schnittstelle aller Telemetriequellen."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from myraceengineer.telemetry.models import SessionInfo, TelemetrySample


class TelemetrySource(Protocol):
    def connect(self) -> bool:
        """Verbindung herstellen. False, wenn (noch) keine Daten verfügbar sind."""

    def session_info(self) -> SessionInfo:
        """Strecke, Auto usw. Erst nach connect() gültig."""

    def samples(self) -> Iterator[TelemetrySample]:
        """Liefert Messpunkte, bis die Quelle endet oder die Verbindung abbricht."""

    def close(self) -> None:
        """Ressourcen freigeben."""
