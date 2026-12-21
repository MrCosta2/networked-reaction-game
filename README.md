# Networked Reaction Game

An IoT project built with an Arduino UNO and a Raspberry Pi 4, focused on measuring network latency.

A reaction game: the LED turns green and the fastest player to press wins.

- **Mode A:** two players on the Arduino (button vs touch sensor).
- **Mode B:** a local player on the Arduino vs a remote player on a web page (phone).

The networking part of the project is to **measure the lag of each channel and compensate for it**, so that the remote player is not penalized by the network.

```
Sensors → Arduino UNO → USB serial (115200) → Raspberry Pi 4 → Wi-Fi / WebSocket → phone + dashboard
```

## Design decisions

| Decision | How it is implemented |
|---|---|
| The Raspberry Pi is the single timing reference | Every official time is measured on the Pi with `time.perf_counter_ns()`: `measured = t_press_received − t_GO_sent`. The browser and the Arduino **never** send timestamps. The RTT is also measured on the Pi (ping → pong). |
| USB serial at 115200 baud | `Serial.begin(115200)` on the Arduino and `--baud 115200` on the Pi. Commands are a single byte (~0.09 ms per byte). |

### The compensation formula

```
measured = downlink delay + reaction + uplink delay    (measured on the Pi)
RTT      = downlink delay + uplink delay               (ping/pong measured on the Pi)
reaction ≈ measured − RTT
```

The **full RTT** is subtracted, not RTT/2: "GO" travels down and the press travels up, so the remote player pays for the whole round trip. Each player is compensated with the RTT of **their own** channel (serial for the Arduino, WebSocket for the web player). The RTT is the median of the last 10 pings, so a single odd ping does not spoil a round.

**Assumption and limits:** the lag is assumed to be stable during a round. With strong jitter or packet loss the compensation becomes inaccurate, which is exactly what the `netem` experiment shows. The time the phone needs to draw "GO" on screen (~1 frame, ~16 ms) is not covered either.

## Repository structure

```
arduino/reaction_game/reaction_game.ino   Arduino sketch
pi/server.py                              game server (Python, aiohttp + pyserial)
pi/static/player.html                     remote player page (phone)
pi/static/dashboard.html                  control panel + results
pi/fake_arduino.py                        simulated Arduino (test WITHOUT the kit)
pi/netem.sh                               emulate a bad network (delay, jitter, loss)
pi/analyze.py                             results.csv → general charts
pi/slide_charts.py                        results.csv → the charts used in the presentation
results/                                  experiment data (CSV) and charts
```

## 1. Wiring (Arduino UNO)

| Component | Signal pin | Notes |
|---|---|---|
| Button (KY-004), player 1 | D2 | `S` to D2, `−` to GND. `+` is **not needed** (the sketch uses `INPUT_PULLUP`). Without a breadboard: female-to-male jumper wires |
| Touch (KY-036), **D0** output, player 2 (Mode A) | D3 | Adjust the blue potentiometer if it does not detect touches |
| RGB LED, R / G / B | D9 / D10 / D11 | **A 220 Ω resistor on each color** |
| Active buzzer (KY-012) | D8 | |

**Adjusting the touch sensor (blue potentiometer):** without touching the sensor, turn the small screw until the module's L2 LED **just turns off**. Touching the metal part should turn L2 on. It is a multi-turn trimmer: it can take 10–20 turns before anything changes. Check with `D` in the Serial Monitor (`p2raw` should change only when touched).

The Arduino has **only one 5V pin** (and several GND pins). If several modules need `+` (the touch sensor does), use the breadboard rails to share 5V and GND. If `p1raw` does not change when the button is pressed, swap the `S` and `−` wires (some KY-004 modules use a different pin order).

The Arduino connects to the Pi over the USB cable. **Nothing is connected to the Pi's GPIO pins**, so the Pi's 3.3V logic is not an issue.

## 2. Arduino

1. Open `reaction_game.ino` in the Arduino IDE, select the **Arduino Uno** board and its port, and upload the sketch.
2. **Check the sensor polarity:** open the Serial Monitor at **115200** baud, send `D` and press each sensor. If `p1raw` drops to 0 when pressed, use `P1_ACTIVE_LOW = true`; if it rises to 1, use `false`. Same for `p2raw` and `P2_ACTIVE_LOW`. Send `D` again to turn debug mode off.
3. Test the commands by hand: `R` (red), `G` (green), `1` (blue + beep), `F` (long beep), `K` (must answer `K`).
4. **Close the Serial Monitor** before connecting the Arduino to the Pi (two programs cannot use the same port).

### Serial protocol

| Pi → Arduino (1 byte) | Meaning |
|---|---|
| `K` | ping (the Arduino answers `K`) |
| `R` | ready: red LED |
| `G` | GO: green LED |
| `1` / `2` | player 1 / player 2 won (blue / purple + beep) |
| `N` | nobody won (white) |
| `F` | foul (red + long beep) |
| `O` | LED off |
| `D` | toggle debug output (raw pin values) |

