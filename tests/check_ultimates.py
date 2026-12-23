"""The scripts of STRMCMN on every ultimate attack. check_ultimates.py game.iso part parts
Says which objects have no texture, what of the script was not found and what is slow, and hangs the things of every
character that has them."""
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from une import scene, tree, ultimate  # noqa: E402
from une.game import Game  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')
g = Game(sys.argv[1])
part, parts = int(sys.argv[2]), int(sys.argv[3])
L = tree.Tree(g).library
s = L.scripts()
if not s:
    print(g.code, 'does not read the scripts')
    sys.exit()
bad, plain, slow, copies, done = [], {}, [], 0, 0


def play(m, frames=(0, .3, .6, .99)):
    c = m.files[0]
    a = max(c.animations, key=lambda a: a.frames)
    b = scene.Baked(m, a, L.skeleton(m))
    for f in frames:
        w = m.world(*b.pose(f * b.frames))
        if not np.isfinite(w).all():
            bad.append((c.name, 'numbers'))
    return b


for name, u in sorted(s.ultimates.items())[part::parts]:
    if name not in L.names:
        bad.append((name, 'no file'))
        continue
    t = time.time()
    m, _ = L.model(L.names[name][0], tree.DUMMY)
    b = play(m)
    if time.time() - t > 4:
        slow.append((name, round(time.time() - t, 1)))
    copies += len({q.copy for q in m.meshes if q.copy})
    none = set()
    for q in m.meshes:
        x = m.materials[q.material]
        if x.texture < 0 and not q.dummy and x.blend != 'negative' and b.shows(q.group, 0):
            f, k = q.model[0], q.mesh.material
            wants = f.materials[k][0] if k in f.materials else k  # some are only a color: they do not name anything
            if 0 < wants < len(f.names) and f.names[wants]:
                none.add((m.names[x.effect_group - 10], f.names[wants], f.path(wants)))
    if none:
        plain[name] = sorted(none)[:5]
    for f, p, o in u.palettes:
        if o.startswith('obj_') and not any(q for q in m.meshes if m.find(m.files[0], next((i for i, n in enumerate(m.files[0].names) if n.lower() == o), 0)) == m.materials[q.material].effect_group - 10):
            bad.append((name, o))
    if len(u.pictures) != len(m.changes) or bool(u.negatives) != bool(m.negatives):
        bad.append((name, 'script', len(u.pictures), len(m.changes), len(u.negatives), len(m.negatives)))
    done += 1
hung = {}  # character and body -> joints that the script adds
for who in sorted(s.attached)[part::parts]:
    for kind, file, move in (('1', 'd06_10', None), ('2', '2guwcha0', 'pguwcha02')):  # scenes with an opponent
        key = L.names.get(kind + who + 'bod1')
        if key and s.attached[who][kind]:
            m, _ = L.model(L.names[file][0], key[0])
            a = next((a for a in m.files[0].animations if a.name == move), None) or max(m.files[0].animations, key=lambda a: a.frames)
            things, m.attached = m.attached, ()
            before = scene.Baked(m, a, L.skeleton(m))
            m.attached = things
            after = scene.Baked(m, a, L.skeleton(m))
            hung[who + kind] = len(set(after.joints.tolist()) - set(before.joints.tolist()))
            if not hung[who + kind] and any(k != ultimate.MODEL for k, *_ in s.attached[who][kind]):
                bad.append((who + kind, 'nothing hangs'))
print(g.title, 'part', part, 'scenes', done, 'copies', copies, 'bad', len(bad), bad[:12], 'slow', slow, 'hung', hung)
for k, v in plain.items():
    print('  no texture', k, v)
