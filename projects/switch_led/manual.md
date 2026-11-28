# Kit 01 — Light it up with a switch

You will need: ESP32 DevKit, half breadboard, 220 Ω resistor, 5 mm LED, push button, 2 jumper wires.

1. Seat the ESP32 across the centre gap of the breadboard.
2. Connect a 220 Ω resistor from GPIO 25 to an empty row.
3. Insert the LED: long leg to the resistor, short leg to the GND rail. Jumper the GND rail to GND.
4. Wire the push button between GPIO 32 and GND. The code enables the internal pull-up on the switch pin.
5. Upload the sketch. Pressing the button lights the LED.
