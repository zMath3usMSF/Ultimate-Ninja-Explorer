"""Search, play, export and change the voices of the packs. ui_voices.py game.iso out_folder (Ultimate Ninja 5 or Accel 2)"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_smoke_base import Game, errors, node, out, pump, ui, w  # noqa: E402
from une.tree import Tree  # noqa: E402

PACK = 'DATA/PLVOICE.AFS/PL01a.afs'
w.search.set('pl01_00')
w.run_search()
print('search:', w.status_var.get())
w.clear_search()
a, b = node(PACK).children()[:2]
w.reveal(a)
pump(.4)
v = w.current
print(type(v).__name__, w.info_label.cget('text'), v.samples.shape)
voice = os.path.join(out, 'voice.ahx')
with open(voice, 'wb') as f:
    f.write(b.data() + bytes(20000))  # another size, so the rest of the pack moves
print('extract', ui.extract_all(w, [node(PACK)], os.path.join(out, 'x'), True, True, True, True))
new = b.data() + bytes(20000)
assert w.replace_with(a, voice)
pump(.3)
assert node(PACK).children()[0].data() == new and w.game.changed
w.search.set('pl01_000')
w.run_search()
print('search after:', w.status_var.get())
w.clear_search()
import wave  # noqa: E402

import numpy as np  # noqa: E402
from une import codecs  # noqa: E402


def wav(name, rate, channels, seconds):
    t = np.arange(int(rate * seconds)) / rate
    s = np.stack([9000 * np.sin(2 * np.pi * (440 + 200 * c) * t) for c in range(channels)], 1).astype('<i2')
    with wave.open(os.path.join(out, name), 'wb') as f:
        f.setparams((channels, 2, rate, 0, 'NONE', ''))
        f.writeframes(s.tobytes())
    return os.path.join(out, name)


a = node(PACK).children()[0]
assert w.replace_with(a, wav('a.wav', 44100, 2, 1.5))
a = node(PACK).children()[0]
new = a.data()
rate, s = codecs.ahx_decode(new)
top = np.abs(np.fft.rfft(s[:, 0])).argmax() * rate / len(s)
print('WAV to AHX: %d Hz, %d samples, tone %.0f Hz' % (rate, len(s), top))
assert rate == 24000 and len(s) == 36000
w.reveal(a)
pump(.3)
print(w.info_label.cget('text'))
music = node('DATA/STREAM.AFS').children()[0]
old_music = music.data()
assert w.replace_with(music, wav('m.wav', 48000, 2, 3))
music_path, m = music.path, node('DATA/STREAM.AFS').children()[0].data()
print('WAV to ADX:', m[4:12].hex(' '), 'was', old_music[4:12].hex(' '), codecs.adx_decode(m)[1].shape)
assert m[4:12] == old_music[4:12]
n = len(errors)
with open(os.path.join(out, 'bad.wav'), 'wb') as f:
    f.write(b'RIFF\0\0\0\0WAVEfmt ')
assert not w.replace_with(a, os.path.join(out, 'bad.wav')) and len(errors) == n + 1
errors.pop()
done, target = [], os.path.join(out, 'voices.iso')
w.save_to(target, done.append)
pump(120, lambda: done)
old, now = Tree(Game(sys.argv[1])), Tree(Game(target))
bad = [p for p, n in old.nodes.items() if p not in (PACK, music_path) and n.format != 'ccsf' and n.file.stored < 3e6 and now.nodes[p].file.raw() != n.file.raw()]
one, two = old.nodes[PACK].children(), now.nodes[PACK].children()
assert [c.name for c in one] == [c.name for c in two] and two[0].data() == new
assert all(x.data() == y.data() for x, y in zip(one[1:], two[1:]))
assert now.nodes[music_path].data() == m
p = now.nodes[PACK].pack()
head = p.data[4:4 + 4 * len(p.entries)]
assert all(p.data[p.names_at + 48 * i + 44:p.names_at + 48 * i + 48] == head[4 * i:4 * i + 4] for i in range(len(p.entries)))
print('saved and opened again', done, 'other files that changed', bad[:3])
old.close()
now.close()
os.remove(target)
print('ERRORS', len(errors) + len(bad))
w.destroy()
