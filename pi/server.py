#!/usr/bin/env python3
"""
Networked Reaction Game - Raspberry Pi server
Arduino + Raspberry Pi latency project

TIMING RULE: every official time is measured on the Pi with ONE
clock (time.perf_counter_ns). We never compare browser or Arduino timestamps.

  measured  = t_press_received_on_Pi - t_GO_dispatched_by_Pi
            = downlink delay + human reaction + uplink delay
  RTT       = t_pong_received_on_Pi - t_ping_dispatched_by_Pi
            = downlink delay + uplink delay          (same channel, same clock)
  reaction ~= measured - RTT                         (lag compensation)

Each channel (USB serial to the Arduino, WebSocket to the browser) has its own
RTT, measured continuously, and each player is compensated with the RTT of
the channel they use.

Run:
    python3 server.py --serial /dev/ttyACM0
    open http://<pi-ip>:8080/            -> remote player (phone)
    open http://<pi-ip>:8080/dashboard   -> control panel + results
"""
import argparse
import asyncio
import csv
import json
import random
import socket
import statistics
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import serial
from aiohttp import WSMsgType, web

BASE = Path(__file__).parent
STATIC = BASE / "static"


def now_ns() -> int:
    return time.perf_counter_ns()


def ms(ns):
    return None if ns is None else ns / 1e6


# --------------------------------------------------------------------------
# USB serial link to the Arduino (115200 baud)
# --------------------------------------------------------------------------
class SerialLink:
    def __init__(self, port: str, baud: int, loop, on_line):
        self.port, self.baud = port, baud
        self.loop = loop
        self.on_line = on_line
        self.lock = threading.Lock()
        self.ser = None
        self._open()
        threading.Thread(target=self._reader, daemon=True).start()

    def _open(self):
        """Open (or re-open) the port. Returns True on success."""
        try:
            ser = serial.Serial(self.port, self.baud, timeout=0.1)
            time.sleep(2)                # the UNO resets when the port is opened
            ser.reset_input_buffer()
            self.ser = ser
            print("Serial connected:", self.port)
            return True
        except (serial.SerialException, OSError) as e:
            self.ser = None
            print("Serial not available:", e)
            return False

    def _drop(self, err):
        print("Serial error (cable unplugged?):", err)
        try:
            if self.ser:
                self.ser.close()
        except Exception:
            pass
        self.ser = None

    def _reader(self):
        buf = b""
        while True:
            if self.ser is None:         # disconnected: retry every second
                time.sleep(1)
                with self.lock:
                    if self.ser is None:
                        self._open()
                buf = b""
                continue
            try:
                data = self.ser.read(self.ser.in_waiting or 1)
            except (serial.SerialException, OSError, TypeError) as e:
                with self.lock:
                    self._drop(e)
                continue
            t = now_ns()                 # arrival time, taken right after the read returns
            if not data:
                continue
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode(errors="ignore").strip()
                if text:
                    self.loop.call_soon_threadsafe(self.on_line, text, t)

    def send(self, ch: str) -> int:
        """Write one command char; returns the dispatch time (after write returns)."""
        with self.lock:
            if self.ser is None:
                return now_ns()          # Arduino disconnected: keep the server alive
            try:
                self.ser.write(ch.encode())
            except (serial.SerialException, OSError) as e:
                self._drop(e)
            return now_ns()


# --------------------------------------------------------------------------
# RTT tracker for one channel
# --------------------------------------------------------------------------
class RttTracker:
    def __init__(self, size=10):
        self.samples = deque(maxlen=size)

    def add(self, rtt_ns: int):
        self.samples.append(rtt_ns)

    def median_ns(self):
        return statistics.median(self.samples) if self.samples else None

    def jitter_ns(self):
        return statistics.pstdev(self.samples) if len(self.samples) >= 2 else None

    def summary(self):
        return {"median_ms": ms(self.median_ns()), "jitter_ms": ms(self.jitter_ns()),
                "n": len(self.samples)}


# --------------------------------------------------------------------------
# Game
# --------------------------------------------------------------------------
PLAYER_NAMES = {
    "A": {"p1": "Button (Arduino)", "p2": "Touch (Arduino)"},
    "B": {"p1": "Local (Arduino)", "p2": "Remote (Web)"},
}

CSV_FIELDS = [
    "time", "round", "mode", "label", "compensation", "winner", "reason",
    "p1_name", "p1_channel", "p1_measured_ms", "p1_rtt_ms", "p1_comp_ms", "p1_arduino_ms", "p1_foul",
    "p2_name", "p2_channel", "p2_measured_ms", "p2_rtt_ms", "p2_comp_ms", "p2_arduino_ms", "p2_foul",
    "serial_rtt_ms", "serial_jitter_ms", "ws_rtt_ms", "ws_jitter_ms",
]


