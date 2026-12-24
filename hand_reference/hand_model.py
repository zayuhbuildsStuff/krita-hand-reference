# SPDX-License-Identifier: GPL-3.0-or-later
"""Loads the hand mesh and bends its skeleton.

Everything is in the wrist's space: fingers point to -Z, the back of the hand
is +Y, and the thumb of this right hand is on the -X side. Units are about
one hand length.
"""
import json
import os
import struct
from functools import cached_property
from itertools import product
from math import atan2, cos, degrees, pi, sin, sqrt

from . import matrix as mx

FINGERS = ('thumb', 'index', 'middle', 'ring', 'pinky')
SCALE = 5.5
BONES = 25
THUMB_ROLL = 0.6
END_CURL = 0.62     # the last joint follows the middle one
# Folded fingers lean toward each other, so a fist closes. Degrees at a full fold.
FOLD_LEAN = {'index': 9, 'middle': 2, 'ring': -4, 'pinky': -10}


def bone(finger, part):
    """Skeleton index. Part 0 is the bone inside the palm, the last is the tip."""
    f = FINGERS.index(finger)
    return 1 + part if f == 0 else 5 + (f - 1) * 5 + part


def finger_bones(finger):
    """First and last bone that move when this finger bends."""
    return bone(finger, 0 if finger == 'thumb' else 1), bone(finger, 3 if finger == 'thumb' else 4)


def _parents():
    parents = [None] * BONES
    for finger in FINGERS:
        parts = 4 if finger == 'thumb' else 5
        for part in range(parts):
            parents[bone(finger, part)] = bone(finger, part - 1) if part else 0
    return parents


PARENTS = _parents()


class Mesh:
    """Vertices as (position, normal, four bones, four weights, form) and triangles.

    Form is a much smoother normal, for shading in a few flat tones. The simple
    shapes are smooth already, and keep their group number there.
    """

    def __init__(self, vertices, triangles):
        self.vertices = vertices
        self.triangles = triangles

    def vertex_data(self):
        flat = []
        for position, normal, bones, weights, form in self.vertices:
            flat += position
            flat += normal
            flat += bones
            flat += weights
            flat += form
        return struct.pack('%df' % len(flat), *flat)

    @cached_property
    def outer_points(self):
        """For every bone the few points of its skin that stick out most, enough to measure a pose."""
        parts = {}
        for position, _, bones, weights, _ in self.vertices:
            skin = [(b, w) for b, w in zip(bones, weights) if w > 0]
            parts.setdefault(max(skin, key=lambda s: s[1])[0], []).append((position, skin))
        ways = [way for way in product((-1, 0, 1), repeat=3) if any(way)]
        return [point for part in parts.values() for point in
                {id(p): p for way in ways
                 for p in [max(part, key=lambda q: sum(a * b for a, b in zip(q[0], way)))]}.values()]

    def index_data(self):
        flat = [i for triangle in self.triangles for i in triangle]
        return struct.pack('%dI' % len(flat), *flat)


