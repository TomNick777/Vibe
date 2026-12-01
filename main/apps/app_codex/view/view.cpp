// SPDX-License-Identifier: MIT
#include "view.h"
#include <hal/hal.h>

using namespace view;

void CodexView::init(lv_obj_t* parent)
{
    initVibe(parent);
}

void CodexView::update()
{
    updateVibe();
}

void CodexView::applySnapshot(const codex::QuotaSnapshot& snapshot)
{
    const auto now = GetHAL().millis();
    if (snapshot.expressionEvent && snapshot.expressionEvent != _vibe_expression_event) {
        _vibe_expression_event = snapshot.expressionEvent;
        const auto expression = vibe::expression(snapshot.expression.c_str());
        if (snapshot.expressionTtlMs && expression != vibe::Expression::None &&
            _state.bleConnected && _voice_mode == VoiceMode::Idle && !snapshot.processing &&
            !snapshot.needsConfirmation) {
            _vibe_expression = expression;
            _vibe_expression_started = now;
            _vibe_expression_until = now + std::min<uint32_t>(2800, snapshot.expressionTtlMs);
            _vibe_next_idle = now + snapshot.idleSeconds * 1000;
        }
    }
    if (snapshot.idleSeconds != _vibe_quota.idleSeconds || snapshot.idleAnimations != _vibe_quota.idleAnimations ||
        snapshot.idleExpressionMask != _vibe_quota.idleExpressionMask)
        _vibe_next_idle = now + snapshot.idleSeconds * 1000;
    _vibe_full_redraw = _vibe_full_redraw ||
        snapshot.valid != _vibe_quota.valid || snapshot.stale != _vibe_quota.stale ||
        snapshot.cached != _vibe_quota.cached ||
        snapshot.weeklyLeftPct != _vibe_quota.weeklyLeftPct ||
        snapshot.fiveHourLeftPct != _vibe_quota.fiveHourLeftPct ||
        snapshot.fiveHourStale != _vibe_quota.fiveHourStale ||
        snapshot.grokbotWeeklyLeftPct != _vibe_quota.grokbotWeeklyLeftPct ||
        snapshot.grokbotStale != _vibe_quota.grokbotStale;
    _vibe_quota = snapshot;
    _vibe_panel_at = GetHAL().millis();
    _state.processing = snapshot.processing;
}

void CodexView::applyBleState(bool connected)
{
    if (_state.bleConnected != connected) {
        _vibe_full_redraw = true;
        _state.bleConnected = connected;
        const auto now = GetHAL().millis();
        _vibe_expression = connected ? vibe::Expression::Wake : vibe::Expression::None;
        _vibe_expression_started = now;
        _vibe_expression_until = connected ? now + 1600 : 0;
        _vibe_next_idle = now + _vibe_quota.idleSeconds * 1000;
    }
}

void CodexView::setVoiceMode(VoiceMode mode)
{
    _voice_mode = mode;
}

uint32_t CodexView::frameIntervalMs() const
{
    return _state.bleConnected ? 50 : 100;
}
