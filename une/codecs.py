"""Compressions of the files inside the containers. pack() is the inverse of unpack().

gzip      Ultimate Ninja 1 to 5
xor       Ultimate Ninja Heroes 1 and 2, magic 20 33 3B 30: only scrambled with 0x72
lzss      Ultimate Ninja Heroes 1 and 2, magic 20 33 3B 31: LZSS, then scrambled with 0x72
crilayla  Ultimate Ninja Heroes 3 (.CPK)
"""
import ctypes
import math
import os
import struct
import zlib

_XOR = bytes(i ^ 0x72 for i in range(256))

try:
    _dll = ctypes.CDLL(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codecs.dll'))
except OSError:
    _dll = None


def _native(name, data, *args, room):
    out = ctypes.create_string_buffer(room)
    n = getattr(_dll, name)(data, len(data), out, *args)
    if n < 0:
        raise ValueError(name + ' failed')
    return out.raw[:n]


# ---------------------------------------------------------------- LZSS

def _lzss_unpack(s, size):
    out, i, n = bytearray(0xFEE), 0, len(s)
    end = size + 0xFEE
    while i < n and len(out) < end:
        flags = s[i] | 0x100
        i += 1
        while flags > 1 and i < n:
            if flags & 1:
                out.append(s[i])
                i += 1
            else:
                at, count = s[i] | (s[i + 1] & 0xF0) << 4, (s[i + 1] & 15) + 3
                i += 2
                start = len(out) - (((len(out) - at) & 0xFFF) or 4096)
                if start < 0:
                    out += bytes(min(-start, count))
                    count += min(start, 0) if -start < count else -count
                    start = 0
                while count > 0:
                    part = out[start:start + count]
                    out += part
                    start, count = start + len(part), count - len(part)
            flags >>= 1
    return bytes(out[0xFEE:end])


def _lzss_pack(b):
    """Greedy version, for when the library is not there."""
    out, last, p, n = bytearray(), {}, 0, len(b)
    while p < n:
        at, flags = len(out), 0
        out.append(0)
        for bit in range(8):
            if p >= n:
                break
            best = back = 0
            for q in reversed(last.get(b[p:p + 3], ())):
                if p - q > 4095:
                    break
                k = 3
                while k < 18 and p + k < n and b[q + k] == b[p + k]:
                    k += 1
                if k > best:
                    best, back = k, p - q
                    if k == 18:
                        break
            if best >= 3 and p + best <= n:
                pos = (p - back + 0xFEE) & 0xFFF
                out += bytes((pos & 255, pos >> 4 & 0xF0 | best - 3))
            else:
                best, flags = 1, flags | 1 << bit
                out.append(b[p])
            for k in range(p, p + best):
                if k + 3 <= n:
                    chain = last.setdefault(b[k:k + 3], [])
                    chain.append(k)
                    if len(chain) > 32:
                        del chain[:16]
            p += best
        out[at] = flags
    return bytes(out)


# ---------------------------------------------------------------- CRILAYLA

def _layla_unpack(body, size):
    bits = int.from_bytes(body, 'little')
    left = len(body) * 8
    out, back_limit = bytearray(), len(body) * 8

    # Reading from the end, byte by byte with the high bit first, is the same as reading a little endian number down.
    def take(n):
        nonlocal left
        left -= n
        return chunk >> (left - base) & ((1 << n) - 1)

    while len(out) < size:
        base = max(left - 4096, 0)
        chunk = bits >> base & ((1 << (left - base)) - 1)
        stop = base + 64 if base else 0
        while len(out) < size and left > stop:
            if take(1):
                back, count = take(13) + 3, 3
                for step in (2, 3, 5, 8):
                    v = take(step)
                    count += v
                    if v != (1 << step) - 1:
                        break
                else:
                    v = 255
                    while v == 255:
                        if left < base + 16 and base:
                            base = max(left - 4096, 0)
                            chunk = bits >> base & ((1 << (left - base)) - 1)
                        v = take(8)
                        count += v
                start = len(out) - back
                if start < 0:
                    raise ValueError('damaged CRILAYLA data')
                while count > 0:
                    part = out[start:start + count]
                    out += part
                    start, count = start + len(part), count - len(part)
            else:
                out.append(take(8))
        if left <= 0 and len(out) < size:
            raise ValueError('damaged CRILAYLA data')
    del back_limit
    return bytes(out[:size][::-1])


# ---------------------------------------------------------------- common

def detect(head):
    """Name of the compression of a stored file, from its first bytes."""
    if head[:3] == b'\x1f\x8b\x08':
        return 'gzip'
    if head[:3] == b'\x20\x33\x3b' and head[3:4] in (b'0', b'1'):
        return 'lzss' if head[3] == 0x31 else 'xor'
    if head[:8] == b'CRILAYLA':
        return 'crilayla'
    return ''


def unpack(b, codec=None):
    codec = detect(b) if codec is None else codec
    if codec == 'gzip':
        return zlib.decompressobj(31).decompress(b)
    if codec in ('xor', 'lzss'):
        size, = struct.unpack_from('<I', b, 4)
        s = b[8:].translate(_XOR)
        if codec == 'xor':
            return s[:size]
        return _native('lzss_unpack', s, size, room=size) if _dll else _lzss_unpack(s, size)
    if codec == 'crilayla':
        size, packed = struct.unpack_from('<II', b, 8)
        body, head = b[16:16 + packed], b[16 + packed:16 + packed + 0x100]
        return head + (_native('layla_unpack', body, size, room=size) if _dll else _layla_unpack(body, size))
    return b


def _gzip_header(old):
    """Header of the replaced file, with its date and name, so only the data changes."""
    if old[:3] != b'\x1f\x8b\x08':
        return b'\x1f\x8b\x08\0\0\0\0\0\2\x0b'
    p, flags = 10, old[3]
    if flags & 4:
        p += 2 + struct.unpack_from('<H', old, p)[0]
    for bit in (8, 16):
        if flags & bit:
            p = old.index(b'\0', p) + 1
    return old[:p + (2 if flags & 2 else 0)]


def pack(b, codec, old=b''):
    """Compress a file. old: the stored bytes it replaces."""
    if codec == 'gzip':
        c = zlib.compressobj(9, 8, -15, 9)
        return _gzip_header(old) + c.compress(b) + c.flush() + struct.pack('<II', zlib.crc32(b), len(b))
    if codec in ('xor', 'lzss'):
        s = b if codec == 'xor' else \
            _native('lzss_pack', b, room=len(b) + len(b) // 8 + 16) if _dll else _lzss_pack(b)
        return b' 3;' + (b'0' if codec == 'xor' else b'1') + struct.pack('<I', len(b)) + s.translate(_XOR)
    if codec == 'crilayla' and _dll and len(b) > 0x100:
        body = _native('layla_pack', b[0x100:], room=len(b) + len(b) // 7 + 64)
        out = b'CRILAYLA' + struct.pack('<II', len(b) - 0x100, len(body)) + body + b[:0x100]
        return out if len(out) < len(b) else b
    return b  # a .CPK can hold any file without compression


# ---------------------------------------------------------------- ADX sound

def is_adx(b):
    return b[:1] == b'\x80' and len(b) > 32 and b[4:7] == b'\3\x12\4' and b'(c)CRI' in b[:struct.unpack('>H', b[2:4])[0] + 4]


def adx_coefficients(cut, rate):
    a, c = math.sqrt(2) - math.cos(2 * math.pi * cut / rate), math.sqrt(2) - 1
    k = (a - math.sqrt((a + c) * (a - c))) / c
    return int(k * 8192), int(-k * k * 4096)


def adx_decode(b):
    """(rate, samples as int16 (n, channels))"""
    import numpy as np
    start, _, _, _, channels, rate, count, cut, _, flags = struct.unpack_from('>HBBBBIIHBB', b, 2)
    if flags:
        raise ValueError('this ADX has a password')
    c1, c2 = adx_coefficients(cut, rate)
    data = b[start + 4:]
    count = min(count, len(data) // (18 * channels) * 32)
    if _dll:
        out = np.zeros((count, channels), np.int16)
        n = _dll.adx_decode(data, len(data), out.ctypes.data_as(ctypes.c_void_p), count, channels, c1, c2)
        return rate, out[:max(n, 0)]
    out = np.zeros(((count + 31) // 32 * 32, channels), np.int16)
    for ch in range(channels):
        s1 = s2 = 0
        line = []
        for p in range(18 * ch, (count + 31) // 32 * 18 * channels, 18 * channels):
            scale = (data[p] << 8 | data[p + 1]) + 1
            for x in data[p + 2:p + 18]:
                for v in (x >> 4, x & 15):
                    v = (v - 16 if v & 8 else v) * scale + (c1 * s1 + c2 * s2 >> 12)
                    s2, s1 = s1, -32768 if v < -32768 else 32767 if v > 32767 else v
                    line.append(s1)
        out[:len(line), ch] = line
    return rate, out[:count]


# ---------------------------------------------------------------- AHX sound

# AHX (CRI, used for voices) is MPEG-2 audio layer II, mono. The frames say that they have a fixed size, but each one
# ends right after its data, so common players lose their way.

# half of the synthesis window of the standard, x 65536
_WINDOW = (
    0, -1, -1, -1, -1, -1, -1, -2, -2, -2, -2, -3, -3, -4, -4, -5, -5, -6, -7, -7, -8, -9, -10, -11, -13, -14, -16,
    -17, -19, -21, -24, -26, -29, -31, -35, -38, -41, -45, -49, -53, -58, -63, -68, -73, -79, -85, -91, -97, -104,
    -111, -117, -125, -132, -139, -147, -154, -161, -169, -176, -183, -190, -196, -202, -208, 213, 218, 222, 225,
    227, 228, 228, 227, 224, 221, 215, 208, 200, 189, 177, 163, 146, 127, 106, 83, 57, 29, -2, -36, -72, -111, -153,
    -197, -244, -294, -347, -401, -459, -519, -581, -645, -711, -779, -848, -919, -991, -1064, -1137, -1210, -1283,
    -1356, -1428, -1498, -1567, -1634, -1698, -1759, -1817, -1870, -1919, -1962, -2001, -2032, -2057, -2075, -2085,
    -2087, -2080, -2063, 2037, 2000, 1952, 1893, 1822, 1739, 1644, 1535, 1414, 1280, 1131, 970, 794, 605, 402, 185,
    -45, -288, -545, -814, -1095, -1388, -1692, -2006, -2330, -2663, -3004, -3351, -3705, -4063, -4425, -4788,
    -5153, -5517, -5879, -6237, -6589, -6935, -7271, -7597, -7910, -8209, -8491, -8755, -8998, -9219, -9416, -9585,
    -9727, -9838, -9916, -9959, -9966, -9935, -9863, -9750, -9592, -9389, -9139, -8840, -8492, -8092, -7640, -7134,
    6574, 5959, 5288, 4561, 3776, 2935, 2037, 1082, 70, -998, -2122, -3300, -4533, -5818, -7154, -8540, -9975,
    -11455, -12980, -14548, -16155, -17799, -19478, -21189, -22929, -24694, -26482, -28289, -30112, -31947, -33791,
    -35640, -37489, -39336, -41176, -43006, -44821, -46617, -48390, -50137, -51853, -53534, -55178, -56778, -58333,
    -59838, -61289, -62684, -64019, -65290, -66494, -67629, -68692, -69679, -70590, -71420, -72169, -72835, -73415,
    -73908, -74313, -74630, -74856, -74992, 75038,
)
# levels of the samples of each band, by the number in the frame
_FINE = 0, 3, 5, 7, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383
_LEVELS = [_FINE] * 4 + [(0, 3, 5, 9, 15, 31, 63, 127)] * 7 + [(0, 3, 5, 9)] * 19


def sound_format(b):
    """'adx', 'ahx' or None, by the first bytes of a file."""
    return 'adx' if is_adx(b) else 'ahx' if is_ahx(b) else None


def is_ahx(b):
    return b[:2] == b'\x80\0' and b[4:5] in (b'\x10', b'\x11') and len(b) > 36


def _window():
    import numpy as np
    w = np.array(_WINDOW, float) / 65536
    return np.concatenate([w, np.where(np.arange(255, 0, -1) % 64, -1, 1) * w[255:0:-1]])


def ahx_decode(b):
    """(rate, samples as int16 (n, 1))"""
    import numpy as np
    if b[19]:
        raise ValueError('this AHX has a password')
    start, rate, count = struct.unpack_from('>H', b, 2)[0] + 4, *struct.unpack_from('>II', b, 8)
    data = b[start:]
    count = min(count, (len(data) // 8 + 1) * 1152)
    if _dll:
        window = _window()
        out = np.zeros((count, 1), np.int16)
        n = _dll.ahx_decode(data, len(data), out.ctypes.data_as(ctypes.c_void_p), count, window.ctypes.data_as(ctypes.c_void_p))
        return rate, out[:max(n, 0)]
    bands, p = [], 0
    while p + 4 <= len(data) and 1152 * len(bands) < count:
        if data[p] != 0xFF or data[p + 1] & 0xFE != 0xF4:
            p += 1  # filling between frames
            continue
        s, size = _ahx_frame(data[p + 4:p + 2048])
        if s is None:
            break
        bands.append(s)
        p += 4 + size
    s = np.array(bands).reshape(-1, 32)
    n = np.arange(64)[:, None] + 16
    v = s @ np.cos(n * (2 * np.arange(32) + 1) * np.pi / 64).T
    v = np.concatenate([np.zeros((16, 64)), v])
    w, out = _window(), np.zeros((len(s), 32))
    for i in range(8):
        out += v[16 - 2 * i:len(v) - 2 * i, :32] * w[64 * i:64 * i + 32]
        out += v[15 - 2 * i:len(v) - 2 * i - 1, 32:] * w[64 * i + 32:64 * i + 64]
    return rate, np.clip(np.floor(out.reshape(-1, 1)[:count] * 32768 + 0.5), -32768, 32767).astype(np.int16)


def _ahx_frame(b):
    """(36 x 32 bands, bytes used)"""
    import numpy as np
    bits, left, total = int.from_bytes(b, 'big'), 8 * len(b), 8 * len(b)

    def take(n):
        nonlocal left
        left -= n
        return bits >> max(left, 0) & (1 << n) - 1
    levels = [t[take(4 if len(t) == 16 else 3 if len(t) == 8 else 2)] for t in _LEVELS]
    used = [k for k, n in enumerate(levels) if n]
    share = {k: take(2) for k in used}
    scale = {}
    for k in used:
        a = take(6)
        x, y = (0, 0) if share[k] == 2 else (take(6), 0)
        if share[k] == 0:
            y = take(6)
        scale[k] = [(a, x, y), (a, a, x), (a, a, a), (a, x, x)][share[k]]
    out = np.zeros((36, 32))
    for part in range(12):
        for k in used:
            n = levels[k]
            if n in (3, 5, 9):  # three samples in one number
                v = take({3: 5, 5: 7, 9: 10}[n])
                v = v % n, v // n % n, v // n // n % n
            else:
                v = [take(n.bit_length()) for _ in range(3)]
            i = scale[k][part // 4]
            f = 2 ** (1 - i / 3) / n
            for j in range(3):
                out[3 * part + j, k] = (2 * v[j] + 1 - n) * f
    return (None, 0) if left < 0 else (out, (total - left + 7) // 8)
