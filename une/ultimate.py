"""Scripts of the ultimate attacks. Ultimate Ninja 5 and Narutimate Accel 2 keep them in STRMCMN.CCS:

BIN_strtbln4          SINF: for each attack, the scene, its file of effects, the other files that it needs and the
                      palettes of its objects
BIN_extobj_data_xxx   EOLD: things that hang from the common body when the character xxx plays it, like the gourd of
                      Gaara. One list for the body of the scenes (1cmn) and one for the body of the fights (2cmn)
BIN_strtc_data_xxx    TEXC: objects that change their texture in a frame
BIN_strrev_data_xxx   CREV: objects that show the negative of what is behind them, from a frame to another one

And each scene has two more, see Offsets and Filters: BIN_damoffs_xxx and BIN_strfilter_xxx."""
import struct

CODES = {'SLES_556.05', 'SLPS_258.37', 'SLPM_680.19'}  # the other games are different and do not try to read it

MODEL, OBJECT, ANIMATION, CLOAK, WINGS, SKELETON = range(6)  # what hangs

# characters in the order of the game, for the tables that have a row for each one
ORDER = """- nrt ssk roc gar sik nej skr kks orc hak zbz hnt ten tyo ino kib sin knk tmr guy jry hkg itc ksm tnd dtu szn kbt for
anb nrx nrz hnx jrb kdm tyy skn kmm fou khm hnb fir sec asm krn ank nrv ssv rov gav tov jrv kdv tyv skv kmv nrw skw
gaw knw tmw chy sco ddr new tew row siw guw kkw itw ksw nwv - scv sch cyb kiw snw hnw tyw inw jrw tnw szw asw krw -
orw kbw ymt sai ssw""".split()

# places that the program of the game has instead of the table: {ultimates: [(opponent, first frame, last frame, x, y, z)]}
_PLACES = {
    (79, 84): [
        ('knw', 400, 460, -17, 0, 0), ('itw', 400, 460, -26, 5, 0), ('ksw', 400, 460, -16, 15, -15), ('ddr', 400, 460, -26,
        5, 0), ('sco', 400, 460, -26, 5, 0), ('ank', 400, 460, -15, 20, 0), ('tmr', 400, 460, -19, 5, 0), ('tov', 400, 460,
        -36, 82, 0)],
    (114,): [
        ('ssv', 127, 165, -12, -4, -5), ('gaw', 127, 165, -11, 16, -15), ('tnw', 127, 165, -6, 0, -20)],
    (162,): [
        ('scv', 101, 230, 0, 3, -2)],
    (132, 136): [
        ('sco', 426, 539, 9, -5, 5)],
    (167, 181): [
        ('scv', 122, 136, 17, -26, -18), ('hkg', 72, 121, -23, 0, 0), ('jrw', 72, 121, -23, -13, 0)],
    (171,): [
        ('hkg', 226, 298, 0, 3, -30), ('jrv', 226, 298, -2, 21, -34), ('skv', 226, 298, -2, 0, -24), ('hnb', 226, 299, 3,
        -9, 1), ('rov', 226, 299, 4, -5, -24)],
    (149,): [
        ('khm', 421, 470, -144, -29, 33)],
    (150,): [
        ('khm', 461, 510, -144, -29, 33)],
    (30, 31): [
        ('sco', 91, 103, -22, -6, -19), ('itw', 91, 103, -21, -5, -22), ('scv', 91, 103, -25, 39, -23), ('ank', 91, 103,
        -23, 27, -38), ('ksw', 91, 103, -26, -9, -33)],
    (68,): [
        ('fou', 182, 390, 15, 18, -11)],
    (155,): [
        ('tew', 169, 192, -2, -30, -16), ('jrw', 169, 192, 3, -24, -40)],
}
PLACES = {number: rows for numbers, rows in _PLACES.items() for number in numbers}

