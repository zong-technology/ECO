#include <iostream>
#include <string>

#include "eco_eyes/eyes.h"

// Test harness only. Prefix each input line with simulated millis. A time alone
// advances the display without a heartbeat. Firmware itself has no clock input.
int main() {
  eco::Eyes eyes;
  uint32_t now;
  std::string record;
  while (std::cin >> now && std::getline(std::cin, record)) {
    bool accepted = false;
    if (!record.empty()) {
      if (record.front() != ' ') return 1;
      for (size_t i = 1; i < record.size(); ++i) eyes.feed(record[i], now);
      accepted = eyes.feed('\n', now);
    }
    auto f = eyes.frame(now);
    std::cout << accepted << ' ' << f.name << ' ' << f.x << ' ' << f.y
              << ' ' << f.leftHeight << ' ' << f.rightHeight << std::endl;
  }
}