| Arduino → Pi (one line) | Meaning |
|---|---|
| `P1` / `P2` | player 1 / player 2 pressed |
| `A1:<µs>` / `A2:<µs>` | reaction time measured by the Arduino (validation only) |
| `K` | pong |
| `READY` | sent once at boot |

## 3. Raspberry Pi

```bash
# copy the pi/ folder to the Pi, then:
cd pi
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

ls /dev/ttyACM*            # the Arduino usually shows up as /dev/ttyACM0
hostname -I                # the Pi's IP address, e.g. 192.168.1.50

python3 server.py --serial /dev/ttyACM0
```

- **Remote player (phone):** `http://<pi-ip>:8080/`
- **Dashboard (laptop):** `http://<pi-ip>:8080/dashboard`
- **CSV:** `http://<pi-ip>:8080/results.csv`

If opening the serial port gives `Permission denied`: `sudo usermod -aG dialout $USER`, then log out and back in.

If the USB cable is unplugged while the server is running, the server keeps running and reconnects to the Arduino by itself.

### Headless setup (no monitor)

Flash the SD card with **Raspberry Pi Imager** and, in its customization settings, set a hostname, a user, the Wi-Fi network and **enable SSH**. Then connect from a laptop on the same network with `ssh <user>@<hostname>.local`.

### Testing without the kit (Mac or Linux)

```bash
python3 fake_arduino.py                 # prints e.g. "Virtual port: /dev/pts/5" (/dev/ttys005 on a Mac)
python3 server.py --serial /dev/pts/5   # in another terminal
```

This lets the web pages be developed without the Arduino.

## 4. Network notes

- The phone and the Pi must be on **the same network**. University or dorm Wi-Fi often has *client isolation* (devices cannot reach each other). **For the demo, use a phone hotspot** and connect the Pi, the laptop and the player phone to it.
- **macOS + Chrome:** if Chrome shows `ERR_ADDRESS_UNREACHABLE` for the Pi's address, grant Chrome access in *System Settings → Privacy & Security → Local Network*, or use Safari.
- **4G experiment:** a phone on mobile data cannot reach the Pi, because the Pi is behind NAT. One option is to install **Tailscale** (a free VPN) on the Pi and the phone and use the Pi's Tailscale IP.

## 5. Experiments

In the dashboard, set a **network label** for each condition before playing, so that every CSV row is tagged.

| # | Condition | How | Label |
|---|---|---|---|
| 1 | Normal network | hotspot, no netem | `normal` |
| 2 | +50 ms | `./netem.sh wlan0 delay 50ms` | `delay50` |
| 3 | +100 ms | `./netem.sh wlan0 delay 100ms` | `delay100` |
| 4 | Jitter | `./netem.sh wlan0 jitter 100ms 40ms` | `jitter` |
| 5 | Packet loss | `./netem.sh wlan0 loss 10%` | `loss10` |
| 6 | 4G (optional) | phone on mobile data + Tailscale | `4g` |

When finished: `./netem.sh wlan0 clear`.

- **Controlled experiment with a bot:** on the player page, enable "Bot: press 200 ms after GO". The compensated reaction should be ≈ 200 ms in every condition; where it is not (jitter, loss), that is the limit of the method.
- **With people:** play rounds with compensation on and off for each condition. Without compensation the remote player should lose almost every round under added delay.
- **Serial validation:** the Arduino measures its own reaction time with `micros()` (column `p1_arduino_ms`), which is compared with the Pi's `measured − serial RTT`.

Charts (on a laptop): `pip install pandas matplotlib`, then `python3 slide_charts.py results.csv`. They are written to `charts/`.

## Results (December 14, 2026)

Bot on the phone that always presses 200 ms after GO, 10 rounds per condition, compensation on. Data in `results/results.csv`, charts in `results/charts/`.

| Condition | RTT (median) | Measured time | Compensated time |
|---|---|---|---|
| Normal (hotspot) | 11 ms | 217 ms | 203 ms |
| +50 ms (netem) | 60 ms | 265 ms | 205 ms |
| +100 ms (netem) | 110 ms | 314 ms | 203 ms |
| Jitter 100 ± 40 ms | 117 ms | 332 ms | 208 ms (2 rounds off by ~+450 ms) |
| 10% packet loss | 13 ms | 214 ms | 203 ms |

**Serial link validation:** the Pi and the Arduino agree with a mean error of 0.3 ms (max 2.4 ms).

**Takeaway:** subtracting the RTT works well when the lag is stable. With jitter, packets are reordered and TCP (which WebSocket runs on) holds back later data until the late packet arrives (head-of-line blocking), producing spikes that no average RTT can predict. Real-time games usually send over UDP for this reason.

![Measured vs compensated](results/charts/1_measured_vs_compensated.png)
![Compensation error](results/charts/2_compensation_error.png)
