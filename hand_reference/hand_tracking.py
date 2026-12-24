# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the 21 points a hand tracker finds in a picture into a pose and a turn for our hand.

The points are in pixels: x right, y down, z away from the camera. Point 0 is the wrist, then four
points per finger from its base to its tip, starting with the thumb.

Real hands have other proportions than ours, so we don't copy where the points are. We bend and turn our
hand until every finger part points the same way as the real one, and tips that touch keep touching.
"""
from math import acos, atan2, degrees, exp, pi, sqrt

from . import matrix as mx
from .hand_model import FINGERS, bone
from .poses import joint_limits

# How the renderer stands the hand up: fingers up, palm to the viewer.
STAND = [[-1, 0, 0], [0, 0, -1], [0, -1, 0]]
KNUCKLES = (5, 9, 13, 17)
TIPS = (4, 8, 12, 16, 20)
PALM = [(0, 5), (0, 9), (0, 13), (0, 17), (5, 9), (9, 13), (13, 17)]
PARTS = [(1 + f * 4 + k, 2 + f * 4 + k) for f in range(5) for k in range(3)]
TURN = 15               # columns 0 to 14 are the joint angles, 15 to 17 turn the whole hand

# How much each wish counts.
DEPTH = .8              # the tracker guesses depth less well than what it sees
PALM_WEIGHT = 2.0
TOUCH_WEIGHT = 15.0
CALM = 5e-5             # pulls angles that the points don't settle to a natural place

# Distances between fingertips, as a part of the palm's length.
CLOSE = .30             # real tips this close are touching. The points lie inside the fingers.
TOUCHING = .12          # the same, for our hand
NEXT_TO_NOTHING = .35   # tips further apart than about this can do what they like

# The tracker sees a folded finger as a bit too open, so help nearly closed ones to close.
FOLDING = (125, 165)    # bend and curl together: from here, up to here
FOLDED = (92, 115)
HELP = .6

NATURAL = [(10, 15, 15)] + [(20, 25, 0)] * 4
GOOD_FIT = .12          # average miss of a finger part. Above this, try again from the start.


class Reader:
    def __init__(self, model):
        self._model = model
        self._bones = [0] + [bone(f, (0 if f == 'thumb' else 1) + k) for f in FINGERS for k in range(4)]
        self._limits = [(low, high) for f in FINGERS for _, low, high in joint_limits(f)]
        straight = self._points([0.0] * 15)
        self._palm, self._size = _palm_axes(straight), _palm_size(straight)
        self._last = None

    def read(self, points, left):
        """Returns ({finger: (bend, curl, spread)}, turn), the turn as a View stores it."""
        side = -1 if left else 1
        seen = [(x * side, -y, -z) for x, y, z in points]
        size = _palm_size(seen) or 1
        seen = [[v / size for v in p] for p in seen]
        turn = _times(_flip(_palm_axes(seen)), self._palm)
        best = self._fit(seen, self._last, turn, 2) if self._last else None
        if best is None or best[0] > GOOD_FIT:
            fresh = self._fit(seen, self._guess(seen), turn, 6)
            best = min(best or fresh, fresh, key=lambda fit: fit[0])
        _, self._last, turn = best
        pose = {f: _closed(f, *self._last[i * 3:i * 3 + 3]) for i, f in enumerate(FINGERS)}
        return pose, _as_view(turn, left)

    def forget(self):
        """The next points may be of another hand."""
        self._last = None

    def _points(self, angles):
        """Where the tracker's 21 points are on our hand."""
        joints = self._model.joints({f: angles[i * 3:i * 3 + 3] for i, f in enumerate(FINGERS)})
        return [[joints[i][r][3] for r in range(3)] for i in self._bones]

    def _guess(self, seen):
        axes, angles = _palm_axes(seen), list(NATURAL[0])
        for f in range(1, 5):
            parts = [_apply(axes, _toward(seen, *pair)) for pair in PARTS[f * 3:f * 3 + 3]]
            bend = degrees(atan2(parts[0][1], -parts[0][2]))
            if bend < -60:          # folded so far that it points back at the wrist
                bend += 360
            angles += [bend, _angle(parts[0], parts[1]), 0]
        return self._limited(angles)

    def _limited(self, angles):
        return [max(low, min(high, a)) for a, (low, high) in zip(angles, self._limits)]

    def _fit(self, seen, angles, turn, steps):
        """Least squares: a few times, take the step that brings all wishes closest."""
        wanted = [_toward(seen, *pair) for pair in PARTS]
        palm = [_toward(seen, *pair) for pair in PALM]
        touches = [_touch(seen, tip) for tip in TIPS[1:]]
        for _ in range(steps):
            now = self._turned(angles, turn)
            moved = [self._turned([a + 3 * (i % 3 == joint) for i, a in enumerate(angles)], turn) for joint in range(3)]
            table, right = [[0.0] * 18 for _ in range(18)], [0.0] * 18
            for i, pair in enumerate(PARTS):
                finger, part = i // 3 * 3, _toward(now, *pair)
                slopes = [_scaled(_minus(_toward(m, *pair), part), 1 / 3) for m in moved]
                _wish(table, right, 1, wanted[i], part, [(finger + k, s) for k, s in enumerate(slopes)])
            for i, pair in enumerate(PALM):
                _wish(table, right, PALM_WEIGHT if i < 4 else PALM_WEIGHT / 2, palm[i], _toward(now, *pair), [])
            for f, (weight, gap) in enumerate(touches, 1):
                if weight < .01:
                    continue
                tip = TIPS[f]
                ours = _scaled(_minus(now[tip], now[4]), 1 / self._size)
                slopes = [(k, _scaled(_minus(now[4], m[4]), 1 / 3 / self._size)) for k, m in enumerate(moved)]
                slopes += [(f * 3 + k, _scaled(_minus(m[tip], now[tip]), 1 / 3 / self._size)) for k, m in enumerate(moved)]
                _wish(table, right, weight, gap, ours, slopes)
            for i, natural in enumerate(v for finger in NATURAL for v in finger):
                calm = CALM * (4 if i > 2 and i % 3 == 2 else 1)        # fingers rarely spread far
                table[i][i] += calm
                right[i] += calm * (natural - angles[i])
            for i in range(TURN, 18):
                table[i][i] += .02
            step = _solve(table, right)
            angles = self._limited([a + max(-35, min(35, s)) for a, s in zip(angles, step)])
            turn = _times(_small_turn([max(-.4, min(.4, s)) for s in step[TURN:]]), turn)
        now = self._turned(angles, turn)
        miss = sum(sum(v * v for v in _minus(w, _toward(now, *pair))) for w, pair in zip(wanted, PARTS)) / len(PARTS)
        return miss, angles, turn

    def _turned(self, angles, turn):
        return [_apply(turn, p) for p in self._points(angles)]


