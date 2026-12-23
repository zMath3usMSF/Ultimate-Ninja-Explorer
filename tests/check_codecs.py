"""The Python versions of the codecs give the same as the ones of codecs.dll. check_codecs.py game.iso [more.iso]"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from une import codecs  # noqa: E402
from une.game import Game  # noqa: E402
from une.tree import Tree  # noqa: E402

def check_ahx(g):
    """Every voice has as many samples as it says; some are also decoded with the Python version."""
    t, n, bad, k = time.time(), 0, [], 0
    for node in Tree(g).nodes.values():
        for c in node.children() if node.format == 'afs' else ():
            if c.format != 'ahx':
                continue
            b = c.data()
            want = int.from_bytes(b[12:16], 'big')
            s = codecs.ahx_decode(b)[1]
            n += 1
            if len(s) != want or not s.any():
                bad.append((c.path, len(s), want))
            if n % 700 == 1 and len(b) < 20000:
                dll, codecs._dll = codecs._dll, None
                other = codecs.ahx_decode(b)[1]
                codecs._dll = dll
                assert other.shape == s.shape and abs(other.astype(int) - s).max() < 2, c.path
                k += 1
        if time.time() - t > 45:
            print('out of time')
            break
    print('ahx: %d in %.0f s, also with Python %d, wrong %d %s' % (n, time.time() - t, k, len(bad), bad[:5]))


for path in sys.argv[1:]:
    g, t, n, adx = Game(path), time.time(), {}, 0
    for f in sorted(g.files.values(), key=lambda f: f.stored)[::7]:
        if time.time() - t > 25:
            break
        if f.inner is None or not 40 < f.stored < 60000:
            continue
        raw = f.raw()
        kind = codecs.detect(raw[:64])
        if codecs.is_adx(raw[:4096]):
            if adx < 2:
                a = codecs.adx_decode(raw)[1]
                dll, codecs._dll = codecs._dll, None
                b = codecs.adx_decode(raw)[1]
                codecs._dll = dll
                assert a.shape == b.shape and (a == b).all(), f.path
                adx += 1
            continue
        if not kind:
            continue
        good = codecs.unpack(raw)
        dll, codecs._dll = codecs._dll, None
        try:
            assert codecs.unpack(raw) == good, f.path
            again = codecs.pack(good, kind, raw)
        finally:
            codecs._dll = dll
        assert codecs.unpack(again) == good, f.path
        n[kind] = n.get(kind, 0) + 1
    print('ok', os.path.basename(path), n, 'adx', adx)
    check_ahx(g)
