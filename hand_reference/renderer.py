# SPDX-License-Identifier: GPL-3.0-or-later
"""Draws the hand on the graphics card, off screen, into a QImage.

The panel preview and the layers sent to the canvas use the same code, so
what you see is what you get.
"""
import ctypes as C
from functools import cached_property
from math import radians, tan

from . import gl as g
from . import matrix as mx
from .hand_model import HandModel, finger_bones
from .qt import QImage, QOffscreenSurface, QOpenGLContext, QSurfaceFormat

SHADOW_SIZE = 2048

SOFT, TONES_2, TONES_3, LINES = range(4)              # styles
WHOLE, COLOR_PART, SHADOW_PART, LINE_PART = range(4)  # what to draw of it

_VERTEX = '''
in vec3 position; in vec3 normal; in vec4 bones; in vec4 weights; in vec3 form;
uniform mat4 skin[25]; uniform mat4 view; uniform mat4 projection; uniform mat4 light;
uniform vec2 picked;
out vec3 v_normal; out vec3 v_position; out vec4 v_light; out vec3 v_skin; out float v_picked; out vec3 v_form; out float v_group;
void main() {
    v_skin = position;
    v_picked = 0.0;
    for (int i = 0; i < 4; i++)
        if (bones[i] >= picked.x && bones[i] <= picked.y) v_picked += weights[i];
    mat4 m = skin[int(bones.x)] * weights.x + skin[int(bones.y)] * weights.y
           + skin[int(bones.z)] * weights.z + skin[int(bones.w)] * weights.w;
    vec4 p = view * m * vec4(position, 1.0);
    v_normal = mat3(view) * mat3(m) * normal;
    v_form = mat3(view) * mat3(m) * form;
    v_group = form.x;
    v_position = p.xyz;
    v_light = light * vec4(p.xyz + normalize(v_normal) * 0.012, 1.0);
    gl_Position = projection * p;
}'''

_SHADOW_FRAGMENT = 'void main() {}'

