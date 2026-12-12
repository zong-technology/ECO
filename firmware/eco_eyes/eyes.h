#pragma once

#include <stdint.h>
#include <string.h>

namespace eco {
// Display-only protocol. Geometry uses a virtual 128 x 64 canvas, not a panel size.
enum State {
  Boot, Idle, Listening, Thinking, Speaking, Happy, Puzzled, Vision,
  Sleep, Offline, LowBattery, Fault, MicMuted, CameraOff
};
constexpr const char* names[] = {
  "boot", "idle", "listening", "thinking", "speaking", "happy", "puzzled",
  "vision", "sleep", "offline", "low_battery", "fault", "mic_muted", "camera_off"
};

struct Frame {
  const char* name;
  int x, y, leftHeight, rightHeight;
};

class Eyes {
 public:
  // One ASCII record per LF. Drop the entire corrupt record, including its suffix.
  bool feed(char ch, uint32_t now) {
    if (ch != '\n') {
      if (ch < ' ' || ch > '~' || used == sizeof(line) - 1) discard = true;
      if (!discard) line[used++] = ch;
      return false;
    }
    line[used] = '\0';
    bool accepted = !discard && accept(now);
    discard = false;
    used = 0;
    return accepted;
  }

  Frame frame(uint32_t now) {
    if (now - received >= 3000) state = Offline;
    int phase = (now / 100) % 24;
    int pulse = phase % 8;
    if (pulse > 4) pulse = 8 - pulse;
    int height = phase == 22 ? 3 : 28;
    Frame f = {names[state], 0, 0, height, height};
    switch (state) {
      case Boot: f.leftHeight = f.rightHeight = 4 + 6 * pulse; break;
      case Idle: f.y = pulse / 3; break;
      case Listening: f.leftHeight = f.rightHeight = 28 + 2 * pulse; break;
      case Thinking: f.x = 3 * pulse - 6; f.y = -5; break;
      case Speaking: f.leftHeight = f.rightHeight = 20 + 4 * pulse; break;
      case Happy: f.y = -pulse; f.leftHeight = f.rightHeight = 12; break;
      case Puzzled: f.x = 4; f.rightHeight = 12 + pulse; break;
      case Vision: f.x = 4 * pulse - 8; f.leftHeight = f.rightHeight = 20; break;
      case Sleep: f.y = 7; f.leftHeight = f.rightHeight = 3; break;
      case Offline: f.leftHeight = f.rightHeight = 5; break;
      case LowBattery: f.y = 6; f.leftHeight = f.rightHeight = 8 + pulse; break;
      case Fault: f.leftHeight = f.rightHeight = 16; break;
      case MicMuted: f.leftHeight = 6; break;
      case CameraOff: f.rightHeight = 6; break;
    }
    return f;
  }

 private:
  bool accept(uint32_t now) {
    if (strncmp(line, "E1 ", 3) != 0) return false;
    const char* p = line + 3;
    if (*p < '1' || *p > '9') return false;
    uint32_t seq = 0;
    while (*p >= '0' && *p <= '9') {
      uint32_t digit = *p++ - '0';
      if (seq > (UINT32_MAX - digit) / 10) return false;
      seq = seq * 10 + digit;
    }
    if (*p != ' ' || seq <= lastSeq) return false;
    for (unsigned i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
      if (strcmp(p + 1, names[i]) == 0) {
        state = static_cast<State>(i);
        received = now;
        lastSeq = seq;
        return true;
      }
    }
    return false;
  }
  char line[40] = {};
  unsigned used = 0;
  bool discard = false;
  uint32_t received = 0;
  uint32_t lastSeq = 0;
  State state = Boot;
};
}  // namespace eco
