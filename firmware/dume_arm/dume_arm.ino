// DUM-E arm firmware for ESP32-S3 (Arduino). Protocol: docs/protocol.md (JSON lines, 115200 baud).
// Libraries (Library Manager): "ESP32Servo" by Kevin Harrington, "ArduinoJson" v7 by Benoit Blanchon.
//
// Safety owned here, not in Python:
//  - hard joint limits (moves outside are rejected, never clamped)
//  - speed ramp (max deg/s scaled by spd%)
//  - watchdog: no message for 500 ms -> freeze and lock until "home"
//  - E-stop sense input -> freeze, lock, report; the switch itself cuts servo power
//  - malformed line -> freeze
// [HW] Pins, limits and home pose are provisional until the arm is built.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>

const int NJ = 4;                              // base, shoulder, claw open/close, claw roll
const int SERVO_PINS[NJ] = {4, 5, 6, 7};
const int ESTOP_SENSE_PIN = 15;                // NC E-stop contact to GND: HIGH = pressed
const float LIM_MIN[NJ] = {15, 60, 10, 0};
const float LIM_MAX[NJ] = {165, 165, 85, 180};
const float HOME_J[NJ] = {140, 80, 15, 90};    // phi 50, theta -10, claw closed, roll centre
const float MAX_DEG_PER_S = 90.0;
const unsigned long WATCHDOG_MS = 500;
const unsigned long TICK_MS = 20;              // 50 Hz motion update

Servo servos[NJ];
float cur[NJ], tgt[NJ];
int spdPct = 50;
long moveId = -1;
bool locked = false, estop = false, active = false;
unsigned long lastRx = 0, lastTick = 0;
String line;

void sendDoc(JsonDocument &d) {
  serializeJson(d, Serial);
  Serial.print('\n');
}

void sendEvt(const char *evt) {
  JsonDocument d;
  d["evt"] = evt;
  sendDoc(d);
}

void sendIdErr(long id, const char *err) {
  JsonDocument d;
  d["id"] = id;
  d["err"] = err;
  sendDoc(d);
}

void halt(const char *reason) {
  for (int k = 0; k < NJ; k++) tgt[k] = cur[k];
  if (moveId >= 0) {
    sendIdErr(moveId, reason);
    moveId = -1;
  }
}

void handle(JsonDocument &m) {
  const char *cmd = m["cmd"] | "";
  long id = m["id"] | -1L;

  if (!strcmp(cmd, "hb")) {
    JsonDocument d;
    d["hb"] = 1;
    JsonArray j = d["j"].to<JsonArray>();
    for (int k = 0; k < NJ; k++) j.add(roundf(cur[k] * 10) / 10.0);
    d["mv"] = moveId >= 0 ? 1 : 0;
    d["lk"] = locked ? 1 : 0;
    d["es"] = estop ? 1 : 0;
    sendDoc(d);
  } else if (!strcmp(cmd, "whoami")) {
    JsonDocument d;
    d["id"] = id;
    d["ok"] = 1;
    d["role"] = "dume";
    d["fw"] = "1.0";
    sendDoc(d);
  } else if (!strcmp(cmd, "stop")) {
    halt("stopped");
    sendEvt("stopped");
  } else if (!strcmp(cmd, "move") || !strcmp(cmd, "home")) {
    bool isHome = !strcmp(cmd, "home");
    JsonArray j = m["j"].as<JsonArray>();
    if (j.isNull() || j.size() != NJ) return sendIdErr(id, "bad_args");
    if (estop) return sendIdErr(id, "estop");
    if (!isHome && locked) return sendIdErr(id, "locked");
    float req[NJ];
    for (int k = 0; k < NJ; k++) {
      req[k] = j[k].as<float>();
      if (req[k] < LIM_MIN[k] || req[k] > LIM_MAX[k]) {
        char err[12];
        snprintf(err, sizeof(err), "limit_j%d", k);
        return sendIdErr(id, err);
      }
    }
    if (moveId >= 0) sendIdErr(moveId, "superseded");
    if (isHome) locked = false;
    for (int k = 0; k < NJ; k++) tgt[k] = req[k];
    spdPct = constrain((int)(m["spd"] | 50), 1, 100);
    moveId = id;
    JsonDocument d;
    d["id"] = id;
    d["ack"] = 1;
    sendDoc(d);
  } else {
    sendIdErr(id, "unknown_cmd");
  }
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      lastRx = millis();
      active = true;
      JsonDocument m;
      if (deserializeJson(m, line) == DeserializationError::Ok) {
        handle(m);
      } else {
        halt("bad_line");  // garbled input: freeze rather than guess
      }
      line = "";
    } else if (c != '\r') {
      if (line.length() < 256) line += c;
      else line = "";  // overlong: drop
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(ESTOP_SENSE_PIN, INPUT_PULLUP);
  for (int k = 0; k < NJ; k++) {
    cur[k] = tgt[k] = HOME_J[k];
    servos[k].setPeriodHertz(50);
    servos[k].attach(SERVO_PINS[k], 500, 2400);
    servos[k].write((int)cur[k]);
  }
  lastRx = millis();
}

void loop() {
  readSerial();
  unsigned long now = millis();

  bool es = digitalRead(ESTOP_SENSE_PIN) == HIGH;
  if (es && !estop) {
    estop = true;
    locked = true;
    halt("estop");
    sendEvt("estop");
  } else if (!es && estop) {
    estop = false;  // stays locked until "home"
    sendEvt("estop_released");
  }

  if (active && !locked && now - lastRx > WATCHDOG_MS) {
    locked = true;
    halt("comm_lost");
    sendEvt("comm_lost");
  }

  if (now - lastTick >= TICK_MS) {
    float dt = (now - lastTick) / 1000.0;
    lastTick = now;
    float step = MAX_DEG_PER_S * spdPct / 100.0 * dt;
    bool done = true;
    for (int k = 0; k < NJ; k++) {
      float d = tgt[k] - cur[k];
      if (fabsf(d) > step) {
        cur[k] += d > 0 ? step : -step;
        done = false;
      } else {
        cur[k] = tgt[k];
      }
      servos[k].write((int)roundf(cur[k]));
    }
    if (done && moveId >= 0) {
      JsonDocument d;
      d["id"] = moveId;
      d["done"] = 1;
      JsonArray j = d["j"].to<JsonArray>();
      for (int k = 0; k < NJ; k++) j.add(roundf(cur[k] * 10) / 10.0);
      sendDoc(d);
      moveId = -1;
    }
  }
}
