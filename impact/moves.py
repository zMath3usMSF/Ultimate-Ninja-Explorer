"""Plays an action the way the game does: its chain of animations plus everything that its effect
nodes switch on the way (mesh groups, textures, opacity) and the objects that it creates."""
import struct

import numpy as np

from .model import BakedMotion, FPS  # noqa: F401

MAX_FRAMES = 900
TAIL = 60  # frames that a move can wait for the objects it left in the air


def _position(nodes):
    """Word offset of every node, the unit of Goto."""
    out, at = [], 0
    for _, _, args in nodes:
        out.append(at)
        at += 1 + len(args) // 4
    return out


def timeline(nodes, durations, last_effect=0):
    """([(animation, frame, blend)], [(frame, function, argument)], loops)

    blend is None, or (k, n) while the pose comes from the previous one.
    """
    at = _position(nodes)
    out, events, started = [], [], {}
    current, pos, speed, blend, countdown = None, 0.0, 1.0, None, 0
    i, loops, steps = 0, False, 0

    def run(n):
        nonlocal pos, blend
        for _ in range(int(n)):
            if current is None or len(out) >= MAX_FRAMES:
                return
            step = None
            if blend:
                k, total = blend
                step, blend = (k, total), ((k + 1, total) if k + 1 < total else None)
            out.append((current, min(int(pos), max(durations[current], 1) - 1), step))
            pos += speed

    while i < len(nodes) and len(out) < MAX_FRAMES and steps < 2000:
        steps += 1
        fn, _, args = nodes[i]
        a, b = struct.unpack_from('<2H', args) if len(args) >= 4 else (0, 0)
        started[i] = len(out)
        if fn == 0:
            break
        if fn in (5, 6, 0xF):
            if a >= len(durations):
                break
            current, pos = a, 0.0
            blend = (0, b) if fn != 0xF and b and out else None
        elif fn == 0x10:
            pos = float(a)
        elif fn == 0xE:
            speed = max(a / 4096, 1 / 16)
        elif fn == 7 and current is not None:
            run(np.ceil(max(durations[current] - pos, 0) / speed))
        elif fn == 0xA:
            countdown = a
        elif fn == 0xB:
            run(countdown)
            countdown = 0
        elif fn in (0x15, 0x16):
            run(a)
        elif fn in (0x14, 0x17, 0x18):
            events.append((len(out), fn, (a, b)))
        elif fn == 2:
            target = at[i] + struct.unpack_from('<i', args)[0]
            if target not in at:
                break
            j = at.index(target)
            if j <= i:
                loops = True
                body = out[started.get(j, 0):]
                while body and len(out) <= last_effect and len(out) < MAX_FRAMES:
                    out += [(x, y, None) for x, y, _ in body]
                break
            i = j
            continue
        i += 1
    if not out and current is not None:
        run(1)
    return out, events, loops


def _between(a, b, w):
    """Pose between two (bones, 9) poses, with the angles through the shortest path."""
    d = b - a
    d[:, 3:6] = (d[:, 3:6] + np.pi) % (2 * np.pi) - np.pi
    return a + d * w


class Track:
    """An object created by a move. `place` moves it to its spot in the world."""

    def __init__(self, item, baked, start, end, places):
        self.item, self.baked, self.start, self.end, self.places = item, baked, start, end, places

    def active(self, frame):
        return self.start <= frame < self.end

    def local(self, frame):
        return min(int(frame) - self.start, self.baked.frames - 1)

    def place(self, frame):
        return self.places[min(int(frame) - self.start, len(self.places) - 1)]


