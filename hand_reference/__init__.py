# SPDX-License-Identifier: GPL-3.0-or-later
from krita import DockWidgetFactory, DockWidgetFactoryBase, Krita

from .docker import HandReferenceDocker

__version__ = '1.0.0'

Krita.instance().addDockWidgetFactory(
    DockWidgetFactory('hand_reference', DockWidgetFactoryBase.DockPosition.DockRight, HandReferenceDocker))
