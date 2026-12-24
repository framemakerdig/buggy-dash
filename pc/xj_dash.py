"""XJ Dash: a live gauge cluster in the browser, fed by the Arduino bridge. It logs while it shows.

    python3 xj_dash.py                 finds the Nano, opens http://127.0.0.1:8077 in the browser
    python3 xj_dash.py --port DEMO     the simulated Jeep, to try it without the car
    python3 xj_dash.py --speed-scale 0.5   halve the speed reading (it reads double on the test car)

Everything runs on this laptop: no internet needed, nothing leaves the machine. Readings are logged to
pc/logs/xj_<date>.csv exactly like `xj_scan.py --cli auto`; the Mark button adds a line to
pc/logs/xj_<date>_marks.csv. Read-only: it never erases codes or changes anything in the computer.
Ctrl+C here stops it.
"""

import argparse
import csv
import datetime
import http.server
import json
import os
from collections import deque
import threading
import time
import webbrowser

from sensors import oil_psi, trans_f
from xj_protocol import PARAMS_BY_PID, LinkError, describe_code
from xj_scan import CsvLog, connect

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "dash", "index.html")

# Three speeds. Every row: what moves fast. One per row from MEDIUM (each every ~3 s), one per row
# from SLOW (each every ~10 s). A parameter that never answers is dropped after a few tries.
FAST = [0x11, 0x0B, 0x02, 0x15, 0x07]
RPM_PID = 0x11
RPM_EVERY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rpm_every.txt")
RPM_STREAM_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rpm_stream.txt")
TRACE_KEEP = 1500       # last bytes sent and received, printed when the computer stops answering
RECONNECT_AFTER = 8     # rounds with no answer at all (about 5 s) before a fresh connection
MEDIUM = [0x05, 0x1B, 0x0A, 0x0E, 0x0C]
SLOW = [0x24, 0x09, 0x0F, 0x45, 0x0D, 0x12, 0x2D, 0x06, 0x1C, 0x40, 0x13, 0x1E, 0x1F, 0x41]
KEYS = {0x11: "rpm", 0x0B: "map", 0x02: "o2", 0x15: "spark", 0x07: "tps",
        0x05: "ect", 0x1B: "iat", 0x0A: "bat", 0x0E: "trim", 0x0C: "iac",
        0x24: "bat_target", 0x09: "knock_v", 0x0F: "baro", 0x45: "vacuum", 0x0D: "idle_trim",
        0x12: "sync", 0x2D: "ambient", 0x06: "ect_v", 0x1C: "iat_v", 0x40: "map_v",
        0x13: "cycles1", 0x1E: "cycles2", 0x1F: "cycles3", 0x41: "mph"}
GIVE_UP_AFTER = 3   # misses in a row, while the computer answers other readings
SENSOR_LOG_EVERY = 1   # seconds between rows in the drive log's _sensors.csv (oil pressure, trans temp)
SENSOR_STALE = 1.5     # a sensor frame older than this (Nano not sending) counts as no reading


