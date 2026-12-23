"""Writes une/dummy.py: the body of blocks that is the default opponent. make_dummy.py "Ultimate Ninja 5.iso"

It is the shadow of 2NWVBOD1, the simplest one of a person in the games: no pouches, sandals or loose clothes."""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import numpy as np  # noqa: E402
from une import scene, tree  # noqa: E402
from une.game import Game  # noqa: E402

library = tree.Tree(Game(sys.argv[1])).library
c = library.load(library.names['2nwvbod1'][0])
m = scene.CcsModel([c])
joints = m.tokens()['2nwv00t0']
blocks = {}
for i, (_, _, s) in c.objects.items():
    who, bone = scene.token(c.names[i])
    if who == '2nwv00t0' and s in c.models and c.volume(s) is not None:
        pos, tri = c.volume(s)
        pos, number = np.unique(np.round(pos, 1), axis=0, return_inverse=True)
        blocks[bone] = pos.tolist(), number.ravel()[tri].tolist()
print('rotation of spine1 in spine', m.rest_trs[joints['spine1']].round(3))
lines = ['"""The dummy: one closed block for each bone, in the space of the bone. Made by tools/make_dummy.py."""', '',
         '# distance of each bone to its parent in the body that the blocks were made for', 'LENGTHS = {']
for bone in ('spine', 'spine1', 'neck', 'l calf', 'r calf', 'l foot', 'r foot', 'l forearm', 'r forearm', 'l hand', 'r hand'):
    lines.append('    %r: %.1f,' % (bone, np.linalg.norm(m.rest_trs[joints[bone], :3])))
lines += ['}', '', '# bone: (corners, triangles)', 'BLOCKS = {']
for bone, (pos, tri) in blocks.items():
    lines.append('    %r: (' % bone)
    for name, rows in (('pos', pos), ('tri', tri)):
        for k in range(0, len(rows), 6):
            text = ', '.join('(%s)' % ', '.join('%g' % x for x in r) for r in rows[k:k + 6])
            lines.append('        ' + ('(' if not k else ' ') + text + (',' if k + 6 < len(rows) else '),' if name == 'pos' else ')),'))
lines += ['}', '']
with open(os.path.join(HERE, 'une', 'dummy.py'), 'w', encoding='utf-8', newline='\n') as f:
    f.write('\n'.join(lines))
print({b: (len(p), len(t)) for b, (p, t) in blocks.items()}, sum(len(t) for _, t in blocks.values()))
