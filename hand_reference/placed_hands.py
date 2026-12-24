# SPDX-License-Identifier: GPL-3.0-or-later
"""Hands on the canvas: place them, find them again, and change them.

Each hand is a layer group. Its pose, angle and look are kept in the document
under the group's id, so a hand can still be edited after the file is reopened.
"""
import json
from copy import copy

from .qt import QByteArray, QImage, QRect, QRectF, QUuid
from .renderer import COLOR_PART, LINE_PART, LINES, SHADOW_PART, SOFT, WHOLE, View

SIZES = {'Small': .4, 'Medium': .65, 'Large': .9}   # compared to the canvas' short side
MIN_SIZE, MAX_SIZE = 32, 3000
FADED_OPACITY = 110      # out of 255
PREVIEW_SIZE = 450       # line thickness is tuned for a preview this big
OPEN_HAND = 0.70         # radius of a ball around an open hand
NOTE = 'hand_reference/'


def place(document, renderer, view, pose, options):
    """Add a new hand in the middle of the drawing."""
    size = min(document.width(), document.height()) * SIZES[options['size']]
    spot = {
        'size': max(MIN_SIZE, min(MAX_SIZE, size)),
        'center': [document.xOffset() + document.width() / 2, document.yOffset() + document.height() / 2],
        # Every hand gets the same scale, so a fist can open without leaving the page.
        'frame': (renderer.model.frame(renderer.model.joints(pose))[0], OPEN_HAND),
    }
    taken = [group.name() for group, _ in find_all(document)]
    name = next('Hand %d' % i for i in range(1, len(taken) + 2) if 'Hand %d' % i not in taken)
    group, state = _build(document, renderer, view, pose, spot, options['split'], name)
    if options['faded']:
        group.setOpacity(FADED_OPACITY)
    # The finished group goes in last, so removing it takes one undo step.
    document.rootNode().addChildNode(group, None)
    _remember(document, group, state)
    if options['draw_layer']:
        empty = document.createNode('Draw here', 'paintlayer')
        document.rootNode().addChildNode(empty, group)
        document.setActiveNode(empty)
    document.refreshProjection()


def find_all(document):
    """All hands in the drawing, as (group layer, saved state)."""
    states = {note[len(NOTE):]: json.loads(bytes(document.annotation(note)).decode())
              for note in document.annotationTypes() if note.startswith(NOTE)}
    if not states:
        return []
    found = []
    for group in _groups(document.rootNode()):
        state = states.get(group.uniqueId().toString()) or _state_of_copy(group, states.values())
        if state:
            found.append((group, state))
    return found


def _groups(parent):
    for node in parent.childNodes():
        if node.type() == 'grouplayer':
            yield node
            yield from _groups(node)


def _state_of_copy(group, states):
    """A duplicated hand has no note of its own. Recognize it by its layers and their size."""
    for state in states:
        names = [name for name, _, _ in _plan(state['look']['style'], state['split'])]
        layers = [node for node in group.childNodes() if node.name() in names][:len(names)]
        size = QRect(*state['bounds']).size()
        if [layer.name() for layer in layers] == names and _bounds(layers).size() == size:
            return dict(state, layers=[layer.uniqueId().toString() for layer in layers])
    return None


def holds(group, node):
    """True when node is this group or a layer inside it."""
    while node is not None:
        if node.uniqueId() == group.uniqueId():
            return True
        node = node.parentNode()
    return False


def view_and_pose(state):
    view = View()
    view.load(state['look'])
    return view, {finger: tuple(angles) for finger, angles in state['pose'].items()}


