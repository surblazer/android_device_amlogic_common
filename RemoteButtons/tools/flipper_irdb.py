#
# SPDX-FileCopyrightText: The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

"""Codes from Flipper-IRDB (https://github.com/Lucaslhm/Flipper-IRDB, CC0-1.0) for buttons the
Xiaomi database lacks, used by xiaomi_ir_to_pronto.py.

A Xiaomi code set takes a button from the Flipper remotes of one of its brands that send the same
power or volume up code, and none different. When no remote matches, it takes the button most
remotes of its brand have with the same protocol and device address as its power code. Codes are
compared as the timings of their first frame.
"""

import collections
import os
import re

DIRS = ("TVs", "SoundBars", "Audio_and_Video_Receivers", "Projectors", "Monitors")

# Button names in Flipper files, preferred first
NAMES = {
    "input": ("input", "source", "inputs", "tv_input", "input_source", "src", "av", "tv/av",
              "av/tv", "ext"),
    "power": ("power",),
    "vol_up": ("vol_up", "vol+", "volume_up"),
}

# Microseconds
SPLIT = 10000  # a space this long ends a frame
RAW_GAP = 40000  # after a raw recording

CARRIER = {"RC5": 36000, "RC5X": 36000, "RC6": 36000, "SIRC": 40000, "SIRC15": 40000,
           "SIRC20": 40000, "Kaseikyo": 37000, "Pioneer": 40000}
PERIOD = {"NEC": 108000, "NECext": 108000, "NEC42": 108000, "Samsung32": 108000,
          "Kaseikyo": 130000, "SIRC": 45000, "SIRC15": 45000, "SIRC20": 45000, "RC5": 113778,
          "RC5X": 113778, "RC6": 107000}
GAP = {"Pioneer": 26000, "RCA": 8000}  # gap after the frame, for protocols without a period
NEC_REPEAT = [9000, 2250, 560]
TOGGLED = ("RC5", "RC5X", "RC6")


