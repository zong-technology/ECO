#include "eyes.h"

// Phase 1 bench target. No panel, network, sensors or actuator pin assignments.
eco::Eyes eyes;
uint32_t lastFrame = 0;

void setup() {
  Serial.begin(115200);
}

void loop() {
  uint32_t now = millis();
  for (int n = 0; n < 64 && Serial.available(); ++n) {
    eyes.feed(Serial.read(), now);
  }
  if (now - lastFrame >= 100) {
    lastFrame = now;
    eco::Frame f = eyes.frame(now);
    Serial.printf("F1 %s %d %d %d %d\n", f.name, f.x, f.y, f.leftHeight, f.rightHeight);
  }
}
