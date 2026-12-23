"""Main window: the one of the Impact explorer, with the games that use CCS files."""
import ctypes
import os
import struct
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

from PIL import Image

from impact import app as base
from impact import archive, export, glview, media
from impact.archive import Node

from . import codecs, encoders, movies, player, scene, soundbanks, tree
from .game import Game

TITLE = 'Ultimate Ninja Explorer'


class NothingToShow(LookupError):
    pass


def library_of(app, node):
    """(Library, key) of a CCS node of any game."""
    a = app.archive
    if isinstance(a, tree.Tree):
        return a.library, node.file.path
    if not hasattr(a, 'ccs'):
        a.ccs = tree.impact_library(a)
    return a.ccs.library, a.ccs.keys[node.path]


def scene_of(node):
    """CCS node that a node is part of."""
    return next((n for n in (node, *node.ancestors()) if n.format == 'ccsf'), None)


def owner_of(node):
    """File of the game that has to be written to change a node: a texture is in a CCS file, a voice can be in an .AFS."""
    if isinstance(node, tree.FileNode):
        return node
    if isinstance(node, tree.Packed):
        return node.parent
    if isinstance(node, tree.BankSound):
        return node.owner
    return scene_of(node) if node is not None and node.kind == 'texture' else None


def sound(node):
    """(rate, samples (n, channels)) of a sound."""
    if node.format == 'adx':
        return codecs.adx_decode(node.data())
    if node.format == 'ahx':
        return codecs.ahx_decode(node.data())
    if isinstance(node, tree.BankSound):
        return node.sound()
    return node.rate, media.decode_adpcm(node.data()).reshape(-1, 1)


# ---------------------------------------------------------------- viewers

SOUNDS = {'at3': '*.wav *.at3', 'adx': '*.wav *.adx *.ahx', 'ahx': '*.wav *.ahx *.adx', 'vag': '*.wav *.vag', 'mid': '*.mid *.midi'}


RATIOS = {'PS2': 4 / 3, 'PSP': 16 / 9}  # screen of each console
SHAPES = {'4:3': 4 / 3, '16:9': 16 / 9, 'Fill window': None}  # to choose another one


