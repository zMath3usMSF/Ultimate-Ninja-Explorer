"""Export of models to binary glTF (.glb) with skeleton, textures and animations."""
import io
import json
import struct

import numpy as np

from .model import FPS


def _decompose(m):
    """(n, 4, 4) affine matrices -> translation, quaternion xyzw, scale."""
    t = m[:, :3, 3]
    a = m[:, :3, :3].copy()
    s = np.linalg.norm(a, axis=1)
    s[np.linalg.det(a) < 0, 0] *= -1  # mirrored nodes
    a = a / np.where(np.abs(s) < 1e-8, 1, s)[:, None, :]
    q = np.empty((len(m), 4))
    d = np.stack([1 + a[:, 0, 0] - a[:, 1, 1] - a[:, 2, 2], 1 - a[:, 0, 0] + a[:, 1, 1] - a[:, 2, 2],
                  1 - a[:, 0, 0] - a[:, 1, 1] + a[:, 2, 2], 1 + a[:, 0, 0] + a[:, 1, 1] + a[:, 2, 2]], 1)
    k = d.argmax(1)
    x, y, z = a[:, 2, 1] - a[:, 1, 2], a[:, 0, 2] - a[:, 2, 0], a[:, 1, 0] - a[:, 0, 1]
    xy, xz, yz = a[:, 0, 1] + a[:, 1, 0], a[:, 0, 2] + a[:, 2, 0], a[:, 1, 2] + a[:, 2, 1]
    rows = [np.stack(v, 1) for v in ((d[:, 0], xy, xz, x), (xy, d[:, 1], yz, y),
                                     (xz, yz, d[:, 2], z), (x, y, z, d[:, 3]))]
    for i in range(4):
        q[k == i] = rows[i][k == i]
    q /= np.maximum(np.linalg.norm(q, axis=1), 1e-9)[:, None]
    return t, q, s


class _Glb:
    def __init__(self):
        self.bin = bytearray()
        self.doc = {'asset': {'version': '2.0', 'generator': 'Ultimate Ninja Explorer'},
                    'buffers': [{}], 'bufferViews': [], 'accessors': [], 'nodes': [], 'meshes': [],
                    'materials': [], 'textures': [], 'images': [], 'skins': [], 'animations': [],
                    'samplers': [{'magFilter': 9729, 'minFilter': 9729}]}

    def view(self, raw):
        while len(self.bin) % 4:
            self.bin.append(0)
        self.doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(self.bin), 'byteLength': len(raw)})
        self.bin += raw
        return len(self.doc['bufferViews']) - 1

    def accessor(self, a, kind, normalized=False, bounds=False):
        a = np.ascontiguousarray(a)
        comp = {'f4': 5126, 'u4': 5125, 'u2': 5123, 'u1': 5121}[a.dtype.str[1:]]
        d = {'bufferView': self.view(a.tobytes()), 'componentType': comp, 'count': len(a), 'type': kind}
        if normalized:
            d['normalized'] = True
        if bounds:
            d['min'] = np.atleast_1d(a.min(0)).astype(float).tolist()
            d['max'] = np.atleast_1d(a.max(0)).astype(float).tolist()
        self.doc['accessors'].append(d)
        return len(self.doc['accessors']) - 1

    def add(self, key, item):
        self.doc[key].append(item)
        return len(self.doc[key]) - 1

    def save(self, path):
        while len(self.bin) % 4:
            self.bin.append(0)
        self.doc['buffers'][0]['byteLength'] = len(self.bin)
        doc = {k: v for k, v in self.doc.items() if v}
        j = json.dumps(doc, separators=(',', ':')).encode()
        j += b' ' * (-len(j) % 4)
        with open(path, 'wb') as f:
            f.write(struct.pack('<4sII', b'glTF', 2, 28 + len(j) + len(self.bin)))
            f.write(struct.pack('<I4s', len(j), b'JSON') + j)
            f.write(struct.pack('<I4s', len(self.bin), b'BIN\0') + self.bin)


def _shown(baked, mesh, material):
    """Frames where a mesh is seen, as booleans."""
    n = np.arange(baked.frames)
    on = np.ones(len(n), bool) if baked.groups is None or mesh.group > 62 else baked.groups >> mesh.group & 1 > 0
    if mesh.group in getattr(baked, 'hidden', ()):
        on[:] = False
    if getattr(baked, 'opacity', None):
        on = on & np.array([baked.alpha(material.effect_group, f) > 0.05 for f in n])
    return on


