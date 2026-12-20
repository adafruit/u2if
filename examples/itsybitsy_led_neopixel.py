"""ItsyBitsy RP2040: use the red LED and the NeoPixel at the same time.

The red LED (GP11) first blinks once a second, then fades in and out, while
the NeoPixel steps through the colors.

The firmware blinks the red LED to show USB activity. Once a program sets the
pin up as an output or PWM, the firmware stops blinking it, and the LED is
the program's until the board is reset.

ItsyBitsy RP2040 pins:
  red LED           GP11
  NeoPixel data     GP17
  NeoPixel power    GP16, must be high for the NeoPixel to light
"""
import time
from machine import u2if, Pin, PWM, WS2812B

LED = u2if.GP11
NEOPIXEL = u2if.GP17
NEOPIXEL_POWER = u2if.GP16

BRIGHTNESS = 0.15  # the NeoPixel is very bright at full power
SECONDS_PER_CYCLE = 3  # time to go through all the colors once


def wheel(pos):
    """Color wheel: 0 to 255 goes red, green, blue and back to red."""
    pos %= 256
    if pos < 85:
        r, g, b = 255 - pos * 3, pos * 3, 0
    elif pos < 170:
        pos -= 85
        r, g, b = 0, 255 - pos * 3, pos * 3
    else:
        pos -= 170
        r, g, b = pos * 3, 0, 255 - pos * 3
    return (int(r * BRIGHTNESS), int(g * BRIGHTNESS), int(b * BRIGHTNESS))


def color_at(t):
    return wheel(int(t * 256 / SECONDS_PER_CYCLE))


neopixel_power = Pin(NEOPIXEL_POWER, Pin.OUT, value=Pin.HIGH)
pixel = WS2812B(NEOPIXEL)
start = time.monotonic()

# Blink the red LED once a second with a plain output
led = Pin(LED, Pin.OUT, value=Pin.LOW)
blink_start = time.monotonic()
while time.monotonic() - blink_start < 6:
    t = time.monotonic()
    led.value(1 if (t - blink_start) % 1.0 < 0.5 else 0)
    pixel.write([color_at(t - start)])

# Fade the red LED in and out with PWM, one breath every 2 seconds
led_pwm = PWM(Pin(LED))
led_pwm.freq(1000)
fade_start = time.monotonic()
while time.monotonic() - fade_start < 6:
    t = time.monotonic()
    phase = ((t - fade_start) % 2.0) / 2.0
    level = phase * 2 if phase < 0.5 else (1 - phase) * 2
    led_pwm.duty_u16(int(level * level * 65535))
    pixel.write([color_at(t - start)])

# Both off
led_pwm.duty_u16(0)
pixel.write([(0, 0, 0)])
neopixel_power.value(0)
