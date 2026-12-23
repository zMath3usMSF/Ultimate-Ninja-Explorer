"""Sounds of the games decoded, made again with the encoders and compared. check_encoders.py game.iso (Ultimate Ninja 5 or Accel 2)"""
import io
import os
import struct
import sys
import time
import wave

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import numpy as np  # noqa: E402
from une import codecs, encoders  # noqa: E402
from une.game import Game  # noqa: E402
from une.tree import Tree  # noqa: E402


def wav(rate, s, loop=None):
    f = io.BytesIO()
    with wave.open(f, 'wb') as w:
        w.setparams((s.shape[1], 2, rate, 0, 'NONE', ''))
        w.writeframes(s.astype('<i2').tobytes())
    b = f.getvalue()
    if loop:
        b += b'smpl' + struct.pack('<I9I6I', 60, 0, 0, 0, 60, 0, 0, 0, 1, 0, 0, 0, loop[0], loop[1] - 1, 0, 0)
    return b


def snr(a, b):
    a, b = a.astype(float), b.astype(float)
    return 10 * np.log10(max((a ** 2).mean(), 1e-9) / max(((a - b) ** 2).mean(), 1e-9))


errors = 0


def check(name, ok, *notes):
    global errors
    errors += not ok
    print('ok  ' if ok else 'BAD ', name, *notes)


# kinds of WAV and changes of rate
n = np.arange(44100)
tone = (10000 * np.sin(2 * np.pi * 1000 * n / 44100))[:, None]
for bits, body in ((8, (tone / 256 + 128).astype(np.uint8).tobytes()), (32, (tone * 65536).astype('<i4').tobytes()),
                   (24, b''.join(int(x * 256).to_bytes(3, 'little', signed=True) for x in tone[:, 0]))):
    b = b'RIFF' + bytes(4) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 44100, 0, 0, bits) + b'data' + struct.pack('<I', len(body)) + body
    r, s, _ = encoders.read_wav(b)
    check('WAV of %d bits' % bits, r == 44100 and len(s) == 44100 and snr(tone, s) > 30, '%.0f dB' % snr(tone, s))
body = (tone / 32768).astype('<f4').tobytes()
s = encoders.read_wav(b'RIFF' + bytes(4) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 3, 1, 44100, 0, 0, 32) + b'data' + struct.pack('<I', len(body)) + body)[1]
check('WAV of floats', snr(tone, s) > 60)
for rate in (24000, 48000, 22050):
    s, loop = encoders.fit(44100, tone, (4410, 44100), rate, 2)
    want = 10000 * np.sin(2 * np.pi * 1000 * np.arange(rate) / rate)
    check('44100 to %d Hz' % rate, s.shape == (rate, 2) and snr(want[500:-500], s[500:-500, 1]) > 50, loop, '%.0f dB' % snr(want[500:-500], s[500:-500, 1]))

t = Tree(Game(sys.argv[1]))
groups = {}
for node in t.nodes.values():
    for c in node.children() if node.format == 'afs' else [node]:
        if c.format in ('ahx', 'adx'):
            old = c.data() if c.format == 'adx' and c.size < 3e6 else None
            groups.setdefault('ahx' if c.format == 'ahx' else 'music' if old and encoders.repeats(old) else 'adx', []).append(c)
for kind, nodes in groups.items():
    nodes = nodes[::max(1, len(nodes) // {'ahx': 250, 'adx': 12, 'music': 12}[kind])]
    begin, worst, size, bad = time.time(), [], [], []
    for c in nodes:
        old = c.data()
        r, s = (codecs.ahx_decode if kind == 'ahx' else codecs.adx_decode)(old)
        loop = struct.unpack_from('>I', old, 40)[0], struct.unpack_from('>I', old, 48)[0]
        new = encoders.like(old, wav(r, s, loop if kind == 'music' else None))
        q = (codecs.ahx_decode if kind == 'ahx' else codecs.adx_decode)(new)[1]
        k = min(len(s), len(q))
        if s.any():
            worst.append(snr(s[:k], q[:k]))
        size.append(len(new) / len(old))
        ok = old[4:12] == new[4:12] and old[16:20] == new[16:20]
        if kind == 'music':
            at = struct.unpack_from('>IIII', new, 40)
            start = struct.unpack_from('>H', new, 2)[0] + 4
            block = 18 * new[7]
            ok &= encoders.repeats(new) and len(new) % 2048 == 0 and at[1] % 2048 == 0 and at[0] % 32 == at[2] % 32 == 0
            ok &= at[1] == start + at[0] // 32 * block and at[3] == start + at[2] // 32 * block and at[:1] == (loop[0],) and 0 <= loop[1] - at[2] < 32
        else:
            ok &= len(s) == len(q)
        if not ok:
            bad.append(c.path)
    check('%s: %d made again in %.0f s' % (kind, len(nodes), time.time() - begin), not bad and min(worst) > (8 if kind == 'ahx' else 15),
          'SNR %.0f..%.0f, middle %.0f dB, size x%.2f..%.2f' % (min(worst), max(worst), np.median(worst), min(size), max(size)), bad[:4])
print('ERRORS', errors)
