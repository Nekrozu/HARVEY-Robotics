#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>
#include <stdio.h>
#include <string.h>

Adafruit_PWMServoDriver pwm(0x40);
// Actual PCA9685 channel order 0..7.
const int LO[8]   = {270, 100, 100, 100, 320, 330, 320, 300};
const int HI[8]   = {330, 317, 317, 330, 420, 530, 520, 360};
const int HOME[8] = {330, 317, 317, 330, 320, 330, 320, 300};
const int CHANNEL[2][4] = {{0, 1, 2, 3}, {7, 6, 5, 4}};
int current[8] = {330, 317, 317, 330, 320, 330, 320, 300};
int target[8]  = {330, 317, 317, 330, 320, 330, 320, 300};
bool enabled[2] = {false, false};
unsigned long lastCommand[2] = {0, 0};
unsigned long lastStep = 0;
unsigned long lastReport = 0;
bool reportsEnabled = false;
char input[128];
size_t used = 0;
bool overflowed = false;

void holdSide(int side) {
  for (int j = 0; j < 4; ++j) {
    int ch = CHANNEL[side][j];
    target[ch] = current[ch];
  }
}

void holdAll() { holdSide(0); holdSide(1); }

void reportPWM() {
  Serial.print("P");
  for (int ch = 0; ch < 8; ++ch) { Serial.print(' '); Serial.print(current[ch]); }
  Serial.print(' ');
  Serial.println((enabled[0] ? 1 : 0) | (enabled[1] ? 2 : 0));
}

void command(char *line) {
  if (strcmp(line, "F 1") == 0) { reportsEnabled = true; return; }
  if (strcmp(line, "F 0") == 0) { reportsEnabled = false; return; }
  if (strcmp(line, "P") == 0) { reportPWM(); return; }
  if (strcmp(line, "V") == 0) {
    Serial.println("HARVEY BOTH ARMS V1"); // compatible with the previous server
    Serial.println("HARVEY BOTH ARMS V2");
    return;
  }
  if (strcmp(line, "H") == 0) { holdAll(); return; }
  if (strcmp(line, "HL") == 0) { holdSide(0); return; }
  if (strcmp(line, "HR") == 0) { holdSide(1); return; }

  char sideCode, extra;
  int values[4];
  if (sscanf(line, "%c %d %d %d %d %c", &sideCode,
      &values[0], &values[1], &values[2], &values[3], &extra) != 5) return;
  if (sideCode != 'L' && sideCode != 'R') return;
  int side = (sideCode == 'L') ? 0 : 1;
  for (int j = 0; j < 4; ++j) {
    int ch = CHANNEL[side][j];
    if (values[j] < LO[ch] || values[j] > HI[ch]) {
      holdSide(side);
      Serial.println("ERR RANGE");
      return;
    }
  }
  if (!enabled[side]) {
    // Only this arm activates; the other arm stays off until its own trigger.
    // No position feedback: first activation may move immediately to HOME.
    for (int j = 0; j < 4; ++j) {
      int ch = CHANNEL[side][j];
      pwm.setPWM(ch, 0, HOME[ch]);
    }
    enabled[side] = true;
  }
  for (int j = 0; j < 4; ++j) target[CHANNEL[side][j]] = values[j];
  lastCommand[side] = millis();
}

void setup() {
  Serial.begin(115200);
  Wire.begin(21, 22);
  if (!pwm.begin()) {
    Serial.println("ERR PCA9685 NOT FOUND");
    while (true) delay(100);
  }
  for (int ch = 0; ch < 16; ++ch) pwm.setPWM(ch, 0, 4096);
  pwm.setPWMFreq(50);
  Serial.println("HARVEY BOTH ARMS V2");
  Serial.println("OUTPUTS OFF - support each arm before first enable");
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      if (!overflowed) { input[used] = '\0'; command(input); }
      used = 0;
      overflowed = false;
    } else if (c != '\r' && !overflowed) {
      if (used < sizeof(input)-1) input[used++] = c;
      else { overflowed = true; holdAll(); }
    }
  }
  unsigned long now = millis();
  if (reportsEnabled && now - lastReport >= 200) { lastReport = now; reportPWM(); }
  for (int side = 0; side < 2; ++side) {
    if (enabled[side] && now-lastCommand[side] > 500) holdSide(side);
  }
  if (now-lastStep >= 10) {
    lastStep = now;
    for (int side = 0; side < 2; ++side) {
      if (!enabled[side]) continue;
      for (int j = 0; j < 4; ++j) {
        int ch = CHANNEL[side][j];
        if (current[ch] == target[ch]) continue;
        current[ch] += (target[ch] > current[ch]) ? 1 : -1;
        pwm.setPWM(ch, 0, current[ch]);
      }
    }
  }
}
