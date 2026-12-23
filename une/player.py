"""Page of a movie: player, export and import."""
import ctypes
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from impact import app as base
from impact import media

from . import movies, tree

VIDEOS = '*.mp4 *.mkv *.avi *.mov *.webm *.m4v *.mpg *.mpeg *.wmv *.ts *.flv *.pss *.pmf'
SOUNDS = '*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.opus *.wma *.mp4 *.mkv'


class _Format(ctypes.Structure):
    _pack_ = 1
    _fields_ = [('tag', ctypes.c_uint16), ('channels', ctypes.c_uint16), ('rate', ctypes.c_uint32), ('bytes', ctypes.c_uint32),
                ('block', ctypes.c_uint16), ('bits', ctypes.c_uint16), ('extra', ctypes.c_uint16)]


class _Header(ctypes.Structure):
    _fields_ = [('data', ctypes.c_void_p), ('size', ctypes.c_uint32), ('used', ctypes.c_uint32), ('user', ctypes.c_void_p),
                ('flags', ctypes.c_uint32), ('loops', ctypes.c_uint32), ('next', ctypes.c_void_p), ('more', ctypes.c_void_p)]


class _Time(ctypes.Structure):
    _fields_ = [('kind', ctypes.c_uint32), ('value', ctypes.c_uint32), ('more', ctypes.c_uint32)]


class Speaker:
    """Sound of Windows that can say which sample is playing. Without a sound card the time comes from the clock."""

    def __init__(self, rate, samples):
        self.rate, self.count, self.h = rate, len(samples), None
        self.began = time.perf_counter()
        if not len(samples):
            return
        c = samples.shape[1]
        f, h = _Format(1, c, rate, rate * c * 2, c * 2, 16, 0), ctypes.c_void_p()
        w = self.w = ctypes.windll.winmm
        if w.waveOutOpen(ctypes.byref(h), ctypes.c_uint32(0xFFFFFFFF), ctypes.byref(f), None, None, 0):
            return
        self.h, self.data = h, samples.tobytes()
        self.head = _Header(ctypes.cast(ctypes.c_char_p(self.data), ctypes.c_void_p).value, len(self.data))
        w.waveOutPrepareHeader(h, ctypes.byref(self.head), ctypes.sizeof(self.head))
        w.waveOutWrite(h, ctypes.byref(self.head), ctypes.sizeof(self.head))

    def time(self):
        if self.h:
            t = _Time(2)
            self.w.waveOutGetPosition(self.h, ctypes.byref(t), ctypes.sizeof(t))
            if t.kind == 2 and t.value < self.count:
                self.began = time.perf_counter() - t.value / self.rate
                return t.value / self.rate
        return time.perf_counter() - self.began

    def close(self):
        if self.h:
            self.w.waveOutReset(self.h)
            self.w.waveOutUnprepareHeader(self.h, ctypes.byref(self.head), ctypes.sizeof(self.head))
            self.w.waveOutClose(self.h)
            self.h = None


class Player:
    """Decodes in a thread, some pictures before they are needed."""

    def __init__(self, movie):
        self.movie, self.pictures = movie, movies.Pictures(movie)
        self.pictures.next()  # the first one has the parameters of the video
        self.size = movie.width, movie.height
        self.queue, self.thread, self.stopping = queue.Queue(6), None, False

    def go(self, start):
        self.stop()
        self.stopping, self.queue = False, queue.Queue(6)
        self.thread = threading.Thread(target=self._work, args=(start, self.queue), daemon=True)
        self.thread.start()

    def _work(self, start, q):
        self.pictures.seek(start)
        half = self.movie.fps[1] / self.movie.fps[0] / 2
        while not self.stopping:
            t = self.pictures.next()
            item = None if t is None else (t, self.pictures.picture(*self.size)) if t > start - half else ()
            while item != () and not self.stopping:
                try:
                    q.put(item, timeout=.05)
                    break
                except queue.Full:
                    pass
            if t is None:
                return

    def stop(self):
        self.stopping = True
        if self.thread:
            self.thread.join()
            self.thread = None

    def close(self):
        self.stop()
        self.pictures.close()


