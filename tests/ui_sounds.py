"""Banks of SNDDATA.BIN in the window: play, export, import and save. ui_sounds.py game.iso out_folder"""
import os
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_smoke_base import Game, errors, node, out, pump, ui, w  # noqa: E402
import numpy as np  # noqa: E402
from une import soundbanks as sb  # noqa: E402

SND = 'DATA/SNDDATA.BIN'
started = time.time()


def wav(name, rate, seconds):
    s = (9000 * np.sin(2 * np.pi * 440 * np.arange(int(rate * seconds)) / rate)).astype('<i2')
    path = os.path.join(out, name)
    with wave.open(path, 'wb') as f:
        f.setparams((1, 2, rate, 0, 'NONE', ''))
        f.writeframes(s.tobytes())
    return path


def tone(rate, s):
    return np.abs(np.fft.rfft(s[:, 0].astype(float))).argmax() * rate / len(s)


banks = node(SND).children()
print([b.title for b in banks[:12]], len(banks))
assert w._popup and any('Naruto' in b.label for b in banks)
w.search.set('bank 05/003')
w.run_search()
print('search:', w.status_var.get())
w.clear_search()
who = next(b for b in banks if b.label.startswith('Naruto'))
a = who.children()[2]
w.reveal(a)
pump(.3)
v = w.current
print(w.info_label.cget('text'), v.import_button.cget('text'), str(v.import_button.cget('state')))
x = v.import_button
assert x.winfo_ismapped() and x.winfo_x() > v.label.winfo_x() and str(x.cget('state')) == 'normal'

# the button, with the dialog already answered
path = wav('effect.wav', 44100, 4)
ui.filedialog.askopenfilename = lambda **k: path
x.invoke()
pump(.4)
a = v.node
print('imported:', a.path, w.info_label.cget('text'), '%.0f Hz' % tone(v.rate, v.samples), '|', w.status_var.get())
assert a.path.endswith('002.vag') and abs(tone(v.rate, v.samples) - 440) < 2 and abs(len(v.samples) / v.rate - 4) < .02
vag = os.path.join(out, 'own.vag')
with open(vag, 'wb') as f:
    f.write(node(SND).children()[who.number].children()[3].data())
b = node(SND).children()[who.number].children()[1]
assert w.replace_with(b, vag)
assert node(SND).children()[who.number].children()[1].data()[48:] == node(SND).children()[who.number].children()[3].data()[48:]

# a sample that repeats keeps its tone and its loop
loops = [(n, s) for n, b in enumerate(node(SND).children()) for s in b.bank.samples if s.loops]
n, s = loops[0]
c = node(SND).children()[n].children()
c = next(q for q in c if q.format == 'vag' and q.key == s.index)
assert w.replace_with(c, wav('loop.wav', 32000, 1))
c = next(q for q in node(SND).children()[n].children() if q.format == 'vag' and q.key == s.index)
rate, y = ui.sound(c)
print('loop: %d Hz, tone %.0f Hz, starts at %s' % (rate, tone(rate, y), sb.loop_start(c.data()[48:])))
assert abs(tone(rate, y) - 440) < 2 and sb.loop_start(c.data()[48:]) is not None

music = [q for b in node(SND).children() if b.bank.music for q in b.children()[:1]]
midi = None
if music:
    m = music[1]
    w.reveal(m)
    pump(60, lambda: getattr(w.current, 'samples', None) is not None)
    print('music:', m.path, w.info_label.cget('text'), w.current.import_button.cget('text'))
    assert w.current.midi_button.winfo_ismapped()
    midi = os.path.join(out, 'other.mid')
    with open(midi, 'wb') as f:
        f.write(music[2].data())
    assert w.replace_with(m, midi)
    bad = os.path.join(out, 'bad.mid')
    with open(bad, 'wb') as f:
        f.write(b'MThd nothing')
    n = len(errors)
    assert not w.replace_with(node(SND).children()[m.parent.number].children()[0], bad) and len(errors) == n + 1
    errors.pop()
# too much audio: a warning now, and a question when saving
number = who.number
before = node(SND).memory_text(number)
print('memory:', before)
assert before[1]
snd = node(SND)
keep = w.game.edits[snd.file.path]
free = snd.memory.worst(number).free
s = snd.children()[number].children()[0]
rate = ui.sound(s)[0]
fitting = (free // 2 + s.size - 64) // 16 * 28 / rate  # the same character can be on both sides
assert w.replace_with(s, wav('fits.wav', rate, fitting))
print('nearly full:', node(SND).memory_text(number))
assert node(SND).memory_text(number)[1] and w.sounds_fit()
seen = []
ui.messagebox.showwarning = lambda *a, **k: seen.append(a)
assert w.replace_with(node(SND).children()[number].children()[0], wav('big.wav', rate, fitting + 60000 / 16 * 28 / rate))
print('too much:', seen)
ui.messagebox.askyesno = lambda *a, **k: False
assert len(seen) == 1 and not w.sounds_fit() and not node(SND).memory_text(number)[1]
w.reveal(node(SND).children()[number])
pump(.3)
assert 'DOES NOT FIT' in w.info_label.cget('text')
ui.messagebox.askyesno = lambda *a, **k: True
w.game.replace(snd.file.path, keep)
w.changed(node(SND))
assert w.sounds_fit() and node(SND).memory_text(number) == before
unused = min(snd.memory.unused)
print(node(SND).memory_text(unused))

got = ui.extract_all(w, [node(SND).children()[who.number]] + ([node(SND).children()[music[3].parent.number]] if music else []), os.path.join(out, 'x'), True, True, True, True)
print('extracted', got, sorted(os.listdir(os.path.join(out, 'x')))[:4])
assert got[1] == 0

done, target = [], os.path.join(out, 'sounds.iso')
w.save_to(target, done.append)
pump(120, lambda: done)
old, now = Game(sys.argv[1]), Game(target)
program = old.iso.find(old.code).path
bad = [p for p, f in old.files.items() if f.home is None and p not in (SND, program) and f.stored < 5e7 and f.raw() != now.files[p].raw()]
new = now.files[SND].data()
lost = [hex(x.at) for x, y in zip(sb.read(old.files[SND].data()), sb.read(new)) if sb._rows(old.files[program].data(), x.row()) and not sb._rows(now.files[program].data(), y.row())]
assert new == node(SND).data()
print('saved %s, SNDDATA %d -> %d, table %s, other files that changed %s, %.0f s' % (done, len(old.files[SND].data()), len(new), lost or 'ok', bad, time.time() - started))
old.close()
now.close()
os.remove(target)
print('ERRORS', len(errors) + len(bad) + len(lost))
w.destroy()
