# SPDX-License-Identifier: GPL-3.0-or-later
"""Remembers the artist's choices and saved poses between sessions."""
import json

from krita import Krita

GROUP = 'hand_reference'


def load(name, default):
    text = Krita.instance().readSetting(GROUP, name, '')
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def save(name, value):
    Krita.instance().writeSetting(GROUP, name, json.dumps(value))