class HandModel:
    def __init__(self):
        path = os.path.join(os.path.dirname(__file__), 'hand-right.glb')
        with open(path, 'rb') as f:
            data = f.read()
        json_size = struct.unpack_from('<I', data, 12)[0]
        self._gltf = json.loads(data[20:20 + json_size])
        self._bin = data[28 + json_size:]
        self._load_skeleton()
        self.hand = self._load_hand()
        self.shapes = self._build_shapes()

    # -- file reading -----------------------------------------------------

    def _read(self, index):
        accessor = self._gltf['accessors'][index]
        view = self._gltf['bufferViews'][accessor['bufferView']]
        code = {5121: 'B', 5123: 'H', 5126: 'f'}[accessor['componentType']]
        width = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}[accessor['type']]
        count = accessor['count']
        start = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
        flat = struct.unpack_from('<%d%s' % (count * width, code), self._bin, start)
        return [flat[i:i + width] for i in range(0, len(flat), width)]

    def _load_skeleton(self):
        inverse_binds = self._read(self._gltf['skins'][0]['inverseBindMatrices'])
        binds = []
        for m in inverse_binds:
            rows = [[m[c * 4 + r] for c in range(4)] for r in range(4)]
            binds.append(mx.rigid_inverse(rows))
        self._to_wrist = mx.rigid_inverse(binds[0])
        self.bind = [mx.multiply(self._to_wrist, b) for b in binds]
        for b in self.bind:
            for r in range(3):
                b[r][3] *= SCALE
        self._inverse_bind = [mx.rigid_inverse(b) for b in self.bind]
        self._local = [self.bind[i] if p is None else mx.multiply(self._inverse_bind[p], self.bind[i])
                       for i, p in enumerate(PARENTS)]
        # How far each joint is already bent in the file, so 0 can mean straight.
        self.rest_bend = [degrees(atan2(m[1][2], m[2][2])) for m in self._local]

    def _load_hand(self):
        attributes = self._gltf['meshes'][0]['primitives'][0]['attributes']
        positions = self._read(attributes['POSITION'])
        joints = self._read(attributes['JOINTS_0'])
        weights = self._read(attributes['WEIGHTS_0'])
        indices = [i[0] for i in self._read(self._gltf['meshes'][0]['primitives'][0]['indices'])]

        # Texture seams split vertices. We use no textures, so join them again.
        points, skins, lookup, remap = [], [], {}, []
        for p, j, w in zip(positions, joints, weights):
            key = tuple(round(x, 6) for x in p)
            if key not in lookup:
                lookup[key] = len(points)
                points.append([x * SCALE for x in mx.point(self._to_wrist, p)])
                skins.append({b: x for b, x in zip(j, w) if x > 0})
            remap.append(lookup[key])
        triangles = [tuple(remap[i] for i in indices[t:t + 3]) for t in range(0, len(indices), 3)]
        triangles = [t for t in triangles if len(set(t)) == 3]
        points, skins, triangles, _ = _smooth(points, skins, triangles)
        forms = _normals(points, triangles, 24)
        points, skins, triangles, edges = _smooth(points, skins, triangles)
        forms += [mx.normalized([a + b for a, b in zip(forms[u], forms[v])]) for u, v in edges]
        return _mesh(points, skins, triangles, forms)

    # -- simple shapes ----------------------------------------------------

    def _build_shapes(self):
        """The hand as simple solids, the way artists build it up."""
        shapes = _ShapeBuilder()
        origin = [[b[r][3] for r in range(3)] for b in self.bind]
        radius = {'thumb': .080, 'index': .068, 'middle': .071, 'ring': .067, 'pinky': .058}
        for finger in FINGERS:
            last = 3 if finger == 'thumb' else 4
            for part in range(1, last):
                i = bone(finger, part)
                size = radius[finger] * (1 - .08 * (part - 1))
                joint, end = origin[i], origin[i + 1]
                is_tip = part == last - 1
                shapes.group = 0
                shapes.ball(joint, size * .97, i)
                shapes.group = 1
                # A narrow gap at the joints leaves a ring that shows which way the part points.
                start = [s + (e - s) * .10 for s, e in zip(joint, end)]
                stop = end if is_tip else [s + (e - s) * .92 for s, e in zip(joint, end)]
                shapes.tube(start, stop, size * 1.02, size * .94, i, open_end=is_tip)
                if is_tip:
                    shapes.ball(stop, size * .94, i)
        # The ball of the thumb is an egg that moves with the thumb.
        shapes.group = 0
        base, joint = origin[bone('thumb', 0)], origin[bone('thumb', 1)]
        shapes.ball([(a + b) / 2 for a, b in zip(base, joint)], .115, bone('thumb', 0),
                    along=[(b - a) * .72 for a, b in zip(base, joint)])
        # The palm is a wedge: thick at the wrist, and its top edge follows the knuckles.
        knuckles = [origin[bone(f, 1)] for f in ('pinky', 'ring', 'middle', 'index')]
        outline = [(-.165, -.02), (.165, -.02), (knuckles[0][0] + .055, knuckles[0][2] + .02)]
        outline += [(k[0], k[2] - .02) for k in knuckles[1:3]]
        outline.append((knuckles[3][0] - .065, knuckles[3][2] + .02))
        middle = knuckles[2]
        shapes.group = 1
        shapes.block(outline, y_wrist=(-.12, .085), y_knuckles=(middle[1] - .100, middle[1] + .072),
                     z_knuckles=middle[2])
        shapes.group = 0
        shapes.block([(-.14, .14), (.14, .14), (.14, -.05), (-.14, -.05)], y_wrist=(-.095, .075),
                     y_knuckles=(-.095, .075), z_knuckles=-1)
        return shapes.mesh()

    # -- posing -----------------------------------------------------------

    def bone_matrices(self, pose):
        """The 25 matrices that bend the mesh into a pose."""
        return [mx.multiply(w, inverse) for w, inverse in zip(self.joints(pose), self._inverse_bind)]

    def outline(self, pose, shapes):
        """Points on the skin that reach as far as the hand does, in every direction."""
        matrices = self.bone_matrices(pose)
        found = []
        for position, skin in (self.shapes if shapes else self.hand).outer_points:
            spot = [0.0, 0.0, 0.0]
            for i, weight in skin:
                for k, x in enumerate(mx.point(matrices[i], position)):
                    spot[k] += x * weight
            found.append(spot)
        return found

    def joints(self, pose):
        """pose: {finger: (bend, curl, spread)} in degrees -> where all 25 joints are."""
        turn = {}
        for finger in FINGERS:
            bend, curl, spread = pose[finger]
            if finger == 'thumb':
                # The thumb's base also rolls as it crosses the palm.
                turn[bone('thumb', 0)] = mx.multiply(
                    mx.rotation('y', spread), mx.rotation('x', -bend), mx.rotation('z', bend * THUMB_ROLL))
                turn[bone('thumb', 1)] = mx.rotation('x', -curl * .7)
                turn[bone('thumb', 2)] = mx.rotation('x', -curl)
                continue
            knuckle, middle, end = (bone(finger, p) for p in (1, 2, 3))
            lean = FOLD_LEAN[finger] * min(1, max(0, bend / 88))
            turn[knuckle] = mx.multiply(
                mx.rotation('z', lean), mx.rotation('y', spread), mx.rotation('x', self._bend(knuckle, bend)))
            turn[middle] = mx.rotation('x', self._bend(middle, curl))
            turn[end] = mx.rotation('x', self._bend(end, curl * END_CURL))
        world = []
        for i, parent in enumerate(PARENTS):
            m = self._local[i] if parent is None else mx.multiply(world[parent], self._local[i])
            world.append(mx.multiply(m, turn[i]) if i in turn else m)
        return world

    def frame(self, joints):
        """Center and radius of a ball around the posed hand."""
        points = [[m[r][3] for r in range(3)] for m in joints] + [[0, 0, .1]]
        low = [min(p[k] for p in points) for k in range(3)]
        high = [max(p[k] for p in points) for k in range(3)]
        center = [(a + b) / 2 for a, b in zip(low, high)]
        radius = max(sqrt(sum((p[k] - center[k]) ** 2 for k in range(3))) for p in points) + .07
        # Small poses come closer, but a fist should still look smaller than an open hand.
        return center, radius * .7 + .215

    def detail_joints(self):
        """Wrist-space to joint-space matrices for the nails and creases."""
        return [self._inverse_bind[bone(f, p)] for f in FINGERS
                for p in ((1, 2) if f == 'thumb' else (1, 2, 3))]

    def detail_bends(self, pose):
        """How far each of those joints is bent. Wrinkles on the back stretch flat."""
        bends = []
        for finger in FINGERS:
            bend, curl, _ = pose[finger]
            bends += [curl * .7, curl] if finger == 'thumb' else [bend, curl, curl * END_CURL]
        return bends

    def _bend(self, i, target):
        return -(target - self.rest_bend[i])


