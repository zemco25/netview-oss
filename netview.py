"""NetView OSS candidate: local, read-only RouterOS monitoring."""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
HISTORY_LIMIT = 180
COMMANDS = (
    "/system resource print",
    "/interface print stats-detail without-paging",
)

def parse_memory(value):
    match = re.fullmatch(r"([\d.]+)\s*([KMGT]?)i?B", value.strip(), re.I)
    if not match:
        raise ValueError("Invalid memory value")
    return float(match[1]) * 1024 ** (" KMGT".index(match[2].upper()) if match[2] else 0)

def parse_resources(raw):
    fields = dict(re.findall(r"(?m)^\s*([\w-]+):\s*([^\n\r]+)", raw))
    total = parse_memory(fields["total-memory"])
    free = parse_memory(fields["free-memory"])
    cpu = int(fields["cpu-load"].strip().rstrip("%"))
    if not 0 <= cpu <= 100 or not 0 <= free <= total or total <= 0:
        raise ValueError("Invalid resource counters")
    return {"cpu": cpu, "ram": round(100 * (1 - free / total), 1),
            "uptime": fields.get("uptime", "").strip(),
            "model": fields.get("board-name", "").strip(),
            "version": fields.get("version", "").strip()}

def parse_interfaces(raw):
    # RouterOS groups decimal counters with spaces.
    raw = re.sub(r"(?<=\d)[ \xa0]+(?=\d{3}(?:\s|$))", "", raw)
    rows = {}
    for chunk in re.split(r"(?m)^\s*\d+\s+", raw)[1:]:
        fields = {k: v.strip('"') for k, v in re.findall(r'([\w-]+)=("[^"]*"|[^\s]+)', chunk)}
        if "name" in fields:
            rows[fields["name"]] = {k: int(v) for k, v in fields.items() if v.isdigit()}
    return rows

def calculate_rates(before, after, seconds):
    if before is None or seconds <= 0:
        return [None, None]
    result = []
    for key in ("rx-byte", "tx-byte"):
        a, b = before.get(key), after.get(key)
        result.append(round((b-a)*8/seconds/1e6, 3) if a is not None and b is not None and b >= a else None)
    return result

def read_command(client, command):
    if command not in COMMANDS:
        raise ValueError("Command not allowed")
    _, out, err = client.exec_command(command, timeout=10)
    data = out.read(262144).decode("utf8", "replace")
    if err.read(8192) or out.channel.recv_exit_status() != 0:
        raise RuntimeError("RouterOS query failed")
    return data

def load_config(path):
    doc = json.loads(Path(path).read_text(encoding="utf8"))
    interval = doc.get("interval_seconds", 30)
    if not isinstance(interval, int) or not 15 <= interval <= 900:
        raise ValueError("interval_seconds must be 15–900")
    routers = doc.get("routers", [])
    if not isinstance(routers, list) or not 1 <= len(routers) <= 100:
        raise ValueError("Configure 1–100 routers")
    names = set()
    for item in routers:
        for key in ("name", "host", "username", "private_key", "known_hosts", "interface"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError("Missing router field: " + key)
        if item["name"] in names:
            raise ValueError("Duplicate router name")
        names.add(item["name"])
        port = item.get("port", 22)
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("Invalid SSH port")
    return interval, routers

class Monitor:
    def __init__(self, routers, interval, demo=False):
        self.routers = routers
        self.interval = interval
        self.demo = demo
        self.history = {r["name"]: deque(maxlen=HISTORY_LIMIT) for r in routers}
        self.current = {}
        self.previous = {}
        self.retry_at = {}
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def collect(self, router):
        name = router["name"]
        now = time.time()
        if self.demo:
            phase = now / 20 + router["phase"]
            return {"time": now, "cpu": round(22 + 12 * math.sin(phase)),
                    "ram": round(40 + 15 * math.sin(phase/3), 1),
                    "rx_mbps": round(4 + 3 * math.sin(phase/2), 2),
                    "tx_mbps": round(2 + math.cos(phase), 2),
                    "uptime": "Demo", "model": "Simulated", "version": "Demo"}
        import paramiko
        with paramiko.SSHClient() as client:
            # Explicit, independently verified known_hosts only. Never accept new keys automatically.
            client.load_host_keys(str(Path(router["known_hosts"]).expanduser()))
            client.set_missing_host_key_policy(paramiko.RejectPolicy())
            client.connect(router["host"], port=router.get("port", 22),
                           username=router["username"],
                           key_filename=str(Path(router["private_key"]).expanduser()),
                           allow_agent=False, look_for_keys=False, timeout=8,
                           banner_timeout=8, auth_timeout=8)
            data = parse_resources(read_command(client, COMMANDS[0]))
            counters = parse_interfaces(read_command(client, COMMANDS[1])).get(router["interface"])
            if counters is None:
                raise ValueError("Configured interface not found")
        old_time, old_counters = self.previous.get(name, (now, None))
        self.previous[name] = (now, counters)
        rx, tx = calculate_rates(old_counters, counters, now - old_time)
        return {**data, "time": now, "rx_mbps": rx, "tx_mbps": tx}

    def poll(self, router):
        name = router["name"]
        if time.time() < self.retry_at.get(name, 0):
            return
        try:
            sample = self.collect(router)
            with self.lock:
                self.current[name] = {"sample": sample, "error": None}
                self.history[name].append(sample)
            self.retry_at.pop(name, None)
        except Exception as exc:
            error = type(exc).__name__
            # Never expose credentials, host secrets, raw errors or log content in the UI.
            if error in ("AuthenticationException", "BadHostKeyException", "PasswordRequiredException", "SSHException"):
                self.retry_at[name] = time.time() + 900
            with self.lock:
                self.current.setdefault(name, {"sample": None})["error"] = error

    def loop(self):
        with ThreadPoolExecutor(max_workers=min(4, len(self.routers))) as pool:
            while not self.stop.is_set():
                list(pool.map(self.poll, self.routers))
                self.stop.wait(self.interval)

    def state(self):
        with self.lock:
            return {"demo": self.demo, "interval": self.interval,
                    "routers": [{"name": r["name"], **self.current.get(r["name"], {"sample": None, "error": None}),
                                 "history": list(self.history[r["name"]])}
                                for r in self.routers]}

def serve(monitor, port):
    html = (ROOT / "index.html").read_bytes()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            # Local-only dashboard; no external web origins or state-changing routes.
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.send_error(403)
                return
            path = urlsplit(self.path).path
            if path == "/":
                body, content_type = html, "text/html; charset=utf-8"
            elif path == "/state":
                body, content_type = json.dumps(monitor.state(), allow_nan=False).encode(), "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    worker = threading.Thread(target=monitor.loop, daemon=True)
    worker.start()
    print(f"NetView: http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop.set()
        server.server_close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="Private local router JSON configuration; omit for demo")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Use a port between 1024 and 65535")
    demo = args.config is None
    if demo:
        interval, routers = 3, [{"name": f"Demo router {i+1}", "phase": i * 2} for i in range(3)]
    else:
        interval, routers = load_config(args.config)
    serve(Monitor(routers, interval, demo), args.port)

if __name__ == "__main__":
    main()