class CcsViewer(base.ModelViewer):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.whole_button.pack_forget()
        bar = ttk.Frame(self)  # what only some files have, in its own line
        bar.pack(fill='x', pady=(0, 6), after=self.whole_button.master)
        self.flags['cull'].set(False)  # the console draws both sides: some skies are only seen from behind
        for key, text in (('cel', 'Cel shade'), ('outline', 'Outline'), ('effects', 'Screen effects')):  # the last one, of the ultimates
            v = self.flags[key] = tk.BooleanVar(value=app.config_data.get(key, True))
            button = ttk.Checkbutton(bar, text=text, variable=v, command=self.pick_style)
            button.pack(side='left', padx=(0, 8))
        button.pack_forget()
        self.effects_button = button
        self.camera_on = tk.BooleanVar(value=True)
        self.camera_button = ttk.Checkbutton(bar, text='Game camera', variable=self.camera_on, command=self.sync)
        self.shape = ttk.Combobox(bar, state='readonly', width=11)
        self.shape.bind('<<ComboboxSelected>>', lambda e: self.pick_shape())
        self.palette = ttk.Combobox(bar, state='readonly', width=10)
        self.opponent = ttk.Combobox(bar, state='readonly', width=16)
        self.opponent.bind('<<ComboboxSelected>>', lambda e: self.pick_opponent())
        self.fighters, self.chosen, self.console = {}, tree.DUMMY, 'PS2'
        self.palette.bind('<<ComboboxSelected>>', lambda e: self.pick_palette())

    def pick_shape(self):
        """The first one follows the console."""
        self.app._remember(camera_shape=self.shape.get() if self.shape.current() else 'auto')
        self.set_shape()

    def set_shape(self):
        chosen = self.app.config_data.get('camera_shape')
        native = RATIOS[self.console]
        self.shape.configure(values=['Auto (%s)' % next(k for k, v in SHAPES.items() if v == native), *SHAPES])
        self.shape.current(1 + list(SHAPES).index(chosen) if chosen in SHAPES else 0)
        self.scene.game_ratio, self.scene.frame_ratio = native, SHAPES[chosen] if chosen in SHAPES else native
        self.redraw()

    def pick_style(self):
        self.app._remember(**{k: self.flags[k].get() for k in ('cel', 'outline', 'effects')})
        self.apply_flags()

    def show(self, node, motion=None):
        same = self.node is node and self.scene and self.scene.items
        if not same and self.node is not None:
            self.chosen = tree.DUMMY
        base.Viewer.show(self, node)
        if self.scene is None:
            self.update_idletasks()
            self.scene = glview.Scene(glview.Context(self.surface.winfo_id()))
        if not same:
            library, key = library_of(self.app, node)
            m, others = library.model(key, self.chosen)
            self.opponent.pack_forget()
            if m.opponent_kind() and not self.is_character(m):
                self.fighters = library.fighters(m.opponent_kind())
                if library.dummy(m.opponent_kind()):
                    self.fighters = {'Dummy': tree.DUMMY, **self.fighters}
                self.opponent.configure(values=['No opponent', *self.fighters])
                self.opponent.set(next((k for k, v in self.fighters.items() if v == self.chosen), 'No opponent'))
                self.opponent.pack(side='left', padx=(0, 8))
            self.model, self.images, self.baked = m, m.images(), None
            self.scene.top_view = 'stage' in key.lower() or 'btlstg' in key.lower()
            self.scene.game_camera, self.console = None, library.console
            self.set_shape()
            self.scene.set_model(m, self.images)
            skeleton = library.skeleton(m)
            self.moves = []
            c = m.files[0]
            self.sources = [(node, tree.Motion(a, skeleton)) for a in c.animations]
            if skeleton is not None and skeleton is not c and m.fighter:
                common = Node('', Node(skeleton.name, None))
                self.sources += [(common, tree.Motion(a, skeleton)) for a in skeleton.animations]
            self.meshes.delete(*self.meshes.get_children())
            for i, q in enumerate(m.meshes):
                blend = m.materials[q.material].blend
                self.meshes.insert('', 'end', iid=str(i), tags=('off',) if q.group in m.variants else (),
                                   text=q.name + ('' if blend == 'opaque' else '  ' + blend))
            self.info = ('%(vertices)d vertices, %(triangles)d triangles, %(bones)d objects, %(meshes)d meshes, '
                         '%(materials)d materials' % m.stats())
            if others:
                self.info += '.  With ' + ', '.join(p.rsplit('/', 1)[-1] for p in others[:5]) + (
                    '...' if len(others) > 5 else '')
            if m.problems:
                self.info += '.  Not read: ' + m.problems[0]
            self.looks = m.looks()
            n = max(map(len, self.looks), default=0)
            self.palette.pack_forget()
            if n > 1:
                self.palette.configure(values=['Colors %d' % (i + 1) for i in range(n)])
                self.palette.current(0)
                self.palette.pack(side='left', padx=(0, 8))
            self.fill_motions()
        self.app.set_info(self.info)
        self.apply_flags()
        self.active = True
        pick = None
        if motion is not None:
            pick = next((i for i, (n, x) in enumerate(self.sources) if n is node and x.name == motion), None)
        elif self.sources and self.sources[0][0] is node:
            own = [i for i, (n, _) in enumerate(self.sources) if n is node]
            pick = own[0] if self.is_character(self.model) else \
                None if self.scene.top_view else \
                max(own, key=lambda i: (self.sources[i][1].frames * len(self.sources[i][1].animation.read().objects), -i))
        pick = str(pick) if pick is not None and self.motions.exists(str(pick)) else 'none'
        self.motions.selection_set(pick)
        self.motions.see(pick)
        self.tick(self.start_job())

    @staticmethod
    def is_character(m):
        """The file has the body, not only a scene where the character appears."""
        return scene.is_character(m.files[0])

    def pick_opponent(self):
        self.chosen = self.fighters.get(self.opponent.get())
        node, self.node = self.node, None
        sel = self.motions.selection()
        name = self.sources[int(sel[0])][1].name if sel and sel[0].isdigit() else None
        self.show(node, name)

    def pick_motion(self, _=None):
        try:
            super().pick_motion()
        finally:
            self.camera_button.pack_forget()
            self.shape.pack_forget()
            self.effects_button.pack_forget()
            if self.baked is not None and self.baked.cameras:
                self.camera_button.pack(side='left', padx=(0, 8))
                self.shape.pack(side='left', padx=(0, 8))
                if self.baked.filters:
                    self.effects_button.pack(side='left', padx=(0, 8))
            self.mark_meshes()

    def unused(self):
        """Numbers of the meshes that are not shown unless they are chosen: the ones out of the animation."""
        groups = self.model.variants if self.baked is None else self.baked.hidden
        return {i for i, q in enumerate(self.model.meshes) if q.group in groups}

    def mark_meshes(self):
        if not self.scene or not self.scene.items:
            return
        off = (self.unused() | self.scene.hidden) - self.scene.forced
        for i in range(len(self.model.meshes)):
            self.meshes.item(str(i), tags=('off',) if i in off else ())

    def toggle_mesh(self, e):
        i = self.meshes.identify_row(e.y)
        if i:
            i, hidden, forced = int(i), self.scene.hidden, self.scene.forced
            unused = i in self.unused()
            if i in forced or not unused and i not in hidden:
                forced.discard(i)
                if not unused:
                    hidden.add(i)
            else:
                hidden.discard(i)
                if unused:
                    forced.add(i)
            self.mark_meshes()
            self.redraw()

    def sync(self):
        cameras = self.baked.cameras if self.baked is not None else {}
        self.scene.game_camera = self.baked.camera(next(iter(cameras)), self.frame) if cameras and self.camera_on.get() else None
        super().sync()

    def drag(self, e, action):
        self.free()
        super().drag(e, action)

    def reset(self):
        self.free()
        super().reset()

    def free(self):
        if self.scene.game_camera is not None:
            self.camera_on.set(False)
            self.scene.game_camera = None

    def pick_palette(self):
        k = self.palette.current()
        for i, look in enumerate(self.looks):
            if len(look) > 1:
                self.model.set_palette(i, look[min(k, len(look) - 1)])
        hidden, forced = self.scene.hidden, self.scene.forced
        view = {a: v for a, v in vars(self.scene.camera).items()}
        self.images = self.model.images()
        self.scene.set_model(self.model, self.images)
        self.scene.hidden, self.scene.forced = hidden, forced
        self.scene.items[0]['baked'] = self.baked
        vars(self.scene.camera).update(view)
        self.sync()


