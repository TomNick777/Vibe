// SPDX-License-Identifier: MIT
#pragma once
#include <algorithm>
#include <cmath>
#include <cstring>

namespace vibe {
enum class Expression { None, Wink, Curious, Happy, Glance, DoubleBlink, Nod, Wake };
struct Face {
    float left = 1, right = 1, x = 0, y = 0;
    float leftY = 0, rightY = 0, tilt = 0;
    bool happy = false;
};
inline float pulse(float t, float begin, float end)
{
    return t <= begin || t >= end ? 0.0f : std::sin(3.14159265f * (t - begin) / (end - begin));
}
inline Expression expression(const char* name)
{
    if (!name) return Expression::None;
    if (!std::strcmp(name, "wink")) return Expression::Wink;
    if (!std::strcmp(name, "curious")) return Expression::Curious;
    if (!std::strcmp(name, "happy")) return Expression::Happy;
    if (!std::strcmp(name, "glance")) return Expression::Glance;
    if (!std::strcmp(name, "double_blink")) return Expression::DoubleBlink;
    if (!std::strcmp(name, "nod")) return Expression::Nod;
    return Expression::None;
}
inline Face face(Expression expression, float t)
{
    Face f;
    const float p = pulse(t, 0.15f, 2.65f);
    switch (expression) {
    case Expression::Wink: f.left -= 0.96f * pulse(t, 0.4f, 1.1f); break;
    case Expression::Curious:
        f.x = 9 * p; f.leftY = -7 * p; f.rightY = 5 * p; f.tilt = 0.12f * p; break;
    case Expression::Happy:
        f.happy = t > 0.35f && t < 2.45f;
        f.left = f.right = 1 - 0.76f * (pulse(t, 0, 0.7f) + pulse(t, 2.1f, 2.8f));
        f.y = -6 * p; break;
    case Expression::Glance:
        f.x = -17 * pulse(t, 0.1f, 1.1f) + 17 * pulse(t, 1.4f, 2.5f); break;
    case Expression::DoubleBlink:
        f.left = f.right = 1 - 0.96f * std::max(pulse(t, 0.15f, 0.4f), pulse(t, 0.6f, 0.85f)); break;
    case Expression::Nod: f.y = 12 * pulse(t, 0.4f, 1.4f) - 3 * pulse(t, 1.4f, 2.0f); break;
    case Expression::Wake: {
        const float open = std::clamp(t / 0.8f, 0.0f, 1.0f);
        f.left = f.right = 0.1f + 0.9f * open * open * (3 - 2 * open);
        f.y = 4 * pulse(t, 0.8f, 1.4f);
        break;
    }
    default: break;
    }
    return f;
}
} // namespace vibe
