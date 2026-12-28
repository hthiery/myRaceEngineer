"""Kleiner MQTT-Broker für die Tests: 3.1.1, QoS 0, Anmeldung mit Passwort. Verteilt Nachrichten an alle, die das Thema abonniert haben."""

import socket
import struct
import threading


def _length(n):
    out = bytearray()
    while True:
        n, digit = divmod(n, 128)
        out.append(digit | (0x80 if n else 0))
        if not n:
            return bytes(out)


class Broker:
    def __init__(self, password=None, wrap=lambda sock: sock, readable=True):
        self.password, self.wrap, self.readable = password, wrap, readable
        self.messages = []  # (Thema, Inhalt)
        self.logins = []
        self.retained = {}  # Thema -> Inhalt; bekommt, wer es später abonniert
        self._clients, self._lock = {}, threading.Lock()
        self._wills = {}  # Verbindung -> letzte Nachricht, wenn sie ohne Abmeldung endet
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                sock, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        try:
            sock = self.wrap(sock)
            with sock, sock.makefile("rb") as f:
                while head := f.read(1):
                    size = shift = 0
                    while True:
                        digit = f.read(1)[0]
                        size |= (digit & 0x7F) << shift
                        shift += 7
                        if not digit & 0x80:
                            break
                    self._handle(sock, head[0] >> 4, f.read(size), head[0] & 1)
        except (OSError, IndexError):
            pass
        finally:
            with self._lock:
                self._clients.pop(sock, None)
                will = self._wills.pop(sock, None)
            if will:
                self._spread(*will)

    def _spread(self, topic, content):
        self.messages.append((topic, content))
        body = struct.pack("!H", len(topic)) + topic.encode() + content
        with self._lock:
            for other, topics in self._clients.items():
                if topic in topics:
                    try:
                        other.sendall(b"\x30" + _length(len(body)) + body)
                    except OSError:  # gerade getrennt
                        pass

    def _handle(self, sock, kind, body, retain=0):
        if kind == 1:  # CONNECT: Name, Stufe, Schalter, Keepalive, dann Kennung, Benutzer, Passwort
            fields, at = [], 10
            while at < len(body):
                n = struct.unpack_from("!H", body, at)[0]
                fields.append(body[at + 2:at + 2 + n].decode())
                at += 2 + n
            self.logins.append(fields)
            if body[7] & 0x04:
                self._wills[sock] = fields[1], fields[2].encode()
            ok = self.password is None or fields[-1] == self.password
            sock.sendall(bytes([0x20, 2, 0, 0 if ok else 5]))
            if not ok:
                sock.close()
        elif kind == 8:  # SUBSCRIBE
            topics, at = [], 2
            while at < len(body):
                n = struct.unpack_from("!H", body, at)[0]
                topics.append(body[at + 2:at + 2 + n].decode())
                at += 3 + n
            with self._lock:
                self._clients[sock] = topics if self.readable else []
            sock.sendall(bytes([0x90, 2 + len(topics)]) + body[:2] + bytes([0 if self.readable else 0x80] * len(topics)))
            for topic in topics:
                if self.readable and topic in self.retained:
                    content = struct.pack("!H", len(topic)) + topic.encode() + self.retained[topic]
                    sock.sendall(b"\x31" + _length(len(content)) + content)
        elif kind == 3:  # PUBLISH
            n = struct.unpack_from("!H", body)[0]
            if retain:
                self.retained[body[2:2 + n].decode()] = body[2 + n:]
            self._spread(body[2:2 + n].decode(), body[2 + n:])
        elif kind == 14:  # DISCONNECT: ordentlich beendet
            self._wills.pop(sock, None)
        elif kind == 12:  # PINGREQ
            sock.sendall(b"\xd0\x00")

    def drop(self):
        """Alle Verbindungen abreißen lassen."""
        with self._lock:
            socks, self._clients = list(self._clients), {}
        for sock in socks:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:  # der Client war schneller
                pass

    def close(self):
        try:
            self._server.shutdown(socket.SHUT_RDWR)  # weckt accept(); sonst nähme der Port unter Linux noch eine Verbindung an
        except OSError:  # unter Windows genügt close()
            pass
        self._server.close()
        self.drop()
