"""Tree of a game for the window, with the same nodes that the Impact part uses."""
import io
import struct
import threading
from collections import OrderedDict
from types import SimpleNamespace

from impact import media
from impact.archive import Node

from . import ccs, codecs, names, psp, scene, soundbanks, soundmemory, ultimate
from .blob import Range
from .containers import Afs

_KINDS = {'ccs': ('ccsf', 'scene'), 'at3': ('at3', 'audio'), 'adx': ('adx', 'audio'), 'ahx': ('ahx', 'audio'),
          'png': ('png', 'texture'), 'pss': ('pss', 'movie'), 'pmf': ('pmf', 'movie'),
          'txt': ('txt', 'text'), 'cnf': ('txt', 'text'), 'dir': ('txt', 'text'), 'phd': ('phd', 'bank'), 'afs': ('afs', 'container')}
KINDS = {'scene': 'CCS files', 'movie': 'Movies', 'audio': 'Sounds and music', 'bank': 'Sound banks', 'texture': 'Pictures',
         'text': 'Texts', 'container': 'Containers', 'data': 'Other data'}


DUMMY = 'dummy'  # opponent made of blocks


class Library:
    """The CCS files of a game by name, read once and put together with the ones they need."""

    def __init__(self, files, console, code=''):
        """files: {key: function that gives the content}; the key is a path."""
        self.files, self.console, self.code, self._commons, self._scripts = files, console, code, None, None
        self.names, self.cache, self.lock = {}, OrderedDict(), threading.RLock()
        for key in files:
            self.names.setdefault(key.rsplit('/', 1)[-1].rsplit('.', 1)[0].lower(), []).append(key)

    def load(self, key):
        with self.lock:
            c = self.cache.get(key)
            if c is None:
                c = self.cache[key] = ccs.Ccs(self.files[key]())
                while len(self.cache) > 24:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(key)
            return c

    def forget(self, key):
        with self.lock:
            self.cache.pop(key, None)
            if key in self.names.get('strmcmn', ()):
                self._scripts = None

    def fighters(self, kind):
        """{name: key} of the characters that can be the opponent in a scene."""
        out = {}
        for n in sorted(self.names):
            if n[:1] == kind and n.endswith('bod1') and n[1:4] != 'cmn' and len(n) == 8:
                who = names.label(n)
                out['%s  %s' % (n[1:4], who) if who else n[1:4]] = self.names[n][0]
        return out

    def dummy(self, kind):
        """The file with the common body of a kind, None: the game does not have it."""
        found = [self.load(self.names[n][0]) for n in (kind + 'cmnbod1', 'strmcmn') if n in self.names]
        return next((c for c in found if scene.blocks(c, kind)), None)

    def model(self, key, opponent=None):
        """(CcsModel, [other files that it uses]). opponent: key of a character, or DUMMY"""
        c = self.load(key)
        more = scene.companions(key, c, self.names, self.load)
        base, scripts = key.rsplit('/', 1)[-1].rsplit('.', 1)[0].lower(), self.scripts()
        script = scripts and scripts.ultimates.get(base)
        pictures = scene.lacking([c, *(f for _, f in more)])
        for name in script.files if script else ():
            lost = scene.missing([c, *(f for _, f in more)])
            f = self.named(name)
            if f and any(f.names[i].lower() in lost for i in f.objects) and all(f is not x for _, x in more):
                more.append((self.names[name][0], f))
            else:
                pictures.append(name)
        pictures += [name for name, _, _ in script.palettes if name] + ['strmcmn'] if script else []
        loaded = [c, *(f for _, f in more)]
        pictures = [f for f in map(self.named, dict.fromkeys(pictures)) if f and all(f is not x for x in loaded)]
        options = {'pictures': pictures, 'script': script}
        if opponent == DUMMY:
            kind = scene.opponent_kind(c)
            body = self.dummy(kind) if kind and not scene.is_character(c) else None
            m = scene.CcsModel([c] + [f for _, f in more], body, kind if body else None, **options, attached=self.attached(c))
        else:
            other = opponent and self.load(opponent)
            m = scene.CcsModel([c] + [f for _, f in more], other, **options, attached=self.attached(c, other))
        m.commons = self.commons()
        return m, [p for p, _ in more]

    def named(self, name):
        return self.load(self.names[name][0]) if self.names.get(name) else None

    def scripts(self):
        """ultimate.Scripts, only for the games whose scripts are known."""
        if self._scripts is None:
            c = self.named('strmcmn') if self.code in ultimate.CODES else None
            self._scripts = ultimate.Scripts(c, self.code) if c else False
        return self._scripts

    def attached(self, c, opponent=None):
        """What hangs from the owner of an attack and from the opponent, with the files that have it."""
        out = []
        for who in dict.fromkeys(filter(None, (scene.owner(c), opponent and opponent.name.lower()[1:4]))):
            lists = self.scripts() and self.scripts().attached.get(who)
            if lists:
                out.append((who, lists, [f for f in (self.named('1%sbod1' % who), self.named('2%sbod1' % who)) if f]))
        return out

    def commons(self):
        with self.lock:
            if self._commons is None:
                found = {k: self.dummy(k) for k in '12'}
                self._commons = {k: scene.rest_of(c, k) for k, c in found.items() if c}
            return self._commons

    def skeleton(self, m):
        """The file with the common skeleton and the moves that every character has."""
        for t in (*([m.fighter] if m.fighter else ()), *m.tokens()):
            for name in ('%scmnbod1' % t[0], '2cmnbod1'):
                if name in self.names:
                    return self.load(self.names[name][0])
        return None


