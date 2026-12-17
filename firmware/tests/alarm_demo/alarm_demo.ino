// SismoEv test 10 — alarm demo: event_logger detection + local alarm rules + OLED status screen.
//   DEPREM - GUCLU : relay cuts the load (GPIO26 released), siren (GPIO27), red LED blinks
//                    -> stays until B1 (power restore). B3 mutes the siren only.
//   DEPREM - HAFIF : yellow LED on + 3 short beeps, no power cut, clears after 15 s
//   SAHTE          : yellow LED blinks twice, no sound
//   Normal         : green LED on, relay on (load powered)
// Buttons: B1 (32) = restore, B2 (33) = test alarm, B3 (14) = mute.
// Labels for logging: type g / h / v in the Serial Monitor.
// Original header:
// SismoEv test 09 — event logger: measures each shake/knock with both MPU6050s, piezo and spring switch
// and prints one summary line per event, plus a first-guess decision.
// The numbers are used to set the real thresholds (docs/detection.md).
// Serial Monitor 115200.
//
// Per event:
//   sure      : how long the shaking lasted (ms)
//   tepe M1/M2: strongest shaking of each sensor (m/s2, gravity removed)
//   ritim     : back-and-forth rate (Hz) of each sensor
//   anahtar   : did the spring switch fire
//   piezo     : strongest piezo spike (ADC counts above its resting level, GPIO34)

#include <Wire.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

// ---- starting thresholds (to be tuned from recorded data) ----
const float START_THR   = 0.8;   // m/s2: shaking above this starts an event
const float END_THR     = 0.5;   // m/s2: below this (both sensors) for QUIET_MS ends it
const unsigned long QUIET_MS = 400;
const unsigned long MIN_QUAKE_MS = 1000;  // shorter = knock
const float MIN_HZ = 0.8, MAX_HZ = 12.0;  // quake-like rhythm
const float SENSOR_AGREE = 1.0;           // both sensors must peak above this
const float STRONG_PEAK  = 3.5;           // m/s2: above = strong, below = light (set from labelled tests 2026-12-17)
const float AGREE_RATIO  = 3.0;           // one sensor peaking >3x the other = glitch / local hit, not a quake
const float GLITCH_DYN   = 60.0;          // m/s2: a jump this big in one sample is a bad I2C read (range is 8 g)
const int   PIEZO_SOLO   = 800;           // piezo spike that is reported on its own (below = noise)
const float CROSS_HYST   = 0.3;           // m/s2: minimum wiggle counted when measuring rhythm
const float CROSS_FRAC   = 0.3;           // ...and at least this share of the event's peak

const int SW = 18;
const int PIEZO = 34;   // analog piezo disk signal
float piezoBase = 0; bool piezoPrimed = false;
int piezoPeak = 0;      // biggest spike during the current event
const int BTN_RESTORE = 32, BTN_TEST = 33, BTN_MUTE = 14, BUZZER = 27, RELAY = 26;
const int LED_G = 16, LED_Y = 17, LED_R = 4;
Adafruit_SSD1306 oled(128, 64, &Wire, -1);
bool oledOk = false;
// last event, shown on the OLED
char lastVerdict[24] = "-";
float lastP1 = 0, lastP2 = 0; int lastPiezo = 0; unsigned long lastDur = 0, lastNo = 0;
float liveLoud = 0;
enum State { ST_NORMAL, ST_WARN, ST_ALARM };
State state = ST_NORMAL;
bool muted = false;
unsigned long stateMs = 0, fakeMs = 0 - 5000UL;
int beepsLeft = 0;
unsigned long beepMs = 0;

void enterState(State s) {
  state = s; stateMs = millis();
  if (s == ST_ALARM) { muted = false; Serial.println(">>> ALARM: elektrik kesildi, siren caliyor (B3 = sustur, B1 = geri ac)"); }
  if (s == ST_WARN)  { beepsLeft = 3; beepMs = millis(); Serial.println(">>> UYARI: hafif sarsinti, elektrik kesilmedi"); }
  if (s == ST_NORMAL){ muted = false; Serial.println(">>> NORMAL: elektrik acik"); }
}