class Video(base.Viewer):
    Speaker = Speaker

    def __init__(self, parent, app):
        super().__init__(parent, app)
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(0, 6))
        self.play_button = ttk.Button(bar, text='Play', style='Accent.TButton', command=self.toggle)
        self.play_button.pack(side='left')
        self.auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text='Play when selected', variable=self.auto).pack(side='left', padx=8)
        self.mp4_button = ttk.Button(bar, text='Export MP4...', command=self.save_mp4)
        self.wav_button = ttk.Button(bar, text='Export WAV...', command=self.save_wav)
        self.sound_button = ttk.Button(bar, text='Import sound...', command=lambda: self.load(True))
        self.video_button = ttk.Button(bar, text='Import video...', command=self.load)
        for b in (self.mp4_button, self.wav_button, self.sound_button, self.video_button):
            b.pack(side='right', padx=(6, 0))
        low = ttk.Frame(self)
        low.pack(side='bottom', fill='x', pady=(6, 0))
        self.view_box = ttk.Combobox(low, state='readonly', width=8)
        self.view_box.bind('<<ComboboxSelected>>', lambda e: self.change_view())
        self.track = ttk.Combobox(low, state='readonly', width=8)
        self.track.bind('<<ComboboxSelected>>', lambda e: self.change_track())
        self.clock = ttk.Label(low, style='Dim.TLabel', width=15, anchor='e')
        self.clock.pack(side='right')
        self.position = tk.DoubleVar()
        self.slider = ttk.Scale(low, variable=self.position, from_=0, to=1)
        self.slider.pack(fill='x', expand=True)
        self.slider.bind('<ButtonPress-1>', self._grab)
        self.slider.bind('<B1-Motion>', self._drag)
        self.slider.bind('<ButtonRelease-1>', self._drop)
        self.canvas = tk.Canvas(self, bg='black', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', self._resize)
        self.canvas.bind('<Button-1>', lambda e: self.toggle())
        self.picture = self.canvas.create_image(0, 0, anchor='center')
        self.movie = self.player = self.speaker = self.image = self.waiting = self.samples = None
        self.playing, self.dragging, self.now, self.base, self.shown, self.job = False, False, 0.0, 0.0, 0, None

    # -- showing

    def show(self, node):
        super().show(node)
        self._close()
        self.canvas.itemconfigure(self.picture, image='')
        self.image = None
        self._buttons()
        self.app.set_info('Reading the movie...')

        def work():
            try:
                m = movies.Movie(bytes(node.data()))
                return m, Player(m)
            except ValueError as e:
                return e, None
        self.app.background(work, lambda r: self._ready(node, *r))

    def _ready(self, node, movie, player):
        if self.node is not node or self.player:
            if player:
                player.close()
            return
        if player is None:
            self.app.set_info(str(movie)[:1].upper() + str(movie)[1:])
            return
        self.movie, self.player, self.samples = movie, player, {}
        self.app.set_info(movie.describe())
        for box, name, n in ((self.view_box, 'Video', len(movie.views)), (self.track, 'Sound', len(movie.tracks))):
            box.configure(values=['%s %d' % (name, i + 1) for i in range(n)])
            box.set('')
            if n:
                box.current(0)
            box.pack_forget()
            if n > 1:
                box.pack(side='left', padx=(0, 6), before=self.slider)
        self.slider.configure(to=movie.seconds)
        self._buttons()
        self._resize()
        self.seek(0, self.auto.get() and self.winfo_ismapped())

    def _buttons(self):
        m = self.movie
        ours = isinstance(self.node, tree.FileNode)
        for b, on in ((self.play_button, m), (self.mp4_button, m), (self.wav_button, m and m.tracks),
                      (self.video_button, m and ours and not self.app.busy_saving), (self.sound_button, m and ours and m.tracks and not self.app.busy_saving)):
            b.configure(state='normal' if on else 'disabled')

    def sound(self):
        """(rate, samples from the first picture) of the chosen track."""
        i = max(self.track.current(), 0)
        if not self.movie.tracks:
            return None
        if i not in self.samples:
            t = self.movie.tracks[i]
            skip = round((self.movie.start - t.start) * t.rate / 90000)
            s = t.samples()
            if skip < 0:
                s = movies.np.concatenate([movies.np.zeros((-skip, t.channels), '<i2'), s])
            self.samples[i] = t.rate, s[max(skip, 0):]
        return self.samples[i]

    def change_track(self):
        if self.player:
            self.seek(self.now, self.playing)

    def change_view(self):
        if self.player and self.view_box.current() != self.movie.index:
            t, playing, size = self.now, self.playing, self.player.size
            self._silence()
            self.player.close()
            self.movie = self.movie.view(self.view_box.current())
            self.player = Player(self.movie)
            self.player.size = size
            self.seek(t, playing)

    # -- time

    def toggle(self):
        if self.player is None:
            return
        if self.playing:
            self.seek(self.now, False)
        else:
            self.seek(0 if self.now >= self.movie.seconds - .1 else self.now, True)

    def seek(self, t, play):
        self._silence()
        self.now = self.base = min(max(t, 0), self.movie.seconds)
        self.playing, self.waiting, self.fresh = play, None, True
        self.play_button.configure(text='Pause' if play else 'Play')
        self.player.go(self.now)
        if self.job is None:
            self._tick()

    def _tick(self):
        self.job = None
        if self.player is None:
            return
        if self.playing and self.speaker is None and not self.player.queue.empty():
            s = self.sound()  # starts together with the first picture
            self.speaker = self.Speaker(s[0], s[1][int(self.base * s[0]):]) if s else self.Speaker(48000, ())
        if self.playing and self.speaker:
            self.now = self.base + self.speaker.time()
        last, end = None, False
        while self.playing or self.fresh:
            if self.waiting is None:
                try:
                    self.waiting = self.player.queue.get_nowait() or 'end'
                except queue.Empty:
                    break
            if self.waiting == 'end':
                end = True
                break
            if self.waiting[0] > self.now + .002 and not self.fresh:
                break
            last, self.waiting, self.fresh = self.waiting, None, False
            if not self.playing:
                break
        if last:
            self.image = ImageTk.PhotoImage(Image.fromarray(last[1]))
            self.canvas.itemconfigure(self.picture, image=self.image)
            self.shown += 1
        if end and (not self.playing or self.now >= self.movie.seconds):
            self.fresh = False
            if self.playing:
                self._silence()
                self.playing, self.now = False, self.movie.seconds
                self.play_button.configure(text='Play')
        if not self.dragging:
            self.position.set(min(self.now, self.movie.seconds))
        self.clock.configure(text='%s / %s' % (clock(self.position.get()), clock(self.movie.seconds)))
        if self.playing or self.fresh or self.dragging:
            self.job = self.after(5, self._tick)

    def _at(self, e):
        return min(max((e.x - 8) / max(self.slider.winfo_width() - 16, 1), 0), 1) * self.movie.seconds

    def _grab(self, e):
        if self.player:
            self.dragging, self.was = True, self.playing
            self._drag(e)
        return 'break'

    def _drag(self, e):
        if self.player and self.dragging:
            t = self._at(e)
            self.position.set(t)
            if self.playing or not self.fresh:
                self.seek(t, False)
        return 'break'

    def _drop(self, e):
        if self.player and self.dragging:
            self.dragging = False
            self.seek(self._at(e), self.was)
        return 'break'

    def _resize(self, _=None):
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        self.canvas.coords(self.picture, w // 2, h // 2)
        if self.player and w > 32 and h > 32:
            a = self.movie.aspect
            wide = min(w, int(h * a))
            self.player.size = max(wide // 2 * 2, 16), max(int(wide / a) // 2 * 2, 16)
            if not self.playing and self.image and not self.fresh:
                self.seek(self.now, False)

    def _silence(self):
        if self.speaker:
            self.speaker.close()
            self.speaker = None

    def _close(self):
        self._silence()
        self.playing = False
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        if self.player:
            self.player.close()
        self.movie = self.player = self.waiting = self.samples = None

    def leave(self):
        self._close()
        self.node = None

    # -- files

    def save_wav(self):
        t = self.sound()
        p = self.app.ask_save(self.node.stem + '.wav', 'WAV audio', '.wav')
        if p:
            media.write_wav(p, *t, t[1].shape[1])
            self.app.status('Saved ' + p)

    def save_mp4(self):
        m, i = self.movie, max(self.track.current(), 0)
        p = self.app.ask_save(self.node.stem + '.mp4', 'MP4 video', '.mp4')
        if p:
            self.app.export_movie(m, p, i)

    def load(self, sound=False):
        node, i, view = self.node, max(self.track.current(), 0), self.movie.index
        self.seek(self.now, False)
        kinds = [('Sound', '*.at3 *.pmf *.pss ' + SOUNDS)] if sound else [('Video', VIDEOS)]
        p = filedialog.askopenfilename(parent=self, title='New %s of %s' % ('sound' if sound else 'video', node.name),
                                       initialdir=self.app.config_data.get('in'), filetypes=kinds + [('All files', '*.*')])
        if p:
            self.app._remember(**{'in': os.path.dirname(p)})
            self.app.import_movie(node, p, i if sound else None, view)


def clock(t):
    return '%d:%04.1f' % divmod(t, 60)


def new_content(old, path, track, tell, view=0):
    """Bytes for a movie. old: its content now. track: only change the sound of this one. view: which video."""
    if track is None:
        with open(path, 'rb') as f:
            head = f.read(4)
            if head == b'PSMF' and old[:4] == head or head == b'\0\0\1\xba' and path.lower().endswith('.pss') and old[:4] == head:
                b = head + f.read()
                movies.Movie(b)  # it has to be complete
                return b
    m = movies.Movie(old).view(view)
    return movies.import_video(m, path, tell) if track is None else movies.import_sound(m, path, track)


class Work:
    """Part of the window that does the long tasks with movies."""

    def _percent(self, text):
        last = [-1]

        def tell(x):
            n = int(min(x, 1) * 100)
            if n != last[0]:
                last[0] = n
                self.results.put((self.status, '%s %d%%' % (text, n)))
        return tell

    def _movie_task(self, text, work, end):
        def run():
            try:
                return work(self._percent(text))
            except (ValueError, OSError, IndexError) as e:
                return e
        self.status(text)
        self.background(run, end)

    def export_movie(self, movie, path, track=0):
        def end(r):
            if isinstance(r, Exception):
                self.status('')
                messagebox.showerror('Not saved', str(r), parent=self)
            else:
                self.status('Saved %s (%s)' % (path, base.human(os.path.getsize(path))))
        self._movie_task('Writing %s...' % os.path.basename(path), lambda tell: movies.export_mp4(movie, path, track, tell), end)

    def import_movie(self, node, path, track=None, view=0):
        """In the background: a long movie takes some minutes. It cannot be saved until the end."""
        if self.busy_saving:
            return
        old, game = bytes(node.data()), self.game
        self.busy_saving = True
        self.save_button.configure(state='disabled')

        def end(r):
            self.busy_saving = False
            if isinstance(r, Exception):
                self.repaint()
                self.status('')
                messagebox.showerror('Cannot replace', str(r), parent=self)
                self.show_node(node)
                return
            game.replace(node.file.path, r)
            self.changed(node)
            self.status('%s: %s, now it has %s (it had %s)' % (node.name, movies.Movie(r).describe(), base.human(len(r)), base.human(len(old))))
        self._movie_task('Converting %s...' % os.path.basename(path), lambda tell: new_content(old, path, track, tell, view), end)
