"""Drive the real window without user input. Usage: ui_smoke.py game.iso out_folder path[=kind of viewer] ...
@edit:FILE.CCS changes a texture, adds and removes a file, saves a new image in out_folder, opens it and checks it."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui_smoke_base import Game, base, errors, node, out, pump, ui, w  # noqa: E402


def view(path):
    n = node(path)
    if n is None:
        print('NOT FOUND', path)
        errors.append(path)
        return
    t = time.time()
    w.reveal(n)
    pump(.15)
    v = w.current
    if isinstance(v, base.GalleryViewer):
        pump(15, lambda: 'pictures' in v.label.cget('text') or 'nothing' in v.label.cget('text'))
        print('   ', v.label.cget('text'), '%.1f s' % (time.time() - t))
    else:
        pump(6 if n.format == 'at3' else .4, lambda: n.format == 'at3' and v.samples is not None)
    print('%-50s %-12s %s' % (path[-50:], type(v).__name__, w.info_label.cget('text')))
    if isinstance(v, base.ModelViewer):
        t, a = time.time(), v.frame
        for _ in range(30):
            v.frame = (v.frame + 1) % (v.baked.frames if v.baked else 1)
            v.sync()
        print('    %d animations, %s, %.0f fps, camera %s' % (len(v.sources), v.motions.item(v.motions.selection()[0])['text'],
                                                             30 / (time.time() - t), v.scene.game_camera is not None))
        v.scene.snapshot(640, 400).save(os.path.join(out, 'ui_%s.png' % path.replace('/', '_')))


def edit(path):
    from PIL import Image, ImageOps
    n = node(path)
    g = w.game
    textures = n.child('Textures')
    pick = textures.children()[0]
    png = os.path.join(out, 'new.png')
    Image.open(__import__('io').BytesIO(pick.data())).convert('RGBA').transpose(Image.FLIP_LEFT_RIGHT).save(png)
    assert w.replace_with(pick, png)
    want = {n.file.path: g.edits[n.file.path]}
    got = Image.open(__import__('io').BytesIO(node(path).child('Textures').children()[0].data()))
    d = __import__('numpy').abs(__import__('numpy').asarray(got).astype(int) - __import__('numpy').asarray(Image.open(png)).astype(int))
    print('texture %s changed, average difference %.2f, worst %d' % (pick.name, d.mean(), d.max()))
    gone = None
    if g.can_add(n.parent.path):
        new = os.path.join(out, 'zz_new.ccs')
        with open(new, 'wb') as f:
            f.write(n.data())
        w.add_file(n.parent, new)
        want[n.parent.path + '/ZZ_NEW.CCS'] = n.data()
        victim = next(c for c in n.parent.children() if c.name.upper().endswith('.CCS') and c is not n and 'ZZ_' not in c.name)
        w.reveal(victim)
        pump(.1)
        gone = victim.file.path
        w.remove()
    target, finished = os.path.join(out, 'edited' + os.path.splitext(g.path)[1]), []
    t = time.time()
    w.save_to(target, finished.append)
    pump(170, lambda: finished)
    print('saved', finished, '%.0f s, %s' % (time.time() - t, w.status_var.get()))
    old, new = Game(sys.argv[1]), Game(target)
    names = (set(old.files) | set(want)) - {gone}
    assert set(new.files) == names, sorted(set(new.files) ^ names)[:5]
    assert all(new.files[p].data() == b for p, b in want.items())
    other = [p for p in names if p not in want and new.files[p].home is not None]
    part = other[::max(1, len(other) // 600)]
    bad = [p for p in part if new.files[p].raw() != old.files[p].raw() and 'LIST' not in p]
    print('opened again: %d files, %d compared, different %s' % (len(new.files), len(part), bad[:3]))
    lists = [p for p in new.files if p.upper().endswith(('GZLIST.TXT', 'BINLIST.TXT'))]
    for p in lists:
        a, b = (set(x.files[p].data().decode('cp932').splitlines()) for x in (old, new))
        print(p, 'lines out', sorted(a - b)[:4], 'in', sorted(b - a)[:4])
    if bad:
        errors.append(bad)
    old.close()
    new.close()
    os.remove(target)


for job in sys.argv[3:]:
    if job.startswith('@edit:'):
        edit(job[6:])
    elif job.startswith('@search:'):
        w.search.set(job[8:])
        w.run_search()
        print('search', job[8:], w.status_var.get())
        w.clear_search()
    elif job.startswith('@extract:'):
        n = ui.extract_all(w, [node(job[9:])], os.path.join(out, 'x'), True, True, True, True)
        print('extracted', job[9:], n)
        if n[1]:
            errors.append(n)
    else:
        view(job)
print('ERRORS', len(errors))
w.destroy()
