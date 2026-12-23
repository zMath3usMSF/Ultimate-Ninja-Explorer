"""The containers of each game. All of them give {path: Entry} and rebuild(edits) -> Blob.

Cvm      Ultimate Ninja 2 to 5: CRI ROFS volume, an ISO image with its table of contents enciphered
BinPack  Ultimate Ninja 1: DATA.BIN and STR0.BIN, whose index is BINLIST.TXT
Pidx     Ultimate Ninja Heroes 1 and 2: naruto.dat
Cpk      Ultimate Ninja Heroes 3: data.cpk
Afs      sounds of the CRI games
"""
import struct

from . import codecs
from .blob import Blob, Range, place, up
from .iso import Iso, SECTOR
from .lists import FileList
from .rofs_cipher import make_key

PASSWORD = 'cc2fuku'


class Entry:
    """A file of a container: where it is, and how it is packed."""
    __slots__ = 'path', 'source', 'offset', 'stored', 'size', 'extra'

    def __init__(self, path, source, offset, stored, size=None, extra=None):
        self.path, self.source, self.offset, self.stored, self.size, self.extra = path, source, offset, stored, size, extra

    def raw(self):
        return self.source[self.offset:self.offset + self.stored]

    def data(self):
        return codecs.unpack(self.raw())

    def pack(self, content):
        """Pack a new content like the current one."""
        old = self.raw()
        return codecs.pack(content, codecs.detect(old), old)


# ---------------------------------------------------------------- CVM

class Cvm:
    kind = 'CVM'

    def __init__(self, data, password=PASSWORD):
        self.data = data
        head = data[0:0x1000]
        if head[:4] != b'CVMH' or head[0x800:0x804] != b'ZONE':
            raise ValueError('not a CRI .CVM volume')
        self.encrypted = bool(struct.unpack_from('>I', head, 0x30)[0] & 0x10)
        self.start = struct.unpack_from('>I', head, 0x82C)[0] * SECTOR
        size, = struct.unpack_from('>Q', head, 0x830)
        self.volume = Range(data, self.start, min(size, len(data) - self.start))
        self.iso = Iso(self.volume, make_key(password) if self.encrypted else None)
        self.entries = {f.path: Entry(f.path, self.volume, f.sector * SECTOR, f.size) for f in self.iso.files.values()}
        f = next((self.iso.find(n) for n in ('GZLIST.TXT', 'BINLIST.TXT') if self.iso.find(n)), None)
        self.list_path = f.path if f else None

    def rebuild(self, edits, added=None, removed=(), lists=None):
        """edits, added: {path: stored bytes}. lists: FileList of the disc, for the games that keep it outside."""
        edits, added = dict(edits), dict(added or {})
        table = lists
        if table is None and self.list_path and self.list_path not in edits:
            table = FileList(self.entries[self.list_path].raw())
        if table is not None:
            for path, b in edits.items():
                table.set(path, size=len(b), gzip=len(codecs.unpack(b)) if codecs.detect(b[:8]) else 0)
            for path in removed:
                table.remove(path)
            for path, b in added.items():
                table.add(path, len(b), len(codecs.unpack(b)) if codecs.detect(b[:8]) else 0)
            if lists is None:
                edits[self.list_path] = table.data()
        volume = self.iso.rebuild(edits, added, removed)
        head = bytearray(self.data[0:self.start])
        extra, = struct.unpack_from('>Q', head, 0x824)  # size of the small table before the volume
        struct.pack_into('>Q', head, 0x1C, self.start + len(volume))
        struct.pack_into('>Q', head, 0x804, extra + len(volume) + 0x800 - 12)
        struct.pack_into('>Q', head, 0x830, len(volume))
        out = Blob()
        out.add(0, bytes(head))
        out.add(self.start, volume)
        end = self.start + len(self.volume)
        if len(self.data) > end:
            out.add(len(out), Range(self.data, end, len(self.data) - end))
        return out


