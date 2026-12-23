"""Virtual tree of a game image.

Sources: a decrypted ISO, a folder with the *.BIN archives or a single *.BIN. Everything is
read through mmap, so opening is instant and nothing is extracted to disk.
"""
import hashlib
import mmap
import os
import re
import struct
import threading
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from . import formats, media, model, moves, names
from .formats import BLOCK, FormatError, u32s

# node kind -> label of the type filter
KINDS = {
    'model': '3D models', 'motion': 'Animations', 'textures': 'Texture sets', 'texture': 'Textures',
    'bank': 'Sound banks', 'audio': 'Sounds and music', 'text': 'Texts', 'action': 'Actions',
    'scene': 'CCS scenes', 'ui': 'UI screens', 'collision': 'Collision', 'data': 'Other data',
}

_KIND_OF = {
    'model': 'model', 'texture': 'textures', 'animation': 'motion', 'at3': 'audio', 'text': 'text', 'txt': 'text',
    'png': 'texture', 'ccsf': 'scene', 'action': 'action', 'collision': 'collision', 'shadow': 'collision',
    'collection': 'container', 'dig_entry': 'container', 'asset': 'container',
}
_KIND_OF_ASSET = {'model3d': 'model', 'anim3d': 'motion', 'action3d': 'action', 'sound_bank': 'bank',
                  'bitmap_text': 'text', 'ui': 'ui', 'ui_configs': 'ui', 'placeholder': 'data'}

GROUPS = {
    'Characters': 'fighters, enemies and bosses', 'Stages': 'maps', 'Music': '', 'Sound banks': 'effects',
    'Texts': 'dialogs, with their font', 'Interface': 'menus and pictures', 'CCS cutscenes': 'ultimate attacks', 'Models': 'props and effects',
    'Missions and events': 'scripts, dialog pictures', 'Data': 'tables', 'Voices': '',
}

_lock = threading.RLock()


def in_order(nodes):
    """How they are shown: folders first, then files, by name. Numbers inside the names count as numbers."""
    return sorted(nodes, key=lambda n: (not n.is_folder, [(0, int(x), '') if x.isdecimal() else (1, 0, x) for x in re.split(r'(\d+)', n.name.lower()) if x]))


