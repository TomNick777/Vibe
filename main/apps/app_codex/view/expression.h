// SPDX-License-Identifier: MIT
#pragma once
#include <algorithm>
#include <cmath>
#include <cstring>
#include <cstdint>

namespace vibe {
enum class Expression { None, Wink, Curious, Happy, Glance, DoubleBlink, Nod, Wake,
    Neutral, Laugh, Surprise, Drowsy, Sleep, Shy, Puzzled, Shake, Sad, Combo,
    Listen, Thinking, Waiting, Approval, Connected, Fault };
struct Face {
    float left = 1, right = 1, x = 0, y = 0;
    float leftY = 0, rightY = 0, tilt = 0;
    float width = 1;
    bool happy = false, laugh = false, sad = false;
};
inline Expression nextIdle(uint32_t mask, uint8_t& cursor)
{
    constexpr Expression sequence[] = {Expression::Glance, Expression::Wink, Expression::Curious,
        Expression::DoubleBlink, Expression::Happy, Expression::Nod, Expression::Neutral,
        Expression::Laugh, Expression::Surprise, Expression::Drowsy, Expression::Sleep,
        Expression::Wake, Expression::Shy, Expression::Puzzled, Expression::Shake,
        Expression::Sad, Expression::Combo};
    for (int attempt = 0; attempt < 17; ++attempt) {
        const auto index = cursor % 17;
        cursor = (index + 1) % 17;
        if (mask & (1 << index)) return sequence[index];
    }
    return Expression::None;
}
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
    if (!std::strcmp(name, "neutral")) return Expression::Neutral;
    if (!std::strcmp(name, "laugh")) return Expression::Laugh;
    if (!std::strcmp(name, "surprise")) return Expression::Surprise;
    if (!std::strcmp(name, "drowsy")) return Expression::Drowsy;
    if (!std::strcmp(name, "sleep")) return Expression::Sleep;
    if (!std::strcmp(name, "wake")) return Expression::Wake;
    if (!std::strcmp(name, "shy")) return Expression::Shy;
    if (!std::strcmp(name, "puzzled")) return Expression::Puzzled;
    if (!std::strcmp(name, "shake")) return Expression::Shake;
    if (!std::strcmp(name, "sad")) return Expression::Sad;
    if (!std::strcmp(name, "combo")) return Expression::Combo;
    if (!std::strcmp(name, "listen")) return Expression::Listen;
    if (!std::strcmp(name, "thinking")) return Expression::Thinking;
    if (!std::strcmp(name, "waiting")) return Expression::Waiting;
    if (!std::strcmp(name, "approval")) return Expression::Approval;
    if (!std::strcmp(name, "connected")) return Expression::Connected;
    if (!std::strcmp(name, "fault")) return Expression::Fault;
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
    case Expression::Neutral: f.left = f.right = 1 - .96f * pulse(t, .4f, .65f); break;
    case Expression::Laugh:
        f.happy = f.laugh = t > .35f && t < 2.45f;
        f.y = -8 * (pulse(t, .2f, .8f) + pulse(t, 1, 1.6f)); break;
    case Expression::Surprise: f.left = f.right = 1 + .14f * p; f.y = -4 * p; break;
    case Expression::Drowsy: f.left = f.right = 1 - .82f * p; f.y = 4 * p; break;
    case Expression::Sleep: f.left = f.right = 1 - .96f * p; f.y = 2 * std::sin(t * 2) * p; break;
    case Expression::Shy:
        f.left = f.right = 1 - .22f * p; f.width = 1 - .18f * p;
        f.x = -10 * p; f.y = 10 * p; break;
    case Expression::Puzzled: f.left = 1 - .65f * p; f.right = 1 + .08f * p; f.tilt = .11f * p; break;
    case Expression::Shake: f.left = f.right = 1 - .25f * p; f.x = 12 * std::sin(t * 8) * p; break;
    case Expression::Sad: f.sad = t > .15f && t < 2.65f; f.y = 7 * p; f.left = f.right = 1 - .08f * p; break;
    case Expression::Combo:
        f.left = f.right = 1 - .96f * std::max(pulse(t, .15f, .35f), pulse(t, .45f, .65f));
        f.left -= .96f * pulse(t, 1.05f, 1.65f); f.x = 14 * pulse(t, 1.8f, 2.55f); break;
    case Expression::Listen: f.left = f.right = 1 + .12f * p; f.y = -3 * p; break;
    case Expression::Thinking:
        f.left = 1 - (.24f - .17f * std::sin(t * 4)) * p;
        f.right = 1 - (.24f + .17f * std::sin(t * 4)) * p; f.x = 7 * std::sin(t * 2) * p; break;
    case Expression::Waiting: f.left = f.right = 1 - .3f * p; f.y = -4 * p; break;
    case Expression::Approval: f.left = f.right = 1 - .25f * pulse(t, .5f, .9f); break;
    case Expression::Fault:
        f.left = 1 - .45f * p; f.right = 1 - .15f * p;
        f.leftY = 5 * p; f.rightY = -5 * p; f.x = 7 * std::sin(t * 10) * pulse(t, .1f, .8f); break;
    case Expression::Connected:
    case Expression::Wake: {
        const float open = std::clamp(t / 0.8f, 0.0f, 1.0f);
        f.left = f.right = 0.1f + 0.9f * open * open * (3 - 2 * open);
        f.y = 4 * pulse(t, 0.8f, 1.4f);
        if (expression == Expression::Wake) f.left = f.right = f.left + .12f * pulse(t, 1, 1.8f);
        break;
    }
    default: break;
    }
    return f;
}
} // namespace vibe