# ---------------------------------------------------------------- DATA.BIN + BINLIST.TXT

class BinPack:
    kind = 'BIN'

    def __init__(self, files, list_data):
        """files: {name in lower case: content} of the .BIN files."""
        self.files, self.list = files, FileList(list_data)
        self.entries = {}
        for r in self.list.files.values():
            if r.section in files:
                self.entries[r.name] = Entry(r.name, files[r.section], r.get('offset'), r.get('size'), r.get('gzip'), r.section)
        if not self.entries:
            raise ValueError('BINLIST.TXT does not describe the .BIN files')

    def rebuild(self, edits):
        """({name: Blob}, new BINLIST.TXT)"""
        out = {}
        for name in {self.entries[p].extra for p in edits}:
            rows = sorted((e for e in self.entries.values() if e.extra == name), key=lambda e: e.offset)
            sizes = [len(edits[e.path]) if e.path in edits else e.stored for e in rows]
            spots = place([(e.offset, n) for e, n in zip(rows, sizes)], 0, SECTOR)
            blob = Blob()
            for e, n, at in zip(rows, sizes, spots):
                blob.add(at, edits[e.path] if e.path in edits else Range(e.source, e.offset, e.stored))
                values = {'offset': at, 'size': n}
                if e.path in edits:
                    values['gzip'] = len(codecs.unpack(edits[e.path]))
                self.list.set(e.path, **values)
            blob.size = max(up(blob.size, SECTOR), len(self.files[name]) if not any(
                a != e.offset for a, e in zip(spots, rows)) else 0)
            out[name] = blob
        return out, self.list.data()


# ---------------------------------------------------------------- PIDX, naruto.dat