class Gallery(base.GalleryViewer):
    def show(self, node):
        super().show(node)
        if node.format in ('snd', 'sndbank'):
            bank = node.format == 'sndbank'
            text, fits = (node.parent if bank else node).memory_text(node.number if bank else None)
            self.app.set_info('%d items.  %s%s' % (len(node.children()), '' if fits else 'DOES NOT FIT.  ', text))

    def find(self, node):
        for n in node.children():
            if n.kind == 'scene' or n.kind == 'texture':
                yield n
            elif n.format in (None, 'ccsf') and n.parent is not None and n.parent.format == 'ccsf':
                yield from self.find(n)
            elif not n.is_folder and not isinstance(self.app.archive, tree.Tree):
                yield from super().find(Node_of(n))

    def picture(self, n):
        if n.kind != 'scene':
            return super().picture(n)
        library, key = library_of(self.app, n)
        c = library.load(key)
        if not c.models:
            for i in c.textures:
                return c.image(i)
            raise NothingToShow
        if self.scene is None:
            self.hidden.place(x=-20, y=-20)
            self.update_idletasks()
            self.scene = glview.Scene(glview.Context(self.hidden.winfo_id()))
            self.scene.show_grid = False
            self.scene.background = (0.17, 0.185, 0.22)
        m = scene.CcsModel([c])
        if not m.meshes:
            raise NothingToShow
        self.scene.top_view = 'stage' in key.lower() or 'btlstg' in key.lower()
        self.scene.set_model(m, m.images())
        return self.scene.snapshot(224, 192)

    def caption(self, n):
        if n.kind == 'scene':
            return n.stem + ('  ' + n.label if n.label and n.label != n.name else '')
        return super().caption(n)


class Node_of:
    """One node as if it was alone in a folder."""
    is_folder, name = False, ''

    def __init__(self, node):
        self.node = node

    def children(self):
        return [self.node]


