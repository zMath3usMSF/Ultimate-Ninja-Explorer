"""Movies: .PSS (PS2, MPEG-2 and PCM) and .PMF (PSP, H.264 and ATRAC3+).

Both are MPEG program streams. The PMF has a header of 2 KB before it. Everything is done with the FFmpeg libraries of the
folder ffmpeg, no other program is needed."""
import copy
import ctypes
import os
import re
import struct
import tempfile

import numpy as np

from . import encoders

_HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ffmpeg')
_I64, _P = ctypes.c_int64, ctypes.c_void_p
PACKET = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int, ctypes.c_int)
PROGRESS = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_double)
_loaded = None


class Format(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int) for n in ('w', 'h', 'num', 'den', 'bitrate', 'gop', 'aspect')]


def _dll():
    global _loaded
    if _loaded is None:
        try:
            with os.add_dll_directory(_HERE):
                d = ctypes.CDLL(os.path.join(_HERE, 'movie.dll'))
        except OSError as e:
            raise ValueError('the folder une/ffmpeg is not complete: %s' % e)
        for name in ('mv_open', 'mv_open_file'):
            getattr(d, name).restype = _P
        for name in ('mv_close', 'mv_seek', 'mv_free'):
            getattr(d, name).restype = None
        d.atrac3p.restype = d.mv_sound.restype = _I64
        _loaded = d
    return _loaded