class Pidx:
    kind = 'DAT'

    def __init__(self, data):
        self.data = data
        head = data[0:0x50]
        if head[:4] != b'PIDX':
            raise ValueError('not a naruto.dat')
        (self.rows_at, self.count, _, self.packs_at, self.packs_size, self.names_at, self.names_size) = \
            struct.unpack_from('<7I', head, 12)
        self.end = up(self.names_at + self.names_size, SECTOR)
        self.head = data[0:self.end]
        self.rows = [struct.unpack_from('<6I', self.head, self.rows_at + 24 * i) for i in range(self.count)]
        self.entries = {}
        self._tree(range(1), '')
        self.packs = []
        for i in range(struct.unpack_from('<I', self.head, self.packs_at)[0]):
            at = self.packs_at + struct.unpack_from('<I', self.head, self.packs_at + 4 + 4 * i)[0]
            name, _, offset, size, count = struct.unpack_from('<5I', self.head, at)
            self.packs.append((at, self._name(name), offset, size))
            self._pack(len(self.packs) - 1, offset, count)

    def _name(self, at):
        at += self.names_at
        return self.head[at:self.head.index(b'\0', at)].decode('cp932')

    def _tree(self, numbers, path):
        """A folder is a row with the number of its first child."""
        for i in numbers:
            folder, name, count, first, size, _ = self.rows[i]
            if folder:
                self._tree(range(first, first + count), path + self._name(name) + '/')
            else:
                self._entry(path + self._name(name), first, self.rows[i][5], size, ('row', i))

    def _pack(self, number, offset, count):
        """Copies of the files that are loaded together, so the UMD does not have to seek."""
        h = self.data[offset:offset + 32]
        _, count, rows, names, names_size = struct.unpack_from('<5I', h)
        table, names = self.data[offset + rows:offset + rows + 16 * count], self.data[offset + names:offset + names + names_size]
        for i in range(count):
            name, at, size, stored = struct.unpack_from('<4I', table, 16 * i)
            self._entry(names[name:names.index(b'\0', name)].decode('cp932'), offset + at, stored, size, ('pack', number, i))

    def _entry(self, path, offset, stored, size, where):
        if path in self.entries:
            self.entries[path].extra.append(where)
        else:
            self.entries[path] = Entry(path, self.data, offset, stored, size, [where])

    def rebuild(self, edits):
        """Every copy of a file changes, in the folders and in the packs."""
        head, new = bytearray(self.head), {}
        for path, b in edits.items():
            for where in self.entries[path].extra:
                new[where] = b, len(codecs.unpack(b))
        items = []  # position, content, function that writes the new position
        for i, r in enumerate(self.rows):
            if not r[0]:
                b, size = new.get(('row', i), (Range(self.data, r[3], r[5]), r[4]))
                items.append((r[3], b, self.rows_at + 24 * i + 12, (size, len(b))))
        for number, (at, _, offset, size) in enumerate(self.packs):
            changed = {k[2]: v for k, v in new.items() if k[0] == 'pack' and k[1] == number}
            b = self._rebuild_pack(offset, size, changed) if changed else Range(self.data, offset, size)
            items.append((offset, b, at + 8, (len(b),)))
        items.sort(key=lambda x: x[0])
        out = Blob()
        for spot, (_, b, at, values) in zip(place([(x[0], up(len(x[1]), SECTOR)) for x in items], self.end, SECTOR), items):
            struct.pack_into('<%dI' % (len(values) + 1), head, at, spot, *values)
            out.add(spot, b)
        out.add(0, bytes(head))
        out.size = up(out.size, SECTOR)
        return out

    def _rebuild_pack(self, offset, size, changed):
        count, rows, names, names_size = struct.unpack_from('<4I', self.data[offset:offset + 32], 4)
        head = bytearray(self.data[offset:offset + up(names + names_size, SECTOR)])
        table = [struct.unpack_from('<4I', head, rows + 16 * i) for i in range(count)]
        out = Blob()
        order = sorted(range(count), key=lambda i: table[i][1])
        sizes = [len(changed[i][0]) if i in changed else table[i][3] for i in order]
        for i, n, at in zip(order, sizes, place([(table[i][1], n) for i, n in zip(order, sizes)], len(head), SECTOR)):
            real = changed[i][1] if i in changed else table[i][2]
            struct.pack_into('<3I', head, rows + 16 * i + 4, at, real, n)
            out.add(at, changed[i][0] if i in changed else Range(self.data, offset + table[i][1], n))
        out.add(0, bytes(head))
        out.size = up(out.size, SECTOR)
        return out

    def patch_program(self, program, new_head):
        """The executable has its own copy of this index and does not read the one of the file. Returns the
        patched program, or None if the copy is not there. The packs are matched by their position."""
        at = program.find(self.head[:0x50])
        if at < 0:
            return None
        out = bytearray(program)
        a, b = self.rows_at, self.packs_at
        if program[at + a:at + b] != self.head[a:b]:
            raise ValueError('the index of the executable is not the one of this naruto.dat')
        out[at + a:at + b] = new_head[a:b]
        fresh = {pack[2:]: new_head[pack[0] + 8:pack[0] + 16] for pack in self.packs}
        for i in range(len(self.packs)):
            p = at + self.packs_at + struct.unpack_from('<I', program, at + self.packs_at + 4 + 4 * i)[0]
            out[p + 8:p + 16] = fresh[struct.unpack_from('<II', program, p + 8)]
        return bytes(out)


# ---------------------------------------------------------------- CPK

_TYPES = 'BbHhIiQqfd'