def export_glb(path, model, images, motions=(), name='model', images_of=None, hidden=False):
    """images: {texture index: PIL image}; motions: [(name, BakedMotion or BakedMove)].

    images_of(object) gives the textures of the objects that the moves create. Parts that no motion
    shows are left out unless `hidden`. glTF cannot switch meshes on and off, so a part that appears
    only sometimes gets its own copy of its joints, scaled to zero while it is hidden.
    """
    g = _Glb()
    times = {}

    def time_of(frames):
        if frames not in times:
            times[frames] = g.accessor((np.arange(frames) / FPS).astype(np.float32), 'SCALAR', bounds=True)
        return times[frames]
    bodies = [_Body(g, model, images, [b for _, b in motions], hidden)]
    objects = {}  # (file, how many of the same are alive at once) -> body
    plans = []
    for _, baked in motions:
        used, plan = {}, {}
        for t in baked.props if images_of else ():
            k = used[t.item.path] = used.get(t.item.path, -1) + 1
            plan[t.item.path, k] = t
            objects.setdefault((t.item.path, k), []).append(t)
        plans.append(plan)
    order = list(objects)
    for key in order:
        item = objects[key][0].item
        bodies.append(_Body(g, item.model, images_of(item), [t.baked for t in objects[key]], False,
                            '%s_%d' % (item.node.stem, key[1])))
    for (anim_name, baked), plan in zip(motions, plans):
        anim = {'name': anim_name, 'channels': [], 'samplers': []}

        def channel(node, key, values, anim=anim):
            values = np.ascontiguousarray(values, np.float32)
            step = key == 'step'
            if step and (values == values[0]).all():
                values = values[:1]
            anim['samplers'].append({'input': time_of(len(values)), 'interpolation': 'STEP' if step else 'LINEAR',
                                     'output': g.accessor(values, 'VEC4' if key == 'rotation' else 'VEC3')})
            anim['channels'].append({'sampler': len(anim['samplers']) - 1,
                                     'target': {'node': node, 'path': 'scale' if step else key}})
        bodies[0].animate(channel, baked, np.arange(baked.frames))
        for key, body in zip(order, bodies[1:]):
            t, frames = plan.get(key), np.arange(baked.frames)
            on = (frames >= t.start) & (frames < t.end) if t else np.zeros(baked.frames, bool)
            channel(body.root, 'step', np.where(on, 1.0, _TINY)[:, None].repeat(3, 1))
            if t:
                body.animate(channel, t.baked, np.clip(frames - t.start, 0, t.baked.frames - 1))
                place = np.array([t.places[int(np.clip(f - t.start, 0, len(t.places) - 1))] for f in frames])
                tr, q, _ = _decompose(place)
                channel(body.root, 'translation', tr)
                channel(body.root, 'rotation', _continuous(q[:, None])[:, 0])
        if anim['channels']:
            g.add('animations', anim)
    g.doc['scenes'] = [{'name': name, 'nodes': [r for b in bodies for r in b.roots]}]
    g.doc['scene'] = 0
    g.save(path)


_TINY = 1e-4  # a scale of exactly zero cannot be inverted, and some programs complain


def _continuous(q):
    """(frames, bones, 4) quaternions kept on the same side."""
    same = (q[1:] * q[:-1]).sum(2) >= 0
    q[1:] *= np.cumprod(np.where(same, 1, -1), 0)[:, :, None]
    return q