# objects that the program of the game hides or shows: {ultimate: [(show, object, first frame, last frame)]}
SWITCHES = {
    5: [(0, 'obj_e02_tdrn01', 336, 9999), (0, 'obj_e02_tdrn02', 336, 9999)],
    41: [(0, 'obj_1sin00t0 body', 111, 269)],
    148: [(0, 'obj_1%s00t0 %s' % (who, part), 97, 139) for who in ('tyw', 'cmn') for part in ('eye1', 'eye2', 'mou1')],
    155: [(0, 'obj_1jrw00t0 body', 151, 168)],
    167: [(0, 'obj_e93smk05c3%d' % k, 0, 9999) for k in (2, 3, 4)],
    178: [(show, 'obj_1cmn00t0 ' + part, first, last) for part in ('eye1', 'eye2', 'mou1')
          for show, first, last in ((1, 212, 236), (0, 237, 281), (1, 282, 455))],
}
SWITCHES[181] = SWITCHES[167]


class Ultimate:
    def __init__(self, number, frame, pal):
        self.number, self.frame, self.pal = number, frame, pal
        self.files, self.palettes = [], []  # [file name], [(file name or None, palette, object or material)]
        self.pictures, self.negatives = [], []  # [(frame, object, texture)], [(object, [(frame, on)])]

    def offsets(self, c):
        b = _binary(c, 'bin_damoffs_', b'_damOffs')
        return Offsets(b, self.number, self.frame) if b else None

    def filters(self, c):
        b = _binary(c, 'bin_strfilter_', b'CCFM')
        return Filters(b, self.frame, 307 / 256 if self.pal else 1) if b else None


def _text(b, at):
    return b[at:b.index(b'\0', at)].decode('cp932', 'replace')


def _stem(path):
    return path.rsplit('/', 1)[-1].rsplit('.', 1)[0].lower()


def _binary(c, kind, magic):
    """Script of a kind in the file of a scene. Some have one more for each language."""
    found = {c.names[i].lower(): bytes(c.data[at:end]) for i, (at, end) in c.binaries.items() if c.names[i].lower().startswith(kind)}
    b = found.get(kind + c.name.lower()) or next(iter(found.values()), b'')
    return b[b.index(magic):] if magic in b[:16] else None


def _object(name):
    """The scripts say EXT_ for an object that is in another file, and the files OBJ_."""
    return ('OBJ_' + name[4:] if name.startswith('EXT_') else name).lower()


class Offsets:
    """BIN_damoffs_xxx of a scene: how much the opponent moves in each part of it, because not everybody has the same size."""

    def __init__(self, b, number, frame):
        parts, who = struct.unpack_from('<2h', b, 10)
        self.starts = [frame(f) for f in struct.unpack_from('<%dh' % parts, b, 14)]
        self.rows = [[struct.unpack_from('<3h', b, 14 + 2 * parts + 6 * (parts * k + i)) for i in range(parts)] for k in range(who)]
        self.number, self.frame = number, frame

    def of(self, who, frames):
        """[(x, y, z)] of each frame against a character."""
        row = self.rows[ORDER.index(who)] if who in ORDER[:len(self.rows)] else None
        out = [(0, 0, 0)] * frames
        if row:
            for k, (start, place) in enumerate(zip(self.starts, row)):
                start = start if k else 0
                out[start:] = [place] * len(out[start:])
            for name, first, last, *place in PLACES.get(self.number, ()):
                if name == who:
                    first, last = self.frame(first), min(self.frame(last) + 1, frames)
                    out[first:last] = [tuple(place)] * max(last - first, 0)
        return out


def _rgb(c):
    return c & 255, c >> 8 & 255, c >> 16 & 255


