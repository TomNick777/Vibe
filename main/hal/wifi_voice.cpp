// SPDX-License-Identifier: MIT
#include "wifi_voice.h"
#include "ask_reply_audio.h"
#include "ble_bridge.h"
#include "reply_assembly.h"
#include "utils/settings/settings.h"
#include "utils/wifi_stack/wifi_stack.h"
#include <algorithm>
#include <atomic>
#include <cstring>
#include <fcntl.h>
#include <mutex>
#include <vector>
#include <cJSON.h>
#include <esp_event.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <esp_tls.h>
#include <esp_wifi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <lwip/sockets.h>
#include <mbedtls/ssl.h>

namespace {
constexpr char kTag[] = "WiFi-Voice";
constexpr size_t kMaxFrame = 16384;
struct Outgoing { uint16_t size; char kind; uint8_t data[640]; };
std::recursive_mutex mutex;
std::atomic<bool> enabled{false}, chosen{false}, connected{false}, recording{false}, running{false};
std::atomic<uint32_t> revision{0}, state_sequence{1}, text_sequence{0};
std::atomic<bool> overflow{false};
std::string configuration, state, text, connection = "WIFI NOT SET";
uint32_t capture_id = 0;
QueueHandle_t outgoing = nullptr;
TaskHandle_t worker = nullptr;
esp_netif_t* station = nullptr;
size_t audio_offset = 0, audio_size = 0;
std::atomic<bool> receiving{false};
int64_t last_audio_at = 0;

std::string field(cJSON* root, const char* name)
{
    auto* item = cJSON_GetObjectItemCaseSensitive(root, name);
    return cJSON_IsString(item) ? item->valuestring : "";
}

void set_state(const std::string& value)
{
    std::lock_guard<std::recursive_mutex> lock(mutex);
    state = value;
    ++state_sequence;
}

void set_connection(const std::string& value)
{
    std::lock_guard<std::recursive_mutex> lock(mutex);
    if (connection != value) { connection = value; ++state_sequence; }
}

bool enqueue(char kind, const void* data, size_t size)
{
    if (!outgoing || size > 640) return false;
    Outgoing frame{};
    frame.size = size;
    frame.kind = kind;
    memcpy(frame.data, data, size);
    if (xQueueSend(outgoing, &frame, 0) != pdTRUE) { overflow = true; return false; }
    return true;
}

bool command(const std::string& value) { return enqueue('J', value.data(), value.size()); }

bool write_all(esp_tls_t* tls, const uint8_t* bytes, size_t size)
{
    size_t offset = 0;
    const int64_t started = esp_timer_get_time();
    while (offset < size && enabled && !overflow) {
        const int count = esp_tls_conn_write(tls, bytes + offset, size - offset);
        if (count > 0) offset += count;
        else if (count == MBEDTLS_ERR_SSL_WANT_WRITE || count == MBEDTLS_ERR_SSL_WANT_READ) {
            if (esp_timer_get_time() - started > 3000000) return false;
            vTaskDelay(pdMS_TO_TICKS(2));
        } else return false;
    }
    return offset == size;
}

bool send_frame(esp_tls_t* tls, char kind, const void* data, size_t size)
{
    const uint32_t n = size + 1;
    const uint8_t header[] = {uint8_t(n >> 24), uint8_t(n >> 16), uint8_t(n >> 8), uint8_t(n), uint8_t(kind)};
    return write_all(tls, header, sizeof(header)) && write_all(tls, static_cast<const uint8_t*>(data), size);
}

bool receive_frame(char kind, const uint8_t* data, size_t size)
{
    if (kind == 'A') {
        if (!receiving || recording || audio_offset + size > audio_size ||
            !ask_reply_audio::append_stream(audio_offset, data, size)) return false;
        audio_offset += size;
        last_audio_at = esp_timer_get_time();
        return true;
    }
    if (kind != 'J') return false;
    cJSON* root = cJSON_ParseWithLength(reinterpret_cast<const char*>(data), size);
    if (!root) return false;
    const auto type = field(root, "type");
    bool valid = true;
    if (type == "ready") {
        connected = true;
        set_connection("WIFI READY");
        set_state("");
        ESP_LOGI(kTag, "authenticated Wi-Fi voice ready");
    } else if (type == "state") {
        const auto value = field(root, "status");
        // A late recording ack must never overwrite a locally submitted stop.
        if (value != "recording" || recording) set_state(value == "idle" ? "" : value);
    } else if (type == "panel") {
        auto* panel = cJSON_GetObjectItemCaseSensitive(root, "panel");
        char* raw = cJSON_PrintUnformatted(panel);
        if (raw) { ble_bridge::ingest_wifi_panel(raw); cJSON_free(raw); }
    } else if (type == "reply") {
        const auto reply = field(root, "text");
        const auto id = field(root, "id");
        auto* bytes = cJSON_GetObjectItemCaseSensitive(root, "size");
        auto* samples = cJSON_GetObjectItemCaseSensitive(root, "samples");
        valid = chosen && !recording && id == std::to_string(capture_id) && reply.size() <= 12288 &&
                !reply.empty() && ask_reply::valid_utf8(reply) && cJSON_IsNumber(bytes) && cJSON_IsNumber(samples) &&
                bytes->valuedouble > 0 && bytes->valuedouble <= ask_reply_audio::kMaxBytes &&
                samples->valuedouble > 0 && samples->valuedouble <= ask_reply_audio::kMaxSamples;
        if (valid) {
            ask_reply_audio::cancel();
            valid = ask_reply_audio::begin_stream(bytes->valueint, samples->valueint);
        }
        if (valid) {
            std::lock_guard<std::recursive_mutex> lock(mutex);
            text = reply;
            ++text_sequence;
            audio_offset = 0;
            audio_size = bytes->valueint;
            receiving = true;
            last_audio_at = esp_timer_get_time();
            set_state("reply");
        }
    } else if (type == "reply_end") {
        valid = receiving && audio_offset == audio_size && ask_reply_audio::finish_stream();
        receiving = false;
    } else if (type != "pong") valid = false;
    cJSON_Delete(root);
    return valid;
}

bool stream(esp_tls_t* tls, const std::string& token)
{
    const auto hello = "{\"type\":\"hello\",\"version\":1,\"token\":\"" + token + "\"}";
    if (!send_frame(tls, 'J', hello.data(), hello.size())) return false;
    int sock = -1;
    esp_tls_get_conn_sockfd(tls, &sock);
    if (sock < 0 || fcntl(sock, F_SETFL, fcntl(sock, F_GETFL, 0) | O_NONBLOCK) < 0) return false;
    std::vector<uint8_t> input;
    input.reserve(kMaxFrame + 2048);
    uint8_t buffer[2048];
    int64_t last_rx = esp_timer_get_time(), last_ping = 0;
    bool power_mode = !chosen;
    const uint32_t active_revision = revision;
    while (enabled && !overflow) {
        if (active_revision != revision) return false;
        if (power_mode != chosen) {
            power_mode = chosen;
            esp_wifi_set_ps(power_mode ? WIFI_PS_NONE : WIFI_PS_MIN_MODEM);
        }
        Outgoing frame{};
        for (int i = 0; i < 8 && xQueueReceive(outgoing, &frame, 0) == pdTRUE; ++i)
            if (!send_frame(tls, frame.kind, frame.data, frame.size)) return false;
        const int count = esp_tls_conn_read(tls, buffer, sizeof(buffer));
        if (count > 0) {
            last_rx = esp_timer_get_time();
            input.insert(input.end(), buffer, buffer + count);
            while (input.size() >= 4) {
                const uint32_t n = uint32_t(input[0]) << 24 | uint32_t(input[1]) << 16 |
                                   uint32_t(input[2]) << 8 | input[3];
                if (!n || n > kMaxFrame) return false;
                if (input.size() < n + 4) break;
                if (!receive_frame(input[4], input.data() + 5, n - 1)) return false;
                input.erase(input.begin(), input.begin() + n + 4);
            }
        } else if (count != MBEDTLS_ERR_SSL_WANT_READ && count != MBEDTLS_ERR_SSL_WANT_WRITE &&
                   count != MBEDTLS_ERR_SSL_TIMEOUT) return false;
        const auto now = esp_timer_get_time();
        if (now - last_rx > 15000000 || (receiving && now - last_audio_at > 8000000)) return false;
        if (now - last_ping > 5000000) {
            constexpr char ping[] = "{\"type\":\"ping\"}";
            if (!send_frame(tls, 'J', ping, sizeof(ping) - 1)) return false;
            last_ping = now;
        }
        vTaskDelay(pdMS_TO_TICKS(2));
    }
    return false;
}

void task(void*)
{
    bool wifi_started = false;
    uint32_t applied = UINT32_MAX;
    std::string host, token, cert;
    int port = 0;
    while (true) {
        if (!enabled) {
            if (wifi_started) { esp_wifi_disconnect(); esp_wifi_stop(); wifi_started = false; }
            running = false;
            applied = UINT32_MAX;
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        running = true;
        const uint32_t current = revision;
        if (current != applied) {
            std::string raw;
            { std::lock_guard<std::recursive_mutex> lock(mutex); raw = configuration; }
            if (raw.empty()) { set_connection("WIFI NOT SET"); vTaskDelay(pdMS_TO_TICKS(200)); continue; }
            cJSON* root = cJSON_Parse(raw.c_str());
            const auto ssid = field(root, "ssid"), password = field(root, "password");
            host = field(root, "host"); token = field(root, "token"); cert = field(root, "cert");
            port = cJSON_GetObjectItemCaseSensitive(root, "port")->valueint;
            cJSON_Delete(root);
            if (!wifi_stack::ensure_ready()) { vTaskDelay(pdMS_TO_TICKS(1000)); continue; }
            if (!station) station = esp_netif_create_default_wifi_sta();
            if (wifi_started) { esp_wifi_disconnect(); esp_wifi_stop(); }
            wifi_config_t config{};
            memcpy(config.sta.ssid, ssid.data(), ssid.size());
            memcpy(config.sta.password, password.data(), password.size());
            config.sta.pmf_cfg.capable = true;
            if (esp_wifi_set_mode(WIFI_MODE_STA) != ESP_OK ||
                esp_wifi_set_config(WIFI_IF_STA, &config) != ESP_OK || esp_wifi_start() != ESP_OK) {
                set_connection("WIFI ERROR"); vTaskDelay(pdMS_TO_TICKS(1000)); continue;
            }
            esp_wifi_set_ps(WIFI_PS_MIN_MODEM);
            wifi_started = true;
            applied = current;
        }
        esp_netif_ip_info_t ip{};
        wifi_ap_record_t ap{};
        if (!station || esp_wifi_sta_get_ap_info(&ap) != ESP_OK ||
            esp_netif_get_ip_info(station, &ip) != ESP_OK || ip.ip.addr == 0) {
            set_connection("WIFI CONNECTING");
            esp_wifi_connect();
            for (int i = 0; i < 30 && enabled && current == revision; ++i) vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        set_connection("BRIDGE CONNECTING");
        esp_tls_cfg_t config{};
        config.cacert_buf = reinterpret_cast<const unsigned char*>(cert.c_str());
        config.cacert_bytes = cert.size() + 1;
        config.common_name = "vibe-bridge.local";
        config.timeout_ms = 4000;
        esp_tls_t* tls = esp_tls_init();
        overflow = false;
        xQueueReset(outgoing);
        if (tls && esp_tls_conn_new_sync(host.c_str(), host.size(), port, &config, tls) == 1) {
            esp_wifi_set_ps(chosen ? WIFI_PS_NONE : WIFI_PS_MIN_MODEM);
            stream(tls, token);
        }
        if (tls) esp_tls_conn_destroy(tls);
        connected = false;
        recording = false;
        if (receiving || chosen) ask_reply_audio::cancel();
        receiving = false;
        if (chosen) set_state("failed");
        set_connection("BRIDGE OFFLINE");
        for (int i = 0; i < 20 && enabled && current == revision; ++i) vTaskDelay(pdMS_TO_TICKS(100));
    }
}
}  // namespace

namespace wifi_voice {
void set_enabled(bool value)
{
    if (value && !worker) {
        { Settings settings("vibe_wifi"); configuration = settings.GetString("config"); }
        outgoing = xQueueCreate(24, sizeof(Outgoing));
        if (!outgoing || xTaskCreate(task, "vibe_wifi", 8192, nullptr, 4, &worker) != pdPASS) return;
    }
    chosen = false;
    enabled = value;
    if (!value) {
        recording = connected = false;
        ask_reply_audio::cancel();
        for (int i = 0; i < 70 && running; ++i) vTaskDelay(pdMS_TO_TICKS(100));
    }
}
void select(bool grok)
{
    if (chosen.exchange(grok) == grok) return;
    if (connected) command(grok ? "{\"type\":\"mode\",\"grok\":true}" : "{\"type\":\"mode\",\"grok\":false}");
    ask_reply_audio::cancel();
    {
        std::lock_guard<std::recursive_mutex> lock(mutex);
        text.clear();
        ++text_sequence;
    }
    set_state("");
}
bool selected() { return chosen; }
bool ready() { return connected; }
bool capture_active() { return enabled && recording && connected; }
bool begin()
{
    std::lock_guard<std::recursive_mutex> lock(mutex);
    if (!chosen || !connected || busy() || receiving) return false;
    ask_reply_audio::cancel();
    if (!capture_id) capture_id = esp_random();
    if (++capture_id == 0) ++capture_id;
    if (!command("{\"type\":\"start\",\"id\":" + std::to_string(capture_id) + "}")) return false;
    recording = true;
    set_state("recording");
    return true;
}
void end(bool cancel)
{
    std::lock_guard<std::recursive_mutex> lock(mutex);
    if (!recording.exchange(false)) return;
    const bool sent = command("{\"type\":\"" + std::string(cancel ? "cancel" : "stop") +
                              "\",\"id\":" + std::to_string(capture_id) + "}");
    set_state(cancel || !sent ? "failed" : "processing");
}
void push(const int16_t* samples, size_t count)
{
    std::lock_guard<std::recursive_mutex> lock(mutex);
    if (capture_active() && count == 320) enqueue('P', samples, count * sizeof(int16_t));
}
bool configure(const std::string& json)
{
    cJSON* root = cJSON_Parse(json.c_str());
    const auto ssid = field(root, "ssid"), password = field(root, "password"), host = field(root, "host");
    const auto token = field(root, "token"), cert = field(root, "cert");
    auto* port = cJSON_GetObjectItemCaseSensitive(root, "port");
    in_addr address{};
    const bool valid = ssid.size() > 0 && ssid.size() <= 32 && password.size() <= 63 &&
        inet_aton(host.c_str(), &address) && token.size() == 64 && cert.size() > 200 && cert.size() < 4096 &&
        cJSON_IsNumber(port) && port->valueint >= 1024 && port->valueint <= 65535;
    cJSON_Delete(root);
    if (!valid) return false;
    std::lock_guard<std::recursive_mutex> lock(mutex);
    if (json == configuration) return true;
    if (recording || busy()) return false;
    Settings settings("vibe_wifi", true);
    settings.SetString("config", json);
    configuration = json;
    ++revision;
    return true;
}
std::string status() { std::lock_guard<std::recursive_mutex> lock(mutex); return state; }
std::string connection_text() { std::lock_guard<std::recursive_mutex> lock(mutex); return connection; }
std::string reply_text() { std::lock_guard<std::recursive_mutex> lock(mutex); return text; }
uint32_t sequence() { return state_sequence; }
uint32_t reply_sequence() { return text_sequence; }
bool busy() { const auto value = status(); return value == "recording" || value == "processing"; }
}  // namespace wifi_voice
