"""Colors of the clothes and screen effects of an ultimate attack in the real window. ui_effects.py game.iso out_folder scene other_file"""
import os
import sys
import time

args = sys.argv
sys.argv = args[:3]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ui = __import__('ui_smoke_base')
w, pump, node, app, out = ui.w, ui.pump, ui.node, ui.ui, ui.out
import numpy as np  # noqa: E402

w._remember = lambda **k: w.config_data.update(k)  # the settings of the user stay as they are
v = w.viewer(app.CcsViewer)
scene, other = args[3:5]
w.reveal(node(scene))
pump(.5)
assert v.effects_button.winfo_ismapped(), 'no button in the scene'
v.effects_button.update()
assert v.effects_button.winfo_x() + v.effects_button.winfo_width() <= v.effects_button.master.winfo_width(), 'the button does not fit'
still = v.baked.frames // 3


def picture(name, size=(640, 480)):
    v.frame = still  # it plays between the pictures
    v.sync()
    image = v.scene.snapshot(*size)
    image.save(os.path.join(out, name + '.png'))
    return np.asarray(image).astype(int)


start = v.scene.effects
a = picture('first')
v.effects_button.invoke()
pump(.1)
assert v.scene.effects != start
b = picture('second')
assert np.abs(a - b).mean() > .3, 'the button changes nothing'
v.effects_button.invoke()
pump(.1)
assert np.abs(picture('third') - a).mean() < .1, 'it does not come back'
for size in ((1320, 800), (900, 600), (1500, 900), (1320, 800)):  # the pictures of the effects follow the window
    w.geometry('%dx%d+6000+100' % size)
    pump(.3)
print('looks', [len(x) for x in v.looks if len(x) > 1])
t, n = time.time(), 0
while time.time() < t + 3:
    v.frame = (v.frame + 1) % v.baked.frames
    v.sync()
    w.update()
    n += 1
print('frames in a second', round(n / (time.time() - t), 1))
w.reveal(node(other))
pump(.5)
assert not v.effects_button.winfo_ismapped(), 'button where there are no effects'
print('ERRORS', len(ui.errors), ui.errors[:2])
