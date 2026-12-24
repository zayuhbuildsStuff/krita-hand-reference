# SPDX-License-Identifier: GPL-3.0-or-later
"""The ball that shows where the light comes from. The panel and the canvas both have one."""
from math import acos, atan2, cos, hypot, pi, sin

from . import matrix as mx
from .qt import QColor, QPen, QPointF, QRadialGradient

DEFAULT_LIGHT = (-0.45, 0.6, 0.66)
WIDEST = 0.78 * pi   # at the ball's rim the light is mostly behind the hand
HELP = 'Drag to move the light. Double-click to put it back.'


def paint_ball(painter, center, radius, light):
    x, y, z = mx.normalized(light)
    reach = acos(max(-1.0, min(1.0, z))) / WIDEST
    angle = atan2(y, x)
    spot = center + QPointF(cos(angle), -sin(angle)) * reach * (radius - 6)
    shine = QRadialGradient(spot, radius * 1.9)
    shine.setColorAt(0, QColor(255, 246, 222))
    shine.setColorAt(.35, QColor(196, 187, 172))
    shine.setColorAt(1, QColor(48, 45, 42))
    painter.setPen(QPen(QColor(28, 27, 25, 150), 2))
    painter.setBrush(shine)
    painter.drawEllipse(center, radius - 1, radius - 1)
    painter.setPen(QPen(QColor(70, 52, 10), 1.2))
    painter.setBrush(QColor(255, 205, 70))
    painter.drawEllipse(spot, 5, 5)


def light_at(offset, radius):
    """The light for a pointer this far from the ball's center."""
    angle = atan2(-offset.y(), offset.x())
    tilt = min(1.0, hypot(offset.x(), offset.y()) / (radius - 6)) * WIDEST
    return sin(tilt) * cos(angle), sin(tilt) * sin(angle), cos(tilt)