void updateOutputs() {
  unsigned long now = millis();
  bool blink = (now / 300) % 2;
  // Relay module is LOW-level trigger and driven straight from the pin (no MOSFET):
  // ON = OUTPUT LOW (IN pulled to GND), OFF = INPUT (module's own pull-up switches it off).
  static int relayState = -1;
  int want = state == ST_ALARM ? 0 : 1;   // 1 = load powered
  if (want != relayState) {
    relayState = want;
    if (want) { pinMode(RELAY, OUTPUT); digitalWrite(RELAY, LOW); }
    else      { pinMode(RELAY, INPUT); }
  }
  digitalWrite(LED_G, state == ST_NORMAL ? HIGH : LOW);
  digitalWrite(LED_R, state == ST_ALARM ? blink : LOW);
  bool fakeBlink = (now - fakeMs < 1200) && ((now - fakeMs) / 300) % 2 == 0;
  digitalWrite(LED_Y, state == ST_WARN || fakeBlink ? HIGH : LOW);
  bool buzz = false;
  if (state == ST_ALARM && !muted) buzz = blink;
  if (state == ST_WARN && beepsLeft > 0) {
    unsigned long t = now - beepMs;
    buzz = t < 150;
    if (t >= 400) { beepsLeft--; beepMs = now; }
  }
  digitalWrite(BUZZER, buzz ? HIGH : LOW);
  if (state == ST_WARN && now - stateMs > 15000) enterState(ST_NORMAL);
}
Adafruit_MPU6050 mpu[2];
bool ok[2] = {false, false};

volatile bool swFired = false;
void IRAM_ATTR onSwitch() { swFired = true; }

struct Track {
  float base[3] = {0, 0, 0};   // slow average = gravity + tilt
  bool primed = false;
  float peak = 0;
  int samples = 0, zeroSamples = 0;   // to tell if the sensor kept sending data
  int crossX = 0, crossY = 0;
  int signX = 0, signY = 0;
};
Track tr[2];

// Label typed in the Serial Monitor before a trial: g = guclu, h = hafif, v = vurus
char label = '-';
bool inEvent = false;
unsigned long startMs = 0, lastLoudMs = 0, eventNo = 0;

