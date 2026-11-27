#!/usr/bin/env python3
"""yGPT party mode: animated Halloween light show on the motherboard RGB.

Starts its own OpenRGB server, loops through effects, and switches to
flashing red if the health monitor reports a problem.
Run via:  systemctl --user start ygpt-party   (stop: systemctl --user stop ygpt-party)
"""
import os, random, signal, socket, subprocess, sys, time
sys.path.insert(0, os.path.expanduser('~/.local/lib/ygpt-pylib'))
from openrgb import OpenRGBClient
from openrgb.utils import RGBColor

STATE_DIR = os.path.expanduser('~/.local/state/health-monitor')
EFFECT_SECONDS = 20

server = subprocess.Popen(['openrgb', '--server', '--noautoconnect'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

for _ in range(60):  # wait for the server port
    try:
        socket.create_connection(('127.0.0.1', 6742), 1).close(); break
    except OSError:
        time.sleep(0.5)

client = OpenRGBClient(name='ygpt-party')
dev = client.devices[0]
dev.set_mode('direct')
N = len(dev.leds)

def show(colors):
    dev.set_colors(colors, fast=True)

def scale(c, f):
    return RGBColor(int(c.red * f), int(c.green * f), int(c.blue * f))

ORANGE, PURPLE, GREEN = RGBColor(255, 90, 0), RGBColor(140, 0, 255), RGBColor(60, 255, 0)
BLACK, WHITE, RED = RGBColor(0, 0, 0), RGBColor(255, 255, 255), RGBColor(255, 0, 0)

def problem():
    try: return bool(os.listdir(STATE_DIR))
    except OSError: return False

def pumpkin(t):      # candle flicker in orange
    show([scale(ORANGE, random.uniform(0.25, 1.0)) for _ in range(N)]); time.sleep(random.uniform(0.05, 0.15))

def chase(t):        # purple/orange chase
    step = int(t * 8)
    show([ORANGE if (i + step) % 4 < 2 else PURPLE for i in range(N)]); time.sleep(0.12)

def lightning(t):    # dim purple storm with random double flashes
    if random.random() < 0.06:
        for _ in range(2):
            show([WHITE] * N); time.sleep(0.05); show([BLACK] * N); time.sleep(0.07)
    show([scale(PURPLE, 0.15 + 0.1 * random.random())] * N); time.sleep(0.1)

def slime(t):        # toxic green pulse
    import math
    show([scale(GREEN, 0.2 + 0.8 * (0.5 + 0.5 * math.sin(t * 4 + i))) for i in range(N)]); time.sleep(0.05)

def rainbow(t):      # fast rainbow sweep
    import colorsys
    show([RGBColor(*(int(x * 255) for x in colorsys.hsv_to_rgb((t * 0.5 + i / N) % 1, 1, 1))) for i in range(N)]); time.sleep(0.04)

def alarm(t):        # health problem: flashing red
    show([RED if int(t * 3) % 2 else BLACK] * N); time.sleep(0.1)

EFFECTS = [pumpkin, chase, lightning, slime, rainbow]

try:
    start, last_check, bad = time.time(), 0, False
    while True:
        t = time.time() - start
        if t - last_check > 5:
            bad, last_check = problem(), t
        (alarm if bad else EFFECTS[int(t // EFFECT_SECONDS) % len(EFFECTS)])(t)
finally:
    server.terminate()
