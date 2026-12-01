#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

namespace ask_reply {
inline int hex(char c)
{
    return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 :
           c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}
inline bool decode_hex(const std::string& text, uint8_t* target, size_t capacity)
{
    if (text.empty() || text.size() % 2 || text.size() / 2 > capacity) return false;
    for (size_t i = 0; i < text.size(); i += 2) {
        const int hi = hex(text[i]), lo = hex(text[i + 1]);
        if (hi < 0 || lo < 0) return false;
        target[i / 2] = static_cast<uint8_t>((hi << 4) | lo);
    }
    return true;
}
inline bool valid_utf8(const std::string& text)
{
    size_t i = 0;
    while (i < text.size()) {
        const auto first = static_cast<uint8_t>(text[i++]);
        if (!first) return false;
        if (first < 0x80) continue;
        int count = first >= 0xc2 && first <= 0xdf ? 1 : first >= 0xe0 && first <= 0xef ? 2 :
                    first >= 0xf0 && first <= 0xf4 ? 3 : -1;
        if (count < 0 || i + count > text.size()) return false;
        uint32_t code = first & ((1 << (6 - count)) - 1);
        const int remaining = count;
        while (count--) {
            const auto c = static_cast<uint8_t>(text[i++]);
            if ((c & 0xc0) != 0x80) return false;
            code = (code << 6) | (c & 63);
        }
        if ((remaining == 1 && code < 0x80) || (remaining == 2 && code < 0x800) ||
            (remaining == 3 && code < 0x10000) || code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)) return false;
    }
    return true;
}

struct TextAssembly {
    int seq = -1, next = 1, parts = 0;
    std::string data;
    void reset() { seq = -1; next = 1; parts = 0; data.clear(); }
    bool accept(int sequence, int part, int total, const std::string& encoded)
    {
        if (part == 1) { reset(); seq = sequence; parts = total; }
        if (sequence < 0 || sequence != seq || total <= 0 || total > 16384 || part != next ||
            part > total || total != parts || encoded.empty() || encoded.size() % 2 ||
            data.size() + encoded.size() / 2 > 16384) { reset(); return false; }
        const size_t old_size = data.size();
        data.resize(old_size + encoded.size() / 2);
        if (!decode_hex(encoded, reinterpret_cast<uint8_t*>(&data[old_size]), encoded.size() / 2)) {
            reset(); return false;
        }
        ++next;
        return true;
    }
};
}  // namespace ask_reply
