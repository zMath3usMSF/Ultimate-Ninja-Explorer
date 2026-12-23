"""Main window."""
import csv
import io
import json
import os
import queue
import re
import tempfile
import threading
import time
import tkinter as tk
import traceback
import winsound
from tkinter import filedialog, font, messagebox, ttk

import numpy as np
from PIL import Image, ImageDraw, ImageTk

from . import archive, export, glview, media, model

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(HERE, 'config.json')
CACHE = os.path.join(HERE, 'cache')

BG, PANEL, FIELD, TEXT, DIM, ACCENT = '#1b1d23', '#23262e', '#15171c', '#e4e6eb', '#8d93a1', '#f08a24'
ICONS = {'folder': '▸', 'container': '▤', 'model': '◆', 'textures': '▦', 'texture': '▫', 'motion': '↻',
         'audio': '♪', 'bank': '♫', 'text': 'T', 'action': '§', 'scene': '►', 'ui': '▭', 'collision': '◇', 'data': '·', 'movie': '▶'}


def human(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or u == 'GB':
            return ('%d %s' if u == 'B' else '%.1f %s') % (n, u)
        n /= 1024


def safe(name):
    return re.sub(r'[<>:"/\\|?*]', '_', name)


def checker(w, h, a=(44, 47, 56), b=(58, 62, 72), size=8):
    y, x = np.mgrid[0:h, 0:w]
    return Image.fromarray(np.where(((x // size + y // size) & 1)[..., None], a, b).astype(np.uint8), 'RGB')


def on_checker(img):
    bg = checker(*img.size)
    bg.paste(img, (0, 0), img)
    return bg


def style(root):
    root.configure(bg=BG)
    s = ttk.Style(root)
    s.theme_use('clam')
    s.configure('.', background=BG, foreground=TEXT, fieldbackground=FIELD, bordercolor=PANEL,
                lightcolor=PANEL, darkcolor=PANEL, troughcolor=FIELD, font=('Segoe UI', 9),
                insertcolor=TEXT, selectbackground=ACCENT, selectforeground='#101010')
    s.configure('Treeview', background=FIELD, fieldbackground=FIELD, foreground=TEXT, borderwidth=0,
                rowheight=21)
    s.map('Treeview', background=[('selected', '#3a4152')], foreground=[('selected', '#ffffff')])
    s.configure('Treeview.Heading', background=PANEL, foreground=DIM, relief='flat')
    s.map('Treeview.Heading', background=[('active', PANEL)])
    s.configure('TButton', background=PANEL, padding=(9, 3), relief='flat')
    s.map('TButton', background=[('active', '#343946'), ('disabled', BG)], foreground=[('disabled', DIM)])
    s.configure('Accent.TButton', background=ACCENT, foreground='#141414')
    s.map('Accent.TButton', background=[('active', '#ffa347'), ('disabled', PANEL)])
    s.map('TCheckbutton', background=[('active', BG)], indicatorcolor=[('selected', ACCENT)])
    s.configure('TCheckbutton', indicatorcolor=FIELD)
    s.map('TCombobox', fieldbackground=[('readonly', FIELD)], foreground=[('readonly', TEXT)],
          selectbackground=[('readonly', FIELD)], selectforeground=[('readonly', TEXT)])
    s.configure('Dim.TLabel', foreground=DIM)
    japanese = next((f for f in ('Yu Gothic UI', 'Meiryo UI', 'MS UI Gothic') if f in font.families(root)), 'Segoe UI')
    s.configure('Text.Treeview', font=(japanese, 10), rowheight=24)
    root.text_font = japanese
    s.configure('Title.TLabel', font=('Segoe UI Semibold', 12))
    for o in ('Vertical', 'Horizontal'):
        s.configure(o + '.TScrollbar', background=PANEL, arrowcolor=DIM, gripcount=0)
        s.map(o + '.TScrollbar', background=[('active', '#3a4152'), ('disabled', BG)])
    root.option_add('*TCombobox*Listbox.background', FIELD)
    root.option_add('*TCombobox*Listbox.foreground', TEXT)


def scrolled(parent, widget_class, **kw):
    f = ttk.Frame(parent)
    w = widget_class(f, **kw)
    sb = ttk.Scrollbar(f, command=w.yview)
    w.configure(yscrollcommand=sb.set)
    sb.pack(side='right', fill='y')
    w.pack(side='left', fill='both', expand=True)
    return f, w


def load_picture(node):
    """(image, description) of a 'texture' node."""
    b = node.data()
    if b[:4] == b'\x89PNG':
        im = Image.open(io.BytesIO(b)).convert('RGBA')
        return im, 'PNG %d x %d' % im.size
    t = media.read_textures(b)[int(node.name)]
    return t.image(), t.info()


def load_images(node, count):
    """Pictures for a model: its own container first, then the ones next to it."""
    images = {}
    for s in archive.texture_sets(node):
        for i, t in enumerate(media.read_textures(s.data())):
            if i not in images:
                try:
                    images[i] = t.image()
                except Exception:
                    traceback.print_exc()
        if len(images) >= count:
            break
    return images


def text_of(node):
    if node.category == 'bitmap_text':
        node = node.part(2)
    b = node.data()
    if node.format == 'text':
        return media.read_text(b)
    for enc in ('utf-8-sig', 'cp932'):
        try:
            return b.rstrip(b'\0').decode(enc).splitlines()
        except UnicodeDecodeError:
            pass
    return b.decode('latin1').splitlines()


# ---------------------------------------------------------------- viewers

class Viewer(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.node = None

    def show(self, node):
        self.node = node

    def leave(self):
        pass


class TextureViewer(Viewer):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = self.bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        self.alpha = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text='Transparency', variable=self.alpha, command=self.redraw).pack(side='left')
        ttk.Button(bar, text='Fit', command=self.fit).pack(side='left', padx=6)
        ttk.Button(bar, text='100%', command=lambda: self.set_zoom(1)).pack(side='left')
        self.label = ttk.Label(bar, style='Dim.TLabel')
        self.label.pack(side='left', padx=10)
        ttk.Button(bar, text='Export PNG...', style='Accent.TButton', command=self.save).pack(side='right')
        self.canvas = tk.Canvas(self, bg=FIELD, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda e: self.redraw())
        self.canvas.bind('<MouseWheel>', lambda e: self.set_zoom(self.zoom * (1.25 if e.delta > 0 else .8)))
        self.canvas.bind('<ButtonPress-1>', lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind('<B1-Motion>', lambda e: self.canvas.scan_dragto(e.x, e.y, 1))
        self.image, self.zoom = None, 1

    def show(self, node):
        super().show(node)
        self.image, self.info = load_picture(node)
        self.app.set_info(self.info)
        self.update_idletasks()
        self.fit()

    def fit(self):
        if self.image:
            w, h = max(self.canvas.winfo_width() - 30, 50), max(self.canvas.winfo_height() - 30, 50)
            z = min(w / self.image.width, h / self.image.height, 8)
            self.set_zoom(max(1, int(z)) if z >= 1 else z)

    def set_zoom(self, z):
        self.zoom = max(0.1, min(z, 24))
        self.canvas.scan_mark(0, 0)
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.redraw()

    def redraw(self):
        self.canvas.delete('all')
        if not self.image:
            return
        w, h = max(1, int(self.image.width * self.zoom)), max(1, int(self.image.height * self.zoom))
        im = self.image.resize((w, h), Image.NEAREST if self.zoom >= 1 else Image.LANCZOS)
        im = on_checker(im) if self.alpha.get() else im.convert('RGB')
        self.photo = ImageTk.PhotoImage(im)
        self.canvas.create_image(self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2,
                                 image=self.photo)
        self.label.configure(text='%s   %d%%' % (self.info, round(self.zoom * 100)))

    def save(self):
        p = self.app.ask_save(self.node.stem + '.png', 'PNG image', '.png')
        if p:
            self.image.save(p)
            self.app.status('Saved ' + p)


class GalleryViewer(Viewer):
    """Thumbnails of the models and textures inside a folder or container."""
    LIMIT, CELL = 400, 132

    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        self.label = ttk.Label(bar, style='Dim.TLabel')
        self.label.pack(side='left')
        ttk.Button(bar, text='Extract...', style='Accent.TButton',
                   command=lambda: self.app.extract(self.node)).pack(side='right')
        f, self.canvas = scrolled(self, tk.Canvas, bg=FIELD, highlightthickness=0)
        f.pack(fill='both', expand=True)
        self.canvas.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-e.delta // 120 * 3, 'units'))
        self.canvas.bind('<Configure>', lambda e: self.layout())
        self.canvas.bind('<Double-Button-1>', self.open)
        self.hidden = tk.Frame(self, width=8, height=8)  # window for the off-screen 3D context
        self.thumbs, self.job, self.scene = [], 0, None

    def show(self, node):
        super().show(node)
        self.job += 1
        self.thumbs = []
        self.canvas.delete('all')
        self.canvas.yview_moveto(0)
        self.app.set_info('%d items' % len(node.children()))
        c = {}
        for n in node.children():
            c[n.kind] = c.get(n.kind, 0) + 1
        self.summary = ', '.join('%d %s' % (v, k) for k, v in sorted(c.items(), key=lambda x: -x[1]))
        self.label.configure(text=self.summary)
        self.it = self.find(node)
        self.after(1, self.step, self.job)

    def find(self, node):
        """In a folder of characters or stages: one picture for each entry."""
        single = node.is_folder and node.name in ('Characters', 'Stages')
        for n in archive.in_order(node.children()):
            if n.is_folder:  # each group has its own page
                continue
            if n.kind in ('texture', 'model'):
                yield n
            elif n.is_folder or n.kind in ('container', 'textures', 'ui', 'text', 'action', 'data') and n.may_have_children():
                it = self.find(n)
                if single:
                    n = next((x for x in it if x.kind == 'model'), None)
                    if n is not None:
                        yield n
                else:
                    yield from it

    def leave(self):
        self.job += 1

    def picture(self, n):
        if n.kind == 'texture':
            return load_picture(n)[0]
        if self.scene is None:
            self.hidden.place(x=-20, y=-20)
            self.update_idletasks()
            self.scene = glview.Scene(glview.Context(self.hidden.winfo_id()))
            self.scene.show_grid = False
            self.scene.background = (0.17, 0.185, 0.22)
        m = archive.load_model(n)
        self.scene.top_view = '/Stages/' in n.path
        self.scene.set_model(m, load_images(n, m.texture_count))
        a = n.part(2) if n.format == 'asset' else None
        if a is not None:
            s = model.AnimationSet(a.data())
            v = n.part(9)
            v = model.Visibility(v.data()) if v is not None and v.detect() == 'visanimation' else None
            if s.count and s.bones == len(m.parents):
                self.scene.items[0]['baked'] = model.Motion('', s, 0, v).bake(m)
                self.scene.fit()
        return self.scene.snapshot(224, 192)

    def step(self, job):
        if job != self.job:
            return
        end = time.perf_counter() + 0.03
        while time.perf_counter() < end:
            n = next(self.it, None)
            if n is None or len(self.thumbs) >= self.LIMIT:
                self.label.configure(text='%s   |   %s%s' % (
                    self.summary, '%d pictures' % len(self.thumbs) if self.thumbs else 'nothing to preview here',
                    ' (limit reached)' if n else ''))
                return
            try:
                im = self.picture(n)
            except LookupError:  # nothing to see in it
                continue
            except Exception:
                traceback.print_exc()
                continue
            im.thumbnail((112, 96), Image.LANCZOS)
            self.thumbs.append((n, ImageTk.PhotoImage(on_checker(im) if n.kind == 'texture' else im)))
            self.place(len(self.thumbs) - 1)
        self.after(1, self.step, job)

    def columns(self):
        return max(1, self.canvas.winfo_width() // self.CELL)

    def caption(self, n):
        if n.kind == 'texture':
            return n.stem
        for p in n.ancestors():
            if p.label and not p.is_folder:
                return p.label if n.parent is p and n.name == '00' or n.parent.parent is p and n.name == '00' \
                    else '%s %s' % (p.name, n.name)
        return n.stem

    def place(self, i):
        c, (n, ph) = self.columns(), self.thumbs[i]
        x, y = i % c * self.CELL + self.CELL // 2, i // c * self.CELL + 58
        self.canvas.create_image(x, y, image=ph)
        self.canvas.create_text(x, y + 58, text=self.caption(n)[:22], fill=DIM, font=('Segoe UI', 8))
        self.canvas.configure(scrollregion=(0, 0, 1, (i // c + 1) * self.CELL + 10))

    def layout(self):
        self.canvas.delete('all')
        for i in range(len(self.thumbs)):
            self.place(i)

    def open(self, e):
        c = self.columns()
        i = int(self.canvas.canvasy(e.y)) // self.CELL * c + e.x // self.CELL
        if e.x // self.CELL < c and i < len(self.thumbs):
            self.app.reveal(self.thumbs[i][0])


class ModelViewer(Viewer):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        side = ttk.Frame(self, width=250)
        side.pack(side='right', fill='y', padx=(8, 0))
        side.pack_propagate(False)
        ttk.Label(side, text='Animations', style='Title.TLabel').pack(anchor='w')
        self.filter = tk.StringVar()
        self.filter.trace_add('write', lambda *_: self.fill_motions())
        ttk.Entry(side, textvariable=self.filter).pack(fill='x', pady=4)
        f, self.motions = scrolled(side, ttk.Treeview, show='tree', selectmode='browse')
        f.pack(fill='both', expand=True)
        self.motions.bind('<<TreeviewSelect>>', self.pick_motion)
        ttk.Label(side, text='Meshes (click to show or hide)', style='Title.TLabel').pack(anchor='w', pady=(8, 2))
        f, self.meshes = scrolled(side, ttk.Treeview, show='tree', selectmode='none', height=8)
        f.pack(fill='x')
        self.meshes.bind('<Button-1>', self.toggle_mesh)
        self.meshes.tag_configure('off', foreground='#596070')

        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        self.flags = {}
        for key, text, on in (('show_texture', 'Textures', True), ('wireframe', 'Wireframe', False),
                              ('show_bones', 'Skeleton', False), ('show_grid', 'Grid', True),
                              ('shaded', 'Light', True), ('cull', 'Hide back faces', True)):
            v = self.flags[key] = tk.BooleanVar(value=on)
            ttk.Checkbutton(bar, text=text, variable=v, command=self.apply_flags).pack(side='left', padx=(0, 8))
        self.whole = tk.BooleanVar(value=False)
        self.whole_button = ttk.Checkbutton(bar, text='Whole stage', variable=self.whole, command=self.reload)
        self.swap = ttk.Combobox(bar, state='readonly', width=14)
        self.swap.bind('<<ComboboxSelected>>', lambda e: self.pick_swap())
        actions = ttk.Frame(self)
        actions.pack(side='bottom', fill='x', pady=(6, 0))
        ttk.Button(actions, text='Export GLB...', style='Accent.TButton', command=self.save).pack(side='right')
        ttk.Button(actions, text='Save image...', command=self.save_image).pack(side='right', padx=6)
        ttk.Button(actions, text='Reset view', command=self.reset).pack(side='right')
        ttk.Label(actions, text='Left drag: rotate   Right drag: move   Wheel: zoom',
                  style='Dim.TLabel').pack(side='left')

        play = ttk.Frame(self)
        play.pack(side='bottom', fill='x', pady=(6, 0))
        self.play_button = ttk.Button(play, text='Pause', width=7, command=self.toggle_play)
        self.play_button.pack(side='left')
        self.slider = ttk.Scale(play, from_=0, to=1, command=self.seek)
        self.slider.pack(side='left', fill='x', expand=True, padx=8)
        self.speed = ttk.Combobox(play, values=['0.25x', '0.5x', '1x', '2x'], width=5, state='readonly')
        self.speed.set('1x')
        self.speed.pack(side='right')
        self.frame_label = ttk.Label(play, width=12, style='Dim.TLabel')
        self.frame_label.pack(side='right')

        self.surface = tk.Frame(self, bg='', cursor='fleur')
        self.surface.pack(fill='both', expand=True)
        self.surface.bind('<Configure>', lambda e: self.redraw())
        self.surface.bind('<Expose>', lambda e: self.redraw())
        for b in (1, 2, 3):
            self.surface.bind('<ButtonPress-%d>' % b, self.press)
        self.surface.bind('<B1-Motion>', lambda e: self.drag(e, 'rotate'))
        self.surface.bind('<B2-Motion>', lambda e: self.drag(e, 'pan'))
        self.surface.bind('<B3-Motion>', lambda e: self.drag(e, 'pan'))
        self.surface.bind('<MouseWheel>', lambda e: (self.scene.camera.zoom(e.delta / 120), self.redraw()))
        self.surface.bind('<Double-Button-1>', lambda e: self.reset())
        self.scene = None
        self.playing, self.frame, self.active = True, 0.0, False
        self.sources, self.moves, self.mouse = [], [], (0, 0)

    # -- loading

    def show(self, node, motion=None):
        same = self.node is node and self.scene and self.scene.items
        super().show(node)
        if self.scene is None:
            self.update_idletasks()
            self.scene = glview.Scene(glview.Context(self.surface.winfo_id()))
        if not same:
            m = archive.load_model(node)
            tex = load_images(node, m.texture_count)
            self.model, self.images, self.baked = m, tex, None
            top = self.stage(node)
            self.scene.top_view = top is not None
            self.scene.set_model(m, tex)
            others = 0
            if top is None:
                self.whole_button.pack_forget()
            else:
                self.whole_button.pack(side='left', padx=(0, 8))
                if self.whole.get():
                    for n in top.walk():
                        if n.category == 'model3d' and n is not archive.owner_of(node):
                            try:
                                x = model.Model(n.part(0).data())
                                self.scene.add_model(x, load_images(n, x.texture_count))
                                others += 1
                            except Exception:
                                traceback.print_exc()
            self.swap.pack_forget()
            if m.swaps:
                self.swap.configure(values=['Texture swap'] + ['%d: %d to %d' % (i, *x) for i, x in enumerate(m.swaps)])
                self.swap.set('Texture swap')
                self.swap.pack(side='left')
            self.moves = archive.moves_for(node, m, self.app.archive)
            self.sources = self.moves + archive.motions_for(node, len(m.parents))
            self.meshes.delete(*self.meshes.get_children())
            for i, q in enumerate(m.meshes):
                x = m.materials[q.material]
                note = '' if x.blend == 'opaque' else '  ' + x.blend
                self.meshes.insert('', 'end', iid=str(i), tags=('off',) if q.group in m.variants else (), text=q.name + (
                    '  outline' if x.effect_group == 1 and x.texture < 0 else note))
            s = m.stats()
            self.info = ('%(vertices)d vertices, %(triangles)d triangles, %(bones)d bones, %(meshes)d meshes, '
                         '%(materials)d materials' % s + ', %d of %d textures' % (min(len(tex), m.texture_count), m.texture_count))
            if others:
                self.info += ', with %d more models' % others
            self.fill_motions()
        self.app.set_info(self.info)
        self.apply_flags()
        self.active = True
        items = [i for g in self.motions.get_children() for i in self.motions.get_children(g)]
        pick = None
        if motion is not None:
            pick = next((str(i) for i, x in enumerate(self.sources)
                         if i >= len(self.moves) and (x[0] is motion or x[0].parent is motion)), None)
        elif items:
            pick = items[0]
        pick = pick if pick and self.motions.exists(pick) else 'none'
        self.motions.selection_set(pick)
        self.motions.see(pick)
        self.tick(self.start_job())

    @staticmethod
    def stage(node):
        """Entry of the stage that a model is part of."""
        chain = [node, *node.ancestors()]
        i = next((i for i, n in enumerate(chain) if n.is_folder), 0)
        return chain[i - 1] if i and chain[i].name == 'Stages' else None

    def reload(self):
        node, self.node = self.node, None
        self.show(node)

    def pick_swap(self):
        i = self.swap.current()
        self.model.swap = i - 1 if i > 0 else None
        self.redraw()

    def start_job(self):
        self.job = getattr(self, 'job', 0) + 1
        return self.job

    def leave(self):
        self.active = False

    def fill_motions(self):
        self.motions.delete(*self.motions.get_children())
        self.motions.insert('', 'end', iid='none', text='(bind pose)')
        q = self.filter.get().lower()
        own = self.sources[0][0] if self.sources else None
        found = [i for i, (_, mo) in enumerate(self.sources) if q in mo.name.lower()]
        for iid, title, part in (('moves', 'Moves', [i for i in found if i < len(self.moves)]),
                                 ('clips', 'Animations', [i for i in found if i >= len(self.moves)])):
            if part:
                self.motions.insert('', 'end', iid=iid, text='%s (%d)' % (title, len(part)), open=True)
            for i in part:
                n, mo = self.sources[i]
                self.motions.insert(iid, 'end', iid=str(i), text='%s%s   %.1fs%s' % (
                    '' if n is own else n.parent.name + ' ', mo.name, mo.frames / 30,
                    '  +object' if i < len(self.moves) and mo.objects() else ''))

    def pick_motion(self, _=None):
        sel = self.motions.selection()
        if not sel or not self.scene or not self.scene.items:
            return
        if sel[0] in ('moves', 'clips'):
            return
        self.baked = None if sel[0] == 'none' else self.sources[int(sel[0])][1].bake(self.model)
        self.scene.items[0]['baked'] = self.baked
        self.scene.set_props(self.baked, lambda x: load_images(x.node, x.model.texture_count))
        self.frame = 0.0
        self.slider.configure(to=max((self.baked.frames if self.baked else 1) - 1, 1))
        self.scene.items[0]['frame'] = 0
        self.scene.follow()
        self.sync()

    # -- playback and input

    def tick(self, job):
        if not self.active or job != self.job:
            return
        if self.playing and self.baked and self.baked.frames > 1:
            self.frame = (self.frame + float(self.speed.get()[:-1])) % self.baked.frames
            self.scene.time += float(self.speed.get()[:-1])
            self.sync()
        elif self.playing and self.scrolls():
            self.scene.time += float(self.speed.get()[:-1])
            self.redraw()
        self.after(33, self.tick, job)

    def scrolls(self):
        return any(it['model'].uv_offset(i, 1) for it in self.scene.items for i in range(len(it['model'].materials)))

    def sync(self):
        self.scene.items[0]['frame'] = int(self.frame)
        self.busy = True
        self.slider.set(int(self.frame))
        self.busy = False
        self.frame_label.configure(text='%d / %d' % (self.frame + 1, self.baked.frames) if self.baked else '')
        self.redraw()

    def seek(self, v):
        if not getattr(self, 'busy', False) and self.baked:
            self.playing = False
            self.play_button.configure(text='Play')
            self.frame = float(v)
            self.sync()

    def toggle_play(self):
        self.playing = not self.playing
        self.play_button.configure(text='Pause' if self.playing else 'Play')

    def press(self, e):
        self.mouse = (e.x, e.y)

    def drag(self, e, action):
        dx, dy = e.x - self.mouse[0], e.y - self.mouse[1]
        self.mouse = (e.x, e.y)
        getattr(self.scene.camera, action)(dx, dy)
        self.redraw()

    def reset(self):
        self.scene.fit()
        self.redraw()

    def apply_flags(self):
        if self.scene:
            for k, v in self.flags.items():
                setattr(self.scene, k, v.get())
            self.redraw()

    def toggle_mesh(self, e):
        i = self.meshes.identify_row(e.y)
        if i:
            variant = self.model.meshes[int(i)].group in self.model.variants  # off until it is chosen
            changed = self.scene.forced if variant else self.scene.hidden
            changed ^= {int(i)}
            self.meshes.item(i, tags=('off',) if (int(i) in changed) != variant else ())
            self.redraw()

    def redraw(self):
        if self.scene and self.active and self.surface.winfo_ismapped():
            self.scene.render(self.surface.winfo_width(), self.surface.winfo_height())

    # -- export

    def save_image(self):
        p = self.app.ask_save(self.node.stem + '.png', 'PNG image', '.png')
        if p:
            size = self.scene.frame(self.surface.winfo_width() * 2, self.surface.winfo_height() * 2)
            self.scene.snapshot(*size).save(p)
            self.app.status('Saved ' + p)

    def save(self):
        w = tk.Toplevel(self, bg=BG, padx=18, pady=14)
        w.title('Export GLB')
        w.transient(self.app)
        w.grab_set()
        clips = len(self.sources) - len(self.moves)
        choice = tk.StringVar(value='current' if self.baked else 'none')
        ttk.Label(w, text='Animations to include').pack(anchor='w', pady=(0, 6))
        for v, t in (('none', 'None'), ('current', 'Selected move or animation'),
                     *([('moves', 'All %d moves, with their objects' % len(self.moves))] if self.moves else []),
                     ('all', 'All %d animations' % clips)):
            ttk.Radiobutton(w, text=t, value=v, variable=choice).pack(anchor='w')
        hidden = tk.BooleanVar(value=False)
        if self.model.group_count > 1:
            ttk.Checkbutton(w, text='Include the parts that are never shown', variable=hidden).pack(anchor='w', pady=(8, 0))

        def go():
            w.destroy()
            p = self.app.ask_save(self.node.stem + '.glb', 'glTF binary', '.glb')
            if not p:
                return
            sel = self.motions.selection()
            src = self.sources[len(self.moves):] if choice.get() == 'all' else \
                self.moves if choice.get() == 'moves' else \
                [self.sources[int(sel[0])]] if choice.get() == 'current' and sel and sel[0].isdigit() else []
            self.app.status('Exporting...')
            self.update_idletasks()
            export.export_glb(p, self.model, self.images, [(mo.name.strip(), mo.bake(self.model)) for _, mo in src],
                              self.node.stem, lambda x: load_images(x.node, x.model.texture_count), hidden.get())
            self.app.status('Saved %s (%s)' % (p, human(os.path.getsize(p))))
        ttk.Button(w, text='Export', style='Accent.TButton', command=go).pack(anchor='e', pady=(12, 0))


def decode_at3(b):
    from une import movies
    return movies.at3_samples(bytes(b))


class AudioViewer(Viewer):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Button(bar, text='Play', style='Accent.TButton', command=self.play).pack(side='left')
        ttk.Button(bar, text='Stop', command=self.leave).pack(side='left', padx=6)
        self.auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text='Play when selected', variable=self.auto).pack(side='left', padx=6)
        self.label = ttk.Label(bar, style='Dim.TLabel')
        self.label.pack(side='left', padx=8)
        ttk.Button(bar, text='Export WAV...', command=self.save).pack(side='right')
        self.canvas = tk.Canvas(self, bg=FIELD, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda e: self.wave())
        self.samples = None
        self.wav = os.path.join(tempfile.gettempdir(), 'une_preview_%d.wav' % os.getpid())

    def show(self, node):
        super().show(node)
        self.leave()
        self.samples = None
        self.wave()
        if node.format == 'at3':
            self.label.configure(text='Decoding ATRAC3+...')
            self.app.background(lambda: self.decode_at3(node.data()),
                                lambda r: self.ready(r) if self.node is node else None)
        else:
            self.ready((node.rate, media.decode_adpcm(node.data()).reshape(-1, 1)))

    @staticmethod
    def decode_at3(b):
        return decode_at3(b)

    def ready(self, r):
        self.rate, self.samples = r
        ch = self.samples.shape[1]
        text = '%.2f s, %d Hz, %s' % (len(self.samples) / self.rate, self.rate, 'stereo' if ch == 2 else 'mono')
        if self.node.silent:
            text += '. This recording is silent in the game itself: it was cut and only the name is left'
        self.label.configure(text=text)
        self.app.set_info(('ATRAC3+' if self.node.format == 'at3' else 'PS ADPCM') + ', ' + text)
        self.wave()
        if self.auto.get():
            self.play()

    def play(self):
        if self.samples is not None and len(self.samples):
            winsound.PlaySound(None, 0)
            media.write_wav(self.wav, self.rate, self.samples, self.samples.shape[1])
            winsound.PlaySound(self.wav, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def leave(self):
        winsound.PlaySound(None, 0)

    def wave(self):
        c = self.canvas
        c.delete('all')
        if self.samples is None or not len(self.samples):
            return
        w, h = c.winfo_width(), c.winfo_height()
        s = self.samples[:, 0].astype(int)
        e = np.linspace(0, len(s), w + 1).astype(int)
        for x in range(w):
            p = s[e[x]:max(e[x + 1], e[x] + 1)]
            if len(p):
                c.create_line(x, h / 2 - p.max() / 32768 * h * .45, x, h / 2 - p.min() / 32768 * h * .45 + 1,
                              fill=ACCENT)

    def save(self):
        if self.samples is None:
            return
        p = self.app.ask_save(self.node.stem + '.wav', 'WAV audio', '.wav')
        if p:
            media.write_wav(p, self.rate, self.samples, self.samples.shape[1])
            self.app.status('Saved ' + p)


class TableViewer(Viewer):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Find').pack(side='left')
        self.query = tk.StringVar()
        self.query.trace_add('write', lambda *_: self.fill())
        ttk.Entry(bar, textvariable=self.query, width=34).pack(side='left', padx=6)
        self.label = ttk.Label(bar, style='Dim.TLabel')
        self.label.pack(side='left')
        ttk.Button(bar, text='Export CSV...', style='Accent.TButton', command=self.save).pack(side='right')
        f, self.table = scrolled(self, ttk.Treeview, columns=('id', 'text'), show='headings', style='Text.Treeview')
        self.table.heading('id', text='#')
        self.table.heading('text', text='Text', anchor='w')
        self.table.column('id', width=60, stretch=False, anchor='e')
        self.table.column('text', width=700)
        self.full = tk.Text(self, height=5, bg=PANEL, fg=TEXT, relief='flat', wrap='word', padx=8, pady=6,
                            font=(app.text_font, 12))
        self.full.pack(side='bottom', fill='x', pady=(6, 0))
        f.pack(fill='both', expand=True)
        self.table.bind('<<TreeviewSelect>>', self.pick)
        self.rows = []

    def show(self, node):
        super().show(node)
        self.rows = text_of(node)
        self.app.set_info('%d strings' % len(self.rows))
        self.fill()

    def fill(self):
        self.table.delete(*self.table.get_children())
        q = self.query.get().lower()
        n = 0
        for i, s in enumerate(self.rows):
            if q in s.lower():
                self.table.insert('', 'end', iid=str(i), values=(i, s.replace('\n', ' ⏎ ')))
                n += 1
        self.label.configure(text='%d of %d' % (n, len(self.rows)))

    def pick(self, _):
        sel = self.table.selection()
        self.full.delete('1.0', 'end')
        if sel:
            self.full.insert('1.0', self.rows[int(sel[0])])

    def save(self):
        p = self.app.ask_save(self.node.stem + '.csv', 'CSV', '.csv')
        if p:
            with open(p, 'w', newline='', encoding='utf-8-sig') as f:
                csv.writer(f).writerows([('id', 'text')] + list(enumerate(self.rows)))
            self.app.status('Saved ' + p)


class DataViewer(Viewer):
    """Hex dump, printable strings and the decoded structure."""
    HEX_LIMIT = 64 << 10

    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        self.mode = tk.StringVar(value='hex')
        for v, t in (('hex', 'Hex'), ('strings', 'Strings'), ('tree', 'Structure')):
            ttk.Radiobutton(bar, text=t, value=v, variable=self.mode, command=self.fill).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='Export raw...', style='Accent.TButton',
                   command=lambda: self.app.extract(self.node)).pack(side='right')
        f, self.text = scrolled(self, tk.Text, bg=FIELD, fg=TEXT, relief='flat', font=('Consolas', 10),
                                wrap='none', padx=8, pady=6)
        f.pack(fill='both', expand=True)

    def show(self, node):
        super().show(node)
        if node.kind == 'action':
            self.mode.set('tree')
        elif self.mode.get() == 'tree' and not node.may_have_children():
            self.mode.set('hex')
        label = {'action': 'Action config: animations, hits, sounds and effects of each move',
                 'scene': 'CCS file (CyberConnect2 engine), exported as it is',
                 'collision': 'Collision mesh'}.get(node.kind) or archive.formats.FORMATS.get(node.format, ('', 'Binary data'))[1]
        self.app.set_info('%s, %s' % (label, human(node.size)))
        self.fill()

    def show_tree(self, node):
        super().show(node)
        self.mode.set('tree')
        self.fill()

    def fill(self):
        b, mode = self.node.data(), self.mode.get()
        if mode == 'hex':
            lines = []
            for i in range(0, min(len(b), self.HEX_LIMIT), 16):
                r = b[i:i + 16]
                lines.append('%08X  %-48s %s' % (i, r.hex(' '), ''.join(chr(c) if 32 <= c < 127 else '.' for c in r)))
            if len(b) > self.HEX_LIMIT:
                lines.append('... %s more' % human(len(b) - self.HEX_LIMIT))
        elif mode == 'strings':
            lines = ['%08X  %s' % x for x in media.find_strings(b)] or ['(no strings)']
        elif self.node.kind == 'action':
            n = self.node.part(3) if self.node.detect() == 'asset' else self.node
            lines = model.dump_actions(model.read_actions(n.data()))
        elif self.node.may_have_children():
            lines = ['%08X  %10d  %-9s  %s' % (c.offset - self.node.offset, c.size, c.kind, c.name)
                     for c in self.node.children()]
        else:
            lines = ['(this file has no known structure)']
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', '\n'.join(lines))


# ---------------------------------------------------------------- window

class App(tk.Tk):
    def __init__(self, path=None):
        super().__init__()
        self.title('Ultimate Ninja Explorer')
        self.geometry('1320x800')
        self.minsize(900, 560)
        style(self)
        self.archive, self.nodes, self.index = None, {}, None
        self.results = queue.Queue()
        self.config_data = {}
        try:
            with open(CONFIG, encoding='utf-8') as f:
                self.config_data = json.load(f)
        except (OSError, ValueError):
            pass
        self._build()
        self.after(50, self._poll)
        self.bind_all('<Control-o>', lambda e: self.choose_file())
        self.bind_all('<Control-f>', lambda e: self.search_box.focus_set())
        path = path or self.config_data.get('path')
        self.after(10, lambda: self.open_path(path) if path and os.path.exists(path) else self.welcome())

    def welcome(self):
        self.status('Open the ISO of the game, or a folder with 0000.BIN')

    def _build(self):
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill='x')
        ttk.Button(top, text='Open ISO or BIN...', style='Accent.TButton', command=self.choose_file).pack(side='left')
        ttk.Button(top, text='Open folder...', command=self.choose_folder).pack(side='left', padx=6)
        ttk.Label(top, text='Search').pack(side='left', padx=(16, 4))
        self.search = tk.StringVar()
        self.search_box = ttk.Entry(top, textvariable=self.search, width=34)
        self.search_box.pack(side='left')
        self.type_filter = ttk.Combobox(top, state='readonly', width=15,
                                        values=['All types'] + list(archive.KINDS.values()))
        self.type_filter.set('All types')
        self.type_filter.pack(side='left', padx=6)
        self.type_filter.bind('<<ComboboxSelected>>', lambda e: self.run_search())
        ttk.Button(top, text='Clear', command=self.clear_search).pack(side='left')
        self.search.trace_add('write', lambda *_: self._debounce())
        ttk.Button(top, text='Extract selected...', command=self.extract_selected).pack(side='right')

        self.status_var = tk.StringVar()
        ttk.Label(self, textvariable=self.status_var, style='Dim.TLabel', padding=(12, 4)).pack(side='bottom', fill='x')

        pane = ttk.PanedWindow(self, orient='horizontal')
        pane.pack(fill='both', expand=True, padx=10)
        left = ttk.Frame(pane)
        f, self.tree = scrolled(left, ttk.Treeview, columns=('size',), selectmode='extended')
        f.pack(fill='both', expand=True)
        self.tree.heading('#0', text='Name', anchor='w')
        self.tree.heading('size', text='Size', anchor='e')
        self.tree.column('#0', width=310)
        self.tree.column('size', width=70, stretch=False, anchor='e')
        self.tree.tag_configure('folder', foreground='#ffd9a8')
        self.tree.tag_configure('empty', foreground='#596070')
        self.tree.bind('<<TreeviewOpen>>', self._open_node)
        self.tree.bind('<<TreeviewSelect>>', self._select)
        self.menu = tk.Menu(self, tearoff=0, bg=PANEL, fg=TEXT, activebackground=ACCENT)
        self.menu.add_command(label='Extract...', command=self.extract_selected)
        self.menu.add_command(label='Show raw data', command=self._raw)
        self.menu.add_command(label='Show in tree', command=self._reveal_selected)
        self.menu.add_command(label='Copy path', command=self._copy)
        self.tree.bind('<Button-3>', self._popup)
        pane.add(left, weight=1)

        right = ttk.Frame(pane, padding=(10, 0, 0, 0))
        pane.add(right, weight=4)
        self.title_label = ttk.Label(right, style='Title.TLabel')
        self.title_label.pack(anchor='w')
        self.info_label = ttk.Label(right, style='Dim.TLabel')
        self.info_label.pack(anchor='w', pady=(0, 8))
        right.bind('<Configure>', lambda e: self.info_label.configure(wraplength=max(200, e.width - 20)))
        self.host = ttk.Frame(right)
        self.host.pack(fill='both', expand=True)
        self.viewers, self.current = {}, None
        self.after(150, lambda: pane.sashpos(0, 390))

    # -- helpers

    def status(self, text):
        self.status_var.set(text)

    def set_info(self, text):
        self.info_label.configure(text=text)

    def background(self, work, done):
        def run():
            try:
                self.results.put((done, work()))
            except Exception as e:
                self.results.put((lambda err: self.status('Error: %s' % err), e))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        try:
            while True:
                fn, value = self.results.get_nowait()
                fn(value)
        except queue.Empty:
            pass
        self.after(50, self._poll)

    def report_callback_exception(self, exc, val, tb):
        traceback.print_exception(exc, val, tb)
        self.status('Error: %s' % val)

    def ask_save(self, name, label, ext):
        p = filedialog.asksaveasfilename(parent=self, initialfile=safe(name), defaultextension=ext,
                                         initialdir=self.config_data.get('out'), filetypes=[(label, '*' + ext)])
        if p:
            self._remember(out=os.path.dirname(p))
        return p

    def _remember(self, **kw):
        self.config_data.update(kw)
        try:
            with open(CONFIG, 'w', encoding='utf-8') as f:
                json.dump(self.config_data, f, indent=1)
        except OSError:
            pass

    # -- archive

    def choose_file(self):
        p = filedialog.askopenfilename(parent=self, title='Ultimate Ninja Impact or Akatsuki Rising', filetypes=[
            ('Game image or archive', '*.iso *.bin'), ('All files', '*.*')],
            initialdir=os.path.dirname(self.config_data.get('path') or ''))
        if p:
            self.open_path(p)

    def choose_folder(self):
        p = filedialog.askdirectory(parent=self, title='Folder with 0000.BIN',
                                    initialdir=self.config_data.get('path'))
        if p:
            self.open_path(p)

    def open_path(self, path):
        self.status('Opening %s...' % path)

        def work():
            try:
                return archive.Archive(path, CACHE, lambda s: self.results.put((self.status, s)))
            except (OSError, ValueError, archive.FormatError) as e:
                return e
        self.background(work, lambda r: self._opened(path, r))

    def _opened(self, path, r):
        if isinstance(r, Exception):
            self.status('')
            messagebox.showerror('Cannot open', '%s\n\n%s' % (path, r))
            return
        if self.current:
            self.current.leave()
        self.archive, self.index = r, None
        self._remember(path=path)
        self.title('Ultimate Ninja Explorer' + ('  -  ' + r.game.title if r.game.title else ''))
        self.show_tree()
        self._indexer = r.root.walk(), []
        self.status('Reading the file list...')
        self.after(1, self._index_step, r)

    def _index_step(self, arc):
        """Flat list of every nested file for the search, built without blocking the window."""
        if arc is not self.archive:
            return
        it, out = self._indexer
        end = time.perf_counter() + 0.02
        while time.perf_counter() < end:
            n = next(it, None)
            if n is None:
                self.index = out
                self.status('%d files' % len(out))
                if self.search.get() or self.type_filter.get() != 'All types':
                    self.run_search()
                return
            if not n.is_folder:
                label = next((p.label for p in (n, *n.ancestors()) if p.label and not p.is_folder), '')
                out.append((n, (n.path + ' ' + label).lower()))
        self.after(1, self._index_step, arc)

    # -- tree

    def show_tree(self):
        self.tree.delete(*self.tree.get_children())
        self.nodes = {}
        for c in archive.in_order(self.archive.root.children()):
            self._insert('', c)

    def _insert(self, parent, node, text=None):
        if text is None:
            text = node.title
            if node.is_folder and node.label:
                text = '%s   (%s)' % (node.name, node.label)
        tags = ('folder',) if node.is_folder else ('empty',) if not node.size else ()
        iid = self.tree.insert(parent, 'end', text='%s  %s' % (ICONS.get(node.kind, '·'), text), tags=tags,
                               values=('' if node.is_folder else human(node.size),))
        self.nodes[iid] = node
        if node.may_have_children():
            self.tree.insert(iid, 'end', text='')
        return iid

    def _open_node(self, _=None):
        self._populate(self.tree.focus())

    def _populate(self, iid):
        kids = self.tree.get_children(iid)
        if len(kids) == 1 and kids[0] not in self.nodes:
            self.tree.delete(kids[0])
            for c in archive.in_order(self.nodes[iid].children()):
                self._insert(iid, c)

    def reveal(self, node):
        """Select a node in the full tree."""
        if self.search.get() or self.type_filter.get() != 'All types':
            self.clear_search()
        chain, n = [], node
        while n.parent is not None:
            chain.insert(0, n)
            n = n.parent
        iid = ''
        for n in chain:
            if iid:
                self._populate(iid)
                self.tree.item(iid, open=True)
            iid = next((i for i in self.tree.get_children(iid) if self.nodes.get(i) is n), None)
            if iid is None:
                return
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.tree.see(iid)

    def selected(self):
        return [self.nodes[i] for i in self.tree.selection() if i in self.nodes]

    # -- search

    def _debounce(self):
        if getattr(self, '_timer', None):
            self.after_cancel(self._timer)
        self._timer = self.after(250, self.run_search)

    def clear_search(self):
        self.type_filter.set('All types')
        self.search.set('')
        if getattr(self, '_timer', None):
            self.after_cancel(self._timer)
            self._timer = None
        self.show_tree()

    def run_search(self):
        if not self.archive:
            return
        words = self.search.get().lower().split()
        label = self.type_filter.get()
        kind = next((k for k, v in archive.KINDS.items() if v == label), None)
        if not words and not kind:
            self.show_tree()
            return
        if self.index is None:
            self.status('The search index is still being built...')
            return
        self.tree.delete(*self.tree.get_children())
        self.nodes = {}
        n = 0
        for node, text in self.index:
            if (kind and node.kind != kind) or not all(w in text for w in words):
                continue
            n += 1
            if n <= 1500:
                who = next((p.label for p in (node, *node.ancestors()) if p.label and not p.is_folder), '')
                self._insert('', node, text=node.path + ('   ' + who if who else ''))
        self.status('%d results%s' % (n, ' (showing 1500)' if n > 1500 else ''))

    # -- selection

    def viewer(self, cls):
        v = self.viewers.get(cls)
        if v is None:
            v = self.viewers[cls] = cls(self.host, self)
        if self.current is not v:
            if self.current:
                self.current.leave()
                self.current.pack_forget()
            v.pack(fill='both', expand=True)
            self.current = v
        return v

    def _select(self, _=None):
        sel = self.selected()
        if len(sel) != 1:
            return
        node = sel[0]
        self.show_node(node)

    @staticmethod
    def heading(node):
        who = next((p.label for p in (node, *node.ancestors()) if p.label and not p.is_folder), '')
        return node.path + ('   ' + who if who else '')

    def show_node(self, node):
        self.title_label.configure(text=self.heading(node))
        self.set_info(human(node.size) if node.size else '')
        try:
            self._show(node)
        except Exception as e:
            traceback.print_exc()
            self.viewer(DataViewer).show(node)
            self.set_info('Could not decode: %s' % e)

    def _show(self, node):
        k = node.kind
        if k == 'model':
            self.viewer(ModelViewer).show(node)
        elif k == 'motion':
            target = archive.model_for(node)
            if target:
                self.viewer(ModelViewer).show(target, node)
            else:
                self.viewer(DataViewer).show(node)
                self.set_info('Animation without a matching model nearby')
        elif k == 'texture':
            self.viewer(TextureViewer).show(node)
        elif k == 'audio':
            self.viewer(AudioViewer).show(node)
        elif k == 'text':
            self.viewer(TableViewer).show(node)
        elif k in ('folder', 'container', 'textures', 'bank', 'ui'):
            self.viewer(GalleryViewer).show(node)
        else:
            self.viewer(DataViewer).show(node)

    # -- menu

    def _popup(self, e):
        i = self.tree.identify_row(e.y)
        if i and i not in self.tree.selection():
            self.tree.selection_set(i)
        self.menu.tk_popup(e.x_root, e.y_root)

    def _resolved(self):
        return self.selected()

    def _raw(self):
        for n in self._resolved()[:1]:
            if not n.is_folder:
                self.title_label.configure(text=self.heading(n))
                v = self.viewer(DataViewer)
                if n.may_have_children():
                    v.show_tree(n)
                else:
                    v.show(n)

    def _reveal_selected(self):
        for n in self._resolved()[:1]:
            self.reveal(n)

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append('\n'.join(n.path for n in self._resolved()))

    # -- extraction

    def extract_selected(self):
        sel = self._resolved()
        if sel:
            self.extract(*sel)

    def extract(self, *nodes):
        w = tk.Toplevel(self, bg=BG, padx=18, pady=14)
        w.title('Extract')
        w.transient(self)
        w.grab_set()
        ttk.Label(w, text='%d item(s) selected' % len(nodes)).pack(anchor='w', pady=(0, 6))
        convert, glb, wav, raw = (tk.BooleanVar(value=v) for v in (True, True, False, False))
        ttk.Checkbutton(w, text='Convert (textures to PNG, sound banks to WAV, texts to TXT)', variable=convert).pack(anchor='w')
        ttk.Checkbutton(w, text='Models to GLB, with every animation', variable=glb).pack(anchor='w')
        ttk.Checkbutton(w, text='Music and voices to WAV too (slow)', variable=wav).pack(anchor='w')
        ttk.Checkbutton(w, text='Also save the original files', variable=raw).pack(anchor='w')

        def go():
            opts = convert.get(), glb.get(), wav.get(), raw.get()
            w.destroy()
            out = filedialog.askdirectory(parent=self, title='Extract to', initialdir=self.config_data.get('out'))
            if out:
                self._remember(out=out)
                self.background(lambda: extract_all(nodes, out, *opts,
                                                    lambda s: self.results.put((self.status, s))),
                                lambda n: self.status('Extracted %d files (%d errors) to %s' % (*n, out)))
        ttk.Button(w, text='Choose folder...', style='Accent.TButton', command=go).pack(anchor='e', pady=(12, 0))


def extract_all(nodes, out, convert, glb, wav, raw, progress=lambda s: None):
    """Write nodes to disk. Returns (files, errors)."""
    done = errors = 0

    def save(target, data):
        nonlocal done
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if isinstance(data, Image.Image):
            data.save(target)
        elif isinstance(data, tuple):  # rate, samples
            media.write_wav(target, *data, 1 if data[1].ndim == 1 else data[1].shape[1])
        elif callable(data):
            data(target)
        else:
            with open(target, 'wb') as f:
                f.write(data)
        done += 1
        if done % 25 == 0:
            progress('Extracting... %d files' % done)

    def converted(n, base):
        """Write the readable version of a node; False when there is none."""
        if n.kind == 'texture':
            save(base + '.png', load_picture(n)[0])
        elif n.format == 'texture':
            for i, t in enumerate(media.read_textures(n.data())):
                save(os.path.join(base, '%02d.png' % i), t.image())
        elif n.kind == 'bank' and n.format == 'asset':
            for c in n.children():
                save(os.path.join(base, c.name + '.wav'), (c.rate, media.decode_adpcm(c.data())))
        elif n.format == 'adpcm':
            save(base + '.wav', (n.rate, media.decode_adpcm(n.data())))
        elif n.format == 'at3' and wav:
            save(base + '.wav', decode_at3(n.data()))
        elif n.format in ('text', 'txt'):
            rows = text_of(n)
            save(base + '.txt', '\n'.join(rows if n.format == 'txt' else (
                '[%d]\n%s\n' % x for x in enumerate(rows))).encode('utf-8'))
        elif n.format == 'action':
            save(base + '.txt', '\n'.join(model.dump_actions(model.read_actions(n.data()))).encode('utf-8'))
        else:
            return False
        return True

    def write(n, base, covered=False):
        nonlocal errors
        ok = False
        try:
            if glb and n.kind == 'model' and n.name != 'model':
                m = archive.load_model(n)
                images = load_images(n, m.texture_count)
                mos = [(mo.name.strip(), mo.bake(m)) for _, mo in archive.motions_for(n, len(m.parents))]
                save(base + '.glb', lambda p: export.export_glb(p, m, images, mos, n.stem, hidden=True))
                ok = True
            if convert and converted(n, base):
                if not raw or n.format == 'adpcm' or n.source is None:
                    return
                ok = True
        except Exception:
            traceback.print_exc()
            errors += 1
        if n.is_folder or n.may_have_children() and n.format != 'texture' and n.kind != 'bank':
            for c in n.children():
                write(c, os.path.join(base, safe(c.name + (' ' + c.label if c.label and c.kind != 'texture' else ''))),
                      ok and c.kind in ('model', 'motion') or ok and c.format == 'visanimation')
        elif n.source is not None and (raw or not (ok or covered)):
            save(base + ('' if '.' in n.name else '.' + n.ext), n.data())

    for n in nodes:
        write(n, os.path.join(out, safe(n.stem if not n.is_folder else n.name)))
    return done, errors


def main(argv):
    App(argv[1] if len(argv) > 1 else None).mainloop()
