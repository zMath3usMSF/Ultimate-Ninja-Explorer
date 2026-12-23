"""ISO 9660 images: the discs, and the volume inside the .CVM files (with its table of contents enciphered)."""
import struct

from . import rofs_cipher
from .blob import Blob, Range, place, up

SECTOR = 2048


def both(n):
    """32 bit number in the two byte orders."""
    return struct.pack('<I', n) + struct.pack('>I', n)


class IsoFile:
    __slots__ = 'path', 'sector', 'size', 'record', 'folder'

    def __init__(self, path, sector, size, record, folder):
        self.path, self.sector, self.size = path, sector, size
        self.record, self.folder = record, folder  # raw directory record, Folder

    @property
    def end(self):
        return self.sector + (self.size + SECTOR - 1) // SECTOR


class Folder:
    __slots__ = 'path', 'sector', 'size', 'record', 'parent', 'items', 'own'

    def __init__(self, path, sector, size, record, parent):
        self.path, self.sector, self.size, self.record, self.parent = path, sector, size, record, parent
        self.items, self.own = [], []  # files and folders in the order of the disc; the "." and ".." records


class Iso:
    def __init__(self, data, key=None):
        self.data, self.key = data, key
        self.sectors = len(data) // SECTOR
        self.header = self._read(16)
        if self.header[:6] != b'\1CD001':
            raise ValueError('wrong password' if key else 'not an ISO 9660 image')
        self.files, self.folders = {}, []
        root = self.header[156:190]
        self.root = self._folder('', root, None)
        self.first = min([f.sector for f in self.files.values() if f.size], default=self.sectors)

    def _read(self, sector, count=1):
        b = self.data[sector * SECTOR:(sector + count) * SECTOR]
        return rofs_cipher.cipher(b, sector, self.key) if self.key else b

    def _folder(self, path, record, parent):
        sector, size = struct.unpack_from('<I', record, 2)[0], struct.unpack_from('<I', record, 10)[0]
        me = Folder(path, sector, size, record, parent)
        self.folders.append(me)
        b, p = self._read(sector, up(size, SECTOR) // SECTOR), 0
        while p < size:
            n = b[p]
            if not n:
                p = up(p + 1, SECTOR)
                continue
            r = b[p:p + n]
            p += n
            name = r[33:33 + r[32]]
            if name in (b'\0', b'\1'):
                me.own.append(r)
                continue
            full = path + name.decode('cp932', 'replace').split(';')[0]
            if r[25] & 2:
                me.items.append(self._folder(full + '/', r, me))
            else:
                f = IsoFile(full, *struct.unpack_from('<I', r, 2), *struct.unpack_from('<I', r, 10), r, me)
                self.files[full] = f
                me.items.append(f)
        return me

    def find(self, name):
        """File by path or by name, whatever the case."""
        name = name.upper()
        for path, f in self.files.items():
            if path.upper() == name or '/' not in name and path.upper().rsplit('/', 1)[-1] == name:
                return f
        return None

    def content(self, f):
        return Range(self.data, f.sector * SECTOR, f.size)

    # ------------------------------------------------------------ writing

    def _table(self):
        """Sectors of the table of contents, the only enciphered ones: the game deciphers the volume
        descriptor and the directories it opens, never the sectors that happen to be between them."""
        out, s = {16}, 17
        while self._read(s)[1:6] == b'CD001':
            out.add(s)
            s += 1
        size, = struct.unpack_from('<I', self.header, 132)
        for at in self._path_tables():
            out.update(range(at, at + up(size, SECTOR) // SECTOR))
        for d in self.folders:
            out.update(range(d.sector, d.sector + up(d.size, SECTOR) // SECTOR))
        return out

    def _path_tables(self):
        return [n for n in struct.unpack_from('<II', self.header, 140) + struct.unpack_from('>II', self.header, 148) if n]

    def rebuild(self, edits=None, added=None, removed=()):
        """Blob of the image with other contents. edits and added: {path: content}.

        Files can be added to the folders that exist. The dates and everything else are kept.
        """
        edits, added = dict(edits or {}), dict(added or {})
        table, patched = self._table(), {}
        if added or removed:
            for path, content in added.items():
                self._add(path, len(content))
            for path in removed:
                f = self.files.pop(path)
                f.folder.items.remove(f)
            edits.update(added)
        else:
            patched = {s: bytearray(self._read(s)) for s in sorted(table)}
        first = self._layout_folders() if added or removed else 0

        files = sorted((f for f in self.files.values()), key=lambda f: (f.sector, f.size))
        # identical files can share their sectors
        groups = {}
        for f in files:
            groups.setdefault((f.sector, None) if f.sector and f.path not in edits else (f.sector, f.path), []).append(f)
        order = sorted(groups, key=lambda k: (k[0], k[1] or '')) if first == 0 else \
            sorted(groups, key=lambda k: (k[0] or 1 << 40, k[1] or ''))
        sizes = [max((len(edits[f.path]) if f.path in edits else f.size) for f in groups[k]) for k in order]
        aligned = files and all(f.sector % 16 == 0 for f in files if f.sector)
        start = first or 0
        spots = place([(k[0], up(n, SECTOR) // SECTOR) for k, n in zip(order, sizes)], start, 16 if aligned else 1)
        out, moved = Blob(), {}
        last_old, last_new = max((f.end for f in files if f.record), default=0), start
        for k, size, spot in zip(order, sizes, spots):
            for f in groups[k]:
                content = edits.get(f.path)
                moved[f.path] = spot, len(content) if content is not None else f.size
            one = groups[k][-1]
            out.add(spot * SECTOR, edits[one.path] if one.path in edits else Range(self.data, k[0] * SECTOR, size))
            last_new = max(last_new, spot + up(size, SECTOR) // SECTOR)

        total = self.sectors + max(0, last_new - last_old)
        if first:
            patched = self._write_folders(moved)
        else:
            self._patch_records(patched, moved)
        head = patched[16]
        head[80:88] = both(struct.unpack_from('<I', self.header, 80)[0] + total - self.sectors)
        if not self.key:
            self._udf(patched, moved, total)
        used = [(a, a + len(c)) for a, c in out.pieces]
        for s, b in patched.items():
            b = bytes(b)
            out.add(s * SECTOR, rofs_cipher.cipher(b, s, self.key) if self.key and s in table | set(patched) else b)
            used.append((s * SECTOR, (s + 1) * SECTOR))
        stale = sorted((f.sector * SECTOR, f.end * SECTOR) for f in self.files.values()
                       if f.record and f.size and (f.path in edits or moved[f.path][0] != f.sector))
        self._keep_the_rest(out, used, last_new * SECTOR, last_old * SECTOR, first * SECTOR, stale)
        out.size = total * SECTOR
        return out

    def _keep_the_rest(self, out, used, new_end, old_end, first, stale):
        """Bytes of the image that belong to no file: system area, gaps and the end of the disc."""
        used.sort()
        at, k = 0, 0
        for a, b in used + [(new_end, new_end)]:
            stop = min(a, old_end)
            if not (first and at >= 16 * SECTOR):
                while at < stop:  # without what is left of the files that moved
                    while k < len(stale) and stale[k][1] <= at:
                        k += 1
                    s, e = stale[k] if k < len(stale) else (stop, stop)
                    if s > at:
                        out.add(at, Range(self.data, at, min(s, stop) - at))
                    at = max(at, min(e, stop)) if s <= stop else stop
            at = max(at, b)
        tail = self.sectors * SECTOR - old_end
        done = {a for a, _ in used if a >= new_end}
        if done:
            for i in range(0, tail, SECTOR):
                if new_end + i not in done:
                    out.add(new_end + i, Range(self.data, old_end + i, SECTOR))
        elif tail:
            out.add(new_end, Range(self.data, old_end, tail))

    @staticmethod
    def _patched(record, sector, size):
        r = bytearray(record)
        r[2:18] = both(sector) + both(size)
        return bytes(r)

    def _patch_records(self, patched, moved):
        for d in self.folders:
            for s in range(d.sector, d.sector + up(d.size, SECTOR) // SECTOR):
                b, p = patched[s], 0
                while p < SECTOR and b[p]:
                    if not b[p + 25] & 2:
                        path = d.path + bytes(b[p + 33:p + 33 + b[p + 32]]).decode('cp932', 'replace').split(';')[0]
                        sector, size = moved[path]
                        b[p + 2:p + 18] = both(sector) + both(size)
                    p += b[p]

    # -- new directories

    def _add(self, path, size):
        folder, _, name = path.rpartition('/')
        home = next((d for d in self.folders if d.path.rstrip('/').upper() == folder.upper()), None)
        if home is None:
            raise ValueError('the folder %s does not exist' % folder)
        if home.path + name in self.files:
            raise ValueError('%s already exists' % path)
        raw = name.upper().encode('cp932') + b';1'
        model = next((f.record for f in self.files.values()), None)
        record = bytearray(33) + raw + (b'' if len(raw) & 1 else b'\0')
        if model:
            record[18:32] = model[18:32]
        record[0], record[32] = len(record), len(raw)
        f = IsoFile(home.path + name, 0, size, bytes(record), home)
        self.files[f.path] = f
        at = next((i for i, x in enumerate(home.items) if x.record[33:33 + x.record[32]] > raw), len(home.items))
        home.items.insert(at, f)

    def _records(self, d, moved=None):
        """Content of a directory. Records never cross a sector."""
        out = bytearray()
        rows = [self._patched(d.own[0], d.sector, d.size), self._patched(d.own[1], (d.parent or d).sector, (d.parent or d).size)]
        for x in d.items:
            if isinstance(x, Folder):
                rows.append(self._patched(x.record, x.sector, x.size))
            else:
                rows.append(self._patched(x.record, *(moved or {}).get(x.path, (0, 0))))
        for r in rows:
            if len(out) % SECTOR + len(r) > SECTOR:
                out += bytes(-len(out) % SECTOR)
            out += r
        return out + bytes(-len(out) % SECTOR)

    def _layout_folders(self):
        """Give every directory its new place, one after the other, and return the first free sector."""
        at = min(d.sector for d in self.folders)
        for d in self.folders:
            d.size = len(self._records(d))
        for d in sorted(self.folders, key=lambda d: d.sector):
            d.sector = at
            at += d.size // SECTOR
        return at

    def _write_folders(self, moved):
        out = {16: bytearray(self.header)}
        s = 17
        while self._read(s)[1:6] == b'CD001':
            out[s] = bytearray(self._read(s))
            s += 1
        out[16][158:174] = both(self.root.sector) + both(self.root.size)
        for d in self.folders:
            b = self._records(d, moved)
            for i in range(0, len(b), SECTOR):
                out[d.sector + i // SECTOR] = b[i:i + SECTOR]
        size, = struct.unpack_from('<I', self.header, 132)
        for order, places in (('<', struct.unpack_from('<II', self.header, 140)), ('>', struct.unpack_from('>II', self.header, 148))):
            for at in filter(None, places):
                b = bytearray(self._read(at, up(size, SECTOR) // SECTOR))
                self._path_table(b, size, order)
                for i in range(0, len(b), SECTOR):
                    out[at + i // SECTOR] = b[i:i + SECTOR]
        return out

    def _path_table(self, b, size, order):
        names, p = [''], 0
        by_path = {d.path: d for d in self.folders}
        while p < size:
            n = b[p]
            parent, = struct.unpack_from(order + 'H', b, p + 6)
            name = bytes(b[p + 8:p + 8 + n])
            path = '' if p == 0 else names[parent] + name.decode('cp932', 'replace') + '/'
            names.append(path)
            struct.pack_into(order + 'I', b, p + 2, by_path[path].sector)
            p += 8 + n + (n & 1)

    # -- UDF, the second table of contents of the DVD games

    def _udf(self, patched, moved, total):
        """The PS2 only uses the ISO 9660 tables, but Windows prefers these ones when it opens the image."""
        if self.sectors < 300 or self._read(256)[:2] != b'\2\0':
            return False
        old = {}
        for path, (sector, size) in moved.items():
            f = self.files[path]
            old[f.sector, f.size] = sector, size
        start = None
        for s in range(32, min(self.first, 256 + 4096)):
            b = self._read(s)
            tag = b[0] | b[1] << 8
            if s in patched or not tag or (sum(b[:4]) + sum(b[5:16])) & 255 != b[4]:
                continue
            b = bytearray(b)
            if tag == 5:
                start, length = struct.unpack_from('<II', b, 188)
                struct.pack_into('<I', b, 192, length + total - self.sectors)
            elif tag == 9:  # the size of the partition
                n, = struct.unpack_from('<I', b, 72)
                length, = struct.unpack_from('<I', b, 80 + 4 * n - 4)
                struct.pack_into('<I', b, 80 + 4 * n - 4, length + total - self.sectors)
            elif tag == 261 and b[27] == 5 and start and not b[34] & 7:
                at = 176 + struct.unpack_from('<I', b, 168)[0]
                length, spot = struct.unpack_from('<II', b, at)
                new = old.get((spot + start, length & 0x3FFFFFFF))
                if not new or struct.unpack_from('<I', b, 172)[0] != 8 or new[1] >> 30:
                    continue
                struct.pack_into('<II', b, at, new[1], new[0] - start)
                struct.pack_into('<QQ', b, 56, new[1], up(new[1], SECTOR) // SECTOR)
            else:
                continue
            patched[s] = _signed(b)
        if self._read(self.sectors - 1)[:2] == b'\2\0' and total != self.sectors:  # the second anchor is the last sector
            b = bytearray(self._read(self.sectors - 1))
            struct.pack_into('<I', b, 12, total - 1)
            patched[total - 1] = _signed(b)
        return True


def _signed(b):
    """Update the two checksums of a UDF descriptor."""
    crc, n = 0, b[10] | b[11] << 8
    for c in b[16:16 + n]:
        crc ^= c << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    b[8:10] = struct.pack('<H', crc)
    b[4] = (sum(b[:4]) + sum(b[5:16])) & 255
    return b
