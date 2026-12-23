"""Start of the tests of the window: outside of the screen, without sound, dialogs or settings."""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from impact import app as base  # noqa: E402
from une import app as ui, tree  # noqa: E402
from une.game import Game  # noqa: E402

base.winsound.PlaySound = lambda *a: None
base.App._remember = lambda self, **kw: None
base.CACHE = os.environ.get('UNE_CACHE', base.CACHE)
sys.stdout.reconfigure(encoding='utf-8')
errors = []
print_exc = traceback.print_exc
traceback.print_exc = lambda *a, **k: (print_exc(), errors.append(1))
ui.App.report_callback_exception = lambda self, *a: (traceback.print_exception(*a), errors.append(a))
for name in ('showerror', 'showinfo', 'showwarning'):
    setattr(ui.messagebox, name, lambda *a, _n=name, **k: (print('   [%s]' % _n, a[:2]), _n == 'showerror' and errors.append(a)))
ui.messagebox.askyesno = lambda *a, **k: True
w = ui.App(sys.argv[1])
w.geometry('1320x800+6000+100')
out = sys.argv[2]
os.makedirs(out, exist_ok=True)


def pump(seconds, until=lambda: False):
    end = time.time() + seconds
    while time.time() < end and not until():
        w.update()
        time.sleep(0.003)


def node(path):
    n = w.archive.root
    for part in path.split('/'):
        n = next((c for c in n.children() if part.lower() in (c.name.lower(), c.label.lower())), None)
        if n is None:
            return None
    return n


t = time.time()
pump(60, lambda: w.index is not None)
print('%s: %d files, %.1f s' % (w.title(), len(w.index), time.time() - t))

first_title = w.archive.game.title
