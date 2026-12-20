"""Check that an I2C write fails cleanly, instead of hanging, when the bus is stuck low.

A device that holds SDA low (for example one reset in the middle of a read)
used to hang the u2if firmware on the next I2C write, until the board was
unplugged (adafruit/u2if#26). Fixed firmware gives up after a per-byte
timeout, clocks SCL up to 9 times to free SDA, sends a STOP, and replies
with an error.

With no options nothing needs to be wired up: the test drives I2C0 SDA low as
a GPIO to stand in for the stuck device. The firmware's recovery releases
that pin itself, so the SCL clocking is never needed.

To exercise the clocking too, jumper spare GPIOs to the bus and name them:
  --hold-sda GP   a pin wired to SDA. It holds SDA low where the firmware
                  can't release it, so the recovery clocks SCL all 9 times.
  --hold-scl GP   a pin wired to SCL. It counts the SCL clocks during the SDA
                  test, then holds SCL low for a test of its own.
Use pins nothing else drives (on a PicoMate, GP6 and GP7 are the encoder).

Steps:
  1. Scan I2C0 with the internal pull-ups.
  2. Hold SDA low and try each transfer: a one-byte write, a one-byte read and
     a streamed write (sent over the CDC port). Each must fail within --timeout
     seconds, and the board must still answer.
  3. After each one, check SDA is released (or still held, with --hold-sda).
  4. With --hold-scl, hold SCL low and try the same transfers.
  5. Scan again and compare with step 1.

Run from the repo root:
    PYTHONPATH=source python examples/i2c_stuck_sda_recovery.py
    PYTHONPATH=source python examples/i2c_stuck_sda_recovery.py --hold-sda 20 --hold-scl 21
    PYTHONPATH=source python examples/i2c_stuck_sda_recovery.py --sda 4 --scl 5   # board not in the table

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
from machine import u2if_const as const  # noqa: E402

# (VID, PID) -> (name, I2C0 SDA GPIO, I2C0 SCL GPIO); None = I2C0 is not enabled on that board
BOARDS = {
    (0xCAFE, 0x4005): ("Raspberry Pi Pico", 4, 5),
    (0x239A, 0x00F1): ("Adafruit Feather RP2040", 4, 5),
    (0x239A, 0x8130): ("Adafruit Feather RP2040 CAN", 4, 5),
    (0x239A, 0x812C): ("Adafruit Feather RP2040 ThinkInk", 4, 5),
    (0x239A, 0x812E): ("Adafruit Feather RP2040 RFM", 4, 5),
    (0x239A, 0x00FD): ("Adafruit ItsyBitsy RP2040", None, None),
    (0x239A, 0x0105): ("Adafruit KB2040", 12, 13),
    (0x239A, 0x0109): ("Adafruit QT2040 Trinkey", 16, 17),
    (0x239A, 0x00F7): ("Adafruit QT Py RP2040", 24, 25),
}

ADDRESS = 0x50  # any address works: with the bus stuck, nothing can answer
BUS_CLEAR_CLOCKS = 9  # the firmware's recovery gives up after this many
# Over 192 bytes, writes are streamed over the CDC port. Keep the stream inside the
# firmware's 2432-byte CDC buffer: after a failed stream the firmware stops reading
# the port, and a larger write leaves the host blocked on it (a separate issue).
STREAM_BYTES = 1000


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


def release(pin):
    """Stop driving a holder pin. It is never driven high, so it can't fight the bus."""
    pin.init(Pin.IN, Pin.PULL_UP)


def transfers(i2c):
    """(name, transfer) for each I2C path in the firmware."""
    return (
        ("one-byte write", lambda: i2c.writeto(ADDRESS, b"\x00")),
        ("one-byte read", lambda: i2c.readfrom(ADDRESS, 1)),
        (f"{STREAM_BYTES}-byte streamed write", lambda: i2c.writeto(ADDRESS, bytes(STREAM_BYTES))),
    )


