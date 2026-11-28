// Verifier firmware for the user's project board (classic ESP32 DevKitC). Flash it before the demo.
// JARVIS uses it to read and drive GPIOs so each step can be verified functionally.
// Protocol: docs/protocol.md. Library: "ArduinoJson" v7.
//
// Safety:
//  - only pins in SAFE_IO are touched (no strapping / flash / UART pins)
//  - blink refuses a pin that reads LOW with the pull-up on (it may be wired to GND)
//  - "idle" returns every pin to INPUT

#include <Arduino.h>
#include <ArduinoJson.h>

const int SAFE_IO[] = {4, 13, 14, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33};
const int N_SAFE = sizeof(SAFE_IO) / sizeof(SAFE_IO[0]);
const unsigned long DEBOUNCE_MS = 20;

bool watched[40];
int lastLevel[40];
unsigned long lastChange[40];
int blinkPin = -1, blinkLevel = 0;
long blinkId = -1;
unsigned long blinkHalfMs = 250, blinkEnd = 0, blinkNext = 0;
int runIn = -1, runOut = -1, runOutLevel = -1;
String line;

bool isSafe(int p) {
  for (int i = 0; i < N_SAFE; i++)
    if (SAFE_IO[i] == p) return true;
  return false;
}

void sendDoc(JsonDocument &d) {
  serializeJson(d, Serial);
  Serial.print('\n');
}

void okReply(long id) {
  JsonDocument d;
  d["id"] = id;
  d["ok"] = 1;
  sendDoc(d);
}

void errReply(long id, const char *e) {
  JsonDocument d;
  d["id"] = id;
  d["err"] = e;
  sendDoc(d);
}

void pinEvt(const char *evt, int pin, int v) {
  JsonDocument d;
  d["evt"] = evt;
  d["pin"] = pin;
  d["v"] = v;
  sendDoc(d);
}

void goIdle() {
  for (int i = 0; i < N_SAFE; i++) {
    pinMode(SAFE_IO[i], INPUT);
    watched[SAFE_IO[i]] = false;
  }
  blinkPin = -1;
  runIn = runOut = -1;
}

void handle(JsonDocument &m) {
  const char *cmd = m["cmd"] | "";
  long id = m["id"] | -1L;

  if (!strcmp(cmd, "whoami")) {
    char chip[20];
    uint64_t mac = ESP.getEfuseMac();
    snprintf(chip, sizeof(chip), "%04X%08X", (uint16_t)(mac >> 32), (uint32_t)mac);
    JsonDocument d;
    d["id"] = id;
    d["ok"] = 1;
    d["role"] = "verifier";
    d["chip"] = chip;
    d["board"] = "esp32_devkitc";
    sendDoc(d);
  } else if (!strcmp(cmd, "ping")) {
    okReply(id);
  } else if (!strcmp(cmd, "watch")) {
    JsonDocument d;
    d["id"] = id;
    d["ok"] = 1;
    JsonObject lv = d["levels"].to<JsonObject>();
    JsonArray skipped = d["skipped"].to<JsonArray>();
    for (int i = 0; i < 40; i++) watched[i] = false;
    for (JsonVariant v : m["pins"].as<JsonArray>()) {
      int p = v.as<int>();
      if (!isSafe(p) || p == blinkPin || p == runOut) {
        skipped.add(p);
        continue;
      }
      pinMode(p, INPUT_PULLUP);
      delay(1);
      watched[p] = true;
      lastLevel[p] = digitalRead(p);
      lastChange[p] = millis();
      lv[String(p)] = lastLevel[p];
    }
    sendDoc(d);
  } else if (!strcmp(cmd, "blink")) {
    int p = m["pin"] | -1;
    if (!isSafe(p)) return errReply(id, "pin_not_allowed");
    pinMode(p, INPUT_PULLUP);
    delay(2);
    if (digitalRead(p) == LOW) {
      pinMode(p, INPUT);
      return errReply(id, "pin_low_unsafe");
    }
    float hz = m["hz"] | 2.0;
    float secs = m["secs"] | 3.0;
    watched[p] = false;
    pinMode(p, OUTPUT);
    blinkPin = p;
    blinkId = id;
    blinkLevel = 0;
    blinkHalfMs = (unsigned long)(500.0 / hz);
    blinkNext = millis();
    blinkEnd = millis() + (unsigned long)(secs * 1000);
  } else if (!strcmp(cmd, "run")) {
    runIn = m["in"] | -1;
    runOut = m["out"] | -1;
    if (!isSafe(runIn) || !isSafe(runOut)) {
      runIn = runOut = -1;
      return errReply(id, "pin_not_allowed");
    }
    pinMode(runIn, INPUT_PULLUP);
    pinMode(runOut, OUTPUT);
    watched[runIn] = true;
    lastLevel[runIn] = digitalRead(runIn);
    runOutLevel = -1;
    okReply(id);
  } else if (!strcmp(cmd, "idle")) {
    goIdle();
    okReply(id);
  } else {
    errReply(id, "unknown_cmd");
  }
}

void setup() {
  Serial.begin(115200);
  goIdle();
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      JsonDocument m;
      if (deserializeJson(m, line) == DeserializationError::Ok) handle(m);
      line = "";
    } else if (c != '\r') {
      if (line.length() < 256) line += c;
      else line = "";
    }
  }
  unsigned long now = millis();

  if (blinkPin >= 0) {
    if (now >= blinkEnd) {
      digitalWrite(blinkPin, LOW);
      pinEvt("led", blinkPin, 0);
      pinMode(blinkPin, INPUT);
      blinkPin = -1;
      okReply(blinkId);
    } else if (now >= blinkNext) {
      blinkLevel ^= 1;
      digitalWrite(blinkPin, blinkLevel);
      pinEvt("led", blinkPin, blinkLevel);
      blinkNext = now + blinkHalfMs;
    }
  }

  for (int i = 0; i < N_SAFE; i++) {
    int p = SAFE_IO[i];
    if (!watched[p]) continue;
    int v = digitalRead(p);
    if (v != lastLevel[p] && now - lastChange[p] >= DEBOUNCE_MS) {
      lastLevel[p] = v;
      lastChange[p] = now;
      pinEvt("pin", p, v);
    }
  }

  if (runIn >= 0) {
    int want = lastLevel[runIn] == LOW ? 1 : 0;  // switch closed -> LED on
    if (want != runOutLevel) {
      runOutLevel = want;
      digitalWrite(runOut, want);
      pinEvt("led", runOut, want);
    }
  }
}
