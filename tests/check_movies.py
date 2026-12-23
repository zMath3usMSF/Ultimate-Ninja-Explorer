"""Movies of a game: reading, times, decoding, writing them again and conversions. check_movies.py game.iso out_folder [seconds [movies to skip]]"""
import io
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from une import movies as mv  # noqa: E402
from une.game import Game  # noqa: E402

out, limit = sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 30
os.makedirs(out, exist_ok=True)
game, errors = Game(sys.argv[1]), 0


def check(name, good, *more):
    global errors
    errors += not good
    print('ok  ' if good else 'BAD ', name, *more)


def same_sound(a, b):
    """Correlation without delay of two (n, channels)."""
    n = min(len(a), len(b))
    a, b = a[:n, 0].astype(float), b[:n, 0].astype(float)
    return float((a * b).sum() / max(np.sqrt((a * a).sum() * (b * b).sum()), 1))


def avi(path, tones, seconds=4, rate=48000):
    """A video of the computer with one sound for each tone."""
    def chunk(name, *data):
        b = b''.join(data)
        return name + struct.pack('<I', len(b)) + b + bytes(len(b) & 1)

    def group(name, *data):
        return chunk(b'LIST', name, *data)
    fps, body = 25, []
    head = [group(b'strl', chunk(b'strh', struct.pack('<4s4sIHHIIIIIIIIHHHH', b'vids', b'MJPG', 0, 0, 0, 0, 1, fps, 0, seconds * fps, 0, 0, 0, 0, 0, 320, 240)),
                  chunk(b'strf', struct.pack('<IiiHH4sIiiII', 40, 320, 240, 1, 24, b'MJPG', 0, 0, 0, 0, 0)))]
    t = np.arange(seconds * rate) / rate
    for _ in tones:
        head.append(group(b'strl', chunk(b'strh', struct.pack('<4s4sIHHIIIIIIIIHHHH', b'auds', bytes(4), 0, 0, 0, 0, 1, rate, 0, len(t), 0, 0, 2, 0, 0, 0, 0)),
                          chunk(b'strf', struct.pack('<HHIIHH', 1, 1, rate, rate * 2, 2, 16))))
    waves = [(np.sin(2 * np.pi * x * t) * 9000).astype('<i2') for x in tones]
    for i in range(seconds * fps):
        f = io.BytesIO()
        Image.new('RGB', (320, 240), (i * 2 % 256, 90, 160)).save(f, 'JPEG')
        body.append(chunk(b'00dc', f.getvalue()))
        body += [chunk(b'%02dwb' % (k + 1), s[i * rate // fps:(i + 1) * rate // fps].tobytes()) for k, s in enumerate(waves)]
    b = group(b'hdrl', chunk(b'avih', struct.pack('<14I', 1000000 // fps, 0, 0, 0, seconds * fps, 0, len(head), 0, 320, 240, 0, 0, 0, 0)), *head) + group(b'movi', *body)
    with open(path, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', len(b) + 4) + b'AVI ' + b)


def tone(m, i):
    """Strongest frequency of a track."""
    s = m.tracks[i].samples()[m.tracks[i].rate // 2:, 0].astype(float)
    return round(float(np.abs(np.fft.rfft(s * np.hanning(len(s)))).argmax() * m.tracks[i].rate / len(s)))


def count(m):
    p, times = mv.Pictures(m), []
    while (t := p.next()) is not None:
        times.append(t)
    return len(times), float(np.abs(np.diff(times) - m.fps[1] / m.fps[0]).max()) if len(times) > 1 else 0


files = sorted((f for n, f in game.files.items() if n.lower().endswith(('.pss', '.pmf'))), key=lambda f: f.stored)
began, done, bad = time.time(), 0, []
for f in files[int(sys.argv[4]) if len(sys.argv) > 4 else 0:]:
    if time.time() - began > limit:
        break
    m = mv.Movie(f.data())
    if m.kind == 'pss':
        new = mv.write_pss(m, m.video, m.at, m.pts, m.dts, m.tracks[0].samples() if m.tracks else None)
    else:
        new = mv.write_pmf(m, m.videos, [t.data for t in m.tracks])
    k = mv.Movie(new)
    n, wrong = count(k)
    good = not m.jumps and not k.jumps and k.videos == m.videos and n == m.count and wrong < .002 and \
        len(k.tracks) == len(m.tracks) and all(a.start == b.start and a.data == b.data[:len(a.data)] and not any(b.data[len(a.data):])
                                               for a, b in zip(m.tracks, k.tracks)) and abs(len(new) - len(m.raw)) <= max(len(m.raw) // 50, 20000)
    done += 1
    if not good:
        bad.append((f.path, m.jumps, k.jumps, n, m.count, wrong, len(new) - len(m.raw)))
check('written again and decoded', not bad, done, 'of', len(files), bad[:4])

with_sound = [f for f in files if mv.Movie(f.data()).tracks][:1] if files else []
for f in with_sound:
    m = mv.Movie(f.data())
    t = m.tracks[0]
    mp4 = os.path.join(out, 'a.mp4')
    mv.export_mp4(m, mp4)
    _, size, seconds = (r := mv._open(mp4))
    mv._dll().mv_close(mv._P(r[0]))
    check('MP4', abs(seconds - max(m.seconds, len(t.samples()) / t.rate)) < .15 and abs(size[2] / 1000 - m.aspect) < .02, f.path, '%.2f s of %.2f' % (seconds, m.seconds))
    skip = round((m.start - t.start) * t.rate / 90000)
    mine, theirs = t.samples()[skip:], mv.read_sound(mp4, t.rate, t.channels)
    check('sound of the MP4', same_sound(mine, theirs) > .98 or not mine.any(), round(same_sound(mine, theirs), 4))
    k = mv.Movie(mv.import_video(m, mp4))
    n, wrong = count(k)
    a, b = mv.Pictures(m), mv.Pictures(k)
    worst = 0
    for i in range(min(m.count, k.count, 200)):
        a.next(), b.next()
        if not i % 10:
            worst = max(worst, float(np.abs(a.picture().astype(int) - b.picture()).mean()))
    check('imported video', abs(k.count - m.count) <= 1 and n == k.count and not k.jumps and wrong < .002 and k.describe().split(' fps')[0].split('s, ')[1] ==
          m.describe().split(' fps')[0].split('s, ')[1] and worst < 12, k.describe(), 'difference %.1f' % worst)
    if m.kind == 'pss':
        check('imported sound', same_sound(k.tracks[0].samples(), t.samples()) > .98 or not mine.any())
        s = mv.Movie(mv.import_sound(m, mp4))
        check('only the sound', s.video == m.video and (same_sound(s.tracks[0].samples(), t.samples()) > .98 or not mine.any()))
    else:
        n = min(len(k.tracks[0].data), len(t.data))
        check('imported sound', same_sound(k.tracks[0].samples(), t.samples()) > .95 or not mine.any(), round(same_sound(k.tracks[0].samples(), t.samples()), 3))
        s = mv.Movie(mv.import_sound(m, mp4))
        check('only the sound, of a MP4', s.video == m.video and s.tracks[0].start == t.start and (same_sound(s.tracks[0].samples(), t.samples()) > .95 or not mine.any()))
        other = os.path.join(out, 'b.pmf')
        with open(other, 'wb') as h:
            h.write(m.raw)
        s = mv.Movie(mv.import_sound(m, other))
        check('only the sound, of a PMF', s.video == m.video and s.tracks[0].data[:n - t.block * 2] == t.data[:n - t.block * 2])
    avi(os.path.join(out, 'two.avi'), (440, 1000))
    s = mv.Movie(mv.import_sound(m, os.path.join(out, 'two.avi')))
    check('sound of an AVI of 48000 Hz', abs(tone(s, 0) - 440) < 3 and s.video == m.video, tone(s, 0))
    avi(os.path.join(out, 'none.avi'), ())
    s = mv.Movie(mv.import_video(m, os.path.join(out, 'none.avi')))
    check('a video without sound keeps the old one', same_sound(s.tracks[0].samples(), t.samples()) > .999 or not mine.any(), s.describe())
for f in files:
    if f.head(4) == b'PSMF' and len(mv.Movie(f.data()).tracks) == 2 and f.head(0x82)[0x81] == 3:
        s = mv.Movie(mv.import_video(mv.Movie(f.data()), os.path.join(out, 'two.avi')))
        check('two sounds in two tracks', [abs(tone(s, i) - x) < 3 for i, x in enumerate((440, 1000))] == [True, True], f.path, tone(s, 0), tone(s, 1), s.describe())
        break
for name, content in (('empty', b''), ('text', b'this is not a video' * 99), ('half', files[0].data()[:5000])):
    p = os.path.join(out, name)
    with open(p, 'wb') as h:
        h.write(content)
    try:
        mv.import_video(mv.Movie(files[0].data()), p)
        check(name + ' file', name == 'half')
    except ValueError as e:
        check(name + ' file', True, e)
for f in files:
    if m.kind == 'pmf' and f.head(0x82)[0x81] > 3:  # with two videos: the other one stays
        m = mv.Movie(f.data())
        k = mv.Movie(mv.import_video(m.view(1), os.path.join(out, 'two.avi')))
        check('one of the %d videos' % len(m.views), len(k.views) == len(m.views) and k.videos[0] == m.videos[0] and k.view(1).count < m.count and
              k.tracks[0].data[:9999] == m.tracks[0].data[:9999] and abs(tone(k, 1) - 440) < 3, f.path, k.describe())
        break
print('ERRORS', errors)
