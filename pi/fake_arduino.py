#!/usr/bin/env python3
"""
Fake Arduino for testing WITHOUT the hardware (Linux / macOS / Raspberry Pi).

It creates a virtual serial port and behaves like reaction_game.ino:
answers pings, and after each GO a "virtual player" presses the button.

Usage:
    python3 fake_arduino.py            # prints e.g. "Virtual port: /dev/pts/5"
    python3 server.py --serial /dev/pts/5
"""
import argparse
import os
import random
import threading
import time
import tty


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--p1", type=float, nargs=2, default=[180, 320], help="P1 reaction range (ms)")
    ap.add_argument("--p2", type=float, nargs=2, default=[200, 350], help="P2 reaction range (ms), Mode A")
    ap.add_argument("--serial-delay", type=float, default=1.0, help="one-way USB delay to emulate (ms)")
    args = ap.parse_args()

    master, slave = os.openpty()
    tty.setraw(master)
    tty.setraw(slave)
    print("Virtual port:", os.ttyname(slave), flush=True)
    lock = threading.Lock()

    def write(line):
        time.sleep(args.serial_delay / 1000)
        with lock:
            os.write(master, (line + "\n").encode())

    def player(pid, rng, go_t):
        reaction = random.uniform(*rng) / 1000
        time.sleep(reaction)
        write(f"P{pid}")
        write(f"A{pid}:{int((time.perf_counter() - go_t) * 1e6)}")

    write("READY")
    while True:
        data = os.read(master, 64).decode(errors="ignore")
        for c in data:
            if c == "K":
                threading.Thread(target=write, args=("K",), daemon=True).start()
            elif c == "G":
                go_t = time.perf_counter() - args.serial_delay / 1000
                for pid, rng in ((1, args.p1), (2, args.p2)):
                    threading.Thread(target=player, args=(pid, rng, go_t), daemon=True).start()


if __name__ == "__main__":
    main()
