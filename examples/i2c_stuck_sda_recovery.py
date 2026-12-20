"""Check that an I2C write fails cleanly, instead of hanging, when SDA is stuck low.

A device that holds SDA low (for example one reset in the middle of a read)
used to hang the u2if firmware on the next I2C write, until the board was
unplugged (adafruit/u2if#26). Fixed firmware gives up after a per-byte
timeout, clocks the bus free, and replies with an error.

Nothing needs to be wired up. The test drives I2C0 SDA low as a GPIO to stand
in for the stuck device. Devices already on I2C0 are fine: they should be
found again at the end.

Steps:
  1. Scan I2C0 with the internal pull-ups.
  2. Hold SDA low and write one byte. The write must fail within --timeout seconds.
  3. Check the board still answers and SDA is released.
  4. Repeat steps 2 and 3, to show recovery works more than once.
  5. Scan again and compare with step 1.

Run from the repo root:
    PYTHONPATH=source python examples/i2c_stuck_sda_recovery.py
    PYTHONPATH=source python examples/i2c_stuck_sda_recovery.py --sda 4   # board not in the table

With firmware that lacks the fix, the write in step 2 never returns. The test
reports the hang and exits, and the board has to be unplugged and plugged back in.
"""
import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from machine import I2C, Pin, Device  # noqa: E402

# (VID, PID) -> (name, I2C0 SDA GPIO); None = I2C0 is not enabled on that board
BOARDS = {
    (0xCAFE, 0x4005): ("Raspberry Pi Pico", 4),
    (0x239A, 0x00F1): ("Adafruit Feather RP2040", 4),
    (0x239A, 0x8130): ("Adafruit Feather RP2040 CAN", 4),
    (0x239A, 0x812C): ("Adafruit Feather RP2040 ThinkInk", 4),
    (0x239A, 0x812E): ("Adafruit Feather RP2040 RFM", 4),
    (0x239A, 0x00FD): ("Adafruit ItsyBitsy RP2040", None),
    (0x239A, 0x0105): ("Adafruit KB2040", 12),
    (0x239A, 0x0109): ("Adafruit QT2040 Trinkey", 16),
    (0x239A, 0x00F7): ("Adafruit QT Py RP2040", 24),
}

ADDRESS = 0x50  # any address works: with SDA low, nothing can answer


def call_with_timeout(fn, timeout):
    """Run fn() in a thread. Return (finished, result or exception, seconds)."""
    outcome = {}

    def run():
        try:
            outcome["result"] = fn()
        except Exception as e:  # the error is what we want to see
            outcome["result"] = e

    start = time.perf_counter()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout)
    return not worker.is_alive(), outcome.get("result"), time.perf_counter() - start


def hang(timeout):
    print(f"FAIL  no reply after {timeout:.0f} s: the firmware is hung (issue #26).")
    print("      Unplug the board and plug it back in.")
    sys.stdout.flush()  # os._exit skips the normal flush
    os._exit(1)  # the HID read can't be interrupted, so don't wait for it


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sda", type=int, help="override the I2C0 SDA GPIO")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds to wait for a reply (default 5)")
    args = parser.parse_args()

    dev = Device()
    name, sda_id = BOARDS.get((dev.vid, dev.pid), (f"unknown {dev.vid:04x}:{dev.pid:04x}", 4))
    sda_id = args.sda if args.sda is not None else sda_id
    if sda_id is None:
        print(f"SKIP  {name} has no I2C0 in the u2if firmware")
        sys.exit(0)
    print(f"Board: {name}   firmware {'.'.join(map(str, dev.get_firmware_version()))}   I2C0 SDA: GP{sda_id}")

    i2c = I2C(i2c_index=0, frequency=100_000, pullup=True)
    before = i2c.scan()
    print(f"\nDevices before: {[hex(a) for a in before] or 'none'}")

    failures = []
    for attempt in (1, 2):
        print(f"\n--- Attempt {attempt}: write to {ADDRESS:#04x} with SDA held low")
        sda = Pin(sda_id, Pin.OUT, value=Pin.LOW)
        held = sda.value()
        print(f"    SDA reads {held} while held low")

        finished, result, seconds = call_with_timeout(lambda: i2c.writeto(ADDRESS, b"\x00"), args.timeout)
        if not finished:
            hang(args.timeout)
        if isinstance(result, RuntimeError):
            print(f"    write failed after {seconds * 1000:.0f} ms, as it should: {result}")
        else:
            failures.append(f"attempt {attempt}: the write succeeded with SDA held low")
            print(f"    write returned {result!r} after {seconds * 1000:.0f} ms; it should have failed")

        finished, version, seconds = call_with_timeout(dev._get_firmware_version, args.timeout)
        if not finished:
            hang(args.timeout)
        print(f"    board still answers: firmware {'.'.join(map(str, version))} in {seconds * 1000:.0f} ms")

        released = sda.value()  # GPIO_GET_VALUE reads the pad without changing its function
        print(f"    SDA reads {released} after the firmware cleared the bus")
        if released != 1:
            failures.append(f"attempt {attempt}: SDA still low after recovery")

    after = i2c.scan()
    print(f"\nDevices after:  {[hex(a) for a in after] or 'none'}")
    if after != before:
        failures.append(f"scan changed: {[hex(a) for a in before]} before, {[hex(a) for a in after]} after")
    i2c.deinit()

    print()
    if failures:
        for failure in failures:
            print(f"FAIL  {failure}")
        sys.exit(1)
    print("PASS  the write failed without hanging, and I2C0 works again")


if __name__ == "__main__":
    main()