_FRAGMENT = '''
in vec3 v_normal; in vec3 v_position; in vec4 v_light; in vec3 v_skin; in float v_picked; in vec3 v_form; in float v_group;
uniform mat4 joints[14]; uniform float bends[14]; uniform int details; uniform float line_width;
uniform sampler2DShadow shadow_map;
uniform vec3 light_direction; uniform vec3 skin_color; uniform vec3 pick_color; uniform int style; uniform int part;
uniform vec2 depth_range;
layout(location = 0) out vec4 out_color;
layout(location = 1) out vec4 out_normal;
layout(location = 2) out vec4 out_depth;

float unshadowed(vec3 n) {
    vec3 p = v_light.xyz * 0.5 + 0.5;
    float bias = mix(0.006, 0.0012, clamp(dot(n, light_direction), 0.0, 1.0));
    float sum = 0.0;
    for (int x = -2; x <= 2; x++) for (int y = -2; y <= 2; y++)
        sum += texture(shadow_map, vec3(p.xy + vec2(x, y) * 1.4 / 2048.0, p.z - bias));
    return sum / 25.0;
}

// Nails and creases are painted on by position, in the space of each joint.
// There, -z points to the fingertip and +y is the back of the finger.
const vec3 NAILS[5] = vec3[5](   // half width, center, half length
    vec3(0.037, -0.082, 0.046), vec3(0.026, -0.080, 0.037), vec3(0.027, -0.087, 0.039),
    vec3(0.026, -0.083, 0.037), vec3(0.021, -0.076, 0.031));
%PALM%
const int FINGER[14] = int[14](0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4);
const int PART[14] = int[14](1, 2, 0, 1, 2, 0, 1, 2, 0, 1, 2, 0, 1, 2);

float stroke(float away, float pixel, float strength) {
    // A line of steady thickness on screen that thins out at its ends.
    float pixels = away / max(pixel, 1e-6);
    float width = max(line_width, 1.0) * strength;
    return (1.0 - smoothstep(width - 0.7, width + 0.7, pixels)) * smoothstep(0.0, 0.35, strength);
}

void find_details(out float nail, out float line, out float fold, out float blush, out float bump) {
    bump = 0.0; nail = 0.0; line = 0.0; fold = 0.0; blush = 0.0;
    float pixel = 0.7 * (length(dFdx(v_skin)) + length(dFdy(v_skin)));
    if (details == 0) { nail = v_group; return; }
    for (int i = 0; i < 14; i++) {
        vec3 p = (joints[i] * vec4(v_skin, 1.0)).xyz;
        float wide = i < 2 ? 0.062 : 0.045;
        int finger = FINGER[i], part = PART[i];
        bool inside = length(p.xy) < wide * 1.5 && p.z < 0.06 && p.z > -0.17;
        float across = clamp(1.0 - abs(p.x) / (wide * 0.92), 0.0, 1.0);
        // The crease at the bottom of a finger sits past the knuckle, where the fingers part.
        float z = p.z + (part == 0 ? 0.125 : part == 1 && i > 1 ? 0.0 : -0.004);
        z += p.x * p.x * 3.0;
        float away = abs(z);
        float s = stroke(away, fwidth(z), across * (part == 0 ? 1.0 : 0.8));
        if (inside && p.y < 0.0) {
            line = max(line, s);
            fold = max(fold, exp(-away * away / 0.00006) * smoothstep(0.0, 0.4, across));
        }
        if (p.y > 0.0) {
            // Wrinkles on the back of each joint. They stretch flat when the finger bends.
            float flat_back = i == 0 ? 0.0 : 1.0 - smoothstep(20.0, 65.0, bends[i]);
            float side = clamp(1.0 - abs(p.x) / (wide * 0.62), 0.0, 1.0);
            int count = part == 0 ? 0 : part == 1 && i > 1 ? 3 : 2;
            for (int k = 0; k < count; k++) {
                float at = (float(k) - float(count - 1) * 0.5);
                float gap = p.z - 0.004 - at * 0.015 * (1.0 + at * at * p.x * p.x * 90.0) - (count == 2 ? p.x * p.x * 3.0 : 0.0);
                if (inside && side > 0.0) {
                    line = max(line, stroke(abs(gap), pixel, side * flat_back * (k == 1 ? 0.75 : 0.6)));
                    fold = max(fold, exp(-gap * gap / 0.000022) * smoothstep(0.0, 0.5, side) * flat_back * 0.55);
                }
            }
            if (part == 0 && length(p) < 0.4) {
                // The knuckle, and the tendon that runs from it to the wrist.
                float top = smoothstep(0.0, 0.03, p.y);
                bump += 0.017 * top * exp(-dot(p.xz, p.xz) / 0.0019);
                float reach = smoothstep(-0.01, 0.10, p.z) * (1.0 - smoothstep(0.08, 0.34, p.z));
                bump += 0.0050 * top * exp(-p.x * p.x / 0.00042) * reach;
                // Lines only hint at the knuckle with a short arc.
                float r = length(vec2(p.x, p.z * 1.1));
                float arc = clamp(1.0 - abs(p.x) / 0.036, 0.0, 1.0) * step(p.z, 0.0);
                if (length(p) < 0.12) line = max(line, stroke(abs(r - 0.040), pixel, arc * 0.8 * (1.0 - smoothstep(35.0, 70.0, bends[i]))));
            }
        }
        if (inside && p.y > 0.0) blush = max(blush, exp(-p.z * p.z / 0.0009) * 0.8 * (1.0 - smoothstep(wide * 0.7, wide * 1.45, length(p.xy))));
        if (part == 2) {
            if (inside) blush = max(blush, smoothstep(-0.05, -0.13, p.z));
            vec3 shape = NAILS[finger];
            vec2 q = vec2(abs(p.x) / shape.x, (p.z - shape.y) / shape.z);
            float power = q.y > 0.0 ? 2.3 : 3.2;
            float d = pow(q.x, power) + pow(abs(q.y), power);
            if (p.y > shape.x * 0.28 && inside) nail = max(nail, 1.0 - smoothstep(0.94, 1.06, d));
        }
    }
    bool palm = v_skin.y < -0.07 && v_skin.z < -0.06 && v_skin.z > -0.56;
    for (int c = 0; c < 3; c++) {
        float away = 1.0, along = 0.0;
        for (int i = 0; i < 12; i++) {
            vec2 a = PALM[c * 13 + i], b = PALM[c * 13 + i + 1];
            float t = clamp(dot(v_skin.xz - a, b - a) / dot(b - a, b - a), 0.0, 1.0);
            float d = distance(v_skin.xz, mix(a, b, t));
            if (d < away) { away = d; along = (float(i) + t) / 12.0; }
        }
        float strength = pow(max(sin(along * 3.14159), 0.0), 0.6) * 0.95;
        float s = stroke(away, pixel, strength);
        if (palm) {
            line = max(line, s);
            fold = max(fold, exp(-away * away / 0.00007) * strength);
        }
    }
}

vec3 bumped(vec3 n, float height) {
    vec3 dx = dFdx(v_position), dy = dFdy(v_position);
    vec3 a = cross(dy, n), b = cross(n, dx);
    float size = dot(dx, a);
    vec3 slope = sign(size) * (dFdx(height) * a + dFdy(height) * b);
    return normalize(max(abs(size), 1e-12) * n - slope);
}

void main() {
    vec3 n = normalize(v_normal);
    float nail, crease_line, fold, blush, bump;
    find_details(nail, crease_line, fold, blush, bump);
    vec3 surface = n;
    if (style == 0) n = bumped(n, bump);
    else if (details == 1) n = normalize(v_form);
    vec3 to_eye = normalize(-v_position);
    float facing = dot(n, light_direction);
    float open = unshadowed(surface);
    float lit = min(smoothstep(-0.05, 0.05, facing), open);
    float edge_id = nail;      // the line pass draws a line where this changes
    if (details == 0) nail = 0.0;
    vec3 base = mix(skin_color, mix(skin_color, vec3(1.0, 0.87, 0.85), 0.42), nail);
    vec3 color = base;
    float alpha = 1.0;
    // Shadows on skin turn a little redder. Grey clay stays grey.
    float alive = smoothstep(0.02, 0.15, skin_color.r - skin_color.b);
    vec3 deeper = mix(vec3(0.58), vec3(0.73, 0.57, 0.50), alive);
    vec3 dark = base * deeper;
    if (style == 0) {
        base *= mix(vec3(1.0), vec3(1.0, 0.91, 0.90), blush * alive * (1.0 - nail));
        base *= mix(vec3(1.0), vec3(0.86, 0.70, 0.68), fold * 0.75);
        dark = base * deeper;
        float soft = smoothstep(-0.25, 0.95, facing);
        float light = soft * mix(0.12, 1.0, open);
        float sky = 0.5 + 0.5 * n.y;
        vec3 shade = dark * mix(0.72, 1.12, sky);
        color = mix(shade, base * 1.07, light);
        float edge = exp(-pow((facing - 0.08) * 5.0, 2.0)) * mix(0.35, 1.0, open);
        color += vec3(0.11, 0.012, 0.0) * edge * alive * base.r;
        vec3 h = normalize(light_direction + to_eye);
        float shine = pow(max(dot(n, h), 0.0), mix(26.0, 60.0, nail));
        color += vec3(mix(0.10, 0.30, nail)) * shine * open;
        color *= mix(0.80, 1.0, smoothstep(0.0, 0.45, dot(n, to_eye)));
        color *= 1.0 - 0.16 * nail * smoothstep(0.55, 0.0, nail);
    } else if (style == 3) {
        color = vec3(0.98);
    } else {
        // Flat color first, then the shaded parts on top of it. As layers, the
        // shadow multiplies the flat color, which gives exactly the same picture.
        vec3 flat_color = style == 2 ? min(base * 1.04, vec3(1.0)) : base;
        float in_light = smoothstep(0.35, 0.65, lit);
        vec3 shaded = dark;
        float cover = 1.0 - in_light;
        if (style == 2) {
            shaded = mix(dark, mix(dark, base, 0.55), in_light);
            cover = 1.0 - smoothstep(0.35, 0.65, min(smoothstep(0.50, 0.58, facing), open));
        }
        color = part == 1 ? flat_color : mix(flat_color, shaded, cover);
        if (part == 2) {
            color = shaded / flat_color;
            alpha = cover;
        }
    }
    color = mix(color, pick_color, smoothstep(0.35, 0.65, v_picked) * 0.07);
    out_color = vec4(clamp(color, 0.0, 1.0) * alpha, alpha);
    out_normal = vec4(surface * 0.5 + 0.5, crease_line);
    float d = clamp((-v_position.z - depth_range.x) / (depth_range.y - depth_range.x), 0.0, 1.0) * 255.0;
    out_depth = vec4(floor(d) / 255.0, fract(d), edge_id, v_picked > 0.5 ? 0.75 : 1.0);
}'''


