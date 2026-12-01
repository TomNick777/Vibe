import os
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest

from m5vibe.protocol import decode_audio
from m5vibe.reply_audio import MAX_ADPCM_BYTES, encode_adpcm


def decode_blocks(raw):
    result = []
    for offset in range(0, len(raw), 164):
        header = struct.pack("<HBBIH", offset // 164, 1, 0, offset // 164 * 320, 320)
        result.extend(decode_audio(header + raw[offset:offset + 164]).pcm)
    return np.array(result, dtype=np.int16)


def test_silence_known_vector_padding_cap_and_roundtrip():
    assert encode_adpcm(bytes(640)) == bytes(164)
    assert encode_adpcm(b"") == b""
    with pytest.raises(ValueError):
        encode_adpcm(b"x")
    samples = (np.sin(np.arange(16000) * 0.06) * 12000).astype("<i2")
    raw = encode_adpcm(samples.tobytes())
    assert len(raw) == 50 * 164
    decoded = decode_blocks(raw).astype(float)
    assert np.sqrt(np.mean((decoded[320:] - samples[320:]) ** 2)) < 150
    assert len(encode_adpcm(bytes(21 * 16000 * 2))) == MAX_ADPCM_BYTES
    assert len(encode_adpcm(samples[:321].tobytes())) == 328


def test_cpp_encoder_decoder_and_reply_assembly(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = root / ".tools/msys64/ucrt64/bin/g++.exe"
    assert compiler.exists(), "Existing C++ checks require the workspace compiler"
    source = tmp_path / "reply_codec.cpp"
    source.write_text(r'''
#include "ima_adpcm.h"
#include "reply_assembly.h"
#include <cassert>
#include <cstdio>
#include <cstring>
int main() {
    ask_reply::TextAssembly text;
    assert(text.accept(1, 1, 2, "e4bd"));
    assert(text.accept(1, 2, 2, "a0e5a5bd"));
    assert(ask_reply::valid_utf8(text.data));
    assert(!text.accept(1, 4, 2, "01"));
    assert(text.data.empty());
    assert(!text.accept(1, 1, 1, "zz"));
    assert(!text.accept(1, 1, 1, std::string(32770, '0')));
    assert(!ask_reply::valid_utf8(std::string("\xc0\x80", 2)));
    assert(!ask_reply::valid_utf8(std::string("\xed\xa0\x80", 3)));
    assert(!ask_reply::valid_utf8(std::string("\xf4\x90\x80\x80", 4)));
    assert(!ask_reply::valid_utf8(std::string("\xe4\xbd", 2)));
    assert(ask_reply::valid_utf8("ASCII"));
    ima_adpcm::Encoder encoder;
    short samples[320], decoded[320];
    for (int block = 0; block < 3; ++block) {
        for (int i = 0; i < 320; ++i) samples[i] = (i * 173 + block * 907) % 60000 - 30000;
        ima_adpcm::Block encoded;
        assert(encoder.encode(samples, 320, encoded));
        unsigned char wire[164];
        wire[0] = encoded.predictor & 255;
        wire[1] = (encoded.predictor >> 8) & 255;
        wire[2] = encoded.step_index;
        wire[3] = 0;
        memcpy(wire + 4, encoded.encoded.data(), 160);
        for (auto byte : wire) printf("%02x", byte);
        printf("\n");
        assert(ima_adpcm::decode(wire, 164, decoded));
        for (auto sample : decoded) printf("%d ", sample);
        printf("\n");
        wire[2] = 89;
        assert(!ima_adpcm::decode(wire, 164, decoded));
    }
}
''', encoding="utf-8")
    executable = tmp_path / "reply_codec.exe"
    environment = os.environ.copy()
    environment["PATH"] = str(compiler.parent) + os.pathsep + environment.get("PATH", "")
    subprocess.run([str(compiler), "-static", "-std=c++17", "-I", str(root / "main/hal"), str(source),
                    str(root / "main/hal/ima_adpcm.cpp"), "-o", str(executable)],
                   check=True, capture_output=True, env=environment)
    lines = subprocess.check_output([str(executable)], text=True).splitlines()
    samples = np.concatenate([((np.arange(320) * 173 + block * 907) % 60000 - 30000).astype("<i2")
                              for block in range(3)])
    raw = encode_adpcm(samples.tobytes())
    assert raw == b"".join(bytes.fromhex(lines[2 * block]) for block in range(3))
    decoded = decode_blocks(raw)
    expected = np.concatenate([np.fromstring(lines[2 * block + 1], dtype=np.int16, sep=" ") for block in range(3)])
    np.testing.assert_array_equal(decoded, expected)


def test_watch_playback_full_duration_resampling_and_silent_tail(tmp_path):
    """Run the actual watch playback worker with a recording HAL and synchronous RTOS stubs."""
    root = Path(__file__).resolve().parents[2]
    compiler = root / ".tools/msys64/ucrt64/bin/g++.exe"
    (tmp_path / "freertos").mkdir()
    (tmp_path / "freertos/FreeRTOS.h").write_text(
        "#pragma once\n#define pdPASS 1\n#define pdMS_TO_TICKS(x) (x)\n"
        "using TickType_t = unsigned;\n", encoding="utf-8")
    (tmp_path / "freertos/task.h").write_text(r'''
#pragma once
inline int xTaskCreate(void (*task)(void*), const char*, unsigned, void* arg, unsigned, void*) {
    task(arg); return 1;
}
inline void vTaskDelete(void*) {}
inline void vTaskDelay(unsigned) {}
inline unsigned xTaskGetTickCount() { static unsigned tick = 0; return ++tick; }
''', encoding="utf-8")
    (tmp_path / "esp_heap_caps.h").write_text(
        "#pragma once\n#include <cstdlib>\n#define MALLOC_CAP_SPIRAM 0\n#define MALLOC_CAP_8BIT 0\n"
        "inline void heap_caps_free(void* p) { std::free(p); }\n"
        "inline void* heap_caps_malloc(size_t n, int) { return std::malloc(n); }\n", encoding="utf-8")
    (tmp_path / "hal.h").write_text(r'''
#pragma once
#include <vector>
#include <cstdint>
#include <cassert>
inline std::vector<int16_t> captured;
struct Hal {
    void audioPlay(std::vector<int16_t>& data, bool async, bool appendSilence) {
        assert(!async && !appendSilence);
        captured.insert(captured.end(), data.begin(), data.end());
    }
};
inline Hal& GetHAL() { static Hal hal; return hal; }
''', encoding="utf-8")
    (tmp_path / "ask_reply_audio.cpp").write_text(
        (root / "main/hal/ask_reply_audio.cpp").read_text(encoding="utf-8"), encoding="utf-8")
    source = tmp_path / "playback.cpp"
    source.write_text(r'''
#include "ask_reply_audio.h"
#include "hal.h"
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iterator>
static_assert(ask_reply_audio::output_samples(107520u) == 296352u);
static_assert(ask_reply_audio::output_samples(320000u) == 882000u);
static_assert(ask_reply_audio::output_samples(320u) == 882u);
int main(int argc, char** argv) {
    assert(argc == 4);
    std::ifstream input(argv[1], std::ios::binary);
    std::vector<unsigned char> data((std::istreambuf_iterator<char>(input)), {});
    auto* owned = static_cast<unsigned char*>(malloc(data.size()));
    std::copy(data.begin(), data.end(), owned);
    assert(ask_reply_audio::queue(owned, data.size(), std::strtoul(argv[2], nullptr, 10)));
    assert(!ask_reply_audio::busy());
    FILE* output = std::fopen(argv[3], "wb");
    assert(output);
    std::fwrite(captured.data(), sizeof(int16_t), captured.size(), output);
    std::fclose(output);
}
''', encoding="utf-8")
    executable = tmp_path / "playback.exe"
    environment = os.environ.copy()
    environment["PATH"] = str(compiler.parent) + os.pathsep + environment.get("PATH", "")
    subprocess.run([str(compiler), "-static", "-std=c++17", "-I", str(tmp_path),
                    "-I", str(root / "main/hal"), str(source), str(tmp_path / "ask_reply_audio.cpp"),
                    str(root / "main/hal/ima_adpcm.cpp"), "-o", str(executable)],
                   check=True, capture_output=True, env=environment)
    for count in (320, 107520, 320000):
        samples = (np.sin(np.arange(count) * 0.06) * 12000).astype("<i2")
        raw = encode_adpcm(samples.tobytes())
        packet_path, pcm_path = tmp_path / "audio.adpcm", tmp_path / "output.pcm"
        packet_path.write_bytes(raw)
        subprocess.run([str(executable), str(packet_path), str(count), str(pcm_path)], check=True)
        output = np.frombuffer(pcm_path.read_bytes(), dtype="<i2")
        expected_count = count * 44100 // 16000
        assert len(output) == expected_count + 4410
        assert not np.any(output[expected_count:])
        decoded = decode_blocks(raw)[:count].astype(np.float64)
        expected = np.interp(np.arange(expected_count) * 16000 / 44100, np.arange(count), decoded)
        np.testing.assert_allclose(output[:expected_count], expected, atol=1)

