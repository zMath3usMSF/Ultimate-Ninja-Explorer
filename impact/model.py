"""Models, skeletal and visibility animations, action configs.

The formats are ported from NNL (https://github.com/Raw-man/NNL),
Copyright Raw-man, GPL-3.0.
"""
import functools
import struct

import numpy as np

from .formats import FormatError, u32s
from .media import decode_colors

FPS = 30.0

# material features
VERTEX_COLORS, LIT, PROJECTION, ADD, SUBTRACT, NO_DEPTH, CLIP, SKINNING, ENVIRONMENT = (1 << i for i in range(9))


def euler(r):
    """Rotation Rz * Ry * Rx for an (..., 3) array."""
    r = np.asarray(r, float)
    c, s = np.cos(r), np.sin(r)
    cx, cy, cz = c[..., 0], c[..., 1], c[..., 2]
    sx, sy, sz = s[..., 0], s[..., 1], s[..., 2]
    m = np.zeros(r.shape[:-1] + (4, 4))
    m[..., 0, 0], m[..., 0, 1], m[..., 0, 2] = cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz
    m[..., 1, 0], m[..., 1, 1], m[..., 1, 2] = cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz
    m[..., 2, 0], m[..., 2, 1], m[..., 2, 2] = -sy, sx * cy, cx * cy
    m[..., 3, 3] = 1
    return m


# ---------------------------------------------------------------- vertices