def _palm_lines():
    """The three big palm lines as smooth curves, written out for the shader."""
    curves = (((-.155, -.42), (.04, -.38), (.035, -.20), (-.035, -.09)),
              ((-.155, -.422), (-.04, -.44), (.09, -.36), (.150, -.245)),
              ((.235, -.355), (.12, -.44), (-.03, -.42), (-.050, -.545)))
    points = []
    for a, b, c, d in curves:
        for i in range(13):
            t = i / 12
            u = 1 - t
            points.append('vec2(%.4f, %.4f)' % tuple(
                u ** 3 * a[k] + 3 * u * u * t * b[k] + 3 * u * t * t * c[k] + t ** 3 * d[k] for k in (0, 1)))
    return 'const vec2 PALM[39] = vec2[39](%s);' % ', '.join(points)


_SCREEN_VERTEX = '''
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}'''

# Adds the lines, and averages 2x2 pixels so edges come out smooth.
_FINISH_FRAGMENT = '''
uniform sampler2D colors; uniform sampler2D normals; uniform sampler2D depths;
uniform float line_width; uniform float crease; uniform float step_size; uniform int part; uniform vec3 pick_color; uniform float pick_width;
layout(location = 0) out vec4 result;

float depth_at(ivec2 p) {
    vec4 t = texelFetch(depths, p, 0);
    return t.a < 0.5 ? 2.0 : t.r + t.g / 255.0;
}
vec4 fetch_normal(ivec2 p) { return texelFetch(normals, p, 0); }

float line_at(ivec2 p, ivec2 size) {
    float center = depth_at(p);
    vec3 n = fetch_normal(p).xyz * 2.0 - 1.0;
    float found = 0.0;
    for (int i = 0; i < 8; i++) {
        float a = float(i) * 0.3926991;
        ivec2 o = ivec2(round(vec2(cos(a), sin(a)) * line_width));
        ivec2 q = clamp(p + o, ivec2(0), size - 1), r = clamp(p - o, ivec2(0), size - 1);
        float dq = depth_at(q), dr = depth_at(r);
        if ((dq > 1.5) != (dr > 1.5) || (center < 1.5 && (dq > 1.5 || dr > 1.5))) { found = 1.0; continue; }
        if (center > 1.5) continue;
        found = max(found, smoothstep(step_size, step_size * 1.6, abs(dq + dr - 2.0 * center)));
        found = max(found, 0.8 * smoothstep(0.3, 0.7, abs(texelFetch(depths, q, 0).b - texelFetch(depths, r, 0).b)));
        vec3 nq = fetch_normal(q).xyz * 2.0 - 1.0, nr = fetch_normal(r).xyz * 2.0 - 1.0;
        found = max(found, smoothstep(crease, crease + 0.12, 1.0 - dot(nq, nr)));
    }
    if (center < 1.5) found = max(found, fetch_normal(p).a * 0.85);
    return found;
}

float is_picked(ivec2 p) {
    float a = texelFetch(depths, p, 0).a;
    return a > 0.6 && a < 0.9 ? 1.0 : 0.0;
}

float pick_line_at(ivec2 p, ivec2 size) {
    float low = 1.0, high = 0.0;
    for (int i = 0; i < 16; i++) {
        float a = float(i) * 0.3926991;
        ivec2 o = ivec2(round(vec2(cos(a), sin(a)) * pick_width));
        float hit = is_picked(clamp(p + o, ivec2(0), size - 1));
        low = min(low, hit);
        high = max(high, hit);
    }
    return high - low;
}

void main() {
    ivec2 size = textureSize(colors, 0);
    ivec2 corner = ivec2(gl_FragCoord.xy) * 2;
    vec4 sum = vec4(0.0);
    for (int i = 0; i < 4; i++) {
        ivec2 p = corner + ivec2(i & 1, i >> 1);
        vec4 c = part == 3 ? vec4(0.0) : texelFetch(colors, p, 0);
        if (line_width > 0.0) {
            float ink = line_at(p, size);
            c = mix(c, vec4(0.13, 0.09, 0.10, 1.0), ink);
        }
        if (pick_width > 0.0) c = mix(c, vec4(pick_color, 1.0), pick_line_at(p, size));
        sum += c;
    }
    result = sum / 4.0;
}'''


