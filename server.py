"""Zero-dependency local HTTP server & JSON API for ETF Flow & 18 Active ETF PCF Monitor."""

import argparse
import json
import mimetypes
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config import BASE_DIR
from etf_flow_engine import (
    backfill_daily_shares,
    build_20d_intraday_baseline,
    get_daily_flow_summary,
    get_intraday_dashboard_data,
    sample_intraday_once,
)
from pcf_tracker_engine import analyze_pcf, fetch_all_active_pcf
from storage import init_db

STATIC_DIR = BASE_DIR / "static"


def _is_trading_time() -> bool:
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.strftime("%H%M")
    return ("0930" <= hm <= "1131") or ("1300" <= hm <= "1501")


def _auto_sampler_loop(interval_sec: int, stop_event: threading.Event):
    while not stop_event.is_set():
        if _is_trading_time():
            try:
                sample_intraday_once()
            except Exception as e:
                print(f"[auto-sampler] error: {e}", flush=True)
        stop_event.wait(interval_sec)


class MonitorHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[http] {self.address_string()} - {fmt % args}", flush=True)

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path):
        if not path.exists() or not path.is_file():
            self.send_error(404, "Not Found")
            return
        data = path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(path))
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path

        try:
            if path in ("/", "/index.html"):
                return self._send_file(STATIC_DIR / "index.html")
            if path == "/api/health":
                return self._send_json({"ok": True, "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
            if path == "/api/intraday":
                td = qs.get("date", [None])[0]
                return self._send_json(get_intraday_dashboard_data(td))
            if path == "/api/daily":
                return self._send_json(get_daily_flow_summary())
            if path == "/api/pcf":
                curr = qs.get("curr", [None])[0]
                prev = qs.get("prev", [None])[0]
                return self._send_json(analyze_pcf(curr_date=curr, prev_date=prev))
            return self.send_error(404, "Unknown endpoint")
        except Exception as e:
            return self._send_json({"ok": False, "error": str(e)}, status=500)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/action/sample":
                res = sample_intraday_once()
                return self._send_json({"ok": True, "result": res})
            if path == "/api/action/backfill":
                res_b = build_20d_intraday_baseline()
                res_d = backfill_daily_shares(days=65)
                return self._send_json({"ok": True, "baseline": res_b, "daily": res_d})
            if path == "/api/action/pcf_sync":
                res = fetch_all_active_pcf(backfill_szse_days=4)
                return self._send_json({"ok": True, "result": res})
            return self.send_error(404, "Unknown action")
        except Exception as e:
            return self._send_json({"ok": False, "error": str(e)}, status=500)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def run_server(host: str = "127.0.0.1", port: int = 8765, auto_poll: bool = True, poll_sec: int = 30):
    init_db()
    stop_event = threading.Event()
    if auto_poll:
        t = threading.Thread(target=_auto_sampler_loop, args=(poll_sec, stop_event), daemon=True)
        t.start()
    httpd = ReusableThreadingHTTPServer((host, port), MonitorHandler)
    print(f"ETF Flow & 18 Active ETF PCF Monitor running at http://{host}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        httpd.server_close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Local web server for ETF Flow & Active PCF Monitor")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-poll", action="store_true", help="Disable 30s intraday background polling")
    args = p.parse_args()
    run_server(host=args.host, port=args.port, auto_poll=not args.no_poll)