class Utf:
    """CRI @UTF table whose numbers can be changed in place."""

    def __init__(self, b):
        self.scrambled = b[:4] != b'@UTF'
        if self.scrambled:
            b = self._scramble(b)
        if b[:4] != b'@UTF':
            raise ValueError('unknown @UTF table')
        self.b = bytearray(b)
        rows, strings, _, _, columns, length, self.count = struct.unpack_from('>4I2HI', b, 8)
        self.rows, self.strings, self.length = rows + 8, strings + 8, length
        self.columns, p, at = {}, 32, 0
        for _ in range(columns):
            flags, name = b[p], self._text(struct.unpack_from('>I', b, p + 1)[0])
            kind = {10: 'I', 11: 'Q'}.get(flags & 15) or _TYPES[flags & 15]
            size = struct.calcsize('>' + kind)
            p += 5
            where = None
            if flags & 0x20:
                where, p = ('one', p), p + size
            elif flags & 0x40:
                where, at = ('row', at), at + size
            self.columns[name] = kind, flags & 15 == 10, where

    @staticmethod
    def _scramble(b):
        out, k = bytearray(b), 0x655F
        for i in range(len(out)):
            out[i] ^= k & 255
            k = k * 0x4115 & 0xFFFFFFFF
        return bytes(out)

    def _text(self, at):
        at += self.strings
        return bytes(self.b[at:self.b.index(b'\0', at)]).decode('utf8', 'replace')

    def _place(self, row, name):
        kind, text, where = self.columns.get(name, (None, False, None))
        if where is None:
            return None, text, 0
        return '>' + kind, text, where[1] if where[0] == 'one' else self.rows + row * self.length + where[1]

    def get(self, row, name, default=None):
        kind, text, at = self._place(row, name)
        if kind is None:
            return default
        v, = struct.unpack_from(kind, self.b, at)
        return self._text(v) if text else v

    def set(self, row, name, value):
        kind, _, at = self._place(row, name)
        if kind is not None:
            struct.pack_into(kind, self.b, at, value)

    def data(self):
        return self._scramble(self.b) if self.scrambled else bytes(self.b)


class Cpk:
    kind = 'CPK'

    def __init__(self, data):
        self.data = data
        if data[0:4] != b'CPK ':
            raise ValueError('not a .CPK file')
        self.head = self._table(0)
        toc = self.head.get(0, 'TocOffset')
        if not toc:
            raise ValueError('this .CPK has no names')
        self.toc_at = toc
        self.toc = self._table(toc)
        self.base = min(toc, self.head.get(0, 'ContentOffset') or toc)
        self.align = self.head.get(0, 'Align') or SECTOR
        self.entries = {}
        for i in range(self.toc.count):
            folder, name = self.toc.get(i, 'DirName') or '', self.toc.get(i, 'FileName')
            path = (folder + '/' if folder else '') + name
            self.entries[path] = Entry(path, data, self.base + self.toc.get(i, 'FileOffset'), self.toc.get(i, 'FileSize'),
                                       self.toc.get(i, 'ExtractSize'), i)

    def _table(self, at):
        size, = struct.unpack('<Q', self.data[at + 8:at + 16])
        return Utf(self.data[at + 16:at + 16 + size])

    def rebuild(self, edits):
        rows = sorted(self.entries.values(), key=lambda e: e.offset)
        sizes = [len(edits[e.path]) if e.path in edits else e.stored for e in rows]
        real = {p: len(codecs.unpack(b)) for p, b in edits.items()}
        start = self.head.get(0, 'ContentOffset')
        end = max(up(e.offset + e.stored, self.align) for e in rows)
        spots = place([(e.offset, up(n, self.align)) for e, n in zip(rows, sizes)], start, self.align)
        out, new_end = Blob(), start
        for e, n, at in zip(rows, sizes, spots):
            out.add(at, edits[e.path] if e.path in edits else Range(self.data, e.offset, n))
            self.toc.set(e.extra, 'FileOffset', at - self.base)
            self.toc.set(e.extra, 'FileSize', n)
            if e.path in edits:
                self.toc.set(e.extra, 'ExtractSize', real[e.path])
            new_end = max(new_end, up(at + n, self.align))
        shift = max(0, new_end - end)
        # tables and anything else after the files
        out.add(end + shift, Range(self.data, end, len(self.data) - end))
        for name in ('EtocOffset', 'ItocOffset', 'GtocOffset'):
            at = self.head.get(0, name)
            if at and at >= end:
                self.head.set(0, name, at + shift)
        self.head.set(0, 'ContentSize', self.head.get(0, 'ContentSize') + shift)
        for name, change in (('EnabledPackedSize', sum(len(b) - self.entries[p].stored for p, b in edits.items())),
                             ('EnabledDataSize', sum(n - self.entries[p].size for p, n in real.items()))):
            if self.head.get(0, name) is not None:
                self.head.set(0, name, max(self.head.get(0, name) + change, 0))
        first = bytearray(self.data[0:start])
        for at, table in ((0, self.head), (self.toc_at, self.toc)):
            b = table.data()
            first[at + 16:at + 16 + len(b)] = b
        out.add(0, bytes(first))
        return out


