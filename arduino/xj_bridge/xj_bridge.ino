// XJ SCI bridge: USB serial <-> Chrysler SCI bus (OBD1 SBEC engine computer).
//
// Turns a 5 V Arduino (Nano, Uno or Mega) into a USB adapter for the 7812.5 baud
// SCI line on 1991-1995 Jeep/Chrysler engine computers. OBD1 SCI is electrically
// inverted compared to a normal serial port; SoftwareSerial's inverse_logic flag
// handles that, so no inverter chip is needed.
//
// Wiring (as tested on a 1994 Cherokee 4.0, see docs/wiring.md):
//   D10 (Arduino RX) <---------------------- PCM SCI-TX  (the PCM talks on this one)
//   D11 (Arduino TX) ----------------------> PCM SCI-RX  (the PCM listens on this one)
//   GND              <---------------------- diagnostic connector ground
// No external pull-up on D10: on the test car a 1k pull-up to 5 V held the line high and nothing
// was ever received. The Nano's internal pull-up (enabled below) is enough.
//
// Engine sensors the computer doesn't report (version 1.1, Dec 2026; 1.2 adds pull-ups on A0/A1; see docs/build-guide.pdf):
//   A0 <---- oil pressure sender signal (3-wire sender, 0.5-4.5 V = 0-150 psi)
//            no resistor: from 1.2 the Nano's own pull-up holds an unplugged A0 at 5 V, which the dash shows as NO SENSOR
//   A1 <---- trans temperature sender (2-wire GM-style thermistor, other leg to GND)
//            plus a 2.2k resistor 5V -> A1 (the pull-up the thermistor works against; the Nano's own
//            pull-up, on from 1.2, sits in parallel, so the dash uses about 2.07k)
// Both senders run off the Nano's own 5 V, the same reference its analog inputs use, so a low
// USB voltage cancels out.
//
// USB protocol (115200 baud):
//   On reset the bridge prints "XJBRIDGE 1.2" and waits for text commands:
//     PROBE   -> "IDLE HIGH% <0-100>"  how often D10 reads high over 200 ms
//     GO I    -> "OK INVERTED"         start bridging, inverted logic (OBD1)
//     GO N    -> "OK NORMAL"           start bridging, normal logic
//     ANALOG  -> "ANALOG <a0> <a1>"    the two sensor inputs, each the sum of 4 readings (0-4092)
//     GO IA   -> "OK INVERTED ANALOG"  like GO I, plus sensor frames (below)
//     GO NA   -> "OK NORMAL ANALOG"
//   After GO, every byte is passed straight through in both directions until reset.
//   After GO IA / GO NA, the PC -> PCM direction is unchanged, but toward the PC:
//     - a PCM byte 0x7D or 0x7E is sent as 0x7D followed by the byte XOR 0x20
//     - every 200 ms a sensor frame: 0x7E, A0 high, A0 low, A1 high, A1 low, checksum
//       (checksum = the four bytes added, low 8 bits; each of the five bytes escaped like PCM bytes)
//     So a bare 0x7E always starts a frame; the PC strips frames out and sees the PCM bytes unchanged.
//   Send one byte at a time and wait for its echo: SoftwareSerial blocks
//   interrupts while it transmits, so a burst from the PC could be dropped.

#include <SoftwareSerial.h>

const uint8_t SCI_RX_PIN = 10;
const uint8_t SCI_TX_PIN = 11;
const long USB_BAUD = 115200;
const long SCI_BAUD = 7812;  // nominal 7812.5 baud
const uint8_t OIL_PIN = A0;
const uint8_t TRANS_PIN = A1;
const uint16_t FRAME_EVERY_MS = 200;
const uint8_t FRAME_START = 0x7E;
const uint8_t ESCAPE = 0x7D;

SoftwareSerial *sci = nullptr;
bool analogFrames = false;
uint32_t lastFrame = 0;

void setup() {
  pinMode(SCI_RX_PIN, INPUT_PULLUP);
  pinMode(SCI_TX_PIN, INPUT);  // don't drive the bus until told to
  // 1.2: internal pull-ups on the sensor inputs, so a sender that isn't connected reads a steady 5 V
  // (shown as NO SENSOR) instead of floating and showing made-up numbers.
  pinMode(OIL_PIN, INPUT_PULLUP);
  pinMode(TRANS_PIN, INPUT_PULLUP);
  Serial.begin(USB_BAUD);
  Serial.println(F("XJBRIDGE 1.2"));
}

// Sum of 4 readings (0-4092): smooths ignition noise and keeps 12 bits.
uint16_t readSensor(uint8_t pin) {
  uint16_t sum = 0;
  for (uint8_t i = 0; i < 4; i++) sum += analogRead(pin);
  return sum;
}

void writeEscaped(uint8_t b) {
  if (b == FRAME_START || b == ESCAPE) {
    Serial.write(ESCAPE);
    Serial.write((uint8_t)(b ^ 0x20));
  } else {
    Serial.write(b);
  }
}

void sendSensorFrame() {
  uint16_t oil = readSensor(OIL_PIN);
  uint16_t trans = readSensor(TRANS_PIN);
  uint8_t body[4] = {(uint8_t)(oil >> 8), (uint8_t)oil, (uint8_t)(trans >> 8), (uint8_t)trans};
  uint8_t sum = 0;
  Serial.write(FRAME_START);
  for (uint8_t i = 0; i < 4; i++) {
    writeEscaped(body[i]);
    sum += body[i];
  }
  writeEscaped(sum);
}

// Percentage of samples where the PCM transmit line reads high over ~200 ms.
uint8_t probeIdle() {
  uint16_t high = 0;
  for (uint16_t i = 0; i < 2000; i++) {
    if (digitalRead(SCI_RX_PIN)) high++;
    delayMicroseconds(100);
  }
  return high / 20;
}

void handleCommands() {
  static char line[16];
  static uint8_t len = 0;

  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') {
      if (len < sizeof(line) - 1) line[len++] = c;
      continue;
    }
    line[len] = 0;
    len = 0;

    if (!strcmp(line, "PROBE")) {
      Serial.print(F("IDLE HIGH% "));
      Serial.println(probeIdle());
    } else if (!strcmp(line, "ANALOG")) {
      Serial.print(F("ANALOG "));
      Serial.print(readSensor(OIL_PIN));
      Serial.print(' ');
      Serial.println(readSensor(TRANS_PIN));
    } else if (!strcmp(line, "GO I") || !strcmp(line, "GO N") || !strcmp(line, "GO IA") || !strcmp(line, "GO NA")) {
      bool inverted = line[3] == 'I';
      analogFrames = line[4] == 'A';
      sci = new SoftwareSerial(SCI_RX_PIN, SCI_TX_PIN, inverted);
      sci->begin(SCI_BAUD);
      digitalWrite(SCI_RX_PIN, HIGH);  // the internal pull-up: the only one this line needs
      Serial.print(inverted ? F("OK INVERTED") : F("OK NORMAL"));
      Serial.println(analogFrames ? F(" ANALOG") : F(""));
      Serial.flush();
      lastFrame = millis();
      return;
    } else {
      Serial.println(F("ERR"));
    }
  }
}

void loop() {
  if (!sci) {
    handleCommands();
    return;
  }
  while (Serial.available()) sci->write((uint8_t)Serial.read());
  if (!analogFrames) {
    while (sci->available()) Serial.write((uint8_t)sci->read());
    return;
  }
  while (sci->available()) writeEscaped((uint8_t)sci->read());
  if (millis() - lastFrame >= FRAME_EVERY_MS) {
    lastFrame = millis();
    sendSensorFrame();
  }
}
