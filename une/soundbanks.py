"""SNDDATA.BIN of the PS2 games: sound banks of the synthesizer of the Sony SDK (HD, SQ and BD in one file).

Each bank: Vers, Head, Vagi (samples), Smpl (how a sample is played), Sset (sets by strength), Prog (instruments), then the
music (Vers, Sequ, Midi) when it has some, and at the next sector the audio. The game does not read the sizes from here: its
executable has a table with the position of each bank, the size of the headers, of each music (4 at most) and of the audio.
It puts one bank after the other in the 2 MB of the sound memory, so a bank can grow when the table says so."""
import ctypes
import math
import re
import struct

import numpy as np

from . import codecs, encoders

SECTOR = 2048
NONE = 0xFFFFFFFF
FILTERS = (0, 0), (60, 0), (115, -52), (98, -55), (122, -60)


def u32(b, p):
    return struct.unpack_from('<I', b, p)[0]


def up(n, k=SECTOR):
    return -(-n // k) * k


def records(b, at):
    """Position of each record of a chunk, None for the numbers that are not used."""
    offsets = struct.unpack_from('<%dI' % (u32(b, at + 12) + 1), b, at + 16)
    return [None if o == NONE else at + o for o in offsets]


class Sample:
    """at, size: in the audio of the bank. rate: the one of the file. played: the one that is heard."""
    def __init__(self, index, record, at, rate, loops):
        self.index, self.record, self.at, self.rate, self.loops = index, record, at, rate, loops
        self.size, self.played = 0, rate


class Bank:
    def __init__(self, b, at):
        self.at, self.b = at, b
        self.head = u32(b, at + 28)
        self.size = u32(b, at + 32)
        self.prog, self.sets, self.smpl, self.vagi = (at + u32(b, at + 36 + 4 * k) for k in range(4))
        p, self.music = at + self.head, []
        while b[p:p + 8] == b'IECSsreV' and b[p + 16:p + 24] == b'IECSuqeS':
            n = u32(b, p + 28)
            if n < 48 or p + n > len(b):
                raise ValueError('wrong music')
            self.music.append((p, n))
            p += n
        self.body = up(p)
        self.end = self.body + self.size
        if self.end > len(b) or not self.head:
            raise ValueError('wrong bank')
        self.samples = []
        for i, r in enumerate(records(b, self.vagi)):
            if r is not None:
                at, rate, loops = struct.unpack_from('<IHB', b, r)
                self.samples.append(Sample(i, r, at, rate, bool(loops)))
        starts = sorted({s.at for s in self.samples}) + [self.size]
        for s in self.samples:
            s.size = starts[starts.index(s.at) + 1] - s.at
        self._played()

    def _played(self):
        """The effects are played with the note 60, or with the only one that their instrument has."""
        if self.music:
            return
        smpl, sets = records(self.b, self.smpl), records(self.b, self.sets)
        by_index, done = {s.index: s for s in self.samples}, set()
        for r in records(self.b, self.prog):
            for low, high, sset in splits(self.b, r) if r is not None else ():
                note = 60 if low <= 60 <= high else low
                q = sets[sset] if sset < len(sets) else None
                for k in range(self.b[q + 3]) if q is not None else ():
                    m = smpl[struct.unpack_from('<H', self.b, q + 4 + 2 * k)[0]]
                    s = by_index.get(struct.unpack_from('<H', self.b, m)[0]) if m is not None else None
                    if s and s.index not in done:
                        done.add(s.index)
                        s.played = max(1, round(s.rate * 2 ** ((note - self.b[m + 11]) / 12)))

    def row(self):
        """What the executable has for this bank."""
        if self.music:
            return (self.at, self.head, *([n for _, n in self.music] + [0] * 4)[:4], self.size)
        return self.at, self.head, self.size

    def vag(self, s):
        """A sample as a .VAG file."""
        data = self.b[self.body + s.at:self.body + s.at + s.size]
        return vag_file(data, s.played, 'S%03d' % s.index)


def splits(b, prog):
    at, n, size = struct.unpack_from('<IBB', b, prog)
    for k in range(n):
        p = prog + at + k * size
        yield b[p + 2], b[p + 4], struct.unpack_from('<H', b, p)[0]


def is_banks(head):
    return head[:8] == b'IECSsreV' and head[16:24] == b'IECSdaeH'


def read(b):
    """Banks of a SNDDATA.BIN."""
    out, p = [], 0
    while p + 64 <= len(b):
        if is_banks(b[p:p + 24]):
            bank = Bank(b, p)
            out.append(bank)
            p = up(bank.end)
        else:
            p += SECTOR
    if not out:
        raise ValueError('there are no sound banks in this file')
    return out


# ---------------------------------------------------------------- changes

def rebuild(b, samples=None, music=None):
    """samples: {(bank, sample): (audio, rate or None)}, music: {(bank, number): Vers + Sequ + Midi}. The banks stay in
    their places while they fit; from the first one that does not, the next ones move."""
    samples, music = samples or {}, music or {}
    out, last = bytearray(), 0
    banks = read(b)
    for n, bank in enumerate(banks):
        head = bytearray(b[bank.at:bank.at + bank.head])
        songs = [music.get((n, k), b[p:p + size]) for k, (p, size) in enumerate(bank.music)]
        body, moved, new = bytearray(), {}, {}
        for s in bank.samples:
            if (n, s.index) in samples:
                new[s.at] = samples[n, s.index]
        for s in sorted(bank.samples, key=lambda s: s.at):
            if s.at not in moved:
                moved[s.at] = len(body)
                body += new[s.at][0] if s.at in new else b[bank.body + s.at:bank.body + s.at + s.size]
            struct.pack_into('<I', head, s.record - bank.at, moved[s.at])
            if s.at in new and new[s.at][1]:
                struct.pack_into('<H', head, s.record - bank.at + 4, new[s.at][1])
        if len(body) % 16:
            raise ValueError('the audio of a sample has a wrong size')
        struct.pack_into('<I', head, 32, len(body))
        head += b''.join(songs)
        whole = bytes(head).ljust(up(len(head)), b'\xff') + bytes(body)
        at = max(bank.at, up(len(out)))
        out += b'\xff' * (at - len(out)) + whole.ljust(up(len(whole)), b'\xff')
        last = up(bank.end)
    return bytes(out) + b[last:]


def _rows(elf, row):
    pattern, p, out = struct.pack('<%dI' % len(row), *row), -1, []
    while (p := elf.find(pattern, p + 1)) >= 0:
        if p % 4 == 0:
            out.append(p)
    return out


def sync(old, new, elf):
    """The executable with the table of `new`, or None when nothing has to change. old, new: contents of SNDDATA.BIN."""
    before, after = read(old), read(new)
    if len(before) != len(after):
        raise ValueError('the new SNDDATA.BIN has %d banks and the game needs %d' % (len(after), len(before)))
    table = [_rows(elf, x.row()) for x in before]
    if not any(table):
        if all(x.row() == y.row() for x, y in zip(before, after)) or any(_rows(elf, y.row()) for y in after):
            return None  # nothing to do, or the program was already changed
        raise ValueError('the table of the sound banks was not found in the executable')
    out = bytearray(elf)
    for x, y, places in zip(before, after, table):
        a, b = x.row(), y.row()
        if len(a) != len(b):
            raise ValueError('a bank cannot lose or get its first music')
        if a == b:
            continue
        for p in places:
            struct.pack_into('<%dI' % len(b), out, p, *b)
        if not places and a[1:] != b[1:] and a[:1] and elf.find(struct.pack('<2I', *a[:2])) >= 0:
            raise ValueError('the bank at 0x%X is in the executable in a way that is not known' % a[0])
    return bytes(out) if out != elf else None


def fighters(elf, banks):
    """{number of the bank: code of the character}. The executable has a list of the files of the characters
    ('2nrtbod1.ccs'...) and the table of the banks follows the same order."""
    size = u32(elf, 28)
    segments = [struct.unpack_from('<5I', elf, size + 32 * k) for k in range(struct.unpack_from('<H', elf, 44)[0])]
    if not segments:
        return {}
    _, start, address, _, length = segments[0]
    names = {m.start() - start + address: m[0][1:4].decode() for m in re.finditer(rb'2[a-z0-9]{3}bod1', elf[:start + length])}
    nrt = [struct.pack('<I', a) for a, c in names.items() if c == 'nrt']
    ssk = {a for a, c in names.items() if c == 'ssk'}
    order = {bank.at: i for i, bank in enumerate(banks) if not bank.music}
    size_of = {bank.at: bank.row() for bank in banks}
    best, found = 0, {}
    starts = [m.start() for p in nrt for m in re.finditer(re.escape(p), elf) if m.start() % 4 == 0 and u32(elf, m.start() + 4) in ssk]
    for p in starts:
        codes = [names.get(u32(elf, p + 4 * k)) for k in range(min(120, (len(elf) - p) // 4))]
        if len(set(codes[:5])) < 5:
            continue
        for first in {q for i in order.values() for q in _rows(elf, banks[i].row())}:
            got = {}
            for k, code in enumerate(codes):
                q = first + 12 * k
                if q + 12 > len(elf):
                    break
                row = struct.unpack_from('<3I', elf, q)
                if row[0] in order and size_of[row[0]] == row:
                    if code:
                        got.setdefault(order[row[0]], code)
                elif code and k < 7:
                    break
            if len(got) > best:
                best, found = len(got), got
    return found if best >= 8 else {}


# ---------------------------------------------------------------- PlayStation ADPCM

def decode(data):
    """int16 mono samples"""
    if not codecs._dll:
        from impact import media
        return media.decode_adpcm(data)
    data = bytes(data)
    out = np.zeros(len(data) // 16 * 28, np.int16)
    n = codecs._dll.adpcm_decode(data, len(data) // 16, out.ctypes.data_as(ctypes.c_void_p))
    return out[:n]


def encode(s, loop=None):
    """s: samples (n,). loop: first sample of the part that repeats, a multiple of 28, and then n is one too."""
    s = np.asarray(s, float)
    pcm = np.ascontiguousarray(np.round(np.clip(np.pad(s, (0, -len(s) % 28)), -32768, 32767)), np.int16)
    blocks = len(pcm) // 28
    if codecs._dll:
        out = ctypes.create_string_buffer(blocks * 16)
        codecs._dll.adpcm_encode(pcm.ctypes.data_as(ctypes.c_void_p), blocks, out)
        body = bytearray(out.raw)
    else:
        body = _encode(pcm.tolist())
    for k in range(blocks):
        body[16 * k + 1] = 0 if loop is None or k < loop // 28 else 2
    if loop is None:
        body[-15] = 1
        return bytes(16) + bytes(body) + b'\0\7' + b'\x77' * 14
    body[loop // 28 * 16 + 1] = 6
    body[-15] = 3
    return bytes(16) + bytes(body)


def _encode(pcm):
    out, a, b = bytearray(), 0, 0
    for p in range(0, len(pcm), 28):
        x, best = pcm[p:p + 28], None
        for f, (k0, k1) in enumerate(FILTERS):
            y, z, top = a, b, 0
            for v in x:
                top = max(top, abs(v - (y * k0 + z * k1 + 32 >> 6)))
                y, z = v, y
            shift = min(12, max(0, 15 - max(3, top.bit_length())))
            step = 4096 >> shift
            y, z, error, codes = a, b, 0, []
            for v in x:
                guess = y * k0 + z * k1 + 32 >> 6
                q = min(7, max(-8, (2 * (v - guess) + step) // (2 * step)))
                got = min(32767, max(-32768, q * step + guess))
                error += (got - v) ** 2
                codes.append(q & 15)
                y, z = got, y
            if best is None or error < best[0]:
                best = error, f << 4 | shift, codes, y, z
        _, head, codes, a, b = best
        out += bytes((head, 0)) + bytes(codes[i] | codes[i + 1] << 4 for i in range(0, 28, 2))
    return out


def vag_file(data, rate, name):
    return struct.pack('>4sIIII12x16s', b'VAGp', 0x20, 0, len(data), rate, name.encode()) + data


def loop_start(data):
    """First sample of the part that repeats, or None."""
    flags = data[1::16]
    return max(flags.find(b'\6'), 0) * 28 if b'\3' in flags else None


def sample_from(content, s):
    """(audio, rate or None) to put a WAV or a .VAG in the place of the sample s."""
    if content[:4] == b'VAGp':
        n, rate = struct.unpack_from('>II', content, 12)
        data = content[48:48 + n]
        if not data or len(data) % 16:
            raise ValueError('this VAG has a wrong size')
        if (loop_start(data) is not None) != s.loops:
            raise ValueError('this sample %s, and the VAG does not' % ('repeats' if s.loops else 'plays once'))
        return data, max(1, min(65535, round(s.rate * rate / s.played)))
    rate, x, loop = encoders.read_wav(content)
    x, loop = encoders.fit(rate, x, loop, s.played, 1)
    if not s.loops:
        return encode(x[:, 0]), None
    first, last = loop or (0, len(x))
    n = up(last - first, 28)  # the part that repeats has whole blocks, with a rate that keeps the tone
    new = s.rate
    if n != last - first:
        k = last - first
        x, (first, last) = encoders.fit(k, x, (first, last), n, 1)
        last = first + n
        new = max(1, min(65535, round(s.rate * n / k)))
    x = np.pad(x[:last, 0], (-first % 28, max(0, last - len(x))))
    return encode(x, up(first, 28)), new


# ---------------------------------------------------------------- music

def _length(b, p):
    n = 0
    while True:
        c = b[p]
        p += 1
        n = n << 7 | c & 127
        if c < 128:
            return n, p


def _number(n):
    out = [n & 127]
    while n := n >> 7:
        out.append(n & 127 | 128)
    return bytes(reversed(out))


def read_music(song):
    """(ticks of a quarter, [(tick, bytes of the event)]). It is a MIDI file with two tricks: the end of a note has no
    strength, and the last byte of an event has 128 more when the next one is at the same time."""
    m = 48
    if song[m:m + 8] != b'IECSidiM' or u32(song, m + 12):
        raise ValueError('this kind of music is not known')
    d = song[m + u32(song, m + 16):]
    p, (division,) = u32(d, 0), struct.unpack_from('<H', d, 4)
    out, t, status, now = [], 0, 0, False
    while True:
        if not now:
            n, p = _length(d, p)
            t += n
        now = False
        if d[p] & 128:
            kind = d[p]
            p += 1
            status = kind if kind < 0xF0 else status
        else:
            kind = status
        if kind == 0xFF:
            n, q = _length(d, p + 1)
            out.append((t, b'\xff' + d[p:p + 1] + d[q:q + n]))
            if d[p] == 0x2F:
                return division, out
            p = q + n
            continue
        if not 0x80 <= kind < 0xF0:
            raise ValueError('wrong event in the music')
        n = 1 if kind >> 4 in (8, 12, 13) else 2
        a = bytearray(d[p:p + n])
        p += n
        now = bool(a[-1] & 128)
        a[-1] &= 127
        out.append((t, bytes((kind,)) + bytes(a)))


def write_music(division, events):
    d, t, status, now = bytearray(struct.pack('<IH', 6, division)), 0, None, False
    for i, (at, e) in enumerate(events):
        if not now:
            d += _number(at - t)
        t, now = at, False
        if e[0] == 0xFF:
            d += e[:2] + _number(len(e) - 2) + e[2:]
            continue
        if e[0] != status:  # like the files of the game: the mark is only in the events that write their kind
            d.append(e[0])
            status, now = e[0], i + 1 < len(events) and events[i + 1][0] == at
        d += e[1:]
        if now:
            d[-1] |= 128
    d = bytes(d).ljust(up(len(d) + 20, 16) - 20, b'\xff')
    midi = b'IECSidiM' + struct.pack('<3I', 20 + len(d), 0, 20) + d
    return (b'IECSsreV' + struct.pack('<I', 16) + bytes.fromhex('00000100') + b'IECSuqeS' +
            struct.pack('<6I', 32, 48 + len(midi), NONE, 48, NONE, NONE) + midi)


def to_midi(song):
    division, events = read_music(song)
    d, t = bytearray(), 0
    for at, e in events:
        d += _number(at - t)
        t = at
        d += e[:2] + _number(len(e) - 2) + e[2:] if e[0] == 0xFF else e + b'\x40' if e[0] >> 4 == 8 else e
    return b'MThd' + struct.pack('>IHHH', 6, 0, 1, division) + b'MTrk' + struct.pack('>I', len(d)) + bytes(d)


def from_midi(b):
    if b[:4] != b'MThd':
        raise ValueError('this is not a MIDI file')
    size, kind, tracks, division = struct.unpack_from('>IHHH', b, 4)
    if kind > 1 or division & 0x8000 or not division:
        raise ValueError('this kind of MIDI file is not supported')
    p, events, last = 8 + size, [], 0
    while tracks and p + 8 <= len(b):
        name, n = struct.unpack_from('>4sI', b, p)
        p, end = p + 8, p + 8 + n
        if name != b'MTrk':
            p = end
            continue
        tracks -= 1
        t = status = 0
        while p < end:
            n, p = _length(b, p)
            t += n
            if b[p] & 128:
                e = b[p]
                p += 1
                status = e if e < 0xF0 else status
            else:
                e = status
            if e >= 0xF0:
                meta = b[p] if e == 0xFF else None
                n, p = _length(b, p + (e == 0xFF))
                if meta == 0x51:
                    events.append((t, b'\xff\x51' + b[p:p + n]))
                p += n
                if meta == 0x2F:
                    break
                continue
            if e < 0x80:
                raise ValueError('wrong event in the MIDI file')
            n = 1 if e >> 4 in (12, 13) else 2
            a = b[p:p + n]
            p += n
            if e >> 4 == 8 or e >> 4 == 9 and not a[1]:
                events.append((t, bytes((e & 15 | 0x80, a[0]))))
            elif e >> 4 != 10:
                events.append((t, bytes((e,)) + a))
        p, last = end, max(last, t)
    if not any(e[0] >> 4 == 9 for _, e in events):
        raise ValueError('this MIDI file has no notes')
    events.sort(key=lambda x: x[0])
    return write_music(division, events + [(last, b'\xff\x2f')])


# ---------------------------------------------------------------- playing the music

def _envelope(first, second, on, off):
    """Volume of the sound chip for a note, at 48000 Hz: `on` samples until the key is released, `off` in all."""
    def slope(rate, down):
        if rate >= 127:
            return 0.
        k = rate >> 2
        step = (8 if down else 7) - (rate & 3)
        return step * 2. ** (11 - k)

    def fall(level, rate, exponential, n):
        t = np.arange(1, n + 1)
        k = slope(rate, True)
        return level * np.exp(-k / 32768 * t) if exponential else np.maximum(level - k * t, 0)

    def rise(level, rate, exponential, n):
        k = slope(rate, False)
        t = np.arange(1, n + 1)
        x = level + k * t
        if exponential:
            bend = max(0x6000, level)
            x = np.where(x > bend, bend + (x - bend) / 4, x)
        return np.minimum(x, 32767)
    x = rise(0, first >> 8 & 127, first >> 15, on)
    n = int(np.argmax(x >= 32767)) if len(x) and x[-1] >= 32767 else on
    parts = [x[:n]]
    level = min(((first & 15) + 1) * 0x800, 32767)
    if n < on and level < 32767:
        x = fall(32767, first >> 2 & 60, True, on - n)
        k = int(np.argmax(x <= level)) if x[-1] <= level else len(x)
        parts.append(x[:k])
        n += k
    if n < on:
        parts.append((fall if second >> 14 & 1 else rise)(level, second >> 6 & 127, second >> 15, on - n))
    x = np.concatenate(parts)
    parts = [x, fall(x[-1] if len(x) else 0, (second & 31) << 2, second >> 5 & 1, off - on)]
    return np.concatenate(parts) / 32767


def play(bank, song, rate=48000):
    """The music with the instruments of its bank: samples (n, 2) as int16. Near to the console, without its reverb."""
    b = bank.b
    division, events = read_music(song)
    progs, sets, smpl = (records(b, x) for x in (bank.prog, bank.sets, bank.smpl))
    wave, by_index = {}, {s.index: s for s in bank.samples}
    channel = [{'prog': 0, 'vol': 127, 'exp': 127, 'pan': 64, 'hold': False, 'bend': [(0, 0.)]} for _ in range(16)]
    now, tick, tempo, notes, open_, held = 0., 0, .5, [], {}, {}
    for at, e in events:
        now += (at - tick) * tempo / division
        tick = at
        kind = e[0] >> 4
        c = channel[e[0] & 15]
        if e[0] == 0xFF:
            if e[1] == 0x51:
                tempo = int.from_bytes(e[2:5], 'big') / 1e6
        elif kind == 9:
            note = [now, None, e[1], e[2], c['prog'], c['vol'] * c['exp'] / 16129, c['pan'], e[0] & 15]
            notes.append(note)
            open_.setdefault((e[0], e[1]), []).append(note)
        elif kind == 8:
            for note in open_.pop((e[0] | 0x10, e[1]), [])[:]:
                if c['hold']:
                    held.setdefault(e[0] & 15, []).append(note)
                else:
                    note[1] = now
        elif kind == 12:
            c['prog'] = e[1]
        elif kind == 14:
            c['bend'].append((now, ((e[1] | e[2] << 7) - 8192) / 8192))
        elif kind == 11:
            key = {7: 'vol', 11: 'exp', 10: 'pan'}.get(e[1])
            if key:
                c[key] = e[2]
            elif e[1] == 64:
                c['hold'] = e[2] >= 64
                if not c['hold']:
                    for note in held.pop(e[0] & 15, []):
                        note[1] = now
    tail = 1.5
    out = np.zeros((int((now + tail) * rate) + 1, 2))
    for start, stop, key, strength, prog, volume, pan, ch in notes:
        r = progs[prog] if prog < len(progs) else None
        if r is None:
            continue
        stop = now if stop is None else stop
        at, count, size = struct.unpack_from('<IBB', b, r)
        for k in range(count):
            p = r + at + k * size
            if not b[p + 2] <= key <= b[p + 4]:
                continue
            q = sets[struct.unpack_from('<H', b, p)[0]]
            for j in range(b[q + 3]) if q is not None else ():
                m = smpl[struct.unpack_from('<H', b, q + 4 + 2 * j)[0]]
                if m is None or not b[m + 2] <= strength <= b[m + 4]:
                    continue
                s = by_index.get(struct.unpack_from('<H', b, m)[0])
                if s is None:
                    continue
                if s.index not in wave:
                    data = b[bank.body + s.at:bank.body + s.at + s.size]
                    wave[s.index] = decode(data).astype(float), loop_start(data)
                x, loop = wave[s.index]
                if len(x) < 2:
                    continue
                fine = struct.unpack_from('bb', b, r + 8) + struct.unpack_from('bb', b, p + 18) + struct.unpack_from('b', b, m + 12)
                pitch = key - b[m + 11] + fine[0] + fine[2] + (fine[1] + fine[3] + fine[4]) / 128
                on = max(1, int((stop - start) * rate))
                n = min(on + int(tail * rate), len(out) - int(start * rate))
                bends = channel[ch]['bend']
                times = np.array([t for t, _ in bends])
                t = start + np.arange(n) / rate
                first = np.searchsorted(times, start, 'right') - 1
                amount = np.array([v * struct.unpack_from('<H', b, p + (6 if v < 0 else 8))[0] / 128 for _, v in bends])
                if first == len(bends) - 1 or times[first + 1] > t[-1]:
                    pos = np.arange(n) * (2 ** ((pitch + amount[first]) / 12) * s.rate / rate)
                else:
                    step = 2 ** ((pitch + amount[np.searchsorted(times, t, 'right') - 1]) / 12) * s.rate / rate
                    pos = np.concatenate([[0], np.cumsum(step[:-1])])
                if loop is None:
                    pos = pos[:np.searchsorted(pos, len(x) - 1)]
                else:
                    pos = np.where(pos < len(x), pos, loop + (pos - loop) % (len(x) - loop))
                n = len(pos)
                i = pos.astype(int)
                f = pos - i
                after = np.where(i + 1 < len(x), i + 1, 0 if loop is None else loop)
                y = x[i] * (1 - f) + x[after] * f
                y *= _envelope(*struct.unpack_from('<HH', b, m + 18), min(on, n), n)
                gain = volume * strength / 127 * b[m + 16] / 127 * b[p + 16] / 127 * b[r + 6] / 127
                side = min(max(pan + b[m + 13] + b[p + 17] + b[r + 7] - 192, 0), 127) / 127
                o = int(start * rate)
                out[o:o + n, 0] += y * gain * math.cos(side * math.pi / 2)
                out[o:o + n, 1] += y * gain * math.sin(side * math.pi / 2)
    top = np.abs(out).max()
    used = np.nonzero(np.abs(out).max(1) > 1)[0]
    out = out[:used[-1] + 1 if len(used) else 1]
    return (out * min(1, 30000 / max(top, 1))).round().astype(np.int16)