# ---------------------------------------------------------------- AFS

class Afs:
    kind = 'AFS'

    def __init__(self, data):
        self.data = data
        magic, count = struct.unpack('<4sI', data[0:8])
        if magic[:3] != b'AFS' or not 0 < count < 1 << 16:
            raise ValueError('not an .AFS file')
        table = struct.unpack('<%dI' % (2 * count + 2), data[8:16 + 8 * count])
        names, (at, size) = b'', table[-2:]
        if not at or at + size > len(data) or size != 48 * count:  # it can also be right before the first file
            first = min(o for o in table[0:-2:2] if o)
            at, size = struct.unpack('<II', data[first - 8:first])
        if at and size == 48 * count and at + size <= len(data):
            names = data[at:at + size]
        self.names_at = at if names else 0
        self.entries = {}
        for i in range(count):
            offset, size = table[2 * i], table[2 * i + 1]
            name = names[48 * i:48 * i + 32].split(b'\0')[0].decode('cp932', 'replace') if names else ''
            path = name or '%04d' % i
            if path in self.entries:
                path = '%04d_%s' % (i, path)
            if size:
                self.entries[path] = Entry(path, data, offset, size, size, i)

    def rebuild(self, edits):
        rows = sorted(self.entries.values(), key=lambda e: e.offset)
        sizes = [len(edits[e.path]) if e.path in edits else e.stored for e in rows]
        head = bytearray(self.data[0:rows[0].offset])
        out, end, last = Blob(), 0, max(up(e.offset + e.stored, SECTOR) for e in rows)
        for e, n, at in zip(rows, sizes, place([(e.offset, n) for e, n in zip(rows, sizes)], len(head), SECTOR)):
            out.add(at, edits[e.path] if e.path in edits else Range(self.data, e.offset, n))
            struct.pack_into('<II', head, 8 + 8 * e.extra, at, n)
            end = max(end, up(at + n, SECTOR))
        shift = max(0, end - last)
        if len(self.data) > last:
            tail = Range(self.data, last, len(self.data) - last)
            if self.names_at >= last:
                tail = bytearray(self.data[last:len(self.data)])
                self._notes(edits, head, tail, self.names_at - last)
                tail = bytes(tail)
            out.add(last + shift, tail)
        if shift and self.names_at >= last:
            count, = struct.unpack_from('<I', head, 4)
            for at in (8 + 8 * count, len(head) - 8):
                if at + 8 <= len(head) and struct.unpack_from('<I', head, at)[0] == self.names_at:
                    struct.pack_into('<I', head, at, self.names_at + shift)
        if 0 < self.names_at < len(head):
            self._notes(edits, head, head, self.names_at)
        out.add(0, bytes(head))
        out.size = max(out.size, up(end, SECTOR))
        return out

    def _notes(self, edits, head, b, at):
        """The last number of each name: the size of the file, or more often a copy of the numbers at the start of the
        .AFS, one for each name (how many files, position of the first, its size, position of the second...)."""
        for e in self.entries.values():
            p = at + 48 * e.extra + 44
            old, = struct.unpack_from('<I', b, p)
            word = 4 + 4 * e.extra
            if self.data[word:word + 4] == b[p:p + 4]:
                b[p:p + 4] = head[word:word + 4]
            elif old == e.stored and e.path in edits:
                struct.pack_into('<I', b, p, len(edits[e.path]))
