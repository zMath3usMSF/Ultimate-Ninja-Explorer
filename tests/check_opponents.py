"""Every animation of the files with an opponent, with the dummy and with a character, at several frames.
check_opponents.py game.iso part parts   (the parts can run at the same time)"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import numpy as np  # noqa: E402
from une import scene, tree  # noqa: E402
from une.game import Game  # noqa: E402

g = Game(sys.argv[1])
lib = tree.Tree(g).library
part, parts = int(sys.argv[2]), int(sys.argv[3])
keys = []
for k in list(lib.files)[part::parts]:
    try:
        c = lib.load(k)
    except ValueError:
        continue
    if scene.opponent_kind(c) and not scene.is_character(c):
        keys.append(k)
t, bad, files, count, seen, hidden = time.time(), [], 0, 0, 0, []
for k in keys:
    if time.time() - t > 75:
        break
    files += 1
    kind = scene.opponent_kind(lib.load(k))
    for rival in (tree.DUMMY, next(iter(lib.fighters(kind).values()), None)):
        m, _ = lib.model(k, rival)
        for a in m.files[0].animations:
            try:
                b = scene.Baked(m, a, lib.skeleton(m))
                for f in {0, b.frames // 2, b.frames - 1}:
                    world = m.world(*b.pose(f))
                    for q in m.meshes:
                        if b.shows(q.group, f) and not np.isfinite(m.skin(q, world, True)[0]).all():
                            raise ValueError('not finite: ' + q.name)
                count += 1
                if rival == tree.DUMMY:
                    hit = scene.cast(a.ccs)[0].get(a, (0, False))[1]
                    shown = any(q.dummy and b.shows(q.group, 0) for q in m.meshes)
                    seen += shown
                    if hit and not shown:
                        hidden.append((k.rsplit('/', 1)[-1], a.name))
            except Exception as e:
                bad.append((k.rsplit('/', 1)[-1], a.name, 'dummy' if rival == tree.DUMMY else 'character', repr(e)[:90]))
print('%s part %d: %d of %d files, %d animations, dummy in %d, hidden in %d %s, bad %d %s' % (
    g.title, part, files, len(keys), count, seen, len(hidden), hidden[:4], len(bad), bad[:5]))
