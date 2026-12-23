"""A game as one tree of files: the disc, and the files inside its containers.

    g = Game('game.iso')
    g.files['DATA/DATA.CVM/PL/2NRT.CCS'].data()
    g.replace('DATA/DATA.CVM/PL/2NRT.CCS', new_bytes)
    g.save('new.iso')

Nothing changes in the image that is open. The replaced files are kept until save().
"""
import mmap
import os
import re

from . import codecs, containers, psp, soundbanks
from .blob import Blob, Range
from .iso import Iso
from .lists import FileList

TITLES = {code: name for name, codes in {  # executable -> name, the serials are the ones of the database of PCSX2
    'Naruto: Ultimate Ninja': 'SLUS_213.58 SLES_541.63 SLKA_252.32',
    'Naruto: Ultimate Ninja 2': 'SLUS_215.75 SLES_548.78',
    'Naruto: Ultimate Ninja 3': 'SLUS_217.27 SLES_552.37',
    'Naruto Shippuden: Ultimate Ninja 4': 'SLUS_218.62 SLES_554.81 SLES_554.82',
    'Naruto Shippuden: Ultimate Ninja 5': 'SLES_556.05',
    'Naruto: Narutimate Hero': 'SLPS_252.93 SLPS_732.12',
    'Naruto: Narutimate Hero 2': 'SLPS_253.98 SLPS_732.21',
    'Naruto: Narutimate Hero 3': 'SLPS_255.89 SLPS_732.51 SLPM_611.35',
    'Naruto Shippuden: Narutimate Accel': 'SLPS_257.68 SLPM_611.57',
    'Naruto Shippuden: Narutimate Accel 2': 'SLPS_258.37 SLPM_680.19',
}.items() for code in codes.split()}
MAKERS = {'SL': 'PS2', 'SC': 'PS2', 'PB': 'PS2', 'UL': 'PSP', 'UC': 'PSP', 'NP': 'PSP'}  # how a serial starts


class File:
    """A file of the tree. inner: the Entry of its container, None for the ones that are directly on the disc."""

    def __init__(self, game, path, source, home=None, inner=None):
        self.game, self.path, self.source, self.home, self.inner = game, path, source, home, inner

    @property
    def name(self):
        return self.path.rsplit('/', 1)[-1]

    @property
    def stored(self):
        """Size inside the container."""
        return self.inner.stored if self.inner else len(self.source)

    def raw(self):
        return self.inner.raw() if self.inner else self.source[0:len(self.source)]

    def head(self, n=64):
        if self.inner:
            return self.inner.source[self.inner.offset:self.inner.offset + min(n, self.inner.stored)]
        return self.source[0:min(n, len(self.source))]

    def data(self):
        """Content without compression, with the pending change."""
        if self.path in self.game.edits:
            return self.game.edits[self.path]
        return self.original()

    def original(self):
        b = self.raw()
        return codecs.unpack(b) if self.inner else b


class Home:
    """A container and where it is."""

    def __init__(self, path, box, parts):
        self.path, self.box, self.parts = path, box, parts  # parts: files of the disc that it rewrites


