// SismoEv - relay driven straight from the ESP32, no MOSFET.
// The relay module is LOW-level trigger: IN pulled to GND = relay ON.
// ON  : pin = OUTPUT LOW  (pulls IN to GND, like touching IN to K-)
// OFF : pin = INPUT       (pin lets go, the module's own pull-up turns the relay off)
// We never drive the pin HIGH: 3.3 V is not enough to switch a 5 V module off.
// Wiring: relay IN -> ESP32 GPIO26 directly; relay VCC -> K red (5V), GND -> K blue.
// Serial Monitor 115200. Relay toggles every 3 s; the relay's green LED and the fan follow.

const int RELAY = 26;

void relayOn()  { pinMode(RELAY, OUTPUT); digitalWrite(RELAY, LOW); }
void relayOff() { pinMode(RELAY, INPUT); }

void setup() {
  Serial.begin(115200);
  delay(300);
  relayOff();
  Serial.println("Direkt role testi: 3 sn ACIK / 3 sn KAPALI");
}

void loop() {
  relayOn();  Serial.println("Role ACIK  (yesil LED yanmali, fan donmeli)");
  delay(3000);
  relayOff(); Serial.println("Role KAPALI (yesil LED sonmeli, fan durmali)");
  delay(3000);
}