def _smooth(points, skins, triangles):
    """One round of Loop subdivision: four times the triangles, rounder outline."""
    edges, around = {}, [set() for _ in points]
    for a, b, c in triangles:
        for u, v, opposite in ((a, b, c), (b, c, a), (c, a, b)):
            edges.setdefault((min(u, v), max(u, v)), []).append(opposite)
            around[u].add(v)
            around[v].add(u)
    border = {}
    for (u, v), opposite in edges.items():
        if len(opposite) == 1:
            border.setdefault(u, []).append(v)
            border.setdefault(v, []).append(u)

    def blend(parts):
        return [sum(points[i][k] * w for i, w in parts) for k in range(3)]

    new_points, new_skins, middle = [], list(skins), {}
    for i, neighbours in enumerate(around):
        if i in border:
            parts = [(i, .75)] + [(n, .25 / len(border[i])) for n in border[i]]
        else:
            n = len(neighbours)
            beta = (5 / 8 - (3 / 8 + cos(2 * pi / n) / 4) ** 2) / n
            parts = [(i, 1 - n * beta)] + [(j, beta) for j in neighbours]
        new_points.append(blend(parts))
    for (u, v), opposite in edges.items():
        middle[u, v] = len(new_points)
        if len(opposite) == 2:
            new_points.append(blend([(u, .375), (v, .375)] + [(o, .125) for o in opposite]))
        else:
            new_points.append(blend([(u, .5), (v, .5)]))
        new_skins.append({b: (skins[u].get(b, 0) + skins[v].get(b, 0)) / 2
                          for b in set(skins[u]) | set(skins[v])})
    out = []
    for a, b, c in triangles:
        ab, bc, ca = (middle[min(u, v), max(u, v)] for u, v in ((a, b), (b, c), (c, a)))
        out += [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
    return new_points, new_skins, out, list(middle)


def _normals(points, triangles, rounds):
    """Which way each point faces. More rounds even out more dents."""
    normals = [[0.0] * 3 for _ in points]
    for a, b, c in triangles:
        pa, pb, pc = points[a], points[b], points[c]
        n = mx.cross([pb[k] - pa[k] for k in range(3)], [pc[k] - pa[k] for k in range(3)])
        for i in (a, b, c):
            for k in range(3):
                normals[i][k] += n[k]
    normals = [mx.normalized(n) for n in normals]
    for _ in range(rounds):
        total = [[2 * x for x in n] for n in normals]
        for a, b, c in triangles:
            na, nb, nc = normals[a], normals[b], normals[c]
            for i, u, v in ((a, nb, nc), (b, nc, na), (c, na, nb)):
                t = total[i]
                t[0] += u[0] + v[0]
                t[1] += u[1] + v[1]
                t[2] += u[2] + v[2]
        normals = [mx.normalized(n) for n in total]
    return normals


def _mesh(points, skins, triangles, forms):
    vertices = []
    for p, n, form, skin in zip(points, _normals(points, triangles, 7), forms, skins):
        best = sorted(skin.items(), key=lambda item: -item[1])[:4]
        total = sum(w for _, w in best)
        best += [(0, 0.0)] * (4 - len(best))
        vertices.append((p, n, [b for b, _ in best], [w / total for _, w in best], form))
    return Mesh(vertices, triangles)


class _ShapeBuilder:
    SIDES = 28

    def __init__(self):
        self.vertices, self.triangles = [], []
        self.group = 0     # neighbors with another number get a line between them

    def mesh(self):
        return Mesh(self.vertices, self.triangles)

    def _add(self, position, normal, i):
        normal = mx.normalized(normal)
        self.vertices.append((list(position), normal, [i, 0, 0, 0], [1.0, 0.0, 0.0, 0.0], (self.group, 0, 0)))
        return len(self.vertices) - 1

    def _face(self, corners, i):
        n = mx.cross([corners[1][k] - corners[0][k] for k in range(3)],
                     [corners[2][k] - corners[0][k] for k in range(3)])
        ids = [self._add(c, n, i) for c in corners]
        self.triangles += [(ids[0], ids[k], ids[k + 1]) for k in range(1, len(ids) - 1)]

    def ball(self, center, radius, i, along=None):
        """A ball, or an egg that reaches from the center to both ends of `along`."""
        up, longer = (0, 1, 0), 1.0
        if along:
            length = sqrt(sum(a * a for a in along))
            up, longer = [a / length for a in along], length / radius
        side = mx.normalized(mx.cross(up, (1, 0, 0)))
        front = mx.cross(side, up)
        rows, grid = 14, []
        for r in range(rows + 1):
            a = pi * r / rows
            ring = []
            for s in range(self.SIDES + 1):
                b = 2 * pi * s / self.SIDES
                x, y, z = sin(a) * cos(b), cos(a), sin(a) * sin(b)
                spot = [center[k] + radius * (side[k] * x + up[k] * y * longer + front[k] * z) for k in range(3)]
                ring.append(self._add(spot, [side[k] * x + up[k] * y / longer + front[k] * z for k in range(3)], i))
            grid.append(ring)
        self._stitch(grid)

    def tube(self, start, end, r0, r1, i, open_end=False):
        axis = [e - s for s, e in zip(start, end)]
        length = sqrt(sum(a * a for a in axis))
        axis = [a / length for a in axis]
        side = mx.normalized(mx.cross(axis, [0, 1, 0]))
        up = mx.cross(side, axis)
        around = []
        for s in range(self.SIDES + 1):
            b = 2 * pi * s / self.SIDES
            around.append([side[k] * cos(b) + up[k] * sin(b) for k in range(3)])
        rings = [[[c[k] + n[k] * r for k in range(3)] for n in around]
                 for c, r in ((start, r0), (end, r1))]
        self._stitch([[self._add(p, n, i) for p, n in zip(ring, around)] for ring in rings])
        self._face(rings[0][:-1][::-1], i)
        if not open_end:
            self._face(rings[1][:-1], i)

    def block(self, outline, y_wrist, y_knuckles, z_knuckles):
        def height(z, side):
            t = min(1.0, max(0.0, z / z_knuckles))
            return y_wrist[side] + (y_knuckles[side] - y_wrist[side]) * t
        bottom = [(x, height(z, 0), z) for x, z in outline]
        top = [(x, height(z, 1), z) for x, z in outline]
        self._face(top, 0)
        self._face(bottom[::-1], 0)
        for k in range(len(outline)):
            n = (k + 1) % len(outline)
            self._face([bottom[k], bottom[n], top[n], top[k]], 0)

    def _stitch(self, grid):
        for a, b in zip(grid, grid[1:]):
            for k in range(len(a) - 1):
                self.triangles += [(a[k], b[k], b[k + 1]), (a[k], b[k + 1], a[k + 1])]