class Poller(threading.Thread):
    """Owns the serial link. Reconnects when the Nano is unplugged; keeps trying when the key is off."""

    def __init__(self, port, speed_scale):
        super().__init__(daemon=True)
        self.port = port
        self.speed_scale = speed_scale
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.stopping = False
        self.log = None
        self.marks_path = None
        self.state = {"status": "connecting", "message": "Looking for the Nano…", "values": {},
                      "stamp": {}, "codes": None, "log": None, "log_started": None,
                      "demo": port.upper().startswith("DEMO"), "unsupported": [], "seq": 0,
                      "sensors": {}}   # sensor name -> problem ("NO SENSOR", "SHORTED") when the Nano reports one
        self.misses = {}
        self.sensor_log_t = 0

    def _set(self, **kw):
        with self.cond:
            self.state.update(kw)
            self.state["seq"] += 1
            self.cond.notify_all()

    def snapshot(self, after_seq, timeout):
        with self.cond:
            if self.state["seq"] <= after_seq:
                self.cond.wait(timeout)
            return json.loads(json.dumps(self.state))

    def _info(self, text):
        print(text, flush=True)

    def run(self):
        while not self.stopping:
            try:
                link = connect(self.port, True, "auto", self._info)
            except (LinkError, OSError) as e:
                self._set(status="no_bridge", message=str(e))
                time.sleep(3)
                continue
            try:
                self._read_codes(link)
                self._poll(link)
            except OSError as e:          # Nano unplugged or the port went away
                self._set(status="no_bridge", message=f"Lost the Nano: {e}")
            finally:
                try:
                    link.close()
                except OSError:
                    pass
            time.sleep(1)

    def _read_codes(self, link):
        try:
            codes, ok, _ = link.read_codes()
            self._set(codes={"ok": ok, "list": [{"code": f"{c:02X}", "text": describe_code(c)} for c in codes]})
        except LinkError:
            pass  # key off: tried again on the next connection

    def _poll(self, link):
        turn = 0
        misses = 0
        try:
            rpm_every = int(open(RPM_EVERY_FILE).read().strip())
        except (OSError, ValueError):
            rpm_every = 0
        # rpm_stream.txt "<ms> <n>": listen to the rpm stream for <ms>, then read <n> other values, repeat.
        try:
            ms, stream_n = (int(x) for x in open(RPM_STREAM_FILE).read().split())
            stream_s = ms / 1000
        except (OSError, ValueError):
            stream_s, stream_n = 0, 6
        print(f"rpm_every = {rpm_every}, rpm stream = {stream_s} s then {stream_n} values", flush=True)
        self.trace = deque(maxlen=TRACE_KEEP)
        link.on_raw = lambda what: self.trace.append((time.monotonic(), what))
        while not self.stopping:
            dropped = set(self.state["unsupported_ids"]) if "unsupported_ids" in self.state else set()
            med = [p for p in MEDIUM if p not in dropped]
            slow = [p for p in SLOW if p not in dropped]
            batch = [p for p in FAST if p not in dropped]
            batch += [med[turn % len(med)]] if med else []
            batch += [slow[turn % len(slow)]] if slow else []
            turn += 1
            if rpm_every and RPM_PID not in dropped:   # test setting: rpm again before every n other values
                others, batch = [p for p in batch if p != RPM_PID], []
                for i, p in enumerate(others):
                    batch += [RPM_PID, p] if i % rpm_every == 0 else [p]
            if stream_s and RPM_PID not in dropped:
                batch = [p for p in batch if p != RPM_PID]
            else:
                stream_s = 0
            values, failed, errors = {}, [], []
            for i, pid in enumerate(batch):
                try:
                    if stream_s and i % stream_n == 0:
                        values[RPM_PID] = link.stream_param(RPM_PID, stream_s, self._live_rpm)
                    values[pid] = link.read_param(pid)
                except LinkError as e:
                    failed.append(pid)
                    errors.append(f"{pid:02X}: {e}")
                    continue
                if pid == RPM_PID and rpm_every:
                    with self.cond:
                        self.state["values"]["rpm"] = values[pid]
                        self.state["stamp"]["rpm"] = time.time()
                        self.state["seq"] += 1
                        self.cond.notify_all()
            if not values and misses == 0:       # the first round with no answer at all: keep the evidence
                print("TRACE no answer; asked " + " ".join(f"{p:02X}" for p in batch), flush=True)
                print("TRACE errors: " + " | ".join(errors), flush=True)
                t_end = self.trace[-1][0] if self.trace else 0
                ev = [f"{(t - t_end) * 1000:.0f}:{what}" for t, what in self.trace]
                for i in range(0, len(ev), 40):
                    print("TRACE " + "  ".join(ev[i:i + 40]), flush=True)
            if not values:
                misses += 1
                if misses == 2:
                    print("No answer from the engine computer", flush=True)
                if misses >= RECONNECT_AFTER:
                    # Dec 20: a stuck link stayed on NO SIGNAL until the dash was restarted, and a fresh
                    # connection fixed it at once, so start a fresh one ourselves.
                    print("Still no answer: reconnecting to the Nano", flush=True)
                    return
                if misses >= 2:
                    self._set(status="no_signal", message="The Nano is fine, but the engine computer "
                              "isn't answering. Key ON? Wires in?")
                self._sensors(link)
                time.sleep(0.5)
                if self.state["codes"] is None:
                    self._read_codes(link)
                continue
            if misses >= 2:
                print("Engine computer answering again", flush=True)
            misses = 0
            for pid in values:
                self.misses[pid] = 0
            for pid in set(failed) - set(values):   # the computer is answering, so this one just isn't supported
                self.misses[pid] = self.misses.get(pid, 0) + 1
                if self.misses[pid] >= GIVE_UP_AFTER and pid not in dropped:
                    with self.cond:
                        self.state.setdefault("unsupported_ids", []).append(pid)
                        self.state["unsupported"].append(PARAMS_BY_PID[pid].name)
                    print(f"Not answered by this computer, skipping: {PARAMS_BY_PID[pid].name}", flush=True)
            if 0x41 in values:
                values[0x41] = round(values[0x41] * self.speed_scale, 1)
            if self.log is None:
                self.log = CsvLog(FAST + MEDIUM + SLOW)
                self.marks_path = self.log.path[:-4] + "_marks.csv"
                print(f"Logging to {self.log.path}", flush=True)
            self.log.write(values)
            now = time.time()
            with self.cond:
                for pid, v in values.items():
                    self.state["values"][KEYS[pid]] = v
                    self.state["stamp"][KEYS[pid]] = now
                self.state.update(status="live", message="",
                                  log=os.path.basename(self.log.path),
                                  log_started=self.state["log_started"] or now)
                self.state["seq"] += 1
                self.cond.notify_all()
            self._sensors(link)

    def _live_rpm(self, rpm):
        with self.cond:
            if self.state["values"].get("rpm") != rpm:
                self.state["seq"] += 1
            self.state["values"]["rpm"] = rpm
            self.state["stamp"]["rpm"] = time.time()
            self.cond.notify_all()

    def _sensors(self, link):
        """Oil pressure and trans temp from the Nano's own inputs (bridge 1.1); logged once a second."""
        got = link.poll_sensors() if getattr(link, "framed", False) else None
        if not got or time.monotonic() - got[2] > SENSOR_STALE:
            return
        now = time.time()
        oil, oil_problem = oil_psi(got[0])
        trans, trans_problem = trans_f(got[1])
        with self.cond:
            for key, value in (("oil", oil), ("trans", trans)):
                if value is not None:
                    self.state["values"][key] = value
                    self.state["stamp"][key] = now
            self.state["sensors"] = {"oil": oil_problem, "trans": trans_problem, "t": now}
            self.state["seq"] += 1
            self.cond.notify_all()
        if self.marks_path and now - self.sensor_log_t >= SENSOR_LOG_EVERY:
            self.sensor_log_t = now
            path = self.marks_path[:-len("_marks.csv")] + "_sensors.csv"
            try:
                new = not os.path.exists(path)
                with open(path, "a", encoding="utf-8") as f:
                    if new:
                        f.write("time,oil_psi,trans_f,oil_raw,trans_raw\n")
                    f.write(f"{datetime.datetime.now().strftime('%H:%M:%S')},"
                            f"{'' if oil is None else oil},{'' if trans is None else trans},{got[0]},{got[1]}\n")
            except OSError:
                pass

    def mark(self, note):
        if not self.marks_path:
            return None
        with self.lock:
            values = dict(self.state["values"])
        new = not os.path.exists(self.marks_path)
        with open(self.marks_path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "elapsed_s", "note", "coolant_f", "rpm", "mph", "oil_psi", "trans_f"])
            elapsed = time.monotonic() - self.log.t0
            w.writerow([datetime.datetime.now().isoformat(timespec="seconds"), f"{elapsed:.1f}", note,
                        values.get("ect", ""), values.get("rpm", ""), values.get("mph", ""),
                        values.get("oil", ""), values.get("trans", "")])
        return os.path.basename(self.marks_path)

    def close(self):
        self.stopping = True
        if self.log:
            self.log.close()
            print(f"Saved {self.log.path}")


def make_handler(poller):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(PAGE, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                seq = -1
                try:
                    while not poller.stopping:
                        snap = poller.snapshot(seq, 2.0)
                        seq = snap["seq"]
                        snap["server_time"] = time.time()
                        self.wfile.write(f"data: {json.dumps(snap)}\n\n".encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/mark":
                return self.send_error(404)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                note = json.loads(self.rfile.read(length) or b"{}").get("note", "")
            except ValueError:
                note = ""
            saved = poller.mark(str(note)[:200])
            body = json.dumps({"saved": saved}).encode()
            self.send_response(200 if saved else 409)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="auto", help="serial port, 'auto' (default) or DEMO")
    ap.add_argument("--http", type=int, default=8077, help="web page port (default 8077)")
    ap.add_argument("--speed-scale", type=float, default=1.0, help="multiply the speed reading (0.5 halves it)")
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    args = ap.parse_args()

    poller = Poller(args.port, args.speed_scale)
    poller.start()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.http), make_handler(poller))
    server.daemon_threads = True
    url = f"http://127.0.0.1:{args.http}/"
    print(f"XJ Dash on {url}  (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(0.8, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        poller.close()
        server.server_close()


if __name__ == "__main__":
    main()
