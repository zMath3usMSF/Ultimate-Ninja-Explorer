"""CCS files put together as one model that glview.py can draw and export.py can write.

Every object is a joint of one big skeleton. They are found by name, because the animations of a file
move the objects of other ones: a cutscene uses the characters of its "E" file, and a fighter uses the
animations made for the common skeleton (2cmn).
"""
import re

import numpy as np

from impact.model import LIT
from . import dummy, ultimate

UNIT = 0.01
_ROOT = np.array([[UNIT, 0, 0, 0], [0, 0, UNIT, 0], [0, -UNIT, 0, 0], [0, 0, 0, 1.0]])  # Z is up in the files


def euler_quat(r, x_first=False):
    """(n, 3) degrees, Z first -> quaternions xyzw."""
    h = np.radians(np.asarray(r, float)) / 2
    (sx, sy, sz), (cx, cy, cz) = np.sin(h).T, np.cos(h).T
    k = -1 if x_first else 1
    return np.stack([sx * cy * cz + k * cx * sy * sz, cx * sy * cz - k * sx * cy * sz,
                     cx * cy * sz + k * sx * sy * cz, cx * cy * cz - k * sx * sy * sz], -1)


def matrices(pos, quat, scale):
    x, y, z, w = np.moveaxis(quat, -1, 0)
    m = np.zeros((*pos.shape[:-1], 4, 4))
    m[..., 0, 0], m[..., 0, 1], m[..., 0, 2] = 1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)
    m[..., 1, 0], m[..., 1, 1], m[..., 1, 2] = 2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)
    m[..., 2, 0], m[..., 2, 1], m[..., 2, 2] = 2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)
    m[..., :3, :3] *= scale[..., None, :]
    m[..., :3, 3] = pos
    m[..., 3, 3] = 1
    return m


def token(name):
    """('2nrt00t0', 'l thigh') of OBJ_2nrt00t0 l thigh."""
    m = re.match(r'obj_(\w*?\d\dt\d)\b ?(.*)', name.lower())
    return (m[1], m[2]) if m else ('', name.lower())


def token_of(name):
    return token(name)[0]


# The animations of the attacks move the common body (cmn), and it can be the one of the character or the one of the
# opponent. 2NEWCHA0: pnewcha03 is Neji, pnewcha04 the one that he hits, and new_camera, as long as them, the camera.
# 1cmn is the body of the scenes and 2cmn the one of the fights: a character has both, 1NEWBOD1 and 2NEWBOD1.

def owner(c):
    """'new' in the files of the attacks of a character: 2newcha0, 2guyspl."""
    m = re.match(r'[12](\w{3})(?!bod)[a-z]{3}\d?$', c.name.lower())
    return m[1] if m and m[1] != 'cmn' else None


def cast(c):
    """{animation: (kind of the common body, it is the opponent)} of the animations that move a common body, and the
    lengths of the ones that have a camera."""
    if getattr(c, 'cast', None) is None:
        who, out, filmed = owner(c), {}, set()
        for a in c.animations:
            r = a.read()
            names = [c.names[t].lower() for t in (c.externals[i][1] if i in c.externals else i for i in r.objects) if t < len(c.names)]
            if r.cameras or any(n.endswith('_camera') for n in names):
                filmed.add(a.frames)
            kinds = {t[0] for t in map(token_of, names) if t[1:4] == 'cmn'}
            if kinds:  # with the own body in the same animation, the common one is the opponent
                other = any(b == 'head' and t[1:4] == who for t, b in map(token, names) if t)
                out[a] = min(kinds), other or not who
        if who:
            first = {}
            for a in sorted(out, key=lambda a: a.name):
                kind, other = out[a]
                if a.frames in filmed and not other:
                    out[a] = kind, first.setdefault((a.frames, kind), a) is not a
        c.cast = out, filmed
    return c.cast


def opponent_kind(c):
    """'1' or '2' when the file has animations for another character, that can be anyone."""
    kinds = {t[0] for t in map(token_of, c.names) if t[1:4] == 'cmn'}
    if not kinds or not c.externals:
        return None
    found = [kind for kind, other in cast(c)[0].values() if other] or [kind for kind, _ in cast(c)[0].values()]
    return max(sorted(set(found)), key=found.count) if found else min(kinds)


def is_character(c):
    """The file has the body, not only a scene where the character appears."""
    return any(token_of(c.names[i])[1:4] == c.name.lower()[1:4] for i in c.objects)


# the block of a bone is as long as the bone: the next one says how much. Feet and hands change whole, the others keep their size
_NEXT = {'spine': 'spine1', 'spine1': 'neck', 'thigh': 'calf', 'calf': 'foot', 'foot': 'foot', 'upperarm': 'forearm', 'forearm': 'hand', 'hand': 'hand'}


def blocks(c, kind):
    """[(object, bone, positions, triangles)] of the dummy, the same one for all the games, on the common body of a file."""
    bones = {token(c.names[i])[1]: i for i in c.objects if token_of(c.names[i])[:4] == kind + 'cmn'}
    size, out = {}, []
    for ids, places in c.clumps.values():
        for k, i in enumerate(ids):
            if places is not None and bones.get(token(c.names[i])[1]) == i:
                size[token(c.names[i])[1]] = float(np.linalg.norm(places[k, :3]))
    if 'spine1' not in bones and 'neck' in size:  # the first games have only one bone there
        size['spine1'] = size['neck'] = size['neck'] / 2
    for bone, (pos, tri) in dummy.BLOCKS.items():
        pos, owner = np.array(pos, float), bone
        side, name = (bone[:2], bone[2:]) if bone[1] == ' ' else ('', bone)
        end = side + _NEXT.get(name, '')
        if end in dummy.LENGTHS and size.get(end):
            pos *= size[end] / dummy.LENGTHS[end] if end == bone else (size[end] / dummy.LENGTHS[end], 1, 1)
        if bone == 'spine1' and bone not in bones:
            pos, owner = pos + [size.get('spine1', 0), 0, 0], 'spine'
        if owner in bones:
            out.append((bones[owner], bone, pos, np.array(tri)))
    return out


class Material:
    def __init__(self, texture, blend, lit, group, name, offset):
        self.texture, self.blend, self.effect_group, self.name, self.offset = texture, blend, group, name, offset
        self.features = LIT if lit else 0
        self.ambient = self.diffuse = (255, 255, 255, 255)
        self.uv_animation = name, offset


class Part:
    """A mesh, as the viewer and the exporter want it."""

    def __init__(self, name, mesh, bones, material, index):
        self.name, self.mesh, self.material = name, mesh, material
        self.group = 1000 + index  # the visibility comes from the opacity of the object
        self.nearer, self.outline, self.cel, self.seam, self.two_sided = 0, None, False, None, False
        self.dummy, self.source, self.copy = False, self, 0  # copy: number of the joint of a repeated object
        self.triangles, self.uv, self.color = mesh.triangles.astype(np.uint32), mesh.uv, mesh.colors
        self.palette, inverse = np.unique(bones, return_inverse=True)
        self.palette = [int(x) for x in self.palette]
        self.bones, self.pos, self.weights = bones, None, None
        self.morph = None
        if mesh.weights is not None:
            self.weights = np.zeros((len(mesh.pos), len(self.palette)))
            np.add.at(self.weights, (np.arange(len(bones))[:, None], inverse.reshape(bones.shape)), mesh.weights)


