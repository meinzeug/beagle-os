#!/usr/bin/env python3
"""Measure a real X11 desktop stream with the accompanying fullscreen Chrome fixture."""
import argparse
import base64
import ctypes
import json
import subprocess
import time
from pathlib import Path


WIDTH, HEIGHT, STEP = 1648, 704, 8


class XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int), ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int), ("depth", ctypes.c_int), ("stride", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
    ]


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class Display:
    def __init__(self, y_offset):
        x11 = ctypes.CDLL("libX11.so.6")
        xtest = ctypes.CDLL("libXtst.so.6")
        ptr, integer, uint, ulong = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong
        self.display = bind(x11, "XOpenDisplay", ptr, ctypes.c_char_p)(None)
        if not self.display:
            raise RuntimeError("X11 display unavailable")
        self.root = bind(x11, "XDefaultRootWindow", ulong, ptr)(self.display)
        self.get_image = bind(x11, "XGetImage", ptr, ptr, ulong, integer, integer, uint, uint, ulong, integer)
        self.destroy = bind(x11, "XDestroyImage", integer, ptr)
        self.keycode = bind(x11, "XKeysymToKeycode", uint, ptr, ulong)
        self.key_event = bind(xtest, "XTestFakeKeyEvent", integer, ptr, uint, integer, ulong)
        self.sync = bind(x11, "XSync", integer, ptr, integer)
        self.y_offset = y_offset

    def send(self, key):
        code = self.keycode(self.display, ord(key))
        self.key_event(self.display, code, 1, 0)
        self.key_event(self.display, code, 0, 10)
        self.sync(self.display, 0)

    def switch_application(self):
        alt = self.keycode(self.display, 0xffe9)  # XK_Alt_L
        tab = self.keycode(self.display, 0xff09)  # XK_Tab
        # Hold the modifier across several input polls at either end of the stream.
        for keycode, pressed, pause in ((alt, 1, .10), (tab, 1, .08), (tab, 0, .10), (alt, 0, 0)):
            self.key_event(self.display, keycode, pressed, 0)
            self.sync(self.display, 0)
            time.sleep(pause)

    def capture(self):
        image = self.get_image(self.display, self.root, 120, 216 + self.y_offset, WIDTH, HEIGHT, 0xffffffff, 2)
        if not image:
            raise RuntimeError("X11 image unavailable")
        try:
            frame = XImage.from_address(image)
            if frame.bits_per_pixel != 32 or frame.byte_order != 0:
                raise RuntimeError("requires little-endian 32-bit X11 pixels")
            return b"".join(
                ctypes.string_at(frame.data + row * frame.stride, WIDTH * 4)[1::STEP * 4]
                for row in range(0, HEIGHT, STEP)
            )
        finally:
            self.destroy(image)


def blocks(data):
    width = WIDTH // STEP
    height = HEIGHT // STEP
    if len(data) != width * height:
        raise ValueError("unexpected reference or output dimensions")
    return [
        b"".join(data[row * width + x:row * width + x + 8] for row in range(y, y + 8))
        for y in range(0, height - 7, 8) for x in range(0, width - 7, 8)
    ]


def similarity(left, right):
    """Mean block SSIM on a fixed grid of green-channel samples, peak value 255."""
    scores = []
    for a, b in zip(left, right):
        mx, my = sum(a) / 64, sum(b) / 64
        vx = sum(n * n for n in a) / 64 - mx * mx
        vy = sum(n * n for n in b) / 64 - my * my
        covariance = sum(n * m for n, m in zip(a, b)) / 64 - mx * my
        scores.append((2 * mx * my + 6.5025) * (2 * covariance + 58.5225)
                      / ((mx * mx + my * my + 6.5025) * (vx + vy + 58.5225)))
    return sum(scores) / len(scores)


def active_property(name):
    active = subprocess.check_output(["xprop", "-root", "_NET_ACTIVE_WINDOW"], text=True).split()[-1]
    return subprocess.check_output(["xprop", "-id", active, name], text=True)


