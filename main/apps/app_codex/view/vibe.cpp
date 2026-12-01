// SPDX-License-Identifier: MIT
// Vibe: the round display is the companion's body. All geometry is in 466px coordinates.
#include "view.h"
#include <hal/hal.h>
#include <hal/ble_bridge.h>
#include <hal/wifi_voice.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

using namespace view;
using namespace uitk::lvgl_cpp;

LV_FONT_DECLARE(vibe_reply_24);

namespace {
constexpr uint32_t kWeek = 0x74E3F3;
constexpr uint32_t kFive = 0xFFBB68;
constexpr uint32_t kGrok = 0xB39AFF;
constexpr uint32_t kTrack = 0x202832;
constexpr uint32_t kDim = 0x697585;

bool activeUntil(uint32_t deadline, uint32_t now)
{
    return deadline != 0 && static_cast<int32_t>(deadline - now) > 0;
}

void setTextIfChanged(Label& label, const char* text)
{
    if (!label.getText() || std::strcmp(label.getText(), text) != 0) label.setText(text);
}

const lv_font_t* replyFont()
{
    // The subset's global metrics include unusually tall punctuation. Keep the
    // 24px glyphs, with a 34px line box for the watch's compact conversation card.
    static const lv_font_t font = [] {
        auto value = vibe_reply_24;
        value.line_height = 34;
        value.base_line = 8;
        return value;
    }();
    return &font;
}
}

CodexView::QuotaDisplay CodexView::quotaDisplay(uint8_t page) const
{
    const bool cached = _vibe_quota.cached || !_state.bleConnected;
    switch (page) {
    case 0:
        return {"Codex - 5 hours", _vibe_quota.fiveHourLeftPct,
                _vibe_quota.fiveHourStale || cached, kFive, &_vibe_quota.fiveHourReset};
    case 1:
        return {"Codex - Weekly", _vibe_quota.valid ? _vibe_quota.weeklyLeftPct : -1,
                _vibe_quota.stale || cached, kWeek, &_vibe_quota.weeklyUsage};
    default:
        return {"X - Shared weekly", _vibe_quota.grokbotWeeklyLeftPct,
                _vibe_quota.grokbotStale || cached, kGrok, &_vibe_quota.grokbotWeeklyReset};
    }
}

