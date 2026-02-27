"""TCP socket client for communicating with the QGIS Auto plugin."""

import json
import socket


class QgisClient:
    def __init__(self, host="localhost", port=9876, timeout=30):
        self.host = host
        self.port = port
        self.timeout = timeout

    def send(self, command_type: str, params: dict | None = None) -> dict:
        """Send a command and return the parsed JSON response."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect((self.host, self.port))
            payload = json.dumps(
                {"type": command_type, "params": params or {}},
                ensure_ascii=False,
            )
            sock.sendall(payload.encode("utf-8"))

            # receive response
            buf = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                try:
                    return json.loads(buf.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
            # if we got here without valid json, try once more
            if buf:
                return json.loads(buf.decode("utf-8"))
            raise RuntimeError("Connection closed without response")
        finally:
            sock.close()