class View:
    """Everything about how the hand is looked at."""

    def __init__(self):
        self.turn = mx.identity()
        self.tilt = 0.0                   # how much of the turn is leaning over, clockwise in degrees
        self.light = (-0.45, 0.6, 0.66)   # toward the light, as seen on screen
        self.lens = 28.0                  # degrees. Bigger = stronger foreshortening
        self.zoom = 1.0
        self.frame = None                 # fixed (center, radius), or None to fit the pose
        self.left_hand = False
        self.shapes = False
        self.style = SOFT
        self.skin = (0.95, 0.76, 0.64)
        self.picked = None                # finger name to tint
        self.pick_color = (0.25, 0.55, 0.95)

    def dump(self):
        """The choices worth keeping, as plain data."""
        return {name: getattr(self, name) for name in
                ('turn', 'tilt', 'light', 'lens', 'left_hand', 'shapes', 'style', 'skin')}

    def load(self, choices):
        self.tilt = 0.0                   # hands from older versions do not have it
        for name, value in choices.items():
            setattr(self, name, value)

    def lean(self, degrees):
        self.turn = mx.orthonormal(mx.multiply(mx.rotation('z', -degrees), self.turn))
        self.tilt = (self.tilt + degrees + 180) % 360 - 180

    def roll_over(self, right, down):
        """Turn by this many degrees, like rolling a ball under your finger."""
        step = mx.multiply(mx.rotation('x', down), mx.rotation('y', right))
        self.turn = mx.orthonormal(mx.multiply(step, self.turn))


