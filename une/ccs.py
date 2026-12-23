"""CCS files, the format of the CyberConnect2 engine used by every Ultimate Ninja game (and by the cutscenes of Impact).

A file is a table of names and a list of chunks: skeletons (clumps), models, textures, palettes, animations...
Everything refers to the names, also to the ones of other files ("external" objects), so an animation can
move the skeleton of any character. scene.py puts the files together.
"""
import struct

import numpy as np
from PIL import Image

OBJECT, OBJECT_FRAME, OBJECT_CONTROL = 0x100, 0x101, 0x102
MATERIAL, MATERIAL_FRAME, MATERIAL_CONTROL = 0x200, 0x201, 0x202
TEXTURE, CLUT, CAMERA, CAMERA_FRAME, CAMERA_CONTROL = 0x300, 0x400, 0x500, 0x502, 0x503
ANIMATION, MODEL, CLUMP, EXTERNAL, EFFECT = 0x700, 0x800, 0x900, 0xA00, 0xE00
MORPH, MORPH_FRAME, MORPH_CONTROL, ANIMATED, BINARY, FRAME = 0x1900, 0x1901, 0x1902, 0x2000, 0x2400, 0xFF01
AMBIENT_FRAME, LIGHT_FRAME, LIGHT_CONTROL, OUTLINE_FRAME, CEL_FRAME = 0x601, 0x602, 0x603, 0x1A01, 0x1B01
OUTLINE, CEL = 0x1A00, 0x1B00
STREAM = 5
CHUNKS = {
    1: 'header', 2: 'names', 3: 'setup', 5: 'stream', 0x100: 'object', 0x101: 'object frame', 0x102: 'object keys',
    0x108: 'note', 0x200: 'material', 0x201: 'material frame', 0x202: 'material keys', 0x300: 'texture',
    0x400: 'palette', 0x500: 'camera', 0x502: 'camera frame', 0x503: 'camera keys', 0x600: 'light',
    0x601: 'ambient frame', 0x602: 'distant light frame', 0x603: 'distant light keys', 0x604: 'direct light frame',
    0x605: 'direct light keys', 0x606: 'spot light frame', 0x607: 'spot light keys', 0x608: 'omni light frame',
    0x609: 'omni light keys', 0x700: 'animation', 0x800: 'model', 0x802: 'vertex frame', 0x803: 'normal frame',
    0x900: 'skeleton', 0xA00: 'external object', 0xB00: 'collision', 0xC00: 'box', 0xD00: 'particle',
    0xD80: 'particle animation', 0xD90: 'particle generator', 0xE00: 'effect', 0x1000: 'blit group',
    0x1100: 'frame buffer page', 0x1200: 'frame buffer rectangle', 0x1300: 'point', 0x1400: 'point and rotation',
    0x1700: 'layer', 0x1800: 'shadow', 0x1801: 'shadow frame', 0x1900: 'morph', 0x1901: 'morph frame',
    0x1902: 'morph keys', 0x1A00: 'outline', 0x1A01: 'outline frame', 0x1B00: 'cel shade', 0x1B01: 'cel shade frame',
    0x1C00: 'tone shade', 0x1C01: 'tone shade frame', 0x1D00: 'blur', 0x1D01: 'blur frame', 0x1F00: 'sprites',
    0x2000: 'animated object', 0x2200: 'sound', 0x2201: 'sound frame', 0x2300: 'dynamics', 0x2400: 'binary',
    0x2700: 'sprite data', 0xFF01: 'frame'}


class CcsError(ValueError):
    pass


def is_ccs(b):
    return b[:4] == b'\1\0\xcc\xcc' and b[8:12] == b'CCSF'


def _u32(b, at, n=1):
    return struct.unpack_from('<%dI' % n, b, at)


