// SPDX-License-Identifier: MIT
#pragma once
#include <smooth_lvgl.hpp>
#include <smooth_ui_toolkit.hpp>
#include <uitk/short_namespace.hpp>
#include <apps/app_codex/codex_quota_client.h>
#include <cstdint>
#include <atomic>
#include <memory>
#include "expression.h"

namespace view {
class CodexView {
public:
    enum class VoiceMode : uint8_t { Idle, Recording, Processing, Interrupted };
    void init(lv_obj_t* parent);
    void update();
    void applySnapshot(const codex::QuotaSnapshot& snapshot);
    void applyBleState(bool connected);
    void setVoiceMode(VoiceMode mode);
    uint32_t frameIntervalMs() const;
    void setModeSwitchBlocked(bool blocked) { _mode_switch_blocked.store(blocked); }
    bool grokVoiceMode() const { return _grok_voice_mode.load(); }

private:
    std::unique_ptr<uitk::lvgl_cpp::Container> _panel;
    struct State {
        bool bleConnected = false;
        bool processing = false;
    } _state;
    struct QuotaDisplay {
        const char* name;
        int remaining;
        bool stale;
        uint32_t color;
        const std::string* reset;
    };
    QuotaDisplay quotaDisplay(uint8_t page) const;
    VoiceMode _voice_mode = VoiceMode::Idle;
    std::unique_ptr<uitk::lvgl_cpp::Container> _vibe_canvas;
    std::unique_ptr<uitk::lvgl_cpp::Label> _input_mode_label;
    std::atomic<bool> _grok_voice_mode{false};
    std::atomic<bool> _mode_switch_blocked{false};
    std::unique_ptr<uitk::lvgl_cpp::Label> _ask_label;
    lv_obj_t* _reply_panel = nullptr;
    lv_obj_t* _reply_content = nullptr;
    lv_obj_t* _reply_scroll = nullptr;
    lv_obj_t* _reply_label = nullptr;
    lv_obj_t* _reply_title = nullptr;
    lv_obj_t* _reply_caption = nullptr;
    lv_obj_t* _reply_expand_button = nullptr;
    lv_obj_t* _reply_close_button = nullptr;
    lv_obj_t* _reply_expand_label = nullptr;
    uint32_t _reply_sequence = 0;
    bool _reply_visible = false;
    bool _reply_expanded = false;
    bool _reply_animating = false;
    bool _reply_expand_animating = false;
    bool _ask_scene = false;
    float _reply_open = 0, _reply_from = 0;
    float _reply_expand = 0, _reply_expand_from = 0;
    uint32_t _reply_started = 0, _reply_expand_started = 0;
    int _reply_x = -1, _reply_y = -1, _reply_width = -1, _reply_height = -1;
    void setReplyVisible(bool visible, bool immediate = false);
    void updateReply(uint32_t now);
    void layoutReply();
    static void closeReplyEvent(lv_event_t* event);
    static void expandReplyEvent(lv_event_t* event);
    std::string _ask_last_status;
    uint32_t _ask_status_until = 0;
    uint32_t _vibe_touch_at = 0;
    bool _vibe_touch_tracking = false;
    lv_point_t _vibe_touch_start{};
    static void touchVibeEvent(lv_event_t* event);
    codex::QuotaSnapshot _vibe_quota;
    uint32_t _vibe_touch_until = 0;
    uint32_t _vibe_panel_at = 0;
    uint32_t _vibe_background = UINT32_MAX;
    bool _vibe_full_redraw = true;
    bool _vibe_was_animating = false;
    vibe::Expression _vibe_expression = vibe::Expression::None;
    uint32_t _vibe_expression_started = 0;
    uint32_t _vibe_expression_until = 0;
    uint32_t _vibe_expression_event = 0;
    uint32_t _vibe_next_idle = 0;
    uint8_t _vibe_idle_index = 0;
    void initVibe(lv_obj_t* parent);
    void updateVibe();
    void drawVibe(lv_layer_t* layer, int x, int y);
    static void drawVibeEvent(lv_event_t* event);
};
}  // namespace view
