#!/usr/bin/env python3
"""Serve local-emar.html on private LAN/Wi-Fi addresses only (RFC1918).

Binds to 10.0.0.0/8, 172.16.0.0/12, and 192.168.0.0/16. It does not bind 0.0.0.0
or a public address. Loopback is included so the host computer can open the app.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "local-emar.html"
DATA = ROOT / "emar-data.json"
BACKUP = ROOT / "emar-data-backup.json"
SNAPDIR = ROOT / "backups"


def is_private_lan(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    return addr.version == 4 and (
        addr in ipaddress.ip_network("10.0.0.0/8")
        or addr in ipaddress.ip_network("172.16.0.0/12")
        or addr in ipaddress.ip_network("192.168.0.0/16")
    )


def local_private_ips() -> list[str]:
    found = set()
    hostname = socket.gethostname()
    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if is_private_lan(ip):
                found.add(ip)
    except socket.gaierror:
        pass
    # UDP connect does not send packets; it reveals the outbound interface address.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if is_private_lan(ip):
            found.add(ip)
    except OSError:
        pass
    found.add("127.0.0.1")
    return sorted(found)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def prune_backups(days: int = 7) -> None:
    if not SNAPDIR.exists():
        return
    cutoff = datetime.now() - timedelta(days=days)
    for item in SNAPDIR.glob("emar-backup-*.json"):
        if datetime.fromtimestamp(item.stat().st_mtime) < cutoff:
            item.unlink()


def save_redundant(text: str) -> None:
    json.loads(text)
    atomic_write(DATA, text)
    atomic_write(BACKUP, text)
    SNAPDIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    atomic_write(SNAPDIR / f"emar-backup-{stamp}.json", text)
    prune_backups(7)


def read_data() -> str:
    for path in (DATA, BACKUP):
        if path.exists():
            text = path.read_text(encoding="utf-8")
            if text.strip():
                try:
                    json.loads(text)
                    return text
                except json.JSONDecodeError:
                    continue
    return ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys_stderr = __import__("sys").stderr
        sys_stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/local-emar.html"):
            self._send(200, HTML.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/load":
            self._send(200, read_data().encode("utf-8"), "application/json; charset=utf-8")
        else:
            self._send(404, b"Not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/api/save":
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        length = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(length).decode("utf-8")
        try:
            save_redundant(body)
        except Exception:
            self._send(400, b'{"ok":false}', "application/json")
            return
        self._send(200, b'{"ok":true}', "application/json")


def main() -> int:
    parser = argparse.ArgumentParser(description="LAN-only local eMAR server")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="", help="Optional private LAN IPv4 address")
    args = parser.parse_args()
    if not HTML.exists():
        print("local-emar.html was not found next to the server-sync folder.")
        return 1
    addresses = local_private_ips()
    if args.bind:
        if not is_private_lan(args.bind):
            print("Refusing to bind a non-private address.")
            return 1
        addresses = [args.bind]
    servers = []
    for ip in addresses:
        try:
            httpd = ThreadingHTTPServer((ip, args.port), Handler)
        except OSError as exc:
            print(f"Could not bind {ip}:{args.port}: {exc}")
            continue
        servers.append((ip, httpd))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        print(f"Local eMAR LAN server: http://{ip}:{args.port}/")
    if not servers:
        print("No private LAN address could be bound.")
        return 1
    print("Bound only to private LAN/Wi-Fi or loopback addresses. Press Ctrl+C to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        for _, httpd in servers:
            httpd.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
