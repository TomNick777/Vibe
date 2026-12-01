"""Exercise the firmware's actual button handler with deterministic key edges."""
import os
import subprocess
from pathlib import Path


def test_grok_hold_release_routes_without_hid(tmp_path):
    root = Path(__file__).resolve().parents[2]
    source = (root / "main/apps/app_codex/app_codex.cpp").read_text(encoding="utf-8")
    handler = source.split("void AppCodex::handleBluetoothKeys()", 1)[1]
    handler = "void AppCodex::handleBluetoothKeys()" + handler.split(
        "void AppCodex::onClose()", 1)[0]
    harness = r'''
#include <cassert>
#include <cstdint>
namespace view { struct CodexView { enum class VoiceMode {Idle, Recording, Processing}; }; }
struct Button {
    bool down=false, press=false, release=false;
    bool isPressed(){return down;}
    bool wasPressed(){return press;}
    bool wasReleased(){return release;}
    bool pressedFor(unsigned){return false;}
};
struct HAL { Button btnA,btnB; void vibrate(int,int){} unsigned millis(){return 100;} } hal;
HAL& GetHAL(){return hal;}
namespace mclog { template<class... T> void tagDebug(T...){} }
namespace ble_bridge {
    bool busy=false, available=true; int starts=0,stops=0,hid=0;
    bool ask_busy(){return busy;}
    bool begin_ask(){if(busy||!available)return false; ++starts;busy=true;return true;}
    void end_ask(){++stops;}
    void set_voice_capture_active(bool){}
    void send_confirm_long_press(){++hid;}
    void send_codex_enter(){++hid;}
}
struct View {bool grok=false; bool grokVoiceMode(){return grok;}} ui;
struct AppCodex {
    View* _view=&ui;
    bool _ask_button_active=false,_ask_keys_suppressed=false,_voice_session_interrupted=true;
    bool _confirm_long_sent=false,_confirm_routes_to_primary=false,_voice_active=false;
    unsigned _fault_first_vibration_at_ms=1,_fault_second_vibration_at_ms=1,_voice_mode_since_ms=0;
    static constexpr unsigned kConfirmLongPressMs=2000;
    view::CodexView::VoiceMode _voice_mode=view::CodexView::VoiceMode::Idle;
    struct Info {const char* name="Vibe";} info;
    Info getAppInfo(){return info;}
    bool shouldRouteConfirmAsPrimary(){return false;}
    int downs=0,ups=0;
    void handlePrimaryInputDown(const char*){++downs;}
    void handlePrimaryInputUp(const char*){++ups;}
    void handleBluetoothKeys();
};
'''
    cases = r'''
int main(){
    AppCodex app;
    ui.grok=true;
    hal.btnA={true,true,false};app.handleBluetoothKeys();
    assert(app._ask_button_active&&ble_bridge::starts==1&&!app._voice_session_interrupted);
    hal.btnA.press=false;app.handleBluetoothKeys();assert(ble_bridge::starts==1);
    // The recording itself is busy; release still submits exactly once.
    hal.btnA={false,false,true};app.handleBluetoothKeys();
    assert(!app._ask_button_active&&ble_bridge::stops==1);
    app.handleBluetoothKeys();assert(ble_bridge::stops==1);
    hal.btnA={true,true,false};app.handleBluetoothKeys();assert(ble_bridge::starts==1);
    hal.btnA={};hal.btnB={false,false,true};app.handleBluetoothKeys();
    assert(ble_bridge::hid==0&&app.downs==0&&app.ups==0);
    // A failed start must not fall back to desktop input.
    ble_bridge::busy=false;ble_bridge::available=false;
    hal.btnB={};hal.btnA={true,true,false};app.handleBluetoothKeys();
    assert(!app._ask_button_active&&app.downs==0);
    hal.btnA={false,false,true};app.handleBluetoothKeys();assert(app.ups==0);
    // A single short physical press also produces one start/stop pair.
    ble_bridge::available=true;hal.btnA={true,true,false};app.handleBluetoothKeys();
    hal.btnA={false,false,true};app.handleBluetoothKeys();
    assert(ble_bridge::starts==2&&ble_bridge::stops==2);
    // Ordinary mode retains its primary key path.
    ble_bridge::busy=false;ui.grok=false;
    hal.btnA={true,true,false};app.handleBluetoothKeys();
    hal.btnA={false,false,true};app.handleBluetoothKeys();
    assert(app.downs==1&&app.ups==1&&ble_bridge::hid==0);
}
'''
    cpp = tmp_path / "input_modes.cpp"
    cpp.write_text(harness + handler + cases, encoding="utf-8")
    exe = tmp_path / "input_modes.exe"
    compiler = root / ".tools/msys64/ucrt64/bin/g++.exe"
    environment = os.environ.copy()
    environment["PATH"] = str(compiler.parent) + os.pathsep + environment.get("PATH", "")
    subprocess.run(
        [str(compiler), "-static", "-std=c++17", str(cpp), "-o", str(exe)],
        check=True, capture_output=True, timeout=60, env=environment)
    subprocess.run([str(exe)], check=True, timeout=10)
