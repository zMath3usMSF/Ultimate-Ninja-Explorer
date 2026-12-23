"""Detection of the asset types and parsers of the containers.

Python port of the detection code of NNL (https://github.com/Raw-man/NNL),
Copyright Raw-man, GPL-3.0. The order of the tests matters: many formats have no magic.
"""
import math
import struct


class FormatError(Exception):
    pass


BLOCK = 0x800

# format -> (extension, label)
FORMATS = {
    'model': ('model', '3D model'), 'texture': ('texture', 'Textures'),
    'animation': ('animation', 'Animations'), 'fog': ('fog', 'Fog config'),
    'posd': ('posd', 'Spawn positions'), 'lit': ('lit', 'Light config'),
    'phd': ('phd', 'Sound bank header'), 'colbox': ('colbox', 'Hitboxes'),
    'text': ('text', 'Text'), 'ui': ('ui_config', 'UI layout'),
    'render': ('distance', 'Render config'), 'at3': ('at3', 'ATRAC3 audio'),
    'png': ('png', 'PNG image'), 'pgd': ('pgd', 'Encrypted data (PGD)'),
    'ccsf': ('ccs', 'CyberConnect2 CCS scene'), 'elf': ('elf', 'Executable'),
    'psf': ('sfo', 'Metadata'), 'dig': ('dig', 'Main archive'),
    'dig_entry': ('entry', 'Archive entry'), 'asset': ('asset', 'Asset container'),
    'collection': ('collection', 'Collection'), 'collision': ('collision', 'Collision'),
    'shadow': ('shadow', 'Shadow collision'), 'action': ('action', 'Action config'),
    'visanimation': ('visibility', 'Visibility animations'), 'txt': ('txt', 'Plain text'),
    'minimap': ('minimap', 'Minimap config'), 'unknown': ('bin', 'Unknown data'),
}


def u32s(b, o, n):
    return struct.unpack_from('<%dI' % n, b, o)


# ---------------------------------------------------------------- containers

def _dig_valid(offset, packed, count, compressed, size):
    if compressed > 1:
        return False
    if offset and (not packed or not size or not count or packed > size):
        return False
    if not compressed and packed != size:
        return False
    return not (compressed and (not offset or not packed or not size))


def read_dig(b, length=None):
    """Main archive (CFC.DIG / *.BIN): [(offset, packed size, items, compressed, size)] or None."""
    length = length or len(b)
    if length <= BLOCK:
        return None
    out, p, count = [], 0, None
    while p + 16 <= min(length, len(b)) and (count is None or len(out) < count):
        r = struct.unpack_from('<IIHHI', b, p)
        if not _dig_valid(*r) or r[0] * BLOCK + r[1] > length:
            return None
        if count is None and r[0]:
            count = r[0] * BLOCK // 16
            if length <= count * 16 or len(b) < count * 16:
                return None
        out.append((r[0] * BLOCK,) + r[1:])
        p += 16
    return out if count else None


def read_dig_entry(b):
    n = len(b)
    if n < 16:
        return None
    first = u32s(b, 0, 4)
    if first[0] or first[2] + first[1] > n or first[2] % 16:
        return None
    count = first[2] // 16
    if not count or n <= count * 16:
        return None
    out = []
    for i in range(count):
        ident, size, offset, zero = u32s(b, 16 * i, 4)
        if ident != i or zero or size + offset > n or offset < count * 16:
            return None
        out.append((offset, size))
    return out


def read_asset(b):
    """{slot: (offset, size)}: the parts of one asset, the slot tells what each part is."""
    n = len(b)
    if n < 4:
        return None
    count, = u32s(b, 0, 1)
    header = (4 + 8 * count + 15) & ~15
    if count > 0xFF or n < header:
        return None
    out, used = {}, False
    t = u32s(b, 4, 2 * count)
    for i in range(count):
        o, s = t[2 * i], t[2 * i + 1]
        if (not o and s) or (o and o < header) or n < o + s or o % 16:
            return None
        used |= o > 0 and s > 0
        if o:
            out[i] = (o, s)
    if not used and n != header:
        return None
    return out


def read_collection(b):
    n = len(b)
    if n < 4:
        return None
    count, = u32s(b, 0, 1)
    header = 4 + 4 * count
    if not count or n < header:
        return None
    t = u32s(b, 4, count)
    # NNL compares every offset with the end of the header only; the real archives also
    # keep them in order, which rejects a few files that are not collections
    if any(o < header or o >= n for o in t) or any(y - x < 4 for x, y in zip(t, t[1:])):
        return None
    pad = b[header:t[0]]
    if pad and pad != pad[:1] * len(pad):
        return None
    ends = t[1:] + (n,)
    return [(o, e - o) for o, e in zip(t, ends)]


