"""Shape of the picture of the camera and the dummy, in the real window. ui_ratio.py game.iso out_folder 4:3|16:9 scene ..."""
import os
import sys

args = sys.argv
sys.argv = args[:3]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ui = __import__('ui_smoke_base')
w, pump, node, app, out = ui.w, ui.pump, ui.node, ui.ui, ui.out
import numpy as np  # noqa: E402

real, w._remember = w._remember, lambda **k: w.config_data.update(k)  # the settings of the user stay as they are
w.config_data.pop('camera_shape', None)
v = w.viewer(app.CcsViewer)
for path in args[4:]:
    w.reveal(node(path))
    pump(.3)
    print(path, 'opponent', v.opponent.get(), '| list', v.opponent.cget('values')[:3], '| shape', v.shape.get())
    assert v.opponent.get() == 'Dummy' and v.model.dummy
    if v.baked is None or not v.baked.cameras:
        assert not v.shape.winfo_ismapped()
        continue
    assert v.shape.get() == 'Auto (%s)' % args[3]
    assert v.shape.winfo_x() + v.shape.winfo_width() <= v.shape.master.winfo_width()
    v.frame = v.baked.frames // 3
    v.sync()
    for k, name in enumerate(v.shape.cget('values')):
        v.shape.current(k)
        v.pick_shape()
        pump(.05)
        size = v.scene.frame(960, 540)
        image = np.array(v.scene.snapshot(960, 540))
        lit = np.flatnonzero(image.any((0, 2)))
        print('  ', name, size, 'columns with picture', lit[0] if len(lit) else None, lit[-1] if len(lit) else None, w.config_data['camera_shape'])
        want = {'4:3': 720, '16:9': 960, 'Fill window': 960}.get(name, 720 if args[3] == '4:3' else 960)
        assert size == (want, 540) and (not len(lit) or lit[0] >= (960 - want) // 2 and lit[-1] < (960 + want) // 2)
        v.scene.snapshot(960, 540).save(os.path.join(out, 'ratio%d.png' % k))
    v.shape.current(0)
    v.pick_shape()
    v.opponent.set('No opponent')
    v.pick_opponent()
    pump(.1)
    assert v.opponent.get() == 'No opponent' and not v.model.dummy
print('ERRORS', len(ui.errors), ui.errors[:2])