class CcsModel:
    swaps, swap = (), None
    commons = {}  # {kind: {bone: position}} of the common bodies
    two_sided = True  # the console does not leave out the triangles seen from behind
    visible, allowed, group_count = -1, -1, 1

    def __init__(self, files, opponent=None, dummy=None, pictures=(), script=None, attached=()):
        """files: [Ccs]. The first one is the one that was opened. opponent: Ccs of the character that takes the place
        of the common body (cmn) of a scene. dummy: '1' or '2' to show that body as blocks, from the file 'opponent'.
        pictures: [Ccs] that only give textures. script: ultimate.Ultimate of this scene. attached: [(character,
        {'1': [...], '2': [...]}, [Ccs])] what hangs from the characters when they play the common body."""
        self.dummy = dummy and next((t for t in map(token_of, (opponent.names[i] for i in opponent.objects))
                                     if t[:4] == dummy + 'cmn'), None)
        only_blocks = self.dummy and opponent not in files
        self.opponent = opponent and next((t for t in map(token_of, (opponent.names[i] for i in opponent.objects))
                                           if t[1:4] == opponent.name.lower()[1:4]), None)
        self.opponent = self.dummy or self.opponent
        self.other = opponent  # its file: the colors that can be chosen are the ones of the owner of the scene
        if opponent and opponent not in files:
            files = files + [opponent]
        self.attached, self.pictures = attached, pictures
        extra = [f for _, _, more in attached for f in more if f not in files]
        files = files + list(dict.fromkeys(extra))
        self.files = files
        names, parents, rest = ['scene'], [-1], [np.array([0., 0, 0, 0, 0, 0, 1, 1, 1])]
        self.joint_of, self.where = {}, []  # name -> joint; per file: name number -> joint
        links = []
        for c in files:
            local = {}
            for i in (*c.objects, *(e for e in c.effects if e not in c.objects)):
                name = c.names[i].lower()
                key = (name, c.path(i))
                if key in self.joint_of:
                    local[i] = self.joint_of[key]
                    continue
                local[i] = self.joint_of[key] = len(names)
                self.joint_of.setdefault(name, len(names))
                names.append(c.names[i].removeprefix('OBJ_'))
                parents.append(0)
                rest.append(rest[0].copy())
                links.append((c, local, i, local[i]))
            self.where.append(local)
        for c, local in zip(files, self.where):
            for bones, places in c.clumps.values():
                for k, i in enumerate(bones):
                    if places is not None and i in local:
                        rest[local[i]] = places[k]
        for c, local, i, j in links:
            p = c.objects[i][0] if i in c.objects else c.animated.get(i, 0)
            q = local.get(p)
            if q is None and p in c.externals:
                q = self.find(c, p)
            if q is not None and q != j:
                parents[j] = q
        order = self._sort(parents)
        new = np.empty(len(order), int)
        new[order] = np.arange(len(order))
        self.names = [names[i] for i in order]
        self.parents = [-1 if parents[i] < 0 else int(new[parents[i]]) for i in order]
        self.rest_trs = np.array([rest[i] for i in order])
        self.joint_of = {k: int(new[v]) for k, v in self.joint_of.items()}
        self.where = [{k: int(new[v]) for k, v in d.items()} for d in self.where]
        self.rest_quat = euler_quat(self.rest_trs[:, 3:6])
        self.rest_local = matrices(self.rest_trs[:, :3], self.rest_quat, self.rest_trs[:, 6:9])
        self.rest_local[0] = _ROOT
        self.levels = levels(self.parents)
        self.bind_world = self.world(self.rest_local)
        self.inv_bind = np.linalg.pinv(self.bind_world)
        self.screens = set()  # models that are not drawn
        self.meshes, self.materials, self.textures = [], [], []  # textures: (file, texture, palette)
        self._by_material, self._by_texture, self.weights_of = {}, {}, {}
        self.problems = []
        for c, local in zip(files, self.where):
            if not (only_blocks and c is opponent):
                self._add_models(c, local)
            if self.dummy and c is opponent:
                self._add_dummy(c, local)
        self._add_copies()
        self.changes, self.negatives = [], {}
        self.script, self.colored = script, set()  # colored: textures whose palette is chosen by the script
        self.offsets = self.filters = None
        if script:
            self._run(script)
            self.offsets, self.filters = script.offsets(files[0]), script.filters(files[0])
        self.clear = self._clear()
        for m in self.meshes:
            m.pos, m.normals = self.skin(m, self.bind_world, True)
        self._add_seams()
        # effects and weapons in the file of a character: they stay hidden until a move uses them
        own = files[0].name.lower()
        self.fighter = min((t for t in self.tokens() if t[1:4] == own[1:4]), key=lambda t: t[0] != own[0], default=None)
        self.variants = {m.group for m in self.meshes if not self._is_body(m)} if self.fighter else set()
        self.screens = {m.group for m in self.meshes if m.model[0].names[m.model[1]].lower() in self.screens}
        self.variants |= self.screens | {m.group for m in self.meshes if m.copy or m.model[0] in extra
                          or self.materials[m.material].effect_group - 10 in self.negatives}

    def _add_seams(self):
        """Numbers the places of the meshes with outline: the vertices of a place move together, so it has no holes."""
        parts = [m for m in self.meshes if m.outline and m.normals is not None]
        self.seam_count = 0
        if parts:
            models = {}
            keys = np.concatenate([np.column_stack([np.full(len(m.pos), models.setdefault((id(m.model[0]), m.model[1], m.copy), len(models))),
                                                    np.round(m.pos * 5000)]) for m in parts])
            _, number = np.unique(keys, axis=0, return_inverse=True)
            number, self.seam_count = number.ravel(), int(number.max()) + 1
            for m, a in zip(parts, np.split(number, np.cumsum([len(m.pos) for m in parts])[:-1])):
                m.seam = a

    @staticmethod
    def _sort(parents):
        """Parents before their children; a loop is cut."""
        out, state = [], [0] * len(parents)
        for i in range(len(parents)):
            chain = []
            while i >= 0 and not state[i]:
                state[i] = 1
                chain.append(i)
                if parents[i] >= 0 and state[parents[i]] == 1:
                    parents[i] = 0
                i = parents[i]
            for k in reversed(chain):
                state[k] = 2
                out.append(k)
        return out

    def find(self, c, index):
        """Joint of a name of a file, going to the object of the other file when it is external."""
        for local, f in zip(getattr(self, 'where', ()), self.files):
            if f is c and index in local:
                return local[index]
        target = c.externals[index][1] if index in c.externals else index
        if not 0 < target < len(c.names):
            return None
        name = c.names[target].lower()
        j = self.joint_of.get((name, c.path(target)))
        return self.joint_of.get(name) if j is None else j

    # ------------------------------------------------------------ meshes

    def _texture(self, c, index):
        """Number of the picture of a texture, that can be in any of the files."""
        name = c.names[index].lower() if index < len(c.names) else ''
        found = (c, index) if index in c.textures else next(
            ((f, i) for f in (*self.files, *self.pictures) for i in f.textures if f.names[i].lower() == name), None)
        if not name or found is None:
            return -1
        key = id(found[0]), found[1]
        if key not in self._by_texture:
            self._by_texture[key] = len(self.textures)
            self.textures.append((*found, None))
        return self._by_texture[key]

    def _material(self, c, index, blend, lit, joint, soft):
        name = c.names[index].lower() if index < len(c.names) else ''
        if index in c.materials:
            source = c
        else:  # material of another file
            source = next((f for f in self.files for i in f.materials if f.names[i].lower() == name), None)
            if source:
                index = next(i for i in source.materials if source.names[i].lower() == name)
        key = name, id(source), index, blend, lit, joint, soft
        if key not in self._by_material:
            texture, _, offset = source.materials[index] if source else (0, 1, [0, 0, 1, 1])
            # some models use a material that the game has already loaded: the texture with the skin is here
            picture = self._texture(source, texture) if source else self._closest(c, index)
            if picture < 0:
                picture = -1 if source else next((self._texture(c, i) for i in c.textures if 'bod' in c.names[i].lower()), -1)
            if not blend:
                blend = 'alpha' if soft else self._opacity(picture)
            self._by_material[key] = len(self.materials)
            self.materials.append(Material(picture, blend, lit, joint + 10, name, offset))
        return self._by_material[key]

    def _closest(self, c, index):
        """Some scenes name a material that no file has. c/1ssw/max/1sswbod2.max: its texture is TEX_1sswbody."""
        m = re.match(r'c/([12]\w{3})/.*?(\w+)\.max$', c.path(index)) if 0 < index < len(c.names) else None
        best = 0, None
        for f in (*self.files, *self.pictures) if m else ():
            for i in f.textures:
                name = f.names[i].lower().removeprefix('tex_')
                same = next((k for k, (a, b) in enumerate(zip(name, m[2])) if a != b), min(len(name), len(m[2])))
                if name.startswith(m[1]) and same > best[0]:
                    best = same, (f, i)
        return self._texture(*best[1]) if best[1] else -1

    def _opacity(self, picture):
        if picture < 0:
            return 'opaque'
        c, i, _ = self.textures[picture]
        t = c.textures[i]
        a = c.palette(t.clut)
        if a is None:
            return 'opaque'
        used = a[np.unique(np.minimum(t.pixels(), len(a) - 1)), 3] if t.kind else np.array([255])
        soft = (used > 24) & (used < 200)
        return 'opaque' if used.min() >= 250 else 'alpha' if soft.any() else 'clip'

    def _add_models(self, c, local):
        owners = {}
        for i, (_, m, _) in c.objects.items():
            if m in c.models:
                owners.setdefault(m, i)
        clump_of = {}
        for bones, _ in c.clumps.values():
            for b in bones:
                clump_of.setdefault(b, bones)
        for index in c.models:
            try:
                m = c.model(index)
            except (ValueError, IndexError) as e:
                self.problems.append('%s: %s' % (c.names[index], e))
                continue
            owner = owners.get(index)
            joint = local.get(owner, 0)
            for q in m.meshes:
                if m.kind & 4 or m.kind & 2:
                    clump = clump_of.get(owner)
                    if clump is None:
                        clump = max((b for b, _ in c.clumps.values()), key=len, default=())
                    table = [clump[k] for k in m.lookup if k < len(clump)] if m.lookup is not None else list(clump)
                    table = np.array([local.get(k, 0) for k in table] or [0])
                    bones = table[np.minimum(q.bones, len(table) - 1)]
                    bones = bones if q.weights is not None else bones.reshape(1, 1)
                else:
                    j = local.get(int(q.bones[0, 0]))
                    bones = np.array([[joint if j is None else j]])
                part = Part(c.names[index].removeprefix('MDL_'), q, bones,
                            self._material(c, q.material, m.blend, q.colors is None, joint,
                                           q.colors is not None and q.colors[:, 3].min(initial=255) < 250),
                            len(self.meshes))
                part.model = c, index
                wanted = c.materials.get(q.material, (0,))[0]
                if self.materials[part.material].texture < 0 and 0 < wanted < len(c.names) and re.match(r'tex_sampling\d+$', c.names[wanted].lower()):
                    self.screens.add(c.names[index].lower())  # it bends what is behind, with a copy of the screen as its texture
                part.nearer, part.outline, part.cel = m.nearer * UNIT, m.outline, m.cel and not m.blend
                self.meshes.append(part)
                self.weights_of.setdefault((c.names[index].lower(), len(q.pos)), []).append(part)
        for index, e in c.effects.items():
            self._add_effect(c, index, e, local.get(index, 0))

    def _add_copies(self):
        """The game makes an object for each external one of a scene: five clones are five externals of the same body."""
        first = self.first_copy = len(self.names)
        for c, local in zip(self.files, self.where):
            uses = {}  # joint -> {name: [external objects]}
            for i, (_, t) in c.externals.items():
                if 0 < t < len(c.names) and i not in local and token_of(c.names[t])[1:4] != 'cmn':
                    j = self.find(c, i)
                    if j:
                        uses.setdefault(j, {}).setdefault(c.names[i].lower(), []).append(i)
            made, wanted, of = {}, {}, {}
            for j, names in uses.items():
                own = 'obj_' + self.names[j].lower()
                for name in sorted(names, key=lambda n: n != own):
                    for i in names[name]:
                        of[i] = j
                        if name != next(iter(sorted(names, key=lambda n: n != own))):
                            wanted[i] = j, name

            def joint(name, j, parent):
                self.names.append(name)
                self.parents.append(parent)
                self.rest_trs = np.vstack([self.rest_trs, self.rest_trs[j]])
                return len(self.names) - 1

            def make(i, depth=0):
                """Joint of an external object."""
                if i not in wanted:
                    return self.find(c, i)
                j, name = wanted[i]
                if (j, name) not in made:
                    up = c.externals[i][0]
                    made[j, name] = None  # a loop of parents ends here
                    p = make(up) if up in wanted else self.find(c, up) if up else None
                    made[j, name] = joint(c.names[i].removeprefix('OBJ_'), j, p or 0)
                return made[j, name]
            for i in wanted:
                local[i] = make(i)

            def chain(i):
                out = []
                while i in c.externals and i not in out:
                    out.append(i)
                    i = c.externals[i][0]
                return out

            bones = {}

            def bone(i, b):
                """The joint that does for the copy i what the joint b does for the first one."""
                up = chain(i)
                near = [(min((up.index(x) for x in chain(k) if x in up), default=None), k) for ks in uses.get(b, {}).values() for k in ks]
                near = [x for x in near if x[0] is not None]
                if near:
                    k = min(near)[1]
                    return local.get(k, b)
                if b in uses or b <= 0 or not up:
                    return b
                key = up[-1], b
                if key not in bones:  # this bone does not move, so the scene does not name it
                    p = self.parents[b]
                    q = bone(i, p) if p > 0 else p
                    bones[key] = joint(self.names[b], b, q) if q != p else b
                return bones[key]
            parts, done = {}, set()
            for m in self.meshes:
                parts.setdefault(self.materials[m.material].effect_group - 10, []).append(m)
            for i, (j, name) in wanted.items():
                n = local[i]
                if n in done:
                    continue
                done.add(n)
                for m in parts.get(j, ()):
                    x = self.materials[m.material]
                    material = Material(x.texture, x.blend, bool(x.features), n + 10, x.name, x.offset)
                    self.materials.append(material)
                    move = {b: n if b == j else bone(i, b) for b in m.palette}
                    q = Part(m.name, m.mesh, np.vectorize(move.get, otypes=[int])(m.bones), len(self.materials) - 1, len(self.meshes))
                    for k in ('nearer', 'outline', 'cel', 'two_sided', 'model'):
                        if hasattr(m, k):
                            setattr(q, k, getattr(m, k))
                    q.source, q.copy = m, n
                    self.meshes.append(q)
        if len(self.names) > first:
            self.rest_quat = euler_quat(self.rest_trs[:, 3:6])
            self.rest_local = matrices(self.rest_trs[:, :3], self.rest_quat, self.rest_trs[:, 6:9])
            self.rest_local[0] = _ROOT
            self.levels = _levels_any(self.parents)
            self.bind_world = self.world(self.rest_local)
            self.inv_bind = np.linalg.pinv(self.bind_world)

    def _run(self, script):
        """What the script of an ultimate attack changes in the objects of the scene."""
        c = self.files[0]

        def parts(name):
            if name.startswith('mat_'):
                return [m for m in self.meshes if self.materials[m.material].name == name]
            j = next((j for j in (self.find(c, i) for i, n in enumerate(c.names) if n.lower() == name) if j), self.joint_of.get(name))
            return [m for m in self.meshes if j and self.materials[m.material].effect_group - 10 == j]

        def material(m):
            """Other objects can have the same material: this one gets its own."""
            x = self.materials[m.material]
            self.materials.append(Material(x.texture, x.blend, bool(x.features), x.effect_group, x.name, x.offset))
            m.material = len(self.materials) - 1
            return self.materials[-1]
        for file, palette, name in script.palettes:
            for m in parts(name):
                picture = self.materials[m.material].texture
                if picture < 0:
                    continue
                f, i, clut = self.textures[picture]
                new = next((k for k in f.cluts if f.names[k].lower() == palette.lower()), None)
                if new is not None:
                    material(m).texture = self._recolored(f, i, new)
                    self.colored.add(self.materials[m.material].texture)
        for frame, name, texture in script.pictures:
            new = next((self._texture(f, i) for f in self.files for i in f.textures if f.names[i].lower() == texture), None)
            found = {m.material: new for m in parts(name) if (material(m) if not self.changes else True)} if new is not None else {}
            self.changes.append((frame, {**(self.changes[-1][1] if self.changes else {}), **found}))
        for name, changes in script.negatives:
            for m in parts(name):
                x = material(m)
                x.blend, x.features, x.texture = 'negative', 0, -1
                self.negatives[x.effect_group - 10] = changes

    def _clear(self):
        """Groups of the meshes that the fog of the scene does not reach."""
        out = set()
        for name in self.filters.clear if self.filters else ():
            if token_of('obj_' + name[4:])[1:4] == 'cmn':
                joints = set(self.tokens().get(self.opponent, {}).values())
            else:
                joints = {self.find(c, b) for c in self.files for i, (bones, _) in c.clumps.items() if c.names[i].lower() == name for b in bones}
            out |= {m.group for m in self.meshes if self.materials[m.material].effect_group - 10 in joints or not joints.isdisjoint(m.palette)}
        return out

    def _recolored(self, c, index, clut):
        key = id(c), index, clut
        if key not in self._by_texture:
            self._by_texture[key] = len(self.textures)
            self.textures.append((c, index, clut))
        return self._by_texture[key]

    def _add_dummy(self, c, local):
        from .ccs import Mesh
        body = next((local[i] for i in c.objects if token(c.names[i]) == (self.dummy, 'body')), None)
        for i, bone, pos, tri in blocks(c, self.dummy[0]):
            v = pos[tri]
            normal = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
            if np.einsum('ij,ij->', v[:, 0], normal) < 0:  # the sides look outwards
                v, normal = v[:, ::-1], -normal
            keep = np.linalg.norm(normal, axis=1) > 1e-6
            v, normal = v[keep], normal[keep]
            normal = np.repeat(normal / np.linalg.norm(normal, axis=1)[:, None], 3, 0)
            n = len(normal)
            q = Mesh(0, None, None, v.reshape(n, 1, 3), normal[:, None], np.tile(np.uint8([168, 172, 182, 255]), (n, 1)),
                     np.zeros((n, 2), np.float32), None)
            q.triangles = np.arange(n).reshape(-1, 3)
            joint = local[i]
            # its opacity is the one of the body, that a scene can hide
            self.materials.append(Material(-1, 'opaque', True, (joint if body is None else body) + 10, 'dummy', [0, 0, 1, 1]))
            part = Part('dummy ' + bone, q, np.array([[joint]]), len(self.materials) - 1, len(self.meshes))
            part.model, part.outline, part.dummy = (c, i), (1.0, (0, 0, 0)), True
            self.meshes.append(part)

    def _add_effect(self, c, index, e, joint):
        from .ccs import Mesh
        l, b, r, t = e.box
        pos = np.array([[l, 0, b], [r, 0, b], [l, 0, t], [r, 0, t]], float)[:, None]
        sx, sy = e.scale
        uv = np.array([[0, 1], [sx or 1, 1], [0, 1 - (sy or 1)], [sx or 1, 1 - (sy or 1)]], np.float32)
        q = Mesh(0, None, None, pos, None, None, uv, np.array([1, 1, 0, 0]))
        picture = self._texture(c, e.texture)
        self.materials.append(Material(picture, e.blend or self._opacity(picture), False, joint + 10,
                                       c.names[index].lower(), [0, 0, 1, 1]))
        self.meshes.append(Part(c.names[index], q, np.array([[joint]]), len(self.materials) - 1, len(self.meshes)))
        self.meshes[-1].model, self.meshes[-1].two_sided = (c, index), True

    def _is_body(self, mesh):
        j = self.materials[mesh.material].effect_group - 10
        while j > 0:
            if token('obj_' + self.names[j])[0] == self.fighter:
                return True
            j = self.parents[j]
        return False

    # ------------------------------------------------------------ interface of the viewer

    def rest(self):
        return self.rest_local,

    @staticmethod
    def local(m):
        return m

    def world(self, local, level=None, morph=None):
        """Matrices of all the joints. level: the parents of an animation, that can hang an object from another one."""
        self.morph = morph or {}
        out = np.array(local)
        for joints, up in level or self.levels:
            out[joints] = out[up] @ out[joints]
        return out

    def skin(self, mesh, world, normals=False):
        q = mesh.mesh
        pos, nrm = q.pos, q.normals
        for target, weight in getattr(self, 'morph', {}).get(mesh.group, ()):
            pos = pos + (target.pos - q.pos) * weight
        m = world[mesh.bones]  # (1 or vertices, bones of each vertex, 4, 4)
        if q.weights is None:
            p = pos[:, 0] @ m[0, 0, :3, :3].T + m[0, 0, :3, 3]
            n = nrm[:, 0] @ m[0, 0, :3, :3].T if normals and nrm is not None else None
        else:
            w = q.weights[..., None]
            p = ((np.einsum('vbij,vbj->vbi', m[..., :3, :3], pos) + m[..., :3, 3]) * w).sum(1)
            n = (np.einsum('vbij,vbj->vbi', m[..., :3, :3], nrm) * w).sum(1) if normals and nrm is not None else None
        if n is not None:
            n = n / np.maximum(np.linalg.norm(n, axis=1), 1e-9)[:, None]
        return (p, n) if normals else p

    def texture_of(self, material, swaps=0):
        base = self.materials[material].texture
        return self.changes[swaps - 1][1].get(material, base) if swaps else base

    @property
    def texture_count(self):
        return len(self.textures)

    def uv_offset(self, material, frame):
        return None  # the numbers of a material are only the start of its animations

    def looks(self):
        """[palettes of each texture], to choose one. The other clothes of a character have the name of the first palette
        and c1 or c2 at the end."""
        out = []
        for k, (c, i, clut) in enumerate(self.textures):
            own = c.textures[i].clut if clut is None else clut
            if not c.textures[i].kind or own not in c.cluts:
                out.append(())
            elif c is self.files[0] and not self.script:
                out.append(c.palettes_of(i))
            elif k in self.colored or c is not self.other and is_character(c):
                same = {c.names[x].lower(): x for x in c.cluts}
                name = c.names[own].lower()
                out.append([own, same.get(name + 'c1', own), same.get(name + 'c2', own)] if name + 'c1' in same or name + 'c2' in same else ())
            else:
                out.append(())
        return out

    def set_palette(self, picture, clut):
        c, i, _ = self.textures[picture]
        self.textures[picture] = c, i, clut

    def images(self):
        return {k: c.image(i, clut) for k, (c, i, clut) in enumerate(self.textures)}

    def stats(self):
        return {'vertices': sum(len(m.uv) for m in self.meshes), 'triangles': sum(len(m.triangles) for m in self.meshes),
                'bones': len(self.names) - 1, 'meshes': len(self.meshes), 'materials': len(self.materials)}

    def opponent_kind(self):
        return opponent_kind(self.files[0])

    def tokens(self):
        """Skeletons of characters: {token: {bone: joint}}, the biggest first."""
        out = {}
        for j, n in enumerate(self.names):
            t, bone = token('obj_' + n)
            if t:
                if j < self.first_copy or bone not in out.get(t, ()):
                    out.setdefault(t, {})[bone] = j
        return dict(sorted(out.items(), key=lambda x: -len(x[1])))


