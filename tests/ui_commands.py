"""Menu, opponent, colors, restoring, extraction and changing of game in the real window.
ui_commands.py first.iso second.iso out_folder (first: Ultimate Ninja 5, second: any other one)"""
import os
import sys
from types import SimpleNamespace

sys.argv, args = [sys.argv[0], sys.argv[1], sys.argv[3]], sys.argv
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image  # noqa: E402

ui = __import__('ui_smoke_base')
w, pump, node, errors, app, out = ui.w, ui.pump, ui.node, ui.errors, ui.ui, ui.out
P = 'DATA/DATA.CVM/PL/2NRWBOD1.CCS'


def menu(n):
    w.reveal(n)
    pump(.2)
    w.menu.tk_popup = lambda *a: None
    box = w.tree.bbox(w.tree.selection()[0])
    w._popup(SimpleNamespace(y=box[1] + 3, x_root=0, y_root=0))
    return [w.menu.entrycget(w.first_edit + i, 'state') == 'normal' for i in range(5)]


assert menu(node('DATA/DATA.CVM/PL')) == [False, False, True, False, False]
assert menu(node(P)) == [True, False, False, True, False]
assert menu(node('DATA/DATA.CVM/GZLIST.TXT')) == [False] * 5
v = w.viewer(app.CcsViewer)
w.reveal(node('DATA/DATA.CVM/STR/D01_10.CCS'))
pump(.3)
print('opponents', len(v.fighters), v.opponent.cget('values')[:4])
before = v.scene.snapshot(400, 300)
v.opponent.current(5)
v.pick_opponent()
pump(.3)
v.frame = 100
v.sync()
v.scene.snapshot(640, 480).save(os.path.join(out, 'opponent.png'))
print('with', v.opponent.get(), len(v.model.meshes), 'meshes, camera', v.scene.game_camera is not None)
for x in (v.camera_button, v.opponent):
    assert x.winfo_ismapped() and x.winfo_x() + x.winfo_width() <= x.master.winfo_width()
assert v.surface.winfo_height() > 300 and w.save_button.winfo_x() > w.type_filter.winfo_x() + w.type_filter.winfo_width()
v.drag(SimpleNamespace(x=5, y=9), 'rotate')
assert v.scene.game_camera is None and not v.camera_on.get()
w.reveal(node(P))
pump(.3)
a = v.scene.snapshot(400, 400)
print('colors', v.palette.cget('values'))
v.palette.current(1)
v.pick_palette()
pump(.1)
b = v.scene.snapshot(400, 400)
b.save(os.path.join(out, 'colors.png'))
assert a.tobytes() != b.tobytes()
w._raw()
pump(.1)
assert 'version 123' in w.current.text.get('1.0', '2.0')
n = node(P)
old = n.data()
other = os.path.join(out, 'other.ccs')
with open(other, 'wb') as f:
    f.write(node('DATA/DATA.CVM/PL/2SKWBOD1.CCS').data())
assert w.replace_with(n, other) and n.data() != old and str(w.save_button.cget('state')) == 'normal'
assert menu(node(P)) == [True, True, False, True, False]
with open(other, 'wb') as f:
    f.write(b'nothing')
print('expected error:')
assert not w.replace_with(n, other)
errors.clear()
w.reveal(node(P))
w.restore()
assert node(P).data() == old and not w.game.changed and str(w.save_button.cget('state')) == 'disabled'
os.remove(other)
print('extract', app.extract_all(w, [node('DATA/STREAM.AFS/d01_10.adx'), node('DATA/PLVOICE.AFS').children()[0]], os.path.join(out, 'x'), True, True, True, True))
from une import codecs  # noqa: E402
b = node('DATA/STREAM.AFS/d01_10.adx').data()
b = b[:60000]
one = codecs.adx_decode(b)[1]
codecs._dll, dll = None, codecs._dll
two = codecs.adx_decode(b)[1]
codecs._dll = dll
assert one.shape == two.shape and (one == two).all() and abs(one).max() > 1000
print('ADX: both versions are equal, loudest sample', abs(one).max())
w.open_path(args[2])
pump(30, lambda: w.archive.game.title != ui.first_title and w.index is not None)
print('second game', w.title(), len(w.index))
e = node('PSP_GAME/SYSDIR/EBOOT.BIN')
if e is not None and w.game:
    print('EBOOT menu', menu(e))
    target = os.path.join(out, 'boot.elf')
    w.ask_save = lambda *a: target
    w.decrypt()
    print('decrypted', open(target, 'rb').read(4), os.path.getsize(target))
    os.remove(target)
print('ERRORS', len(errors))
w.quit_window()
