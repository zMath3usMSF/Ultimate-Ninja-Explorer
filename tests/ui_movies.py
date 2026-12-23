"""Movies in the window: play, seek, tracks, export, import and save. ui_movies.py game.iso out_folder"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_smoke_base import Game, errors, out, pump, ui, w  # noqa: E402
from une import movies, player  # noqa: E402


class Silent(player.Speaker):
    def __init__(self, rate, samples):
        super().__init__(rate, samples[:0])


player.Video.Speaker = Silent
nodes = sorted((n for n in w.archive.nodes.values() if n.kind == 'movie'), key=lambda n: n.size)
print(len(nodes), 'movies')
n = next((n for n in nodes if len(movies.Movie(n.data()).tracks) > 1), None) if nodes[0].format == 'pmf' else None
n = n or next(n for n in nodes if movies.Movie(n.data()).tracks)
w.reveal(n)
pump(20, lambda: isinstance(w.current, player.Video) and w.current.player)
v = w.current
v.auto.set(True)
v.seek(0, True)
start = time.time()
pump(2)
print(w.info_label.cget('text'))
print('played %.2f s in %.2f, %d pictures' % (v.now, time.time() - start, v.shown), v.clock.cget('text'), 'canvas', v.canvas.winfo_width(), v.canvas.winfo_height(), 'picture', v.image.width(), v.image.height())
assert abs(v.now - 2) < .25 and v.shown > 1.8 * v.movie.fps[0] / v.movie.fps[1] * .8
bars = [b for b in (v.mp4_button, v.wav_button, v.sound_button, v.video_button, v.play_button)]
w.geometry('900x600')
pump(.3)
box = sorted((b.winfo_x(), b.winfo_x() + b.winfo_width()) for b in bars)
assert all(a[1] <= b[0] for a, b in zip(box, box[1:])), box
w.geometry('1320x800')
half = v.movie.seconds / 2
v.seek(half, False)
pump(3, lambda: not v.fresh)
pump(.1)
assert not v.playing and abs(v.position.get() - half) < .05 and not v.fresh
if len(v.movie.tracks) > 1:
    first = v.sound()[1]
    v.track.current(1)
    v.change_track()
    print('second track is different', (first[:len(v.sound()[1])] != v.sound()[1][:len(first)]).mean())
    v.track.current(0)
v.seek(v.movie.seconds - .3, True)
pump(3, lambda: not v.playing)
assert not v.playing and v.play_button.cget('text') == 'Play'
v.toggle()
pump(.4)
assert v.playing and v.now < 1
v.toggle()
# export
mp4, wav = os.path.join(out, 'x.mp4'), os.path.join(out, 'x.wav')
w.ask_save = lambda name, label, ext: wav if ext == '.wav' else mp4
v.save_wav()
v.save_mp4()
pump(60, lambda: 'Saved' in w.status_var.get() and '.mp4' in w.status_var.get())
print(w.status_var.get(), os.path.getsize(wav))
seconds, pictures = v.movie.seconds, v.movie.count
# import a video, with the button
player.filedialog.askopenfilename = lambda **k: mp4
v.load()
assert w.busy_saving and str(w.save_button.cget('state')) == 'disabled'
pump(100, lambda: not w.busy_saving)
print(w.status_var.get())
new = movies.Movie(n.data())
assert n.file.path in w.game.edits and abs(new.count - pictures) <= 1
pump(20, lambda: w.current.player)
# import a sound
other = os.path.join(out, 'y.pmf')
with open(other, 'wb') as f:
    f.write(n.file.original())
player.filedialog.askopenfilename = lambda **k: wav
w.current.load(True)
pump(60, lambda: not w.busy_saving)
print(w.status_var.get())
assert movies.Movie(n.data()).video == new.video
if n.format == 'pmf':
    player.filedialog.askopenfilename = lambda **k: other
    pump(20, lambda: w.current.player)
    w.current.load(True)
    pump(60, lambda: not w.busy_saving)
    print(w.status_var.get())
    assert movies.Movie(n.data()).tracks[0].data[:9999] == movies.Movie(n.file.original()).tracks[0].data[:9999]
# errors
print('expected errors:')
bad = os.path.join(out, 'bad.mp4')
with open(bad, 'wb') as f:
    f.write(b'nothing' * 100)
before, n_errors = n.data(), len(errors)
shown = []
player.messagebox.showerror = lambda *a, **k: shown.append(a[:2])
for sound in (None, 0):
    w.import_movie(n, bad, sound)
    pump(20, lambda: not w.busy_saving)
print(shown)
assert len(shown) == 2 and n.data() == before
got = ui.extract_all(w, [nodes[0]], os.path.join(out, 'z'), True, True, True, True, True)
assert got == (2, 0), got
# save
iso, ok = os.path.join(out, 'new.iso'), []
t = time.time()
w.save_to(iso, ok.append)
pump(280, lambda: ok)
g = Game(iso)
old = w.game
wrong = [p for p, f in g.files.items() if p.lower().endswith(('.pss', '.pmf')) and f.data() != (old.edits[p] if p in old.edits else old.files[p].original())]
print('saved', ok, 'movies that are not right', wrong, '%.0f s' % (time.time() - t))
assert ok == [True] and not wrong
g.close()
os.remove(iso)
w.current.leave()
print('ERRORS', len(errors))
sys.stdout.flush()
os._exit(len(errors))
