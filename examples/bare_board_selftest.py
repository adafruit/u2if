"""Smoke-test u2if firmware on a bare board: nothing needs to be wired to it.

Every check uses only what is on the board itself:
  * HID command round-trips (firmware version, serial number, latency)
  * GPIO with the chip's internal pull-up/pull-down on one floating pin
  * GPIO interrupts, triggered by flipping that pin's pulls
  * ADC read of the same pin (any 12-bit value is accepted)
  * PWM and plain on/off on the onboard LED (if the board has one)
  * WS2812 writes to the onboard NeoPixel (or the test pin, if there is none)
  * SPI writes small enough for HID and large enough for the CDC stream path
  * I2C scan with internal pull-ups (an empty bus is expected)

Run from the repo root:
    PYTHONPATH=source python examples/bare_board_selftest.py
    PYTHONPATH=source python examples/bare_board_selftest.py --pin 22   # pick another floating pin

The test pin (default GP26, labelled A0 or A3 on most boards) must have nothing connected to it.
Run it once on new firmware and once on the release UF2, then compare the output.
"""
import argparse
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from machine import Pin, PWM, ADC, SPI, I2C, WS2812B, Device  # noqa: E402
from machine import u2if_const as const  # noqa: E402

# (VID, PID) -> (name, LED GPIO, NeoPixel GPIO, NeoPixel power GPIO); None = unknown, use --led/--neopixel
BOARDS = {
    (0xCAFE, 0x4005): ("Raspberry Pi Pico", 25, None, None),
    (0x239A, 0x00F1): ("Adafruit Feather RP2040", 13, 16, None),
    (0x239A, 0x8130): ("Adafruit Feather RP2040 CAN", 13, None, None),
    (0x239A, 0x812C): ("Adafruit Feather RP2040 ThinkInk", 13, None, None),
    (0x239A, 0x812E): ("Adafruit Feather RP2040 RFM", 13, None, None),
    (0x239A, 0x00FD): ("Adafruit ItsyBitsy RP2040", 11, 17, 16),
    (0x239A, 0x0105): ("Adafruit KB2040", None, 17, None),
    (0x239A, 0x0109): ("Adafruit QT2040 Trinkey", None, 27, None),
    (0x239A, 0x00F7): ("Adafruit QT Py RP2040", None, 12, 11),
}

results = []


def check(name):
    """Run a test function and record PASS / FAIL / SKIP."""
    def wrap(fn):
        def run(*args, **kwargs):
            print(f"\n--- {name}")
            try:
                detail = fn(*args, **kwargs)
                status = "PASS"
            except SkipTest as e:
                status, detail = "SKIP", str(e)
            except Exception as e:  # keep going so one failure doesn't hide the rest
                traceback.print_exc()
                status, detail = "FAIL", f"{type(e).__name__}: {e}"
            print(f"    {status}  {detail or ''}")
            results.append((name, status, detail or ""))
        return run
    return wrap


class SkipTest(Exception):
    pass


def unsupported(e):
    return "Unknown command" in str(e)


@check("HID: firmware version and serial number")
def test_identity(dev):
    vn = dev.get_firmware_version()
    sn = dev.get_serial_number()
    assert len(vn) == 3, vn
    assert sn, "empty serial number"
    return f"version {'.'.join(map(str, vn))}, serial {sn}"


@check("HID: 500 command round-trips")
def test_latency(pin_id):
    pin = Pin(pin_id, Pin.IN, Pin.PULL_UP)
    start = time.perf_counter()
    for _ in range(500):
        pin.value()
    ms = (time.perf_counter() - start) * 1000 / 500
    return f"{ms:.2f} ms per round-trip"


@check("GPIO: internal pull-up / pull-down on the test pin")
def test_pulls(pin_id):
    pin = Pin(pin_id)
    for _ in range(3):
        pin.init(Pin.IN, Pin.PULL_UP)
        time.sleep(0.01)
        up = pin.value()
        pin.init(Pin.IN, Pin.PULL_DOWN)
        time.sleep(0.01)
        down = pin.value()
        assert (up, down) == (1, 0), \
            f"GP{pin_id} read {up} with pull-up and {down} with pull-down; is something connected to it?"
    return f"GP{pin_id} follows its pulls"


@check("GPIO: edge interrupts from flipping the pulls")
def test_irq(pin_id):
    events = []
    pin = Pin(pin_id, Pin.IN, Pin.PULL_UP)
    time.sleep(0.01)
    pin.irq(lambda gpio, event: events.append(event), Pin.IRQ_FALLING | Pin.IRQ_RISING)
    try:
        for _ in range(3):
            pin.init(Pin.IN, Pin.PULL_DOWN)
            time.sleep(0.01)
            pin.init(Pin.IN, Pin.PULL_UP)
            time.sleep(0.01)
        Pin.process_irq()
    finally:
        pin.irq(None)
    falling = events.count(const.EVENT_FALLING)
    rising = events.count(const.EVENT_RISING)
    assert falling and rising, f"saw {falling} falling and {rising} rising edges"
    return f"{falling} falling, {rising} rising"


@check("ADC: read the test pin")
def test_adc(pin_id):
    if not 26 <= pin_id <= 28:
        raise SkipTest(f"the ADC only accepts GP26-GP28 (test pin is GP{pin_id})")
    adc = ADC(pin_id)
    values = [adc.value() for _ in range(5)]
    assert all(0 <= v <= 4095 for v in values), values
    return f"raw {values} (floating pin, any value is fine)"