class Game:
    def __init__(self, args):
        self.args = args
        self.mode = "B"                  # "A" = both players on Arduino, "B" = Arduino vs Web
        self.compensation = True
        self.label = "wifi"              # network condition tag written to the CSV
        self.state = "idle"              # idle -> waiting -> go -> idle
        self.round_no = 0
        self.cur = None
        self.done = None
        self.scores = {"A": {"p1": 0, "p2": 0}, "B": {"p1": 0, "p2": 0}}
        self.history = deque(maxlen=20)

        self.serial = None
        self.serial_rtt = RttTracker()
        self.ws_rtt = RttTracker()
        self.serial_ping_t = None
        self.ws_ping_id = 0
        self.ws_pings = {}

        self.player_ws = None
        self.dashboards = set()
        self.auto_left = 0

        self.csv_path = Path(args.csv)
        if not self.csv_path.exists():
            with self.csv_path.open("w", newline="") as f:
                csv.DictWriter(f, fieldnames=CSV_FIELDS).writeheader()

    # ---------------- sending ----------------
    async def send_player(self, obj) -> int | None:
        ws = self.player_ws
        if ws is None or ws.closed:
            return None
        await ws.send_str(json.dumps(obj))
        return now_ns()

    async def broadcast(self, obj):
        text = json.dumps(obj)
        for ws in list(self.dashboards):
            if ws.closed:
                self.dashboards.discard(ws)
                continue
            try:
                await ws.send_str(text)
            except ConnectionError:
                self.dashboards.discard(ws)

    def status(self):
        return {
            "type": "status", "state": self.state, "mode": self.mode,
            "compensation": self.compensation, "label": self.label,
            "round": self.round_no, "auto_left": self.auto_left,
            "player_connected": self.player_ws is not None and not self.player_ws.closed,
            "names": PLAYER_NAMES[self.mode], "scores": self.scores[self.mode],
            "serial_rtt": self.serial_rtt.summary(), "ws_rtt": self.ws_rtt.summary(),
            "history": list(self.history),
        }

    # ---------------- pings (RTT, measured on the Pi only) ----------------
    async def ping_loop(self):
        while True:
            await asyncio.sleep(self.args.ping_interval)
            if self.state == "go":               # do not disturb the measurement window
                continue
            t = now_ns()
            # serial ping
            if self.serial_ping_t is None or t - self.serial_ping_t > 1e9:
                self.serial_ping_t = self.serial.send("K")
            # websocket ping
            if self.player_ws is not None and not self.player_ws.closed:
                self.ws_ping_id += 1
                pid = self.ws_ping_id
                try:
                    sent = await self.send_player({"type": "ping", "id": pid})
                    if sent:
                        self.ws_pings[pid] = sent
                except ConnectionError:
                    pass
                for old in [k for k in self.ws_pings if k < pid - 20]:
                    del self.ws_pings[old]
            await self.broadcast(self.status())

    # ---------------- inputs ----------------
    def on_serial_line(self, line: str, t: int):
        if line == "K":
            if self.serial_ping_t is not None:
                self.serial_rtt.add(t - self.serial_ping_t)
                self.serial_ping_t = None
        elif line in ("P1", "P2"):
            player = "p1" if line == "P1" else "p2"
            if self.mode == "B" and player == "p2":
                return                               # in Mode B player 2 is the web
            self.on_press(player, t)
        elif line.startswith("A") and ":" in line:   # Arduino-side reaction (validation only)
            pid, us = line[1:].split(":", 1)
            key = "p1" if pid == "1" else "p2"
            if self.mode == "B" and key == "p2":
                return                               # P2 is the web player in Mode B
            if self.cur and key in self.cur["players"]:
                try:
                    self.cur["players"][key]["arduino_ms"] = int(us) / 1000
                except ValueError:
                    pass
        elif line == "READY":
            print("Arduino ready")
        elif line.startswith("DBG"):
            print(line)

    async def on_ws_message(self, role, ws, data, t: int):
        kind = data.get("type")
        if role == "player":
            if kind == "pong":
                sent = self.ws_pings.pop(data.get("id"), None)
                if sent is not None:
                    self.ws_rtt.add(t - sent)
            elif kind == "press" and self.mode == "B":
                self.on_press("p2", t)
            return
        # dashboard commands
        if kind == "start" and self.state == "idle":
            self.auto_left = max(1, int(data.get("count", 1)))
            asyncio.create_task(self.run_rounds())
        elif kind == "stop":
            self.auto_left = 0
        elif kind == "config" and self.state == "idle":
            if data.get("mode") in ("A", "B"):
                self.mode = data["mode"]
            if "compensation" in data:
                self.compensation = bool(data["compensation"])
            if data.get("label"):
                self.label = str(data["label"])[:30]
        elif kind == "reset_scores":
            self.scores[self.mode] = {"p1": 0, "p2": 0}
        await self.broadcast(self.status())

    def on_press(self, player: str, t: int):
        if self.cur is None or self.state not in ("waiting", "go"):
            return
        p = self.cur["players"][player]
        if p["recv_ns"] is not None or p["foul"]:
            return                                   # only the first press counts
        if self.state == "waiting":                  # pressed before GO -> foul
            p["foul"] = True
            self.cur["reason"] = f"foul by {player}"
            self.done.set()
            return
        p["recv_ns"] = t
        if all(x["recv_ns"] is not None for x in self.cur["players"].values()):
            self.done.set()

    # ---------------- rounds ----------------
    async def run_rounds(self):
        while self.auto_left > 0:
            self.auto_left -= 1
            ok = await self.play_round()
            if not ok:
                self.auto_left = 0
                break
            if self.auto_left > 0:
                await asyncio.sleep(self.args.pause)
        await self.broadcast(self.status())

    async def play_round(self) -> bool:
        if self.mode == "B" and (self.player_ws is None or self.player_ws.closed):
            await self.broadcast({"type": "error", "msg": "No remote player connected"})
            return False

        self.round_no += 1
        names = PLAYER_NAMES[self.mode]
        channels = {"p1": "serial", "p2": "serial" if self.mode == "A" else "ws"}
        self.cur = {
            "round": self.round_no, "reason": "",
            "players": {k: {"name": names[k], "channel": channels[k], "dispatch_ns": None,
                            "recv_ns": None, "foul": False, "arduino_ms": None,
                            "rtt_ns": None} for k in ("p1", "p2")},
        }
        self.done = asyncio.Event()

        # 1) READY: random wait so nobody can guess the moment
        self.state = "waiting"
        self.serial.send("R")
        await self.send_player({"type": "ready", "round": self.round_no})
        await self.broadcast(self.status())
        try:
            await asyncio.wait_for(self.done.wait(),
                                   timeout=random.uniform(self.args.min_wait, self.args.max_wait))
        except asyncio.TimeoutError:
            pass

        if not self.done.is_set():
            # 2) GO: dispatch to both channels, freeze each channel's RTT estimate
            self.state = "go"
            for k, p in self.cur["players"].items():
                tracker = self.serial_rtt if p["channel"] == "serial" else self.ws_rtt
                p["rtt_ns"] = tracker.median_ns()
            t_serial = self.serial.send("G")
            t_ws = await self.send_player({"type": "go"}) if self.mode == "B" else None
            for p in self.cur["players"].values():
                p["dispatch_ns"] = t_serial if p["channel"] == "serial" else t_ws
            try:
                await asyncio.wait_for(self.done.wait(), timeout=self.args.timeout)
            except asyncio.TimeoutError:
                self.cur["reason"] = self.cur["reason"] or "timeout"

        await asyncio.sleep(0.05)        # let the Arduino validation line ("A1:...") arrive
        await self.finish()
        return True

    async def finish(self):
        cur, players = self.cur, self.cur["players"]
        for p in players.values():
            if p["recv_ns"] is not None and p["dispatch_ns"] is not None:
                p["measured_ms"] = ms(p["recv_ns"] - p["dispatch_ns"])
                p["comp_ms"] = (p["measured_ms"] - ms(p["rtt_ns"])
                                if p["rtt_ns"] is not None else None)
            else:
                p["measured_ms"] = p["comp_ms"] = None

        # winner
        fouls = [k for k, p in players.items() if p["foul"]]
        if fouls:
            winner = "p2" if fouls[0] == "p1" else "p1"
        else:
            key = "comp_ms" if self.compensation else "measured_ms"
            valid = {k: p[key] for k, p in players.items() if p[key] is not None}
            winner = min(valid, key=valid.get) if valid else None
            cur["reason"] = cur["reason"] or ("compensated" if self.compensation else "raw")

        if winner:
            self.scores[self.mode][winner] += 1
        self.serial.send({"p1": "1", "p2": "2"}.get(winner, "N") if not fouls else "F")

        result = {
            "type": "result", "round": cur["round"], "mode": self.mode,
            "compensation": self.compensation, "label": self.label,
            "winner": winner, "winner_name": players[winner]["name"] if winner else None,
            "reason": cur["reason"],
            "players": {k: {"name": p["name"], "channel": p["channel"],
                            "measured_ms": p["measured_ms"], "rtt_ms": ms(p["rtt_ns"]),
                            "comp_ms": p["comp_ms"], "arduino_ms": p["arduino_ms"],
                            "foul": p["foul"]} for k, p in players.items()},
        }
        self.history.appendleft(result)
        self.write_csv(result)
        self.state = "idle"
        self.cur = None
        await self.send_player(result)
        await self.broadcast(result)
        await self.broadcast(self.status())

    def write_csv(self, r):
        row = {"time": datetime.now().isoformat(timespec="seconds"), "round": r["round"],
               "mode": r["mode"], "label": r["label"], "compensation": int(r["compensation"]),
               "winner": r["winner"] or "", "reason": r["reason"],
               "serial_rtt_ms": ms(self.serial_rtt.median_ns()),
               "serial_jitter_ms": ms(self.serial_rtt.jitter_ns()),
               "ws_rtt_ms": ms(self.ws_rtt.median_ns()),
               "ws_jitter_ms": ms(self.ws_rtt.jitter_ns())}
        for k, p in r["players"].items():
            row.update({f"{k}_name": p["name"], f"{k}_channel": p["channel"],
                        f"{k}_measured_ms": p["measured_ms"], f"{k}_rtt_ms": p["rtt_ms"],
                        f"{k}_comp_ms": p["comp_ms"], f"{k}_arduino_ms": p["arduino_ms"],
                        f"{k}_foul": int(p["foul"])})
        with self.csv_path.open("a", newline="") as f:
            csv.DictWriter(f, fieldnames=CSV_FIELDS).writerow(
                {k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()})