def reference(display, titles=None):
    if not titles and "Beagle · Fensterwechsel" not in active_property("_NET_WM_NAME"):
        raise ValueError("open the fullscreen window-switch fixture first")
    result = []
    if titles:
        expected = [titles[0], titles[1], titles[0]]
    else:
        expected = [f"Beagle · Fensterwechsel · {scene}" for scene in ("Tabelle", "Bild", "Tabelle")]
    for index, title in enumerate(expected):
        if not titles:
            display.send(("1", "2", "1")[index])
        elif index:
            display.switch_application()
        time.sleep(0.6)
        if title not in active_property("_NET_WM_NAME"):
            raise ValueError(f"expected foreground window containing {title!r}, check focus and switching order")
        result.append(display.capture())
    if similarity(blocks(result[0]), blocks(result[2])) < 0.998 or similarity(blocks(result[0]), blocks(result[1])) > 0.7:
        raise ValueError("fixture did not switch between two stable, distinct views")
    return [base64.b64encode(frame).decode("ascii") for frame in result[:2]]


def measure(display, references, count, duration_ms, titles=None):
    results = []
    for index in range(count):
        if "BeagleStream" not in active_property("WM_CLASS"):
            raise ValueError("bring the native stream to the foreground")
        previous, target = references[index % 2], references[(index + 1) % 2]
        settle_start = time.monotonic()
        while True:
            baseline = similarity(blocks(display.capture()), previous)
            if baseline >= 0.90:
                break
            if time.monotonic() - settle_start > 3:
                raise ValueError(f"switch {index + 1}: previous view scored {baseline:.3f}, check focus and stream")
            time.sleep(.08)
        settle_ms = round((time.monotonic() - settle_start) * 1000)
        frames = []
        start = time.monotonic()
        if titles:
            display.switch_application()
        else:
            display.send("b")
        for frame_nr in range(1 + duration_ms // 40):
            time.sleep(max(0, start + frame_nr * .04 - time.monotonic()))
            image = display.capture()
            frames.append((round((time.monotonic() - start) * 1000, 1), image))
        scores = [(t, similarity(blocks(frame), target)) for t, frame in frames]
        stable = next((t for n, (t, _) in enumerate(scores) if all(s >= .95 for _, s in scores[n:])), None)
        label = (titles or ("table", "image"))[(index + 1) % 2]
        results.append({"window": label, "first_stable_95_ms": stable,
                        "baseline_ssim": round(baseline, 5), "baseline_wait_ms": settle_ms,
                        "final_ssim": round(scores[-1][1], 5), "series": [(t, round(s, 4)) for t, s in scores]})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("reference", "measure"))
    parser.add_argument("references", type=Path)
    parser.add_argument("--y-offset", type=int, default=0, help="top letterbox height in physical pixels")
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--applications", nargs=2, metavar=("FIRST_TITLE", "SECOND_TITLE"),
                        help="alternate two real application windows with Alt+Tab, starting in the first")
    parser.add_argument("--duration-ms", type=int, default=1240, help="sample each transition for 200 to 10000 milliseconds")
    parser.add_argument("--require-stable", action="store_true", help="fail if any view misses 0.95 within the sampled window")
    args = parser.parse_args()
    if args.applications:
        first, second = args.applications
        if not first.strip() or not second.strip() or first in second or second in first:
            parser.error("supply two distinct window title fragments")
    display = Display(args.y_offset)
    if args.mode == "reference":
        args.references.write_text(json.dumps(reference(display, args.applications)) + "\n")
    else:
        references = [blocks(base64.b64decode(v, validate=True)) for v in json.loads(args.references.read_text())]
        if len(references) != 2 or not 1 <= args.count <= 100:
            parser.error("two references and 1 to 100 switches required")
        if not 200 <= args.duration_ms <= 10000:
            parser.error("duration must be 200 to 10000 milliseconds")
        results = measure(display, references, args.count, args.duration_ms, args.applications)
        print(json.dumps(results))
        if args.require_stable and any(row["first_stable_95_ms"] is None for row in results):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
