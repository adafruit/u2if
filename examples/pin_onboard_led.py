"""Blink the board's onboard LED, then fade it in and out.

The firmware blinks this LED to show USB activity. Once a program sets the
pin up as an output or PWM, the firmware stops blinking it, and the LED is
the program's until the board is reset.

Onboard LED pins:
  Pico, Pico 2                          GP25
  Feather RP2040, CAN, EPD and RFM      GP13
  ItsyBitsy RP2040                      GP11
The other boards have a NeoPixel instead, see ws2812b_led.py.
"""
import time
from machine import u2if, Pin, PWM

LED = u2if.GP25  # Pico and Pico 2

# On and off with a plain output
led = Pin(LED, Pin.OUT, value=Pin.LOW)
for _ in range(5):
    led.on()
    time.sleep(0.5)
    led.off()
    time.sleep(0.5)

# Fade in and out with PWM
led_pwm = PWM(Pin(LED))
led_pwm.freq(1000)
for _ in range(3):
    for duty in range(0, 65536, 1024):
        led_pwm.duty_u16(duty)
        time.sleep(0.01)
    for duty in range(65535, -1, -1024):
        led_pwm.duty_u16(duty)
        time.sleep(0.01)
led_pwm.duty_u16(0)
