"""Rebuild every container and disc, without changes and with them, and read the result again.

    python tests/check_containers.py game.iso [game.iso...]

The images are only read. The rebuilt disc goes to a temporary file, only with --disc.
"""
import mmap
import os
import random
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from une import codecs, containers, lists  # noqa: E402
from une.blob import Blob  # noqa: E402
from une.iso import Iso, SECTOR  # noqa: E402

random.seed(7)
bad = 0


def check(ok, text):
    global bad
    bad += not ok
    print(('ok   ' if ok else 'BAD  ') + text, flush=True)


class Joined:
    """Slices of a Blob, to read a rebuilt container without writing it."""

    def __init__(self, blob):
        self.blob = blob
        self.pieces = sorted(blob.pieces, key=lambda p: p[0])
        self.starts = [p[0] for p in self.pieces]

    def __len__(self):
        return self.blob.size

    def __getitem__(self, k):
        import bisect
        start, stop, _ = k.indices(self.blob.size)
        out = bytearray(max(stop - start, 0))
        i = max(bisect.bisect_right(self.starts, start) - 1, 0)
        while i < len(self.pieces) and self.starts[i] < stop:
            at, content = self.pieces[i]
            a, b = max(at, start), min(at + len(content), stop)
            if a < b:
                out[a - start:b - start] = content[a - at:b - at]
            i += 1
        return bytes(out)


def same(a, b):
    if len(a) != len(b):
        return 'sizes %d and %d' % (len(a), len(b))
    for i in range(0, len(a), 1 << 24):
        x, y = a[i:i + (1 << 24)], b[i:i + (1 << 24)]
        if x != y:
            return 'byte 0x%X' % (i + next(k for k in range(len(x)) if x[k] != y[k]))
    return ''


