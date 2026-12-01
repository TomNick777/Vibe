#include "ask_reply_audio.h"
#include "hal.h"
#include "ima_adpcm.h"
#include <atomic>
#include <algorithm>
#include <vector>
#include <memory>
#include <mutex>
#include <cstring>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

namespace {
std::atomic<uint32_t> generation{0};
std::atomic<bool> playing{false};
struct Job {
    uint8_t* data;
    size_t bytes;
    size_t samples;
    uint32_t generation;
    std::atomic<size_t> available{0};
    std::atomic<bool> finished{false};
    ~Job() { heap_caps_free(data); }
};
std::mutex active_mutex;
std::shared_ptr<Job> active;

void render(std::shared_ptr<Job> job)
{
    int16_t decoded[320];
    int16_t following[320];
    size_t current_block = SIZE_MAX;
    std::vector<int16_t> output;
    output.reserve(4410);  // 100ms, bounded; never expand the whole 20s PCM in RAM.
    const size_t count = ask_reply_audio::output_samples(static_cast<uint32_t>(job->samples));
    bool valid = true;
    TickType_t progress_at = xTaskGetTickCount();
    size_t observed = 0;
    // 640ms prefill; complete short replies may start immediately.
    while (job->available.load() < std::min(job->bytes, size_t(32 * 164)) && !job->finished.load() &&
           generation.load() == job->generation) {
        if (xTaskGetTickCount() - progress_at > pdMS_TO_TICKS(8000)) { valid = false; break; }
        vTaskDelay(pdMS_TO_TICKS(5));
    }
    observed = job->available.load();
    progress_at = xTaskGetTickCount();
    for (size_t i = 0; valid && i < count && generation.load() == job->generation; ++i) {
        const uint64_t position = static_cast<uint64_t>(i) * 16000;
        const size_t sample = position / 44100;
        const size_t block = sample / 320;
        if (block != current_block) {
            const size_t needed = std::min(job->bytes, (block + 2) * 164);
            while (job->available.load() < needed && generation.load() == job->generation && valid) {
                const size_t received = job->available.load();
                if (received != observed) { observed = received; progress_at = xTaskGetTickCount(); }
                if (job->finished.load() || xTaskGetTickCount() - progress_at > pdMS_TO_TICKS(2000)) {
                    valid = false; break;
                }
                vTaskDelay(pdMS_TO_TICKS(5));
            }
            if (!valid || generation.load() != job->generation) break;
            valid = ima_adpcm::decode(job->data + block * 164, 164, decoded);
            if ((block + 1) * 320 < job->samples)
                valid = valid && ima_adpcm::decode(job->data + (block + 1) * 164, 164, following);
            current_block = block;
        }
        if (!valid) break;
        const int a = decoded[sample % 320];
        const int b = sample + 1 >= job->samples ? a : sample % 320 == 319 ? following[0] : decoded[sample % 320 + 1];
        output.push_back(static_cast<int16_t>(a + (b - a) * static_cast<int64_t>(position % 44100) / 44100));
        if (output.size() == 4410 || i + 1 == count) {
            // Run in a worker, never the NimBLE/UI task. No silence between chunks.
            GetHAL().audioPlay(output, false, false);
            output.clear();
            vTaskDelay(1);
        }
    }
    // Flush the final DMA buffers after completion, cancellation or decode failure.
    output.assign(4410, 0);
    GetHAL().audioPlay(output, false, false);
    progress_at = xTaskGetTickCount();
    while (!job->finished.load() && generation.load() == job->generation &&
           xTaskGetTickCount() - progress_at < pdMS_TO_TICKS(2000)) vTaskDelay(pdMS_TO_TICKS(5));
    {
        std::lock_guard<std::mutex> lock(active_mutex);
        if (active == job) active.reset();
    }
}
void play(void* argument)
{
    auto* owner = static_cast<std::shared_ptr<Job>*>(argument);
    render(*owner);  // Unwind vectors/shared ownership before FreeRTOS deletes the task.
    delete owner;
    playing = false;
    vTaskDelete(nullptr);
}
}  // namespace

namespace ask_reply_audio {
bool launch(uint8_t* data, size_t bytes, size_t samples, bool complete)
{
    if (!data || samples == 0 || samples > kMaxSamples || bytes > kMaxBytes ||
        bytes != ((samples + 319) / 320) * 164) return false;
    bool expected = false;
    if (!playing.compare_exchange_strong(expected, true)) return false;
    auto job = std::make_shared<Job>();
    job->data = data;
    job->bytes = bytes;
    job->samples = samples;
    job->generation = generation.load();
    job->available = complete ? bytes : 0;
    job->finished = complete;
    {
        std::lock_guard<std::mutex> lock(active_mutex);
        active = job;
    }
    auto* owner = new (std::nothrow) std::shared_ptr<Job>(job);
    if (!owner || xTaskCreate(play, "ask_reply_audio", 4096, owner, 4, nullptr) != pdPASS) {
        job->data = nullptr;  // The caller still owns the buffer after failed launch.
        { std::lock_guard<std::mutex> lock(active_mutex); active.reset(); }
        delete owner;
        playing = false;
        return false;
    }
    return true;
}
bool queue(uint8_t* data, size_t bytes, size_t samples) { return launch(data, bytes, samples, true); }
bool begin_stream(size_t bytes, size_t samples)
{
    if (bytes > kMaxBytes || samples > kMaxSamples || !samples || bytes != ((samples + 319) / 320) * 164)
        return false;
    auto* data = static_cast<uint8_t*>(heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!data) return false;
    if (launch(data, bytes, samples, false)) return true;
    heap_caps_free(data);
    return false;
}
bool append_stream(size_t offset, const uint8_t* data, size_t bytes)
{
    std::lock_guard<std::mutex> lock(active_mutex);
    if (!active || active->generation != generation.load() || active->finished.load() || !data || !bytes ||
        bytes % 164 || offset != active->available.load() || offset > active->bytes || bytes > active->bytes - offset)
        return false;
    for (size_t i = 0; i < bytes; i += 164)
        if (data[i + 2] > 88 || data[i + 3]) return false;
    memcpy(active->data + offset, data, bytes);
    active->available.store(offset + bytes);
    return true;
}
bool finish_stream()
{
    std::lock_guard<std::mutex> lock(active_mutex);
    if (!active || active->generation != generation.load() || active->available.load() != active->bytes)
        return false;
    active->finished = true;
    return true;
}
void cancel() { ++generation; }
bool busy() { return playing.load(); }
}  // namespace ask_reply_audio
