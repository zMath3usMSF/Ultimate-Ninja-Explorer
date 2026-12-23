"""Textures, sounds and texts.

The texture, sound bank and text formats are ported from NNL
(https://github.com/Raw-man/NNL), Copyright Raw-man, GPL-3.0.
"""
import struct
import wave

import numpy as np
from PIL import Image

from .formats import FormatError, u32s

# ---------------------------------------------------------------- textures

FORMATS = ['RGB565', 'RGBA5551', 'RGBA4444', 'RGBA8888', 'CLUT4', 'CLUT8']
_BPP = [16, 16, 16, 32, 4, 8]


def _expand(v, bits):
    return ((v.astype(np.uint32) * 255 + ((1 << bits) - 1) // 2) // ((1 << bits) - 1)).astype(np.uint8)


def decode_colors(raw, fmt):
    """Direct color data -> (n, 4) uint8."""
    if fmt == 3:
        return np.frombuffer(raw, np.uint8, len(raw) // 4 * 4).reshape(-1, 4)
    v = np.frombuffer(raw, '<u2', len(raw) // 2)
    out = np.empty((len(v), 4), np.uint8)
    if fmt == 0:
        out[:, 0], out[:, 1], out[:, 2] = (_expand(v & 31, 5), _expand(v >> 5 & 63, 6),
                                           _expand(v >> 11, 5))
        out[:, 3] = 255
    elif fmt == 1:
        for i in range(3):
            out[:, i] = _expand(v >> 5 * i & 31, 5)
        out[:, 3] = (v >> 15) * 255
    else:
        for i in range(4):
            out[:, i] = (v >> 4 * i & 15) * 17
    return out


class Texture:
    """One picture of a texture container; the pixels are decoded on demand."""
    __slots__ = ('data', 'format', 'swizzled', 'filters', 'clut_format', 'clut', 'levels')

    @property
    def size(self):
        return self.levels[0][:2]

    def info(self):
        s = '%d x %d, %s' % (*self.size, FORMATS[self.format])
        if self.format >= 4:
            s += ', palette %s' % FORMATS[self.clut_format]
        if len(self.levels) > 1:
            s += ', %d mipmaps' % (len(self.levels) - 1)
        return s + (', swizzled' if self.swizzled else '')

    def image(self, level=0):
        w, h, pitch, offset, size = self.levels[level]
        bpp = _BPP[self.format]
        pitch = pitch * bpp // 8
        rows = (h + 7) & ~7 if self.swizzled else h
        raw = np.frombuffer(self.data, np.uint8, min(pitch * rows, size, len(self.data) - offset), offset)
        if len(raw) < pitch * rows:
            raw = np.concatenate([raw, np.zeros(pitch * rows - len(raw), np.uint8)])
        if self.swizzled and pitch >= 16:  # 16 x 8 byte blocks
            raw = raw.reshape(rows // 8, pitch // 16, 8, 16).transpose(0, 2, 1, 3)
        raw = raw.reshape(rows, pitch)[:h]
        if self.format < 4:
            px = decode_colors(raw.tobytes(), self.format).reshape(h, -1, 4)[:, :w]
            return Image.fromarray(px.copy(), 'RGBA')
        if self.format == 4:
            idx = np.empty((h, pitch * 2), np.uint8)
            idx[:, 0::2], idx[:, 1::2] = raw & 15, raw >> 4
        else:
            idx = raw
        offset, size = self.clut
        pal = decode_colors(self.data[offset:offset + size], self.clut_format)
        return Image.fromarray(pal[np.minimum(idx[:, :w], len(pal) - 1)].copy(), 'RGBA')


def read_textures(b):
    """Texture container -> [Texture]."""
    if b[:4] != b'\x01\0\x88\x88':
        raise FormatError('not a texture container')
    textures, data, cluts = u32s(b, 4, 3)
    count, _, ncluts = struct.unpack_from('<3H', b, 0x10)
    clut_offsets = u32s(b, cluts, ncluts)
    out = []
    for i in range(count):
        t = Texture()
        t.data = b
        t.format, first, mips, swizzled, mn, mg, clut, blocks, t.clut_format = \
            struct.unpack_from('<HHBBBBHBB', b, textures + 12 * i)
        if t.format > 5 or t.clut_format > 3:
            raise FormatError('unknown pixel format %d/%d' % (t.format, t.clut_format))
        t.swizzled, t.filters = bool(swizzled), (mn, mg)
        t.clut = (clut_offsets[clut], blocks * 16 * _BPP[t.clut_format] // 8) if t.format >= 4 else None
        t.levels = []
        for k in range(first, first + 1 + mips):
            offset, w, h, pitch, _, size = struct.unpack_from('<I4HI', b, data + 20 * k)
            t.levels.append((w, h, pitch, offset, size))
        out.append(t)
    return out


# ---------------------------------------------------------------- audio

def read_bank(phd):
    """PPHD8 header -> [(offset, rate, size) or None] of every waveform in the PBD part."""
    if phd[:4] != b'PPHD':
        raise FormatError('not a PPHD sound bank')
    o = u32s(phd, 0x18, 1)[0] + 0x20
    out = []
    while o + 16 <= len(phd):
        offset, rate, size, _ = u32s(phd, o, 4)
        out.append(None if 0xFFFFFFFF in (offset, size) else (offset, rate, size))
        o += 16
    return out


def read_tones(phd, waves):
    """Waveform played by every sound of a bank, in the order of the list of names.

    Some banks keep the numbers they had in a bigger one, so the last waveform sets the origin."""
    o, = u32s(phd, 0x14, 1)
    count = u32s(phd, o + 0x14, 1)[0] + 1
    out = [u32s(phd, o + 0x20 + 0x60 * i, 1)[0] for i in range(count)]
    base = max(max(out) + 1 - waves, 0)
    return [i - base for i in out]


_ADPCM = [(0, 0), (60, 0), (115, -52), (98, -55), (122, -60)]


def decode_adpcm(b):
    """PlayStation ADPCM -> int16 mono samples."""
    out = []
    s1 = s2 = 0
    for p in range(0, len(b) - 15, 16):
        head, flag = b[p], b[p + 1]
        if flag == 7:
            break
        shift = head & 15
        f0, f1 = _ADPCM[min(head >> 4, 4)]
        for c in b[p + 2:p + 16]:
            for n in (c & 15, c >> 4):
                v = n << 12
                if v & 0x8000:
                    v -= 0x10000
                v = (v >> shift) + ((s1 * f0 + s2 * f1 + 32) >> 6)
                v = -32768 if v < -32768 else 32767 if v > 32767 else v
                out.append(v)
                s2, s1 = s1, v
    return np.array(out, np.int16)


def at3_info(b):
    """(seconds, rate, channels, bits per second) from the RIFF header."""
    p, rate, ch, bps, samples = 12, 44100, 2, 0, 0
    while p + 8 <= min(len(b), 0x400):
        size, = u32s(b, p + 4, 1)
        if b[p:p + 4] == b'fmt ':
            ch, rate, bps = struct.unpack_from('<HII', b, p + 10)
        elif b[p:p + 4] == b'fact':
            samples, = u32s(b, p + 8, 1)
        p += 8 + size + (size & 1)
    return samples / max(rate, 1), rate, ch, bps * 8


def write_wav(path, rate, samples, channels=1):
    with wave.open(path, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(samples, '<i2').tobytes())


# ---------------------------------------------------------------- text

SPECIAL = {
    0x1000: '{TRIANGLE}', 0x1001: '{CIRCLE}', 0x1002: '{X}', 0x1003: '{SQUARE}', 0x1004: '{UP}',
    0x1005: '{DOWN}', 0x1006: '{LEFT}', 0x1007: '{RIGHT}', 0x1008: '{L}', 0x1009: '', 0x100A: '{R}',
    0x100B: '', 0x100C: '{SELECT}', 0x100D: '', 0x100E: '{START}', 0x100F: '', 0x1010: '{JOYSTICK}',
    0x1011: '{UNDERSCORE}', 0x1012: '{HEART}', 0x1013: '{NOTE}', 0x1014: '{HEART1}', 0x1015: '{NOTE1}',
    0x1016: '{STAR}', 0x8000: '', 0x8001: '\n', 0x8005: '{SMALL}', 0x8006: '{NORMAL}', 0x8007: '{LARGE}',
    0x8008: '{WHITE}', 0x800A: '{BLACK}', 0x800B: '{RED}', 0x800C: '{BLUE}', 0x800D: '{ORANGE}',
    0x800E: '{GREEN}', 0x8022: '{CYAN}', 0x8023: '{MAGENTA}', 0x8031: '\t', 0x8032: '{EWHITE}',
    0x8033: '{EBLACK}', 0x8034: '{EBLUE}', 0x8035: '{EMAGENTA}', 0x8036: '{ERED}', 0x8037: ' ',
}


def read_text(b):
    """CDL text archive -> list of strings. The strings are indices into a list of characters."""
    count, = u32s(b, 0, 1)
    offsets = u32s(b, 4, count)
    cdl, = u32s(b, 4 + 4 * count, 1)
    if b[cdl:cdl + 4] != b'CDL!':
        raise FormatError('not a text archive')
    chars = bytes(b[cdl + 16:cdl + 16 + 2 * u32s(b, cdl + 4, 1)[0]]).decode('utf-16le', 'replace')
    out = []
    for o in offsets:
        s = []
        while True:
            c, = struct.unpack_from('<H', b, o)
            o += 2
            if c < 0x1000:
                s.append(chars[c] if c < len(chars) else '?')
            elif c == 0x8000:
                break
            else:
                s.append(SPECIAL.get(c, '{%04X}' % c))
        out.append(''.join(s))
    return out


def find_strings(b, minimum=4, limit=2000):
    out, start = [], None
    for i, c in enumerate(b):
        if 32 <= c < 127:
            if start is None:
                start = i
        else:
            if start is not None and i - start >= minimum:
                out.append((start, b[start:i].decode()))
                if len(out) >= limit:
                    return out
            start = None
    return out