# --------------------------------------------------------------------------
# Web server
# --------------------------------------------------------------------------
def make_app(game: Game):
    async def ws_handler(request):
        role = request.query.get("role", "player")
        ws = web.WebSocketResponse(heartbeat=None)
        await ws.prepare(request)
        # Disable Nagle's algorithm: small messages must leave immediately
        sock = request.transport.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        if role == "player":
            if game.player_ws is not None and not game.player_ws.closed:
                await game.player_ws.close()     # only one remote player at a time
            game.player_ws = ws
            game.ws_rtt = RttTracker()           # new client -> new RTT history
            game.ws_pings.clear()
            print("Remote player connected from", request.remote)
        else:
            game.dashboards.add(ws)
        await game.broadcast(game.status())

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                t = now_ns()                     # arrival time on the Pi
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                await game.on_ws_message(role, ws, data, t)
        finally:
            if role == "player" and game.player_ws is ws:
                game.player_ws = None
                print("Remote player disconnected")
            game.dashboards.discard(ws)
            await game.broadcast(game.status())
        return ws

    async def player_page(_):
        return web.FileResponse(STATIC / "player.html")

    async def dashboard_page(_):
        return web.FileResponse(STATIC / "dashboard.html")

    async def csv_file(_):
        return web.FileResponse(game.csv_path)

    app = web.Application()
    app.router.add_get("/", player_page)
    app.router.add_get("/dashboard", dashboard_page)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/results.csv", csv_file)
    return app


def main():
    ap = argparse.ArgumentParser(description="Networked Reaction Game server")
    ap.add_argument("--serial", default="/dev/ttyACM0", help="Arduino serial port")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--csv", default=str(BASE / "results.csv"))
    ap.add_argument("--min-wait", type=float, default=2.0, help="min random wait before GO (s)")
    ap.add_argument("--max-wait", type=float, default=5.0, help="max random wait before GO (s)")
    ap.add_argument("--timeout", type=float, default=3.0, help="max time to press after GO (s)")
    ap.add_argument("--pause", type=float, default=2.0, help="pause between auto rounds (s)")
    ap.add_argument("--ping-interval", type=float, default=0.5, help="RTT ping period (s)")
    args = ap.parse_args()

    async def run():
        game = Game(args)
        loop = asyncio.get_running_loop()
        game.serial = SerialLink(args.serial, args.baud, loop, game.on_serial_line)
        runner = web.AppRunner(make_app(game))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", args.port).start()
        print(f"Player:    http://<pi-ip>:{args.port}/")
        print(f"Dashboard: http://<pi-ip>:{args.port}/dashboard")
        await game.ping_loop()

    asyncio.run(run())


if __name__ == "__main__":
    main()