def levels(parents):
    depth = [0] * len(parents)
    for i, p in enumerate(parents):
        depth[i] = depth[p] + 1 if p >= 0 else 0
    out = {}
    for i, d in enumerate(depth):
        if d:
            out.setdefault(d, []).append(i)
    return [(np.array(v), np.array([parents[i] for i in v])) for _, v in sorted(out.items())]


# ---------------------------------------------------------------- animations

def _sample(track, frames, step=False):
    """Values of a channel at every frame."""
    f, v = track
    if len(f) == 1:
        return np.repeat(v, frames, 0)
    n = np.arange(frames)
    k = np.clip(np.searchsorted(f, n, 'right') - 1, 0, len(f) - 2)
    a, b = f[k], f[k + 1]
    t = np.clip((n - a) / np.maximum(b - a, 1), 0, 1)[:, None]
    if step:
        t = (t >= 1).astype(float)
    return v[k] * (1 - t) + v[k + 1] * t


def _sample_quat(f, q, frames):
    q = q.copy()
    if len(q) > 1:
        same = (q[1:] * q[:-1]).sum(1) >= 0
        q[1:] *= np.cumprod(np.where(same, 1, -1))[:, None]
    q = _sample((f, q), frames)
    return q / np.maximum(np.linalg.norm(q, axis=1), 1e-9)[:, None]


