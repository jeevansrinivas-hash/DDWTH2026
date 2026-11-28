# Serial protocol (Python ⇄ ESP32)

Both boards speak **JSON lines at 115200 baud over USB serial**: one JSON object per line, `\n`-terminated.
Requests from Python carry an integer `id`; the reply echoes it. Unsolicited messages carry `evt`.
The simulators (`backend/jarvis/arm/sim_arm.py`, `backend/jarvis/verify/sim_board.py`) implement exactly
this protocol. If you change the firmware, change the simulator too.

## DUM-E arm (`firmware/dume_arm`, ESP32-S3)

| Python → arm | Arm → Python |
|---|---|
| `{"cmd":"hb"}` every 200 ms | `{"hb":1,"j":[j0,j1,j2,j3],"mv":0/1,"lk":0/1,"es":0/1}` |
| `{"id":n,"cmd":"whoami"}` | `{"id":n,"ok":1,"role":"dume","fw":"1.0"}` |
| `{"id":n,"cmd":"move","j":[4 servo deg],"spd":1-100}` | `{"id":n,"ack":1}` then `{"id":n,"done":1,"j":[final joints]}`, or `{"id":n,"err":"limit_j1" / "locked" / "estop" / "stopped" / "superseded" / "comm_lost" / "bad_args"}` |
| `{"id":n,"cmd":"home","j":[...],"spd":..}` | same as move; also **clears the lock** |
| `{"cmd":"stop"}` | current move gets `err:"stopped"`, then `{"evt":"stopped"}` |

Events: `comm_lost` (no message for 500 ms → frozen and locked), `estop`, `estop_released`.

Joint order: `j0` base, `j1` shoulder, `j2` claw open/close, `j3` claw roll. All values are servo degrees.

**Rules owned by the firmware:** out-of-limit moves are rejected (never clamped). Motion is ramped at
≤ 90°/s × spd%. Watchdog and E-stop freeze the arm and lock it until a `home`. A malformed line freezes motion.

## Project-board verifier (`firmware/project_verifier`, ESP32 DevKitC)

| Python → board | Board → Python |
|---|---|
| `{"id":n,"cmd":"whoami"}` | `{"id":n,"ok":1,"role":"verifier","chip":"<efuse MAC>","board":"esp32_devkitc"}` |
| `{"id":n,"cmd":"ping"}` | `{"id":n,"ok":1}` |
| `{"id":n,"cmd":"watch","pins":[...]}` | `{"id":n,"ok":1,"levels":{"32":1,...},"skipped":[...]}`, then `{"evt":"pin","pin":p,"v":0/1}` on each debounced change (INPUT_PULLUP) |
| `{"id":n,"cmd":"blink","pin":p,"hz":2,"secs":3}` | `{"evt":"led","pin":p,"v":0/1}` per toggle, then `{"id":n,"ok":1}`; `err:"pin_low_unsafe"` if the pin reads LOW with pull-up |
| `{"id":n,"cmd":"run","in":32,"out":25}` | `ok`; output follows input (LOW → LED on) with `led` events |
| `{"id":n,"cmd":"idle"}` | `ok`; every pin back to INPUT |

Only pins 4, 13, 14, 16–19, 21–23, 25–27, 32, 33 are ever touched. Input-only pins 34–39 have no
pull-up, so they can't be watched.
