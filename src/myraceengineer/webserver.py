"""Webserver für Dashboard und Entwickler-Seite."""

from __future__ import annotations

import os
import sys
from http.server import ThreadingHTTPServer


class WebServer(ThreadingHTTPServer):
    """Belegte Ports werden abgelehnt, auch unter Windows.

    SO_REUSEADDR erlaubt unter Linux nur den schnellen Neustart. Unter Windows lässt es zwei Programme denselben Port
    öffnen, und Anfragen landen beim falschen; für den Neustart ist es dort nicht nötig.
    """
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        """Wer die Seite schließt oder neu lädt, bricht Verbindungen ab: kein Fehler fürs Protokoll."""
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)