void CodexView::initVibe(lv_obj_t* parent)
{
    lv_obj_remove_flag(parent, LV_OBJ_FLAG_SCROLLABLE);
    _panel = std::make_unique<Container>(parent);
    _panel->setSize(466, 466);
    _panel->align(LV_ALIGN_CENTER, 0, 0);
    _panel->setPaddingAll(0);
    _panel->setBorderWidth(0);
    _panel->setRadius(LV_RADIUS_CIRCLE);
    _panel->setBgColor(lv_color_hex(0x05080D));
    _panel->setBgOpa(LV_OPA_COVER);
    _panel->removeFlag(LV_OBJ_FLAG_SCROLLABLE);

    _vibe_canvas = std::make_unique<Container>(_panel->get());
    _vibe_canvas->setSize(466, 466);
    _vibe_canvas->align(LV_ALIGN_CENTER, 0, 0);
    _vibe_canvas->setBgOpa(LV_OPA_TRANSP);
    _vibe_canvas->setBorderWidth(0);
    _vibe_canvas->setPaddingAll(0);
    _vibe_canvas->removeFlag(LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_event_cb(_vibe_canvas->get(), drawVibeEvent, LV_EVENT_DRAW_MAIN_BEGIN, this);
    lv_obj_add_flag(_vibe_canvas->get(), LV_OBJ_FLAG_CLICKABLE);
    // Track one press through release so swipes cannot also trigger a tap.
    for (auto code : {LV_EVENT_PRESSED, LV_EVENT_PRESSING, LV_EVENT_RELEASED, LV_EVENT_PRESS_LOST}) {
        lv_obj_add_event_cb(_vibe_canvas->get(), touchVibeEvent, code, this);
    }

    auto makeLabel = [&](std::unique_ptr<Label>& label, int y, const lv_font_t* font) {
        label = std::make_unique<Label>(_panel->get());
        label->setTextFont(font);
        label->setTextColor(lv_color_hex(0xC4D2DF));
        label->setWidth(300);
        label->setTextAlign(LV_TEXT_ALIGN_CENTER);
        label->setLongMode(LV_LABEL_LONG_MODE_CLIP);
        label->align(LV_ALIGN_TOP_MID, 0, y);
        label->removeFlag(LV_OBJ_FLAG_CLICKABLE);
    };
    makeLabel(_input_mode_label, 52, &lv_font_montserrat_18);
    _input_mode_label->setText("VOICE INPUT");
    makeLabel(_ask_label, 356, replyFont());
    _ask_label->setHidden(true);
    _reply_panel = lv_obj_create(_panel->get());
    lv_obj_set_style_bg_color(_reply_panel, lv_color_hex(0x101722), 0);
    lv_obj_set_style_bg_opa(_reply_panel, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(_reply_panel, 0, 0);
    lv_obj_set_style_pad_all(_reply_panel, 0, 0);
    lv_obj_set_style_radius(_reply_panel, 24, 0);
    lv_obj_set_style_shadow_width(_reply_panel, 0, 0);
    lv_obj_remove_flag(_reply_panel, LV_OBJ_FLAG_SCROLLABLE);
    _reply_content = lv_obj_create(_reply_panel);
    lv_obj_set_style_bg_opa(_reply_content, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(_reply_content, 0, 0);
    lv_obj_set_style_pad_all(_reply_content, 0, 0);
    lv_obj_set_style_radius(_reply_content, 0, 0);
    lv_obj_remove_flag(_reply_content, LV_OBJ_FLAG_SCROLLABLE);
    _reply_title = lv_label_create(_reply_content);
    lv_obj_set_style_text_font(_reply_title, &lv_font_montserrat_18, 0);
    lv_obj_set_style_text_color(_reply_title, lv_color_hex(kWeek), 0);
    lv_label_set_text(_reply_title, "GROK");
    _reply_caption = lv_label_create(_reply_content);
    lv_obj_set_style_text_font(_reply_caption, replyFont(), 0);
    lv_obj_set_style_text_color(_reply_caption, lv_color_hex(0x9BA9BC), 0);
    lv_label_set_text(_reply_caption, "语音回复");
    _reply_scroll = lv_obj_create(_reply_content);
    lv_obj_set_style_bg_opa(_reply_scroll, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(_reply_scroll, 0, 0);
    lv_obj_set_style_pad_all(_reply_scroll, 0, 0);
    lv_obj_set_style_radius(_reply_scroll, 0, 0);
    lv_obj_set_style_bg_color(_reply_scroll, lv_color_hex(kDim), LV_PART_SCROLLBAR);
    lv_obj_set_scroll_dir(_reply_scroll, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(_reply_scroll, LV_SCROLLBAR_MODE_AUTO);
    _reply_label = lv_label_create(_reply_scroll);
    lv_obj_set_style_text_font(_reply_label, replyFont(), 0);
    lv_obj_set_style_text_color(_reply_label, lv_color_hex(0xF4F7FC), 0);
    lv_obj_set_style_text_opa(_reply_label, LV_OPA_COVER, 0);
    lv_obj_set_style_text_align(_reply_label, LV_TEXT_ALIGN_LEFT, 0);
    lv_label_set_long_mode(_reply_label, LV_LABEL_LONG_MODE_WRAP);
    lv_obj_set_style_text_line_space(_reply_label, 0, 0);
    lv_label_set_text(_reply_label, "");
    auto makeButton = [&](lv_obj_t*& button, const char* text, bool primary, lv_event_cb_t callback) {
        button = lv_button_create(_reply_content);
        lv_obj_set_style_radius(button, 22, 0);
        lv_obj_set_style_pad_all(button, 0, 0);
        lv_obj_set_style_shadow_width(button, 0, 0);
        lv_obj_set_style_bg_color(button, lv_color_hex(primary ? kWeek : kTrack), 0);
        lv_obj_add_event_cb(button, callback, LV_EVENT_CLICKED, this);
        auto* caption = lv_label_create(button);
        lv_obj_set_style_text_font(caption, replyFont(), 0);
        lv_obj_set_style_text_color(caption, lv_color_hex(primary ? 0x05080D : 0xF4F7FC), 0);
        lv_label_set_text(caption, text);
        lv_obj_center(caption);
        return caption;
    };
    _reply_expand_label = makeButton(_reply_expand_button, "展开", true, expandReplyEvent);
    makeButton(_reply_close_button, "收起", false, closeReplyEvent);
    layoutReply();
    lv_obj_add_flag(_reply_panel, LV_OBJ_FLAG_HIDDEN);
    updateVibe();
}

void CodexView::updateVibe()
{
    const auto now = GetHAL().millis();
    const auto askStatus = ble_bridge::ask_status();
    const auto replySequence = ble_bridge::ask_reply_sequence();
    if (replySequence != _reply_sequence) {
        _reply_sequence = replySequence;
        const auto text = ble_bridge::ask_reply_text();
        if (!text.empty() && _state.bleConnected && grokVoiceMode()) {
            lv_label_set_text(_reply_label, text.c_str());
            lv_obj_scroll_to_y(_reply_scroll, 0, LV_ANIM_OFF);
            setReplyVisible(true);
        }
    }
    if (!_state.bleConnected || _voice_mode == VoiceMode::Recording || askStatus == "processing")
        setReplyVisible(false, true);
    if (!grokVoiceMode()) setReplyVisible(false, true);
    updateReply(GetHAL().millis());
    const auto modeLabel = grokVoiceMode() ? "GROK / " + wifi_voice::connection_text() : "VOICE INPUT / BLE";
    setTextIfChanged(*_input_mode_label, modeLabel.c_str());
    _input_mode_label->setHidden(_reply_expanded);
    const bool replyPresented = _reply_open > 0.001f;
    const bool askScene = askStatus == "recording" || askStatus == "processing" || replyPresented;
    if (askScene != _ask_scene) {
        _ask_scene = askScene;
        _vibe_full_redraw = true;
    }
    if (askStatus != _ask_last_status) {
        _ask_last_status = askStatus;
        _ask_status_until = now + 4000;
        setTextIfChanged(*_ask_label, askStatus == "recording" ? "正在聆听" :
                         askStatus == "processing" ? "正在思考" : askStatus == "sent" ? "已发送" :
                         askStatus == "waiting" ? "等待回复" : askStatus == "reply" ? "收到回复" :
                         askStatus == "no_reply" ? "无回复" : "发送失败");
    }
    _ask_label->setHidden(askStatus.empty() || !_state.bleConnected ||
                         !grokVoiceMode() || replyPresented || askStatus == "reply" ||
                         (askStatus != "waiting" && !ble_bridge::ask_busy() && !activeUntil(_ask_status_until, now)));
    const bool connected = _state.bleConnected;
    const bool recording = _voice_mode == VoiceMode::Recording;
    const bool error = _voice_mode == VoiceMode::Interrupted;
    const bool hostLive = connected && !_vibe_quota.cached && now - _vibe_panel_at < 30000;
    const bool approval = hostLive && _vibe_quota.needsConfirmation;
    const bool busy = connected && (_voice_mode == VoiceMode::Processing ||
                                   (_state.processing && hostLive));
    const uint32_t background = !connected ? 0x050608 : error ? 0x1C1105 : recording ? 0x04180D :
                                replyPresented ? 0x05080D :
                                approval ? 0x1C070B : busy ? 0x10091B : 0x05080D;
    const bool colorChanged = background != _vibe_background;
    if (colorChanged) {
        _panel->setBgColor(lv_color_hex(background));
        _vibe_background = background;
    }
    const bool idle = connected && !recording && !busy && !error && !approval && !replyPresented;
    if (!idle) {
        _vibe_expression_until = 0;
        _vibe_next_idle = now + _vibe_quota.idleSeconds * 1000;
    } else if (_vibe_quota.idleAnimations && _vibe_quota.idleExpressionMask && !activeUntil(_vibe_next_idle, now) &&
               !activeUntil(_vibe_expression_until, now)) {
        _vibe_expression = vibe::nextIdle(_vibe_quota.idleExpressionMask, _vibe_idle_index);
        _vibe_expression_started = now;
        _vibe_expression_until = now + 2800;
        _vibe_next_idle = now + _vibe_quota.idleSeconds * 1000;
    }
    const bool animating = !connected || recording || busy || (idle && now % 4700 < 200) ||
                           activeUntil(_vibe_touch_until, now) || activeUntil(_vibe_expression_until, now);
    if (_vibe_full_redraw) {
        lv_obj_invalidate(_vibe_canvas->get());
        _vibe_full_redraw = false;
    } else if ((animating || _vibe_was_animating || colorChanged)) {
        // Include both eyes' complete motion envelope and the recording bars.
        // Stable quota rings and labels no longer repaint at the animation rate.
        lv_area_t area;
        lv_obj_get_coords(_vibe_canvas->get(), &area);
        area.x2 = area.x1 + (_ask_scene ? 420 : 365);
        area.y2 = area.y1 + (_ask_scene ? 400 : 340);
        area.x1 += _ask_scene ? 35 : 100;
        area.y1 += _ask_scene ? 65 : 95;
        lv_obj_invalidate_area(_vibe_canvas->get(), &area);
    }
    _vibe_was_animating = animating;
}

void CodexView::setReplyVisible(bool visible, bool immediate)
{
    if (immediate) {
        if (_reply_visible || _reply_open > 0) _vibe_full_redraw = true;
        _reply_visible = visible;
        _reply_open = visible ? 1 : 0;
        _reply_animating = _reply_expand_animating = false;
        _reply_expanded = false;
        _reply_expand = 0;
        layoutReply();
        return;
    }
    if (_reply_visible == visible) return;
    _reply_visible = visible;
    _reply_from = _reply_open;
    _reply_started = GetHAL().millis();
    _reply_animating = true;
    if (!visible && _reply_expand > 0) {
        _reply_expanded = false;
        _reply_expand_from = _reply_expand;
        _reply_expand_started = _reply_started;
        _reply_expand_animating = true;
    }
    _vibe_touch_tracking = false;
    _vibe_full_redraw = true;
}

void CodexView::updateReply(uint32_t now)
{
    if (_reply_animating) {
        const float p = std::min(1.0f, static_cast<float>(now - _reply_started) / (_reply_visible ? 420 : 220));
        const float back = p - 1;
        const float ease = _reply_visible ? 1 + 2 * back * back * back + back * back : p * p * (3 - 2 * p);
        _reply_open = _reply_from + ((_reply_visible ? 1.0f : 0.0f) - _reply_from) * ease;
        if (p >= 1) {
            _reply_animating = false;
            if (!_reply_visible) {
                _reply_expanded = _reply_expand_animating = false;
                _reply_expand = 0;
            }
        }
        _vibe_full_redraw = true;
    }
    if (_reply_expand_animating) {
        const float p = std::min(1.0f, static_cast<float>(now - _reply_expand_started) / (_reply_visible ? 260 : 220));
        _reply_expand = _reply_expand_from + ((_reply_expanded ? 1.0f : 0.0f) - _reply_expand_from) *
                        p * p * (3 - 2 * p);
        if (p >= 1) _reply_expand_animating = false;
        _vibe_full_redraw = true;
    }
    layoutReply();
}

void CodexView::layoutReply()
{
    const int width = std::max(2, static_cast<int>((252 + 82 * _reply_expand) * _reply_open));
    const int height = std::max(2, static_cast<int>((302 + 32 * _reply_expand) * _reply_open));
    const int left = static_cast<int>(144 - 78 * _reply_expand);
    const int top = static_cast<int>(235 - 2 * _reply_expand) - height / 2;
    if (left != _reply_x || top != _reply_y || width != _reply_width || height != _reply_height) {
        _reply_x = left; _reply_y = top; _reply_width = width; _reply_height = height;
        lv_obj_set_pos(_reply_panel, left, top);
        lv_obj_set_size(_reply_panel, width, height);
        lv_obj_set_pos(_reply_content, 0, 0);
        lv_obj_set_size(_reply_content, width, height);
        lv_obj_set_pos(_reply_title, 20, 20);
        lv_obj_set_pos(_reply_caption, width - 116, 12);
        lv_obj_set_pos(_reply_scroll, 20, 54);
        lv_obj_set_size(_reply_scroll, std::max(1, width - 40), std::max(1, height - 130));
        lv_obj_set_width(_reply_label, std::max(1, width - 46));
        const int buttonWidth = std::max(1, (width - 50) / 2);
        lv_obj_set_pos(_reply_expand_button, 20, height - 64);
        lv_obj_set_pos(_reply_close_button, 30 + buttonWidth, height - 64);
        lv_obj_set_size(_reply_expand_button, buttonWidth, 44);
        lv_obj_set_size(_reply_close_button, buttonWidth, 44);
    }
    // Keep the 24px text unscaled and prevent invisible controls taking input.
    if (_reply_visible && _reply_open >= 0.98f) lv_obj_remove_flag(_reply_content, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(_reply_content, LV_OBJ_FLAG_HIDDEN);
    if (_reply_open > 0.001f) lv_obj_remove_flag(_reply_panel, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(_reply_panel, LV_OBJ_FLAG_HIDDEN);
    const char* caption = _reply_expanded ? "返回" : "展开";
    if (std::strcmp(lv_label_get_text(_reply_expand_label), caption) != 0)
        lv_label_set_text(_reply_expand_label, caption);
}

void CodexView::closeReplyEvent(lv_event_t* event)
{
    auto* self = static_cast<CodexView*>(lv_event_get_user_data(event));
    self->setReplyVisible(false);
}

void CodexView::expandReplyEvent(lv_event_t* event)
{
    auto* self = static_cast<CodexView*>(lv_event_get_user_data(event));
    if (!self->_reply_visible || self->_reply_animating) return;
    self->_reply_expanded = !self->_reply_expanded;
    self->_reply_expand_from = self->_reply_expand;
    self->_reply_expand_started = GetHAL().millis();
    self->_reply_expand_animating = true;
    self->_vibe_touch_tracking = false;
}

void CodexView::touchVibeEvent(lv_event_t* event)
{
    auto* self = static_cast<CodexView*>(lv_event_get_user_data(event));
    const auto code = lv_event_get_code(event);
    const bool idle = self->_voice_mode == VoiceMode::Idle || self->_voice_mode == VoiceMode::Interrupted;
    if (!idle || self->_mode_switch_blocked.load() || ble_bridge::ask_busy() || GetHAL().btnA.isPressed() || GetHAL().btnB.isPressed() ||
        code == LV_EVENT_PRESS_LOST) {
        self->_vibe_touch_tracking = false;
        return;
    }
    auto* indev = lv_event_get_indev(event);
    if (!indev) return;
    lv_point_t point;
    lv_indev_get_point(indev, &point);
    if (code == LV_EVENT_PRESSED) {
        self->_vibe_touch_start = point;
        self->_vibe_touch_at = GetHAL().millis();
        self->_vibe_touch_tracking = true;
        return;
    }
    if (!self->_vibe_touch_tracking) return;
    if (std::abs(point.x - self->_vibe_touch_start.x) >= 20 ||
        std::abs(point.y - self->_vibe_touch_start.y) >= 20) {
        self->_vibe_touch_tracking = false;
        return;
    }
    if (code != LV_EVENT_RELEASED) return;
    self->_vibe_touch_tracking = false;
    if (GetHAL().millis() - self->_vibe_touch_at >= 500) return;
    self->_grok_voice_mode.store(!self->grokVoiceMode());
    self->_input_mode_label->setText(self->grokVoiceMode() ? "GROK VOICE" : "VOICE INPUT");
    self->setReplyVisible(false, true);
    self->_vibe_touch_until = GetHAL().millis() + 700;
    self->_vibe_full_redraw = true;
    GetHAL().vibrate(35, 45);
}

void CodexView::drawVibeEvent(lv_event_t* event)
{
    auto* self = static_cast<CodexView*>(lv_event_get_user_data(event));
    lv_area_t area;
    lv_obj_get_coords(self->_vibe_canvas->get(), &area);
    self->drawVibe(lv_event_get_layer(event), area.x1, area.y1);
}

void CodexView::drawVibe(lv_layer_t* layer, int x, int y)
{
    const uint32_t now = GetHAL().millis();
    const float t = static_cast<float>(now % 60000) / 1000.0f;
    const bool connected = _state.bleConnected;
    const bool replying = _reply_open > 0.001f;
    const bool recording = connected && _voice_mode == VoiceMode::Recording;
    const bool error = connected && _voice_mode == VoiceMode::Interrupted;
    const bool hostLive = connected && !_vibe_quota.cached && now - _vibe_panel_at < 30000;
    const bool approval = hostLive && !replying && _vibe_quota.needsConfirmation;
    const bool busy = connected && !replying && (_voice_mode == VoiceMode::Processing || (_state.processing && hostLive));
    const uint32_t color = !connected ? 0x768193 : error ? 0xFFBC63 : recording ? 0x6CEAA4 :
                           approval ? 0xFF7185 : busy ? 0xB6A0FF : 0x83C9F4;
    auto rect = [&](int left, int top, int w, int h, int radius, uint32_t fill, lv_opa_t opa) {
        lv_draw_rect_dsc_t d;
        lv_draw_rect_dsc_init(&d);
        d.bg_color = lv_color_hex(fill);
        d.bg_opa = opa;
        d.radius = radius;
        lv_area_t a = {x + left, y + top, x + left + w - 1, y + top + h - 1};
        lv_draw_rect(layer, &d, &a);
    };
    auto arc = [&](int radius, int start, int end, uint32_t fill, lv_opa_t opa, int width) {
        if (end <= start) return;
        lv_draw_arc_dsc_t d;
        lv_draw_arc_dsc_init(&d);
        d.center = {x + 233, y + 233};
        d.radius = radius;
        d.start_angle = start % 360;
        d.end_angle = end - start >= 360 ? d.start_angle + 360 : end % 360;
        d.width = width;
        d.color = lv_color_hex(fill);
        d.opa = opa;
        d.rounded = width == 15;  // Only the independent detail dial has rounded ends.
        lv_draw_arc(layer, &d);
    };
    auto progress = [&](int radius, int start, int sweep, int pct, bool stale,
                        uint32_t fill, int width, bool reverse = false) {
        if (pct < 0) return;
        const int span = sweep * std::clamp(pct, 0, 100) / 100;
        const int from = reverse ? start + sweep - span : start;
        arc(radius, from, from + span, stale ? kDim : fill, stale ? 120 : LV_OPA_COVER, width);
    };
    const auto five = quotaDisplay(0);
    const auto week = quotaDisplay(1);
    const auto shared = quotaDisplay(2);
    // Two independent Codex readings share one left band without hiding each other.
    // LVGL uses the OUTER radius, while the preview uses a centered stroke.
    // Both halves occupy radii 205..223; left lanes leave a 2px middle gap.
    constexpr int ringOuter = 223;
    constexpr int ringWidth = 18;
    constexpr int laneWidth = 8;
    constexpr int laneGap = 2;
    if (!_ask_scene) {
        arc(ringOuter, 0, 360, kTrack, LV_OPA_COVER, ringWidth);
        progress(ringOuter, 90, 180, week.remaining, week.stale, week.color, laneWidth);
        progress(ringOuter - laneWidth - laneGap, 90, 180, five.remaining, five.stale, five.color, laneWidth);
        progress(ringOuter, 270, 180, shared.remaining, shared.stale, shared.color, ringWidth, true);
    }

    if (replying && _reply_expand < 0.98f) {
        lv_draw_triangle_dsc_t d;
        lv_draw_triangle_dsc_init(&d);
        const int centerY = _reply_y + _reply_height / 2;
        const int half = static_cast<int>(12 * std::min(1.0f, _reply_open) * (1 - _reply_expand));
        d.p[0] = {x + _reply_x, y + centerY - half};
        d.p[1] = {x + _reply_x - half - 2, y + centerY};
        d.p[2] = {x + _reply_x, y + centerY + half};
        d.color = lv_color_hex(0x101722); d.opa = LV_OPA_COVER;
        lv_draw_triangle(layer, &d);
    }

    vibe::Face face;
    if (!connected) {
        face.left = face.right = 0.10f + 0.015f * std::sin(t);
        face.y = 2 * std::sin(t);
    } else if (error) {
        face.left = 0.65f; face.right = 0.85f;
        face.leftY = 5; face.rightY = -5;
    } else if (recording) {
        face.left = face.right = 1.06f;
        face.y = 2 * std::sin(t * 5);
    } else if (approval) {
        // Confirmation is a real host state; decorative actions never imitate it.
    } else if (busy) {
        face.left = 0.76f + 0.17f * std::sin(t * 4);
        face.right = 0.76f - 0.17f * std::sin(t * 4);
        face.x = 7 * std::sin(t * 2);
    } else if (replying) {
        if (now % 4700 < 180)
            face.left = face.right = std::abs(static_cast<float>(now % 4700) - 90) / 90;
    } else if (activeUntil(_vibe_expression_until, now)) {
        face = vibe::face(_vibe_expression, static_cast<float>(now - _vibe_expression_started) / 1000);
    } else if (now % 4700 < 180) {
        face.left = face.right = std::abs(static_cast<float>(now % 4700) - 90) / 90;
    }
    if (activeUntil(_vibe_touch_until, now) && !recording && !error && !busy && !approval)
        face.left = face.right = 0.12f;
    const float reveal = std::clamp(_reply_open, 0.0f, 1.0f);
    const float eyeScale = 1 - 0.6f * reveal;
    const auto eyeOpa = static_cast<lv_opa_t>((connected ? 255 : 135) * (1 - _reply_expand));
    for (int side = 0; side < 2 && eyeOpa > 0; ++side) {
        const float cx = 233 - 146 * reveal + ((side ? 42 : -42) + face.x) * eyeScale;
        const float cy = 215 + face.y + (side ? face.rightY : face.leftY);
        const int height = std::max(3, static_cast<int>(156.8f * eyeScale * (side ? face.right : face.left)));
        const int eyeWidth = static_cast<int>(56 * eyeScale * face.width);
        if (face.happy) {
            lv_draw_arc_dsc_t d;
            lv_draw_arc_dsc_init(&d);
            d.center = {static_cast<int32_t>(x + cx), static_cast<int32_t>(y + cy + 8)};
            d.radius = 28; d.start_angle = 190; d.end_angle = 350;
            d.width = face.laugh ? 28 : 12; d.rounded = true; d.color = lv_color_hex(color); d.opa = LV_OPA_COVER;
            lv_draw_arc(layer, &d);
        } else if (height == eyeWidth) {
            rect(static_cast<int>(cx) - eyeWidth / 2, static_cast<int>(cy) - eyeWidth / 2,
                 eyeWidth, eyeWidth, eyeWidth / 2,
                 color, eyeOpa);
        } else {
            lv_draw_line_dsc_t d;
            lv_draw_line_dsc_init(&d);
            const float half = std::max(0, height - eyeWidth) / 2.0f;
            const float dx = std::sin(face.tilt) * half, dy = std::cos(face.tilt) * half;
            if (height >= eyeWidth) {
                d.p1 = {static_cast<int32_t>(x + cx - dx), static_cast<int32_t>(y + cy - dy)};
                d.p2 = {static_cast<int32_t>(x + cx + dx), static_cast<int32_t>(y + cy + dy)};
            } else {
                d.p1 = {static_cast<int32_t>(x + cx - (eyeWidth - height) / 2.0f), static_cast<int32_t>(y + cy)};
                d.p2 = {static_cast<int32_t>(x + cx + (eyeWidth - height) / 2.0f), static_cast<int32_t>(y + cy)};
            }
            d.width = std::min(eyeWidth, height); d.round_start = true; d.round_end = true;
            d.color = lv_color_hex(color); d.opa = eyeOpa;
            lv_draw_line(layer, &d);
        }
        if (face.sad) {
            // Trim the inside upper corner without touching the quota rings.
            lv_draw_triangle_dsc_t d;
            lv_draw_triangle_dsc_init(&d);
            const int32_t left = static_cast<int32_t>(x + cx - eyeWidth / 2 - 2);
            const int32_t right = static_cast<int32_t>(x + cx + eyeWidth / 2 + 2);
            const int32_t top = static_cast<int32_t>(y + cy - height / 2 - 2);
            d.p[0] = {left, top}; d.p[1] = {right, top};
            d.p[2] = {side ? left : right, top + 26};
            d.color = lv_color_hex(_vibe_background); d.opa = LV_OPA_COVER;
            lv_draw_triangle(layer, &d);
        }
    }
    // A quiet listening indicator rather than an invented audio waveform.
    if (recording) for (int i = 0; i < 5; ++i) {
        const int h = 5 + static_cast<int>(9 * (1 + std::sin(t * 6 + i * 0.8f)));
        rect(209 + i * 10, 316 - h / 2, 5, h, 3, color, 210);
    }
    if (_ask_scene && busy) for (int i = 0; i < 3; ++i) {
        const auto opacity = static_cast<lv_opa_t>(105 + 65 * (1 + std::sin(t * 5 - i * 0.8f)));
        rect(216 + i * 14, 319, 7, 7, 4, color, opacity);
    }
}