class Track:
    """Sound of a movie. data: PCM of the PS2 in blocks for each channel, or ATRAC3+ frames without the 8 bytes of header."""
    def __init__(self, number, codec, rate, channels, block, data, start):
        self.number, self.codec, self.rate, self.channels, self.block, self.data, self.start = number, codec, rate, channels, block, data, start

    def samples(self):
        """(n, channels) of 16 bit."""
        c = self.channels
        if self.codec == 'PCM':
            row = self.block * c
            b = self.data + bytes(-len(self.data) % row)
            return np.frombuffer(b, '<i2').reshape(-1, c, self.block // 2).transpose(0, 2, 1).reshape(-1, c)
        return atrac3p(self.data, self.block, self.rate, c)


def atrac3p(frames, block, rate, channels):
    n = len(frames) // block * 2048
    out = np.zeros((n, channels), '<i2')
    got = _dll().atrac3p(frames, _I64(len(frames)), block, rate, channels, _P(out.ctypes.data), _I64(n))
    if got < 0:
        raise ValueError('this ATRAC3+ sound cannot be decoded')
    return out[:got]


def _time(b, p):
    return (b[p] >> 1 & 7) << 30 | b[p + 1] << 22 | (b[p + 2] >> 1) << 15 | b[p + 3] << 7 | b[p + 4] >> 1


def is_movie(head):
    return head[:4] in (b'PSMF', b'\0\0\1\xba')


_RATES = {1: (24000, 1001), 2: (24, 1), 3: (25, 1), 4: (30000, 1001), 5: (30, 1), 6: (50, 1), 7: (60000, 1001), 8: (60, 1)}


class Movie:
    """kind, video (elementary stream), at (count + 1 positions of its pictures), pts, dts (1/90000 s), keys (pictures where it
    can start), width, height, fps (num, den), aspect (of the screen), tracks. Some PMF have more than one video: view(i) is the
    same movie with another one, and videos has (video, at, pts, dts) of all."""

    def __init__(self, b):
        if not is_movie(b[:4]):
            raise ValueError('this is not a PSS or PMF movie')
        self.kind = 'pmf' if b[:4] == b'PSMF' else 'pss'
        self.raw = b
        found, sounds = {}, {}
        p = struct.unpack_from('>I', b, 8)[0] if self.kind == 'pmf' else 0
        self.first = p
        while p + 6 <= len(b) and b[p:p + 3] == b'\0\0\1' and b[p + 3] != 0xB9:
            c = b[p + 3]
            if c == 0xBA:
                p += 14 + (b[p + 13] & 7)
                continue
            end = p + 6 + (b[p + 4] << 8 | b[p + 5])
            if c & 0xF0 == 0xE0 or c == 0xBD:
                q, flags = p + 9 + b[p + 8], b[p + 7]
                pts = _time(b, p + 9) if flags & 0x80 else None
                if c != 0xBD:
                    parts, times, size = v = found.setdefault(c, [[], [], 0])
                    if pts is not None:
                        times.append((size, pts, _time(b, p + 14) if flags & 0x40 else pts))
                    parts.append(b[q:end])
                    v[2] += end - q
                else:
                    key = b[q + 1] if self.kind == 'pss' else b[q]
                    s = sounds.setdefault(key, (pts or 0, []))
                    s[1].append(b[q + 4:end])
            p = end
        self.views, self.numbers = [], sorted(k for k, v in found.items() if v[1])
        for k in self.numbers:
            self.video, self.packet_times = b''.join(found[k][0]), found[k][1]
            (self._mpeg2 if self.kind == 'pss' else self._h264)()
            self.views.append({n: getattr(self, n) for n in ('video', 'packet_times', 'width', 'height', 'fps', 'aspect', 'pts', 'dts', 'keys', 'at', 'jumps')})
        if not self.views:
            raise ValueError('this movie has no pictures')
        self.index = 0
        vars(self).update(self.views[0])
        self.tracks = [t for t in (self._track(i, k & 15, start, b''.join(parts)) for i, (k, (start, parts)) in enumerate(sorted(sounds.items()))) if t]

    # -- pictures

    def _mpeg2(self):
        v = self.video
        i = v.find(b'\0\0\1\xb3')
        if i < 0:
            raise ValueError('the video is not MPEG-2')
        self.width, self.height = v[i + 4] << 4 | v[i + 5] >> 4, (v[i + 5] & 15) << 8 | v[i + 6]
        self.fps = _RATES.get(v[i + 7] & 15, (30000, 1001))
        self.aspect = 4 / 3 * 448 / self.height  # the whole television has 448 lines, the ones with less have black bands
        at, order, keys, base, count, start = [], [], [], 0, 0, None
        for m in re.finditer(rb'\x00\x00\x01[\x00\xb3\xb8]', v):
            k, p = v[m.start() + 3], m.start()
            if k:
                start = p if start is None else start
                if k == 0xB8:
                    base = count
                continue
            at.append(p if start is None else start)
            order.append(base + (v[p + 4] << 2 | v[p + 5] >> 6))
            keys.append(v[p + 5] >> 3 & 7 == 1)
            start, count = None, count + 1
        self._times(at, keys, order)

    def _h264(self):
        v = self.video
        at = [m.start() for m in re.finditer(rb'\x00\x00\x00\x01\x09', v)]
        sps = v.find(b'\0\0\0\1\x27')
        sps = v.find(b'\0\0\0\1\x67') if sps < 0 else sps
        if not at or sps < 0:
            raise ValueError('the video is not H.264')
        self.width, self.height = _sps_size(v[sps + 5:sps + 40])
        self.fps, self.aspect = (30000, 1001), self.width / self.height
        ends = at[1:] + [len(v)]
        self._times(at, [_has(v, a, e, 7) for a, e in zip(at, ends)], range(len(at)))

    def _times(self, at, keys, order):
        num, den = self.fps
        step, marks, self.jumps = 90000 * den / num, {}, 0
        starts = np.array(at)
        for (pos, pts, dts), end in zip(self.packet_times, [t[0] for t in self.packet_times[1:]] + [len(self.video)]):
            i = int(np.searchsorted(starts, pos))
            if i < len(at) and starts[i] < end:
                marks[i] = pts, dts
        first = marks.get(0, self.packet_times[0][1:])
        zero, self.pts, self.dts = first[1], [], []
        for i, n in enumerate(order):
            pts, dts = zero + (n + 1) * step, zero + i * step
            if i in marks and abs(marks[i][1] - dts) > step / 2:
                self.jumps += 1
            if i in marks:
                pts, dts = marks[i]
            self.pts.append(round(pts))
            self.dts.append(round(dts))
        self.keys, self.at = keys, at + [len(self.video)]

    def view(self, i):
        m = copy.copy(self)
        vars(m).update(self.views[i], index=i)
        return m

    @property
    def videos(self):
        return [(v['video'], v['at'], v['pts'], v['dts']) for v in self.views]

    @property
    def count(self):
        return len(self.pts)

    @property
    def start(self):
        return min(self.pts)

    @property
    def seconds(self):
        return (max(self.pts) - self.start) / 90000 + self.fps[1] / self.fps[0]

    @property
    def bitrate(self):
        return len(self.video) * 8 / max(self.seconds, .04)

    # -- sound

    def _track(self, i, key, start, b):
        if self.kind == 'pss':
            if b[:4] != b'SShd':
                return None
            codec, rate, channels, block = struct.unpack_from('<4I', b, 8)
            if codec != 1 or channels not in (1, 2) or not 0 < block < 1 << 16 or not 4000 <= rate <= 96000:
                return None
            size, = struct.unpack_from('<I', b, 36)
            return Track(key, 'PCM', rate, channels, block, b[40:40 + size], start)
        if b[:2] != b'\x0f\xd0':
            return None
        info = b[2] << 8 | b[3]
        channels, rate, block = info >> 10 & 7, {1: 44100, 2: 48000}.get(info >> 13, 44100), ((info & 0x3FF) + 1) * 8
        if channels not in (1, 2):
            return None
        return Track(key, 'ATRAC3+', rate, channels, block, b''.join(b[p + 8:p + 8 + block] for p in range(0, len(b) - block - 7, block + 8)), start)

    def describe(self):
        t = '%s, %.1f s, %dx%d, %.2f fps, %s, %.1f Mbit/s' % (self.kind.upper(), self.seconds, self.width, self.height, self.fps[0] / self.fps[1],
                                                        'MPEG-2' if self.kind == 'pss' else 'H.264', self.bitrate / 1e6)
        if len(self.views) > 1:
            t += '. %d videos' % len(self.views)
        if self.tracks:
            a = self.tracks[0]
            t += '. Sound: %s%s, %d Hz, %s' % ('%d tracks, ' % len(self.tracks) if len(self.tracks) > 1 else '', a.codec, a.rate, 'stereo' if a.channels == 2 else 'mono')
        else:
            t += '. No sound'
        return t


def _has(v, start, end, kind):
    """Is there a NAL unit of this kind? Only the ones before the picture."""
    p = start
    while 0 <= (p := v.find(b'\0\0\1', p, end)) and p + 3 < end:
        k = v[p + 3] & 31
        if k == kind:
            return True
        if k in (1, 5):
            return False
        p += 3
    return False


def _sps_size(b):
    """(width, height) of a sequence of the main or baseline profile. b: after the byte of the NAL unit."""
    b = b.replace(b'\0\0\3', b'\0\0')
    bits, p = int.from_bytes(b, 'big'), 24
    total = len(b) * 8

    def u(n):
        nonlocal p
        p += n
        return bits >> total - p & (1 << n) - 1

    def ue():
        n = 0
        while not u(1):
            n += 1
        return (1 << n) - 1 + u(n)
    ue(), ue()
    order = ue()
    if order == 0:
        ue()
    elif order == 1:
        raise ValueError('kind of H.264 not supported')
    ue(), u(1)
    w, h = (ue() + 1) * 16, ue() + 1
    frame = u(1)
    h *= 16 * (2 - frame)
    if not frame:
        u(1)
    u(1)
    if u(1):
        left, right, top, bottom = ue(), ue(), ue(), ue()
        w, h = w - 2 * (left + right), h - 2 * (2 - frame) * (top + bottom)
    return w, h


# ---------------------------------------------------------------- pictures

class Pictures:
    """Decoder of a movie. next() -> time from the start in seconds, or None. picture(w, h) -> RGB of the last one."""

    def __init__(self, movie):
        self.movie, self.zero, self.data = movie, movie.start / 90000, movie.video
        self.keep = np.array(movie.at, '<i8'), np.array(movie.pts, '<i8')
        self.d = _dll()
        self.h = self.d.mv_open(int(movie.kind == 'pmf'), self.data, *(_P(a.ctypes.data) for a in self.keep), movie.count)
        if not self.h:
            raise ValueError('the video cannot be decoded')

    def next(self):
        t = ctypes.c_double()
        return t.value - self.zero if self.d.mv_next(_P(self.h), ctypes.byref(t)) else None

    def picture(self, w=None, h=None):
        w, h = w or self.movie.width, h or self.movie.height
        out = np.empty((h, w, 3), 'u1')
        self.d.mv_picture(_P(self.h), w, h, _P(out.ctypes.data))
        return out

    def seek(self, seconds):
        """Goes before this time: the caller skips the pictures until it."""
        t = self.movie.start + seconds * 90000 + 1
        good = [i for i, (k, p) in enumerate(zip(self.movie.keys, self.movie.pts)) if k and p <= t]
        self.d.mv_seek(_P(self.h), good[-1] if good else 0)

    def close(self):
        if self.h:
            self.d.mv_close(_P(self.h))
            self.h = None

    __del__ = close


# ---------------------------------------------------------------- writing the files of the games

def _stamp(kind, t):
    t &= (1 << 33) - 1
    return bytes((kind << 4 | t >> 29 & 14 | 1, t >> 22 & 255, t >> 14 & 254 | 1, t >> 7 & 255, t << 1 & 254 | 1))


def _pack(clock, rate):
    """clock: 1/27000000 s. rate: field of the header, 50 bytes per second."""
    base, more = divmod(int(clock), 300)
    v = 1 << 46 | (base >> 30 & 7) << 43 | 1 << 42 | (base >> 15 & 0x7FFF) << 27 | 1 << 26 | (base & 0x7FFF) << 11 | 1 << 10 | more << 1 | 1
    return b'\0\0\1\xba' + v.to_bytes(6, 'big') + (rate << 2 | 3).to_bytes(3, 'big') + b'\xf8'


def _rate(b, p):
    return int.from_bytes(b[p + 10:p + 13], 'big') >> 2


def _clock(b, p):
    v = int.from_bytes(b[p + 4:p + 10], 'big')
    return ((v >> 43 & 7) << 30 | (v >> 27 & 0x7FFF) << 15 | v >> 11 & 0x7FFF) * 300 + (v >> 1 & 0x1FF)


def _piece(stream, header, data):
    return b'\0\0\1' + bytes((stream,)) + struct.pack('>H', len(header) + len(data)) + header + data


class _Stream:
    """Data that goes out in packets, with the time in which each part is needed."""
    def __init__(self, data, at, times):
        self.data, self.at, self.times, self.pos, self.unit = data, at, times, 0, 0

    @property
    def left(self):
        return len(self.data) - self.pos

    def due(self):
        """Time of the unit that has the next byte."""
        while self.unit + 1 < len(self.times) and self.at[self.unit + 1] <= self.pos:
            self.unit += 1
        return self.times[self.unit]


def write_pss(old, video, at, pts, dts, pcm):
    """old: Movie of the game, that gives the parameters. pcm: (n, channels) of 16 bit, or None. The layout is the one of the
    original files: packs of 16 KB with packets of 4 KB, and first the stream that is needed before."""
    b, out, SIZE, PART = old.raw, bytearray(), 0x4000, 0x1000
    rate, first = _rate(b, 0), b.find(b'\0\0\1\xe0')
    system = b[14:first] if b[14:18] == b'\0\0\1\xbb' else b''
    buffer = b[first + 19:first + 22] if b[first + 7] & 1 else b'\x1e\x60\xe8'
    v, a = _Stream(video, at, dts), None
    if old.tracks and pcm is not None:
        t = old.tracks[0]
        row = t.block // 2
        pcm = np.concatenate([pcm, np.zeros((-len(pcm) % row, t.channels), '<i2')])
        body = pcm.reshape(-1, row, t.channels).transpose(0, 2, 1).astype('<i2').tobytes()
        i = b.find(b'SShd')
        a = _Stream(b[i:i + 36] + struct.pack('<I', len(body)) + body, [0], [t.start - old.dts[0] + dts[0]])
        speed = t.rate * t.channels * 2
    step, clock = SIZE * 27000000 / (rate * 50), 0.0
    while v.left or a and a.left:
        ta = a.times[0] + a.pos * 90000 / speed if a and a.left else None
        tv = v.due() if v.left else None
        need = min(x for x in (ta, tv) if x is not None)
        if out:
            clock = max(clock + step, (need - 5400) * 300)
        else:
            clock = 0.0
        pack = bytearray(_pack(clock, rate))
        if not out:
            pack += system
        while (room := min(PART, SIZE - len(pack))) and (v.left or a and a.left):
            ta = a.times[0] + a.pos * 90000 / speed if a and a.left else None
            tv = v.due() if v.left else None
            sound = tv is None or ta is not None and ta < tv
            s = a if sound else v
            if sound:
                head, mark = b'\x83\x80' + b'\x0a' + (_stamp(2, round(ta)) + b'\xff' * 5), b'\xff\xa0\0\0'
            else:
                mark = b''
                extra = buffer if not s.pos else b''
                k = s.unit + (s.at[s.unit] < s.pos)  # the first picture that starts in this packet
                if k < len(pts) and s.at[k] < s.pos + room - 19 - len(extra):
                    two = pts[k] != dts[k]
                    times = _stamp(3, pts[k]) + _stamp(1, dts[k]) if two else _stamp(2, pts[k]) + b'\xff' * 5
                    flags = 0xC0 if two else 0x80
                else:
                    times, flags = b'\xff' * 10, 0
                head = bytes((0x83, flags | (1 if extra else 0), 10 + len(extra))) + times + extra
            n = room - 6 - len(head) - len(mark)
            if n <= 0:
                break
            data = s.data[s.pos:s.pos + n]
            s.pos += len(data)
            missing = n - len(data)
            if 0 < missing < 7:  # too small for a padding packet
                head = head[:2] + bytes((head[2] + missing,)) + head[3:] + b'\xff' * missing
            pack += _piece(0xBD if sound else 0xE0, head, mark + data)
        while len(pack) < SIZE:
            n = min(SIZE - len(pack), PART)
            if 0 < SIZE - len(pack) - n < 7:
                n -= 8
            pack += _piece(0xBE, b'', b'\xff' * (n - 6))
        out += pack
    return bytes(out + b'\0\0\1\xb9')


def _nal_info(v, start, end):
    """(is it a reference, does it have parameters)"""
    p, new = start, False
    while 0 <= (p := v.find(b'\0\0\1', p, end)):
        k = v[p + 3]
        new |= k & 31 == 7
        if k & 31 in (1, 5):
            return bool(k & 0x60), new
        p += 3
    return False, new


class _Video(_Stream):
    """One of the videos of a PMF. Every part that has its parameters starts in a new pack, with the sizes of its pictures."""
    def __init__(self, number, video, at, pts, dts):
        super().__init__(video, at, dts)
        self.number, self.pts, self.count, self.gone, self.last, self.waiting = number, pts, len(pts), 0, None, None
        self.info = [_nal_info(video, at[i], at[i + 1]) for i in range(self.count)]
        starts = [i for i in range(self.count) if self.info[i][1]]
        if not starts or starts[0]:
            raise ValueError('the video does not start with its parameters')
        self.parts = dict(zip(starts, starts[1:] + [self.count]))
        self.stop = 0

    def ready(self, now, capacity):
        """Can it send a pack? At most one second before, and only if its buffer has room."""
        while self.gone < self.count and self.times[self.gone] <= now:
            self.gone += 1
        return self.left and self.due() - now <= 90000 and self.pos - self.at[self.gone] + 2048 <= capacity


def write_pmf(old, videos, tracks):
    """videos: (stream, positions, pts, dts) of each one of the original. tracks: frames of ATRAC3+ (bytes) for each track.
    Packs of 2 KB. The clock follows the buffers of the console."""
    b, SIZE = old.raw, 2048
    first = old.first
    rate, clock = _rate(b, first), _clock(b, first)
    p = b.find(b'\0\0\1\xbb', first)
    system = b[p:p + 18]
    p = b.find(b'\0\0\1\xe0', first)
    vbuf = b[p + 19:p + 22]
    capacity = ((vbuf[1] & 31) << 8 | vbuf[2]) * 1024
    views = [_Video(n, *v) for n, v in zip(old.numbers, videos)]
    sounds = []
    for t, frames in zip(old.tracks, tracks):
        n = len(frames) // t.block
        info_word = (1 if t.rate == 44100 else 2) << 13 | t.channels << 10 | t.block // 8 - 1
        head = b'\x0f\xd0' + struct.pack('>H', info_word) + bytes(4)
        s = _Stream(b''.join(head + frames[i * t.block:(i + 1) * t.block] for i in range(n)), None, None)
        s.size, s.key, s.start, s.long, s.fresh = t.block + 8, t.number, t.start, 2048 * 90000 / t.rate, True
        sounds.append(s)
    step = SIZE * 27000000 / (rate * 50)
    out, slot, index = bytearray(), 0, []
    while any(x.left for x in (*views, *sounds)):
        now = (clock + slot * step) / 300
        pack = bytearray(_pack(clock + slot * step, rate))
        slot += 1
        able = [v for v in views if v.ready(now, capacity)]
        # a part of the sound goes as soon as its buffer of 4 KB has room
        s = None
        if all(v.pos for v in views):
            for x in sounds:
                played = min(max(int((now - x.start) // x.long) + 1, 0) * x.size, x.pos)
                if x.left and x.pos - played + 2017 <= 4096 and (s is None or x.pos / x.size * x.long < s.pos / s.size * s.long):
                    s = x
        if s is not None:
            extra = b'\x1e\x60\x04' if s.fresh else b''
            k = -(-s.pos // s.size)
            room = SIZE - 14 - 6 - 3 - 4 - len(extra)
            timed = k * s.size < min(s.pos + room - 5, len(s.data))
            times = _stamp(2, round(s.start + k * s.long)) if timed else b''
            data = s.data[s.pos:s.pos + room - len(times)]
            pack += _piece(0xBD, bytes((0x81, (0x80 if timed else 0) | (1 if extra else 0), len(times) + len(extra))) + times + extra,
                           bytes((s.key, 0)) + struct.pack('>H', k * s.size - s.pos if timed else 0) + data)
            s.pos += len(data)
            s.fresh = False
        elif able:
            v = min(able, key=lambda v: v.due())
            v.due()
            unit, extra, at = v.unit, b'', v.at
            if at[unit] == v.pos and unit in v.parts:
                end, v.last = v.parts[unit], None
                v.stop = at[end]
                index.append([len(out) // SIZE, v.pts[unit], v, [0] * 4])
                table = [struct.pack('>I', (0x800000 if v.info[i][0] else 0) | at[i + 1] - at[i]) for i in range(unit, end)][:59]
                pack += system
                v.waiting = [len(out) + len(pack) + 8, [i for i in range(unit, end) if v.info[i][0]][:4], index[-1], 0]
                pack += _piece(0xBF, b'', b'\x01' + bytes((v.number,)) + bytes(12) + struct.pack('>HH', 2 + 4 * len(table), len(table)) + b''.join(table))
                extra = vbuf
                for x in sounds:
                    x.fresh = True
            room = SIZE - len(pack) - 9 - len(extra)
            k = unit + (at[unit] < v.pos)
            times = b''
            if k < v.count and at[k] < min(v.pos + room, v.stop) and (v.last is None or v.times[k] - v.last > 45000):
                times, v.last = _stamp(3, v.pts[k]) + _stamp(1, v.times[k]), v.times[k]
            room -= len(times)
            data = v.data[v.pos:min(v.pos + room, v.stop)]
            v.pos += len(data)
            head = bytes((0x81, (0xC0 if times else 0) | (1 if extra else 0), len(times) + len(extra))) + times + extra
            if 0 < room - len(data) < 7:
                missing = room - len(data)
                head = head[:2] + bytes((head[2] + missing,)) + head[3:] + b'\xff' * missing
            pack += _piece(0xE0 | v.number & 15, head, data)
            if now > v.times[unit]:
                raise ValueError('the video has too much data for the console')
        else:
            continue
        room = SIZE - len(pack)
        if room:
            pack += _piece(0xBE, b'', b'\xff' * (room - 6))
        here = len(out) // SIZE
        out += pack
        if s is None and v.waiting:
            # packs in which the first four references end, counted from the start of the part
            place, units, entry, n = v.waiting
            while units and at[units[0] + 1] <= v.pos:
                units.pop(0)
                entry[3][n:] = [here - entry[0]] * (4 - n)
                n += 1
            v.waiting[3] = n
            if not units or v.pos >= v.stop:
                out[place:place + 8] = struct.pack('>4H', *entry[3])
                v.waiting = None
    return _pmf_header(old, len(out), max(v[2][-1] for v in videos), [(e[0], e[1], e[3]) for e in index if e[2] is views[0]]) + bytes(out)


def _pmf_header(old, size, last, index):
    h = bytearray(old.raw[:old.first])
    end = last + round(90000 * old.fps[1] / old.fps[0])
    struct.pack_into('>I', h, 12, size)
    for p in (0x5A, 0x74):
        h[p:p + 6] = end.to_bytes(6, 'big')
    where, many = struct.unpack_from('>II', h, 0x86)
    if where:
        h[where:where + many * 10] = bytes(many * 10)
        many = min(len(index), (0x10000 - where) // 10)
        h += bytes(-(-(where + many * 10) // 2048) * 2048 - len(h)) if where + many * 10 > len(h) else b''
        for i, (pack, t, ends) in enumerate(index[:many]):
            struct.pack_into('>BBII', h, where + i * 10, 0xC0, min(ends[2], 255), t, pack)
        struct.pack_into('>I', h, 0x8A, many)
        struct.pack_into('>I', h, 8, len(h))
    return bytes(h)


# ---------------------------------------------------------------- files of the computer

# ATRAC3+ of the PSP has 744 bytes for 2048 samples. This is what the encoder of Sony makes for silence.
_SILENCE = bytes.fromhex('3a6205001a0803')


class Cancelled(ValueError):
    pass


def _watch(tell):
    return PROGRESS(lambda t: 1 if tell is None or tell(t) is not False else 0)


def _open(path, audio=0):
    """audio: 0 the video, 1 the main sound, 2 + n the sound number n."""
    size, seconds = (ctypes.c_int * 4)(), ctypes.c_double()
    h = _dll().mv_open_file(os.fsencode(path) if os.name != 'nt' else path.encode('utf-8'), int(audio), size, ctypes.byref(seconds))
    if not h:
        raise ValueError('there is no %s in this file, or its format is not known' % ('sound' if audio else 'video'))
    return h, size, seconds.value


def read_sound(path, rate, channels, number=None):
    """(n, channels) of 16 bit of any file with sound. number: which one, if it has several."""
    h, _, _ = _open(path, 1 if number is None else 2 + number)
    out = ctypes.POINTER(ctypes.c_int16)()
    try:
        n = _dll().mv_sound(_P(h), rate, channels, ctypes.byref(out))
        if n <= 0:
            raise ValueError('the sound of this file cannot be decoded')
        return np.ctypeslib.as_array(out, (n, channels)).astype('<i2')
    finally:
        _dll().mv_free(out)
        _dll().mv_close(_P(h))


def encode(path, old, tell=None):
    """Video of a file with the format of a movie: (stream, positions, number of sounds)."""
    h, size, seconds = _open(path)
    parts, failed = [], []
    q = Format(old.width, old.height, *old.fps, int(max(old.bitrate, 300000)), 15 if old.kind == 'pss' else 30, round(old.aspect * 1000))

    def packet(data, n, key):
        parts.append(ctypes.string_at(data, n))
        return 1
    watch = _watch(None if tell is None else lambda t: tell(t / seconds if seconds else 0))
    try:
        n = _dll().mv_encode(_P(h), int(old.kind == 'pmf'), ctypes.byref(q), ctypes.c_double(size[2] / 1000), 1 << 30, PACKET(packet), watch)
    finally:
        _dll().mv_close(_P(h))
    if n == -2:
        raise ValueError('Windows has no H.264 encoder (the N editions need the Media Feature Pack)' if old.kind == 'pmf' else 'the MPEG-2 encoder did not start')
    if n < 0:
        raise Cancelled('cancelled')
    if not parts:
        raise ValueError('this video has no pictures')
    if old.kind == 'pmf':
        parts = [_unit(u) for u in parts]
    else:
        i = old.video.find(b'\0\0\1\xb3')
        parts = [re.sub(rb'(\x00\x00\x01\xb3...).', lambda m: m[1] + old.video[i + 7:i + 8], u, flags=re.S) for u in parts]
    at = [0]
    for u in parts:
        at.append(at[-1] + len(u))
    return b''.join(parts), at, size[3]


def _unit(u):
    """Access unit in the order of the PSP: mark, parameters and slices."""
    nals = [x.rstrip(b'\0') for x in re.split(rb'\x00\x00\x01', u) if x.strip(b'\0')]
    kinds = [x[0] & 31 for x in nals]
    key = 5 in kinds
    keep = [x for x, k in zip(nals, kinds) if k in (7, 8, 1, 5)]
    return b'\0\0\0\1\x09' + (b'\x10' if key else b'\x30') + b''.join(
        (b'\0\0\0\1' if x[0] & 31 in (7, 8) else b'\0\0\1') + x for x in keep)


def _new_times(old, count):
    step = 90000 * old.fps[1] / old.fps[0]
    pts = [round(old.start + i * step) for i in range(count)]
    return pts, [round(old.start + (i - 1) * step) for i in range(count)]


def _cut(old, samples, count):
    """Sound of the length of the video."""
    t = old.tracks[0]
    n = round(count * old.fps[1] / old.fps[0] * t.rate)
    return np.concatenate([samples[:n], np.zeros((max(n - len(samples), 0), t.channels), '<i2')])


def _frames(old, t, data, count):
    """ATRAC3+ frames for a video, with silence at the end when there are not enough."""
    need = int(-(-(count * 90000 * old.fps[1] / old.fps[0] + old.start - t.start) // (2048 * 90000 / t.rate))) + 1
    silent = _SILENCE + b'\1' * (t.block - len(_SILENCE))
    return data[:need * t.block] + silent * (need - len(data) // t.block)


def _atrac3p(old, t, samples, count):
    """The samples as the ATRAC3+ of a track."""
    n = round(count * old.fps[1] / old.fps[0] * t.rate)
    lead = max(round((old.start - t.start) * t.rate / 90000), 0)
    return encoders.at3p_encode(samples[:n], t.block, encoders.at3p_units(t.data, t.block), lead)


def import_video(old, path, tell=None):
    """New content of a movie, with the video of any file and its sound, if it has one. The size, the rates and the bit rates are
    the ones of the original. The sound number n of the file goes to the track n, and the main one to the tracks that are left.
    In a PMF with one sound for each video, only the one of this video changes."""
    video, at, sounds = encode(path, old, tell)
    n = len(at) - 1
    pts, dts = _new_times(old, n)
    if old.kind == 'pmf':
        videos, made = old.videos, {}
        videos[old.index] = video, at, pts, dts
        alone = 1 < len(videos) == len(old.tracks)
        longest = max(len(v[2]) for v in videos)
        tracks = []
        for i, t in enumerate(old.tracks):
            data = t.data
            if sounds and (not alone or i == old.index):
                number = None if alone or i >= sounds or sounds == 1 else i
                key = number, t.rate, t.channels, t.block
                if key not in made:
                    made[key] = _atrac3p(old, t, read_sound(path, t.rate, t.channels, number), n)
                data = made[key]
            tracks.append(_frames(old, t, data, longest))
        return write_pmf(old, videos, tracks)
    pcm = None
    if old.tracks:
        t = old.tracks[0]
        pcm = _cut(old, read_sound(path, t.rate, t.channels) if sounds else t.samples(), n)
    return write_pss(old, video, at, pts, dts, pcm)


def read_at3(b):
    """(rate, channels, block, frames) of a RIFF file with ATRAC3+."""
    p, fmt = 12, None
    if b[:4] == b'RIFF':
        while p + 8 <= len(b):
            size, = struct.unpack_from('<I', b, p + 4)
            if b[p:p + 4] == b'fmt ':
                fmt = struct.unpack_from('<HHIIH', b, p + 8) + (b[p + 32:p + 36],)
            elif b[p:p + 4] == b'data' and fmt and fmt[0] == 0xFFFE and fmt[5] == b'\xbf\xaa\x23\xe9':
                return fmt[2], fmt[1], fmt[4], b[p + 8:p + 8 + size]
            p += 8 + size + (size & 1)
    raise ValueError('this is not an ATRAC3+ file (.at3)')


def import_sound(old, path, track=0):
    """New content of a movie, with the sound of a file. An ATRAC3+ of the same kind is copied, any other sound is converted."""
    if not old.tracks:
        raise ValueError('this movie has no sound, and the game does not expect it')
    t = old.tracks[track]
    with open(path, 'rb') as f:
        head = f.read(12)
        b = head + f.read() if is_movie(head[:4]) or head[:4] == b'RIFF' and path.lower().endswith('.at3') else b''
    kind, data, samples = None, None, None
    if is_movie(head[:4]) and Movie(b).tracks:
        new = Movie(b)
        x = new.tracks[min(track, len(new.tracks) - 1)]
        if x.codec != 'PCM':
            kind, data = (x.rate, x.channels, x.block, x.start - new.start), x.data
        if kind != (t.rate, t.channels, t.block, t.start - old.start):
            skip = max(round((new.start - x.start) * x.rate / 90000), 0)
            samples = x.rate, x.samples()[skip:]
    elif b[:4] == b'RIFF':
        try:
            rate, channels, block, data = read_at3(b)
            kind = rate, channels, block, -round((encoders.At3(b).lead * 90000 / rate))
        except ValueError:
            pass
        if kind is None or kind[:3] != (t.rate, t.channels, t.block) or abs(kind[3] - t.start + old.start) > 2:
            samples = at3_samples(b)
        else:
            kind = t.rate, t.channels, t.block, t.start - old.start
    if samples is not None:
        samples = encoders.fit(samples[0], samples[1].astype(float), None, t.rate, t.channels)[0]
    elif kind != (t.rate, t.channels, t.block, t.start - old.start):
        samples = read_sound(path, t.rate, t.channels)
    if old.kind == 'pss':
        return write_pss(old, old.video, old.at, old.pts, old.dts, _cut(old, np.rint(samples).astype('<i2'), old.count))
    n = max(len(v[2]) for v in old.videos)
    tracks = [x.data for x in old.tracks]
    tracks[track] = data if samples is None else _atrac3p(old, t, samples, n)
    return write_pmf(old, old.videos, [_frames(old, x, d, n) for x, d in zip(old.tracks, tracks)])


def export_mp4(movie, path, track=0, tell=None):
    """H.264 is not encoded again. The sound becomes AAC."""
    d, keep = _dll(), Pictures(movie)
    dts, keys = np.array(movie.dts, '<i8'), np.array(movie.keys, 'u1')
    q = Format(movie.width, movie.height, *movie.fps, int(max(movie.bitrate, 2000000)), 60, round(movie.aspect * 1000))
    t = movie.tracks[track] if movie.tracks else None
    pcm = np.ascontiguousarray(t.samples()) if t else np.zeros((0, 2), '<i2')
    watch = _watch(None if tell is None else lambda s: tell(s / movie.seconds))
    r = d.mv_mp4(_P(keep.h), int(movie.kind == 'pmf'), _P(dts.ctypes.data), _P(keys.ctypes.data), ctypes.byref(q), path.encode('utf-8'),
                 _P(pcm.ctypes.data), _I64(len(pcm)), t.rate if t else 0, t.channels if t else 0,
                 ctypes.c_double((t.start - movie.start) / 90000 if t else 0), watch)
    keep.close()
    if r:
        if os.path.isfile(path):
            os.remove(path)
        raise ValueError('Windows has no H.264 encoder (the N editions need the Media Feature Pack)' if r == -2 else 'the video was not saved')


def at3_samples(b):
    """(rate, samples) of an .at3 file."""
    try:
        rate, channels, block, frames = read_at3(b)
    except ValueError:  # ATRAC3, the older one
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'a.at3')
            with open(p, 'wb') as f:
                f.write(b)
            return 44100, read_sound(p, 44100, 2)
    a = encoders.At3(b)  # without what the encoder and the filters add
    return rate, atrac3p(frames, block, rate, channels)[a.lead:a.lead + a.count]
