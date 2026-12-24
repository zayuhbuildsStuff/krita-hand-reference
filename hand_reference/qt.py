# SPDX-License-Identifier: GPL-3.0-or-later
"""Picks the toolkit that this Krita uses: PyQt5 in Krita 5, PyQt6 in Krita 6.

The rest of the plugin takes everything from here, and writes names in full
(Qt.PenStyle.NoPen, not Qt.NoPen), because that is the way both understand.
"""
import sys

import krita    # noqa: F401  It loads the right toolkit, so it goes first.

QT6 = 'PyQt6.QtCore' in sys.modules

if QT6:
    from PyQt6 import sip                   # noqa: F401
    from PyQt6.QtCore import *              # noqa: F401,F403
    from PyQt6.QtGui import *               # noqa: F401,F403
    from PyQt6.QtNetwork import *           # noqa: F401,F403
    from PyQt6.QtWidgets import *           # noqa: F401,F403
else:
    from PyQt5 import sip                   # noqa: F401
    from PyQt5.QtCore import *              # noqa: F401,F403
    from PyQt5.QtGui import *               # noqa: F401,F403
    from PyQt5.QtNetwork import *           # noqa: F401,F403
    from PyQt5.QtWidgets import *           # noqa: F401,F403


def pointer_at(event):
    """Where the mouse or pen is in the widget."""
    if QT6:
        return event.position()
    return event.posF() if isinstance(event, QTabletEvent) else event.localPos()    # noqa: F405


def fingers_at(event):
    """The same for every finger on a touch screen."""
    return [p.position() for p in event.points()] if QT6 else [p.pos() for p in event.touchPoints()]
