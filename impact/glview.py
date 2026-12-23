"""OpenGL model viewer through ctypes only (opengl32 fixed pipeline on a Win32 window)."""
import ctypes
import math
from ctypes import wintypes

import numpy as np
from PIL import Image

from .model import ENVIRONMENT, LIT, PROJECTION

gl = ctypes.windll.opengl32
gdi = ctypes.WinDLL('gdi32')
user = ctypes.WinDLL('user32')

user.GetDC.restype = wintypes.HDC
user.GetDC.argtypes = [wintypes.HWND]
user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gl.wglCreateContext.restype = wintypes.HANDLE
gl.wglCreateContext.argtypes = [wintypes.HDC]
gl.wglMakeCurrent.argtypes = [wintypes.HDC, wintypes.HANDLE]
gl.wglDeleteContext.argtypes = [wintypes.HANDLE]
gl.wglGetProcAddress.restype = ctypes.c_void_p
gl.wglGetProcAddress.argtypes = [ctypes.c_char_p]
gdi.SwapBuffers.argtypes = [wintypes.HDC]

_f, _i, _u, _p = ctypes.c_float, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p
for _name, _args in {
    'glClearColor': [_f] * 4, 'glClear': [_u], 'glEnable': [_u], 'glFrontFace': [_u], 'glDisable': [_u],
    'glBlendFunc': [_u, _u], 'glAlphaFunc': [_u, _f], 'glDepthMask': [ctypes.c_ubyte],
    'glMatrixMode': [_u], 'glLoadMatrixf': [_p], 'glLoadIdentity': [], 'glTranslatef': [_f] * 3,
    'glScalef': [_f] * 3, 'glViewport': [_i] * 4, 'glColor4f': [_f] * 4, 'glColor4ub': [ctypes.c_ubyte] * 4,
    'glLineWidth': [_f], 'glPointSize': [_f], 'glPolygonMode': [_u, _u], 'glPolygonOffset': [_f, _f],
    'glEnableClientState': [_u], 'glDisableClientState': [_u], 'glVertexPointer': [_i, _u, _i, _p],
    'glTexCoordPointer': [_i, _u, _i, _p], 'glColorPointer': [_i, _u, _i, _p],
    'glDrawElements': [_u, _i, _u, _p], 'glDrawArrays': [_u, _i, _i], 'glGenTextures': [_i, _p],
    'glDeleteTextures': [_i, _p], 'glBindTexture': [_u, _u], 'glTexParameteri': [_u, _u, _i],
    'glTexImage2D': [_u, _i, _i, _i, _i, _i, _u, _u, _p], 'glPixelStorei': [_u, _i],
    'glCullFace': [_u], 'glDepthFunc': [_u], 'glReadPixels': [_i, _i, _i, _i, _u, _u, _p], 'glFinish': [], 'glTexEnvi': [_u, _u, _i],
    'glCopyTexSubImage2D': [_u] + [_i] * 7, 'glGetIntegerv': [_u, _p], 'glFogi': [_u, _i], 'glFogf': [_u, _f], 'glFogfv': [_u, _p],
}.items():
    getattr(gl, _name).argtypes = _args
    getattr(gl, _name).restype = None

COLOR, DEPTH = 0x4000, 0x100
TEX2D, BLEND, DEPTH_TEST, ALPHA_TEST = 0x0DE1, 0x0BE2, 0x0B71, 0x0BC0
V_ARRAY, C_ARRAY, T_ARRAY = 0x8074, 0x8076, 0x8078
FLOAT, UBYTE, UINT, RGBA = 0x1406, 0x1401, 0x1405, 0x1908
FRONT_BACK, LINE, FILL = 0x0408, 0x1B01, 0x1B02


class PFD(ctypes.Structure):
    _fields_ = [('nSize', wintypes.WORD), ('nVersion', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                ('iPixelType', ctypes.c_ubyte), ('cColorBits', ctypes.c_ubyte),
                ('shift', ctypes.c_ubyte * 6), ('cAlphaBits', ctypes.c_ubyte), ('s2', ctypes.c_ubyte),
                ('accum', ctypes.c_ubyte * 5), ('cDepthBits', ctypes.c_ubyte),
                ('cStencilBits', ctypes.c_ubyte), ('cAux', ctypes.c_ubyte), ('iLayer', ctypes.c_ubyte),
                ('bRes', ctypes.c_ubyte), ('masks', wintypes.DWORD * 3)]


gdi.ChoosePixelFormat.argtypes = [wintypes.HDC, ctypes.POINTER(PFD)]
gdi.SetPixelFormat.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.POINTER(PFD)]


def _ptr(a):
    return a.ctypes.data_as(_p)


