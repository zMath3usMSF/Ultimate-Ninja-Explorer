"""Draw CCS files to PNG, without a window. render.py game.iso out_folder file[@animation[@frame[@cam[@opponent[@options]]]]] ...
options: c1 or c2 (other clothes), nofx (without the screen effects), still (the opponent is not moved)"""
import ctypes
import os
import re
import sys
import time
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from impact import glview  # noqa: E402
from une import ccs, scene, tree  # noqa: E402
from une.game import Game  # noqa: E402

root = tk.Tk()
root.geometry('64x64+6000+100')
root.update()
view = glview.Scene(glview.Context(root.winfo_id()))
g = Game(sys.argv[1])
library = tree.Tree(g).library
index = {}
for p in g.files:
    if p.lower().endswith('.ccs'):
        index.setdefault(p.rsplit('/', 1)[-1].rsplit('.', 1)[0].lower(), []).append(p)
for job in sys.argv[3:]:
    name, anim, frame, cam, rival, how = (job.split('@') + [''] * 5)[:6]
    path = next(p for p in g.files if p.lower().endswith(name.lower() + '.ccs'))
    t = time.time()
    c = ccs.Ccs(g.files[path].data())
    more = scene.companions(path, c, index, lambda p: ccs.Ccs(g.files[p].data()))
    m, _ = library.model(path, tree.DUMMY if rival == 'dummy' else index[rival][0] if rival else None)
    c = m.files[0]  # the objects are found by the file that they come from
    common = next((index[k][0] for k in ('2cmnbod1',) if k in index), None)
    skeleton = ccs.Ccs(g.files[common].data()) if common else None
    for i, look in enumerate(m.looks()):
        if how[:1] == 'c' and len(look) > 2:
            m.set_palette(i, look[1 + ('c2' in how)])
    view.set_model(m, m.images())
    view.effects = 'nofx' not in how
    if how == 'still':
        m.offsets = None
    view.game_camera, view.game_ratio = None, 16 / 9 if g.console == 'PSP' else 4 / 3
    view.cull = False
    view.cel = view.outline = 'PLAIN' not in os.environ
    note = ''
    if anim:
        a = next((a for a in c.animations if anim in a.name.lower()), None) or max(c.animations, key=lambda a: a.frames)
        b = scene.Baked(m, a, skeleton)
        f = int(frame or b.frames // 2) % b.frames
        view.items[0].update(baked=b, frame=f)
        view.fit()
        if cam and b.cameras:
            view.game_camera = b.camera(next(iter(b.cameras)), f)
        note = '%s %d frames, %d joints, cams %s, parents %s' % (a.name, b.frames, len(b.joints), list(b.cameras)[:3], b.level is not None)
    print(path, 'with', [p.rsplit('/', 1)[-1] for p, _ in more], m.stats(), note, m.problems[:2], '%.1fs' % (time.time() - t))
    view.snapshot(640, 480).save(os.path.join(sys.argv[2], re.sub(r'\W', '_', job) + '.png'))