class Editing:
    """Changes one placed hand. The canvas follows live, and finish() makes it one clean change.

    Live pictures are painted straight into the old layers, outside of undo. So
    both cancel() and finish() first put the old pixels back.
    """

    def __init__(self, document, renderer, group, state):
        self._document, self._renderer, self._state = document, renderer, state
        self._id = group.uniqueId()
        self._spot = self._where_is_it_now()
        self._before = [(layer, layer.bounds(), layer.pixelData(*layer.bounds().getRect()))
                        for layer in self._layers()]
        self._drawn = None       # the area of the last live picture

    def group(self):
        return self._document.nodeByUniqueID(self._id)

    def is_in(self, document):
        return document is not None and document.nodeByUniqueID(self._id) is not None

    def put(self, center, size):
        self._spot = dict(self._spot, center=list(center), size=size)

    def place(self, view, pose):
        """Where the hand is: its box without the tilt, its center and its size, see CanvasTools."""
        view = copy(view)
        view.lean(-view.tilt)
        view.zoom, view.frame = 1.0, self._spot['frame']
        left, top, right, bottom = self._renderer.exact_box(view, pose)
        return QRectF(left - .5, top - .5, right - left, bottom - top), self._spot['center'], self._spot['size']

    def _layers(self):
        nodes = [self._document.nodeByUniqueID(QUuid(i)) for i in self._state['layers']]
        return [node for node in nodes if node is not None]

    def _where_is_it_now(self):
        """The artist may have moved or resized the hand since it was placed."""
        spot = {name: self._state[name] for name in ('size', 'center', 'frame')}
        old, now = QRect(*self._state['bounds']), _bounds(self._layers())
        if old.isEmpty() or now.isEmpty():
            return spot
        scale = (now.width() * now.height() / (old.width() * old.height())) ** .5
        if abs(scale - 1) < .01:
            scale = 1
        for k, (a, b) in enumerate(((_middle(old)[0], _middle(now)[0]), (_middle(old)[1], _middle(now)[1]))):
            spot['center'] = list(spot['center'])
            spot['center'][k] = b + (spot['center'][k] - a) * scale
        spot['size'] = min(MAX_SIZE, spot['size'] * scale)
        return spot

    def show(self, view, pose):
        layers = self._layers()
        if not layers:
            return
        picture, x, y = _draw(self._renderer, view, pose, self._spot, WHOLE)
        area = QRect(x, y, picture.width(), picture.height())
        if self._drawn is None:
            for layer, bounds, _ in self._before:
                _clear(layer, bounds)
        elif not area.contains(self._drawn):
            _clear(layers[0], self._drawn)
        layers[0].setPixelData(_bytes(picture), *area.getRect())
        self._drawn = area
        self._document.refreshProjection()

    def remember(self, view, pose):
        """Keep the saved state equal to the picture, in case the file is saved while editing."""
        if self._drawn is not None and self.group() is not None:
            _remember(self._document, self.group(), dict(self._state, **self._spot, look=view.dump(), pose=pose,
                                                         bounds=list(_bounds(self._layers()).getRect())))

    def cancel(self):
        if self._drawn is None or self.group() is None:
            return
        _clear(self._before[0][0], self._drawn)
        for layer, bounds, pixels in self._before:
            if not bounds.isEmpty():
                layer.setPixelData(pixels, *bounds.getRect())
        self._drawn = None
        _remember(self._document, self.group(), self._state)
        self._document.refreshProjection()

    def finish(self, view, pose):
        old = self.group()
        if old is None or self._drawn is None:
            return
        self.cancel()
        # Swap in a new group. The old one keeps its own saved state, so undo works fully.
        active = self._document.activeNode()
        was_inside = active is not None and holds(old, active)
        group, state = _build(self._document, self._renderer, view, pose, self._spot,
                              self._state['split'], old.name())
        group.setOpacity(old.opacity())
        group.setBlendingMode(old.blendingMode())
        group.setVisible(old.visible())
        ours = set(self._state['layers'])
        for child in old.childNodes():
            if child.uniqueId().toString() not in ours:      # something the artist added
                group.addChildNode(child.duplicate(), None)
        old.parentNode().addChildNode(group, old)
        _remember(self._document, group, state)
        old.remove()
        self._document.setActiveNode(group if was_inside else active)
        self._document.refreshProjection()


# -- making the layers ---------------------------------------------------------

def _build(document, renderer, view, pose, spot, split, name):
    # Draw everything first, so a graphics error leaves the document untouched.
    plan = _plan(view.style, split)
    pictures = [_draw(renderer, view, pose, spot, part) for _, _, part in plan]
    group = document.createGroupLayer(name)
    layers = []
    for (layer_name, blending, _), (picture, x, y) in zip(plan, pictures):
        layer = document.createNode(layer_name, 'paintlayer')
        if (layer.colorModel(), layer.colorDepth()) != ('RGBA', 'U8'):
            layer.setColorSpace('RGBA', 'U8', 'sRGB-elle-V2-srgbtrc.icc')
        layer.setBlendingMode(blending)
        group.addChildNode(layer, None)
        layer.setPixelData(_bytes(picture), x, y, picture.width(), picture.height())
        layers.append(layer)
    state = dict(spot, look=view.dump(), pose=pose, split=split, bounds=list(_bounds(layers).getRect()),
                 layers=[layer.uniqueId().toString() for layer in layers])
    return group, state


def _plan(style, split):
    """Layers from bottom to top. Together they look like the preview."""
    if not split or style == SOFT:
        return [('Hand', 'normal', WHOLE)]
    shadow = [] if style == LINES else [('Shadow', 'multiply', SHADOW_PART)]
    return [('Color', 'normal', COLOR_PART)] + shadow + [('Lines', 'normal', LINE_PART)]


def _draw(renderer, view, pose, spot, part):
    """The picture and its left top corner. The palm keeps its place and size in every pose."""
    view = copy(view)
    view.picked, view.zoom, view.frame = None, 1.0, spot['frame']
    # Stretched fingers may need a bigger picture.
    room = max([1.0] + [abs(edge - 1) for edge in renderer.box(view, pose, 2, 2)])
    view.zoom = 1 / room
    size = max(16, int(spot['size'] * room))
    line_width = max(1.0, 1.3 * spot['size'] / PREVIEW_SIZE)
    # Take only the part with the hand in it. Empty space costs time too.
    left, top, right, bottom = renderer.box(view, pose, size, size)
    left, top = max(0, int(left)), max(0, int(top))
    crop = left, top, min(size, int(right) + 1) - left, min(size, int(bottom) + 1) - top
    picture = renderer.render(view, pose, size, size, part, line_width, crop)
    x, y = (round(middle - size / 2) for middle in spot['center'])
    return picture, x + left, y + top


def _remember(document, group, state):
    document.setAnnotation(NOTE + group.uniqueId().toString(), 'Hand Reference',
                           QByteArray(json.dumps(state).encode()))


def _bounds(layers):
    area = QRect()
    for layer in layers:
        area = area.united(layer.bounds())
    return area


def _middle(area):
    return area.x() + area.width() / 2, area.y() + area.height() / 2


def _clear(layer, area):
    if not area.isEmpty():
        layer.setPixelData(QByteArray(area.width() * area.height() * 4, b'\0'), *area.getRect())


def _bytes(picture):
    picture = picture.convertToFormat(QImage.Format.Format_ARGB32)
    pointer = picture.constBits()
    pointer.setsize(picture.sizeInBytes())
    return QByteArray(bytes(pointer))
