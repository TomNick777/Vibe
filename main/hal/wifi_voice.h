#pragma once
#include <cstdint>
#include <cstddef>
#include <string>

namespace wifi_voice {
void set_enabled(bool enabled);
void select(bool grok);
bool selected();
bool ready();
bool capture_active();
bool begin();
void end(bool cancel = false);
void push(const int16_t* samples, size_t count);
bool configure(const std::string& json);
std::string status();
std::string connection_text();
std::string reply_text();
uint32_t sequence();
uint32_t reply_sequence();
bool busy();
}  // namespace wifi_voice
