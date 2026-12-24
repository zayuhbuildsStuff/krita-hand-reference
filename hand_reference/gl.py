# SPDX-License-Identifier: GPL-3.0-or-later
"""Small OpenGL loader.

Krita on Windows draws through ANGLE (OpenGL ES), which PyQt's own OpenGL
function classes do not support. So the few functions we need are fetched
from the current context by name.
"""
import ctypes as C

_int, _uint, _float, _ptr, _str = C.c_int, C.c_uint, C.c_float, C.c_void_p, C.c_char_p
_size, _ubyte = C.c_ssize_t, C.c_ubyte

_SIGNATURES = {
    'glActiveTexture': (None, _uint),
    'glAttachShader': (None, _uint, _uint),
    'glBindAttribLocation': (None, _uint, _uint, _str),
    'glBindBuffer': (None, _uint, _uint),
    'glBindFramebuffer': (None, _uint, _uint),
    'glBindTexture': (None, _uint, _uint),
    'glBindVertexArray': (None, _uint),
    'glBufferData': (None, _uint, _size, _ptr, _uint),
    'glCheckFramebufferStatus': (_uint, _uint),
    'glClear': (None, _uint),
    'glClearColor': (None, _float, _float, _float, _float),
    'glCompileShader': (None, _uint),
    'glCreateProgram': (_uint,),
    'glCreateShader': (_uint, _uint),
    'glDeleteFramebuffers': (None, _int, _ptr),
    'glDeleteTextures': (None, _int, _ptr),
    'glDisable': (None, _uint),
    'glDrawArrays': (None, _uint, _int, _int),
    'glDrawBuffers': (None, _int, _ptr),
    'glDrawElements': (None, _uint, _int, _uint, _ptr),
    'glEnable': (None, _uint),
    'glEnableVertexAttribArray': (None, _uint),
    'glFramebufferTexture2D': (None, _uint, _uint, _uint, _uint, _int),
    'glGenBuffers': (None, _int, _ptr),
    'glGenFramebuffers': (None, _int, _ptr),
    'glGenTextures': (None, _int, _ptr),
    'glGenVertexArrays': (None, _int, _ptr),
    'glGetIntegerv': (None, _uint, _ptr),
    'glGetProgramInfoLog': (None, _uint, _int, _ptr, _ptr),
    'glGetProgramiv': (None, _uint, _uint, _ptr),
    'glGetShaderInfoLog': (None, _uint, _int, _ptr, _ptr),
    'glGetShaderiv': (None, _uint, _uint, _ptr),
    'glGetUniformLocation': (_int, _uint, _str),
    'glLinkProgram': (None, _uint),
    'glPixelStorei': (None, _uint, _int),
    'glReadBuffer': (None, _uint),
    'glReadPixels': (None, _int, _int, _int, _int, _uint, _uint, _ptr),
    'glShaderSource': (None, _uint, _int, _ptr, _ptr),
    'glTexImage2D': (None, _uint, _int, _int, _int, _int, _int, _uint, _uint, _ptr),
    'glTexParameteri': (None, _uint, _uint, _int),
    'glUniform1f': (None, _int, _float),
    'glUniform1fv': (None, _int, _int, C.c_void_p),
    'glUniform1i': (None, _int, _int),
    'glUniform2f': (None, _int, _float, _float),
    'glUniform3f': (None, _int, _float, _float, _float),
    'glUniformMatrix4fv': (None, _int, _int, _ubyte, _ptr),
    'glUseProgram': (None, _uint),
    'glVertexAttribPointer': (None, _uint, _int, _uint, _ubyte, _int, _ptr),
    'glViewport': (None, _int, _int, _int, _int),
}

TRIANGLES, FLOAT, UBYTE, UINT = 0x4, 0x1406, 0x1401, 0x1405
DEPTH_TEST = 0x0B71
COLOR_BIT, DEPTH_BIT = 0x4000, 0x100
ARRAY_BUFFER, ELEMENT_BUFFER, STATIC_DRAW = 0x8892, 0x8893, 0x88E4
FRAMEBUFFER, FRAMEBUFFER_OK, COLOR0, DEPTH_ATTACHMENT = 0x8D40, 0x8CD5, 0x8CE0, 0x8D00
TEXTURE_2D, TEXTURE0, RGBA, RGBA8 = 0x0DE1, 0x84C0, 0x1908, 0x8058
DEPTH_COMPONENT, DEPTH24 = 0x1902, 0x81A6
NEAREST, LINEAR = 0x2600, 0x2601
MAX_TEXTURE_SIZE = 0x0D33


class GL:
    """The functions above, bound to the context that is current now."""

    def __init__(self, context):
        for name, (result, *args) in _SIGNATURES.items():
            address = context.getProcAddress(name.encode())
            if not address:
                raise RuntimeError('OpenGL function missing: ' + name)
            setattr(self, name[2:], C.CFUNCTYPE(result, *args)(int(address)))
        self.es = context.isOpenGLES()

    def new(self, kind):
        """new('Textures') -> one fresh id."""
        value = _uint()
        getattr(self, 'Gen' + kind)(1, C.byref(value))
        return value.value

    def delete(self, kind, ids):
        if ids:
            getattr(self, 'Delete' + kind)(len(ids), (_uint * len(ids))(*ids))

    def integer(self, name):
        value = _int()
        self.GetIntegerv(name, C.byref(value))
        return value.value

    def program(self, vertex, fragment, attributes=()):
        if self.es:
            header = ('#version 300 es\nprecision highp float;\nprecision highp int;\n'
                      'precision highp sampler2DShadow;\n')
        else:
            header = '#version 330\n'
        program = self.CreateProgram()
        for kind, source in ((0x8B31, vertex), (0x8B30, fragment)):
            shader = self.CreateShader(kind)
            text = C.c_char_p((header + source).encode())
            self.ShaderSource(shader, 1, C.byref(text), None)
            self.CompileShader(shader)
            self._check(shader, 0x8B81, self.GetShaderiv, self.GetShaderInfoLog)
            self.AttachShader(program, shader)
        for index, name in enumerate(attributes):
            self.BindAttribLocation(program, index, name.encode())
        self.LinkProgram(program)
        self._check(program, 0x8B82, self.GetProgramiv, self.GetProgramInfoLog)
        return program

    def _check(self, thing, status, get, get_log):
        ok = _int()
        get(thing, status, C.byref(ok))
        if not ok.value:
            log = C.create_string_buffer(4000)
            get_log(thing, 4000, None, log)
            raise RuntimeError('Shader error: ' + log.value.decode(errors='replace'))
