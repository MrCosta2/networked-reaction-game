// =============================================================
//  Networked Reaction Game - Arduino UNO side
//  Arduino + Raspberry Pi latency project
//
//  The Arduino does NOT decide who wins and does NOT measure the
//  official times. The Raspberry Pi is the single timing reference,
//  so no two clocks are ever compared. The Arduino only:
//    - reports button presses to the Pi as fast as possible
//    - drives the RGB LED and the buzzer on the Pi's commands
//    - answers serial pings (so the Pi can measure the serial RTT)
//    - reports its own micros() reaction time, ONLY for validation
//
//  Serial: 115200 baud (one byte takes ~0.09 ms)
//
//  Pi -> Arduino (1 char):
//    'K' ping            -> Arduino answers "K\n"
//    'R' ready (wait)    -> red LED
//    'G' GO              -> green LED, start local stopwatch
//    '1' / '2'           -> player 1 / player 2 won (blue / purple + beep)
//    'N' nobody won      -> white
//    'F' foul            -> red + long beep
//    'O' off             -> LED off
//    'D' toggle debug    -> prints raw pin states (to check polarity)
//
//  Arduino -> Pi (one line each):
//    "P1" / "P2"         -> player 1 / player 2 pressed
//    "A1:<us>" / "A2:<us>" -> reaction measured by the Arduino (validation only)
//    "K"                 -> pong
//    "READY"             -> sent once at boot
// =============================================================

// ---------- Pins ----------
const uint8_t PIN_P1   = 2;   // Button module (KY-004)  -> Player 1
const uint8_t PIN_P2   = 3;   // Touch module (KY-036, D0 pin) -> Player 2 (Mode A only)
const uint8_t PIN_BUZZ = 8;   // Active buzzer (KY-012)
const uint8_t PIN_R    = 9;   // RGB LED red   (PWM)  -- use a 220 ohm resistor
const uint8_t PIN_G    = 10;  // RGB LED green (PWM)  -- use a 220 ohm resistor
const uint8_t PIN_B    = 11;  // RGB LED blue  (PWM)  -- use a 220 ohm resistor

// ---------- Polarity (CHECK WITH 'D' DEBUG MODE!) ----------
// Some modules read LOW when pressed, others HIGH. Send 'D' from the
// Serial Monitor, press each sensor, and set these accordingly.
const bool P1_ACTIVE_LOW    = true;   // KY-004 with INPUT_PULLUP usually reads LOW when pressed
const bool P2_ACTIVE_LOW    = false;  // KY-036 D0 usually goes HIGH when touched
const bool RGB_COMMON_ANODE = false;  // KY-016 / KY-009 modules are usually common cathode

const unsigned long DEBOUNCE_MS = 30;

// ---------- State ----------
bool goActive = false;
unsigned long goMicros = 0;
bool reported1 = false, reported2 = false;   // Arduino-side reaction already sent this round

bool last1 = false, last2 = false;
unsigned long change1 = 0, change2 = 0;

unsigned long buzzUntil = 0;
bool debug = false;
unsigned long lastDebug = 0;

// ---------- Helpers ----------
void setColor(uint8_t r, uint8_t g, uint8_t b) {
  if (RGB_COMMON_ANODE) { r = 255 - r; g = 255 - g; b = 255 - b; }
  analogWrite(PIN_R, r);
  analogWrite(PIN_G, g);
  analogWrite(PIN_B, b);
}

void beep(unsigned long ms) {             // non-blocking beep
  digitalWrite(PIN_BUZZ, HIGH);
  buzzUntil = millis() + ms;
}

bool isPressed(uint8_t pin, bool activeLow) {
  bool v = digitalRead(pin);
  return activeLow ? !v : v;
}

void handleCommand(char c) {
  if (c >= 'a' && c <= 'z') c = c - 'a' + 'A';   // accept lowercase too (d = D)
  switch (c) {
    case 'K': Serial.println('K'); break;                         // pong first, nothing else
    case 'G':
      setColor(0, 255, 0);
      goMicros = micros();
      goActive = true;
      reported1 = reported2 = false;
      break;
    case 'R': goActive = false; setColor(255, 0, 0); break;
    case '1': goActive = false; setColor(0, 0, 255);   beep(300); break;
    case '2': goActive = false; setColor(255, 0, 255); beep(300); break;
    case 'N': goActive = false; setColor(255, 255, 255); break;
    case 'F': goActive = false; setColor(255, 0, 0);   beep(800); break;
    case 'O': goActive = false; setColor(0, 0, 0); break;
    case 'D': debug = !debug; break;
    default: break;                                               // ignore \r, \n, unknown
  }
}

// Detects a debounced press (rising edge) and reports it.
void checkPlayer(uint8_t pin, bool activeLow, bool &last, unsigned long &lastChange,
                 bool &reported, uint8_t id) {
  bool now = isPressed(pin, activeLow);
  unsigned long ms = millis();
  if (now != last && (ms - lastChange) >= DEBOUNCE_MS) {
    last = now;
    lastChange = ms;
    if (now) {                                  // just pressed
      unsigned long t = micros();
      Serial.print('P'); Serial.println(id);    // 1) tell the Pi immediately (official timing)
      if (goActive && !reported) {              // 2) validation value, sent after
        reported = true;
        Serial.print('A'); Serial.print(id); Serial.print(':');
        Serial.println(t - goMicros);
      }
    }
  }
}

// ---------- Arduino ----------
void setup() {
  Serial.begin(115200);
  pinMode(PIN_P1, INPUT_PULLUP);
  pinMode(PIN_P2, INPUT);
  pinMode(PIN_BUZZ, OUTPUT);
  pinMode(PIN_R, OUTPUT);
  pinMode(PIN_G, OUTPUT);
  pinMode(PIN_B, OUTPUT);
  setColor(0, 0, 0);
  digitalWrite(PIN_BUZZ, LOW);
  Serial.println("READY");
}

void loop() {
  // 1) Commands first: keeps the reaction to 'G' and 'K' as fast as possible
  while (Serial.available() > 0) {
    handleCommand((char)Serial.read());
  }

  // 2) Players (no delay() anywhere in loop -> pins are polled every few microseconds)
  checkPlayer(PIN_P1, P1_ACTIVE_LOW, last1, change1, reported1, 1);
  checkPlayer(PIN_P2, P2_ACTIVE_LOW, last2, change2, reported2, 2);

  // 3) Non-blocking buzzer off
  if (buzzUntil && (long)(millis() - buzzUntil) >= 0) {
    digitalWrite(PIN_BUZZ, LOW);
    buzzUntil = 0;
  }

  // 4) Debug: raw pin values every 200 ms (to find the right polarity)
  if (debug && millis() - lastDebug > 200) {
    lastDebug = millis();
    Serial.print("DBG p1raw="); Serial.print(digitalRead(PIN_P1));
    Serial.print(" p2raw=");    Serial.println(digitalRead(PIN_P2));
  }
}