float readDyn(int i, float &dx, float &dy) {
  sensors_event_t a, g, t;
  mpu[i].getEvent(&a, &g, &t);
  float v[3] = {a.acceleration.x, a.acceleration.y, a.acceleration.z};
  // A sensor that lost its wires keeps returning the very same numbers (or all zeros);
  // a working one always changes in the last digits because of noise.
  static float prev[2][3];
  static int sameRun[2] = {0, 0};
  bool same = (v[0] == prev[i][0] && v[1] == prev[i][1] && v[2] == prev[i][2]);
  for (int j = 0; j < 3; j++) prev[i][j] = v[j];
  sameRun[i] = same ? sameRun[i] + 1 : 0;
  bool stuck = sameRun[i] >= 5;
  static unsigned long lastWarn[2] = {0, 0};
  if (stuck && millis() - lastWarn[i] > 2000) {
    Serial.printf("UYARI: MPU #%d veri vermiyor - kablolarini kontrol et\n", i + 1);
    lastWarn[i] = millis();
  }
  if (inEvent) { tr[i].samples++; if (stuck) tr[i].zeroSamples++; }
  if (stuck) { dx = dy = 0; return 0; }   // ignore a dead sensor instead of reading its stale numbers
  Track &k = tr[i];
  if (!k.primed) { for (int j = 0; j < 3; j++) k.base[j] = v[j]; k.primed = true; }
  {
    float gx = v[0] - k.base[0], gy = v[1] - k.base[1], gz = v[2] - k.base[2];
    if (sqrtf(gx * gx + gy * gy + gz * gz) > GLITCH_DYN) { dx = dy = 0; return 0; }   // corrupt read: skip it
  }
  float d[3];
  for (int j = 0; j < 3; j++) {
    d[j] = v[j] - k.base[j];
    k.base[j] += 0.02f * d[j];   // about 0.5 s time constant at 100 Hz
  }
  dx = d[0]; dy = d[1];
  return sqrtf(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
}

void countCross(int &sign, int &count, float val, float peak) {
  float h = max(CROSS_HYST, CROSS_FRAC * peak);
  int s = val > h ? 1 : (val < -h ? -1 : 0);
  if (s != 0 && s != sign) { if (sign != 0) count++; sign = s; }
}

void resetTracks() {
  for (int i = 0; i < 2; i++) {
    tr[i].peak = 0; tr[i].samples = tr[i].zeroSamples = 0; tr[i].crossX = tr[i].crossY = 0; tr[i].signX = tr[i].signY = 0;
  }
  swFired = false;
  piezoPeak = 0;
}

void finishEvent(unsigned long now) {
  eventNo++;
  unsigned long dur = lastLoudMs - startMs;
  float secs = max(dur, 1UL) / 1000.0f;
  float hz[2];
  for (int i = 0; i < 2; i++) hz[i] = max(tr[i].crossX, tr[i].crossY) / 2.0f / secs;

  // Only sensors that kept sending data during the event take part in the decision.
  bool alive[2];
  int nAlive = 0;
  for (int i = 0; i < 2; i++) {
    alive[i] = ok[i] && tr[i].samples > 0 && tr[i].zeroSamples * 2 < tr[i].samples;
    if (alive[i]) nAlive++;
  }
  float hzMain = 0, peakAvg = 0;
  bool bothAgree = true;
  for (int i = 0; i < 2; i++) if (alive[i]) {
    hzMain += hz[i] / nAlive;
    peakAvg += tr[i].peak / nAlive;
    if (tr[i].peak <= SENSOR_AGREE) bothAgree = false;
  }

  const char *verdict;
  if (nAlive == 0)                              verdict = "SENSOR YOK (kablolari kontrol et)";
  else if (dur < MIN_QUAKE_MS)                  verdict = "SAHTE (kisa darbe)";
  else if (!bothAgree)                          verdict = "SAHTE (sensorler uyusmuyor)";
  else if (nAlive == 2 && max(tr[0].peak, tr[1].peak) > AGREE_RATIO * min(tr[0].peak, tr[1].peak))
                                                verdict = "SAHTE (sensorler uyusmuyor)";
  else if (hzMain < MIN_HZ || hzMain > MAX_HZ)  verdict = "SAHTE (ritim uymuyor)";
  else if (peakAvg >= STRONG_PEAK)              verdict = "DEPREM - GUCLU";
  else                                          verdict = "DEPREM - HAFIF";
  for (int i = 0; i < 2; i++) if (ok[i] && !alive[i])
    Serial.printf("  (MPU #%d bu olayda veri vermedi, karara katilmadi)\n", i + 1);

  const char *shortV = strncmp(verdict, "DEPREM - GUCLU", 14) == 0 ? "DEPREM GUCLU"
                     : strncmp(verdict, "DEPREM - HAFIF", 14) == 0 ? "DEPREM HAFIF"
                     : strncmp(verdict, "SENSOR", 6) == 0 ? "SENSOR YOK" : "SAHTE";
  strncpy(lastVerdict, shortV, sizeof(lastVerdict) - 1);
  lastP1 = tr[0].peak; lastP2 = tr[1].peak; lastPiezo = piezoPeak; lastDur = dur; lastNo = eventNo;
  if (strncmp(verdict, "DEPREM - GUCLU", 14) == 0) enterState(ST_ALARM);
  else if (strncmp(verdict, "DEPREM - HAFIF", 14) == 0) { if (state != ST_ALARM) enterState(ST_WARN); }
  else fakeMs = millis();
  Serial.printf("[%c] Olay %lu | sure %lu ms | tepe M1 %.1f M2 %.1f | ritim M1 %.1f Hz M2 %.1f Hz | anahtar %s | piezo %d | => %s\n",
                label, eventNo, dur, tr[0].peak, tr[1].peak, hz[0], hz[1], swFired ? "evet" : "hayir", piezoPeak, verdict);
}

void drawOled() {
  if (!oledOk) return;
  oled.clearDisplay();
  oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(2);
  oled.setCursor(0, 0);
  if (state == ST_ALARM)     oled.print(muted ? "ALARM(S)" : "ALARM!");
  else if (state == ST_WARN) oled.print("UYARI");
  else                       oled.print("NORMAL");
  oled.setTextSize(1);
  oled.setCursor(0, 18);
  oled.printf("Elektrik: %s", state == ST_ALARM ? "KESIK" : "ACIK");
  oled.setCursor(0, 28);
  oled.printf("Son #%lu: %s", lastNo, lastVerdict);
  oled.setCursor(0, 38);
  oled.printf("M1 %.1f M2 %.1f %lums", lastP1, lastP2, lastDur);
  oled.setCursor(0, 48);
  oled.printf("Piezo %d  Anlik %.1f", lastPiezo, liveLoud);
  // live shaking bar (full width = 10 m/s2)
  int w = (int)min(127.0f, liveLoud * 12.7f);
  oled.fillRect(0, 59, w, 4, SSD1306_WHITE);
  oled.display();
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Wire.begin(21, 22);
  Wire.setClock(400000);
  ok[0] = mpu[0].begin(0x68, &Wire);
  ok[1] = mpu[1].begin(0x69, &Wire);
  Serial.printf("MPU #1 %s, MPU #2 %s\n", ok[0] ? "OK" : "YOK", ok[1] ? "OK" : "YOK");
  for (int i = 0; i < 2; i++) if (ok[i]) {
    mpu[i].setAccelerometerRange(MPU6050_RANGE_8_G);
    mpu[i].setFilterBandwidth(MPU6050_BAND_44_HZ);
  }
  pinMode(BTN_RESTORE, INPUT_PULLUP); pinMode(BTN_TEST, INPUT_PULLUP); pinMode(BTN_MUTE, INPUT_PULLUP);
  pinMode(BUZZER, OUTPUT); digitalWrite(BUZZER, LOW);
  pinMode(RELAY, INPUT);   // relay off until enterState() decides
  pinMode(LED_G, OUTPUT); pinMode(LED_Y, OUTPUT); pinMode(LED_R, OUTPUT);
  pinMode(SW, INPUT_PULLUP);
  analogSetPinAttenuation(PIEZO, ADC_11db);   // full 0-3.3 V range
  attachInterrupt(digitalPinToInterrupt(SW), onSwitch, CHANGE);
  Serial.println("Hazir. 3 sn dokunma (sensorler oturuyor).");
  Serial.println("Butonlar: B1 = elektrigi geri ac, B2 = alarm testi, B3 = sireni sustur");
  Serial.println("Etiket (istege bagli): Seri Monitore g / h / v yazip Enter");
  delay(3000);
  Wire.beginTransmission(0x3C);
  oledOk = Wire.endTransmission() == 0 && oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  Serial.println(oledOk ? "OLED OK" : "OLED YOK");
  enterState(ST_NORMAL);
}

void loop() {
  static bool lastBtn[3] = {false, false, false};
  const int pins[3] = {BTN_RESTORE, BTN_TEST, BTN_MUTE};
  for (int b = 0; b < 3; b++) {
    bool down = digitalRead(pins[b]) == LOW;
    static unsigned long lastChange[3] = {0, 0, 0};
    if (down != lastBtn[b] && millis() - lastChange[b] < 80) continue;   // ignore contact bounce
    if (down != lastBtn[b]) lastChange[b] = millis();
    if (down && !lastBtn[b]) {
      if (b == 0) {
        // Safety: power is never restored while the ground is still shaking.
        if (inEvent) Serial.println("B1: sarsinti suruyor, elektrik ACILMADI. Sarsinti bitince tekrar bas.");
        else { Serial.println("B1: elektrik geri acildi"); enterState(ST_NORMAL); }
      }
      if (b == 1) { Serial.println("B2: alarm testi"); enterState(ST_ALARM); }
      if (b == 2 && state == ST_ALARM) { muted = true; Serial.println("B3: siren susturuldu (elektrik kapali kalir)"); }
    }
    lastBtn[b] = down;
  }
  updateOutputs();
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 'g' || c == 'h' || c == 'v') {
      label = c;
      Serial.printf("Etiket: %s\n", c == 'g' ? "GUCLU sallama" : c == 'h' ? "HAFIF sallama" : "VURUS");
    }
  }
  // Piezo spikes are very short, so it is read on every pass, not only at 100 Hz.
  int raw = analogRead(PIEZO);
  if (!piezoPrimed) { piezoBase = raw; piezoPrimed = true; }
  int spike = abs(raw - (int)piezoBase);
  if (inEvent) piezoPeak = max(piezoPeak, spike);
  else piezoBase += 0.001f * (raw - piezoBase);   // resting level, updated only while quiet
  static unsigned long lastPiezoMsg = 0;
  if (!inEvent && spike > PIEZO_SOLO && millis() - lastPiezoMsg > 1000) {   // piezo felt something the MPUs did not
    Serial.printf("  piezo tek basina: %d\n", spike);
    lastPiezoMsg = millis();
  }

  static unsigned long next = millis();
  unsigned long now = millis();
  if ((long)(now - next) < 0) return;
  next += 10;  // 100 Hz

  float m[2] = {0, 0};
  for (int i = 0; i < 2; i++) if (ok[i]) {
    float dx, dy;
    m[i] = readDyn(i, dx, dy);
    if (inEvent) {
      tr[i].peak = max(tr[i].peak, m[i]);
      countCross(tr[i].signX, tr[i].crossX, dx, tr[i].peak);
      countCross(tr[i].signY, tr[i].crossY, dy, tr[i].peak);
    }
  }
  float loud = max(m[0], m[1]);
  liveLoud = 0.8f * liveLoud + 0.2f * loud;
  static unsigned long lastDraw = 0;
  // a full screen update takes ~25 ms, so skip it while an event is being measured
  if (!inEvent && now - lastDraw > 250) { lastDraw = now; drawOled(); }

  if (!inEvent && loud > START_THR) {
    inEvent = true; startMs = lastLoudMs = now; resetTracks();
    for (int i = 0; i < 2; i++) tr[i].peak = m[i];
  } else if (inEvent) {
    if (loud > END_THR) lastLoudMs = now;
    else if (now - lastLoudMs > QUIET_MS) { inEvent = false; finishEvent(now); }
  }
}