class Sound(base.AudioViewer):
    NAMES = {'vag': 'PS ADPCM', 'mid': 'MIDI with the instruments of its bank'}

    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = self.label.master
        self.import_button = ttk.Button(bar, command=self.load)
        self.import_button.pack(side='right', padx=6)
        self.midi_button = ttk.Button(bar, text='Export MIDI...', command=self.save_midi)

    def load(self):
        """Ask for a file of the computer and put it in the place of this sound."""
        node = self.node
        if node is not None and self.app.replace(node):
            self.app.show_again(node)

    def save_midi(self):
        p = self.app.ask_save(self.node.stem + '.mid', 'MIDI file', '.mid')
        if p:
            with open(p, 'wb') as f:
                f.write(self.node.data())
            self.app.status('Saved ' + p)

    def show(self, node):
        midi = node.format == 'mid'
        self.import_button.configure(text='Import MIDI...' if midi else 'Import WAV...',
                                     state='normal' if self.app.game and owner_of(node) and node.format in SOUNDS else 'disabled')
        self.midi_button.pack_forget()
        if midi:
            self.midi_button.pack(side='right')
        if node.format not in SOUNDS or node.format == 'at3':
            super().show(node)
            return
        base.Viewer.show(self, node)
        self.leave()
        self.samples = None
        if midi:
            self.wave()
            self.label.configure(text='Playing the music with its instruments...')
            self.app.background(lambda: sound(node), lambda r: self.ready(r) if self.node is node else None)
        else:
            self.ready(sound(node))

    def ready(self, r):
        super().ready(r)
        f = self.node.format
        if f in SOUNDS and f != 'at3':
            self.app.set_info(self.app.info_label.cget('text').replace('PS ADPCM', self.NAMES.get(f, f.upper())))


class Data(base.DataViewer):
    def show(self, node):
        super().show(node)
        if isinstance(node, tree.FileNode):
            what = {'ccsf': 'CCS file'}.get(node.format, node.ext.upper() + ' file')
            self.app.set_info('%s, %s' % (what, base.human(len(node.data()))))

    def fill(self):
        if self.mode.get() == 'tree' and self.node.format == 'ccsf':
            library, key = library_of(self.app, self.node)
            c = library.load(key)
            lines = ['%s, version %03X, %d names, %d source files' % (c.name, c.version, len(c.names), len(c.paths)), '']
            lines += ['%6d  %s' % (n, k) for k, n in c.summary()]
            lines += ['', '  offset      size  chunk                 name'] + [
                '%08X  %8d  %-20s  %s' % (at - 8, end - at + 8, scene_names.get(kind, '%04X' % kind),
                                          c.names[i] if 0 <= i < len(c.names) else '') for kind, i, at, end in c.chunks[:5000]]
            self.text.delete('1.0', 'end')
            self.text.insert('1.0', '\n'.join(lines))
            return
        super().fill()


from .ccs import CHUNKS as scene_names  # noqa: E402


# ---------------------------------------------------------------- window

