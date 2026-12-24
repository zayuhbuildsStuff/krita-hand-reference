# SPDX-License-Identifier: GPL-3.0-or-later
"""The ready-made poses, and how far each joint may go.

Each finger is (bend, curl, spread) in degrees. Bend is the knuckle, curl is
the rest of the finger, 0 is straight. For the thumb, 0 is its resting place.
"""
from .hand_model import FINGERS


def _pose(*fingers):
    return dict(zip(FINGERS, fingers))


POSES = [
    ('Relaxed', _pose((0, 8, 0), (14, 20, 0), (18, 26, 0), (22, 30, 0), (26, 32, 0))),
    ('Open', _pose((-8, -5, 12), (0, 2, 9), (0, 2, 2), (0, 2, -6), (0, 4, -15))),
    ('Flat', _pose((4, 4, 14), (0, 2, -1), (0, 2, 0), (0, 2, 4), (0, 3, 6))),
    ('Fist', _pose((23, 75, 43), (92, 114, 0), (93, 116, 0), (93, 116, 0), (93, 114, 0))),
    ('Point', _pose((24, 75, 44), (0, 4, 0), (93, 116, 0), (93, 116, 0), (93, 114, 0))),
    ('Peace', _pose((30, 75, 58), (0, 3, 10), (0, 3, -8), (93, 116, 0), (93, 114, 0))),
    ('OK', _pose((54, -15, 2), (52, 56, 0), (14, 16, 0), (6, 10, -3), (0, 6, -10))),
    ('Thumbs up', _pose((-12, -10, 14), (92, 114, 0), (93, 116, 0), (93, 116, 0), (93, 114, 0))),
    ('Pinch', _pose((54, -13, 7), (54, 46, 0), (48, 62, 0), (56, 72, 0), (62, 78, 0))),
    ('Grip', _pose((29, 58, 10), (50, 66, 0), (54, 72, 0), (58, 74, 0), (62, 74, 0))),
    ('Rock', _pose((25, 75, 48), (0, 3, 4), (93, 114, 0), (93, 114, 0), (2, 4, -6))),
    ('Call me', _pose((-10, -8, 4), (92, 114, 0), (92, 114, 0), (93, 114, 0), (0, 4, -14))),
]

# Pictures of these poses read better from another side: (axis, degrees).
PICTURE_ANGLE = {'OK': ('y', -40), 'Pinch': ('y', -60), 'Grip': ('y', -60), 'Thumbs up': ('z', 90)}

FINGER_JOINTS = [('Knuckle', -20, 95), ('Curl', -10, 118), ('Spread', -25, 25)]
THUMB_JOINTS = [('Bend', -30, 65), ('Curl', -20, 80), ('Across', -30, 60)]


def joint_limits(finger):
    return THUMB_JOINTS if finger == 'thumb' else FINGER_JOINTS


def blend(a, b, t):
    """A pose part (0 to 1) of the way from a to b."""
    return {f: tuple(x + (y - x) * t for x, y in zip(a[f], b[f])) for f in FINGERS}
