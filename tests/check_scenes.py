"""Put together and move the CCS files of a game. check_scenes.py game.iso text_in_the_path step [glb]
With glb, exports some of them and compares the joints of the .glb with the ones of the window."""
import json
import os
import struct
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from impact import export  # noqa: E402
from une import scene, tree  # noqa: E402
from une.game import Game  # noqa: E402


def check_glb(path, m, baked, frame):
    """Largest distance between the joints of the file and the ones of the model."""
    with open(path, 'rb') as f:
        b = f.read()
    n, = struct.unpack_from('<I', b, 12)
    doc, data = json.loads(b[20:20 + n]), b[28 + n:]

    def values(i):
        a = doc['accessors'][i]
        v = doc['bufferViews'][a['bufferView']]
        k = {'SCALAR': 1, 'VEC3': 3, 'VEC4': 4}[a['type']]
        return np.frombuffer(data, '<f4', a['count'] * k, v.get('byteOffset', 0) + a.get('byteOffset', 0)).reshape(-1, k)
    trs = [[np.array(x.get(k, d), float) for k, d in (('translation', [0, 0, 0]), ('rotation', [0, 0, 0, 1]), ('scale', [1, 1, 1]))]
           for x in doc['nodes']]
    if 'animations' not in doc:  # nothing that is seen moves
        return 0, ''
    for c in doc['animations'][0]['channels']:
        s = doc['animations'][0]['samplers'][c['sampler']]
        v = values(s['output'])
        trs[c['target']['node']][('translation', 'rotation', 'scale').index(c['target']['path'])] = v[min(frame, len(v) - 1)].astype(float)
    local = scene.matrices(*(np.array([t[i] for t in trs]) for i in range(3)))[:len(m.names)]
    world, real = m.world(local), m.world(*baked.pose(frame))
    d = np.abs(world[:, :3, 3] - real[:, :3, 3]).max(1)
    return d.max(), m.names[int(d.argmax())]


if __name__ == '__main__':
    g = Game(sys.argv[1])
    lib = tree.Tree(g).library
    keys = [k for k in lib.files if sys.argv[2].lower() in k.lower()][::int(sys.argv[3])]
    glb, t, n, bad, far = len(sys.argv) > 4, time.time(), 0, [], []
    dummies = 0
    for k in keys:
        if time.time() - t > 50:
            break
        n += 1
        try:
            kind = scene.CcsModel([lib.load(k)]).opponent_kind()
            rivals = lib.fighters(kind) if kind else {}
            m, _ = lib.model(k, tree.DUMMY if n % 2 else next(iter(rivals.values()), None))
            dummies += bool(m.dummy)
            if m.problems:
                bad.append((k, m.problems[0]))
            m.images()
            for a in m.files[0].animations[:1 if glb else 3]:
                b = scene.Baked(m, a, lib.skeleton(m))
                f = b.frames // 2
                world = m.world(*b.pose(f))
                for q in m.meshes:
                    if b.shows(q.group, f) and not np.isfinite(m.skin(q, world)).all():
                        bad.append((k, a.name, 'not finite'))
                        break
                if glb and len(b.joints):
                    p = os.path.join(tempfile.gettempdir(), 'une_check_%d.glb' % os.getpid())
                    export.export_glb(p, m, m.images(), [(a.name, b)], 'x')
                    d, who = check_glb(p, m, b, f)
                    if d > 0.02:
                        far.append((k.rsplit('/', 1)[-1], a.name, who, round(float(d), 3)))
                    os.remove(p)
        except Exception as e:
            bad.append((k, repr(e)[:100]))
    print('dummies', dummies)
    print('%s "%s": %d of %d in %.0f s, bad %d %s, far %d %s' % (g.title, sys.argv[2], n, len(keys), time.time() - t, len(bad), bad[:4], len(far), far[:6]))