class Layout:
    """Offsets inside a vertex, from the vertex type of the PSP graphics engine."""

    def __init__(self, fmt):
        self.format = fmt
        uv, color, normal, pos, weight = fmt & 3, fmt >> 2 & 7, fmt >> 5 & 3, fmt >> 7 & 3, fmt >> 9 & 3
        self.index = fmt >> 11 & 3
        self.weights = (fmt >> 14 & 7) + 1 if weight else 0
        self.morphs = (fmt >> 18 & 7) + 1
        size = (0, 1, 2, 4)
        at, big = 0, 1
        self.at = {}
        for name, code, count in (('weight', size[weight], self.weights), ('uv', size[uv], 2),
                                  ('color', 0 if not color else 4 if color == 7 else 2, 1),
                                  ('normal', size[normal], 3), ('pos', size[pos], 3)):
            if code:
                at = (at + code - 1) // code * code
                self.at[name] = at, code
                at += code * count
                big = max(big, code)
        self.color = color - 4
        self.stride = (at + big - 1) // big * big

    def decode(self, b, count):
        """{'pos', 'uv', 'color', 'normal', 'weight'} arrays."""
        count = min(count, len(b) // self.stride)
        raw = np.frombuffer(b, np.uint8, count * self.stride).reshape(count, self.stride)
        out = {}
        for name, (at, code) in self.at.items():
            n = {'weight': self.weights, 'uv': 2, 'color': 1}.get(name, 3)
            part = np.ascontiguousarray(raw[:, at:at + n * code])
            if name == 'color':
                out[name] = decode_colors(part.tobytes(), self.color)
                continue
            signed = name in ('normal', 'pos')
            v = part.view({1: 'i1' if signed else 'u1', 2: '<i2' if signed else '<u2', 4: '<f4'}[code])
            out[name] = v.reshape(count, n) / {1: 128.0, 2: 32768.0, 4: 1.0}[code]
        return out


def _triangles(v, prim):
    v = np.asarray(v, np.int64)
    if len(v) < 3:
        return np.zeros((0, 3), np.int64)
    if prim == 3:
        return v[:len(v) // 3 * 3].reshape(-1, 3)
    if prim == 4:
        t = np.stack([v[:-2], v[1:-1], v[2:]], 1)
        t[1::2] = t[1::2][:, [1, 0, 2]]
        return t
    if prim == 5:
        return np.stack([np.full(len(v) - 2, v[0]), v[1:-1], v[2:]], 1)
    return np.zeros((0, 3), np.int64)


@functools.lru_cache(maxsize=4096)
def _run(prim, count):
    """Triangles of a primitive without index buffer."""
    return _triangles(np.arange(count), prim)


# ---------------------------------------------------------------- model

class Material:
    __slots__ = ('texture', 'features', 'diffuse', 'ambient', 'specular', 'emissive', 'power',
                 'effect_group', 'uv_animation')

    @property
    def key(self):
        return tuple(getattr(self, k) for k in self.__slots__)

    @property
    def blend(self):
        f = self.features
        return 'sub' if f & SUBTRACT else 'add' if f & ADD else 'alpha' if f & NO_DEPTH else \
            'clip' if f & CLIP else 'opaque'


class Mesh:
    """weights is None when the whole mesh follows one bone (palette[0])."""
    __slots__ = ('name', 'group', 'material', 'pos', 'uv', 'color', 'normal', 'weights', 'palette', 'triangles')


class Model:
    def __init__(self, b):
        if len(b) < 0x40 or u32s(b, 0, 1)[0] != 0x16810001:
            raise FormatError('not a model')
        bones, inv, inv_table, groups = u32s(b, 4, 4)
        nbones, ngroups, ninv, _ = struct.unpack_from('<4H', b, 0x14)
        self.move_with_root, ntargets = struct.unpack_from('<2H', b, 0x20)
        targets, = u32s(b, 0x24, 1)
        nattach, nuv = struct.unpack_from('<2H', b, 0x28)
        attach, uvs = u32s(b, 0x2C, 2)
        self.texture_count, nswaps = struct.unpack_from('<2H', b, 0x34)
        swaps, = u32s(b, 0x38, 1)

        t = np.dtype([('s', '<f4', 3), ('p', '<i2'), ('r', '<i2', 3), ('t', '<f4', 3)])
        q = np.frombuffer(b, t, nbones, bones)
        self.parents = q['p'].astype(int).tolist()
        self._rest = q['t'].astype(float), q['r'] / 16384.0 * (np.pi / 2), q['s'].astype(float)
        self.inv_bind = np.tile(np.eye(4), (nbones, 1, 1))
        table = struct.unpack_from('<%dH' % ninv, b, inv_table)
        if ninv:
            self.inv_bind[list(table)] = np.frombuffer(b, '<f4', 16 * ninv, inv).reshape(-1, 4, 4).transpose(0, 2, 1)
        self.names = ['bone%02d' % i for i in range(nbones)]
        self.roles, self.targets = [], []  # bones by function; the game looks them up by position in the table
        for i in range(ntargets):
            o, n = u32s(b, targets + 8 * i, 2)
            e = struct.unpack_from('<%dH' % (2 * n), b, o)
            self.roles.append(dict(zip(e[1::2], e[0::2])))
            self.targets.append(e[0::2])
        self.attachments = [struct.unpack_from('<2H', b, attach + 64 * nattach + 4 * i) for i in range(nattach)]
        self.uv_animations = [struct.unpack_from('<2H2f', b, uvs + 16 * i) for i in range(nuv)]
        self.swaps = [struct.unpack_from('<2h', b, swaps + 8 * i + 4) for i in range(nswaps)]
        self.swap = None  # active texture swap
        # bit masks of mesh groups: the ones not reserved for some action, and the ones seen at rest
        self.allowed = self.visible = -1
        self.variants = ()  # groups that only the code of the game shows

        self.materials, self.meshes, self.group_count = [], [], ngroups
        known = {}
        for g in range(ngroups):
            o, count, _, us, vs, uo, vo = struct.unpack_from('<I2H4f', b, groups + 24 * g)
            for k in range(count):
                m = self._read_mesh(b, o + 40 * k, table, known)
                if m is not None:
                    m.name, m.group = 'group%d_mesh%02d' % (g, k), g
                    m.uv = m.uv * (us, vs) + (uo, vo)
                    self.meshes.append(m)
        self.bind_world = self.world(*self.rest())

    def _read_mesh(self, b, o, table, known):
        subs, nsubs, features, specular, diffuse, ambient, emissive, power, texture, _, _, _, effect, uv = \
            struct.unpack_from('<IHHIIIIfhHIHBB', b, o)
        mat = Material()
        mat.texture, mat.features, mat.power = texture, features & ~SKINNING, power
        for name, v in (('specular', specular), ('diffuse', diffuse), ('ambient', ambient), ('emissive', emissive)):
            setattr(mat, name, tuple(v >> s & 255 for s in (0, 8, 16, 24)))
        mat.effect_group, mat.uv_animation = effect, uv
        if mat.key not in known:
            known[mat.key] = len(self.materials)
            self.materials.append(mat)
        parts, tris, base, bones = [], [], 0, []
        for i in range(nsubs):
            p = o_sub = subs + 36 * i
            nbones, nprims, fmt, indexed, prims = struct.unpack_from('<2H3I', b, p)
            ids = struct.unpack_from('<8H', b, o_sub + 0x10)[:max(nbones, 1)]
            layout = Layout(fmt)
            if 'pos' not in layout.at:
                continue
            chunks = []
            if indexed:
                lists = []
                for k in range(nprims):
                    prim, n, at, _size = struct.unpack_from('<2H2I', b, prims + 16 * k)
                    lists.append((prim, np.frombuffer(b, '<u2' if layout.index == 2 else 'u1', n, at)))
                count = max((int(v.max()) + 1 for _, v in lists if len(v)), default=0)
                chunks.append(layout.decode(b[indexed:indexed + count * layout.stride], count))
                tris += [_triangles(v, prim) + base for prim, v in lists]
                base += count
            else:
                raw = []
                for k in range(nprims):
                    prim, n, at, _size = struct.unpack_from('<2H2I', b, prims + 16 * k)
                    raw.append(b[at:at + n * layout.stride])
                    tris.append(_run(prim, n) + base)
                    base += n
                raw = b''.join(raw)
                chunks.append(layout.decode(raw, len(raw) // layout.stride))
            local = [table[x] if x < len(table) else 0 for x in ids]
            bones += [x for x in local if x not in bones]
            parts += [(c, local) for c in chunks]
        if not parts or not base:
            return None
        m = Mesh()
        m.material, m.palette = known[mat.key], bones

        def join(key, width, default):
            if not any(key in c for c, _ in parts):
                return None
            return np.concatenate([c.get(key, np.full((len(c['pos']), width), default)) for c, _ in parts])
        m.pos = np.concatenate([c['pos'] for c, _ in parts])
        uv = join('uv', 2, 0.0)
        m.uv = uv if uv is not None else np.zeros((base, 2))
        m.color, m.normal = join('color', 4, 255), join('normal', 3, 0.0)
        # without this flag a lit material ignores the vertex colors
        if m.color is not None and features & LIT and not features & VERTEX_COLORS:
            m.color = None
        m.weights = None
        if len(bones) > 1:
            m.weights = np.zeros((base, len(bones)))
            at = 0
            for c, local in parts:
                n = len(c['pos'])
                w = c.get('weight')
                if w is None:
                    m.weights[at:at + n, bones.index(local[0])] = 1
                else:
                    for k in range(min(w.shape[1], len(local))):
                        m.weights[at:at + n, bones.index(local[k])] += w[:, k]
                at += n
        t = np.concatenate(tris) if tris else np.zeros((0, 3), np.int64)
        p = m.pos[t]
        ok = (p[:, 0] != p[:, 1]).any(1) & (p[:, 1] != p[:, 2]).any(1) & (p[:, 0] != p[:, 2]).any(1)
        m.triangles = np.ascontiguousarray(t[ok], np.uint32)
        return m

    # -- pose

    def rest(self):
        return self._rest

    @staticmethod
    def local(t, r, s):
        m = euler(r)
        m[:, :3, :3] *= np.asarray(s)[:, None, :]
        m[:, :3, 3] = t
        return m

    def world(self, t, r, s):
        w = self.local(t, r, s)
        for i, p in enumerate(self.parents):
            if 0 <= p < i:
                w[i] = w[p] @ w[i]
        return w

    def skin(self, mesh, world, normals=False):
        """World space positions (and normals)."""
        mats = (world[mesh.palette] @ self.inv_bind[mesh.palette])[:, :3, :]
        if mesh.weights is None:
            m = mats[0]
            pos = mesh.pos @ m[:, :3].T + m[:, 3]
            nrm = mesh.normal @ m[:, :3].T if normals and mesh.normal is not None else None
        else:
            m = (mesh.weights @ mats.reshape(len(mats), 12)).reshape(-1, 3, 4)
            pos = np.einsum('nij,nj->ni', m[:, :, :3], mesh.pos) + m[:, :, 3]
            nrm = np.einsum('nij,nj->ni', m[:, :, :3], mesh.normal) if normals and mesh.normal is not None else None
        if nrm is not None:
            nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1), 1e-9)[:, None]
        return (pos, nrm) if normals else pos

    # -- materials

    def set_groups(self, actions, visibility):
        """Find which mesh groups are off by default: the ones that an action has to switch on."""
        first = {}
        for _, _, _, anim, effect in actions:
            seen = {}
            for fn, _, args in [x for x in anim if x[0] == 0x14] + [x for x in effect if x[0] == 0x20]:
                if len(args) >= 4:
                    group, on = struct.unpack_from('<2H', args)
                    seen.setdefault(group, on)
            for group, on in seen.items():
                first.setdefault(group, on)
        self.allowed = -1
        for group, on in first.items():
            if on and group < 63:
                self.allowed &= ~(1 << group)
        for group in self.variants:
            self.allowed &= ~(1 << group)
        self.visible = self.allowed & (visibility.default if visibility else -1)

    def texture_of(self, material, swaps=0):
        t = self.materials[material].texture
        for i, (old, new) in enumerate(self.swaps if swaps else ()):
            if swaps >> i & 1 and old == t:
                t = new
                break
        if self.swap is not None and self.swaps[self.swap][0] == t:
            t = self.swaps[self.swap][1]
        return t if t >= 0 else None

    def uv_offset(self, material, frame):
        """Scroll of a material at a frame, or None."""
        i = self.materials[material].uv_animation
        if not 0 < i < len(self.uv_animations):
            return None
        mode, frames, u, v = self.uv_animations[i]
        if mode == 0 or not (u or v):
            return None
        if mode == 1 or not frames:
            return (u * frame) % 1.0, (v * frame) % 1.0
        if mode == 2:
            a = 2 * np.pi * frame / frames
            return u * np.cos(a), v * np.sin(a)
        k = int(frame) // frames
        return (u * k) % 1.0, (v * k) % 1.0

    def stats(self):
        return {'bones': len(self.parents), 'meshes': len(self.meshes), 'groups': self.group_count,
                'vertices': sum(len(m.pos) for m in self.meshes),
                'triangles': sum(len(m.triangles) for m in self.meshes),
                'materials': len(self.materials), 'textures': self.texture_count}


# ---------------------------------------------------------------- animations

class AnimationSet:
    """Every animation of a container: keys are shared through tables."""

    def __init__(self, b):
        if u32s(b, 0, 1)[0] != 0x86000001:
            raise FormatError('not an animation container')
        self.count, self.bones, self.move_with_root = struct.unpack_from('<3H', b, 4)
        duration, times, rotation, vectors = u32s(b, 12, 4)
        t = np.dtype([('ts', '<u4'), ('tt', '<u4'), ('tr', '<u4'), ('s', '<u4'), ('r', '<u4'), ('t', '<u4'),
                      ('ns', '<u2'), ('nr', '<u2'), ('nt', '<u2'), ('_', '<u2')])
        self.channels = np.frombuffer(b, t, self.count * self.bones, 0x1C).reshape(self.count, self.bones)
        self.vectors = np.frombuffer(b, '<f4', (rotation - vectors) // 12 * 3, vectors).reshape(-1, 3).astype(float)
        self.rotations = np.frombuffer(b, '<i2', (times - rotation) // 6 * 3, rotation).reshape(-1, 3) \
            / 16384.0 * (np.pi / 2)
        self.times = np.frombuffer(b, '<u2', (duration - times) // 2, times).astype(float)
        self.durations = struct.unpack_from('<%dH' % self.count, b, duration)

    def bake(self, index):
        """(frames, bones, 9): translation, rotation and scale of every frame."""
        frames = max(self.durations[index], 1)
        x = np.arange(frames)
        out = np.empty((frames, self.bones, 9))
        for i, c in enumerate(self.channels[index]):
            for at, table, first, key, n in ((0, self.vectors, c['t'], c['tt'], c['nt']),
                                             (3, self.rotations, c['r'], c['tr'], c['nr']),
                                             (6, self.vectors, c['s'], c['ts'], c['ns'])):
                if n < 2:
                    out[:, i, at:at + 3] = table[first]
                    continue
                v = table[first:first + n]
                k = self.times[key:key + n]
                if at == 3:  # the game goes through the shortest path
                    v = np.unwrap(v, axis=0)
                for j in range(3):
                    out[:, i, at + j] = np.interp(x, k, v[:, j])
        return out


class Visibility:
    """Mesh groups shown during each animation (weapons and hands, usually)."""

    def __init__(self, b):
        _, count, self.left, self.right = struct.unpack_from('<4H', b)
        self.animations = []
        for i in range(count):
            o, nl, nr = struct.unpack_from('<I2H', b, 8 + 8 * i)
            k = [struct.unpack_from('<2H', b, o + 4 * j) for j in range(nl + nr)]
            self.animations.append((k[:nl], k[nl:]))

    @staticmethod
    def _state(keys, disable, frames):
        lowest = disable & -disable
        out = np.full(frames, lowest, np.int64)
        for t, flags in keys:
            out[t:] = flags or lowest
        return out

    def bake(self, index, frames):
        """Bit mask of visible groups for each frame."""
        left, right = self.animations[index]
        return self._state(left, self.left, frames) | self._state(right, self.right, frames) | ~(self.left | self.right)

    @property
    def default(self):
        """Without keys each hand shows its first group: open and empty."""
        return ~(self.left | self.right) | self.left & -self.left | self.right & -self.right


class Motion:
    """One animation of an AnimationSet, ready to be baked for a model."""

    def __init__(self, name, group, index, visibility=None):
        self.name, self.set, self.index, self.visibility = name, group, index, visibility
        self.frames = max(group.durations[index], 1)

    def matches(self, model):
        return self.set.bones == len(model.parents)

    def bake(self, model=None):
        return BakedMotion(self, model)


class BakedMotion:
    props, uv, loops = (), {}, True

    def __init__(self, motion, model=None):
        self.trs = motion.set.bake(motion.index)
        self.frames = len(self.trs)
        self.groups = None
        v = motion.visibility
        if v is not None and motion.index < len(v.animations):
            self.groups = v.bake(motion.index, self.frames)
            if model is not None:
                self.groups &= model.allowed
        elif model is not None:
            self.groups = np.full(self.frames, model.visible, np.int64)

    def pose(self, frame):
        a = self.trs[frame % self.frames]
        return a[:, 0:3], a[:, 3:6], a[:, 6:9]

    def shows(self, group, frame):
        return self.groups is None or group > 62 or bool(self.groups[frame % self.frames] >> group & 1)

    def alpha(self, _effect_group, _frame):
        return 1.0

    def active_swaps(self, _frame):
        return 0

    def scroll(self, _uv_animation, _frame):
        return None


# ---------------------------------------------------------------- actions

ANIMATION_FUNCTIONS = {
    0: 'End', 1: 'Next', 2: 'Goto', 5: 'TransitionToAnimation5', 6: 'TransitionToAnimation6',
    7: 'EndAnimationPlayback', 8: 'InitAnimationPlayback', 9: 'SetFlags', 0xA: 'InitCountdown',
    0xB: 'CheckCountdown', 0xC: 'SetBossHitTarget', 0xE: 'SetAnimSpeed', 0xF: 'PlayAnimation',
    0x10: 'SetAnimStartFrame', 0x14: 'SetMeshGroupVisibility', 0x15: 'WaitAfter', 0x16: 'WaitBefore',
    0x17: 'EnableTextureSwap', 0x18: 'DisableTextureSwap', 0x19: 'EnableEffect', 0x1B: 'SetComboTransitionFrames',
}
EFFECT_FUNCTIONS = {
    0: 'End', 1: 'SetFlags', 2: 'EnableEffect', 3: 'OpacityTransition', 4: 'OpacityTransition',
    6: 'OpacityTransition', 7: 'PlaySound', 8: 'PlayRandomSound', 0xA: 'PlayUVAnimation', 0xB: 'OpacityTransition',
    0x14: 'EnableEffect', 0x19: 'Slowdown', 0x1A: 'EnableDisplayEffect', 0x1B: 'EnableEffect',
    0x1D: 'AnimateCamera', 0x1E: 'MoveRootBone', 0x1F: 'AnimateCamera', 0x20: 'SetMeshGroupVisibility',
    0x21: 'EnableJutsuEffect', 0x22: 'SetTextureSwap',
}


def _nodes(b, o, effect):
    """[(function, frame, argument bytes)]"""
    out = []
    while o + 4 <= len(b):
        if effect:
            fn, step, frame = struct.unpack_from('<BBH', b, o)
        else:
            fn, step, frame = struct.unpack_from('<HBB', b, o)
        if step > 0x7F or fn > 0x1FF:
            break
        out.append((fn, frame, bytes(b[o + 4:o + 4 * max(step, 1)])))
        if not step or not fn:
            break
        o += 4 * step
    return out


def read_actions(b):
    """[(category, index, name, animation nodes, effect nodes)]"""
    out = []
    for c in range(4):
        o, n = u32s(b, 8 * c, 2)
        for i in range(n):
            anim, name, effect, _ = struct.unpack_from('<4H', b, o + 8 * i)
            if not name:
                continue
            text = bytes(b[name:b.find(b'\0', name)]).decode('cp932', 'replace')
            out.append((c, i, text, _nodes(b, anim, False) if anim else [], _nodes(b, effect, True) if effect else []))
    return out


def animation_names(actions):
    """{animation index: name of the first action that plays it}"""
    out = {}
    for _, _, name, nodes, _ in actions:
        k = 0
        for fn, _, args in nodes:
            if fn in (5, 6, 0xF) and len(args) >= 2:
                a, = struct.unpack_from('<H', args)
                if a not in out:
                    out[a] = name + ('_%d' % (k + 1) if k else '')
                    k += 1
    return out


def dump_actions(actions):
    lines = []
    for c, i, name, anim, effect in actions:
        lines.append('[%d:%d] %s' % (c, i, name))
        for title, nodes, functions in (('anim', anim, ANIMATION_FUNCTIONS), ('effect', effect, EFFECT_FUNCTIONS)):
            for fn, frame, args in nodes:
                if fn:
                    words = ' '.join('%04X' % x for x in struct.unpack('<%dH' % (len(args) // 2), args))
                    lines.append('    %-6s %s%s %s' % (title, 'frame %-4d ' % frame if title == 'effect' else '',
                                                       functions.get(fn, 'func_%02X' % fn), words))
    return lines