def decompress(b, size):
    """Racjin's 9 bit code compression (same scheme as "CFC" in their PS2 games)."""
    out = bytearray(size)
    freq = [0] * 256
    seq = [0] * 8192
    last = shift = index = dest = 0
    n = len(b)
    while index + 1 < n and dest < size:
        code = (b[index] | b[index + 1] << 8) >> shift
        index += 1
        shift += 1
        if shift == 8:
            shift = 0
            index += 1
        start = dest
        if code & 0x100:
            out[dest] = code & 0xFF
            dest += 1
        else:
            src = seq[(code >> 3 & 31) + last * 32]
            length = min((code & 7) + 1, size - dest)
            if src + length <= dest:
                out[dest:dest + length] = out[src:src + length]
                dest += length
            else:
                for _ in range(length):
                    out[dest] = out[src]
                    dest += 1
                    src += 1
        seq[freq[last] + last * 32] = start
        freq[last] = freq[last] + 1 & 31
        last = out[dest - 1]
    return bytes(out)


# ---------------------------------------------------------------- detection of the other formats

def _is_model(b):
    if len(b) < 0x40 or u32s(b, 0, 1)[0] != 0x16810001:
        return False
    bones, inv = u32s(b, 4, 2)
    return bones >= 0x40 and bones % 4 == 0 and inv >= 0x40 and inv % 16 == 0


def _is_colbox(b):
    if len(b) < 0x40:
        return False
    h = u32s(b, 0, 11)
    c = struct.unpack_from('<6H', b, 0x2C)
    parts = (h[5], c[0], 8), (h[3], c[4], 0x14), (h[2], c[3], 0x18), (h[1], c[2], 0x14)
    return all(o >= 0x40 and o + k * s <= len(b) for o, k, s in parts)


def _is_text(b):
    count, = u32s(b, 0, 1)
    if not count or 8 + 4 * count > len(b):
        return False
    o, = u32s(b, 4 + 4 * count, 1)
    return b[o:o + 4] == b'CDL!'


def _is_ui(b):
    if len(b) < 0x34:
        return False
    o = u32s(b, 0x18, 3)
    return all(0x34 <= x <= len(b) for x in o)


def _is_render(b):
    if len(b) < 0x40:
        return False
    v = u32s(b, 0, 16)
    near, far = struct.unpack_from('<2f', b, 0x20)
    return v[0] == 1 and not any(v[1:4]) and all(x < 256 for x in (v[10], v[11], v[12], v[13], v[5])) \
        and v[4] <= 1 and 0 <= far <= 512000 and near <= far and v[14] == v[15]


def _is_collision(b):
    if len(b) < 0x40:
        return False
    w, = struct.unpack_from('<f', b, 12)
    x, y, z, grid, verts, normals, tris, edges = u32s(b, 0x10, 8)
    count, = struct.unpack_from('<H', b, 0x3E)
    n = len(b)
    return bool(x and y and z) and not w > 1 and 0x40 <= verts <= n and verts % 16 == 0 and \
        0x40 <= normals <= n and normals % 16 == 0 and grid >= 0x40 and grid + 2 * x * y * z <= n and \
        0x40 <= edges <= n and tris >= 0x40 and tris + count * 0x14 <= n


def _is_shadow(b):
    if len(b) < 0x30:
        return False
    w, = struct.unpack_from('<f', b, 12)
    x, y, z, grid, verts, tris = u32s(b, 0x10, 6)
    return verts == 0x30 and bool(x and y and z) and not w > 1 and grid >= 0x30 and \
        grid + 2 * x * y * z <= len(b) and 0x30 <= tris <= len(b)


def _is_action(b):
    if len(b) < 0x20:
        return False
    t = u32s(b, 0, 8)
    end = 0x20
    for i in range(0, 8, 2):
        o, n = t[i], t[i + 1]
        if o < end or o % 2 or n > 0x4000 or o + 8 * n > len(b):
            return False
        end = o + 8 * n
    return True


def _is_visanimation(b):
    if len(b) < 8:
        return False
    magic, count = struct.unpack_from('<2H', b)
    head = 8 + 8 * count
    if magic or not count or len(b) < head:
        return False
    for i in range(count):
        o, left, right = struct.unpack_from('<IHH', b, 8 + 8 * i)
        if o % 2 or o < head or o + 4 * (left + right) > len(b):
            return False
    return True