class Renderer:
    def __init__(self):
        self._context = self._surface = None

    @cached_property
    def model(self):
        """Loaded when the panel is first shown, so it does not slow down Krita's start."""
        return HandModel()

    def render(self, view, pose, width, height, part=WHOLE, line_width=1.3, crop=None):
        """Returns a see-through QImage of the hand, or only its crop (left, top, width, height)."""
        before = QOpenGLContext.currentContext()
        surface = before.surface() if before else None
        try:
            self._start()
            return self._draw(view, pose, width, height, part, line_width, crop or (0, 0, width, height))
        finally:
            if self._context:
                self._context.doneCurrent()
            if before:
                before.makeCurrent(surface)

    def close(self):
        """Let go of the graphics card before Krita shuts down."""
        self._context = self._surface = None

    def _start(self):
        if self._context:
            if not self._context.makeCurrent(self._surface):
                raise RuntimeError('Lost the connection to the graphics card')
            return
        wanted = QSurfaceFormat()
        if QOpenGLContext.openGLModuleType() == QOpenGLContext.OpenGLModuleType.LibGLES:
            wanted.setRenderableType(QSurfaceFormat.RenderableType.OpenGLES)
            wanted.setVersion(3, 0)
        else:
            wanted.setVersion(3, 3)
            wanted.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        context = QOpenGLContext()
        context.setFormat(wanted)
        if not context.create():
            raise RuntimeError('Could not start OpenGL')
        self._surface = QOffscreenSurface()
        self._surface.setFormat(context.format())
        self._surface.create()
        if not context.makeCurrent(self._surface):
            raise RuntimeError('Could not use OpenGL off screen')
        gl = self.gl = g.GL(context)
        names = ('position', 'normal', 'bones', 'weights', 'form')
        self._shadow_program = gl.program(_VERTEX, _SHADOW_FRAGMENT, names)
        self._program = gl.program(_VERTEX, _FRAGMENT.replace('%PALM%', _palm_lines()), names)
        self._finish_program = gl.program(_SCREEN_VERTEX, _FINISH_FRAGMENT)
        self._meshes = {False: self._upload(self.model.hand), True: self._upload(self.model.shapes)}
        self._empty_array = gl.new('VertexArrays')
        self._shadow_texture = self._texture(SHADOW_SIZE, SHADOW_SIZE, depth=True, compare=True)
        self._shadow_buffer = self._framebuffer([], self._shadow_texture)
        self._size, self._targets = None, None
        self._max_size = gl.integer(g.MAX_TEXTURE_SIZE)
        self._context = context

    # -- graphics card objects ---------------------------------------------

    def _upload(self, mesh):
        gl = self.gl
        array = gl.new('VertexArrays')
        gl.BindVertexArray(array)
        for target, data in ((g.ARRAY_BUFFER, mesh.vertex_data()), (g.ELEMENT_BUFFER, mesh.index_data())):
            gl.BindBuffer(target, gl.new('Buffers'))
            gl.BufferData(target, len(data), data, g.STATIC_DRAW)
        offset = 0
        for index, count in enumerate((3, 3, 4, 4, 3)):
            gl.EnableVertexAttribArray(index)
            gl.VertexAttribPointer(index, count, g.FLOAT, 0, 68, offset)
            offset += count * 4
        return array, len(mesh.triangles) * 3

    def _texture(self, width, height, depth=False, compare=False):
        gl = self.gl
        texture = gl.new('Textures')
        gl.BindTexture(g.TEXTURE_2D, texture)
        if depth:
            gl.TexImage2D(g.TEXTURE_2D, 0, g.DEPTH24, width, height, 0, g.DEPTH_COMPONENT, g.UINT, None)
        else:
            gl.TexImage2D(g.TEXTURE_2D, 0, g.RGBA8, width, height, 0, g.RGBA, g.UBYTE, None)
        smooth = g.LINEAR if compare else g.NEAREST
        for name, value in ((0x2801, smooth), (0x2800, smooth), (0x2802, 0x812F), (0x2803, 0x812F)):
            gl.TexParameteri(g.TEXTURE_2D, name, value)
        if compare:
            gl.TexParameteri(g.TEXTURE_2D, 0x884C, 0x884E)
            gl.TexParameteri(g.TEXTURE_2D, 0x884D, 0x0203)
        return texture

    def _framebuffer(self, colors, depth=None):
        gl = self.gl
        buffer = gl.new('Framebuffers')
        gl.BindFramebuffer(g.FRAMEBUFFER, buffer)
        for i, texture in enumerate(colors):
            gl.FramebufferTexture2D(g.FRAMEBUFFER, g.COLOR0 + i, g.TEXTURE_2D, texture, 0)
        if depth:
            gl.FramebufferTexture2D(g.FRAMEBUFFER, g.DEPTH_ATTACHMENT, g.TEXTURE_2D, depth, 0)
        slots = [g.COLOR0 + i for i in range(len(colors))] or [0]
        gl.DrawBuffers(len(slots), (C.c_uint * len(slots))(*slots))
        gl.ReadBuffer(slots[0])
        if gl.CheckFramebufferStatus(g.FRAMEBUFFER) != g.FRAMEBUFFER_OK:
            raise RuntimeError('The graphics card refused the drawing buffer')
        return buffer

    def _prepare_targets(self, width, height):
        if self._size == (width, height):
            return
        if self._targets:
            self.gl.delete('Framebuffers', self._targets[0])
            self.gl.delete('Textures', self._targets[1])
        big = [self._texture(width * 2, height * 2) for _ in range(3)]
        depth = self._texture(width * 2, height * 2, depth=True)
        final = self._texture(width, height)
        buffers = [self._framebuffer(big, depth), self._framebuffer([final])]
        self._targets = buffers, big + [depth, final]
        self._size = (width, height)

    # -- drawing -------------------------------------------------------------

    def _uniform(self, program, name):
        return self.gl.GetUniformLocation(program, name.encode())

    def _matrices(self, program, name, matrices):
        flat = [x for m in matrices for row in m for x in row]
        self.gl.UniformMatrix4fv(self._uniform(program, name), len(matrices), 1,
                                 (C.c_float * len(flat))(*flat))

    def _camera(self, view, pose, width, height):
        # Fingers up, palm to the viewer.
        stand = [[-1, 0, 0, 0], [0, 0, -1, 0], [0, -1, 0, 0], [0, 0, 0, 1]]
        mirror = mx.scaling(-1 if view.left_hand else 1, 1, 1)
        half = tan(radians(view.lens / 2))
        center, radius = view.frame or self.model.frame(self.model.joints(pose))
        distance = radius / half
        camera = mx.multiply(mx.translation(0, 0, -distance), view.turn, stand, mirror,
                             mx.translation(*[-c for c in center]))
        near, far = max(0.05, distance - radius * 1.6), distance + radius * 1.6
        wide = max(1.0, width / height), max(1.0, height / width)
        scale = view.zoom / half
        projection = [[scale / wide[0], 0, 0, 0], [0, scale / wide[1], 0, 0],
                      [0, 0, -(far + near) / (far - near), -2 * far * near / (far - near)], [0, 0, -1, 0]]
        return camera, projection, distance, radius, near, far

    def joints_on_screen(self, view, pose, width, height):
        """Where the 25 joints appear in the picture, as (x, y, distance)."""
        camera, projection, *_ = self._camera(view, pose, width, height)
        found = []
        for joint in self.model.joints(pose):
            x, y, z = mx.point(camera, [joint[r][3] for r in range(3)])
            found.append(((projection[0][0] * x / -z + 1) * width / 2,
                          (1 - projection[1][1] * y / -z) * height / 2, -z))
        return found

    def box(self, view, pose, width, height):
        """A rectangle that holds the whole hand, as (left, top, right, bottom)."""
        camera, projection, *_ = self._camera(view, pose, width, height)
        points = [[joint[r][3] for r in range(3)] for joint in self.model.joints(pose)]
        points += [(x, y, .15) for x in (-.15, .15) for y in (-.11, .10)]     # the end of the wrist
        across, down = [], []
        for point in points:
            x, y, z = mx.point(camera, point)
            z = min(-.05, z + .10)            # the skin is closer to the viewer than the bone
            for thick in (-.14, .14):
                across.append((projection[0][0] * (x + thick) / -z + 1) * width / 2)
                down.append((1 - projection[1][1] * (y + thick) / -z) * height / 2)
        return min(across), min(down), max(across), max(down)

    def exact_box(self, view, pose):
        """The same around the skin itself, compared to the size of a square picture."""
        camera, projection, *_ = self._camera(view, pose, 1, 1)
        across, down = [], []
        for point in self.model.outline(pose, view.shapes):
            x, y, z = mx.point(camera, point)
            z = min(-.05, z)
            across.append((projection[0][0] * x / -z + 1) / 2)
            down.append((1 - projection[1][1] * y / -z) / 2)
        return min(across), min(down), max(across), max(down)

    def _draw(self, view, pose, width, height, part, line_width, crop):
        gl = self.gl
        if max(width, height) * 2 > self._max_size:
            raise RuntimeError('That size is too big for your graphics card')
        self._prepare_targets(width, height)

        camera, projection, distance, radius, near, far = self._camera(view, pose, width, height)
        light = mx.normalized(view.light)
        side = mx.normalized(mx.cross([0, 1, 0] if abs(light[1]) < .95 else [1, 0, 0], light))
        up = mx.cross(light, side)
        reach = radius * 1.4
        light_view = [side + [side[2] * distance], up + [up[2] * distance],
                      [-x for x in light] + [-light[2] * distance], [0, 0, 0, reach]]
        light_matrix = [[x / reach for x in row] for row in light_view]

        skin = self.model.bone_matrices(pose)
        array, count = self._meshes[view.shapes]
        gl.Enable(g.DEPTH_TEST)
        gl.Disable(0x0BE2)
        gl.BindVertexArray(array)

        gl.UseProgram(self._shadow_program)
        gl.BindFramebuffer(g.FRAMEBUFFER, self._shadow_buffer)
        gl.Viewport(0, 0, SHADOW_SIZE, SHADOW_SIZE)
        gl.Clear(g.DEPTH_BIT)
        self._matrices(self._shadow_program, 'skin', skin)
        self._matrices(self._shadow_program, 'view', [camera])
        self._matrices(self._shadow_program, 'projection', [light_matrix])
        self._matrices(self._shadow_program, 'light', [light_matrix])
        gl.DrawElements(g.TRIANGLES, count, g.UINT, None)

        program = self._program
        gl.UseProgram(program)
        gl.BindFramebuffer(g.FRAMEBUFFER, self._targets[0][0])
        gl.Viewport(0, 0, width * 2, height * 2)
        gl.ClearColor(0, 0, 0, 0)
        gl.Clear(g.COLOR_BIT | g.DEPTH_BIT)
        gl.ActiveTexture(g.TEXTURE0)
        gl.BindTexture(g.TEXTURE_2D, self._shadow_texture)
        gl.Uniform1i(self._uniform(program, 'shadow_map'), 0)
        self._matrices(program, 'skin', skin)
        self._matrices(program, 'view', [camera])
        self._matrices(program, 'projection', [projection])
        self._matrices(program, 'light', [light_matrix])
        gl.Uniform3f(self._uniform(program, 'light_direction'), *light)
        gl.Uniform3f(self._uniform(program, 'skin_color'), *view.skin)
        gl.Uniform3f(self._uniform(program, 'pick_color'), *view.pick_color)
        self._matrices(program, 'joints', self.model.detail_joints())
        gl.Uniform1fv(self._uniform(program, 'bends'), 14, (C.c_float * 14)(*self.model.detail_bends(pose)))
        gl.Uniform1i(self._uniform(program, 'details'), 0 if view.shapes else 1)
        gl.Uniform1f(self._uniform(program, 'line_width'), line_width * .75)
        gl.Uniform2f(self._uniform(program, 'picked'), *(finger_bones(view.picked) if view.picked else (-1, -1)))
        gl.Uniform1i(self._uniform(program, 'style'), view.style)
        gl.Uniform1i(self._uniform(program, 'part'), part)
        gl.Uniform2f(self._uniform(program, 'depth_range'), near, far)
        gl.DrawElements(g.TRIANGLES, count, g.UINT, None)

        program = self._finish_program
        gl.UseProgram(program)
        gl.BindFramebuffer(g.FRAMEBUFFER, self._targets[0][1])
        gl.Viewport(0, 0, width, height)
        gl.Disable(g.DEPTH_TEST)
        gl.BindVertexArray(self._empty_array)
        for unit, name in enumerate(('colors', 'normals', 'depths')):
            gl.ActiveTexture(g.TEXTURE0 + unit)
            gl.BindTexture(g.TEXTURE_2D, self._targets[1][unit])
            gl.Uniform1i(self._uniform(program, name), unit)
        lined = part == LINE_PART or (part == WHOLE and view.style != SOFT)
        gl.Uniform1f(self._uniform(program, 'line_width'), line_width if lined else 0.0)
        gl.Uniform3f(self._uniform(program, 'pick_color'), *view.pick_color)
        gl.Uniform1f(self._uniform(program, 'pick_width'), line_width * 1.6 if view.picked else 0.0)
        gl.Uniform1f(self._uniform(program, 'crease'), 0.45)
        gl.Uniform1f(self._uniform(program, 'step_size'), 0.022 / (far - near))
        gl.Uniform1i(self._uniform(program, 'part'), part)
        gl.DrawArrays(g.TRIANGLES, 0, 3)

        left, top, wide, high = crop
        pixels = C.create_string_buffer(wide * high * 4)
        gl.PixelStorei(0x0D05, 1)
        gl.ReadPixels(left, height - top - high, wide, high, g.RGBA, g.UBYTE, pixels)
        image = QImage(pixels, wide, high, wide * 4, QImage.Format.Format_RGBA8888_Premultiplied)
        return image.mirrored(False, True)