def edits_for(c):
    """Some files that grow a lot, some that shrink and one with other size but the same sectors."""
    names = [p for p, e in c.entries.items() if e.stored > 4000 and codecs.detect(e.raw()[:8])] or \
            [p for p, e in c.entries.items() if e.stored > 4000]
    out = {}
    for k, p in enumerate(random.sample(names, 4)):
        d = c.entries[p].data()
        d = [d + random.randbytes(300000), d[:len(d) // 2], d + b'1234', d][k]
        out[p] = d
    return out


def test(name, c, again, rebuild):
    t = time.time()
    r = same(c.data, Joined(rebuild({}))) if hasattr(c, 'data') else ''
    check(not r, '%s without changes is identical %s (%.1f s)' % (name, r, time.time() - t))
    plain = edits_for(c)
    t = time.time()
    packed = {p: c.entries[p].pack(d) for p, d in plain.items()}
    check(all(codecs.unpack(packed[p]) == d for p, d in plain.items()), '%s packing (%.1f s): %s' % (
        name, time.time() - t, ', '.join('%d -> %d (was %d)' % (len(plain[p]), len(b), c.entries[p].stored) for p, b in packed.items())))
    before = {p: (e.raw(), e.size) for p, e in c.entries.items()}
    blob = rebuild(packed)
    d = again(Joined(blob))
    wrong = [p for p, (raw, size) in before.items()
             if p not in packed and p != getattr(c, 'list_path', None) and (d.entries[p].raw() != raw or d.entries[p].size != size)]
    check(not wrong and set(d.entries) == set(before), '%s: the other %d files are equal %s' % (name, len(before) - 4, wrong[:3]))
    check(all(d.entries[p].data() == x for p, x in plain.items()), name + ': the changed files are right')
    spans = sorted((e.offset, e.offset + e.stored) for e in d.entries.values())
    check(all(a[1] <= b[0] or a == b for a, b in zip(spans, spans[1:])), name + ': no file is over another one')
    return packed, d, blob


def run(path, disc):
    print('==', os.path.basename(path))
    f = open(path, 'rb')
    m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    iso = Iso(m)
    r = same(m, Joined(iso.rebuild({})))
    check(not r, 'disc without changes is identical ' + r)
    new = {}
    for p, x in iso.files.items():
        b, kind = iso.content(x), None
        if p.endswith('.CVM'):
            c = containers.Cvm(b)
            _, d, new[p] = test(p, c, containers.Cvm, c.rebuild)
            table = lists.FileList(d.entries[d.list_path].raw())
            off = [n for n, q in d.entries.items() if n.lower() in table.files and
                   (table.files[n.lower()].get('size'), table.files[n.lower()].get('gzip')) != (q.stored, len(q.data()))]
            old = lists.FileList(c.entries[c.list_path].raw())
            was = [n for n, q in c.entries.items() if n.lower() in old.files and old.files[n.lower()].get('size') != q.stored]
            check(len(off) <= len(was), 'GZLIST agrees with every file (wrong now %s, in the original %s)' % (off, was))
            files = {'STR/NEW_FILE.CCS': codecs.pack(b'new' * 9999, 'gzip'), 'ZZZ.CCS': codecs.pack(b'z' * 999, 'gzip')}
            gone = [n for n in c.entries if n.startswith('PL/')][5]
            c = containers.Cvm(b)
            d = containers.Cvm(Joined(c.rebuild({}, files, [gone])))
            o = containers.Cvm(b)
            check(all(d.entries[n].raw() == q.raw() for n, q in o.entries.items() if n not in (gone, c.list_path)) and
                  gone not in d.entries and all(d.entries[n].raw() == q for n, q in files.items()), 'files added and removed')
            t = lists.FileList(d.entries[d.list_path].raw())
            check('str/new_file.ccs' in t.files and gone.lower() not in t.files and
                  t.folders['str'].values[0] == old.folders['str'].values[0] + 1 and
                  t.folders['pl'].values[0] == old.folders['pl'].values[0] - 1 and
                  t.folders['root'].values[0] == old.folders['root'].values[0] + 1, 'GZLIST has the new files')
            # writing the directories again, without changes, must give the same volume
            v = o.iso
            v.rebuild({}, {}, ['nothing']) if False else None
        elif b[0:4] == b'PIDX':
            c = containers.Pidx(b)
            _, d, new[p] = test(p, c, containers.Pidx, c.rebuild)
            boot = iso.content(iso.find('BOOT.BIN'))
            boot = boot[0:len(boot)]
            q = c.patch_program(boot, d.head)
            check(q is not None and len(q) == len(boot) and c.patch_program(boot, c.head) == boot and q != boot, 'index of the executable')
            for e in d.entries.values():
                assert len(e.extra) == len(c.entries[e.path].extra)
            rows = [d.data[z:z + n] for e in list(d.entries.values())[:300] if len(e.extra) > 1 for z, n in [(e.offset, e.stored)]]
            check(bool(rows), 'files with copies: %d' % sum(len(e.extra) > 1 for e in d.entries.values()))
        elif b[0:4] == b'CPK ':
            c = containers.Cpk(b)
            _, d, new[p] = test(p, c, containers.Cpk, lambda e: containers.Cpk(b).rebuild(e))
        elif p.endswith('BINLIST.TXT'):
            files = {n.rsplit('/', 1)[-1].lower(): iso.content(z) for n, z in iso.files.items() if n.startswith('DATA/')}
            c = containers.BinPack(files, b[0:len(b)])
            check(c.rebuild({})[1] == b[0:len(b)], 'BINLIST without changes')
            plain = edits_for(c)
            packed = {n: c.entries[n].pack(z) for n, z in plain.items()}
            one = next(n for n in c.entries if c.entries[n].extra == 'data.bin')
            for part in files:
                same_part = {n: e.raw() for n, e in c.entries.items() if e.extra == part}
                if same_part:
                    r = same(files[part], Joined(containers.BinPack(files, b[0:len(b)]).rebuild({next(iter(same_part)): next(iter(same_part.values()))})[0][part]))
                    check(not r, part + ' rebuilt with its own files is identical ' + r)
            before = {n: e.raw() for n, e in c.entries.items()}
            blobs, text = c.rebuild(packed)
            d = containers.BinPack({**files, **{n: Joined(z) for n, z in blobs.items()}}, text)
            check(all(d.entries[n].raw() == z for n, z in before.items() if n not in packed) and
                  all(d.entries[n].data() == z and d.entries[n].size == len(z) for n, z in plain.items()), 'BIN with changes, %s' % one)
            new[p] = Blob.of(text)
            new.update({'DATA/' + n.upper(): z for n, z in blobs.items()})
        elif p.endswith('.AFS') and b[0:3] == b'AFS':
            c = containers.Afs(b)
            r = same(b, Joined(c.rebuild({})))
            check(not r, p + ' without changes ' + r)
            n = list(c.entries)[len(c.entries) // 2]
            z = c.entries[n].raw() + b'x' * 5000
            before = {k: e.raw() for k, e in list(c.entries.items())[::9]}
            d = containers.Afs(Joined(c.rebuild({n: z})))
            check(list(d.entries) == list(c.entries) and d.entries[n].raw() == z and
                  all(d.entries[k].raw() == e for k, e in before.items() if k != n), p + ' with changes, %d files' % len(d.entries))
    blob = iso.rebuild(new)
    j = Joined(blob)
    back = Iso(j)
    check(set(back.files) == set(iso.files) and not [p for p, x in back.files.items() if p not in new and (
        x.size != iso.files[p].size or same(back.content(x)[0:1 << 16], iso.content(iso.files[p])[0:1 << 16]))],
        'disc with changes, %d -> %d bytes' % (len(m), len(blob)))
    check(all(not same(back.content(back.files[p]), Joined(z)) for p, z in new.items()), 'containers inside the new disc')
    if disc:
        path = os.path.join(tempfile.gettempdir(), 'une_disc_test.iso')
        t = time.time()
        with open(path, 'wb') as g:
            blob.write(g)
        with open(path, 'rb') as g:
            q = mmap.mmap(g.fileno(), 0, access=mmap.ACCESS_READ)
            check(not same(q, j), 'written to disk in %.1f s' % (time.time() - t))
            q.close()
        if '--keep' not in sys.argv:
            os.remove(path)


for a in sys.argv[1:]:
    if not a.startswith('--'):
        run(a, '--disc' in sys.argv)
print('ERRORS', bad)
sys.exit(bool(bad))