class Texture:
    __slots__ = 'data', 'at', 'clut', 'kind', 'flags', 'width', 'height', 'end'

    def __init__(self, b, at):
        self.data = b
        self.clut, _, self.flags, self.kind, mips, _, w, h = struct.unpack_from('<IIBBBBBB', b, at + 4)
        if self.kind not in (0, 0x13, 0x14) or w > 11 or h > 11:
            raise CcsError('unknown texture format %02X' % self.kind)
        self.width, self.height = 1 << w, 1 << h
        self.at = at + 28
        self.end = self.at + 4 * _u32(b, at + 24)[0]
        for _ in range(mips):
            if self.end + 8 <= len(b):
                self.end += 8 + 4 * _u32(b, self.end + 4)[0]

    def info(self):
        return '%d x %d, %s' % (self.width, self.height, {0: '32 bits', 0x13: '256 colors', 0x14: '16 colors'}[self.kind])

    def pixels(self):
        """Palette numbers, first line at the top."""
        n = self.width * self.height
        size = {0: 4 * n, 0x13: n, 0x14: (n + 1) // 2}[self.kind]
        raw = np.frombuffer(self.data, np.uint8, min(size, len(self.data) - self.at), self.at)
        if len(raw) < size:
            raw = np.concatenate([raw, np.zeros(size - len(raw), np.uint8)])
        if self.kind == 0:
            return raw.reshape(self.height, self.width, 4)[::-1]
        if self.kind == 0x14:
            out = np.empty(2 * size, np.uint8)
            out[0::2], out[1::2] = raw & 15, raw >> 4
            raw = out[:n]
        return raw.reshape(self.height, self.width)[::-1]

    def image(self, palette):
        px = self.pixels()
        if self.kind == 0:
            px = _colors(px.reshape(-1, 4)).reshape(px.shape)
        elif palette is None:
            px = np.dstack([px * (17 if self.kind == 0x14 else 1)] * 3 + [np.full_like(px, 255)])
        else:
            px = palette[np.minimum(px, len(palette) - 1)]
        return Image.fromarray(np.ascontiguousarray(px), 'RGBA')


def _colors(c):
    """The full opacity is 128 in the files."""
    c = c.copy()
    c[:, 3] = np.minimum(c[:, 3].astype(np.uint16) * 2, 255)
    return c


class Mesh:
    """Vertices of one material. Each vertex has a position for every bone that moves it (one or two)."""
    __slots__ = 'material', 'bones', 'weights', 'pos', 'normals', 'colors', 'uv', 'triangles'

    def __init__(self, material, bones, weights, pos, normals, colors, uv, flags):
        self.material, self.bones, self.weights = material, bones, weights
        self.pos, self.normals, self.colors, self.uv = pos, normals, colors, uv
        self.triangles = _triangles(flags) if flags is not None else None


def _triangles(flags):
    """Triangle strips: 1 and 2 start one (2 with the sides changed), 0 draws a triangle with the two before."""
    n = np.arange(len(flags))
    start = np.maximum.accumulate(np.where(flags != 0, n, -1))
    k = n[(flags == 0) & (n >= 2)]
    odd = ((k - start[k] - 1) & 1).astype(bool) ^ (flags[np.maximum(start[k], 0)] == 2)
    a, c = np.where(odd, k, k - 2), np.where(odd, k - 2, k)
    return np.stack([a, k - 1, c], 1)


class Model:
    __slots__ = 'index', 'kind', 'flags', 'count', 'scale', 'blend', 'lookup', 'meshes', 'end', 'nearer', 'outline', 'cel', 'old'

    def __init__(self, b, at, version):
        self.index, self.scale, self.kind, self.flags, self.count, blend, _, nearer, lookup, _, _ = \
            struct.unpack_from('<IfBBHBBhBBH', b, at)
        self.old = version < 0x120
        self.blend = 'add' if blend & 1 else 'sub' if blend & 2 else ''
        # eyes and mouths are drawn as if they were a bit nearer, so the face does not hide them
        self.nearer = max(-nearer / (256 if version >= 0x122 else 1), 0)
        self.outline = None  # (width, color)
        if self.flags & 8:
            self.outline = (struct.unpack_from('<f', b, at + 24)[0], tuple(b[at + 20:at + 23])) if version > 0x110 else (1.0, (0, 0, 0))
        self.cel = bool(self.flags & 0x10 and self.kind & 5)  # the other kinds of models have no light
        p = at + 20 + (8 if version > 0x110 else 0)
        self.lookup = None
        if self.kind & 4 and not self.kind & 1 and version > 0x111:
            self.lookup = list(b[p:p + lookup])
            p += (lookup + 3) & ~3
        self.meshes = []
        scale = self.scale / 4096
        for _ in range(self.count):
            if self.kind & 2:
                p = self._list(b, p)
            elif self.kind & 4:
                p = self._skinned(b, p, scale)
            elif self.kind & 8:
                p = self._shadow(b, p, scale)
            else:
                p = self._rigid(b, p, scale)
        self.end = p

    @staticmethod
    def _take(b, p, kind, n, width):
        size = np.dtype(kind).itemsize * width * n
        if p + size > len(b):
            raise CcsError('model with more vertices than the file')
        return np.frombuffer(b, kind, n * width, p).reshape(n, width), p + size

    def _rigid(self, b, p, scale):
        parent, material, n = _u32(b, p, 3)
        pos, p = self._take(b, p + 12, '<i2', n, 3)
        p = (p + 3) & ~3
        normal, p = self._take(b, p, 'i1', n, 4)
        color = uv = None
        if not self.flags & 2:
            color, p = self._take(b, p, np.uint8, n, 4)
            color = np.minimum(color.astype(np.uint16) * 2, 255).astype(np.uint8)
        if not self.flags & 4:
            uv, p = self._take(b, p, '<i2', n, 2)
        m = Mesh(material, np.array([[parent]]), None, pos[:, None] * scale, normal[:, None, :3] / 127, color, _uv(uv, n), normal[:, 3])
        if self.old:  # the strips of the first game do not say which side is the front
            t = m.triangles
            v = pos.astype(float)
            face = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
            back = np.einsum('ij,ij->i', face, normal[t, :3].astype(float).sum(1)) < 0
            m.triangles = np.where(back[:, None], t[:, ::-1], t)
        self.meshes.append(m)
        return p

    def _shadow(self, b, p, scale):
        n, corners = _u32(b, p, 2)
        pos, p = self._take(b, p + 8, '<i2', n, 3)
        return ((p + 3) & ~3) + 4 * corners  # volumes for the stencil, there is nothing to see

    def _skinned(self, b, p, scale):
        material, n, stored = _u32(b, p, 3)
        p += 12
        if not stored:  # everything follows one bone
            bone, = _u32(b, p)
            pos, p = self._take(b, p + 4, '<i2', n, 3)
            p = (p + 3) & ~3
            normal, p = self._take(b, p, 'i1', n, 4)
            uv, p = self._take(b, p, '<i2', n, 2)
            self.meshes.append(Mesh(material, np.array([[bone]]), None, pos[:, None] * scale, normal[:, None, :3] / 127,
                                    None, _uv(uv, n), normal[:, 3]))
            return p
        v, p = self._take(b, p, '<i2', stored, 4)
        normal, p = self._take(b, p, 'i1', stored, 4)
        uv, p = self._take(b, p, '<i2', n, 2)
        q = v[:, 3].astype(np.uint16)
        # bit 9 is on in the last bone of each vertex
        last = (q >> 9 & 1).astype(bool)
        first = np.flatnonzero(np.concatenate([[True], last[:-1]]))
        if len(first) != n:
            raise CcsError('damaged skin: %d vertices instead of %d' % (len(first), n))
        width = int(np.diff(np.append(first, stored)).max())
        take = np.minimum(first[:, None] + np.arange(width), stored - 1)
        inside = first[:, None] + np.arange(width) < np.append(first[1:], stored)[:, None]
        w = (q[take] & 0x1FF) / 256 * inside
        self.meshes.append(Mesh(material, (q[take] >> 10).astype(int) * inside, w, v[take, :3] * scale,
                                normal[take, :3] / 127, None, _uv(uv, n), normal[first, 3]))
        return p

    def _list(self, b, p):
        """Vertices in separate arrays, with a list of triangles or strips (few models)."""
        material, sections = _u32(b, p, 2)
        p += 8
        got = {}
        for _ in range(sections):
            flags, kind, _, n, scale = struct.unpack_from('<BBHIf', b, p)
            p += 12
            if kind == 0:
                v, p = self._take(b, p, 'i1', n, 3)
                got.setdefault('normals', []).append(v)  # one block for each block of positions
            elif kind == 1:
                got['uv'], p = self._take(b, p, '<i2', n, 2)
            elif kind == 7:
                got['flags'], p = self._take(b, p, np.uint8, n, 1)
            elif kind == 8:
                got['index'], p = self._take(b, p, '<u2', n, 1)
            elif kind == 32:
                v, p = self._take(b, p, '<i2', n, 4)
                got.setdefault('v', []).append((v, flags - 32, scale / 4096))
            elif kind == 33:
                p += 4
            else:
                raise CcsError('unknown model section %d' % kind)
            p = (p + 3) & ~3
        parts = []
        normals = []
        for k, (v, width, scale) in enumerate(got.get('v', ())):
            q = v[:, 3].astype(np.uint16).reshape(-1, width)
            pad = (0, 0), (0, 2 - width)
            parts.append((np.pad(v[:, :3].reshape(-1, width, 3) * scale, (*pad, (0, 0))),
                          np.pad((q >> 10).astype(int), pad), np.pad((q & 0x1FF) / 256, pad)))
            if len(got.get('normals', ())) > k and len(got['normals'][k]) == len(v):
                normals.append(np.pad(got['normals'][k].reshape(-1, width, 3) / 127, (*pad, (0, 0))))
        if parts and 'index' in got:
            pos, bones, weights = (np.concatenate(x) for x in zip(*parts))
            index, flags = got['index'][:, 0].astype(int), got.get('flags')
            n = min(len(index), len(flags) if flags is not None else len(index))
            index = index[:n]
            uv = got.get('uv')
            uv = uv[index] if uv is not None and len(uv) == len(pos) else uv[:n] if uv is not None and len(uv) >= n else None
            normals = np.concatenate(normals)[index] if len(normals) == len(parts) else None
            m = Mesh(material, bones[index], weights[index], pos[index], normals, None, _uv(uv, n),
                     flags[:n, 0].astype(np.int8) if flags is not None else None)
            if m.triangles is None:
                m.triangles = np.arange(n // 3 * 3).reshape(-1, 3)
            self.meshes.append(m)
        return p


def _uv(uv, n):
    """1 is the size of the texture and the first line is the bottom one: turned to the usual top."""
    if uv is None:
        return np.zeros((n, 2), np.float32)
    uv = uv / np.float32(256)
    uv[:, 1] = 1 - uv[:, 1]
    return uv


class Effect:
    """Flat picture that always faces the camera, with a list of places of its texture."""
    __slots__ = 'texture', 'blend', 'box', 'scale', 'frames'

    def __init__(self, b, at):
        self.texture, blend = struct.unpack_from('<IB', b, at + 4)
        self.blend = 'add' if blend & 1 else 'sub' if blend & 2 else ''
        self.box = struct.unpack_from('<4f', b, at + 16)  # left, bottom, right, top
        self.scale = tuple(x / 4096 for x in struct.unpack_from('<2h', b, at + 32))


class Track:
    """Values of an object along an animation: one row per frame that has a value."""
    __slots__ = 'pos', 'rot', 'quat', 'scale', 'alpha', 'x_first'

    def __init__(self):
        self.x_first = False  # order of the angles: only the cameras saved frame by frame begin with X
        self.pos = self.rot = self.quat = self.scale = self.alpha = None


class Animation:
    """An animation chunk, or the stream of a scene. The tracks are only read when they are needed."""

    def __init__(self, ccs, name, frames, at, end, stream=False):
        self.ccs, self.name, self.at, self.end, self.stream = ccs, name, at, end, stream
        self.frames, self._read = max(frames, 1), False
        self.loop = False

    def read(self):
        if self._read:
            return self
        self._read = True
        b, p = self.ccs.data, self.at
        self.objects, self.cameras, self.materials, self.morphs = {}, {}, {}, {}
        self.ambient, self.light, self.outlines, self.cels = None, None, [], []
        ambient, light = [], []
        rows, cams, mats, morphs, frame, last = {}, {}, {}, {}, 0, 0
        while p + 8 <= self.end:
            kind, mark, n = struct.unpack_from('<HHI', b, p)
            if mark != 0xCCCC and (mark or kind not in CHUNKS):  # the sounds of a scene have no mark
                break
            d = p + 8
            p = d + 4 * n
            if kind == FRAME:
                frame, = struct.unpack_from('<i', b, d)
                if frame < 0:
                    self.loop = frame == -2
                    break
                last = max(last, frame)
            elif kind == OBJECT_FRAME:
                index, flags = _u32(b, d, 2)
                if flags & 0xFFE:
                    v, q = [], d + 8
                    for i in range(10):
                        if flags >> i + 1 & 1:
                            v.append(float(i > 5))
                        else:
                            v.append(struct.unpack_from('<f', b, q)[0])
                            q += 4
                else:
                    v = struct.unpack_from('<10f', b, d + 8)
                rows.setdefault(index, []).append((frame, v))
            elif kind == OBJECT_CONTROL:
                self.objects[_u32(b, d)[0]] = self._keys(b, d, frame)
            elif kind == CAMERA_FRAME:
                cams.setdefault(_u32(b, d)[0], []).append((frame, struct.unpack_from('<8f', b, d + 8)))
            elif kind == CAMERA_CONTROL:
                index, flags = _u32(b, d, 2)
                q, t = d + 8, Track()
                t.pos, q = _vector(b, q, flags, 3)
                t.rot, t.quat, q = _rotation(b, q, flags >> 3)
                t.alpha, q = _vector(b, q, flags >> 6, 1)
                self.cameras[index] = t
            elif kind == MATERIAL_FRAME:
                index, flags = _u32(b, d, 2)
                old = self.ccs.version < 0x120
                v = [0.0, 0.0, 1.0, 1.0]
                q = d + 8
                for bit, places in ((1, (0,)), (2, (1,))) if old else ((1, (0, 1)), (2, (2, 3))):
                    if not flags & bit:
                        for i in places:
                            v[i], = struct.unpack_from('<f', b, q)
                            q += 4
                mats.setdefault(index, []).append((frame, v))
            elif kind == MATERIAL_CONTROL:
                index, flags = _u32(b, d, 2)
                q, t = d + 8, []
                for i in range(4):
                    v, q = _vector(b, q, flags >> 3 * i, 1)
                    t.append(v)
                self.materials[index] = t
            elif kind == MORPH_CONTROL:
                index, count = _u32(b, d, 2)
                q = d + 8
                for _ in range(count):
                    target, flags = _u32(b, q, 2)
                    v, q = _vector(b, q + 8, flags, 1)
                    self.morphs[index, target] = v
            elif kind == MORPH_FRAME:
                index, count = _u32(b, d, 2)
                for i in range(count):
                    target, value = struct.unpack_from('<If', b, d + 8 + 8 * i)
                    morphs.setdefault((index, target), []).append((frame, (1 - value,)))  # here it is the weight itself
            elif kind == AMBIENT_FRAME and n:
                ambient.append((frame, tuple(b[d:d + 3])))
            elif kind == LIGHT_FRAME and n >= 6:
                light.append((frame, struct.unpack_from('<3f', b, d + 8)))
            elif kind == LIGHT_CONTROL and n >= 2:
                rot, quat, _ = _rotation(b, d + 8, _u32(b, d + 4)[0] >> 3)
                self.light = rot or self.light
            elif kind == OUTLINE_FRAME and n >= 4:  # opacity and width
                self.outlines.append((frame, _u32(b, d)[0], struct.unpack_from('<2f', b, d + 8)))
            elif kind == CEL_FRAME and n >= 4 and _u32(b, d + 4)[0] == 2:  # opacity and size of the shadow
                self.cels.append((frame, _u32(b, d)[0], struct.unpack_from('<2f', b, d + 8)))
        self.frames = max(self.frames, last + 1)
        for index, r in rows.items():
            f, v = _rows(r)
            t = self.objects[index] = Track()
            t.pos, t.rot, t.scale, t.alpha = (f, v[:, :3]), (f, v[:, 3:6]), (f, v[:, 6:9]), (f, v[:, 9:10])
        for index, r in cams.items():
            f, v = _rows(r)
            t = self.cameras[index] = Track()
            t.x_first = True
            t.pos, t.rot, t.alpha = (f, v[:, :3]), (f, v[:, 3:6]), (f, v[:, 7:8])
        for index, r in mats.items():
            f, v = _rows(r)
            self.materials[index] = [(f, v[:, i:i + 1]) for i in range(4)]
        for key, r in morphs.items():
            self.morphs[key] = _rows(r)
        self.ambient = _rows(ambient) if ambient else None
        self.light = _rows(light) if light else self.light
        return self

    @staticmethod
    def _keys(b, d, frame):
        flags, = _u32(b, d + 4)
        q, t = d + 8, Track()
        t.pos, q = _vector(b, q, flags, 3)
        t.rot, t.quat, q = _rotation(b, q, flags >> 3)
        t.scale, q = _vector(b, q, flags >> 6, 3)
        t.alpha, q = _vector(b, q, flags >> 9, 1)
        return t


def _rows(r):
    """Track of the values that are written frame by frame. Each one lasts until the next one: an effect that is off in the
    frame 0 and on in the 150 does not appear little by little."""
    out = []
    for f, v in r:
        if out and f - out[-1][0] > 1:
            out.append((f - 1, out[-1][1]))
        out.append((f, v))
    return np.array([x[0] for x in out]), np.array([x[1] for x in out], float)


def _vector(b, p, mode, width):
    """(frames, values) of a channel: 1 is constant, 2 has keys, the other ones keep the value of the skeleton."""
    mode &= 7
    if mode == 1:
        return (np.zeros(1, int), np.frombuffer(b, '<f4', width, p).reshape(1, width).astype(float)), p + 4 * width
    if mode == 2:
        n, = _u32(b, p)
        a = np.frombuffer(b, '<f4', n * (width + 1), p + 4).reshape(n, width + 1)
        f = np.frombuffer(b, '<i4', n * (width + 1), p + 4).reshape(n, width + 1)[:, 0]
        return ((f, a[:, 1:].astype(float)) if n else None), p + 4 + 4 * n * (width + 1)
    return None, p


def _rotation(b, p, mode):
    if mode & 7 == 4:  # quaternions
        n, = _u32(b, p)
        a = np.frombuffer(b, '<f4', n * 5, p + 4).reshape(n, 5)
        f = np.frombuffer(b, '<i4', n * 5, p + 4).reshape(n, 5)[:, 0]
        return None, ((f, a[:, 1:].astype(float)) if n else None), p + 4 + 20 * n
    v, p = _vector(b, p, mode, 3)
    return v, None, p


class Ccs:
    """One file. The chunks are listed by their name number."""

    def __init__(self, data):
        if not is_ccs(data):
            raise CcsError('not a CCS file')
        self.data = b = data
        self._places = {}  # where the models that were read start
        self.name = b[12:44].split(b'\0')[0].decode('cp932', 'replace')
        self.version, = _u32(b, 44)
        p = 8 + 4 * _u32(b, 4)[0]
        kind, _, _, paths, names = struct.unpack_from('<HHIII', b, p)
        if kind != 2:
            raise CcsError('no name table')
        p += 16

        def text(at, n):
            return b[at:at + n].split(b'\0')[0].decode('cp932', 'replace')
        self.paths = [text(p + 32 * i, 32) for i in range(paths)]
        p += 32 * paths
        self.names = [text(p + 32 * i, 30) for i in range(names)]
        self.path_of = [struct.unpack_from('<H', b, p + 32 * i + 30)[0] for i in range(names)]
        p += 32 * names
        self.chunks = []  # (kind, name number, position of the content, end)
        self.objects, self.externals, self.animated, self.clumps = {}, {}, {}, {}
        self.materials, self.textures, self.cluts, self.effects, self.styles = {}, {}, {}, {}, {}
        self.morphs, self.cameras, self.animations, self.binaries = {}, {}, [], {}
        self.problems = []
        self._models, self._palettes = {}, {}
        self._read(p)

    def _is_chunk(self, p):
        b = self.data
        if b[p:p + 8] in (b'\3\0\0\0\0\0\0\0', b'\5\0\0\0\1\0\0\0'):  # these two do not always have the mark
            return True
        return p + 8 <= len(b) and b[p + 2] == 0xCC == b[p + 3] and (b[p] | b[p + 1] << 8) in CHUNKS

    def _read(self, p):
        b, count = self.data, len(self.names)
        while p + 8 <= len(b):
            kind, _, n = struct.unpack_from('<HHI', b, p)
            if not self._is_chunk(p):
                p = self._next(p)
                continue
            d = p + 8
            end = d + 4 * n
            index = _u32(b, d)[0] if n and d + 4 <= len(b) else 0
            if kind in (OUTLINE, CEL) and n >= 4:  # the number comes after the settings
                index = _u32(b, d + 4)[0]
            if kind == STREAM:
                self.chunks.append((kind, -1, d, len(b)))
                if index > 1:
                    self.animations.insert(0, Animation(self, self.name, index, d + 4, len(b), True))
                break
            if kind == TEXTURE:
                try:
                    self.textures[index] = t = Texture(b, d)
                    end = t.end
                except (CcsError, struct.error) as e:
                    self.problems.append(str(e))
            if not self._is_chunk(end):  # the size of some skinned models is not exact
                end = self._next(d if kind in (MODEL, TEXTURE) else end)
            self.chunks.append((kind, index, d, end))
            if index < count:
                self._chunk(kind, index, d, end)
            p = end

    def _next(self, p):
        b, p = self.data, p + 2
        while True:
            p = b.find(b'\xcc\xcc', p)
            if p < 0:
                return len(b)
            if (p - 2) % 4 == 0 and self._is_chunk(p - 2):
                return p - 14 if b[p - 14:p - 6] == b'\5\0\0\0\1\0\0\0' else p - 2
            p += 1

    def _chunk(self, kind, index, d, end):
        b = self.data
        words = (end - d) // 4
        if kind == OBJECT:
            self.objects[index] = _u32(b, d + 4, 3)  # parent, model, shadow
        elif kind == EXTERNAL:
            self.externals[index] = _u32(b, d + 4, 2)  # parent, object of the other file
        elif kind == ANIMATED:
            self.animated[index] = _u32(b, d + 4)[0]
        elif kind == MODEL:
            self._models[index] = d
        elif kind == CLUMP:
            n, = _u32(b, d + 4)
            if n <= words:
                bones = _u32(b, d + 8, n)
                rest = np.frombuffer(b, '<f4', 9 * n, d + 8 + 4 * n).reshape(n, 9).astype(float) \
                    if self.version > 0x110 and words >= 2 + 10 * n else None
                self.clumps[index] = bones, rest
        elif kind == MATERIAL:
            texture, alpha = struct.unpack_from('<If', b, d + 4)
            v = struct.unpack_from('<%dh' % (4 if self.version >= 0x120 else 2), b, d + 12)
            self.materials[index] = texture, alpha, [x / 4096 for x in v] + ([1.0, 1.0] if len(v) == 2 else [])
        elif kind in (OUTLINE, CEL) and words >= 4:
            _, _, blend, _, index, target, texture = struct.unpack_from('<4B3I', b, d)
            self.styles[index] = target, texture, blend  # target: the object that gets it, or 0 for all
        elif kind == CLUT:
            self.cluts[index] = d
        elif kind == EFFECT:
            self.effects[index] = Effect(b, d)
        elif kind == MORPH:
            self.morphs[index] = _u32(b, d + 4)[0]
        elif kind == CAMERA:
            self.cameras[index] = d
        elif kind == ANIMATION:
            frames, size = _u32(b, d + 4, 2)
            self.animations.append(Animation(self, self.names[index].removeprefix('ANM_'), frames, d + 12, end))
        elif kind == BINARY:
            self.binaries[index] = d + 4, end

    # -- content

    @property
    def models(self):
        return self._models.keys()

    def model(self, index):
        m = self._models[index]
        if isinstance(m, int):
            self._places[index] = m
            m = self._models[index] = Model(self.data, m, self.version)
        return m

    def volume(self, index):
        """(positions, triangles) of the closed shape that a bone uses for the shadow, None for the other models."""
        m, b, at = self.model(index), self.data, self._places.get(index)
        if m.kind != 8 or at is None:
            return None
        p, pos, tri = at + 20 + (8 if self.version > 0x110 else 0), [], []
        for _ in range(m.count):
            n, corners = _u32(b, p, 2)
            v, p = m._take(b, p + 8, '<i2', n, 3)
            t, p = m._take(b, (p + 3) & ~3, '<u4', corners // 3, 3)
            p += 4 * (corners % 3)
            tri.append(t.astype(int) + sum(map(len, pos)))
            pos.append(v * m.scale / 4096)
        return (np.concatenate(pos), np.concatenate(tri)) if pos else None

    def palette(self, index):
        """(n, 4) RGBA colors, or None."""
        if index not in self._palettes:
            d = self.cluts.get(index)
            if d is None:
                return None
            n, = _u32(self.data, d + 16)
            self._palettes[index] = _colors(np.frombuffer(self.data, np.uint8, 4 * n, d + 20).reshape(-1, 4))
        return self._palettes[index]

    def palettes_of(self, index):
        """Palettes made for a texture: the own one, then the other colors (same picture file, other name)."""
        own = self.textures[index].clut
        size = len(self.palette(own)) if own in self.cluts else {0x13: 256, 0x14: 16}.get(self.textures[index].kind)
        path = self.path_of[index]
        return ([own] if own in self.cluts else []) + [
            c for c in self.cluts if c != own and self.path_of[c] == path and path and len(self.palette(c)) == size]

    def image(self, index, clut=None):
        t = self.textures[index]
        return t.image(self.palette(t.clut if clut is None else clut))

    def path(self, index):
        """Source file of a name, like c/2nrt/max/2nrtbod1.max."""
        return self.paths[self.path_of[index]].lstrip(' #').replace('\\', '/').lower()

    def summary(self):
        """[(chunk name, how many)]"""
        n = {}
        for kind, *_ in self.chunks:
            n[kind] = n.get(kind, 0) + 1
        return [(CHUNKS.get(k, '%04X' % k), v) for k, v in sorted(n.items())]

    # -- changes

    def with_image(self, index, clut, image):
        """The file with another picture in a texture, of the same size. The palettes that share the texture keep their
        look: the pixels are grouped by what they have in all of them."""
        t = self.textures[index]
        if image.size != (t.width, t.height):
            raise CcsError('the picture has to be %d x %d' % (t.width, t.height))
        new = np.array(image.convert('RGBA'))
        b = bytearray(self.data)

        def stored(c):
            c = np.array(c).astype(int)
            c[..., 3] = (c[..., 3] * 128 + 127) // 255
            return c.astype(np.uint8).tobytes()
        if not t.kind:
            b[t.at:t.at + 4 * t.width * t.height] = stored(new[::-1])
            return bytes(b)
        size = 256 if t.kind == 0x13 else 16
        own = clut if clut is not None else t.clut
        palettes = self.palettes_of(index)
        shared = [i for i, x in self.textures.items() if i != index and set(self.palettes_of(i)) & set(palettes)]
        if own not in palettes:
            raise CcsError('the palette of this texture is in another file')
        if shared:  # the palette has to stay: the closest color of each pixel
            colors = self.palette(own).astype(float)
            flat, back = np.unique(new.reshape(-1, 4), axis=0, return_inverse=True)
            pick = np.concatenate([((x[:, None] - colors) ** 2).sum(2).argmin(1) for x in np.array_split(flat, len(flat) // 2000 + 1)])
            number = pick[back.reshape(-1)].reshape(new.shape[:2]).astype(np.uint8)
        else:
            looks = [new if p == own else np.array(self.image(index, p)) for p in palettes]
            flat, back, count = np.unique(np.concatenate(looks, 2).reshape(-1, 4 * len(looks)), axis=0, return_inverse=True, return_counts=True)
            size = min(size, *(len(self.palette(p)) for p in palettes))
            pick, colors = _cluster(flat.astype(float), count, size)
            number = pick[back.reshape(-1)].reshape(new.shape[:2]).astype(np.uint8)
            for k, p in enumerate(palettes):
                d = self.cluts[p] + 20
                b[d:d + 4 * size] = stored(np.round(colors[:, 4 * k:4 * k + 4]))
        number = number[::-1]

        def packed(n):
            n = n.reshape(-1)
            return (n if t.kind == 0x13 else n[0::2] | n[1::2] << 4).tobytes()
        raw = packed(number)
        b[t.at:t.at + len(raw)] = raw
        p, step = t.at + 4 * _u32(b, t.at - 4)[0], 2
        while p + 8 <= t.end:  # smaller copies
            n, small = 4 * _u32(b, p + 4)[0], number[::step, ::step]
            raw = packed(small) if small.size > 1 else b''
            if len(raw) <= n:
                b[p + 8:p + 8 + len(raw)] = raw
            p, step = p + 8 + n, step * 2
        return bytes(b)


def _cluster(points, weight, size):
    """k-means. Returns (group of each point, centers)."""
    if len(points) <= size:
        return np.arange(len(points)), np.concatenate([points, np.zeros((size - len(points), points.shape[1]))])
    order = np.argsort(-weight, kind='stable')
    centers = points[order[:1]]
    far = ((points - centers[0]) ** 2).sum(1)
    while len(centers) < size:  # start from colors that are far from each other
        k = int((far * np.sqrt(weight)).argmax())
        centers = np.concatenate([centers, points[k:k + 1]])
        far = np.minimum(far, ((points - points[k]) ** 2).sum(1))
    for _ in range(8):
        pick = np.concatenate([(-2 * x @ centers.T + (centers ** 2).sum(1)).argmin(1) for x in np.array_split(points, len(points) // 4000 + 1)])
        total = np.bincount(pick, weight, size)
        for k in range(points.shape[1]):
            s = np.bincount(pick, weight * points[:, k], size)
            centers[:, k] = np.where(total > 0, s / np.maximum(total, 1), centers[:, k])
    return pick, centers
