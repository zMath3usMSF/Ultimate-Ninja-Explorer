"""WAV to the .at3 sounds of a PSP game: length, delay, loop and quality. check_at3.py game.iso (Heroes 2 or 3) [how many]"""
import io
import os
import struct
import sys
import time
import wave

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import numpy as np  # noqa: E402
from une import encoders, movies  # noqa: E402
from une.game import Game  # noqa: E402

errors = 0


def check(name, ok, *notes):
    global errors
    errors += not ok
    print('ok  ' if ok else 'BAD ', name, *notes)


def wav(rate, s):
    f = io.BytesIO()
    with wave.open(f, 'wb') as w:
        w.setparams((s.shape[1], 2, rate, 0, 'NONE', ''))
        w.writeframes(s.astype('<i2').tobytes())
    return f.getvalue()


def snr(a, b):
    a, b = a.astype(float), b.astype(float)
    return 10 * np.log10(max((a ** 2).sum(), 1) / max(((a - b) ** 2).sum(), 1))


g = Game(sys.argv[1])
files = sorted((f for p, f in g.files.items() if p.lower().endswith('.at3')), key=lambda f: f.path)
many = int(sys.argv[2]) if len(sys.argv) > 2 else 40
kinds = {}
for f in files[::max(len(files) // many, 1)] + files[-3:]:
    old = f.data()
    a = encoders.At3(old)
    kinds.setdefault((a.channels, a.block, a.repeats), []).append((f, old, a))
for kind, group in kinds.items():
    low, late, spent, seconds = [], 0, 0, 0
    for f, old, a in group:
        rate, s = movies.at3_samples(old)
        if a.repeats and len(s) > 44100 * 30:
            s = s[:44100 * 30]
        t = time.time()
        new = encoders.like(old, wav(rate, s))
        spent += time.time() - t
        seconds += len(s) / rate
        b = encoders.At3(new)
        _, back = movies.at3_samples(new)
        same = (b.channels, b.rate, b.block, b.offset, b.repeats, [c[0] for c in b.chunks]) == (a.channels, a.rate, a.block, a.offset, a.repeats, [c[0] for c in a.chunks])
        fits = len(b.frames) // b.block == -(-(len(s) + a.lead) // 2048) and len(back) == len(s) == b.count and struct.unpack_from('<I', new, 4)[0] == len(new) - 8
        if a.repeats:
            fits &= struct.unpack_from('<II', dict(b.chunks)[b'smpl'], 44) == (a.offset, a.offset + len(s) - 1)
        if not same or not fits:
            late += 1
            print('    ', f.path, same, fits, len(back), len(s))
        if len(s) > 4000 and s.astype(float).std() > 50:
            low.append((round(snr(s, back), 1), f.path.rsplit('/', 1)[-1]))
    low.sort()
    check('%d channels, %d bytes, repeats %s: %d sounds' % (*kind, len(group)), not late and (not low or low[len(low) // 2][0] > 8),
          'SNR worst', low[:3], 'middle', low[len(low) // 2][0] if low else None, 'x%.0f real time' % (seconds / max(spent, .001)))
f, old, a = max((x for v in kinds.values() for x in v), key=lambda x: x[2].channels)
t = np.arange(48000 * 2) / 48000
one = (np.sin(t * 2764.6) * 9000)[:, None]
r, back = movies.at3_samples(encoders.like(old, wav(48000, one)))
want = np.sin(np.arange(len(back)) / r * 2764.6) * 9000
check('48000 Hz mono to %d Hz stereo' % r, back.shape == (r * 2, 2) and snr(np.stack([want, want], 1), back) > 20, round(snr(np.stack([want, want], 1), back), 1))
for name, b in (('empty', b''), ('text', b'nothing' * 50), ('no sound', wav(44100, np.zeros((0, 1))))):
    try:
        encoders.like(old, b)
        check(name, False)
    except ValueError as e:
        check(name, True, e)
print('ERRORS', errors)