def _is_plain_text(b):
    if any((c < 32 and c not in (9, 10, 13)) or c == 127 for c in b[:4096]):
        return False
    try:
        t = bytes(b).decode('utf-8')
    except UnicodeDecodeError:
        return False
    return not any((c < ' ' and c not in '\t\n\r') or c == '\x7f' for c in t)


def _is_minimap(b):
    if len(b) < 0x20:
        return False
    count, zero = struct.unpack_from('<hH', b)
    if count <= 0 or zero or any(u32s(b, 4, 3)) or len(b) < 16 + 16 * count:
        return False
    v = struct.unpack_from('<%df' % (4 * count), b, 16)
    if not all(map(math.isfinite, v)) or v[2] <= 0 or v[3]:
        return False
    return all(not v[i + 3] and 0 <= v[i] <= 512 and 0 <= v[i + 1] <= 512 and abs(v[i + 2]) <= 360
               for i in range(4, 4 * count, 4))


_MAGIC = {
    0x88880001: 'texture', 0x86000001: 'animation', 0xFFFF0001: 'colbox', 0x00008001: 'ui',
}
_TAGS = {b'F0G!': 'fog', b'POSD': 'posd', b'LIT!': 'lit', b'PPHD': 'phd', b'RIFF': 'at3', b'\x89PNG': 'png',
         b'\0PGD': 'pgd', b'~PSP': 'elf', b'\x7fELF': 'elf', b'\0PSF': 'psf'}


def detect(b):
    """Format of a buffer, a key of FORMATS."""
    if len(b) < 4:
        return 'unknown'
    if _is_model(b):
        return 'model'
    tag = bytes(b[:4])
    if tag in _TAGS:
        return _TAGS[tag]
    kind = _MAGIC.get(int.from_bytes(tag, 'little'))
    if kind == 'colbox' and not _is_colbox(b) or kind == 'ui' and not _is_ui(b):
        kind = None
    if kind:
        return kind
    if _is_text(b):
        return 'text'
    if _is_render(b):
        return 'render'
    if tag == b'\x01\0\xcc\xcc' and b[8:12] == b'CCSF':
        return 'ccsf'
    for name, test in (('dig', read_dig), ('dig_entry', read_dig_entry), ('asset', read_asset),
                       ('collection', read_collection)):
        if test(b) is not None:
            return name
    for name, test in (('collision', _is_collision), ('shadow', _is_shadow), ('action', _is_action),
                       ('visanimation', _is_visanimation), ('txt', _is_plain_text), ('minimap', _is_minimap)):
        if test(b):
            return name
    return 'unknown'


# ---------------------------------------------------------------- categories of asset containers

SLOTS_3D = {0: 'model', 1: 'textures', 2: 'animations', 3: 'actions', 4: 'hitboxes', 5: 'splines',
            6: 'textures2', 7: 'collision', 8: 'shadow', 9: 'visibility'}

CATEGORIES = {
    'model3d': 'Model', 'anim3d': 'Animations for another model', 'action3d': 'Actions / camera',
    'effect3d': 'Effect', 'sound_bank': 'Sound bank', 'bitmap_text': 'Text with font',
    'font': 'Bitmap font', 'ui_configs': 'UI layouts', 'ui': 'UI screen', 'placeholder': 'Empty',
    'other': 'Asset container',
}


def categorize(b, parts):
    """Kind of an asset container; parts comes from read_asset."""
    if not parts:
        return 'placeholder', {}
    t = {k: detect(b[o:o + s]) for k, (o, s) in parts.items()}
    if t.get(0) == 'model':
        c = 'model3d'
    elif t.get(2) == 'animation' or t.get(9) == 'visanimation':
        c = 'anim3d'
    elif t.get(5) == 'collection' and t.get(6) == 'texture':
        c = 'effect3d'
    elif t.get(3) == 'action':
        c = 'action3d'
    elif t.get(0) == 'phd' and len(parts) == 2:
        c = 'sound_bank'
    elif t.get(0) == 'texture' and 1 in parts and t.get(2) == 'text' and len(parts) == 3:
        c = 'bitmap_text'
    elif t.get(0) == 'texture' and len(parts) == 2 and 1 in parts and parts[1][1] <= 1024 and \
            0 not in b[parts[1][0]:sum(parts[1])]:
        c = 'font'
    elif all(v == 'ui' for v in t.values()):
        c = 'ui_configs'
    else:
        order = [t[k] for k in sorted(t)]
        pairs = len(order) % 2 == 0 and all(x == ('ui', 'texture')[i % 2] for i, x in enumerate(order))
        c = 'ui' if pairs else 'other'
    return c, t
