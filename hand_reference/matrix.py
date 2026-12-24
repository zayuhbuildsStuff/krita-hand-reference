# SPDX-License-Identifier: GPL-3.0-or-later
"""4x4 matrix math on plain lists of rows. Krita ships no numpy."""
from math import acos, cos, pi, radians, sin, sqrt


def identity():
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def multiply(a, *rest):
    for b in rest:
        a = [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]
    return a


def rotation(axis, degrees):
    c, s = cos(radians(degrees)), sin(radians(degrees))
    i, j = {'x': (1, 2), 'y': (2, 0), 'z': (0, 1)}[axis]
    m = identity()
    m[i][i], m[i][j], m[j][i], m[j][j] = c, -s, s, c
    return m


def translation(x, y, z):
    m = identity()
    m[0][3], m[1][3], m[2][3] = x, y, z
    return m


def scaling(x, y, z):
    m = identity()
    m[0][0], m[1][1], m[2][2] = x, y, z
    return m


def rigid_inverse(m):
    """Inverse of a matrix that only rotates and moves."""
    out = identity()
    for r in range(3):
        for c in range(3):
            out[r][c] = m[c][r]
        out[r][3] = -sum(m[k][r] * m[k][3] for k in range(3))
    return out


def point(m, p):
    return [m[r][0] * p[0] + m[r][1] * p[1] + m[r][2] * p[2] + m[r][3] for r in range(3)]


def normalized(v):
    length = sqrt(sum(x * x for x in v)) or 1.0
    return [x / length for x in v]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def orthonormal(m):
    """Remove the tiny errors that build up after many small rotations."""
    x = normalized(m[0][:3])
    z = normalized(cross(x, m[1][:3]))
    y = cross(z, x)
    return [x + [0.0], y + [0.0], z + [0.0], [0.0, 0.0, 0.0, 1.0]]


def between(a, b, t):
    """The rotation a part (0 to 1) of the way from a to b."""
    step = multiply(b, rigid_inverse(a))
    angle = acos(max(-1.0, min(1.0, (step[0][0] + step[1][1] + step[2][2] - 1) / 2)))
    if angle < 1e-4:
        return b
    if pi - angle < 1e-2:   # a half turn has no single axis here, so go around the up axis
        return multiply(rotation('y', 180 * t), a) if t < 1 else b
    axis = normalized([step[2][1] - step[1][2], step[0][2] - step[2][0], step[1][0] - step[0][1]])
    x, y, z = axis
    c, s = cos(angle * t), sin(angle * t)
    k = 1 - c
    return multiply([[c + x * x * k, x * y * k - z * s, x * z * k + y * s, 0],
                     [y * x * k + z * s, c + y * y * k, y * z * k - x * s, 0],
                     [z * x * k - y * s, z * y * k + x * s, c + z * z * k, 0], [0, 0, 0, 1]], a)
