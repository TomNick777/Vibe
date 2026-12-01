"""Run the actual ESP32 streaming worker with deterministic arrival/underrun hooks."""
import os
import subprocess
from pathlib import Path

import numpy as np

from m5vibe.reply_audio import encode_adpcm


def test_stream_worker_starts_before_end_and_handles_truncation(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = root / ".tools/msys64/ucrt64/bin/g++.exe"
    (tmp_path / "freertos").mkdir()
    (tmp_path / "freertos/FreeRTOS.h").write_text(
        "#pragma once\n#define pdPASS 1\n#define pdMS_TO_TICKS(x) (x)\nusing TickType_t = unsigned;\n")
    (tmp_path / "freertos/task.h").write_text(r'''
#pragma once
inline void (*pending_task)(void*) = nullptr;
inline void* pending_arg;
inline unsigned ticks = 0;
inline int xTaskCreate(void (*task)(void*), const char*, unsigned, void* arg, unsigned, void*) {
    pending_task = task; pending_arg = arg; return 1;
}
inline void vTaskDelete(void*) {}
inline void vTaskDelay(unsigned delay) { ticks += delay; }
inline unsigned xTaskGetTickCount() { return ticks; }
''')
    (tmp_path / "esp_heap_caps.h").write_text(r'''
#pragma once
#include <cstdlib>
inline unsigned allocated = 0;
#define MALLOC_CAP_SPIRAM 0
#define MALLOC_CAP_8BIT 0
inline void* heap_caps_malloc(size_t n, int) { ++allocated; return std::malloc(n); }
inline void heap_caps_free(void* p) { if (p) { --allocated; std::free(p); } }
''')
    (tmp_path / "hal.h").write_text(r'''
#pragma once
#include <vector>
#include <cstdint>
#include <cassert>
inline std::vector<int16_t> captured;
inline void (*arrival_hook)() = nullptr;
struct Hal {
    void audioPlay(std::vector<int16_t>& data, bool async, bool silence) {
        assert(!async && !silence);
        captured.insert(captured.end(), data.begin(), data.end());
        if (arrival_hook) { auto hook = arrival_hook; arrival_hook = nullptr; hook(); }
    }
};
inline Hal& GetHAL() { static Hal hal; return hal; }
''')
    (tmp_path / "ask_reply_audio.cpp").write_text(
        (root / "main/hal/ask_reply_audio.cpp").read_text(encoding="utf-8"), encoding="utf-8")
    source = tmp_path / "stream.cpp"
    source.write_text(r'''
#include "ask_reply_audio.h"
#include "hal.h"
#include "esp_heap_caps.h"
#include "freertos/task.h"
#include <fstream>
#include <iterator>
#include <cstring>
std::vector<uint8_t> raw;
constexpr size_t prefill = 32 * 164;
void remaining() {
    // The first 100ms reached I2S while the remaining 19.36s had not arrived.
    assert(captured.size() == 4410);
    assert(ask_reply_audio::append_stream(prefill, raw.data() + prefill, raw.size() - prefill));
    assert(ask_reply_audio::finish_stream());
}
int main(int argc, char** argv) {
    assert(argc == 3);
    std::ifstream in(argv[1], std::ios::binary);
    raw.assign(std::istreambuf_iterator<char>(in), {});
    assert(raw.size() == 164000);
    assert(!ask_reply_audio::begin_stream(raw.size() - 1, 320000));
    assert(allocated == 0);
    assert(ask_reply_audio::begin_stream(raw.size(), 320000));
    assert(!ask_reply_audio::begin_stream(raw.size(), 320000));
    assert(allocated == 1);
    assert(!ask_reply_audio::finish_stream());
    assert(!ask_reply_audio::append_stream(164, raw.data(), 164));
    auto bad = raw; bad[2] = 89;
    assert(!ask_reply_audio::append_stream(0, bad.data(), 164));
    assert(!ask_reply_audio::append_stream(0, raw.data(), 165));
    assert(ask_reply_audio::append_stream(0, raw.data(), prefill));
    arrival_hook = remaining;
    pending_task(pending_arg);
    assert(!ask_reply_audio::busy() && allocated == 0);
    assert(captured.size() == 882000 + 4410);
    std::ofstream out(argv[2], std::ios::binary);
    out.write(reinterpret_cast<char*>(captured.data()), captured.size() * 2);
    out.close();
    for (int mode = 0; mode < 3; ++mode) {
        captured.clear(); ticks = 0;
        assert(ask_reply_audio::begin_stream(raw.size(), 320000));
        if (mode != 0) assert(ask_reply_audio::append_stream(0, raw.data(), prefill));
        if (mode == 2) arrival_hook = [] { ask_reply_audio::cancel(); };
        pending_task(pending_arg);
        assert(!ask_reply_audio::busy() && allocated == 0);
        assert(captured.size() >= 4410 && captured.size() < 882000);
        for (size_t i = captured.size() - 4410; i < captured.size(); ++i) assert(captured[i] == 0);
        assert(!ask_reply_audio::append_stream(prefill, raw.data(), 164));
        assert(!ask_reply_audio::finish_stream());
    }
}
''')
    executable = tmp_path / "stream.exe"
    environment = os.environ.copy()
    environment["PATH"] = str(compiler.parent) + os.pathsep + environment.get("PATH", "")
    subprocess.run([str(compiler), "-static", "-std=c++17", "-I", str(tmp_path),
                    "-I", str(root / "main/hal"), str(source), str(tmp_path / "ask_reply_audio.cpp"),
                    str(root / "main/hal/ima_adpcm.cpp"), "-o", str(executable)],
                   check=True, capture_output=True, env=environment)
    from test_reply_audio import decode_blocks
    samples = (np.sin(np.arange(320000) * 0.06) * 12000).astype("<i2")
    raw = encode_adpcm(samples.tobytes())
    packet_path, pcm_path = tmp_path / "audio.adpcm", tmp_path / "output.pcm"
    packet_path.write_bytes(raw)
    subprocess.run([str(executable), str(packet_path), str(pcm_path)], check=True, timeout=10)
    output = np.frombuffer(pcm_path.read_bytes(), dtype="<i2")
    decoded = decode_blocks(raw).astype(float)
    expected = np.interp(np.arange(882000) * 16000 / 44100, np.arange(320000), decoded)
    np.testing.assert_allclose(output[:882000], expected, atol=1)
    assert not np.any(output[882000:])