class App(player.Work, base.App):
    def _build(self):
        super()._build()
        self.iconbitmap(default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'icon.ico'))
        top = self.search_box.master
        self.save_button = ttk.Button(top, text='Save ISO as...', command=self.save_as, state='disabled')
        self.save_button.pack(side='right', padx=6)
        self.kinds = self.type_filter
        self.tree.tag_configure('edited', foreground='#7ee081')
        self.menu.add_separator()
        self.first_edit = self.menu.index('end') + 1
        for text, command in (('Replace...', self.replace), ('Restore original', self.restore), ('Add file here...', self.add),
                              ('Remove from the game', self.remove), ('Decrypt executable...', self.decrypt)):
            self.menu.add_command(label=text, command=command)
        self.protocol('WM_DELETE_WINDOW', self.quit_window)
        self.busy_saving = False

    def welcome(self):
        self.status('Open the ISO of an Ultimate Ninja game of PS2 or PSP, or of Ultimate Ninja Impact')

    # -- opening

    def choose_file(self):
        p = filedialog.askopenfilename(parent=self, title='Ultimate Ninja, Ultimate Ninja Heroes or Impact', filetypes=[
            ('Game images and containers', '*.iso *.cvm *.dat *.cpk *.afs *.bin'), ('All files', '*.*')],
            initialdir=os.path.dirname(self.config_data.get('path') or ''))
        if p:
            self.open_path(p)

    def open_path(self, path):
        if not self.can_leave():
            return
        self.status('Opening %s...' % path)

        def work():
            try:
                return open_game(path, lambda s: self.results.put((self.status, s)))
            except Exception as e:
                traceback.print_exc()
                return e
        self.background(work, lambda r: self._opened(path, r))

    def _opened(self, path, r):
        old = self.archive
        if not isinstance(r, Exception) and self.current:
            self.current.leave()
            self.current.node = None  # the content of the old game is about to go away
        super()._opened(path, r)
        if isinstance(r, Exception):
            return
        if old is not None:
            for v in self.viewers.values():
                v.node = None
            try:
                old.close()
            except (BufferError, OSError, AttributeError):
                pass
        ours = isinstance(r, tree.Tree)
        self.type_filter.configure(values=['All types'] + list((tree.KINDS if ours else archive.KINDS).values()))
        self.type_filter.set('All types')
        self.title('%s  -  %s' % (TITLE, r.game.title or os.path.basename(path)))
        self.save_button.configure(state='disabled', text='Save ISO as...' if not ours or r.game.iso else 'Save as...')
        if ours and r.game.notes:
            self.status('; '.join(r.game.notes))

    @property
    def game(self):
        return self.archive.game if isinstance(self.archive, tree.Tree) else None

    def run_search(self):
        """The labels of the types are not the same in the two kinds of games."""
        kinds = archive.KINDS
        if self.game:
            archive.KINDS = tree.KINDS
        try:
            super().run_search()
        finally:
            archive.KINDS = kinds

    # -- viewers

    def _insert(self, parent, node, text=None):
        iid = super()._insert(parent, node, text)
        self.paint(iid, node)
        return iid

    def paint(self, iid, node):
        g = self.game
        if g is None:
            return
        tags = [t for t in self.tree.item(iid, 'tags') if t != 'edited']
        path = node.path
        if path in g.edits or node.is_folder and any(p.startswith(path + '/') for p in (*g.edits, *g.removed)):
            tags.append('edited')
        self.tree.item(iid, tags=tags)
        if not node.is_folder and isinstance(node, tree.FileNode):
            self.tree.set(iid, 'size', base.human(node.size))

    def _show(self, node):
        k = node.kind
        if k == 'scene':
            library, key = library_of(self, node)
            c = library.load(key)
            if c.models or c.animations:
                self.viewer(CcsViewer).show(node)
            else:
                self.viewer(Gallery).show(node)
        elif node.format == 'ccsa':
            self.viewer(CcsViewer).show(scene_of(node), node.name)
        elif k == 'audio':
            self.viewer(Sound).show(node)
        elif k == 'movie':
            self.viewer(player.Video).show(node)
        elif self.game and k in ('folder', 'container', 'bank') or node.format is None and scene_of(node) or \
                k in ('folder', 'container') and any(c.kind == 'scene' for c in node.children()):
            self.viewer(Gallery).show(node)
        elif self.game and k == 'data':
            self.viewer(Data).show(node)
        else:
            super()._show(node)

    def _raw(self):
        for n in self._resolved()[:1]:
            if n.format == 'ccsf':
                self.title_label.configure(text=self.heading(n))
                self.viewer(Data).show_tree(n)
                return
        super()._raw()

    # -- changes

    def _popup(self, e):
        i = self.tree.identify_row(e.y)
        if i and i not in self.tree.selection():
            self.tree.selection_set(i)
        n = (self.selected() or [None])[0]
        g, k = self.game, self.first_edit
        file = isinstance(n, tree.FileNode)
        state = (bool(g and owner_of(n) and self.can_replace(n)),
                 bool(g and file and n.file.path in g.edits),
                 bool(g and n is not None and n.is_folder and g.can_add(n.path)),
                 bool(g and file and n.file.home is not None and n.file.home.box.kind == 'CVM' and n.name.upper() != 'GZLIST.TXT'),
                 bool(g and file and n.file.head(4) == b'~PSP'))
        for j, on in enumerate(state):
            self.menu.entryconfigure(k + j, state='normal' if on else 'disabled')
        self.menu.tk_popup(e.x_root, e.y_root)

    def can_replace(self, node):
        if not isinstance(node, tree.FileNode):
            return True
        return node.name.upper() not in ('GZLIST.TXT', 'BINLIST.TXT')

    def replace(self, node=None):
        node = node or (self.selected() or [None])[0]
        if node.kind == 'movie':
            p = filedialog.askopenfilename(parent=self, title='New video of ' + node.name, initialdir=self.config_data.get('in'),
                                           filetypes=[('Video', player.VIDEOS), ('All files', '*.*')])
            if p:
                self._remember(**{'in': os.path.dirname(p)})
                self.import_movie(node, p)
            return False
        texture = node.kind == 'texture' and not isinstance(node, tree.FileNode)
        p = filedialog.askopenfilename(parent=self, title='New content of ' + node.name, initialdir=self.config_data.get('in'),
                                       filetypes=[('PNG image', '*.png')] if texture else
                                       [('Sound', SOUNDS[node.format])] if node.format in SOUNDS else
                                       [(node.ext.upper(), '*.' + node.ext), ('All files', '*.*')])
        if p:
            self._remember(**{'in': os.path.dirname(p)})
            return self.replace_with(node, p)
        return False

    def show_again(self, node):
        """After a change, the same sound: the nodes of its file are new."""
        owner = owner_of(node)
        names, n = [], node
        while n is not owner:
            names.append(n.name)
            n = n.parent
        for name in reversed(names):
            n = n.child(name)
        self.reveal(n)

    def replace_with(self, node, path):
        """Change a file, or a texture inside a CCS file, for the one of the computer."""
        with open(path, 'rb') as f:
            content = f.read()
        try:
            if isinstance(node, tree.FileNode):
                content = checked(node, content)
                owner = node
            elif isinstance(node, tree.Packed):
                owner = node.parent
                content = owner.pack().rebuild({node.key: checked(node, content)}).bytes()
            elif isinstance(node, tree.BankSound):
                owner = node.owner
                content = node.rebuilt(content)
            else:
                owner = scene_of(node)
                content = self.archive.library.load(owner.file.path).with_image(*node.texture, Image.open(path))
            self.game.replace(owner.file.path, content)
        except (ValueError, OSError, struct.error, IndexError) as e:
            damaged = isinstance(e, (struct.error, IndexError))
            messagebox.showerror('Cannot replace', 'this file is damaged or not complete' if damaged else str(e), parent=self)
            return False
        self.changed(owner)
        if isinstance(node, tree.BankSound):
            old, new = node.parent.bank, owner.children()[node.parent.number].bank
            text, fits = owner.memory_text(node.parent.number)
            text = '%s: the audio had %d KB and now has %d KB. %s' % (node.parent.name, old.size // 1024, new.size // 1024, text)
            self.status(text)
            if not fits:
                messagebox.showwarning('It does not fit in the sound memory', text + '.\n\nThe change was made, but the game will have '
                                       'wrong sounds. Use a shorter sound, or undo it with Restore on SNDDATA.BIN.', parent=self)
        return True

    def restore(self):
        for n in self.selected():
            if isinstance(n, tree.FileNode) and n.file.path in self.game.edits:
                new = n.file.path in self.game.added
                self.game.revert(n.file.path)
                if new:
                    self.archive.drop(n)
                    self.refresh()
                else:
                    self.changed(n)

    def add(self):
        folder = self.selected()[0]
        paths = filedialog.askopenfilenames(parent=self, title='Files to add to ' + folder.path, initialdir=self.config_data.get('in'))
        for p in paths:
            self.add_file(folder, p)

    def add_file(self, folder, path):
        with open(path, 'rb') as f:
            content = f.read()
        if path.lower().endswith('.ccs') and content[:2] == b'\x1f\x8b':
            content = codecs.unpack(content)
        try:
            new = self.game.add(folder.path + '/' + os.path.basename(path), content)
        except ValueError as e:
            messagebox.showerror('Cannot add', str(e), parent=self)
            return
        node = self.archive.insert(new)
        if self.index is not None:
            self.index.append((node, node.path.lower()))
        self.refresh()
        self.reveal(node)

    def remove(self):
        nodes = [n for n in self.selected() if isinstance(n, tree.FileNode)]
        if not nodes or not messagebox.askyesno('Remove', 'Remove %s from the new image?\nThe open one is not changed.' % (
                nodes[0].name if len(nodes) == 1 else '%d files' % len(nodes)), parent=self):
            return
        for n in nodes:
            try:
                self.game.remove(n.file.path)
            except ValueError as e:
                messagebox.showerror('Cannot remove', str(e), parent=self)
                break
            self.archive.drop(n)
            if self.index is not None:
                self.index = [x for x in self.index if x[0] is not n]
        self.refresh()

    def decrypt(self):
        n = self.selected()[0]
        try:
            b = tree.executable(n.file)
        except ValueError as e:
            messagebox.showerror('Cannot decrypt', str(e), parent=self)
            return
        p = self.ask_save(n.stem + '.elf', 'Executable', '.elf')
        if p:
            with open(p, 'wb') as f:
                f.write(b)
            self.status('Saved %s (%s)' % (p, base.human(len(b))))

    def changed(self, node):
        """A file has another content: read it again everywhere."""
        node.reset()
        opened = [i for i, n in self.nodes.items() if n is node]
        for i in opened:
            for c in self.tree.get_children(i):
                self._forget(c)
                self.tree.delete(c)
            if node.may_have_children():
                self.tree.insert(i, 'end', text='')
            self.tree.item(i, open=False)
        if opened:
            self.tree.selection_set(opened[0])
        for v in self.viewers.values():
            v.node = None
        if self.index is not None and node.format in ('afs', 'snd'):
            self.index = [x for x in self.index if node not in x[0].ancestors()] + [(n, (n.path + ' ' + n.label).lower()) for n in node.walk()]
        self.repaint()
        self.show_node(node)

    def _forget(self, iid):
        for c in self.tree.get_children(iid):
            self._forget(c)
        self.nodes.pop(iid, None)

    def refresh(self):
        self.show_tree()
        self.repaint()

    def repaint(self):
        for i, n in self.nodes.items():
            self.paint(i, n)
        g = self.game
        self.save_button.configure(state='normal' if g.changed and not self.busy_saving else 'disabled')
        n = len(g.edits) + len(g.removed)
        if n:
            self.status('%d change%s. They are only written with "%s"' % (n, 's' if n > 1 else '', self.save_button.cget('text')))

    def can_leave(self):
        if self.busy_saving:
            messagebox.showinfo('Working', 'Wait until the work of the status bar ends.', parent=self)
            return False
        return not (self.game and self.game.changed and not getattr(self, 'saved', None) == self.state()) or messagebox.askyesno(
            'Changes', 'The changes were not saved. Continue without them?', parent=self)

    def state(self):
        g = self.game
        return {p: hash(b) for p, b in g.edits.items()}, frozenset(g.removed)

    def quit_window(self):
        if self.can_leave():
            if self.current:
                self.current.leave()
            self.destroy()

    def save_as(self):
        g = self.game
        name, ext = os.path.splitext(os.path.basename(g.path))
        p = self.ask_save(name + ' (edited)' + ext, 'Image' if g.iso else 'Container', ext)
        if p and self.sounds_fit():
            self.save_to(p)

    def sounds_fit(self):
        """Ask before saving sound banks that are too big."""
        for path in self.game.edits:
            n = self.archive.nodes.get(path)
            if n is not None and n.format == 'snd' and n.children():
                text, fits = n.memory_text()
                if not fits and not messagebox.askyesno('It does not fit in the sound memory', text + '.\n\nSave it anyway?', parent=self):
                    return False
        return True

    def save_to(self, path, done=lambda ok: None):
        g, state = self.game, self.state()
        self.busy_saving = True
        self.save_button.configure(state='disabled')

        def work():
            try:
                g.save(path, lambda s: self.results.put((self.status, s)))
                return None
            except Exception as e:
                traceback.print_exc()
                return e

        def end(error):
            self.busy_saving = False
            self.repaint()
            if error:
                self.status('')
                messagebox.showerror('Not saved', str(error), parent=self)
            else:
                self.saved = state
                self.status('Saved %s (%s)' % (path, base.human(os.path.getsize(path))))
                if any(f.home is not None and f.home.box.kind == 'DAT' for f in (g.files.get(p) for p in g.edits) if f):
                    messagebox.showinfo('Saved', 'The executable has a copy of the index of naruto.dat, so it was updated and written '
                                        'without encryption. It runs in emulators and in consoles with custom firmware.', parent=self)
            done(error is None)
        self.background(work, end)

    # -- extraction

    def extract(self, *nodes):
        if self.game is None and not any(scene_of(n) for n in nodes):
            super().extract(*nodes)
            return
        w = tk.Toplevel(self, bg=base.BG, padx=18, pady=14)
        w.title('Extract')
        w.transient(self)
        w.grab_set()
        ttk.Label(w, text='%d item(s) selected' % len(nodes)).pack(anchor='w', pady=(0, 6))
        raw, png, glb, wav, mp4 = (tk.BooleanVar(value=v) for v in (True, True, False, True, False))
        for text, v in (('Original files, without compression', raw), ('Textures of the CCS files to PNG', png),
                        ('CCS files with models to GLB, with every animation', glb), ('Sounds to WAV', wav), ('Movies to MP4 (slow)', mp4)):
            ttk.Checkbutton(w, text=text, variable=v).pack(anchor='w')

        def go():
            opts = raw.get(), png.get(), glb.get(), wav.get(), mp4.get()
            w.destroy()
            out = filedialog.askdirectory(parent=self, title='Extract to', initialdir=self.config_data.get('out'))
            if out:
                self._remember(out=out)
                self.background(lambda: extract_all(self, nodes, out, *opts, lambda s: self.results.put((self.status, s))),
                                lambda n: self.status('Extracted %d files (%d errors) to %s' % (*n, out)))
        ttk.Button(w, text='Choose folder...', style='Accent.TButton', command=go).pack(anchor='e', pady=(12, 0))


def checked(node, content):
    """The content that the game expects in a file: without compression, and of the same kind."""
    if node.format == 'ccsf':
        content = codecs.unpack(content)
        from .ccs import is_ccs
        if not is_ccs(content):
            raise ValueError('this is not a CCS file')
    if node.format == 'snd' and len(soundbanks.read(content)) != len(node.children()):
        raise ValueError('it does not have the same number of banks')
    if node.format in ('adx', 'ahx'):
        if content[:4] == b'RIFF':
            return encoders.like(node.data(), content)
        if not codecs.sound_format(content):
            raise ValueError('this is not a WAV, AHX or ADX sound')
    if node.format == 'at3':
        try:
            encoders.At3(content)
        except ValueError:
            if b'fmt \x20\0\0\0\x70\x02' not in content[:64]:  # the older ATRAC3
                return encoders.like(node.data(), content)
    return content


def open_game(path, progress=lambda s: None):
    """Tree of a game with CCS files, or the Archive of an Impact one."""
    if os.path.isdir(path):
        return archive.Archive(path, base.CACHE, progress)
    g = Game(path)
    if g.homes:
        return tree.Tree(g)
    if not any(p.upper().endswith('.CVM') for p in g.files):
        try:
            a = archive.Archive(path, base.CACHE, progress)
            g.close()
            return a
        except (ValueError, archive.FormatError):
            if g.iso is None:
                g.close()
                raise
    return tree.Tree(g)


def extract_all(app, nodes, out, raw, png, glb, wav, mp4=False, progress=lambda s: None):
    """Write nodes to the computer. Returns (files, errors)."""
    done = errors = 0

    def save(target, write):
        nonlocal done
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if callable(write):
            write(target)
        else:
            with open(target, 'wb') as f:
                f.write(write)
        done += 1
        if done % 25 == 0:
            progress('Extracting... %d files' % done)

    def models(n, target):
        library, key = library_of(app, n)
        if library.load(key).models:
            m, _ = library.model(key)
            skeleton = library.skeleton(m)
            clips = [(a.name, scene.Baked(m, a, skeleton)) for a in m.files[0].animations]
            save(target + '.glb', lambda p: export.export_glb(p, m, m.images(), [c for c in clips if len(c[1].joints)], n.stem))

    def write(n, target):
        nonlocal errors
        jobs = []
        if n.is_folder:
            for c in n.children():
                write(c, os.path.join(target, base.safe(c.name)))
            return
        if raw and n.kind not in ('texture', 'motion') and n.format != 'sndbank' or n.ext == 'png' and isinstance(n, tree.FileNode):
            jobs.append(lambda: save(target + ('' if '.' in n.name else '.' + n.ext), n.data()))
        folder = os.path.splitext(target)[0]
        if n.kind == 'texture' and not isinstance(n, tree.FileNode):
            jobs.append(lambda: save(target + '.png', n.data()))
        if n.format == 'ccsf':
            if png:
                for f in n.children():
                    for t in f.children() if f.name == 'Textures' else ():
                        jobs.append(lambda t=t: save(os.path.join(folder, base.safe(t.name) + '.png'), t.data()))
            if glb:
                jobs.append(lambda: models(n, folder))
        elif n.kind == 'movie' and mp4:
            jobs.append(lambda: save(folder + '.mp4', lambda p: movies.export_mp4(movies.Movie(bytes(n.data())), p)))
        elif n.format == 'at3' and wav:
            jobs.append(lambda: save(folder + '.wav', lambda p: write_wav(p, base.decode_at3(n.data()))))
        elif n.kind == 'audio' and wav:
            jobs.append(lambda: save(folder + '.wav', lambda p: write_wav(p, sound(n))))
        elif n.format in ('snd', 'sndbank'):
            for c in n.children():
                write(c, os.path.join(target if n.format == 'sndbank' else folder, base.safe(c.name + ('  ' + c.label if c.kind == 'bank' and c.label else ''))))
        elif n.kind in ('bank', 'container') and wav:
            for c in n.children():
                if c.kind == 'audio':
                    jobs.append(lambda c=c: save(os.path.join(folder, base.safe(c.stem) + '.wav'), lambda p: write_wav(p, sound(c))))
        for job in jobs:
            try:
                job()
            except Exception:
                traceback.print_exc()
                errors += 1

    for n in nodes:
        write(n, os.path.join(out, base.safe(n.name)))
    return done, errors


def write_wav(path, s):
    media.write_wav(path, s[0], s[1], s[1].shape[1] if s[1].ndim > 1 else 1)


def main(argv):
    base.HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('UltimateNinjaExplorer')  # or the taskbar shows the icon of Python
    App(argv[1] if len(argv) > 1 else None).mainloop()