class Motion:
    def __init__(self, animation, skeleton):
        self.animation, self.skeleton = animation, skeleton
        self.name, self.frames = animation.name, animation.frames

    def bake(self, model):
        return scene.Baked(model, self.animation, self.skeleton)

    @staticmethod
    def objects():
        return ()


class Packed(Node):
    """File of an .AFS that is inside another container. key: its name there."""
    key = None

    @property
    def ext(self):
        return self.name.rsplit('.', 1)[-1].lower() if '.' in self.name else self.format

    @property
    def stem(self):
        return self.name.rsplit('.', 1)[0]


class SoundBank(Node):
    """One of the banks of SNDDATA.BIN."""
    def __init__(self, parent, number, bank, who):
        what = 'Music' if bank.music else names.character(who) if who else ''
        super().__init__('Bank %02d' % number, parent, size=bank.end - bank.at, fmt='sndbank', kind='bank', label=what,
                         reader=lambda: bank.b[bank.at:bank.end])
        self.number, self.bank = number, bank

    def may_have_children(self):
        return True

    def _expand(self):
        out, bank = [], self.bank
        for k, (at, size) in enumerate(bank.music):
            out.append(BankSound('Music %d.mid' % (k + 1), self, k, size, 'mid', '',
                                 lambda at=at, size=size: soundbanks.to_midi(bank.b[at:at + size])))
        for s in bank.samples:
            out.append(BankSound('%03d.vag' % s.index, self, s.index, s.size, 'vag',
                                 '%.2f s%s' % (max(s.size // 16 - (1 if s.loops else 2), 0) * 28 / s.played, ', repeats' if s.loops else ''),
                                 lambda s=s: bank.vag(s)))
        return out


class BankSound(Node):
    """Sample (key: its number) or music of a bank."""
    def __init__(self, name, parent, key, size, fmt, label, reader):
        super().__init__(name, parent, size=size, fmt=fmt, kind='audio', label=label, reader=reader)
        self.key = key

    @property
    def ext(self):
        return self.format

    @property
    def stem(self):
        return '%s_%s' % (self.parent.name.replace(' ', '_'), self.name.rsplit('.', 1)[0].replace(' ', '_'))

    @property
    def owner(self):
        return self.parent.parent

    def sound(self):
        """(rate, samples). A music is made with the samples of its bank."""
        bank = self.parent.bank
        if self.format == 'mid':
            at, size = bank.music[self.key]
            return 48000, soundbanks.play(bank, bank.b[at:at + size])
        s = next(s for s in bank.samples if s.index == self.key)
        return s.played, soundbanks.decode(bank.b[bank.body + s.at:bank.body + s.at + s.size]).reshape(-1, 1)

    def rebuilt(self, content):
        """The whole SNDDATA.BIN with a WAV or VAG, or a MIDI file, in the place of this sound."""
        bank, key = self.parent.bank, (self.parent.number, self.key)
        if self.format == 'mid':
            return soundbanks.rebuild(bank.b, music={key: soundbanks.from_midi(content)})
        s = next(s for s in bank.samples if s.index == self.key)
        return soundbanks.rebuild(bank.b, samples={key: soundbanks.sample_from(content, s)})


class Wave(Node):
    rate = 0  # in Node it is a property


def picture_reader(load, index, clut):
    def read():
        f = io.BytesIO()
        load().image(index, clut).save(f, 'PNG')
        return f.getvalue()
    return read


def ccs_children(node, load):
    """Folders with the content of a CCS file. load() -> Ccs"""
    c = load()
    out = []
    if c.textures:
        folder = Node('Textures', node)
        for i, t in c.textures.items():
            palettes = c.palettes_of(i) if t.kind else []
            for clut in palettes or [None]:
                n = Node(c.names[i].removeprefix('TEX_') + ('' if clut in (None, t.clut) else '  ' + c.names[clut].removeprefix('CLT_')),
                         folder, size=t.end - t.at, fmt='png', kind='texture', label=t.info(), reader=picture_reader(load, i, clut))
                n.texture = i, clut
                folder.children().append(n)
        out.append(folder)
    if c.animations:
        folder = Node('Animations', node)
        for a in c.animations:
            n = Node(a.name, folder, size=a.end - a.at, fmt='ccsa', kind='motion', label='%.1f s' % (a.frames / 30),
                     reader=lambda a=a: load().data[a.at:a.end])
            folder.children().append(n)
        out.append(folder)
    if c.binaries:
        folder = Node('Data', node)
        for i, (at, end) in c.binaries.items():
            folder.children().append(Node(c.names[i], folder, size=end - at, fmt='bin', kind='data',
                                          reader=lambda at=at, end=end: load().data[at:end]))
        out.append(folder)
    return out


class FileNode(Node):
    def __init__(self, tree, file, parent):
        ext = file.name.rsplit('.', 1)[-1].lower() if '.' in file.name else ''
        fmt, kind = _KINDS.get(ext, ('bin', 'data'))
        if fmt == 'afs' and file.head(4) != b'AFS\0':
            fmt, kind = 'bin', 'data'
        if file.name.upper() == 'SNDDATA.BIN' and soundbanks.is_banks(file.head(64)):
            fmt, kind = 'snd', 'bank'
        super().__init__(file.name, parent, size=file.stored, fmt=fmt, kind=kind, label=names.label(file.name) if fmt == 'ccsf' else '',
                         reader=file.data)
        self.tree, self.file, self._ext = tree, file, ext

    @property
    def ext(self):
        return self._ext or 'bin'

    @property
    def stem(self):
        return self.name.rsplit('.', 1)[0]

    def may_have_children(self):
        return self._kind in ('scene', 'bank', 'container')

    def reset(self):
        self._children = None
        self.size = len(self.file.data()) if self.file.path in self.tree.game.edits else self.file.stored
        if self.format == 'ccsf':
            self.tree.library.forget(self.file.path)

    def _expand(self):
        try:
            if self.format == 'ccsf':
                return ccs_children(self, lambda: self.tree.library.load(self.file.path))
            if self.format == 'phd':
                return self._waves()
            if self.format == 'afs':
                return self._afs()
            if self.format == 'snd':
                return self._sounds()
        except (ValueError, struct.error, IndexError):
            pass
        return []

    def _waves(self):
        """Header (.phd) and sounds (.pbd) are two files."""
        other = next((n for n in self.parent.children() if n.name.lower() == self.stem.lower() + '.pbd'), None)
        out = []
        for i, w in enumerate(media.read_bank(self.data()) if other else ()):
            if w and w[2]:
                n = Wave('%03d' % i, self, size=w[2], fmt='adpcm', kind='audio', label='%.2f s' % (w[2] // 16 * 28 / max(w[1], 1)),
                         reader=lambda w=w: other.data()[w[0]:w[0] + w[2]])
                n.rate = w[1]
                out.append(n)
        return out

    def _sounds(self):
        banks, game = soundbanks.read(self.data()), self.tree.game
        program = game.iso and game.iso.find(game.code)
        who, unused = {}, ()
        if program:  # with the original files: after a change the table is not the same until the image is saved
            elf, first = game.files[program.path].original(), soundbanks.read(self.file.original())
            who, unused = soundbanks.fighters(elf, first), soundmemory.unused(elf, first)
        self.memory = soundmemory.Memory(game.code, banks, unused)
        return [SoundBank(self, i, b, who.get(i)) for i, b in enumerate(banks)]

    def memory_text(self, number=None):
        """(text, does it fit) for a bank, or for the worst case of the game."""
        banks, m = self.children(), self.memory
        if m.layout is None:
            return 'How this game shares the sound memory is not known, so it cannot be checked', True
        if number in m.unused:
            return 'The game never loads this bank', True
        u = m.worst(number)
        if u is None:
            return 'It is not known when this bank is loaded', True
        text = 'Worst case, %s (%s): %d of %d KB, ' % (u.name, ' + '.join(self.bank_name(k) for k in u.banks), (u.used + 1023) // 1024, u.limit // 1024)
        if u.free >= 0:
            return text + '%d KB free' % (u.free // 1024), True
        text += '%d KB too many' % ((1023 - u.free) // 1024)
        rivals = m.rivals(number)
        if rivals and len(rivals) < len(m.fighters):
            text += '. It only fails against ' + ', '.join(self.bank_name(k) for k in rivals)
        return text, False

    def bank_name(self, number):
        b = self.children()[number]
        return b.label if b.label and b.label != 'Music' else b.name

    def _afs(self):
        out = []
        for e in self.pack().entries.values():
            fmt = codecs.sound_format(e.source[e.offset:e.offset + min(e.stored, 4096)]) or 'bin'
            n = Packed(e.path, self, size=e.size, fmt=fmt, kind='data' if fmt == 'bin' else 'audio', reader=e.raw)
            n.key = e.path
            out.append(n)
        return out

    def pack(self):
        """The .AFS that is in this file. It is not copied to memory, some have 160 MB."""
        e = self.file.inner
        if e is None or self.file.path in self.tree.game.edits or codecs.detect(self.file.head(64)):
            b = self.file.data()
            return Afs(Range(b, 0, len(b)))
        return Afs(Range(e.source, e.offset, e.stored))

    def walk(self):
        """The search has the sounds of the packs, but not what is inside of the CCS files: reading all takes minutes."""
        if self.format == 'snd':
            return (n for bank in self.children() for n in (bank, *bank.children()))
        return iter(self.children() if self.format == 'afs' else ())


class Tree:
    """What the window needs of a game."""

    def __init__(self, game):
        self.game = game
        self.library = Library({p: f.data for p, f in game.files.items() if p.lower().endswith('.ccs')}, game.console, game.code)
        self.root = Node('', None)
        self.nodes, self._folders = {}, {'': self.root}
        for path in sorted(game.files, key=str.lower):
            self.insert(path)
        # a container is both a file and a folder: it is shown as a folder
        for path, n in list(self.nodes.items()):
            if path in self._folders:
                n.parent.children().remove(n)
                self._folders[path].label = {'CVM': 'CVM image', 'BIN': '', 'DAT': 'encrypted pack', 'CPK': 'CPK pack', 'AFS': 'AFS pack'}.get(
                    next((h.box.kind for h in game.homes if h.path == path), ''), '')
                del self.nodes[path]

    def _folder(self, path):
        if path not in self._folders:
            up, _, name = path.rpartition('/')
            n = self._folders[path] = Node(name, self._folder(up))
            n.parent.children().append(n)
        return self._folders[path]

    def insert(self, path):
        n = self.nodes[path] = FileNode(self, self.game.files[path], self._folder(path.rpartition('/')[0]))
        n.parent.children().append(n)
        if n.format == 'ccsf':
            self.library.files[path] = n.file.data
            found = self.library.names.setdefault(n.stem.lower(), [])
            if path not in found:
                found.append(path)
        return n

    def drop(self, node):
        node.parent.children().remove(node)
        del self.nodes[node.file.path]
        if node.format == 'ccsf':
            self.library.files.pop(node.file.path, None)
            self.library.names[node.stem.lower()].remove(node.file.path)
            self.library.forget(node.file.path)

    def close(self):
        self.game.close()


def executable(file):
    """Program without encryption, or None when the file is not an encrypted one."""
    b = file.data()
    return psp.decrypt(b) if psp.tag(b) is not None else None


def impact_library(archive):
    """CCS files of the Impact games. They have no file names, but each one has its name inside."""
    files, nodes, keys = {}, {}, {}
    for top in archive.root.children():
        folder = top.child('CCS cutscenes') if top.is_folder else None
        for n in folder.walk() if folder else ():
            if n.format == 'ccsf':
                key = '%s/%s' % (n.parent.path, n.label or n.name)
                files[key], nodes[key], keys[n.path] = n.data, n, key
    return SimpleNamespace(library=Library(files, 'PSP'), keys=keys, nodes=nodes)