class Game:
    def __init__(self, path):
        self.path = path
        self.file = open(path, 'rb')
        self.map = mmap.mmap(self.file.fileno(), 0, access=mmap.ACCESS_READ)
        self.edits, self.added, self.removed = {}, {}, set()
        self.files, self.homes, self.notes = {}, [], []
        self.iso, self.title, self.code = None, '', ''
        try:
            if self.map[0x8001:0x8006] == b'CD001':
                self.iso = Iso(self.map)
                self._disc()
            else:
                whole = Range(self.map, 0, len(self.map))
                name = os.path.basename(path)
                if not self._container('', whole):
                    self.files[name] = File(self, name, whole)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.map.close()
        self.file.close()

    @property
    def console(self):
        """From the serial (SLUS_213.58, ULUS10518), or from the folders when there is none."""
        return MAKERS.get(self.code[:2].upper()) or ('PSP' if any(p.startswith('PSP_GAME/') for p in self.files) else 'PS2')

    def _disc(self):
        iso = self.iso
        for f in iso.files.values():
            self.files[f.path] = File(self, f.path, iso.content(f))
        cnf, sfo = iso.find('SYSTEM.CNF'), iso.files.get('PSP_GAME/PARAM.SFO')
        if cnf:
            m = re.search(rb'BOOT2\s*=\s*cdrom0:\\+([^;\s]+)', iso.content(cnf)[0:cnf.size])
            self.code = m[1].decode() if m else ''
            self.title = TITLES.get(self.code, '')
        elif sfo:
            info = read_sfo(iso.content(sfo)[0:sfo.size])
            self.code, self.title = info.get('DISC_ID', ''), info.get('TITLE', '').replace('\n', ' ')
        self._binlist()
        for path in list(self.files):
            if self.files[path].home is None:
                self._container(path, self.files[path].source)

    def _binlist(self):
        f = self.iso.find('BINLIST.TXT')
        if not f:
            return
        folder = f.path.rpartition('/')[0]
        parts = {p.rsplit('/', 1)[-1].lower(): p for p in self.iso.files if p.rpartition('/')[0] == folder}
        try:
            box = containers.BinPack({n: self.files[p].source for n, p in parts.items()}, self.files[f.path].raw())
        except ValueError:
            return  # a game with a .CVM can also have this list
        home = Home(folder, box, {**{n: parts[n] for n in {e.extra for e in box.entries.values()}}, 'list': f.path})
        self.homes.append(home)
        for e in box.entries.values():
            path = '%s/%s' % (parts[e.extra], e.path)
            self.files[path] = File(self, path, None, home, e)

    def _container(self, path, source):
        magic = source[0:4]
        kind = {b'CVMH': containers.Cvm, b'PIDX': containers.Pidx, b'CPK ': containers.Cpk, b'AFS\0': containers.Afs}.get(magic)
        if kind is None:
            return False
        try:
            box = kind(source)
        except ValueError as e:
            self.notes.append('%s: %s' % (path or os.path.basename(self.path), e))
            return False
        home = Home(path, box, {'': path})
        self.homes.append(home)
        for e in box.entries.values():
            full = (path + '/' if path else '') + e.path
            self.files[full] = File(self, full, None, home, e)
        return True

    # ------------------------------------------------------------ changes

    @property
    def changed(self):
        return bool(self.edits or self.added or self.removed)

    def replace(self, path, content):
        """content: the file without compression, it is packed like the original."""
        f = self.files[path]
        if path in self.added:
            self.added[path] = content
        elif content == f.original():
            self.edits.pop(path, None)
            return
        elif f.home is None and any(path in h.parts.values() for h in self.homes):
            raise ValueError('replace the files inside this container, not the container')
        self.edits[path] = content

    def revert(self, path):
        self.edits.pop(path, None)
        self.removed.discard(path)
        if self.added.pop(path, None) is not None:
            del self.files[path]

    def can_add(self, path):
        """Container of a folder where files can be added, or None. The game finds them by name only in the .CVM."""
        return next((h for h in self.homes if h.box.kind == 'CVM' and (path + '/').startswith(h.path + '/' if h.path else '')), None)

    def add(self, path, content):
        home = self.can_add(path)
        if home is None:
            raise ValueError('files can only be added inside a .CVM')
        path = path.upper() if path.startswith(home.path.upper()) else home.path + path[len(home.path):].upper()
        if path in self.files:
            raise ValueError('%s already exists' % path)
        inner = path[len(home.path) + 1 if home.path else 0:]
        if inner.rpartition('/')[0] and not any(d.path == inner.rpartition('/')[0] + '/' for d in home.box.iso.folders):
            raise ValueError('that folder does not exist')
        self.added[path] = self.edits[path] = content
        self.files[path] = File(self, path, content, home, None)
        return path

    def remove(self, path):
        if path in self.added:
            self.revert(path)
            return
        if self.files[path].home is None or self.files[path].home.box.kind != 'CVM':
            raise ValueError('files can only be removed from a .CVM')
        self.edits.pop(path, None)
        self.removed.add(path)

    # ------------------------------------------------------------ writing

    def build(self, progress=lambda text: None):
        """Blob of the new image (or of the new container, when that is what is open)."""
        disc, out = {}, None  # new content of the files of the disc
        outside = None
        for home in self.homes:
            n = len(home.path) + 1 if home.path else 0
            edits, added = {}, {}
            for path, content in self.edits.items():
                f = self.files[path]
                if f.home is not home:
                    continue
                progress('Packing %s' % f.name)
                if path in self.added:
                    added[path[n:]] = codecs.pack(content, 'gzip') if path.endswith('.CCS') else content
                else:
                    edits[f.inner.path] = f.inner.pack(content)
            removed = [p[n:] for p in self.removed if self.files[p].home is home]
            if not (edits or added or removed):
                continue
            progress('Rebuilding %s' % (home.path or os.path.basename(self.path)))
            box = home.box
            if box.kind == 'BIN':
                blobs, text = containers.BinPack(box.files, self.files[home.parts['list']].raw()).rebuild(edits)
                disc[home.parts['list']] = text
                disc.update({home.parts[k]: b for k, b in blobs.items()})
                continue
            fresh = type(box)(box.data)  # rebuild() changes the tables of the object
            if box.kind == 'CVM':
                lists = None
                if box.list_path is None:  # the list is on the disc, next to the .CVM
                    outside = outside or self._outside_list()
                    lists = outside and outside[1]
                out = fresh.rebuild(edits, added, removed, lists)
            else:
                out = fresh.rebuild(edits)
            if box.kind == 'DAT':
                disc.update(self._programs(box, out))
            if home.path:
                disc[home.path] = out
        if outside:
            disc[outside[0]] = outside[1].data()
        for path, content in self.edits.items():
            if self.files[path].home is None:
                disc[path] = content
        self._sound_table(disc)
        if self.iso is None:
            return out or Blob.of(self.edits[os.path.basename(self.path)])
        progress('Rebuilding the disc')
        return Iso(self.map).rebuild(disc)

    def _sound_table(self, disc):
        """SNDDATA.BIN and the executable go together: it has the position and the sizes of each sound bank."""
        for path, content in self.edits.items():
            f = self.files[path]
            if f.name.upper() != 'SNDDATA.BIN' or path in self.added:
                continue
            program = self.iso and self.iso.find(self.code)
            if program:
                new = soundbanks.sync(f.original(), content, disc.get(program.path) or self.files[program.path].data())
                if new:
                    disc[program.path] = new
            elif [x.row() for x in soundbanks.read(f.original())] != [x.row() for x in soundbanks.read(content)]:
                raise ValueError('open the ISO of the game: with other sizes the executable has to change too')

    def _outside_list(self):
        for p, f in self.files.items():
            if f.home is None and f.name.upper() in ('GZLIST.TXT', 'BINLIST.TXT'):
                return p, FileList(f.data())
        return None

    def _programs(self, box, blob):
        """Ultimate Ninja Heroes: the executable has a copy of the index of naruto.dat. The changed program is
        written without encryption (custom firmwares and emulators run it, a console with the official one does not)."""
        head = next(c for at, c in blob.pieces if at == 0)
        out = {}
        for name in ('EBOOT.BIN', 'BOOT.BIN'):
            path = 'PSP_GAME/SYSDIR/' + name
            if path not in self.files:
                continue
            b = self.files[path].data()
            if psp.tag(b) is not None:
                b = psp.decrypt(b)
            new = box.patch_program(b, head) if b[:4] == b'\x7fELF' else None
            if new:
                out[path] = new
        if self.iso and not out:
            raise ValueError('the index of naruto.dat was not found in the executable')
        return out

    def save(self, target, progress=lambda text: None):
        """Write the new image. It cannot be the one that is open."""
        if os.path.exists(target) and os.path.samefile(target, self.path):
            raise ValueError('the open image cannot be overwritten, choose another name')
        blob = self.build(progress)
        tmp, last = target + '.part', [-1]

        def show(done, total):
            k = done * 100 // max(total, 1)
            if k != last[0]:
                last[0] = k
                progress('Writing %s... %d%%' % (os.path.basename(target), k))
        try:
            with open(tmp, 'wb') as f:
                blob.write(f, show)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def read_sfo(b):
    """Values of a PARAM.SFO."""
    import struct
    if b[:4] != b'\0PSF':
        return {}
    names, values, count = struct.unpack_from('<3I', b, 8)
    out = {}
    for i in range(count):
        key, kind, n, _, at = struct.unpack_from('<HHIII', b, 20 + 16 * i)
        name = b[names + key:b.index(b'\0', names + key)].decode()
        v = b[values + at:values + at + n]
        out[name] = v.rstrip(b'\0').decode('utf8', 'replace') if kind == 0x204 else struct.unpack('<I', v[:4])[0]
    return out