class Context:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.dc = user.GetDC(hwnd)
        pfd = PFD(nSize=ctypes.sizeof(PFD), nVersion=1, dwFlags=0x25, cColorBits=32, cAlphaBits=8,
                  cDepthBits=24)
        gdi.SetPixelFormat(self.dc, gdi.ChoosePixelFormat(self.dc, ctypes.byref(pfd)), ctypes.byref(pfd))
        self.rc = gl.wglCreateContext(self.dc)
        if not self.rc:
            raise RuntimeError('could not create an OpenGL context')
        self.current()
        self._ext = {}
        self.has_blend_equation = bool(gl.wglGetProcAddress(b'glBlendEquation'))
        self.has_effects = self.has_blend_equation and all(map(gl.wglGetProcAddress, (
            b'glFogCoordPointer', b'glGenFramebuffers', b'glFramebufferTexture2D')))

    def current(self):
        gl.wglMakeCurrent(self.dc, self.rc)

    def swap(self):
        gdi.SwapBuffers(self.dc)

    def ext(self, name, *args, res=None):
        if name not in self._ext:
            a = gl.wglGetProcAddress(name.encode())
            if not a:
                raise RuntimeError('OpenGL function missing: ' + name)
            self._ext[name] = ctypes.WINFUNCTYPE(res, *args)(a)
        return self._ext[name]

    def close(self):
        gl.wglMakeCurrent(None, None)
        gl.wglDeleteContext(self.rc)
        user.ReleaseDC(self.hwnd, self.dc)


def perspective(fov, aspect, near, far):
    t = 1 / math.tan(math.radians(fov) / 2)
    m = np.zeros((4, 4))
    m[0, 0], m[1, 1] = t / aspect, t
    m[2, 2], m[2, 3], m[3, 2] = (far + near) / (near - far), 2 * far * near / (near - far), -1
    return m


class Camera:
    def __init__(self):
        self.yaw, self.pitch, self.distance = 0.0, 0.12, 40.0
        self.target = np.zeros(3)
        self.radius = 10.0

    def fit(self, lo, hi):
        self.target = (lo + hi) / 2
        self.radius = max(float(np.linalg.norm(hi - lo)) / 2, 0.05)
        self.distance = self.radius * 3
        self.yaw, self.pitch = 0.0, 0.12

    def basis(self):
        cy, sy, cp, sp = (math.cos(self.yaw), math.sin(self.yaw), math.cos(self.pitch), math.sin(self.pitch))
        back = np.array([sy * cp, sp, cy * cp])
        right = np.array([cy, 0, -sy])
        return right, np.cross(back, right), back

    def view(self):
        r, u, b = self.basis()
        eye = self.target + b * self.distance
        m = np.eye(4)
        m[0, :3], m[1, :3], m[2, :3] = r, u, b
        m[:3, 3] = -m[:3, :3] @ eye
        return m

    def rotate(self, dx, dy):
        self.yaw -= dx * 0.01
        self.pitch = max(-1.55, min(1.55, self.pitch + dy * 0.01))

    def pan(self, dx, dy):
        r, u, _ = self.basis()
        k = self.distance * 0.0016
        self.target = self.target - r * dx * k + u * dy * k

    def zoom(self, steps):
        self.distance = max(self.radius * 0.02, min(self.radius * 40, self.distance * 0.88 ** steps))


