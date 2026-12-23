"""Order of the tree and import of a WAV in the .at3 sounds. ui_at3.py game.iso out_folder [saving]"""
import os
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402
from ui_smoke_base import Game, errors, out, pump, ui, w  # noqa: E402
from une import encoders  # noqa: E402

# folders first, by name
wrong = 0


def look(parent, level):
    global wrong
    w._populate(parent) if parent else None
    kids = [w.nodes[i] for i in w.tree.get_children(parent) if i in w.nodes]
    kinds = [not n.is_folder for n in kids]
    names = [n.name.lower() for n in kids if not n.is_folder and not any(c.isdigit() for c in n.name)]
    if kinds != sorted(kinds) or names != sorted(names):
        wrong += 1
        print('order', [n.name for n in kids][:12])
    if level < 4:
        for i in w.tree.get_children(parent)[:12]:
            if i in w.nodes and w.nodes[i].may_have_children():
                look(i, level + 1)


look('', 0)
print('first level:', [w.nodes[i].name for i in w.tree.get_children('')], 'folders in the wrong order:', wrong)
assert not wrong
found = sorted((n for n in w.archive.nodes.values() if n.format == 'at3'), key=lambda n: n.size)
if found:
    n = found[len(found) // 2]
    w.reveal(n)
    pump(10, lambda: getattr(w.current, 'samples', None) is not None and w.current.node is n)
    v = w.current
    print(n.path, w.info_label.cget('text'), str(v.import_button.cget('state')), v.import_button.cget('text'))
    assert str(v.import_button.cget('state')) == 'normal' and w.tree.selection()
    p = os.path.join(out, 'a.wav')
    t = np.arange(48000 * 2) / 48000
    with wave.open(p, 'wb') as f:
        f.setparams((2, 2, 48000, 0, 'NONE', ''))
        f.writeframes((np.stack([np.sin(t * 6283), np.sin(t * 3141)], 1) * 8000).astype('<i2').tobytes())
    old = encoders.At3(n.data())
    ui.filedialog.askopenfilename = lambda **k: p
    v.load()
    pump(10, lambda: w.current.samples is not None and len(w.current.samples) == 88200)
    new = encoders.At3(n.data())
    print(w.info_label.cget('text'), 'offset', new.offset, old.offset)
    assert new.count == 88200 and (new.channels, new.block, new.offset) == (old.channels, old.block, old.offset)
    ui.filedialog.askopenfilename = lambda **k: os.path.join(out, 'b.wav')
    with open(os.path.join(out, 'b.wav'), 'wb') as f:
        f.write(b'nothing')
    count = len(errors)
    v.load()
    assert len(errors) == count + 1 and encoders.At3(n.data()).count == 88200
    errors.pop()
    if len(sys.argv) > 3:
        iso, ok, content = os.path.join(out, 'new.iso'), [], n.data()
        w.save_to(iso, ok.append)
        pump(100, lambda: ok)
        g = Game(iso)
        print('saved', ok, g.files[n.file.path].data() == content)
        assert ok == [True] and g.files[n.file.path].data() == content
        g.close()
        os.remove(iso)
print('ERRORS', len(errors))
sys.stdout.flush()
os._exit(len(errors))