class Baked:
    """An animation applied to a model."""
    props, uv, loops, groups = (), {}, True, None

    def __init__(self, model, animation, skeleton=None):
        """skeleton: Ccs with the common skeleton, to give each bone the length it has in this character."""
        self.model, a, c = model, animation.read(), animation.ccs
        self.c = c
        self.frames, self.name, self.loops = a.frames, a.name, a.loop
        n = self.frames
        common = rest_of(skeleton) if skeleton else {}
        skeletons = model.tokens()
        used = {}  # joint -> name number
        roles, filmed = cast(c)
        who, role = owner(c), roles.get(animation, (0, True))[1]
        # an attack with camera: the character, the opponent, the effects and the camera are in animations of the same length
        others = [b for b in c.animations if b is not animation and b.frames == n and who and n in filmed]
        for index in a.objects:
            for j, ratio, scale in self._targets(c, index, skeletons, common, role):
                if not scale or j not in used:  # the own animation of the character goes first
                    used[j] = index, ratio, scale, a
        for b in others:
            hit = roles.get(b, (0, False))[1]
            if hit and not model.opponent:
                continue
            for index in b.read().objects:
                for j, ratio, scale in self._targets(c, index, skeletons, common, hit):
                    used.setdefault(j, (index, ratio, scale, b))
        if model.opponent and not who:  # its animation can be apart: pnrtult01, dssw01_dmg
            for b in c.animations:
                if b is not a and b.frames == n and all(token(c.names[c.externals[i][1]])[0][1:4] == 'cmn' if i in c.externals else False
                                                        for i in b.read().objects) and b.objects:
                    for index in b.objects:
                        for j, ratio, scale in self._targets(c, index, skeletons, common):
                            used.setdefault(j, (index, ratio, scale, b))
        self.joints = np.array(sorted(used), int)
        k = len(self.joints)
        self.pos, self.quat, self.scale = (np.empty((n, k, w), np.float32) for w in (3, 4, 3))
        self.opacity = {}
        parents, moved = list(model.parents), False
        for i, j in enumerate(self.joints):
            index, ratio, keep, source = used[j]
            t = source.objects[index]
            rest = model.rest_trs[j]
            self.pos[:, i] = _sample(t.pos, n) * ratio if t.pos else rest[:3]
            if t.quat:
                f, q = t.quat
                self.quat[:, i] = _sample_quat(f, q * [-1, -1, -1, 1], n)
            elif t.rot:
                self.quat[:, i] = _sample_quat(t.rot[0], euler_quat(t.rot[1]), n)
            else:
                self.quat[:, i] = model.rest_quat[j]
            self.scale[:, i] = _sample(t.scale, n) if t.scale and not keep else rest[6:9]
            for v in (self.pos, self.quat, self.scale):  # one cutscene has numbers that are not valid
                v[:, i] = np.nan_to_num(v[:, i], nan=0, posinf=0, neginf=0)
            if t.alpha:
                self.opacity[int(j)] = np.clip(_sample(t.alpha, n)[:, 0], 0, 1)
            if keep:
                continue
            up = c.externals[index][0] if index in c.externals else c.objects[index][0] if index in c.objects \
                else c.animated.get(index, 0)
            p = 0 if a.stream and not up else model.find(c, up) if up else None
            target = c.externals[up][1] if up in c.externals else up
            if up and target < len(c.names) and token_of(c.names[target])[1:4] == 'cmn':  # it hangs from whoever has that body
                held = self._targets(c, up, skeletons, common, roles.get(source, (0, not who))[1])
                p = held[0][0] if held else p
            if p is not None and p != parents[j] and p != j:
                parents[j], moved = p, True
                if p and not model.parents[j]:  # its place in the file is from the floor: on the other body it starts at the bone
                    if not t.pos:
                        self.pos[:, i] = 0
                    if not t.quat and not t.rot:
                        self.quat[:, i] = 0, 0, 0, 1
        if model.attached:
            moved |= self._attach(used, parents, skeletons, {roles.get(b, (0, not who))[1] for b in (animation, *others)})
        for j, changes in model.negatives.items():
            self.opacity[j] = np.array([next((on for f, on in reversed(changes) if f <= k), False) for k in range(n)], float)
        self.filters = model.filters if n in filmed else None
        if model.script and n in filmed:
            self._adapt(c, model.script, {j for j in used if used[j] is not None and used[j][3] in (animation, *others)})
        self.level, self.parents = None, model.parents
        if moved and not _loops(parents):
            self.level, self.parents = _levels_any(parents), parents
        self.cameras = {}
        def short(name):
            return re.sub('^(cam|etc)_|_(cam|etc|\\d+)$', '', name.lower())
        # some games keep it apart, in an animation with the same length or name
        rest = [b for b in c.animations if b is not a and b.frames == n] + [
            b for b in c.animations if b is not a and b.frames != n and short(b.name) == short(a.name)]
        for b in [a] + rest:
            self._add_cameras(b.read(), n)
            if self.cameras:
                break
        self.scrolls = {}
        for index, tracks in [x for b in (a, *others) for x in b.read().materials.items()]:
            if c.names[index].lower() in self.scrolls:
                continue
            v = [(_sample(t, n)[:, 0] if t else None) for t in tracks]
            if any(x is not None for x in v):
                self.scrolls[c.names[index].lower()] = v
        who = model.opponent if model.opponent and role else model.fighter  # the face of the common body is the one of the character
        for name in [x for x in self.scrolls if x.startswith('mat_cmn')] if who else ():
            self.scrolls.setdefault('mat_' + who[1:4] + name[7:], self.scrolls[name])
        self._add_style(a, n)
        self.morphs = []  # (group of the mesh, shape, weight in each frame): numbers of models repeat between files
        for (index, target), t in [x for b in (a, *others) for x in b.read().morphs.items()]:
            base = c.morphs.get(index)
            if base is None or t is None or target >= len(c.names):
                continue
            for part, shape in self._shapes(c, base, target):
                self.morphs.append((part.group, shape, 1 - np.clip(_sample(t, n)[:, 0], 0, 1)))
        self.hidden = self._unused(used, a.stream or bool(self.cameras))

    def _adapt(self, c, script, used):
        """Moves the opponent as the scene says for its size, and hides what the program of the game hides."""
        m, n = self.model, self.frames
        body = m.tokens().get(m.opponent, {}) if m.opponent and m.opponent != m.dummy else {}
        root = body.get('trall')
        if root in used and m.offsets:
            self.pos[:, list(self.joints).index(root)] += np.array(m.offsets.of(m.opponent[1:4], n), np.float32)
        for show, name, first, last in ultimate.SWITCHES.get(script.number, ()):
            who, bone = token(name)
            joints = [body.get(bone)] if who[1:4] == 'cmn' else [m.find(c, i) for i, x in enumerate(c.names) if _name(x) == name]
            for j in {*joints} - {None, 0}:
                a = self.opacity.setdefault(int(j), np.ones(n))
                a[script.frame(first):script.frame(last) + 1] = show

    def screen(self, frame):
        """(fog, what the game draws over the picture) in a frame. See ultimate.Filters."""
        f = int(frame) % self.frames
        return (self.filters.fog(f), self.filters.at(f)) if self.filters else (None, ())

    def _attach(self, used, parents, skeletons, roles):
        """Hangs from the characters that play the common body what the script of the game says."""
        m, n, new = self.model, self.frames, {}  # joint -> (positions, rotations, parent)
        still, straight = np.zeros((n, 3), np.float32), np.tile(np.float32([0, 0, 0, 1]), (n, 1))
        holders = [t for t, other in ((m.opponent, True), (m.fighter, False)) if t and other in roles and t != m.dummy]
        for who, lists, files in m.attached:
            t = next((t for t in holders if t[1:4] == who), None)
            for what, asset, bone, root in lists.get(t[0], ()) if t else ():
                body = skeletons.get(t, {})
                holder, found = body.get(token(bone)[1]), {}
                if holder is None or holder not in used:
                    continue
                c, i = next(((f, i) for f in files for i, name in enumerate(f.names) if name == asset and (
                    i in f.objects or i in f.models or i in f.clumps or any(a.name == asset[4:] for a in f.animations))), (None, 0))
                if c is None:
                    continue
                if what in (ultimate.ANIMATION, ultimate.WINGS):
                    a = next((a for a in c.animations if a.name == asset[4:]), None)
                    a = a and a.read()
                    turn = np.arange(n) % a.frames if a else ()
                    for k, x in a.objects.items() if a else ():
                        j = m.find(c, k)
                        up = c.externals[k][0] if k in c.externals else c.objects[k][0] if k in c.objects else 0
                        p = m.find(c, up) if up else None
                        if j:
                            rot = _sample_quat(x.quat[0], x.quat[1] * [-1, -1, -1, 1], a.frames) if x.quat else \
                                _sample_quat(x.rot[0], euler_quat(x.rot[1]), a.frames) if x.rot else np.tile(m.rest_quat[j] if p else (0, 0, 0, 1), (a.frames, 1))
                            pos = _sample(x.pos, a.frames) if x.pos else np.tile(m.rest_trs[j, :3] if p else (0, 0, 0), (a.frames, 1))
                            found[j] = pos[turn], rot[turn], p or holder
                            if not p and c.names[k].lower() == root:  # the script puts it exactly on the bone
                                found[j] = still, straight, holder
                elif what == ultimate.CLOAK:  # it has the same bones
                    own = token(next((c.names[o] for o, x in c.objects.items() if x[1] == i), ''))[0]
                    for name, j in skeletons.get(own, {}).items():
                        if name in body:
                            found[j] = still, straight, body[name]
                else:
                    k = next((o for o, x in c.objects.items() if x[1] == i), None) if what == ultimate.MODEL else \
                        c.clumps[i][0][0] if what == ultimate.SKELETON else i
                    j = m.find(c, k) if k else None
                    if j:
                        found[j] = still, straight, holder
                        if what == ultimate.SKELETON:  # the others keep their place in it
                            for k in c.clumps[i][0][1:]:
                                q = m.find(c, k)
                                if q and q != j:
                                    found[q] = np.tile(m.rest_trs[q, :3], (n, 1)), np.tile(m.rest_quat[q], (n, 1)), m.parents[q]
                if found and not any(j in used for j in found):  # some animations move it themselves
                    new.update(found)
        for j, (_, _, p) in new.items():
            parents[j] = p
            used[j] = None
        if new:
            joints = list(new)
            self.joints = np.concatenate([self.joints, joints])
            self.pos = np.concatenate([self.pos, np.stack([new[j][0] for j in joints], 1).astype(np.float32)], 1)
            self.quat = np.concatenate([self.quat, np.stack([new[j][1] for j in joints], 1).astype(np.float32)], 1)
            self.scale = np.concatenate([self.scale, np.ones((n, len(joints), 3), np.float32)], 1)
        return bool(new)

    def _add_style(self, a, n):
        """Light, cel shade and outline of the scene, frame by frame."""
        self.ambient = np.clip(_sample(a.ambient, n) / 255, 0, 1) if a.ambient else None
        self.light = None
        if a.light:
            q = _sample_quat(a.light[0], euler_quat(a.light[1], True), n)
            m = matrices(np.zeros((n, 3)), q, np.ones((n, 3)))[:, :3, 2]
            self.light = m @ _ROOT[:3, :3].T / UNIT  # to the light

        self.cels, self.outlines, self._near = self._styles(a.cels, n), self._styles(a.outlines, n), {}

    def _styles(self, rows, n):
        """joint that has it, or 0 for all of them -> [(values of each frame, ramp of the shadow, blend)]"""
        c, m, tracks, out = self.c, self.model, {}, {}
        for f, index, v in rows:
            if f < n:
                tracks.setdefault(index, np.zeros((n, 2)))[f] = v
        who = m.opponent or m.fighter
        for index, t in tracks.items():
            target, texture, blend = c.styles.get(index, (0, 0, 0))
            joint = m.find(c, target) if target else 0
            if joint is None and who:
                joint = m.joint_of.get(re.sub('^obj_1cmn', 'obj_1' + who[1:4], c.names[target].lower()))
            if joint is not None:
                ramp = np.asarray(c.image(texture))[::-1, :1].tobytes() if texture in c.textures else None
                out.setdefault(joint, []).append((t, ramp, blend))
        return out

    def _style_of(self, tracks, mesh):
        """The closest object above the mesh says how to draw it."""
        j = self.model.materials[mesh.material].effect_group - 10
        while j > 0 and j not in tracks:
            j = self.model.parents[j]
        return tracks.get(max(j, 0), ())

    def style(self, mesh, frame):
        """{'ambient', 'light', 'cel', 'outline'} of a frame, without the ones that the animation does not have.
        cel: [(opacity, size, ramp, blend)]. outline: (opacity, width)."""
        f, out = int(frame) % self.frames, {}
        if self.ambient is not None:
            out['ambient'] = self.ambient[f]
        if self.light is not None:
            out['light'] = self.light[f]
        if id(mesh) not in self._near:
            self._near[id(mesh)] = self._style_of(self.cels, mesh), self._style_of(self.outlines, mesh)
        cels, outlines = self._near[id(mesh)]
        if self.cels:
            out['cel'] = [(*t[f], ramp, blend) for t, ramp, blend in cels if t[f, 0] > .01]
        if self.outlines:
            out['outline'] = max((tuple(t[f]) for t, _, _ in outlines), default=(0, 0))
        return out

    def _add_cameras(self, a, n):
        c = a.ccs
        for index, t in a.cameras.items():
            if t.pos and (t.rot or t.quat):
                q = _sample_quat(t.rot[0], euler_quat(t.rot[1], t.x_first), n) if t.rot else \
                    _sample_quat(t.quat[0], t.quat[1] * [-1, -1, -1, 1], n)
                fov = _sample(t.alpha, n)[:, -1] if t.alpha else np.full(n, 45.0)
                self.cameras[c.names[index].removeprefix('CAM_')] = \
                    matrices(_sample(t.pos, n), q, np.ones((n, 3))), fov
        for index, t in a.objects.items():  # Heroes: two objects, the camera and the point it looks at
            name = c.names[index].lower()
            if name.endswith('_camera') and t.pos:
                other = next((x.pos for b in c.animations if b.frames == a.frames for i, x in b.read().objects.items()
                              if c.names[i].lower() == name[:-6] + 'target'), None)
                if other:
                    eye = _sample(t.pos, n)
                    back = eye - _sample(other, n)
                    right = np.cross([0, 0, 1.0], back)
                    m = np.zeros((n, 4, 4))
                    m[:, 3, 3] = 1
                    for k, v in enumerate((right, np.cross(back, right), back)):
                        m[:, :3, k] = v / np.maximum(np.linalg.norm(v, axis=1), 1e-9)[:, None]
                    m[:, :3, 3] = eye
                    self.cameras[c.names[index].removeprefix('OBJ_')] = m, np.full(n, 45.0)

    def _unused(self, used, is_scene):
        """Groups of the meshes that are not part of the animation: it does not move them, or something that they hang from,
        and does not change their shape or, for things that stay in their place like water, their material."""
        shapes = {g for g, _, _ in self.morphs}
        shapes = {m.model for m in self.model.meshes if m.group in shapes}
        moved = {0: False}

        def moves(j):
            if j not in moved:
                moved[j] = j in used or moves(self.parents[j]) if j > 0 else False
            return moved[j]
        out, white = set(), set()
        for m in self.model.meshes:
            material = self.model.materials[m.material]
            j = material.effect_group - 10
            who = token('obj_' + self.model.names[j])[0]
            if who[1:4] == 'cmn' and not m.dummy and self.c.name.lower()[1:4] != 'cmn':
                white.add(m.group)  # a white body that the game changes for the opponent
            elif not (moves(j) or any(map(moves, m.palette)) or not who and not is_scene and material.uv_animation[0] in self.scrolls
                      or m.model[0] is self.c and m.model in shapes):
                out.add(m.group)
        if len(out | white) == len({m.group for m in self.model.meshes}):  # only a camera: it is for all of them
            out = set(self.model.variants)
        return out | white | self.model.screens

    def _shapes(self, c, base, target):
        """Meshes with the same number of vertices of the two models of a morph."""
        names = [c.names[i].lower() for i in (base, target)]
        a, b = ([m for m in self.model.meshes if m.model[0].names[m.model[1]].lower() == x] for x in names)
        pairs = {id(p): q for p, q in zip(*([m for m in x if not m.copy] for x in (a, b)))}
        found = [(p, pairs.get(id(p.source))) for p in a]
        return [(p, q.mesh) for p, q in found if q and p.mesh.pos.shape == q.mesh.pos.shape and p.source is not q]

    def _targets(self, c, index, skeletons, common, other=True):
        """[(joint, factor of the position, keep the scale)] of an animated object. other: the common body is the opponent."""
        target = c.externals[index][1] if index in c.externals else index
        if target >= len(c.names):
            return []
        who, bone = token(c.names[target])
        if who[1:4] == 'cmn':
            common = self.model.commons.get(who[0], common)
        own = [t for t in skeletons if t[1:4] == owner(c)] if who[1:4] == 'cmn' and not other else ()
        if own:
            order = sorted(own, key=lambda t: t[0] != who[0])[:1]
        elif who[1:4] == 'cmn' and self.model.opponent and other:
            order = [self.model.opponent]
        elif who[1:4] != 'cmn' or who in skeletons:
            j = self.model.find(c, index)
            return [(j, 1.0, False)] if j is not None else []
        else:
            order = skeletons  # an animation of the common skeleton: the character of that kind
        out = []
        for t in order:
            bones = skeletons.get(t, {})
            if (own or t[0] == who[0]) and bone in bones:
                j = bones[bone]
                own, base = np.linalg.norm(self.model.rest_trs[j, :3]), np.linalg.norm(common.get(bone, (0, 0, 0)))
                out.append((j, own / base if base > 0.001 else 1.0, True))
                break
        return out

    # -- interface of the viewer

    def locals(self, frame):
        m = np.array(self.model.rest_local)
        f = int(frame) % self.frames
        if len(self.joints):
            m[self.joints] = matrices(self.pos[f], self.quat[f].astype(float), self.scale[f])
        return m

    def pose(self, frame):
        f, morph = int(frame) % self.frames, {}
        for group, shape, w in self.morphs:
            if w[f] > 0.001:
                morph.setdefault(group, []).append((shape, w[f]))
        return self.locals(frame), self.level, morph

    def shows(self, group, frame):
        return group not in self.hidden

    def alpha(self, effect_group, frame):
        a = self.opacity.get(effect_group - 10)
        return 1.0 if a is None else float(a[int(frame) % self.frames])

    def active_swaps(self, frame):
        return sum(f <= int(frame) % self.frames for f, _ in self.model.changes)

    def scroll(self, name, frame):
        """(factor x, factor y, x, y): the pictures of a face are parts of one texture. A material says which part its mesh
        has (corner and size), and the animation which one it shows."""
        name, first = name
        v = self.scrolls.get(name)
        if v is None:
            return None
        f = int(frame) % self.frames
        x, y, w, h = (first[i] if t is None else float(t[f]) for i, t in enumerate(v))
        kx, ky = (a / b if b > .001 and a > .001 else 1.0 for a, b in ((w, first[2]), (h, first[3])))
        return kx, ky, x - first[0] * kx, 1 - y - (1 - first[1]) * ky

    def camera(self, name, frame):
        """(matrix of the camera in the space of the viewer, horizontal field of view)"""
        m, fov = self.cameras[name]
        f = int(frame) % self.frames
        w = _ROOT @ m[f]
        w[:3, :3] /= UNIT
        return w, float(fov[f])

    def export_locals(self):
        """(frames, joints, 4, 4) relative to the parents of the model, for the exporter."""
        out = np.array([self.locals(f) for f in range(self.frames)])
        if self.level is None:
            return out
        for f in range(self.frames):
            w = self.model.world(out[f], self.level)
            inverse = np.linalg.pinv(w)
            for i, p in enumerate(self.model.parents):
                if p != self.parents[i]:
                    out[f, i] = inverse[p] @ w[i] if p >= 0 else w[i]
        return out


