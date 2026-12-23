"""WAV to the sounds of the games: AHX (voices), ADX (music and voices of the cutscenes) and ATRAC3+ (the ones of the PSP)."""
import ctypes
import math
import os
import struct
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import codecs

# Levels of each band in the voices of the games. Nearly every frame has these, so none is larger than theirs.
_ALLOCATION = [6] * 4 + [4] * 2 + [3] * 6 + [1] * 18
_BITS = [4] * 4 + [3] * 7 + [2] * 19
_DELAY = 481  # samples that the filters of a player add


def read_wav(b):
    """(rate, samples as float (n, channels), loop or None). loop: first and last + 1 sample, from the 'smpl' chunk."""
    if b[:4] != b'RIFF' or b[8:12] != b'WAVE':
        raise ValueError('this is not a WAV file')
    p, fmt, data, loop = 12, None, None, None
    while p + 8 <= len(b):
        name, size = b[p:p + 4], struct.unpack_from('<I', b, p + 4)[0]
        body = b[p + 8:p + 8 + size]
        if name == b'fmt ' and len(body) >= 16:
            kind, channels, rate, _, _, bits = struct.unpack_from('<HHIIHH', body)
            fmt = struct.unpack_from('<H', body, 24)[0] if kind == 0xFFFE and len(body) >= 26 else kind, channels, rate, bits
        elif name == b'data':
            data = body
        elif name == b'smpl' and len(body) >= 60 and struct.unpack_from('<I', body, 28)[0]:
            first, last = struct.unpack_from('<II', body, 44)
            loop = first, last + 1
        p += 8 + size + (size & 1)
    if fmt is None or data is None:
        raise ValueError('this WAV has no sound')
    kind, channels, rate, bits = fmt
    if not channels or not rate or (kind, bits) not in ((1, 8), (1, 16), (1, 24), (1, 32), (3, 32), (3, 64)):
        raise ValueError('this kind of WAV is not supported (format %d, %d bits)' % (kind, bits))
    data = data[:len(data) // (channels * bits // 8) * (channels * bits // 8)]
    if kind == 3:
        s = np.frombuffer(data, '<f%d' % (bits // 8)).astype(float) * 32768
    elif bits == 24:
        a = np.frombuffer(data, np.uint8).reshape(-1, 3).astype(np.int32)
        s = ((a[:, 0] << 8 | a[:, 1] << 16 | a[:, 2] << 24) >> 16) + a[:, 0] / 256
    elif bits == 8:
        s = (np.frombuffer(data, np.uint8).astype(float) - 128) * 256
    else:
        s = np.frombuffer(data, '<i%d' % (bits // 8)).astype(float) / (1 if bits == 16 else 65536)
    s = np.nan_to_num(s).reshape(-1, channels)
    if not len(s):
        raise ValueError('this WAV has no sound')
    if loop and not 0 <= loop[0] < loop[1] <= len(s):
        loop = None
    return rate, s, loop


def fit(rate, s, loop, new_rate, channels):
    """The sound with the rate and the channels that the game expects. Returns (samples, loop)."""
    if s.shape[1] != channels:
        s = s.mean(1, keepdims=True).repeat(channels, 1)
    if rate != new_rate:
        k = math.gcd(rate, new_rate)
        up, down = new_rate // k, rate // k
        pad = -(-1024 // down) * down  # also a whole number, or the sound would move a part of a sample
        n = -(-(len(s) + 2 * pad) // down) * down  # a whole number of samples in both rates
        spectrum = np.fft.rfft(np.pad(s, ((pad, n - len(s) - pad), (0, 0))), axis=0)
        m = n // down * up
        out = np.zeros((m // 2 + 1, channels), complex)
        keep = min(len(out), len(spectrum)) - 1
        out[:keep] = spectrum[:keep]
        first, size = pad // down * up, max(1, round(len(s) * up / down))
        s = np.fft.irfft(out, m, axis=0)[first:first + size] * up / down
        loop = loop and tuple(min(round(x * up / down), len(s)) for x in loop)
    return np.clip(s, -32768, 32767), loop


# ---------------------------------------------------------------- AHX

def ahx_encode(s, rate, kind=0x11):
    """s: samples (n,) between -32768 and 32767"""
    count = len(s)
    frames = (count + 1151) // 1152
    # bands: the inverse of what the player does
    x = np.zeros(frames * 1152 + 480)  # the slot t ends at the sample 32 t + 31 + the delay
    part = s[_DELAY - 480:] / 32768
    x[:len(part)] = part[:len(x)]
    slots = np.lib.stride_tricks.sliding_window_view(x, 512)[::32]
    z = slots[:, ::-1] * codecs._window() / 32
    y = z.reshape(-1, 8, 64).sum(1)
    turn = np.cos((2 * np.arange(30)[:, None] + 1) * (np.arange(64) - 16) * np.pi / 64)
    bands = (y @ turn.T).reshape(frames, 3, 12, 30)
    top = np.abs(bands).max(2)  # (frames, 3, bands)
    scale = np.clip(np.floor(3 * (1 - np.log2(np.maximum(top, 1e-9)))), 0, 62).astype(int)
    heard = top.max(1) > 2 ** -15
    out = [struct.pack('>HHBBBBIIHBB', 0x8000, 0x20, kind, 0, 0, 1, rate, count, 0, 6, 0) + bytes(10) + b'(c)CRI']
    levels = np.array([codecs._LEVELS[k][_ALLOCATION[k]] for k in range(30)])
    for f in range(frames):
        v = n = 0

        def put(x, width):
            nonlocal v, n
            v, n = v << width | int(x), n + width
        used = [k for k in range(30) if heard[f, k]]
        for k in range(30):
            put(_ALLOCATION[k] if heard[f, k] else 0, _BITS[k])
        plan = []
        for k in used:
            a, b, c = scale[f, :, k]
            if abs(a - b) < 2 and abs(b - c) < 2 and abs(a - c) < 2:  # nearly equal: only the loudest is written
                a = b = c = min(a, b, c)
                plan.append((2, (a,)))
            elif abs(a - b) < 2:
                a = b = min(a, b)
                plan.append((1, (a, c)))
            elif abs(b - c) < 2:
                b = c = min(b, c)
                plan.append((3, (a, b)))
            else:
                plan.append((0, (a, b, c)))
            scale[f, :, k] = a, b, c
        for share, _ in plan:
            put(share, 2)
        for _, values in plan:
            for a in values:
                put(a, 6)
        size = 2.0 ** (1 - scale[f] / 3)  # (3, 30)
        q = np.floor((bands[f] / size[:, None] + 1) * levels / 2)
        q = np.clip(q, 0, levels - 1).astype(int).reshape(12, 3, 30)
        for g in range(12):
            for k in used:
                l, (a, b, c) = int(levels[k]), q[g, :, k]
                if l < 15:
                    put(a + b * l + c * l * l, {3: 5, 5: 7, 9: 10}[l])
                else:
                    w = l.bit_length()
                    put((int(a) << w | int(b)) << w | int(c), 3 * w)
        fill = -n % 8
        out.append(b'\xff\xf5\xe0\xc0' + (v << fill).to_bytes((n + fill) // 8, 'big'))
    out.append(b'\0\x80\1\0\x0cAHXE(c)CRI\0\0')
    return b''.join(out)


# ---------------------------------------------------------------- ADX

def adx_encode(s, rate, loop=None, cut=500):
    """s: samples (n, channels). loop: (first, last + 1) of the part that repeats, None to play once."""
    s = np.asarray(s, float)
    channels = s.shape[1]
    start, notes = 40, b''
    if loop:  # both ends have to be at the start of a block
        fill = -loop[0] % 32
        end = (loop[1] + fill) // 32 * 32
        s = np.pad(s, ((fill, 0), (0, 0)))[:end]
        first = loop[0] + fill
        if end - first < 32:
            raise ValueError('the part that repeats is too short')
        at = first // 32 * 18 * channels
        start = -at % 2048 or 2048  # the game reads from the disc again there
        while start < 64:
            start += 2048
        notes = struct.pack('>HHIIIII', fill, 1, 1, first, start + at, end, start + end // 32 * 18 * channels)
    count = len(s)
    c1, c2 = codecs.adx_coefficients(cut, rate)
    pcm = np.ascontiguousarray(np.round(np.pad(s, ((0, -count % 32), (0, 0)))), np.int16)
    head = struct.pack('>HHBBBBIIHBB', 0x8000, start - 4, 3, 18, 4, channels, rate, count, cut, 4, 0) + bytes(12) + notes
    head = head.ljust(start - 6, b'\0') + b'(c)CRI'
    if codecs._dll:
        out = ctypes.create_string_buffer(len(pcm) // 32 * 18 * channels)
        codecs._dll.adx_encode(pcm.ctypes.data_as(ctypes.c_void_p), len(pcm), channels, out, c1, c2)
        body = out.raw
    else:
        body = _adx_blocks(pcm, channels, c1, c2)
    end = 14
    if loop:  # these files fill whole sectors of the disc
        end += -(len(head) + len(body) + 18) % 2048
    return head + body + struct.pack('>HH', 0x8001, end) + bytes(end)


def _adx_blocks(pcm, channels, c1, c2):
    out = bytearray(len(pcm) // 32 * 18 * channels)
    for ch in range(channels):
        line = pcm[:, ch].tolist()
        s1 = s2 = 0
        for i in range(0, len(line), 32):
            x = line[i:i + 32]
            a, b, low, high = s1, s2, 0, 0
            for v in x:
                d = v - (c1 * a + c2 * b >> 12)
                low, high, b, a = min(low, d), max(high, d), a, v
            scale = min(max((high + 6) // 7, (7 - low) // 8, 1), 0x1000)
            p = (i // 32 * channels + ch) * 18
            out[p], out[p + 1] = scale - 1 >> 8, scale - 1 & 255
            for j, v in enumerate(x):
                guess = c1 * s1 + c2 * s2 >> 12
                q = min(max((2 * (v - guess) + scale) // (2 * scale), -8), 7)
                s2, s1 = s1, min(max(q * scale + guess, -32768), 32767)
                out[p + 2 + j // 2] |= (q & 15) << (0 if j & 1 else 4)
    return bytes(out)


# ---------------------------------------------------------------- replacing

# ---------------------------------------------------------------- ATRAC3+

_AT3_DELAY = 368  # samples of the filters, after the ones that the file says
_at3 = None


def at3p_units(frames, block):
    """How many of the 32 parts of the spectrum a sound uses: it is in each frame."""
    return Counter((frames[i] & 31) + 1 for i in range(0, min(len(frames) // block, 200) * block, block)).most_common(1)[0][0]


def at3p_encode(s, block, units, lead=2048 + _AT3_DELAY):
    """Frames of `block` bytes. s: samples (n, 1 or 2) of 16 bit. lead: samples that the decoder gives before the first one."""
    global _at3
    if _at3 is None:
        try:
            _at3 = ctypes.CDLL(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'atrac3p.dll'))
        except OSError as e:
            raise ValueError('une/atrac3p.dll is missing: %s' % e)
        _at3.at3p_encode.restype = ctypes.c_int64
        if _at3.at3p_init():
            raise ValueError('une/atrac3p.dll is damaged')
    s = np.ascontiguousarray(np.rint(np.clip(s, -32768, 32767)), '<i2')
    count = -(-(len(s) + lead) // 2048)
    out = np.zeros((count, block), np.uint8)

    def part(first):  # every frame can be made alone
        n = min(64, count - first)
        return _at3.at3p_encode(ctypes.c_void_p(s.ctypes.data), ctypes.c_int64(len(s)), s.shape[1], block, lead, units,
                                ctypes.c_int64(first), ctypes.c_int64(n), ctypes.c_void_p(out[first:].ctypes.data))
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        if any(pool.map(part, range(0, count, 64))):
            raise ValueError('this sound does not fit in %d bytes for each frame' % block)
    return out.tobytes()


class At3:
    """An .at3 file. chunks: [name, content]. offset: samples before the sound, without the delay of the filters."""
    def __init__(self, b):
        self.chunks, p = [], 12
        if b[:4] != b'RIFF':
            raise ValueError('this is not an AT3 sound')
        while p + 8 <= len(b):
            size, = struct.unpack_from('<I', b, p + 4)
            self.chunks.append([b[p:p + 4], bytes(b[p + 8:p + 8 + size])])
            p += 8 + size + (size & 1)
        d = dict(self.chunks)
        fmt, self.frames, fact = d.get(b'fmt ', b''), d.get(b'data', b''), d.get(b'fact', b'')
        if len(fmt) < 40 or fmt[:2] != b'\xfe\xff' or fmt[24:28] != b'\xbf\xaa\x23\xe9':
            raise ValueError('this AT3 is not ATRAC3+')
        self.channels, self.rate, _, self.block = struct.unpack_from('<HIIH', fmt, 2)
        self.count, self.offset = struct.unpack_from('<II', fact) if len(fact) >= 8 else (len(self.frames) // self.block * 2048 - _AT3_DELAY, 0)
        self.lead = self.offset + _AT3_DELAY
        smpl = d.get(b'smpl', b'')
        self.repeats = len(smpl) >= 60 and struct.unpack_from('<I', smpl, 28)[0] > 0

    def with_sound(self, s, loop):
        """Bytes of the file with other samples."""
        new = {b'data': at3p_encode(s, self.block, at3p_units(self.frames, self.block), self.lead)}
        for name, content in self.chunks:
            if name == b'fact':
                new[name] = struct.pack('<I', len(s)) + content[4:]
            if name == b'smpl' and self.repeats:
                first, last = loop or (0, len(s))
                new[name] = content[:44] + struct.pack('<II', self.offset + first, self.offset + last - 1) + content[52:]
        body = b''.join(n + struct.pack('<I', len(c)) + c + bytes(len(c) & 1) for n, c in ((n, new.get(n, c)) for n, c in self.chunks))
        return b'RIFF' + struct.pack('<I', len(body) + 4) + b'WAVE' + body


def like(old, wav):
    """The WAV as the sound `old` of the game: same format, rate and channels. A music that repeats keeps repeating:
    from the loop marks of the WAV, or all of it when there are none."""
    rate, s, loop = read_wav(wav)
    if old[:4] == b'RIFF':
        a = At3(old)
        s, loop = fit(rate, s, loop, a.rate, a.channels)
        return a.with_sound(s, loop)
    if codecs.is_ahx(old):
        new_rate, = struct.unpack_from('>I', old, 8)
        s, _ = fit(rate, s, None, new_rate, 1)
        return ahx_encode(s[:, 0], new_rate, old[4])
    if not codecs.is_adx(old):
        raise ValueError('only AHX, ADX and AT3 sounds can be made from a WAV')
    channels, new_rate = old[7], struct.unpack_from('>I', old, 8)[0]
    s, loop = fit(rate, s, loop, new_rate, channels)
    return adx_encode(s, new_rate, (loop or (0, len(s))) if repeats(old) else None, struct.unpack_from('>H', old, 16)[0])


def repeats(adx):
    start = struct.unpack_from('>H', adx, 2)[0] + 4
    return start >= 64 and adx[18] == 4 and struct.unpack_from('>I', adx, 36)[0] == 1