@check("GPIO + PWM: onboard LED")
def test_led(led_id, watch):
    if led_id is None:
        raise SkipTest("this board has no plain onboard LED")
    led = Pin(led_id, Pin.OUT)
    for _ in range(3):
        led.on()
        time.sleep(0.15 if watch else 0.01)
        led.off()
        time.sleep(0.15 if watch else 0.01)
    pwm = PWM(led)
    try:
        pwm.freq(1000)
        freq = pwm.freq()
        assert abs(freq - 1000) <= 10, f"asked for 1000 Hz, got {freq}"
        for duty in list(range(0, 65536, 4096)) + list(range(65535, -1, -4096)):
            pwm.duty_u16(duty)
            time.sleep(0.03 if watch else 0)
        pwm.duty_u16(32768)
        got = pwm.duty_u16()
        assert abs(got - 32768) <= 64, f"set duty 32768, read {got}"
        pwm.duty_u16(0)
    finally:
        pwm.deinit()
    return f"GP{led_id} blinked 3x then faded" + ("" if watch else " (quietly)")


@check("WS2812: stream colours, then check an oversize frame is refused cleanly")
def test_ws2812(np_pin, np_power, test_pin, watch):
    pin = np_pin if np_pin is not None else test_pin
    if np_power is not None:
        Pin(np_power, Pin.OUT, value=Pin.HIGH)
    try:
        strip = WS2812B(pin)
    except RuntimeError as e:
        if unsupported(e):
            raise SkipTest("WS2812 is not enabled in this firmware build")
        raise
    try:
        for colour in [(32, 0, 0), (0, 32, 0), (0, 0, 32), (0, 0, 0)]:
            strip.write([colour])
            time.sleep(0.3 if watch else 0.01)
        strip.write([(0, 0, 0)] * 300)  # 1200 bytes on the CDC stream
        # The firmware ACKs when the DMA starts and stays busy (error 0x02) until the strip
        # has been clocked out: ~30 us per pixel. The host library doesn't wait, so we do.
        busy = time.perf_counter()
        try:
            strip.write([(0, 0, 0)])
        except RuntimeError as e:
            assert "in progress" in str(e), e
            print("    (write 2 ms after a 300-pixel frame was refused as busy, as expected)")
        time.sleep(max(0.0, 0.02 - (time.perf_counter() - busy)))
        try:
            strip.write([(0, 0, 0)] * 1001)  # one more than WS2812_SIZE
        except RuntimeError as e:
            assert "too many" in str(e), e
        else:
            raise AssertionError("1001-pixel frame was accepted; is WS2812_SIZE larger than 1000?")
        strip.write([(0, 0, 0)])  # still usable after the refusal
    finally:
        strip.deinit()
    where = "onboard NeoPixel" if np_pin is not None else "test pin (nothing to see)"
    return f"GP{pin} {where}: red, green, blue, off; oversize frame refused"


@check("SPI: HID-sized and CDC-streamed writes, plus a read")
def test_spi():
    spi = None
    for index in (0, 1):
        candidate = SPI(spi_index=index)
        try:
            candidate.init(baudrate=8_000_000)
        except RuntimeError as e:
            if unsupported(e):
                continue
            raise
        spi = candidate
        break
    if spi is None:
        raise SkipTest("no SPI interface enabled")
    try:
        timings = []
        # 61 = one HID report; 192 = largest HID path; 193+ use the CDC stream.
        # 1216 = one StreamBuffer; 1280 = multiple of 64 (pad-byte path); 8000 = many chunks.
        for size in (61, 192, 193, 1216, 1280, 8000):
            buf = bytes((i * 7) & 0xFF for i in range(size))
            start = time.perf_counter()
            spi.write(buf)
            elapsed = time.perf_counter() - start
            timings.append(f"{size}B {elapsed * 1000:.0f}ms")
        data = spi.read(16)
        assert len(data) == 16, f"asked for 16 bytes, got {len(data)}"
    finally:
        spi.deinit()
    return f"SPI{index}: " + ", ".join(timings)


@check("I2C: scan with internal pull-ups")
def test_i2c():
    for index in (0, 1):
        try:
            i2c = I2C(i2c_index=index, frequency=100_000, pullup=True)
        except RuntimeError as e:
            if unsupported(e):
                continue
            raise
        try:
            found = i2c.scan()
        finally:
            i2c.deinit()
        return f"I2C{index}: found {[hex(a) for a in found] or 'nothing (expected on a bare board)'}"
    raise SkipTest("no I2C interface enabled")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pin", type=int, default=26, help="floating GPIO for pull/IRQ/ADC tests (default 26)")
    parser.add_argument("--led", type=int, help="override the onboard LED GPIO")
    parser.add_argument("--neopixel", type=int, help="override the onboard NeoPixel GPIO")
    parser.add_argument("--quick", action="store_true", help="skip the pauses that make the LEDs visible")
    args = parser.parse_args()

    dev = Device()
    name, led, np_pin, np_power = BOARDS.get((dev.vid, dev.pid), (f"unknown {dev.vid:04x}:{dev.pid:04x}", None, None, None))
    led = args.led if args.led is not None else led
    np_pin = args.neopixel if args.neopixel is not None else np_pin
    print(f"Board: {name}   test pin: GP{args.pin}   LED: {led}   NeoPixel: {np_pin}")

    watch = not args.quick
    test_identity(dev)
    test_latency(args.pin)
    test_pulls(args.pin)
    test_irq(args.pin)
    test_adc(args.pin)
    test_led(led, watch)
    test_ws2812(np_pin, np_power, args.pin, watch)
    test_spi()
    test_i2c()

    print("\n==== Summary")
    for test, status, detail in results:
        print(f"{status:4}  {test}")
    failed = [r for r in results if r[1] == "FAIL"]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed or skipped, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
