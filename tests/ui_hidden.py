"""Only the objects of the animation are shown. ui_hidden.py game.iso out_folder path ..."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_smoke_base import errors, node, out, pump, w  # noqa: E402


class Click:
    y = 0


for path in sys.argv[3:]:
    w.reveal(node(path))
    pump(.4)
    v = w.current
    v.playing = False
    gray = lambda: {int(i) for i in v.meshes.get_children() if v.meshes.item(i)['tags']}  # noqa: E731
    first = v.motions.selection()[0]
    print(path, 'opens with', first if first == 'none' else v.sources[int(first)][1].name)
    for i in ['none'] + [str(k) for k in range(len(v.sources)) if v.motions.exists(str(k))][:3]:
        v.motions.selection_set(i)
        pump(.15)
        off = gray()
        print('   %-14s %d of %d meshes hidden' % (i if i == 'none' else v.sources[int(i)][1].name, len(off), len(v.model.meshes)))
        if off != v.unused() or len(off) == len(v.model.meshes):
            errors.append(i)
        v.scene.snapshot(480, 360).save(os.path.join(out, 'hidden_%s_%s.png' % (path.rsplit('/', 1)[-1], i)))
        for k in (min(off, default=None), min(set(range(len(v.model.meshes))) - off)):  # a click changes it, another returns
            if k is None:
                continue
            v.meshes.identify_row = lambda y, k=k: str(k)
            v.toggle_mesh(Click)
            if gray() != off ^ {k}:
                errors.append(('click', k))
            v.toggle_mesh(Click)
            if gray() != off:
                errors.append(('second click', k))
print('ERRORS', len(errors), errors[:3])
w.destroy()