class BakedMove(BakedMotion):
    """Same interface as BakedMotion, for a whole action."""

    def __init__(self, move, model):
        nodes, effects, group = move.nodes, move.effects, move.set
        last = max((t for fn, t, _ in effects if fn), default=0)
        steps, events, self.loops = timeline(nodes, group.durations, last)
        poses = {a: group.bake(a) for a in {s[0] for s in steps}}
        n = self.frames = max(len(steps), 1)
        self.trs = np.empty((n, group.bones, 9))
        self.groups = np.full(n, model.visible, np.int64)
        origin = None
        baked_groups = {}
        for i, (a, f, blend) in enumerate(steps):
            pose = poses[a][f]
            if blend:
                k, total = blend
                if k == 0:
                    origin = self.trs[i - 1].copy()
                pose = _between(origin, pose, (k + 1) / (total + 1))
            self.trs[i] = pose
            if a not in baked_groups:
                baked_groups[a] = move.groups(a, model)
            self.groups[i] = baked_groups[a][f]
        if not steps:
            t, r, s = model.rest()
            self.trs[0] = np.concatenate([t, r, s], 1)
        self.swaps = np.zeros(n, np.int64)
        self.uv = {}       # {uv animation: [(frame, u, v)]}
        self.opacity = {}  # {effect group, or None for the whole model: array}
        self.spawns = []
        for t, fn, (a, b) in events:
            if fn == 0x14:
                self._bit(self.groups, a, t, b)
            else:
                self._bit(self.swaps, a, t, fn == 0x17)
        for fn, t, args in effects:
            if t >= n and fn != 0x1B:
                continue
            w = struct.unpack_from('<%dH' % (len(args) // 2), args)
            if fn == 0x20 and len(w) > 1:
                self._bit(self.groups, w[0], t, w[1])
            elif fn == 0x22 and len(w) > 1:
                self._bit(self.swaps, w[0], t, w[1])
            elif fn == 0xA and len(args) >= 6:
                self.uv.setdefault(w[0], []).append((t, *(x / 4096 for x in struct.unpack_from('<2h', args, 2))))
            elif fn in (3, 0xB) and len(args) >= 8:
                target, = struct.unpack_from('<f', args, 4)
                if np.isfinite(target):
                    self._fade(None if fn == 3 else args[1], t, w[1], target)
            elif fn == 0x1B and len(w) > 2 and w[0] == 4:
                self.spawns.append((t, w[2]))
        self.props = []

    @staticmethod
    def _bit(a, bit, t, on):
        if bit < 63:
            a[t:] = a[t:] | 1 << bit if on else a[t:] & ~(1 << bit)

    def _fade(self, key, t, frames, target):
        a = self.opacity.setdefault(key, np.ones(self.frames))
        start = a[t]
        a[t:] = target
        k = min(frames, self.frames - t)
        if k:
            a[t:t + k] = start + (target - start) * np.arange(1, k + 1) / frames

    def hold(self, frames):
        """Make it longer: the last pose stays."""
        n = frames - self.frames
        if n <= 0:
            return
        for k in ('trs', 'groups', 'swaps'):
            a = getattr(self, k)
            setattr(self, k, np.concatenate([a, np.repeat(a[-1:], n, 0)]))
        self.opacity = {k: np.concatenate([a, np.full(n, a[-1])]) for k, a in self.opacity.items()}
        self.frames = frames

    def repeat(self, frames):
        """Make it longer: start again."""
        i = np.arange(max(frames, self.frames)) % self.frames
        self.trs, self.groups, self.swaps = self.trs[i], self.groups[i], self.swaps[i]
        tail = {k: np.concatenate([a, np.full(len(i) - self.frames, a[-1])]) for k, a in self.opacity.items()}
        self.opacity, self.frames = tail, len(i)

    # -- queries of the renderer

    def alpha(self, effect_group, frame):
        if not self.opacity:
            return 1.0
        f = frame % self.frames
        out = 1.0
        for k in (None, effect_group):
            if k in self.opacity:
                out *= self.opacity[k][f]
        return out

    def active_swaps(self, frame):
        return int(self.swaps[frame % self.frames])

    def scroll(self, uv_animation, frame):
        """Offset of a scroll started by the action, or None."""
        keys = self.uv.get(uv_animation) if uv_animation else None
        if not keys:
            return None
        u = v = 0.0
        frame = frame % self.frames
        for i, (t, du, dv) in enumerate(keys):
            end = keys[i + 1][0] if i + 1 < len(keys) else frame
            n = max(min(end, frame) - t, 0)
            u, v = u + du * n, v + dv * n
        return u % 1.0, v % 1.0


class Move:
    """An action of a model, with the interface of Motion."""
    is_move = True

    def __init__(self, action, group, visibility=None, table=None, load=None):
        """table: {effect: objects}, see props.py; load(pack entry, file, item) -> object with model, set, ..."""
        _, _, self.name, self.nodes, self.effects = action
        self.set, self.visibility, self.table, self.load = group, visibility, table or {}, load
        last = max((t for fn, t, _ in self.effects if fn), default=0)
        steps, _, self.loops = timeline(self.nodes, group.durations, last)
        self.frames = len(steps)

    def groups(self, animation, model):
        n = max(self.set.durations[animation], 1)
        v = self.visibility
        if v is None or animation >= len(v.animations):
            return np.full(n, model.visible, np.int64)
        return v.bake(animation, n) & model.allowed

    def objects(self):
        """Effects of this move that create something."""
        return [w[2] for fn, _, args in self.effects if fn == 0x1B and len(args) >= 6
                for w in [struct.unpack_from('<3H', args)] if w[0] == 4 and w[2] in self.table]

    def bake(self, model, props=True):
        out = BakedMove(self, model)
        if not props or not self.load:
            return out
        found = []
        for t, effect in out.spawns:
            for entry, part, item, action, target, follow in self.table.get(effect, ()):
                x = self.load(entry, part, item)
                if x is None:
                    continue
                move = x.move(action)
                if move is None:
                    continue
                b = move.bake(x.model, False)
                found.append((x, b, t, target, follow))
        if found:
            if not out.loops:
                out.hold(min(max(t + (1 if b.loops or f else b.frames) for _, b, t, _, f in found), out.frames + TAIL))
            worlds = {}
            table = model.targets[0] if model.targets else []
            for x, b, t, target, follow in found:
                if t >= out.frames:
                    continue
                keep = out.loops or b.loops or follow
                end = out.frames if keep else min(t + b.frames, out.frames)
                if b.loops:
                    b.repeat(end - t)
                bone = table[target] if target is not None and target < len(table) else None
                places = []
                for f in range(t, end if follow else t + 1):
                    if f not in worlds:
                        worlds[f] = model.world(*out.pose(f))
                    places.append(self._place(worlds[f], bone))
                out.props.append(Track(x, b, t, end, places))
        return out

    @staticmethod
    def _place(world, bone):
        m = np.eye(4)
        if bone is None:  # on the ground, below the character
            m[[0, 2], 3] = world[0][[0, 2], 3]
            return m
        r = world[bone][:3, :3]
        m[:3, :3] = r / np.maximum(np.linalg.norm(r, axis=0), 1e-9)
        m[:3, 3] = world[bone][:3, 3]
        return m


class PropModel:
    """Model of an object with its own animations and actions."""

    def __init__(self, node, model, group, actions, visibility):
        self.node, self.model, self.set, self.visibility = node, model, group, visibility
        self.path = node.path
        self.actions = {i: a for a in actions if a[0] == 0 for i in [a[1]]}

    def move(self, index):
        a = self.actions.get(index) or next(iter(self.actions.values()), None)
        return Move(a, self.set, self.visibility) if a else None
