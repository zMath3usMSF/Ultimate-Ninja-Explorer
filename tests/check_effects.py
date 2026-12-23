"""Other clothes, place of the opponent and screen effects of every ultimate attack. check_effects.py game.iso part parts
Draws some frames with the effects and without them, and says the OpenGL errors, the pictures that do not change and what is slow."""
import os
import sys
import time
import tkinter as tk

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from impact import glview  # noqa: E402
from une import scene, tree  # noqa: E402
from une.game import Game  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')
g = Game(sys.argv[1])
part, parts = int(sys.argv[2]), int(sys.argv[3])
L = tree.Tree(g).library
s = L.scripts()
if not s:
    print(g.code, 'does not read the scripts')
    sys.exit()
root = tk.Tk()
root.geometry('64x64+6000+100')
root.update()
view = glview.Scene(glview.Context(root.winfo_id()))
view.cull, view.cel, view.outline = False, True, True
bad, same, plain, still, times, done = [], [], [], [], [[], []], 0
rival = L.names['1kswbod1'][0]


def image(on):
    view.effects = on
    t = time.time()
    out = np.asarray(view.snapshot(320, 240)).astype(int)
    times[on].append(time.time() - t)
    return out


for name in [n for n in sorted(s.ultimates) if n in L.names][part::parts]:
    m, _ = L.model(L.names[name][0], rival)
    a = max(m.files[0].animations, key=lambda a: a.frames)
    b = scene.Baked(m, a, L.skeleton(m))
    if not m.offsets or not m.filters:
        plain.append((name, bool(m.offsets), bool(m.filters)))
    if m.offsets and 'trall' in m.tokens().get(m.opponent, {}):
        kept, m.offsets = m.offsets, None
        move = np.abs(b.pos - scene.Baked(m, a, L.skeleton(m)).pos).max()
        m.offsets = kept
        if move < 1 and np.abs(np.array(kept.of('ksw', b.frames))).max() >= 1:
            still.append(name)
    looks = [x for x in m.looks() if len(x) > 1]
    if not looks:
        bad.append((name, 'no other clothes'))
    before = m.images()
    for i, x in enumerate(m.looks()):
        if len(x) > 1:
            m.set_palette(i, x[1])
    if looks and not any((np.asarray(p) != np.asarray(before[k])).any() for k, p in m.images().items()):
        bad.append((name, 'the clothes do not change'))
    view.set_model(m, before)
    changed = 0
    for k in range(5):
        f = int((k + .5) * b.frames / 5)
        view.items[0].update(baked=b, frame=f)
        view.game_camera = b.camera(next(iter(b.cameras)), f) if b.cameras else None
        off, on = image(False), image(True)
        changed += np.abs(on - off).mean() > .3
        e = glview.gl.glGetError()
        if e:
            bad.append((name, f, hex(e)))
    if m.filters and not changed:
        same.append(name)
    done += 1
print(g.title, 'part', part, 'scenes', done, 'bad', len(bad), bad[:8], 'without effect', same, 'without script', plain, 'not moved', still,
      'ms %.0f -> %.0f' % tuple(1000 * float(np.median(t)) for t in times))
