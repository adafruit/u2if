#include "ModeActivity.h"

#include "hardware/gpio.h"
#include "board_config.h"

// Activity led, set per board in board_config.h. -1 means none.
const int LED_PIN = ACTIVITY_LED_PIN;
DeviceState ModeActivity::_sDeviceState = DeviceState::NOT_MOUNTED;
repeating_timer_t ModeActivity::_sLedTimer;
bool ModeActivity::_sLedActive = false;
uint32_t ModeActivity::_sBlinkPeriodCount;
// CONST
const int32_t LED_TASK_PERIODS_MS = 50;
const uint32_t NOT_MOUNTED_STATE_PERIODS_MS = 1000;
const uint32_t SUSPENDED_STATE_PERIODS_MS = 2500;


ModeActivity::ModeActivity() {
    _sDeviceState = DeviceState::NOT_MOUNTED;
    _sBlinkPeriodCount = 0;
}

ModeActivity::~ModeActivity() {

}

void ModeActivity::init() {
    if(LED_PIN < 0)
        return;
    // init activity led and timer
    gpio_init(LED_PIN);
    gpio_set_dir(LED_PIN, true);
    gpio_put(LED_PIN, false);
    _sLedActive = add_repeating_timer_ms(-LED_TASK_PERIODS_MS, ledTask, NULL, &_sLedTimer);
}

// Called before the host sets a pin up. If it is the activity led's pin,
// stop the timer so it no longer writes the pin. The activity led stays off
// until the next reset.
void ModeActivity::releasePin(uint gpio) {
    if(_sLedActive && LED_PIN >= 0 && gpio == static_cast<uint>(LED_PIN)) {
        cancel_repeating_timer(&_sLedTimer);
        _sLedActive = false;
    }
}

void ModeActivity::setDeviceState(DeviceState deviceState) {
    _sDeviceState = deviceState;
    if(_sDeviceState == DeviceState::MOUNTED) {
        _sBlinkPeriodCount = 10;
    }
}

DeviceState ModeActivity::getDeviceState() {
    return _sDeviceState;
}

void ModeActivity::setBlinking() {
    _sBlinkPeriodCount = 2;
}

void ModeActivity::setBlinkingInfinite() {
    _sBlinkPeriodCount = 0xFFFFFFFF;
}

bool ModeActivity::ledTask(repeating_timer_t *rt) {
    (void)rt;
    static bool led_state = false;
    static uint32_t periodCounter = 0;

    if(_sDeviceState == DeviceState::SUSPENDED || _sDeviceState == DeviceState::NOT_MOUNTED) {
        led_state = !!(periodCounter == 0);

        if(++periodCounter > (_sDeviceState == DeviceState::SUSPENDED ? SUSPENDED_STATE_PERIODS_MS/LED_TASK_PERIODS_MS : NOT_MOUNTED_STATE_PERIODS_MS/LED_TASK_PERIODS_MS))
            periodCounter = 0;
    } else if(_sDeviceState == DeviceState::MOUNTED) {
        if(_sBlinkPeriodCount > 0) {
            led_state = 1 - led_state;
            _sBlinkPeriodCount--;
        } else {
            led_state = false;
        }
    } else {
        led_state = 1 - led_state;
    }
    gpio_put(LED_PIN, led_state);

    return true;
}