def stuck_transfer(name, transfer, dev, timeout, failures, label):
    """Run a transfer with the bus stuck. It must fail quickly and leave the board answering."""
    finished, result, seconds = call_with_timeout(transfer, timeout)
    if not finished:
        hang(timeout)
    if isinstance(result, RuntimeError):
        print(f"    {name} failed after {seconds * 1000:.0f} ms, as it should: {result}")
    else:
        failures.append(f"{label}: the {name} succeeded with the bus stuck")
        print(f"    {name} returned {result!r} after {seconds * 1000:.0f} ms; it should have failed")

    finished, version, seconds = call_with_timeout(dev._get_firmware_version, timeout)
    if not finished:
        hang(timeout)
    print(f"    board still answers: firmware {'.'.join(map(str, version))} in {seconds * 1000:.0f} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sda", type=int, help="override the I2C0 SDA GPIO")
    parser.add_argument("--scl", type=int, help="override the I2C0 SCL GPIO")
    parser.add_argument("--hold-sda", type=int, metavar="GP", help="spare GPIO jumpered to SDA")
    parser.add_argument("--hold-scl", type=int, metavar="GP", help="spare GPIO jumpered to SCL")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds to wait for a reply (default 5)")
    args = parser.parse_args()

    dev = Device()
    name, sda_id, scl_id = BOARDS.get((dev.vid, dev.pid), (f"unknown {dev.vid:04x}:{dev.pid:04x}", 4, 5))
    sda_id = args.sda if args.sda is not None else sda_id
    scl_id = args.scl if args.scl is not None else scl_id
    if sda_id is None:
        print(f"SKIP  {name} has no I2C0 in the u2if firmware")
        sys.exit(0)
    print(f"Board: {name}   firmware {'.'.join(map(str, dev.get_firmware_version()))}   "
          f"I2C0 SDA: GP{sda_id}  SCL: GP{scl_id}")

    i2c = I2C(i2c_index=0, frequency=100_000, pullup=True)
    sda, scl = Pin(sda_id), Pin(scl_id)  # GPIO_GET_VALUE reads a pad without changing its function
    sda_holder = scl_holder = None
    if args.hold_sda is not None:
        sda_holder = Pin(args.hold_sda, Pin.IN, Pin.PULL_UP)
    if args.hold_scl is not None:
        scl_holder = Pin(args.hold_scl, Pin.IN, Pin.PULL_UP)
    time.sleep(0.01)

    failures = []
    for holder, line, label in ((sda_holder, sda, "SDA"), (scl_holder, scl, "SCL")):
        if holder is not None:
            got = (holder.value(), line.value())
            holder.init(Pin.OUT, value=Pin.LOW)
            held = line.value()
            release(holder)
            time.sleep(0.01)
            print(f"Jumper GP{holder.id} -> {label}: both read {got} released, {label} reads {held} when held")
            if got != (1, 1) or held != 0:
                print(f"FAIL  GP{holder.id} doesn't control {label}: check the jumper, and that nothing else drives either pin")
                sys.exit(1)

    before = i2c.scan()
    print(f"\nDevices before: {[hex(a) for a in before] or 'none'}")

    who = f"GP{sda_holder.id} (jumper)" if sda_holder else "SDA's own GPIO"
    for name, transfer in transfers(i2c):
        label = f"SDA held, {name}"
        print(f"\n--- {name} to {ADDRESS:#04x} with SDA held low by {who}")
        if sda_holder:
            sda_holder.init(Pin.OUT, value=Pin.LOW)
        else:
            Pin(sda_id, Pin.OUT, value=Pin.LOW)
        print(f"    SDA reads {sda.value()} while held low")

        edges = []
        if scl_holder:
            scl_holder.irq(lambda gpio, event: edges.append(event), Pin.IRQ_RISING | Pin.IRQ_FALLING)

        stuck_transfer(name, transfer, dev, args.timeout, failures, label)

        if scl_holder:
            Pin.process_irq()
            scl_holder.irq(None)
            rising = sum(1 for e in edges if e & const.EVENT_RISING)
            print(f"    SCL clocked {rising} times during the transfer and recovery")
            if sda_holder and rising < BUS_CLEAR_CLOCKS:
                failures.append(f"{label}: the bus clear sent {rising} clocks, expected at least {BUS_CLEAR_CLOCKS}")

        if sda_holder:
            print(f"    SDA reads {sda.value()} while the jumper still holds it (no recovery can free it)")
            release(sda_holder)
            time.sleep(0.01)
        released = sda.value()
        print(f"    SDA reads {released} once the hold is gone")
        if released != 1:
            failures.append(f"{label}: SDA still low after the hold was released")

    if scl_holder:
        for name, transfer in transfers(i2c):
            label = f"SCL held, {name}"
            print(f"\n--- {name} to {ADDRESS:#04x} with SCL held low by GP{scl_holder.id} (jumper)")
            scl_holder.init(Pin.OUT, value=Pin.LOW)
            print(f"    SCL reads {scl.value()} while held low")
            stuck_transfer(name, transfer, dev, args.timeout, failures, label)
            release(scl_holder)
            time.sleep(0.01)
            print(f"    SCL reads {scl.value()} once the hold is gone")
            if scl.value() != 1:
                failures.append(f"{label}: SCL still low after the hold was released")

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
    print("PASS  every stuck-bus transfer failed without hanging, and I2C0 works again")


if __name__ == "__main__":
    main()