def _name(name):
    name = name.lower()
    return 'obj_' + name[4:] if name.startswith('ext_') else name


def _loops(parents):
    for i in range(len(parents)):
        n, p = 0, i
        while p >= 0:
            p, n = parents[p], n + 1
            if n > len(parents):
                return True
    return False


def _levels_any(parents):
    """levels() when the parents are in any order."""
    depth = {}

    def of(i):
        chain = []
        while i >= 0 and i not in depth:
            chain.append(i)
            i = parents[i]
        d = depth[i] if i >= 0 else -1
        for k in reversed(chain):
            d += 1
            depth[k] = d
    for i in range(len(parents)):
        of(i)
    out = {}
    for i, d in depth.items():
        if d:
            out.setdefault(d, []).append(i)
    return [(np.array(v), np.array([parents[i] for i in v])) for _, v in sorted(out.items())]


def rest_of(c, kind=None):
    """{bone: position} of the common skeleton."""
    out = {}
    for bones, places in c.clumps.values():
        for k, i in enumerate(bones):
            who, bone = token(c.names[i])
            if who and places is not None and (not kind or who[:4] == kind + 'cmn'):
                out.setdefault(bone, places[k, :3])
    return out


# ---------------------------------------------------------------- which files go together

def lacking(files):
    """Names of the files with the textures that are missing: c/1gaw/tex/1gawbody.bmp is in 1GAWBOD1."""
    have = {c.names[i].lower() for c in files for i in c.textures}
    out = {}
    for c in files:
        for t, *_ in c.materials.values():
            if 0 < t < len(c.names) and c.names[t].lower() not in have:
                m = re.match(r'c/([12]\w{3})/', c.path(t))
                if m:
                    out[m[1] + 'bod1'] = True
    return list(out)


