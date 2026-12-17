// SismoEv - button + status LED check (new BB-2T4D board)
// Each button lights one LED while held and prints its state:
//   B1 (GPIO32) -> green  (GPIO16)
//   B2 (GPIO33) -> yellow (GPIO17)
//   B3 (GPIO14) -> red    (GPIO4)
// At start all three LEDs blink once. Serial Monitor 115200.

const int BTN[3] = {32, 33, 14};
const int LED[3] = {16, 17, 4};
const char *NAME[3] = {"B1 (32)", "B2 (33)", "B3 (14)"};

void setup() {
  Serial.begin(115200);
  delay(300);
  for (int i = 0; i < 3; i++) {
    pinMode(BTN[i], INPUT_PULLUP);
    pinMode(LED[i], OUTPUT);
  }
  for (int i = 0; i < 3; i++) digitalWrite(LED[i], HIGH);
  delay(500);
  for (int i = 0; i < 3; i++) digitalWrite(LED[i], LOW);
  Serial.println("Buton testi: her butona tek tek bas.");
}

void loop() {
  static unsigned long lastPrint = 0;
  bool down[3];
  for (int i = 0; i < 3; i++) {
    down[i] = digitalRead(BTN[i]) == LOW;
    digitalWrite(LED[i], down[i] ? HIGH : LOW);
  }
  if (millis() - lastPrint > 300) {
    lastPrint = millis();
    Serial.printf("%s:%s  %s:%s  %s:%s\n",
                  NAME[0], down[0] ? "BASILI" : "-",
                  NAME[1], down[1] ? "BASILI" : "-",
                  NAME[2], down[2] ? "BASILI" : "-");
  }
}