class Scene:
    """Draws one or more posed models."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.camera = Camera()
        self.items = []  # dicts: model, baked, frame
        self.props, self.prop_textures = [], {}
        self.textures = {}
        self.background = (0.13, 0.14, 0.17)
        self.wireframe = self.show_bones = False
        self.show_texture = self.show_grid = self.shaded = True
        self.cull = True
        self.cel = self.outline = False  # as the console draws the models that ask for them
        self.effects = True  # fog, glow and shapes over the picture, of the animations that have them
        self.fog, self.buffers = None, {}  # buffers: size -> (texture, frame buffer)
        self.ramps = {}
        self.top_view = False
        self.game_camera, self.game_ratio = None, 4 / 3  # the ratio is the one of the screen of the console
        self.frame_ratio = None  # shape of the picture with the camera of the game, None: the one of the window
        self.time = 0  # frames, drives the texture scrolling
        self.hidden = set()
        self.forced = set()  # meshes shown even if the model has them off

    # -- content

    def set_model(self, model, images):
        self.clear()
        self.add_model(model, images)
        self.fit()

    def add_model(self, model, images):
        tex = {k: self._upload(v) for k, v in images.items()}
        self.items.append({'model': model, 'tex': tex, 'baked': None, 'frame': 0})

    def set_props(self, baked, images_of):
        """Show the objects of a move next to the first model. images_of(prop model) gives its textures."""
        self.props = []
        for t in baked.props if baked else ():
            if t.item.path not in self.prop_textures:
                self.prop_textures[t.item.path] = {k: self._upload(v) for k, v in images_of(t.item).items()}
            self.props.append((t, {'model': t.item.model, 'tex': self.prop_textures[t.item.path], 'baked': t.baked}))

    def visible_items(self):
        out = list(self.items)
        frame = self.items[0]['frame'] if self.items else 0
        for t, it in self.props:
            if t.active(frame):
                it['frame'], it['place'] = t.local(frame), t.place(frame)
                out.append(it)
        return out

    def clear(self):
        self.ctx.current()
        for tex in [it['tex'] for it in self.items] + list(self.prop_textures.values()):
            for t in tex.values():
                gl.glDeleteTextures(1, ctypes.byref(ctypes.c_uint(t)))
        self.items, self.hidden, self.forced = [], set(), set()
        self.props, self.prop_textures = [], {}

    def _upload(self, img):
        self.ctx.current()
        a = np.asarray(img.convert('RGBA'), np.uint8)
        a = np.ascontiguousarray(a)
        t = ctypes.c_uint()
        gl.glGenTextures(1, ctypes.byref(t))
        gl.glBindTexture(TEX2D, t.value)
        gl.glPixelStorei(0x0CF5, 1)
        for k, v in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x2901), (0x2803, 0x2901)):
            gl.glTexParameteri(TEX2D, k, v)
        gl.glTexImage2D(TEX2D, 0, 0x8058, a.shape[1], a.shape[0], 0, RGBA, UBYTE, _ptr(a))
        return t.value

    def bounds(self):
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for it in self.items:
            m = it['model']
            world = m.world(*it['baked'].pose(it['frame'])) if it['baked'] else m.bind_world
            for q in m.meshes:
                if q.group > 62 and not (it['baked'].shows(q.group, it['frame']) if it['baked'] else q.group not in m.variants):
                    continue
                p = m.skin(q, world)
                if len(p):
                    lo, hi = np.minimum(lo, p.min(0)), np.maximum(hi, p.max(0))
        if not np.isfinite(lo).all():
            lo, hi = np.full(3, -1.), np.full(3, 1.)
        return lo, hi

    def fit(self):
        self.camera.fit(*self.bounds())
        if self.top_view:  # maps are easier to read from above
            self.camera.pitch = 0.5

    def follow(self):
        """Recenter only when the pose left the view (event animations)."""
        lo, hi = self.bounds()
        r = np.linalg.norm(hi - lo) / 2
        if np.linalg.norm((lo + hi) / 2 - self.camera.target) > r or r > 2.5 * self.camera.radius:
            self.fit()

    # -- drawing

    def frame(self, w, h):
        """Biggest picture that fits: the ratio only counts with the camera of the game."""
        ratio = self.frame_ratio if self.game_camera is not None else None
        return (min(w, max(round(h * ratio), 1)), min(h, max(round(w / ratio), 1))) if ratio else (w, h)

    def draw(self, w, h):
        whole = w, h
        w, h = self.frame(w, h)
        gl.glViewport((whole[0] - w) // 2, (whole[1] - h) // 2, w, h)
        gl.glClearColor(*(self.background if self.game_camera is None else (0, 0, 0)), 1)
        gl.glDepthMask(1)
        gl.glClear(COLOR | DEPTH)
        cam = self.camera
        near = max(cam.distance - cam.radius * 6, cam.distance * 0.02, 0.01)
        proj = perspective(35, w / max(h, 1), near, cam.distance + cam.radius * 12)
        look = cam.view()
        if self.game_camera is not None:  # (matrix, horizontal field of view) of the animation
            m, fov = self.game_camera
            look = np.linalg.inv(m)
            ratio = self.game_ratio
            width = math.tan(math.radians(min(max(fov, 1), 170)) / 2)
            tall = width / ratio * max(1, ratio * h / max(w, 1))
            proj = perspective(math.degrees(2 * math.atan(tall)), w / max(h, 1), 0.05, 20000)
        for mode, m in ((0x1701, proj), (0x1700, look)):
            gl.glMatrixMode(mode)
            f = np.ascontiguousarray(m.T, np.float32)
            gl.glLoadMatrixf(_ptr(f))
        gl.glMatrixMode(0x1702)
        gl.glLoadIdentity()
        gl.glEnable(DEPTH_TEST)
        gl.glDepthFunc(0x0201)
        gl.glEnable(BLEND)
        gl.glBlendFunc(0x0302, 0x0303)
        gl.glFrontFace(0x0901)
        gl.glEnableClientState(V_ARRAY)
        if self.show_grid and self.game_camera is None:
            self._grid()
        baked = self.items[0]['baked'] if self.items else None
        self.fog, screen = baked.screen(self.items[0]['frame']) if self.effects and self.game_camera is not None \
            and hasattr(baked, 'screen') and self.ctx.has_effects else (None, ())
        self.look = look
        opaque, blended, overlay, hulls = [], [], [], []
        view = look[:3, :3]
        eye = -view.T @ look[:3, 3] / max(float(np.linalg.det(view)), 1e-9) ** (2 / 3)
        for it in self.visible_items():
            self._collect(it, opaque, blended, overlay, eye, hulls if self.outline and not self.wireframe else None)
        gl.glPolygonMode(FRONT_BACK, LINE if self.wireframe else FILL)
        (gl.glEnable if self.cull else gl.glDisable)(0x0B44)
        for d in opaque:
            self._mesh(view, *d)
        for d in hulls:
            self._outline(eye, proj[1, 1] * h / 2, *d)
        gl.glEnable(BLEND)
        gl.glDepthMask(0)
        back = view[2]
        blended = [d for d in blended if len(d[0])]
        blended.sort(key=lambda d: (d[6] == 'negative', float(d[0].mean(0) @ back)))
        for d in blended:
            self._mesh(view, *d)
        if self.ctx.has_blend_equation:
            self.ctx.ext('glBlendEquation', _u)(0x8006)
        gl.glDepthMask(1)
        gl.glEnable(BLEND)
        gl.glBlendFunc(0x0302, 0x0303)
        gl.glDisable(ALPHA_TEST)
        gl.glDisable(0x0B44)
        gl.glPolygonMode(FRONT_BACK, FILL)
        gl.glDisable(TEX2D)
        gl.glDisableClientState(T_ARRAY)
        gl.glDisableClientState(C_ARRAY)
        self._mist(None)
        if screen and not self.wireframe:
            self._screen(screen, proj, (whole[0] - w) // 2, (whole[1] - h) // 2, w, h)
            for mode, m in ((0x1701, proj), (0x1700, look)):
                gl.glMatrixMode(mode)
                f = np.ascontiguousarray(m.T, np.float32)
                gl.glLoadMatrixf(_ptr(f))
        if self.show_bones:
            gl.glDisable(DEPTH_TEST)
            for lines in overlay:
                gl.glVertexPointer(3, FLOAT, 0, _ptr(lines))
                gl.glColor4f(1, 0.75, 0.2, 1)
                gl.glDrawArrays(1, 0, len(lines))
                gl.glPointSize(5)
                gl.glColor4f(1, 1, 1, 1)
                gl.glDrawArrays(0, 0, len(lines))

    def _collect(self, it, opaque, blended, overlay, eye, hulls=None):
        m, baked, frame = it['model'], it['baked'], it['frame']
        world = m.world(*baked.pose(frame)) if baked else m.bind_world
        first, place = it is self.items[0], it.get('place')
        parts = []
        if place is not None:
            world = place @ world
        for i, mesh in enumerate(m.meshes):
            if first and i in self.hidden or not len(mesh.triangles):
                continue
            if not (first and i in self.forced) and not (baked.shows(mesh.group, frame) if baked else mesh.group not in m.variants if mesh.group > 62 else m.visible >> mesh.group & 1):
                continue
            mat = m.materials[mesh.material]
            alpha = baked.alpha(mat.effect_group, frame) if baked else 1.0
            if alpha < 0.01:
                continue
            pos, nrm = m.skin(mesh, world, True)
            style = baked.style(mesh, frame) if hasattr(baked, 'style') and getattr(mesh, 'cel', False) else {}
            if self.fog and mesh.group not in getattr(m, 'clear', ()):
                near, far, first, last, _ = self.fog
                away = -(pos @ self.look[2, :3] + self.look[2, 3]) * 100
                style['fog'] = np.ascontiguousarray(np.clip(first + (last - first) * np.clip(
                    (away - near) / max(far - near, 1e-3), 0, 1), 0, 1), np.float32)
            if getattr(mesh, 'seam', None) is not None and hulls is not None and alpha > .5:
                line = baked.style(mesh, frame).get('outline') if hasattr(baked, 'style') else None
                parts.append((pos, nrm, mesh, line or (1.0, 1.0), style.get('fog')))
            if getattr(mesh, 'nearer', 0):
                to = eye - pos
                pos = pos + to * (np.minimum(mesh.nearer / np.maximum(np.linalg.norm(to, axis=1), 1e-6), .5))[:, None]
            pos = np.ascontiguousarray(pos, np.float32)
            blend = mat.blend
            if alpha < 0.99 and blend in ('opaque', 'clip'):
                blend = 'alpha'
            swaps = baked.active_swaps(frame) if baked else 0
            scroll = baked.scroll(mat.uv_animation, frame) if baked else None
            (opaque if blend in ('opaque', 'clip') else blended).append(
                (pos, nrm, mesh, mat, it['tex'].get(m.texture_of(mesh.material, swaps), 0),
                 scroll or m.uv_offset(mesh.material, self.time), blend, alpha, style))
        if parts:
            normals = np.zeros((m.seam_count, 3))
            places = np.concatenate([q.seam for _, _, q, *_ in parts])
            for axis in range(3):
                normals[:, axis] = np.bincount(places, np.concatenate([n[:, axis] for _, n, *_ in parts]), m.seam_count)
            normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-6)[:, None]
            # as in the game: 0.3 of the width at a distance of 10, 1.2 at 800, and nothing counts as nearer than 200
            far = float(np.linalg.norm(np.concatenate([p for p, *_ in parts]).mean(0) - eye)) * 100
            thick = .3 + .9 * (min(max(far, 200), 800) - 10) / 790
            hulls.extend((p, normals[q.seam], q, min(o, 1), w * thick * .01, fog) for p, _, q, (o, w), fog in parts if o > .01)
        if self.show_bones:
            seg = [world[j][:3, 3] for i, p in enumerate(m.parents) if p >= 0 for j in (p, i)]
            if seg:
                overlay.append(np.ascontiguousarray(seg, np.float32))

    def _outline(self, eye, pixels, pos, nrm, mesh, opacity, width, fog=None):
        """The back faces of the mesh, made bigger. The line gets clearer instead of thinner than one pixel."""
        width *= mesh.outline[0]
        far = float(np.linalg.norm(pos.mean(0) - eye))
        size = width * pixels / max(far, 1e-6)
        if size < 1:
            opacity, width = opacity * size, width / max(size, 1e-6)
        if opacity < .02:
            return
        p = np.ascontiguousarray(pos + nrm * width, np.float32)
        self._mist(fog)
        gl.glEnable(BLEND)
        gl.glBlendFunc(0x0302, 0x0303)
        gl.glDisable(ALPHA_TEST)
        gl.glDisable(TEX2D)
        gl.glDisableClientState(T_ARRAY)
        gl.glDisableClientState(C_ARRAY)
        gl.glEnable(0x0B44)
        gl.glCullFace(0x0404)
        gl.glColor4ub(*mesh.outline[1], int(255 * opacity))
        gl.glVertexPointer(3, FLOAT, 0, _ptr(p))
        gl.glDrawElements(4, mesh.triangles.size, UINT, _ptr(mesh.triangles))
        gl.glCullFace(0x0405)
        (gl.glEnable if self.cull else gl.glDisable)(0x0B44)

    def _shadow(self, view, nrm, mesh, style):
        """Second pass of the cel shade: the angle to the light picks a color of the ramp, that has a hard edge."""
        layers = style.get('cel', ((.4, .3, None, 2),))
        light = style.get('light')
        if light is None:  # from the side of the camera, to see the shape
            light = view[0] * .55 + view[1] * .6 + view[2] * .55
        light = light / max(float(np.linalg.norm(light)), 1e-9)
        away = np.maximum(-(nrm @ light), 0)
        gl.glEnable(BLEND)
        gl.glDisable(ALPHA_TEST)
        gl.glEnable(TEX2D)
        gl.glEnableClientState(T_ARRAY)
        gl.glDisableClientState(C_ARRAY)
        gl.glDepthFunc(0x0202)
        gl.glDepthMask(0)
        for strength, size, ramp, blend in layers:
            if blend == 2 and not self.ctx.has_blend_equation:
                continue
            uv = np.zeros((len(nrm), 2), np.float32)
            uv[:, 0] = away + size
            gl.glBindTexture(TEX2D, self._ramp(ramp))
            gl.glTexCoordPointer(2, FLOAT, 0, _ptr(uv))
            gl.glColor4f(1, 1, 1, min(strength, 1))
            gl.glBlendFunc(0x0302, 1 if blend else 0x0303)
            self._mist(style.get('fog'), blend)
            if blend == 2:
                self.ctx.ext('glBlendEquation', _u)(0x800B)
            gl.glDrawElements(4, mesh.triangles.size, UINT, _ptr(mesh.triangles))
            if blend == 2:
                self.ctx.ext('glBlendEquation', _u)(0x8006)
        gl.glDepthMask(1)
        gl.glDepthFunc(0x0201)

    def _ramp(self, colors):
        if colors not in self.ramps:
            if colors is None:  # the one of the fights
                a = np.full((1, 64, 4), 255, np.uint8)
                a[:, :31, 3] = 0
            else:
                a = np.frombuffer(colors, np.uint8).reshape(1, -1, 4).copy()
            self.ramps[colors] = self._upload(Image.fromarray(a, 'RGBA'))
            for k, v in ((0x2801, 0x2600), (0x2800, 0x2600), (0x2802, 0x812F), (0x2803, 0x812F)):
                gl.glTexParameteri(TEX2D, k, v)
        return self.ramps[colors]

    def _mesh(self, view, pos, nrm, mesh, mat, tex, scroll, blend, alpha=1.0, style=()):
        if blend in ('opaque', 'clip'):
            gl.glDisable(BLEND)
        else:
            gl.glBlendFunc(*((0x0307, 0) if blend == 'negative' else (0x0302, 0x0303 if blend == 'alpha' else 1)))
            if self.ctx.has_blend_equation:
                self.ctx.ext('glBlendEquation', _u)(0x800B if blend == 'sub' else 0x8006)
        (gl.glEnable if blend == 'clip' else gl.glDisable)(ALPHA_TEST)
        gl.glAlphaFunc(0x0204, 0.5)
        self._mist(style.get('fog') if style and blend != 'negative' else None, blend not in ('opaque', 'clip', 'alpha'))
        gl.glVertexPointer(3, FLOAT, 0, _ptr(pos))
        keep = []
        if tex and self.show_texture:
            gl.glEnable(TEX2D)
            gl.glBindTexture(TEX2D, tex)
            uv = mesh.uv
            if mat.features & (PROJECTION | ENVIRONMENT) and nrm is not None:
                n = nrm @ view.T  # the texture is looked up by the direction of the surface
                uv = np.stack([n[:, 0] * .5 + .5, .5 - n[:, 1] * .5], 1)
            if scroll:
                uv = uv + scroll if len(scroll) == 2 else uv * scroll[:2] + scroll[2:]
            uv = np.ascontiguousarray(uv, np.float32)
            keep.append(uv)
            gl.glEnableClientState(T_ARRAY)
            gl.glTexCoordPointer(2, FLOAT, 0, _ptr(uv))
        else:
            gl.glDisable(TEX2D)
            gl.glDisableClientState(T_ARRAY)
        shade = None
        cel = self.cel and getattr(mesh, 'cel', False) and nrm is not None and not self.wireframe and blend in ('opaque', 'clip')
        if cel:
            shade = np.broadcast_to(style.get('ambient', np.ones(3)), (len(pos), 3))
        elif mat.features & LIT and nrm is not None and self.shaded:
            # soft light next to the camera; the real one is set by each stage
            shade = (0.72 + 0.28 * np.clip(nrm @ (view[2] * .8 + view[1] * .6), 0, 1))[:, None]
        if mesh.color is not None or shade is not None:
            c = mesh.color if mesh.color is not None else np.tile(mat.ambient if not mat.features & LIT
                                                                 else mat.diffuse, (len(pos), 1))
            if shade is not None:
                c = np.concatenate([c[:, :3] * shade, c[:, 3:]], 1)
            if alpha < 0.99:
                c = np.concatenate([c[:, :3], c[:, 3:] * alpha], 1)
            c = np.ascontiguousarray(c, np.uint8)
            keep.append(c)
            gl.glEnableClientState(C_ARRAY)
            gl.glColorPointer(4, UBYTE, 0, _ptr(c))
        else:
            gl.glDisableClientState(C_ARRAY)
            outline = mat.effect_group == 1 and mat.texture < 0
            r, g, b, a = (0, 0, 0, 255) if outline else mat.ambient
            gl.glColor4ub(r, g, b, int(a * alpha))
        t = mesh.triangles
        if self.cull and getattr(mesh, 'two_sided', False):
            gl.glDisable(0x0B44)
        gl.glDrawElements(4, t.size, UINT, _ptr(t))
        if self.cull:
            gl.glEnable(0x0B44)
        if cel:
            self._shadow(view, nrm, mesh, style)

    def _mist(self, amount, dark=False):
        """Fog of the next mesh, the amount in each vertex. What is added to the picture gets darker instead."""
        if amount is None:
            if self.ctx.has_effects:
                gl.glDisable(0x0B60)
                gl.glDisableClientState(0x8457)
            return
        color = np.float32([0, 0, 0, 1] if dark else [*(x / 255 for x in self.fog[4]), 1])
        gl.glEnable(0x0B60)
        gl.glFogi(0x0B65, 0x2601)
        gl.glFogi(0x8450, 0x8451)
        gl.glFogf(0x0B63, 0)
        gl.glFogf(0x0B64, 1)
        gl.glFogfv(0x0B66, _ptr(color))
        gl.glEnableClientState(0x8457)
        self.ctx.ext('glFogCoordPointer', _u, _i, _p)(FLOAT, 0, _ptr(amount))

    # -- over the picture, as the console does it

    def _buffer(self, w, h):
        if (w, h) not in self.buffers:
            if len(self.buffers) > 6:  # the window changed its size
                self._free_buffers()
            t, b, old = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_int()
            gl.glGetIntegerv(0x8CA6, ctypes.byref(old))
            gl.glGenTextures(1, ctypes.byref(t))
            gl.glBindTexture(TEX2D, t.value)
            gl.glTexImage2D(TEX2D, 0, 0x8058, w, h, 0, RGBA, UBYTE, None)
            for k, v in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)):
                gl.glTexParameteri(TEX2D, k, v)
            self.ctx.ext('glGenFramebuffers', _i, _p)(1, ctypes.byref(b))
            bind = self.ctx.ext('glBindFramebuffer', _u, _u)
            bind(0x8D40, b.value)
            self.ctx.ext('glFramebufferTexture2D', _u, _u, _u, _u, _i)(0x8D40, 0x8CE0, TEX2D, t.value, 0)
            bind(0x8D40, old.value)
            self.buffers[w, h] = t.value, b.value
        return self.buffers[w, h]

    def _free_buffers(self):
        for t, b in self.buffers.values():
            gl.glDeleteTextures(1, ctypes.byref(ctypes.c_uint(t)))
            self.ctx.ext('glDeleteFramebuffers', _i, _p)(1, ctypes.byref(ctypes.c_uint(b)))
        self.buffers = {}

    def _blend(self, mode, source=0x0302):
        """0: over the picture, 1: added, 2: taken away."""
        gl.glBlendFunc(source, 1 if mode else 0x0303)
        self.ctx.ext('glBlendEquation', _u)(0x800B if mode == 2 else 0x8006)

    def _strip(self, points, colors=None, uv=None, z=0.0):
        p = np.column_stack([np.asarray(points, np.float32), np.full(len(points), z, np.float32)])
        p = np.ascontiguousarray(p, np.float32)
        gl.glVertexPointer(3, FLOAT, 0, _ptr(p))
        if colors is not None:
            colors = np.ascontiguousarray(colors, np.uint8)
            gl.glEnableClientState(C_ARRAY)
            gl.glColorPointer(4, UBYTE, 0, _ptr(colors))
        if uv is not None:
            gl.glEnableClientState(T_ARRAY)
            gl.glTexCoordPointer(2, FLOAT, 0, _ptr(uv))
        gl.glDrawArrays(5, 0, len(p))
        gl.glDisableClientState(C_ARRAY)
        gl.glDisableClientState(T_ARRAY)

    _QUAD = np.float32([[-1, -1], [1, -1], [-1, 1], [1, 1]])
    _UV = np.float32([[0, 0], [1, 0], [0, 1], [1, 1]])

    def _screen(self, steps, proj, x, y, w, h):
        gl.glMatrixMode(0x1700)
        gl.glLoadIdentity()
        gl.glMatrixMode(0x1701)
        gl.glLoadIdentity()
        gl.glDisable(DEPTH_TEST)
        gl.glDepthMask(0)
        gl.glEnable(BLEND)
        for _, kind, mode, *data in steps:
            if kind == 'shape':
                self._blend(mode)
                for points, colors in data[0]:
                    p = np.asarray(points, np.float32) / [256, -192] + [-1, 1]
                    self._strip(p, colors)
            elif kind == 'tone':
                self._tone(*data)
            else:
                self._glow(mode, *data, proj, x, y, w, h)
        gl.glColor4f(1, 1, 1, 1)
        self._blend(0)
        gl.glDepthMask(1)
        gl.glEnable(DEPTH_TEST)
        gl.glDepthFunc(0x0201)

    def _tone(self, box, first, gain, last):
        """(picture + first) * gain + last, for each color."""
        x, y, w, h = box
        p = np.float32([[x, y], [x + w, y], [x, y + h], [x + w, y + h]]) / [256, -192] + [-1, 1]
        for values, scale in ((first, False), (np.array(gain) - 1, True), (last, False)):
            for sign in (1, -1):
                v = np.clip(np.array(values) * sign, 0, 1)
                if v.any():
                    self._blend(1 if sign > 0 else 2, 0x0306 if scale else 1)
                    gl.glColor4f(*map(float, v), 1)
                    self._strip(p)

    def _glow(self, mode, color, amount, add, far, proj, x, y, w, h):
        """The picture in 256, 128 and 64 dots, each one mixed with the smaller one moved to four places. What is left
        after taking 'amount' of a color goes over the picture, only on what is behind 'far'."""
        old = ctypes.c_int()
        gl.glGetIntegerv(0x8CA6, ctypes.byref(old))
        bind = self.ctx.ext('glBindFramebuffer', _u, _u)
        whole = self._buffer(w, h)
        levels = [(s, *self._buffer(s, s)) for s in (256, 128, 64)]
        gl.glEnable(TEX2D)
        gl.glBindTexture(TEX2D, whole[0])
        gl.glCopyTexSubImage2D(TEX2D, 0, 0, 0, x, y, w, h)
        gl.glColor4f(1, 1, 1, 1)
        gl.glDisable(BLEND)
        source = whole[0]
        for size, texture, buffer in levels:
            bind(0x8D40, buffer)
            gl.glViewport(0, 0, size, size)
            gl.glBindTexture(TEX2D, source)
            self._strip(self._QUAD, uv=self._UV)
            source = texture
        gl.glEnable(BLEND)
        self._blend(0)
        for (size, _, buffer), (_, source, _) in ((levels[1], levels[2]), (levels[0], levels[1])):
            bind(0x8D40, buffer)
            gl.glViewport(0, 0, size, size)
            gl.glBindTexture(TEX2D, source)
            for (dx, dy), a in zip(((0, 0), (2, 0), (0, 2), (2, 2)), (64, 42, 32, 25)):
                gl.glColor4f(1, 1, 1, a / 128)
                self._strip(self._QUAD + np.float32([dx, -dy]) * 2 / size, uv=self._UV)
        gl.glDisable(TEX2D)
        if round(abs(amount) * 255):
            self._blend(1 if amount > 0 else 2, 1)
            gl.glColor4f(*(min((add >> s & 255) / 255 * min(abs(amount), 1) * 255 / 128, 1) for s in (0, 8, 16)), 1)
            self._strip(self._QUAD)
        bind(0x8D40, old.value)
        gl.glViewport(x, y, w, h)
        gl.glEnable(TEX2D)
        gl.glBindTexture(TEX2D, levels[0][1])
        rgb, alpha = [(color >> s & 255) / 128 for s in (0, 8, 16)], (color >> 24) / 128
        # these colors go up to 2, more than the ones of a vertex
        self._blend(mode, 1 if mode else 0x0302)
        scale = 4 if mode else 2
        k = alpha / scale if mode else 1 / scale
        for name, v in ((0x2200, 0x8570), (0x8571, 0x2100), (0x8573, scale)):
            gl.glTexEnvi(0x2300, name, v)
        gl.glTexEnvi(0x2300, 0x8572, 0x1E01)  # the opacity is only the one of the color
        gl.glTexEnvi(0x2300, 0x8588, 0x8577)
        gl.glColor4f(*(min(c * k, 1) for c in rgb), min(alpha, 1))
        z = 0.0
        if far:
            d = abs(far) * .01
            z = float(np.clip((proj[2, 2] * -d + proj[2, 3]) / d, -1, 1))
            gl.glEnable(DEPTH_TEST)
            gl.glDepthFunc(0x0203)
        self._strip(self._QUAD, uv=self._UV, z=z)
        gl.glDisable(DEPTH_TEST)
        gl.glTexEnvi(0x2300, 0x8573, 1)
        gl.glTexEnvi(0x2300, 0x2200, 0x2100)
        gl.glDisable(TEX2D)

    def _grid(self):
        r = 10.0 ** math.floor(math.log10(max(self.camera.radius, 0.01) * 2))
        k = np.arange(-10, 11) * r
        e = 10 * r
        lines = [p for x in k for p in ((x, 0, -e), (x, 0, e), (-e, 0, x), (e, 0, x))]
        a = np.ascontiguousarray(lines, np.float32)
        gl.glDisable(TEX2D)
        gl.glDisableClientState(T_ARRAY)
        gl.glDisableClientState(C_ARRAY)
        gl.glVertexPointer(3, FLOAT, 0, _ptr(a))
        gl.glColor4f(1, 1, 1, 0.09)
        gl.glDrawArrays(1, 0, len(a))

    def render(self, w, h):
        self.ctx.current()
        self.draw(w, h)
        self.ctx.swap()

    def snapshot(self, w, h):
        """Render to an off-screen buffer and return a PIL image."""
        c = self.ctx
        c.current()
        ids = (ctypes.c_uint * 3)()
        c.ext('glGenFramebuffers', _i, _p)(1, ctypes.byref(ids, 0))
        c.ext('glGenRenderbuffers', _i, _p)(2, ctypes.byref(ids, 4))
        bind = c.ext('glBindFramebuffer', _u, _u)
        bind(0x8D40, ids[0])
        for i, fmt, at in ((1, 0x8058, 0x8CE0), (2, 0x81A6, 0x8D00)):
            c.ext('glBindRenderbuffer', _u, _u)(0x8D41, ids[i])
            c.ext('glRenderbufferStorage', _u, _u, _i, _i)(0x8D41, fmt, w, h)
            c.ext('glFramebufferRenderbuffer', _u, _u, _u, _u)(0x8D40, at, 0x8D41, ids[i])
        try:
            self.draw(w, h)
            gl.glFinish()
            a = np.empty((h, w, 4), np.uint8)
            gl.glPixelStorei(0x0D05, 1)
            gl.glReadPixels(0, 0, w, h, RGBA, UBYTE, _ptr(a))
        finally:
            bind(0x8D40, 0)
            c.ext('glDeleteRenderbuffers', _i, _p)(2, ctypes.byref(ids, 4))
            c.ext('glDeleteFramebuffers', _i, _p)(1, ctypes.byref(ids, 0))
        return Image.fromarray(a[::-1, :, :3].copy(), 'RGB')