SHARED = re.compile(r'(effect\d+x?|strmcmn|2?cmneff\d*)$')  # effects that every scene can use


def missing(files):
    """{object name: source file} of the objects of other files that are not in any of these."""
    have = {c.names[i].lower() for c in files for i in (*c.objects, *c.effects)}
    out = {}
    for c in files:
        for _, target in c.externals.values():
            if 0 < target < len(c.names) and c.names[target].lower() not in have:
                out[c.names[target].lower()] = c.path(target).rsplit('/', 1)[-1].rsplit('.', 1)[0]
    return out


def companions(path, c, names, load):
    """[(path, Ccs)] of the files that have what this one refers to.

    names: {file name in lower case, without extension: [paths]} of the game. load(path) -> Ccs."""
    base = path.rsplit('/', 1)[-1].rsplit('.', 1)[0].lower()
    folder = path.rpartition('/')[0]
    out = []

    def add(name):
        found = names.get(name, ())
        near = [p for p in found if p.rpartition('/')[0] == folder]
        for p in (near or found)[:1]:
            if p != path and all(p != q for q, _ in out):
                try:
                    out.append((p, load(p)))
                except ValueError:
                    pass
    # the objects of a cutscene are in a file with the same name and an E: d01_1_3 -> d01_1e
    m = re.match(r'(.*?)(_[a-z])?$', base)
    for name in dict.fromkeys((base + 'e', m[1] + 'e' + (m[2] or ''), m[1] + 'e', re.sub(r'_\d+$', '', base) + 'e')):
        add(name)
        if out:
            break
    if c.externals and not out:  # Impact: f01_01 -> f01_model, nrt_anm -> nrt_bod
        add(base.split('_')[0] + '_model')
        add(re.sub('anm$', 'bod', base))
    who = owner(c)
    if who:  # the bodies of the character, the one of the fights and the one of the scenes
        for kind in dict.fromkeys((c.name[0], *(k for k, other in cast(c)[0].values() if not other))):
            add(kind + who + 'bod1')
    if c.animations or not c.models:
        for name in dict.fromkeys(missing([c, *(f for _, f in out)]).values()):
            if name and not name.endswith('cmnbod1') and name != base:
                add(name)
        lost = missing([c, *(f for _, f in out)])
        if any('cmn' not in n for n in lost):
            if not any(f.models for _, f in out):
                add(base[:4] + 'bod1')
            for name in sorted(n for n in names if SHARED.match(n)):
                f = load(names[name][0])
                if any(f.names[i].lower() in lost for i in f.objects):
                    add(name)
    return out