class Node:
    """A file or folder of the tree. Children are parsed on demand."""

    def __init__(self, name, parent=None, source=None, offset=0, size=0, fmt=None, kind=None, label='', reader=None):
        self.name, self.parent = name, parent
        self.source, self.offset, self.size = source, offset, size
        self.format, self._kind, self.label = fmt, kind, label
        self.reader = reader  # used by nodes that are not a plain range of bytes
        self.category = self.parts = None
        self.sounds = None  # names of the waves of a sound bank
        self.silent = False
        self._children = [] if source is None and reader is None else None
        self.is_folder = source is None and reader is None

    # -- identity

    @property
    def path(self):
        parts, n = [], self
        while n is not None and n.parent is not None:
            parts.append(n.name)
            n = n.parent
        return '/'.join(reversed(parts))

    @property
    def title(self):
        return self.name + ('   ' + self.label if self.label else '')

    @property
    def stem(self):
        """Readable file name."""
        base = self.name.rsplit('.', 1)[0]
        if base.isdigit() or base in formats.SLOTS_3D.values():
            n = self.parent
            while n is not None and not n.is_folder:
                base = n.name + '_' + base
                n = n.parent
        return base + ('_' + self.label.split('  ')[0].replace(' ', '_') if self.label and self.label.isascii() else '')

    def data(self):
        if self.reader:
            return self.reader()
        return self.source[self.offset:self.offset + self.size] if self.source is not None else b''

    def detect(self):
        if self.format is None and self.source is not None:
            b = self.data()
            self.format = formats.detect(b)
            if self.format == 'asset':
                self.parts = formats.read_asset(b)
                self.category, _ = formats.categorize(b, self.parts)
            elif self.format == 'ccsf' and not self.label:
                self.label = b[12:44].split(b'\0')[0].decode('latin1')
        return self.format

    @property
    def kind(self):
        if self._kind is None:
            f = self.detect()
            self._kind = _KIND_OF_ASSET.get(self.category, 'container') if f == 'asset' else _KIND_OF.get(f, 'data')
        return self._kind

    @property
    def ext(self):
        return formats.FORMATS.get(self.format, ('bin',))[0]

    # -- structure

    def may_have_children(self):
        if self.is_folder:
            return bool(self._children)
        if self._kind == 'texture' or self.reader:
            return False
        return self.kind in ('container', 'textures', 'bank', 'scene') or self.format == 'asset' and bool(self.parts)

    def children(self):
        if self._children is None:
            with _lock:  # the extraction runs in another thread
                if self._children is None:
                    self._children = self._expand()
        return self._children

    def child(self, name):
        return next((c for c in self.children() if c.name == name), None)

    def part(self, slot):
        """Child of an asset container by slot number."""
        self.detect()
        if self.parts and slot in self.parts:
            return self.child(self._slot_name(slot))
        return None

    def _slot_name(self, slot):
        if self.category in ('model3d', 'anim3d', 'action3d', 'effect3d'):
            return formats.SLOTS_3D.get(slot, '%02d' % slot)
        return {'sound_bank': ('header', 'waves'), 'bitmap_text': ('font', 'widths', 'text'),
                'font': ('font', 'widths')}.get(self.category, ())[slot] \
            if self.category in ('sound_bank', 'bitmap_text', 'font') else '%02d' % slot

    def _expand(self):
        f = self.detect()
        if f == 'ccsf':
            from une.ccs import Ccs
            from une.tree import ccs_children
            return ccs_children(self, lambda: Ccs(self.data()))
        if f == 'texture':
            b = self.data()
            return [Node('%02d' % i, self, fmt='texture', kind='texture', size=t.levels[0][4],
                         label='%d x %d' % t.size, reader=lambda i=i: self.data())
                    for i, t in enumerate(media.read_textures(b))]
        if self.category == 'sound_bank':
            b = self.data()
            (o, s), (wo, _) = self.parts[0], self.parts[1]
            waves = media.read_bank(b[o:o + s])
            sounds = self.sounds or (self.parent.sounds if self.parent is not None else None) or ()
            labels = {}
            for wave, sound in zip(media.read_tones(b[o:o + s], len(waves)) if sounds else (), sounds):
                labels[wave] = labels[wave] + ', ' + sound if wave in labels else sound
            return [Node('%03d' % i, self, self.source, self.offset + wo + w[0], w[2], 'adpcm', 'audio',
                         (labels[i] + '  ' if i in labels else '') + '%.2f s' % (w[2] // 16 * 28 / max(w[1], 1)))
                    for i, w in enumerate(waves) if w and w[2]]
        if f == 'asset':
            return [Node(self._slot_name(k), self, self.source, self.offset + o, s,
                         kind='data' if self._slot_name(k) in ('widths', 'header', 'waves') else None)
                    for k, (o, s) in sorted(self.parts.items()) if s]
        if f in ('dig_entry', 'collection'):
            b = self.data()
            table = formats.read_dig_entry(b) if f == 'dig_entry' else formats.read_collection(b)
            return [Node('%02d' % i, self, self.source, self.offset + o, s) for i, (o, s) in enumerate(table) if s]
        return []

    def walk(self):
        for c in self.children():
            yield c
            if c.is_folder or c.may_have_children():
                yield from c.walk()

    def ancestors(self):
        n = self.parent
        while n is not None:
            yield n
            n = n.parent

    @property
    def rate(self):
        """Sample rate of a sound bank waveform."""
        b = self.parent.data()
        o, s = self.parent.parts[0]
        return media.read_bank(b[o:o + s])[int(self.name)][1]


# ---------------------------------------------------------------- sources

def _iso_files(b):
    """[(path, offset, size)] of an ISO 9660 image."""
    out = []

    def walk(sector, size, path):
        p, end = sector * BLOCK, sector * BLOCK + size
        while p < end:
            n = b[p]
            if not n:
                p = (p // BLOCK + 1) * BLOCK
                continue
            lba, = u32s(b, p + 2, 1)
            length, = u32s(b, p + 10, 1)
            name = b[p + 33:p + 33 + b[p + 32]]
            if name not in (b'\0', b'\1'):
                full = path + name.decode('latin1').split(';')[0]
                if b[p + 25] & 2:
                    walk(lba, length, full + '/')
                else:
                    out.append((full, lba * BLOCK, length))
            p += n
    root = 16 * BLOCK + 156
    walk(u32s(b, root + 2, 1)[0], u32s(b, root + 10, 1)[0], '')
    return out


class View:
    """Slice access to a part of a mapped file."""

    def __init__(self, data, offset, size):
        self.data, self.offset, self.size = data, offset, size

    def __len__(self):
        return self.size

    def __getitem__(self, k):
        start, stop, _ = k.indices(self.size)
        return self.data[self.offset + start:self.offset + max(start, stop)]


def _unpack(job):
    path, offset, packed, size = job
    with open(path, 'rb') as f:
        f.seek(offset)
        return formats.decompress(f.read(packed), size)


def unpack_archive(path, base, table, target, progress=lambda s: None):
    """Write an uncompressed copy of an archive (the retail one is compressed)."""
    tmp = target + '.tmp'
    head = len(table) * 16
    with open(tmp, 'wb') as f:
        records, at = bytearray(head), (head + BLOCK - 1) // BLOCK
        with ProcessPoolExecutor() as pool:
            for i in range(0, len(table), 64):
                part = [r for r in enumerate(table[i:i + 64], i) if r[1][0]]
                packed = [r for r in part if r[1][3]]
                done = dict(zip([k for k, _ in packed],
                                pool.map(_unpack, [(path, base + r[0], r[1], r[4]) for _, r in packed])))
                for k, r in part:
                    if k not in done:
                        with open(path, 'rb') as g:
                            g.seek(base + r[0])
                            done[k] = g.read(r[1])
                    struct.pack_into('<IIHHI', records, 16 * k, at, len(done[k]), r[2], 0, len(done[k]))
                    f.seek(at * BLOCK)
                    f.write(done[k])
                    at += (len(done[k]) + BLOCK - 1) // BLOCK
                progress('Unpacking the compressed archive (first time only)... %d%%' % (100 * i // len(table)))
        f.seek(0)
        f.write(records)
    os.replace(tmp, target)


class LooseFile:
    """Slice access to a file that is only opened to read it: a disc can have thousands of voices."""

    def __init__(self, path):
        self.path = path

    def __getitem__(self, k):
        start, stop, _ = k.indices(os.path.getsize(self.path))
        with open(self.path, 'rb') as f:
            f.seek(start)
            return f.read(max(stop - start, 0))


class Archive:
    def __init__(self, path, cache, progress=lambda s: None):
        self.path, self.cache, self.progress = path, cache, progress
        self.maps = []
        self.root = Node('')
        self.root.archive = self
        self.game, self.names = names.Game, None
        self.events, self.owners = {}, {}  # character -> its entry of story animations, and back
        self._entries = None
        self._objects = {}
        files, voices = [], []
        if os.path.isdir(path):
            for d, dirs, fs in os.walk(path):
                if d[len(path):].count(os.sep) >= 4:
                    dirs[:] = []
                for n in fs:
                    p = os.path.join(d, n)
                    if n.lower().endswith('.at3'):
                        voices.append((os.path.relpath(p, path).replace(os.sep, '/'), LooseFile(p), os.path.getsize(p)))
                    if n.lower().endswith('.bin'):
                        files.append((os.path.relpath(p, path).replace(os.sep, '/'), p, self._map(p), 0,
                                      os.path.getsize(p)))
        else:
            m = self._map(path)
            if m[0x8001:0x8006] == b'CD001':
                files = [(n, path, m, o, s) for n, o, s in _iso_files(m)]
            else:
                files = [(os.path.basename(path), path, m, 0, len(m))]
        encrypted, others = False, []
        for name, disk, m, offset, size in files:
            v = View(m, offset, size)
            table = formats.read_dig(v[0:min(size, 1 << 20)], size) if size > BLOCK else None
            if table:
                self._add_dig(name.rsplit('/', 1)[-1], disk, v, offset, table)
            else:
                encrypted |= v[0:4] == b'\0PGD'
                if name.lower().endswith('.at3'):
                    voices.append((name, v, size))
                elif size:
                    others.append((name, v, size))
        if not self.root.children():
            raise FormatError('the archives are encrypted. Decrypt the ISO first (for example with UMDGen or '
                              'PPSSPP, which can dump the decrypted files)' if encrypted
                              else 'no game archive (0000.BIN / 0010.BIN) was found here')
        self._add_voices(voices)
        if len(others) > 1:
            f = self._folder(self.root, 'Disc files')
            for name, v, size in others:
                n = Node(name.replace('PSP_GAME/', '').replace('/', '_'), f, v, 0, size)
                n.format = formats.detect(v[0:min(size, 4096)])
                n._kind = 'texture' if n.format == 'png' else 'data'
                if v[0:4] == b'PSMF':
                    n.format, n._kind = 'pmf', 'movie'
                f._children.append(n)

    def close(self):
        for m, f in self.maps:
            m.close()
            f.close()

    def _map(self, path):
        f = open(path, 'rb')
        m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self.maps.append((m, f))
        return m

    @staticmethod
    def _folder(parent, name, label=''):
        n = next((c for c in parent._children if c.name == name), None)
        if n is None:
            n = Node(name, parent, kind='folder', label=label)
            parent._children.append(n)
        return n

    def _add_voices(self, files):
        """Akatsuki Rising has every line as a file of the disc, in one folder for each language."""
        if not files:
            return
        top = self._folder(self.root, 'Voices')
        for name, v, size in sorted(files, key=lambda x: x[0]):
            folder, _, name = name.rpartition('/')
            folder = {'xa': 'Japanese', 'xa_en': 'English'}.get(folder.rsplit('/', 1)[-1], folder or 'Files')
            f = self._folder(top, folder)
            f._children.append(Node(name.rsplit('.', 1)[0], f, v, 0, size, 'at3', 'audio'))
        for f in top.children():
            self._mark_silent(f.children())

    def _add_dig(self, name, disk, view, base, table):
        if any(r[3] for r in table):
            key = hashlib.sha1(view[0:len(table) * 16]).hexdigest()[:12]
            os.makedirs(self.cache, exist_ok=True)
            target = os.path.join(self.cache, 'unpacked_%s.BIN' % key)
            if not os.path.isfile(target):
                unpack_archive(disk, base, table, target, self.progress)
            view = self._map(target)
            table = formats.read_dig(view)
        top = self._folder(self.root, name)
        used = [(i, r) for i, r in enumerate(table) if r[0]]
        entries, game = [], names.find_game(len(table))
        self.game = game or self.game
        for i, (offset, packed, _, _, _) in used:
            head = view[offset:offset + 16]
            count = u32s(head, 8, 1)[0] // 16
            n = Node('%04d' % i, None, view, offset, packed, 'dig_entry')
            if count == 1:  # the entry only wraps one file
                size, start = u32s(head, 4, 2)
                n = Node('%04d' % i, None, view, offset + start, size)
            entries.append(n)
        first = entries[0].source[entries[0].offset:entries[0].offset + 4] if entries else b''
        if first == b'RIFF' and all(n.source[n.offset:n.offset + 4] == b'RIFF' for n in entries[::50]):
            top.label = 'voices'
            top.entries = entries
            for i, n in enumerate(entries):
                n.format, n._kind, n.parent = 'at3', 'audio', top
            top._children = entries
        else:
            top.label = 'main archive' if game else self.game.archives.get(name, 'extra data')
            if game and game.events:
                self._find_events(entries)
            for n in entries:
                g = self._group(n, game.characters if game else {})
                n.parent = self._folder(top, g, GROUPS.get(g, ''))
                n.parent._children.append(n)
            order = list(GROUPS)
            top._children.sort(key=lambda c: order.index(c.name))
            self.names = self.names or names.SoundNames.find(top)
        self._label_entries()

    def _find_events(self, entries):
        """Story animations: they come right after the first character that uses them, before its other colors."""
        numbers, last = {int(n.name): n for n in entries}, None
        for number in sorted(self.game.characters):
            n = numbers.get(number + 1)
            if n is not None and n.detect() == 'asset' and n.category == 'anim3d':
                last = n
                self.owners[number + 1] = numbers.get(number)
            self.events[number] = last

    def _group(self, n, characters):
        """Folder of an entry, from what it stores."""
        kids = n.children() if n.detect() == 'dig_entry' else [n]
        f = [c.detect() for c in kids]
        cat = [c.category for c in kids]
        if f[0] == 'at3':
            return 'Music'
        if int(n.name) in self.owners and characters:
            return 'Characters'
        if 'bitmap_text' in cat or f[0] in ('text', 'txt'):
            return 'Texts'
        if 'posd' in f:
            return 'Stages'
        if cat[0] == 'sound_bank':
            return 'Sound banks'
        if cat[0] == 'model3d' and len(kids) > 3 and any(
                p in (kids[0].parts or {}) for p in (4,)) or int(n.name) in characters:
            return 'Characters'
        script = kids[2] if len(kids) == 4 and cat[0] in ('ui_configs', 'placeholder') else kids[0]
        if script.data()[:4] == b'\1\0\0\0' and script.format == 'unknown':
            return 'Missions and events'
        inner = [c.detect() for k in kids if k.category == 'other' for c in k.children()]
        if 'text' in inner:
            return 'Missions and events'
        if 'ccsf' in f or 'ccsf' in inner:
            return 'CCS cutscenes'
        if 'model' in f or 'model3d' in cat or any(k.format == 'collection' for k in kids):
            return 'Models'
        if set(cat) & {'ui', 'ui_configs'} or 'ui' in f or 'ui' in inner or f[0] == 'texture':
            return 'Interface'
        return 'Data'

    def _label_entries(self):
        """Internal names: the game stores one for every voice and song. The ones of the characters are ours."""
        for top in self.root.children():
            f = top.child('Characters') if top.label == 'main archive' else None
            for n in f.children() if f else ():
                number = int(n.name)
                n.label = self.game.characters.get(number, n.label)
                if number in self.owners:
                    n.label = self.game.characters[number - 1] + ' (story animations)'
        if not self.names:
            return
        for top in self.root.children():
            if top.label == 'voices' and len(top.children()) == len(self.names.voices):
                for n, s in zip(top.children(), self.names.voices):
                    n.label = s
                self._mark_silent(top.children())
            music = top.child('Music') if top.label == 'main archive' else None
            if music and not music.children()[0].label:
                songs = dict(zip(self.game.songs, self.names.songs))
                for n in music.children():
                    n.label = songs.get(int(n.name), '')
                self._mark_silent(music.children())
            banks = top.child('Sound banks') if top.label == 'main archive' else None
            if banks:
                groups = {}
                for s, g in zip(self.names.effects, self.names.effect_banks):
                    groups.setdefault(g, []).append(s)
                for g, entries in self.game.banks.items():
                    for entry, version in zip(entries, self.game.bank_versions):
                        n = banks.child('%04d' % entry)
                        if n and g in groups:
                            n.sounds = groups[g]
                            n.label = (self._bank_name(groups[g]) + '  ' + (version if len(entries) > 1 else '')).strip()

    @staticmethod
    def _bank_name(sounds):
        first, _, second = sounds[0].partition('_')
        return first + '_' + second.rstrip('0123456789') if 'ev' in second else first

    def object(self, entry, part, item):
        """PropModel of a packed file, or None. They are kept: many moves share them."""
        key = entry, part, item
        if key not in self._objects:
            n = self.entry(entry)
            for name in ('%02d' % part, '%02d' % item):
                n = n.child(name) if n is not None else None
            found = None
            if n is not None and n.detect() == 'asset' and n.category == 'model3d' and n.part(2):
                m = load_model(n)
                group = model.AnimationSet(n.part(2).data())
                if group.bones == len(m.parents):
                    found = moves.PropModel(n, m, group, *read_actions(n))
            self._objects[key] = found
        return self._objects[key]

    @staticmethod
    def _mark_silent(nodes):
        """Songs and voices that were cut from the game point to one same empty recording."""
        sizes = {}
        for n in nodes:
            sizes.setdefault(n.size, []).append(n)
        for same in sizes.values():
            if len(same) >= 5:
                data, count = Counter(hash(n.data()) for n in same).most_common(1)[0]
                for n in same if count >= 5 else ():
                    if hash(n.data()) == data:
                        n.silent, n.label = True, (n.label + '  silent').strip()

    def entry(self, number):
        """Entry of the main archive by number."""
        if self._entries is None:
            self._entries = {int(n.name): n for top in self.root.children() if top.label == 'main archive'
                             for g in top.children() for n in g.children()}
        return self._entries.get(number)

    def find(self, path):
        n = self.root
        for p in path.split('/'):
            n = n.child(p)
            if n is None:
                return None
        return n


# ---------------------------------------------------------------- relations between nodes

def model_part(node):
    """Node with the raw model behind a 'model' node."""
    return node.part(0) if node.detect() == 'asset' else node


def owner_of(node):
    """Asset container of a part, or the node itself."""
    p = node.parent
    return p if p is not None and p.format == 'asset' and node.format != 'asset' else node


def texture_sets(node):
    """Texture containers that can belong to a model: its own first, then the ones next to it."""
    n = owner_of(node)
    out = [n.part(1)] if n.format == 'asset' and n.part(1) else []
    if n.parent is not None and not n.parent.is_folder:
        out += [c for c in n.parent.children() if c.detect() == 'texture' and c is not node]
    return out


def _entry_of(node):
    """Entry of the archive that holds a node."""
    while node.parent is not None and not node.parent.is_folder:
        node = node.parent
    return node


def _archive_of(node):
    while node.parent is not None:
        node = node.parent
    return node.archive


def _story(node):
    """Story animations of a character: [] or [node]"""
    top, arc = _entry_of(node), _archive_of(node)
    if node.name != '00' or not top.name.isdigit() or arc.entry(int(top.name)) is not top:
        return []
    found = arc.events.get(int(top.name))
    return [found] if found is not None else []


def motions_for(node, bones):
    """Animations for a model: [(node, Motion)], its own first, then the rest of the entry."""
    n = owner_of(node)
    sources = [n, *_story(n)]
    top = n
    while top.parent is not None and not top.parent.is_folder:
        top = top.parent
    if top is not n:
        sources += [c for c in top.walk() if c.category == 'anim3d'] if top.format in ('dig_entry', 'collection') else []
    out = []
    for s in sources:
        a = s.part(2) if s.detect() == 'asset' else s if s.format == 'animation' else None
        if a is None or a.detect() != 'animation':
            continue
        group = model.AnimationSet(a.data())
        if group.bones != bones:
            continue
        vis = s.part(9) if s.format == 'asset' else None
        vis = model.Visibility(vis.data()) if vis is not None and vis.detect() == 'visanimation' else None
        act = s.part(3) if s.format == 'asset' else None
        labels = model.animation_names(model.read_actions(act.data())) \
            if act is not None and act.detect() == 'action' else {}
        out += [(a, model.Motion('%03d %s' % (i, labels.get(i, '')), group, i, vis)) for i in range(group.count)]
    return out


def read_actions(node):
    """Actions and visibility tracks of an asset."""
    if node.detect() != 'asset':
        return [], None
    act, vis = node.part(3), node.part(9)
    return (model.read_actions(act.data()) if act is not None and act.detect() == 'action' else [],
            model.Visibility(vis.data()) if vis is not None and vis.detect() == 'visanimation' else None)


def load_model(node):
    """Model of a node, knowing which of its mesh groups are normally hidden."""
    m = model.Model(model_part(node).data())
    top = _entry_of(node)
    if top.name.isdigit() and owner_of(node).name == '00' and _archive_of(node).entry(int(top.name)) is top:
        m.variants = _archive_of(node).game.variants.get(int(top.name), ())
    m.set_groups(*read_actions(owner_of(node)))
    return m


def moves_for(node, m, arc=None):
    """Actions of a model: [(node, Move)]. With the archive they also create their objects."""
    n, top = owner_of(node), _entry_of(node)
    table = arc.game.objects.get(int(top.name)) if arc and top.name.isdigit() and n.name == '00' else None
    out = []
    for s in (n, *_story(n)):
        actions, vis = read_actions(s)
        a = s.part(2) if actions else None
        if a is None or a.detect() != 'animation':
            continue
        group = model.AnimationSet(a.data())
        if group.bones == len(m.parents):
            moved = [moves.Move(x, group, vis, table if s is n else None, arc.object if arc else None) for x in actions]
            out += [(a, x) for x in moved if x.frames]
    return out


def model_for(node):
    """Best model for a node with animations or actions."""
    n = owner_of(node)
    if n.detect() == 'asset' and n.category == 'model3d':
        return n
    a = n.part(2) if n.format == 'asset' else node
    if a is None or a.detect() != 'animation':
        return None
    bones = u32s(a.data(), 4, 1)[0] >> 16
    arc, top = _archive_of(n), _entry_of(n)
    if top.name.isdigit() and arc.owners.get(int(top.name)) and arc.entry(int(top.name)) is top:
        return arc.owners[int(top.name)].child('00')
    for up in n.ancestors():
        if up.is_folder:
            break
        for c in up.walk():
            if c.category == 'model3d' and struct.unpack_from('<H', c.part(0).data(), 0x14)[0] == bones:
                return c
    return None