def norm(name):
    """Brand names as compared between the databases."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def first_frame(us):
    """Durations up to the first long space, ending with a mark."""
    out = []
    for i, v in enumerate(us):
        v = abs(v)
        if i % 2 and v >= SPLIT:
            break
        out.append(v)
    return out if len(out) % 2 else out[:-1]


def same(a, b):
    return len(a) == len(b) and len(a) > 4 and all(
        abs(x - y) <= max(160, 0.22 * max(x, y)) for x, y in zip(a, b))


# ---------------------------------------------------------------- encoders, as Flipper's firmware

def bits(value, n):
    """LSB first."""
    return [(value >> i) & 1 for i in range(n)]


def pulse_distance(lead, data, zero, one):
    out = list(lead)
    for b in data:
        out += one if b else zero
    return out + [zero[0]]


def merge(signed):
    """Signed durations (+ mark, - space) -> durations from the first to the last mark."""
    out = []
    for v in signed:
        if out and (out[-1] > 0) == (v > 0):
            out[-1] += v
        else:
            out.append(v)
    while out and out[0] < 0:
        out.pop(0)
    while out and out[-1] < 0:
        out.pop()
    return [abs(v) for v in out]


def biphase(data, unit, one_is_mark_first):
    out = []
    for b, width in data:
        mark_first = bool(b) == one_is_mark_first
        d = unit * width
        out += [d, -d] if mark_first else [-d, d]
    return out


def encode(proto, address, command, toggle=0):
    """First frame of a parsed code, or None for unknown protocols."""
    a, c = address, command
    if proto == "NEC":
        d = (a & 0xFF) | (~a & 0xFF) << 8 | (c & 0xFF) << 16 | (~c & 0xFF) << 24
        return pulse_distance([9000, 4500], bits(d, 32), [560, 560], [560, 1690])
    if proto == "NECext":
        d = (a & 0xFFFF) | (c & 0xFFFF) << 16
        return pulse_distance([9000, 4500], bits(d, 32), [560, 560], [560, 1690])
    if proto == "NEC42":
        d = (a & 0x1FFF) | (~a & 0x1FFF) << 13 | (c & 0xFF) << 26 | (~c & 0xFF) << 34
        return pulse_distance([9000, 4500], bits(d, 42), [560, 560], [560, 1690])
    if proto == "Samsung32":
        d = (a & 0xFF) | (a & 0xFF) << 8 | (c & 0xFF) << 16 | (~c & 0xFF) << 24
        return pulse_distance([4500, 4500], bits(d, 32), [560, 560], [560, 1690])
    if proto == "Pioneer":
        d = (a & 0xFF) | (~a & 0xFF) << 8 | (c & 0xFF) << 16 | (~c & 0xFF) << 24
        return pulse_distance([8500, 4225], bits(d, 33), [500, 500], [500, 1500])
    if proto == "RCA":
        d = (a & 0xF) | (c & 0xFF) << 4 | (~a & 0xF) << 12 | (~c & 0xFF) << 16
        return pulse_distance([4000, 4000], bits(d, 24), [500, 1000], [500, 2000])
    if proto == "Kaseikyo":
        vendor = (a >> 8) & 0xFFFF
        b = [vendor & 0xFF, vendor >> 8]
        parity = b[0] ^ b[1]
        b.append(((parity & 0xF) ^ (parity >> 4)) | ((a >> 4) & 0xF) << 4)
        b.append((a & 0xF) | (c & 0xF) << 4)
        b.append(((a >> 24) & 3) << 6 | (c >> 4) & 0x3F)
        b.append(b[2] ^ b[3] ^ b[4])
        u = 432
        return pulse_distance([8 * u, 4 * u], bits(int.from_bytes(bytes(b), "little"), 48),
                              [u, u], [u, 3 * u])
    if proto in ("SIRC", "SIRC15", "SIRC20"):
        n = {"SIRC": 5, "SIRC15": 8, "SIRC20": 13}[proto]
        out = [2400]
        for b in bits((c & 0x7F) | (a & ((1 << n) - 1)) << 7, 7 + n):
            out += [600, 1200 if b else 600]
        return out
    if proto in ("RC5", "RC5X"):
        field = 1 if proto == "RC5" else int(not c & 0x40)
        data = [1, field, toggle] + [(a >> i) & 1 for i in range(4, -1, -1)] + \
               [(c >> i) & 1 for i in range(5, -1, -1)]
        return merge(biphase([(b, 1) for b in data], 889, one_is_mark_first=False))
    if proto == "RC6":
        data = [(1, 1), (0, 1), (0, 1), (0, 1), (toggle, 2)] + \
               [((a >> i) & 1, 1) for i in range(7, -1, -1)] + \
               [((c >> i) & 1, 1) for i in range(7, -1, -1)]
        return merge([2666, -889] + biphase(data, 444, one_is_mark_first=True))
    return None


# ---------------------------------------------------------------- files

class Button:
    def __init__(self, fields):
        self.fields = fields
        self.raw = fields["type"] == "raw"
        if self.raw:
            self.us = [int(v) for v in fields["data"].split()]
            self.hz = int(float(fields.get("frequency", 38000)))
            self.frames = [first_frame(self.us)]
        else:
            self.protocol = fields["protocol"]
            self.address = int.from_bytes(bytes.fromhex(fields["address"].replace(" ", "")),
                                          "little")
            self.command = int.from_bytes(bytes.fromhex(fields["command"].replace(" ", "")),
                                          "little")
            self.hz = CARRIER.get(self.protocol, 38000)
            toggles = (0, 1) if self.protocol in TOGGLED else (0,)
            self.frames = [encode(self.protocol, self.address, self.command, t) for t in toggles]
            if None in self.frames:
                raise ValueError(f"unknown protocol {self.protocol}")

    def matches(self, frames):
        return any(same(a, b) for a in self.frames for b in frames)

    def timings(self):
        """(carrier Hz, once, repeat) in microseconds; repeat is a list of alternates."""
        if self.raw:
            us = list(self.us)
            if len(us) % 2:
                us.append(RAW_GAP)
            return self.hz, us, []
        frames = []
        for frame in self.frames:
            period = PERIOD.get(self.protocol)
            gap = period - sum(frame) if period else GAP.get(self.protocol, SPLIT)
            frames.append(frame + [max(gap, SPLIT)])
        if self.protocol in TOGGLED:
            return self.hz, [], frames
        if self.protocol.startswith("NEC"):
            repeat = NEC_REPEAT + [PERIOD["NEC"] - sum(NEC_REPEAT)]
            return self.hz, frames[0], [repeat]
        if self.protocol.startswith("SIRC"):
            # Sony TVs want the frame at least three times
            return self.hz, frames[0] * 3, [frames[0]]
        return self.hz, frames[0], [frames[0]]


def read(path):
    buttons, fields = [], {}
    for line in open(path, errors="replace"):
        line = line.strip()
        if not line or line.startswith("#"):
            buttons.append(fields)
            fields = {}
        elif ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip().lower()] = value.strip()
    buttons.append(fields)
    out = {}
    for f in buttons:
        if "name" not in f or "type" not in f:
            continue
        name = f["name"].strip().lower()
        if name in out:
            continue
        try:
            out[name] = Button(f)
        except (KeyError, ValueError):
            pass
    return out


def get(remote, key):
    for name in NAMES[key]:
        if name in remote:
            return remote[name]
    return None


class Database:
    def __init__(self, root):
        self.remotes = collections.defaultdict(list)
        for d in DIRS:
            top = os.path.join(root, d)
            if not os.path.isdir(top):
                continue
            for dirpath, dirnames, files in sorted(os.walk(top)):
                dirnames.sort()
                brand = norm(os.path.relpath(dirpath, top).split(os.sep)[0])
                for f in sorted(files):
                    if f.endswith(".ir"):
                        self.remotes[brand].append(read(os.path.join(dirpath, f)))

    def find(self, brands, key, frames):
        """The [key] button for a code set of [brands]; [frames] has its power and vol_up first
        frames (lists of alternates, or None)."""
        votes = collections.Counter()
        for brand in sorted(brands):
            for remote in self.remotes.get(brand, []):
                button = get(remote, key)
                if button is None:
                    continue
                agree = 0
                for k in ("power", "vol_up"):
                    theirs = get(remote, k)
                    if frames.get(k) is None or theirs is None:
                        continue
                    if not theirs.matches(frames[k]):
                        break
                    agree += 1
                else:
                    if agree:
                        votes[button] += 1
        if not votes and frames.get("power"):
            votes = self.by_address(brands, key, frames["power"])
        if not votes:
            return None
        # Most remotes first, then the most common code among them
        best = collections.Counter()
        for button, n in votes.items():
            best[timings_key(button)] += n
        top = max(best.items(), key=lambda kv: (kv[1], kv[0]))[0]
        return next(b for b in votes if timings_key(b) == top)

    def by_address(self, brands, key, power):
        """Buttons of the remotes of [brands] whose protocol and address [power] uses."""
        families = collections.defaultdict(collections.Counter)
        for brand in sorted(brands):
            for remote in self.remotes.get(brand, []):
                button = get(remote, key)
                if button is not None and not button.raw:
                    families[(button.protocol, button.address)][button] += 1
        for (protocol, address), buttons in sorted(families.items()):
            if protocol == "NECext":
                commands = [c | (~c & 0xFF) << 8 for c in range(256)]
            else:
                commands = range(1024 if protocol == "Kaseikyo" else 256)
            toggles = (0, 1) if protocol in TOGGLED else (0,)
            for command in commands:
                for toggle in toggles:
                    frame = encode(protocol, address, command, toggle)
                    if any(same(frame, p) for p in power):
                        return buttons
        return collections.Counter()


def timings_key(button):
    return repr(button.timings())
