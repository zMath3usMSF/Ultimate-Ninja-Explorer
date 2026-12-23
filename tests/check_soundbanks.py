"""Sound banks of SNDDATA.BIN: reading, writing, table of the executable and music. check_soundbanks.py game.iso"""
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import numpy as np  # noqa: E402
from une import codecs, soundbanks as sb  # noqa: E402
from une.game import Game  # noqa: E402

errors = 0


def check(name, ok, *notes):
    global errors
    errors += not ok
    print('ok  ' if ok else 'BAD ', name, *notes)


def snr(a, b):
    a, b = a.astype(float), b.astype(float)
    return 10 * np.log10(max((a ** 2).mean(), 1e-9) / max(((a - b) ** 2).mean(), 1e-9))


g = Game(sys.argv[1])
b = next(f for f in g.files.values() if f.name.upper() == 'SNDDATA.BIN').data()
elf = g.files[g.iso.find(g.code).path].data()
banks = sb.read(b)
songs = [(n, k, b[p:p + size]) for n, x in enumerate(banks) for k, (p, size) in enumerate(x.music)]
missing = [hex(x.at) for x in banks if not sb._rows(elf, x.row())]
check('%s: %d banks, %d samples, %d musics' % (g.title, len(banks), sum(len(x.samples) for x in banks), len(songs)), len(missing) < 6, 'not in the table:', missing)
check('writing without changes is identical', sb.rebuild(b) == b)
check('table without changes', sb.sync(b, b, elf) is None)
print('     fighters', sb.fighters(elf, banks))

bad = [(n, k) for n, k, s in songs if sb.write_music(*sb.read_music(s)) != s]
check('music written again', not bad, bad)
bad = [(n, k) for n, k, s in songs if sb.read_music(sb.from_midi(sb.to_midi(s))) != (sb.read_music(s)[0], [e for e in sb.read_music(s)[1]])]
check('music to MIDI and back', not bad, bad)

# samples made again
rows = [(x, s) for x in banks for s in x.samples if s.size > 64]
worst, wrong, t = [], [], time.time()
for x, s in rows[::max(1, len(rows) // 400)]:
    data = b[x.body + s.at:x.body + s.at + s.size]
    pcm, loop = sb.decode(data), sb.loop_start(data)
    if (loop is not None) != s.loops:
        wrong.append((hex(x.at), s.index, loop, s.loops))
    if not pcm.any():
        continue
    new = sb.encode(pcm[28:], None if loop is None else loop - 28)
    q = sb.decode(new)
    worst.append(snr(pcm[:len(q)], q[:len(pcm)]))
    if abs(len(new) - len(data)) > 0:
        wrong.append((hex(x.at), s.index, len(new), len(data)))
check('samples made again in %.0f s' % (time.time() - t), min(worst) > 15 and not wrong, 'SNR %.0f..%.0f dB, middle %.0f' % (min(worst), max(worst), np.median(worst)), wrong[:3])
x, s = max(rows, key=lambda r: r[1].size if r[1].size < 30000 else 0)
data = b[x.body + s.at:x.body + s.at + s.size]
dll, one, two = codecs._dll, sb.decode(data), sb.encode(sb.decode(data)[28:])
codecs._dll = None
p1, p2 = sb.decode(data), sb.encode(one[28:])
codecs._dll = dll
check('Python version', (p1 == one).all() and len(p2) == len(two) and snr(one[:len(sb.decode(p2))], sb.decode(p2)[:len(one)]) > 15,
      '%.0f dB, C %.0f dB' % tuple(snr(one[:k], sb.decode(z)[:k]) for z in (p2, two) for k in [min(len(one), len(two) // 16 * 28 - 28)]))

# a bank that grows, one that gets smaller, and a longer music: everything else stays the same
big, small = 1, next(i for i, x in enumerate(banks) if not x.music and i > 3 and len(x.samples) > 5)
tone = 9000 * np.sin(np.arange(200000) / 9)
edit = {(big, banks[big].samples[3].index): (sb.encode(tone), None), (small, banks[small].samples[2].index): (sb.encode(tone[:300]), 11025)}
music = {}
if songs:
    n, k, s = songs[2]
    d, ev = sb.read_music(s)
    music[n, k] = sb.write_music(d, ev[:-1] + [(ev[-1][0] + 240 * i, bytes((0x90, 60, 100))) for i in range(500)] + [(ev[-1][0] + 240 * 500, b'\xff\x2f')])
new = sb.rebuild(b, edit, music)
after = sb.read(new)
same = [(i, s.index) for i, (x, y) in enumerate(zip(banks, after)) for s, q in zip(x.samples, y.samples)
        if (i, s.index) not in edit and x.b[x.body + s.at:x.body + s.at + s.size] != y.b[y.body + q.at:y.body + q.at + q.size]]
check('changed banks', not same and len(after) == len(banks), 'moved', sum(x.at != y.at for x, y in zip(banks, after)), 'size', len(b), '->', len(new), same[:3])
fixed = sb.sync(b, new, elf)
lost = [hex(y.at) for x, y in zip(banks, after) if sb._rows(elf, x.row()) and not sb._rows(fixed, y.row())]
words = sum(fixed[i:i + 4] != elf[i:i + 4] for i in range(0, len(elf), 4))
places = {p + 4 * k for x in banks for p in sb._rows(elf, x.row()) for k in range(len(x.row()))}
check('table of the executable', not lost and all(i in places for i in range(0, len(elf) - 3, 4) if fixed[i:i + 4] != elf[i:i + 4]) and len(fixed) == len(elf), words, 'numbers changed', lost)
back = sb.sync(new, b, fixed)
check('and back to the original', back == elf)

t = time.time()
for n, k, s in songs[:3]:
    q = sb.play(banks[n], s)
    check('music %d.%d played' % (n, k), np.abs(q).max() > 3000 and len(q) > 48000, '%.0f s of sound' % (len(q) / 48000), '%.1f s' % (time.time() - t))
g.close()
print('ERRORS', errors)