class Steady:
    """Calms small jitters without making quick movements lag (a "one euro" filter)."""

    def __init__(self, calm, quick):
        self._calm, self._quick = calm, quick
        self._values = None

    def __call__(self, values, time):
        if self._values is None or time - self._time > .5:
            self._values, self._speeds = list(values), [0.0] * len(values)
        else:
            step = max(1e-3, time - self._time)
            for i, value in enumerate(values):
                speed = (value - self._values[i]) / step
                self._speeds[i] += (speed - self._speeds[i]) * (1 - exp(-2 * pi * step))
                rate = self._calm + self._quick * abs(self._speeds[i])
                self._values[i] += (value - self._values[i]) * (1 - exp(-2 * pi * rate * step))
        self._time = time
        return list(self._values)


def _closed(finger, bend, curl, spread):
    if finger == 'thumb':
        return bend, curl, spread
    start, end = FOLDING
    t = max(0, min(1, (bend + curl - start) / (end - start)))
    t = HELP * t * t * (3 - 2 * t)
    return bend + (FOLDED[0] - bend) * t, curl + (FOLDED[1] - curl) * t, spread * (1 - t)


def _touch(seen, tip):
    """How much this fingertip belongs to the thumb's tip, and where it should be from there."""
    gap = _minus(seen[tip], seen[4])
    far = sqrt(sum(v * v for v in gap)) or 1e-6
    if far < CLOSE:
        wanted = TOUCHING
    else:                    # grow smoothly back to the real distance
        wanted = min(far, TOUCHING + (far - CLOSE) / CLOSE * (2 * CLOSE - TOUCHING))
    return TOUCH_WEIGHT * exp(-(far / NEXT_TO_NOTHING) ** 2), _scaled(gap, wanted / far)


