"""Webserver für Dashboard und Entwickler-Seite."""

from __future__ import annotations

import os
from http.server import ThreadingHTTPServer


class WebServer(ThreadingHTTPServer):
    """Belegte Ports werden abgelehnt, auch unter Windows.

    SO_REUSEADDR erlaubt unter Linux nur den schnellen Neustart. Unter Windows lässt es zwei Programme denselben Port
    öffnen, und Anfragen landen beim falschen; für den Neustart ist es dort nicht nötig.
    """
    allow_reuse_address = os.name != "nt"
    daemon_threads = True
