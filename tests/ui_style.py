"""The options Cel shade and Outline of the CCS viewer. ui_style.py game.iso out_folder path [frame]"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402
from ui_smoke_base import errors, node, out, pump, w  # noqa: E402

w.reveal(node(sys.argv[3]))
pump(.5)
v = w.current
v.playing = False
v.frame = int(sys.argv[4]) if len(sys.argv) > 4 else 0
saved = {}
w._remember = lambda **kw: saved.update(kw)
pictures = {}
for cel in (False, True):
    for outline in (False, True):
        v.flags['cel'].set(cel)
        v.flags['outline'].set(outline)
        v.pick_style()
        assert (v.scene.cel, v.scene.outline) == (cel, outline) and saved == {'cel': cel, 'outline': outline, 'effects': v.flags['effects'].get()}
        v.sync()
        t = time.time()
        for _ in range(20):
            v.sync()
        t = (time.time() - t) / 20
        im = v.scene.snapshot(640, 480)
        im.save(os.path.join(out, 'style_%d%d.png' % (cel, outline)))
        pictures[cel, outline] = np.asarray(im.convert('RGB')).astype(int)
        print('cel %d outline %d: %.1f ms, %d pixels changed' % (cel, outline, t * 1000, (
            np.abs(pictures[cel, outline] - pictures[False, False]).max(2) > 8).sum()))
for k in ((True, False), (False, True)):
    if not (np.abs(pictures[k] - pictures[False, False]).max(2) > 8).any():
        errors.append(k)
print('ERRORS', len(errors))
w.destroy()