class _Body:
    """Nodes, meshes and skins of one model inside the file."""

    def __init__(self, g, model, images, motions, hidden, prop=None):
        self.model, self.switches, self.roots = model, {}, []
        f4 = np.float32
        materials, textures = {}, {}

        def material(index):
            if index in materials:
                return materials[index]
            src = model.materials[index]
            outline = src.effect_group == 1 and src.texture < 0
            m = {'name': 'outline' if outline else 'material%02d_%s' % (index, src.blend), 'doubleSided': getattr(model, 'two_sided', False),
                 'pbrMetallicRoughness': {'metallicFactor': 0, 'roughnessFactor': 1}}
            tex = model.texture_of(index)
            if tex in images:
                f = io.BytesIO()
                images[tex].save(f, 'PNG')
                if tex not in textures:
                    i = g.add('images', {'name': 'texture%02d' % tex, 'mimeType': 'image/png',
                                         'bufferView': g.view(f.getvalue())})
                    textures[tex] = g.add('textures', {'source': i, 'sampler': 0})
                m['pbrMetallicRoughness']['baseColorTexture'] = {'index': textures[tex]}
            elif outline:
                m['pbrMetallicRoughness']['baseColorFactor'] = [0, 0, 0, 1]
            if src.blend == 'clip':
                m['alphaMode'], m['alphaCutoff'] = 'MASK', 0.5
            elif src.blend != 'opaque':
                m['alphaMode'] = 'BLEND'
            materials[index] = g.add('materials', m)
            return materials[index]

        # skeleton: one glTF node per bone, pivots folded into the local matrix
        base = self.base = len(g.doc['nodes'])
        t, q, s = self.rest = _decompose(model.local(*model.rest()))
        for i, bone in enumerate(model.names):
            g.add('nodes', {'name': bone, 'translation': t[i].tolist(),
                            'rotation': q[i].tolist(), 'scale': s[i].tolist()})
        roots = self.roots
        for i, p in enumerate(model.parents):
            if 0 <= p < i:
                g.doc['nodes'][base + p].setdefault('children', []).append(base + i)
            else:
                roots.append(base + i)

        for m in model.meshes:
            if not len(m.triangles):
                continue
            tracks = [_shown(b, m, model.materials[m.material]) for b in motions]
            rest = m.group > 62 and m.group not in model.variants or m.group < 63 and bool(model.visible >> m.group & 1)
            if not (hidden or any(x.any() for x in tracks) if motions else rest or hidden):
                continue
            joints = {i: base + i for i in m.palette}
            if any(not x.all() for x in tracks):
                effect = model.materials[m.material].effect_group if any(
                    getattr(b, 'opacity', None) for b in motions) else 0
                switch = self.switches.setdefault((m.group, effect), (m, {}))[1]
                for i in m.palette:
                    if i not in switch:
                        switch[i] = g.add('nodes', {'name': '%s_group%d_%d' % (model.names[i], m.group, effect),
                                                    'scale': [1.0, 1.0, 1.0]})
                        g.doc['nodes'][base + i].setdefault('children', []).append(switch[i])
                joints = switch
            attrs = {'POSITION': g.accessor(m.pos.astype(f4), 'VEC3', bounds=True),
                     'TEXCOORD_0': g.accessor(m.uv.astype(f4), 'VEC2')}
            if m.color is not None:
                attrs['COLOR_0'] = g.accessor(m.color.astype(np.uint8), 'VEC4', normalized=True)
            skin = None
            if m.weights is not None:
                n = len(m.palette)
                j = np.argsort(-m.weights, axis=1, kind='stable')[:, :8]  # the strongest bones of each vertex
                w = np.take_along_axis(m.weights, j, 1)
                pad = (0, 0), (0, 8 - j.shape[1])
                w, j = np.pad(w, pad).astype(f4), np.pad(j, pad).astype(np.uint8 if n < 256 else np.uint16)
                w /= np.maximum(w.sum(1), 1e-6)[:, None]
                j[w == 0] = 0
                for k in range(2 if w[:, 4:].any() else 1):
                    attrs['JOINTS_%d' % k] = g.accessor(j[:, 4 * k:4 * k + 4], 'VEC4')
                    attrs['WEIGHTS_%d' % k] = g.accessor(w[:, 4 * k:4 * k + 4], 'VEC4')
                ib = model.inv_bind[list(m.palette)].transpose(0, 2, 1).reshape(n, 16).astype(f4)
                skin = g.add('skins', {'joints': [joints[i] for i in m.palette], 'inverseBindMatrices': g.accessor(ib, 'MAT4')})
            prims = [{'attributes': attrs, 'material': material(m.material),
                      'indices': g.accessor(m.triangles.reshape(-1).astype(np.uint32), 'SCALAR')}]
            mesh = g.add('meshes', {'name': m.name, 'primitives': prims})
            if skin is not None:
                roots.append(g.add('nodes', {'name': m.name, 'mesh': mesh, 'skin': skin}))
            else:
                # rigid mesh: stored in model space, so it hangs from its bone through the inverse bind matrix
                n = m.palette[0]
                c = g.add('nodes', {'name': m.name, 'mesh': mesh,
                                    'matrix': model.inv_bind[n].T.reshape(-1).astype(float).tolist()})
                g.doc['nodes'][joints[n]].setdefault('children', []).append(c)
        if prop:
            self.root = g.add('nodes', {'name': prop, 'children': list(roots), 'scale': [_TINY] * 3})
            self.roots = [self.root]

    def animate(self, channel, baked, frames):
        """Write the channels of a motion; frames: pose to use at every moment."""
        model = self.model
        n = len(model.parents)
        if hasattr(baked, 'export_locals'):
            local = baked.export_locals()[frames].reshape(-1, 4, 4)
        else:
            flat = baked.trs[frames].reshape(-1, 9)
            local = model.local(flat[:, :3], flat[:, 3:6], flat[:, 6:9])
        tt, qq, ss = (x.reshape(len(frames), n, -1) for x in _decompose(local))
        _continuous(qq)
        for i in range(n):
            for key, a, rest in zip(('translation', 'rotation', 'scale'), (tt, qq, ss), self.rest):
                if np.abs(a[:, i] - rest[i]).max() >= 1e-5:
                    channel(self.base + i, key, a[:, i])
        for mesh, nodes in self.switches.values():
            on = _shown(baked, mesh, model.materials[mesh.material])[frames]
            for node in nodes.values():
                channel(node, 'step', np.where(on, 1.0, _TINY)[:, None].repeat(3, 1))