class Filters:
    """BIN_strfilter_xxx of a scene (CCFM): what the game draws over the picture, and the fog.

    Four tables: shapes with colors (flashes, borders, fades), glow, tone and fog. Then the glow that changes smoothly.
    The screen of the shapes is 512 x 384."""

    def __init__(self, b, frame, speed):
        """speed: frames of the glow for each one of the animation."""
        self.speed, at = speed, 8
        self.tables = []
        for size, read in ((0x328, self._shape), (0x18, self._glow), (0x360, self._tone)):
            groups, n = struct.unpack_from('<2H', b, at)
            at += 4
            rows = []
            if n:
                items = [read(b[at + size * k:at + size * (k + 1)]) for k in range(n)]
                at += size * n
                starts, counts = (struct.unpack_from('<%dH' % groups, b, at + 2 * groups * k) for k in range(2))
                at += 4 * groups
                for start, count in zip(starts, counts):
                    rows.append((frame(start), [x for x in items[:count] if x]))
                    items = items[count:]
            self.tables.append(rows)
        n = struct.unpack_from('<H', b, at)[0]
        at += 4
        self.fogs, self.clear = [], []  # [(frame, (near, far, density near, density far, color))], [names without fog]
        if n:
            for k in range(n):
                near, far, first, last, color = struct.unpack_from('<4fI', b, at + 0x2C * k + 4)
                start = struct.unpack_from('<I', b, at + 0x2C * n + 4 * k)[0]
                self.fogs.append((frame(start), (near, far, first / 100, last / 100, _rgb(color)) if first or last else None))
            at += 0x30 * n
            n = struct.unpack_from('<I', b, at)[0]
            at += 4
            self.clear = [_text(b, at + 32 * k).lower() for k in range(n)]
            at += 32 * n
        self.moving = []  # [(order, mode, [track of the color, amount, color to add, distance])]
        if struct.unpack_from('<H', b, 4)[0] >= 0x200 and at + 8 <= len(b):
            n = struct.unpack_from('<I', b, at)[0]
            at += 8
            for _ in range(n):
                flags, order, mode = struct.unpack_from('<IhB', b, at)
                at += 8
                tracks = []
                for k in range(4):
                    kind, form = flags >> 2 * k & 3, '<f' if k & 1 else '<I'
                    keys = [(0, 0)] if not kind else [(0, struct.unpack_from(form, b, at)[0])]
                    if kind == 1:
                        at += 4
                    elif kind == 2:
                        m = struct.unpack_from('<I', b, at)[0]
                        keys = [struct.unpack_from('<I' + form[1], b, at + 4 + 8 * i) for i in range(m)]
                        at += 4 + 8 * m
                        if keys[0][0]:  # nothing before the first one
                            keys = [(0, 0), (keys[0][0] - 1, 0)] + keys
                    tracks.append(keys)
                self.moving.append((order, mode, tracks))

    @staticmethod
    def _shape(b):
        """Bands across the screen or rings, with a color in each edge."""
        order, shown = struct.unpack_from('<hB', b, 0x324)
        colors = [struct.unpack_from('<4B', b, 4 + 4 * k) for k in range(6)]
        if not shown or not any(c[3] for c in colors) or b[0x38] not in (1, 2):
            return None
        if b[0x38] == 1:
            p = struct.unpack_from('<24f', b, 0x3C)
            strips = [([p[2 * k:2 * k + 2] for k in range(12)], [colors[k // 2] for k in range(12)])]
        else:
            center = struct.unpack_from('<2f', b, 0x9C)
            rings = [[center] * 17] + [[struct.unpack_from('<2f', b, 0xA4 + 128 * k + 8 * (i % 16)) for i in range(17)] for k in range(5)]
            strips = [([p for pair in zip(rings[k], rings[k + 1]) for p in pair], [colors[k], colors[k + 1]] * 17) for k in range(5)]
        return order, 'shape', b[0], strips

    @staticmethod
    def _glow(b):
        mode, color, amount, add, far, order, shown = struct.unpack_from('<IIfIfhB', b)
        return (order, 'glow', mode & 255, color, amount, add, far) if shown and color >> 24 else None

    @staticmethod
    def _tone(b):
        order, shown = struct.unpack_from('<hB', b, 0x35C)
        v = struct.unpack_from('<13f', b, 4)
        return (order, 'tone', 0, v[:4], v[4:7], v[7:10], v[10:13]) if shown and not b[0] else None

    @staticmethod
    def _value(keys, t, color):
        for (a, x), (b, y) in zip(keys, keys[1:]):
            if t < b:
                k = (t - a) / (b - a)
                return sum(int((x >> s & 255) * (1 - k) + (y >> s & 255) * k) << s for s in (0, 8, 16, 24)) if color else x + (y - x) * k
        return keys[-1][1]

    def at(self, frame):
        """What to draw over the picture in a frame, in order."""
        out = []
        for rows in self.tables:
            out += next((items for start, items in reversed(rows) if start <= max(frame, 1)), ())
        for order, mode, tracks in self.moving:
            color, amount, add, far = (self._value(keys, frame * self.speed, not k & 1) for k, keys in enumerate(tracks))
            if color >> 24:
                out.append((order, 'glow', mode, color, amount, add, far))
        return sorted(out, key=lambda x: x[0])

    def fog(self, frame):
        return next((fog for start, fog in reversed(self.fogs) if start <= max(frame, 1)), None)


class Scripts:
    def __init__(self, c, code):
        """c: Ccs of STRMCMN. code: serial of the game."""
        self.pal = code.startswith('SLES')
        self.ultimates, self.attached = {}, {}  # {file name of the scene: Ultimate}, {'gaw': {'1': [...], '2': [...]}}
        parts = {c.names[i]: bytes(c.data[at:end]) for i, (at, end) in c.binaries.items()}
        for name, b in parts.items():
            if b'SINF' in b[:16]:
                self._table(b[b.index(b'SINF'):])
        by_number = {u.number: u for u in self.ultimates.values()}
        for name, b in parts.items():
            for magic, read in ((b'EOLD', self._objects), (b'TEXC', self._textures), (b'CREV', self._negatives)):
                if magic in b[:16]:
                    b = b[b.index(magic):]
                    read(b, name[-3:].lower() if magic == b'EOLD' else by_number)

    def _frame(self, f):
        """The animations of the European version have 5 frames for each 6 of the Japanese one, and the table is the same."""
        return f - f // 6 - (f % 6 >= 4) if self.pal else f

    def _table(self, b):
        h = struct.unpack_from('<20I', b)
        text = h[9] + 4

        def rows(at, form, n):
            return list(struct.iter_unpack(form, b[at:at + struct.calcsize(form) * n]))
        files = [_text(b, text + x) for x, in rows(h[1], '<I', h[12])]
        scenes = [_text(b, text + x) for _, x in rows(h[2], '<2I', h[13])]
        colors = [(_stem(_text(b, text + f)) if f else None, _text(b, text + p), _object(_text(b, text + o)))
                  for f, p, o in rows(h[8] + 4, '<3I', h[19])]
        for number, (_, _, n, m, k, _, first, scene, color) in enumerate(rows(h[3], '<2I4B3I', h[14])):
            if number and m:
                u = Ultimate(number, self._frame, self.pal)
                u.files, u.palettes = [_stem(f) for f in files[first:first + n]], colors[color:color + k]
                for s in scenes[scene:scene + m]:
                    self.ultimates[_stem(s)] = u
        # against some characters another scene takes the place of this one
        at = h[7] + 4 + 8 * h[18]
        for _, n, _ in rows(h[7] + 4, '<2hI', h[18]):
            for _, number, x in rows(at, '<2hI', n):
                u = next((u for u in self.ultimates.values() if u.number == number), None)
                if x and u:
                    self.ultimates.setdefault(_stem(_text(b, text + x)), u)
            at += 8 * n

    def _objects(self, b, who):
        n1, n2, at1, at2, text = struct.unpack_from('<5I', b, 4)
        out = self.attached[who] = {}
        for kind, n, at in (('1', n1, at1), ('2', n2, at2)):
            out[kind] = []
            for k in range(n):
                flags, *names = struct.unpack_from('<4I', b, at + 24 * k)
                asset, bone, root = (_text(b, text + x) for x in names)
                if bone == 'noth':  # the bone is in the other name
                    bone = root
                out[kind].append((flags >> 2 & 15, asset, bone.lower(), root.lower()))

    def _textures(self, b, ultimates):
        n, at, text = struct.unpack_from('<3I', b, 4)
        for _ in range(n):
            rows, at = struct.unpack_from('<I', b, at)[0], at + 4
            for _ in range(rows):
                number, frame, _, _, new, target = struct.unpack_from('<6I', b, at)
                at += 24
                if number in ultimates:
                    ultimates[number].pictures.append((self._frame(frame), _object(_text(b, text + target)), _text(b, text + new).lower()))

    def _negatives(self, b, ultimates):
        n, at, text = struct.unpack_from('<3I', b, 4)
        for _ in range(n):
            objects, at = struct.unpack_from('<I', b, at)[0], at + 4
            for _ in range(objects):
                rows, at = struct.unpack_from('<I', b, at)[0], at + 4
                changes = []
                for k in range(rows):
                    number, frame, _, on, name = struct.unpack_from('<5I', b, at)
                    at += 20
                    changes.append((self._frame(frame), bool(on)))
                    if not k:
                        first = number, name
                if rows and first[0] in ultimates:
                    ultimates[first[0]].negatives.append((_object(_text(b, text + first[1])), changes))
