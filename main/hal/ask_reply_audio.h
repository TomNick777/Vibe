#pragma once
#include <cstddef>
#include <cstdint>

namespace ask_reply_audio {
constexpr size_t kMaxBytes = 164000;
constexpr size_t kMaxSamples = 320000;
// ESP32 size_t is 32-bit: widen before multiplying, including for replies >6s.
constexpr uint32_t output_samples(uint32_t samples)
{
    return static_cast<uint64_t>(samples) * 44100 / 16000;
}
// Ownership transfers only when queue() succeeds; buffer must be heap_caps_malloc.
bool queue(uint8_t* data, size_t bytes, size_t samples);
// Streaming owns its PSRAM buffer; append complete ADPCM blocks in order.
bool begin_stream(size_t bytes, size_t samples);
bool append_stream(size_t offset, const uint8_t* data, size_t bytes);
bool finish_stream();
void cancel();
bool busy();
}  // namespace ask_reply_audio