def _wish(table, right, weight, wanted, now, slopes):
    """Add one wish, "this arrow should point there", to the equations."""
    x, y, z = now
    slopes = slopes + [(TURN, (0, -z, y)), (TURN + 1, (z, 0, -x)), (TURN + 2, (-y, x, 0))]
    for axis, trust in enumerate((1, 1, DEPTH * DEPTH)):
        miss = (wanted[axis] - now[axis]) * weight * trust
        for i, a in slopes:
            right[i] += a[axis] * miss
            scaled = a[axis] * weight * trust
            for j, b in slopes:
                table[i][j] += scaled * b[axis]


def _solve(table, right):
    """Gaussian elimination. The table is symmetric and positive, so no row swaps are needed."""
    size = len(right)
    rows = [row + [value] for row, value in zip(table, right)]
    for i in range(size):
        pivot = rows[i]
        for j in range(i + 1, size):
            factor = rows[j][i] / pivot[i]
            if factor:
                row = rows[j]
                for k in range(i, size + 1):
                    row[k] -= factor * pivot[k]
    found = [0.0] * size
    for i in reversed(range(size)):
        found[i] = (rows[i][size] - sum(rows[i][k] * found[k] for k in range(i + 1, size))) / rows[i][i]
    return found


def _small_turn(w):
    x, y, z = (degrees(v) for v in w)
    m = mx.multiply(mx.rotation('x', x), mx.rotation('y', y), mx.rotation('z', z))
    return [row[:3] for row in m[:3]]


def _as_view(turn, left):
    m = _times(turn, _flip(STAND))
    if left:                 # the renderer mirrors our right hand
        m = [[-v if (r == 0) != (c == 0) else v for c, v in enumerate(row)] for r, row in enumerate(m)]
    return [row + [0.0] for row in m] + [[0.0, 0.0, 0.0, 1.0]]


def _palm_axes(points):
    """Three directions of the palm, as rows: to the thumb side, out of the back, to the wrist."""
    middle = [sum(points[k][i] for k in KNUCKLES) / 4 for i in range(3)]
    down = mx.normalized(_minus(points[0], middle))
    back = mx.normalized(mx.cross(down, _minus(points[KNUCKLES[0]], points[KNUCKLES[3]])))
    return [mx.cross(back, down), back, down]


def _palm_size(points):
    return sum(sqrt(sum(v * v for v in _minus(points[k], points[0]))) for k in KNUCKLES) / 4


def _toward(points, a, b):
    return mx.normalized(_minus(points[b], points[a]))


def _angle(a, b):
    return degrees(acos(max(-1, min(1, sum(x * y for x, y in zip(a, b))))))


def _minus(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _scaled(a, by):
    return [a[0] * by, a[1] * by, a[2] * by]


def _flip(m):
    return [list(row) for row in zip(*m)]


def _times(a, b):
    return [[sum(x * y for x, y in zip(row, column)) for column in zip(*b)] for row in a]


def _apply(m, v):
    x, y, z = v
    return [a * x + b * y + c * z for a, b, c in m]
