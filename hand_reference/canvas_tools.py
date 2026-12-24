# SPDX-License-Identifier: GPL-3.0-or-later
"""The tools around a hand on the canvas: move, resize, tilt and turn it, and move the light.

They float over Krita's canvas and are not part of the drawing. They only say what the artist
wants. The panel changes the hand, and then calls show_hand().
"""
from math import atan2, cos, degrees, hypot, pi, sin

from . import matrix as mx
from .light_ball import DEFAULT_LIGHT, light_at, paint_ball
from .placed_hands import MAX_SIZE, MIN_SIZE
from .qt import (QAbstractScrollArea, QApplication, QColor, QElapsedTimer, QEvent, QMdiArea, QPainter,
                 QPainterPath, QPainterPathStroker, QPalette, QPen, QPointF, QPolygonF, QRadialGradient,
                 QRect, QRectF, QRegion, Qt, QTimer, QTransform, QWidget, fingers_at, pointer_at, pyqtSignal,
                 sip)
from .widgets import text_on

LOOK_EVERY = 20      # milliseconds. Krita does not tell when the canvas moves, so look.
SPACE = 12           # between the hand and its frame
SMALLEST = 56        # a frame on screen, so the corners stay apart
GRAB = 14            # how close to a corner or the tilt knob counts as on it
STEM = 28            # from the frame to the tilt knob
AWAY = 18            # between the frame and the card
STEP = 15            # degrees, for tilting with Shift
TURN_SPEED = 1.2     # degrees for every pixel

CARD = 78, 218       # the card with the two balls
BALL = 27
GRIP = QRectF(0, 0, 78, 20)
LIGHT = QPointF(39, 48)
TURN = QPointF(39, 126)
CANCEL = QRectF(8, 182, 29, 28)
DONE = QRectF(41, 182, 29, 28)

DARK = QColor(28, 27, 25, 130)
YELLOW = QColor(255, 205, 70)
BLUE = QColor(46, 122, 220)
HALO = QColor(255, 255, 255, 190)
RINGS = mx.multiply(mx.rotation('x', 24), mx.rotation('y', -28))    # seen like this, they look round
TIPS = {
    'move': 'Drag to move the hand',
    'tilt': 'Drag to tilt the hand. Hold Shift for steps of %d degrees.' % STEP,
    'light': 'Drag to move the light. Double-click to put it back.',
    'turn': 'Drag to turn the hand. Double-click to see the palm.',
    'grip': 'Drag to move these tools out of the way',
    'cancel': 'Put the old hand back',
    'done': 'Keep the changes',
}


class CanvasTools(QWidget):
    placed = pyqtSignal(object, float)       # new center and size, in pixels of the drawing
    tilted = pyqtSignal(float)               # by this many degrees, clockwise
    turned = pyqtSignal(float, float)        # by this many degrees, to the right and down
    palm_wanted = pyqtSignal()
    light_moved = pyqtSignal(object)         # the new light, as the hand sees it
    done = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self, view, canvas, page):
        super().__init__(canvas)
        self._view, self._page = view, QRectF(page)
        self._hand = None                    # see show_hand
        self._over = self._dragging = self._seen = None
        self._passing = self._space = False  # the canvas gets the pointer, not the tools
        self._tapped = QElapsedTimer()
        self._knob_below = self._on_left = False
        self._zoom, self._turned = 0, None   # how the canvas is zoomed, and rotated or mirrored
        self._near = self._place = None      # where the card belongs, see _place_card
        self._glide = QPointF()
        self._card = QRectF(0, 0, *CARD)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self.setMouseTracking(True)
        canvas.installEventFilter(self)
        self._look = QTimer(self)
        self._look.timeout.connect(self._follow_canvas)

    def show_hand(self, box, center, size, tilt, turn, light):
        """The box is the hand without its tilt, compared to its size and counted from its center."""
        hand = QRectF(box), QPointF(*center), size, tilt, turn, tuple(light)
        if sip.isdeleted(self) or hand == self._hand:      # Krita deletes it together with the canvas
            return
        self._hand = hand
        self._arrange()
        if not self._look.isActive():
            self._look.start(LOOK_EVERY)
            self.show()

    def remove(self):
        if not sip.isdeleted(self):
            self._look.stop()
            self.parentWidget().removeEventFilter(self)
            self.hide()
            self.deleteLater()

    # -- where everything is ----------------------------------------------------------------

    def _follow_canvas(self):
        if abs(self._glide.x()) + abs(self._glide.y()) > 0:
            self._glide *= .7
            if hypot(self._glide.x(), self._glide.y()) < 1:
                self._glide = QPointF()
            self._arrange()
        elif (self._to_screen(), self.parentWidget().size()) != self._seen:
            self._arrange()

    def _to_screen(self):
        return self._view.flakeToImageTransform().inverted()[0] * self._view.flakeToCanvasTransform()

    def _arrange(self):
        room = self.parentWidget().rect()
        if self.geometry() != room:
            self.setGeometry(room)
        self._screen = screen = self._to_screen()
        self._seen = screen, room.size()
        zoom = abs(screen.determinant()) ** .5 or 1
        turned = QTransform(screen.m11() / zoom, screen.m12() / zoom, screen.m21() / zoom, screen.m22() / zoom, 0, 0)
        if (zoom, turned) != (self._zoom, self._turned):
            self._zoom, self._turned, self._near = zoom, turned, None
        self._place_frame()
        self._place_card()
        self._set_mask()
        self.update()

    def _place_frame(self):
        box, center, size, tilt, _, _ = self._hand
        self._middle = self._screen.map(center)
        self._to_drawing = QTransform().translate(center.x(), center.y()).rotate(tilt).scale(size, size)
        exact = [(self._to_drawing * self._screen).map(p) for p in _corners(box)]
        across, down = _direction(exact[0], exact[1]), _direction(exact[0], exact[3])
        wide = max(SPACE, (SMALLEST - _length(exact[1] - exact[0])) / 2)
        tall = max(SPACE, (SMALLEST - _length(exact[3] - exact[0])) / 2)
        self._frame = [p + across * wide * x + down * tall * y
                       for p, (x, y) in zip(exact, ((-1, -1), (1, -1), (1, 1), (-1, 1)))]
        tl, tr, br, bl = self._frame
        above, below = (tl + tr) / 2, (bl + br) / 2
        if not self._dragging:
            seen = QRectF(self.rect()).adjusted(GRAB, GRAB, -GRAB, -GRAB)
            self._knob_below = not seen.contains(above - down * STEM) and seen.contains(below + down * STEM)
        self._stem = (below, below + down * STEM) if self._knob_below else (above, above - down * STEM)

    def _place_card(self):
        """Beside the hand. It stays put while the hand turns, unless the hand would end up under it."""
        if self._dragging == 'grip':
            return
        size = self._hand[2] * self._zoom
        around = QPolygonF(self._frame + [self._stem[1]]).boundingRect()
        now = [(around.left() - self._middle.x()) / size, (around.top() - self._middle.y()) / size,
               (around.right() - self._middle.x()) / size, (around.bottom() - self._middle.y()) / size]
        fresh = self._near is None
        if fresh:
            self._near = now
        corner = self._card_corner(size)
        in_the_way = around.intersects(QRectF(corner, self._card.size()))
        if in_the_way and not self._dragging and not self._place and not fresh and self._near != now:
            self._near = now
            self._glide = self._card.topLeft() - self._card_corner(size)
            corner = self._card_corner(size)
        self._card.moveTopLeft(corner + self._glide)

    def _card_corner(self, size):
        left, top, right, bottom = (k * size + m for k, m in zip(
            self._near, (self._middle.x(), self._middle.y()) * 2))
        width, height = CARD
        if self._place:
            x, y = _position(self._place[0], left, right), _position(self._place[1], top, bottom)
        else:
            on_left = right + AWAY + width > self.width() and left - AWAY - width >= 0
            x = left - AWAY - width if on_left else right + AWAY
            y = top + STEM
            if on_left != self._on_left:
                self._on_left = on_left
                self._glide = self._card.topLeft() - self._inside(x, y) if self.isVisible() else QPointF()
        return self._inside(x, y)

    def _inside(self, x, y):
        """Never out of sight."""
        return QPointF(round(max(4, min(self.width() - CARD[0] - 4, x))),
                       round(max(4, min(self.height() - CARD[1] - 4, y))))

    def _set_mask(self):
        """Everywhere else, strokes still reach the canvas."""
        lines = QPainterPath()
        lines.addPolygon(QPolygonF(self._frame + self._frame[:1]))
        lines.moveTo(self._stem[0])
        lines.lineTo(self._stem[1])
        thick = QPainterPathStroker()
        thick.setWidth(8)
        shape = QRegion(QPolygonF(self._frame).toPolygon())
        shape += QRegion(thick.createStroke(lines).toFillPolygon().toPolygon(), Qt.FillRule.WindingFill)
        for spot in self._frame + [self._stem[1]]:
            shape += QRegion(QRect(int(spot.x()) - GRAB, int(spot.y()) - GRAB, 2 * GRAB, 2 * GRAB),
                             QRegion.RegionType.Ellipse)
        self.setMask(shape + QRegion(self._card.toAlignedRect().adjusted(-1, -1, 1, 1)))

    def _part_at(self, position):
        if self._card.contains(position):
            spot = position - self._card.topLeft()
            for name, box in (('grip', GRIP), ('cancel', CANCEL), ('done', DONE)):
                if box.contains(spot):
                    return name
            for name, ball in (('light', LIGHT), ('turn', TURN)):
                if _length(spot - ball) <= BALL + 5:
                    return name
            return 'card'
        if _length(position - self._stem[1]) <= GRAB:
            return 'tilt'
        nearest = min(range(4), key=lambda i: _length(position - self._frame[i]))
        if _length(position - self._frame[nearest]) <= GRAB:
            return nearest
        return 'move'

    # -- painting --------------------------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_frame(painter)
        painter.translate(self._card.topLeft())
        self._paint_card(painter)

    def _paint_frame(self, painter):
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for pen in (QPen(HALO, 4), QPen(BLUE, 1.6)):
            painter.setPen(pen)
            painter.drawPolygon(QPolygonF(self._frame))
            painter.drawLine(*self._stem)
        lit = self._dragging if self._dragging is not None else self._over
        for i, corner in enumerate(self._frame):
            painter.setPen(QPen(BLUE, 1.6))
            painter.setBrush(YELLOW if lit == i else Qt.GlobalColor.white)
            painter.drawEllipse(corner, 6, 6)
        painter.setBrush(YELLOW if lit == 'tilt' else Qt.GlobalColor.white)
        knob = self._stem[1]
        painter.drawEllipse(knob, 10, 10)
        # A round arrow.
        painter.setPen(QPen(QColor(45, 43, 40), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(knob.x() - 5, knob.y() - 5, 10, 10), 60 * 16, 270 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(45, 43, 40))
        tip = knob + QPointF(2.5, -4.3)
        painter.drawPolygon(QPolygonF([tip + QPointF(-1.2, -3), tip + QPointF(3, .6), tip + QPointF(-1.8, 2.6)]))

    def _paint_card(self, painter):
        painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
        painter.setBrush(QColor(48, 46, 43, 240))
        painter.drawRoundedRect(QRectF(.5, .5, CARD[0] - 1, CARD[1] - 1), 10, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 230 if self._over == 'grip' else 120))
        for i in (-1, 0, 1):
            painter.drawEllipse(GRIP.center() + QPointF(i * 7, 1), 1.6, 1.6)
        light, turn = self._hand[5], self._hand[4]
        seen = self._turned.map(QPointF(light[0], -light[1]))
        paint_ball(painter, LIGHT, BALL, (seen.x(), -seen.y(), light[2]))
        self._paint_turn_ball(painter, turn)
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255, 215))
        for ball, name in ((LIGHT, 'Light'), (TURN, 'Turn')):
            painter.drawText(QRectF(0, ball.y() + BALL + 2, CARD[0], 17), Qt.AlignmentFlag.AlignCenter, name)
        self._paint_buttons(painter)

    def _paint_turn_ball(self, painter, turn):
        """Rings around a ball that turn together with the hand."""
        shine = QRadialGradient(TURN - QPointF(8, 9), BALL * 1.7)
        shine.setColorAt(0, QColor(122, 134, 150))
        shine.setColorAt(1, QColor(50, 55, 64))
        lit = self._over == 'turn' or self._dragging == 'turn'
        painter.setPen(QPen(YELLOW if lit else QColor(28, 27, 25, 150), 2))
        painter.setBrush(shine)
        painter.drawEllipse(TURN, BALL - 1, BALL - 1)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        turn = mx.multiply(turn, RINGS)
        for a, b in ((0, 1), (1, 2), (2, 0)):
            ring = []
            for i in range(49):
                spot = [0, 0, 0]
                spot[a], spot[b] = cos(i * pi / 24), sin(i * pi / 24)
                x, y, z = (sum(turn[r][k] * spot[k] for k in range(3)) for r in range(3))
                ring.append((self._turned.map(QPointF(x, -y)) * (BALL - 3) + TURN, z))
            for (p, z), (q, _) in zip(ring, ring[1:]):
                painter.setPen(QPen(QColor(255, 255, 255, 215 if z > 0 else 60), 1.5, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.FlatCap))
                painter.drawLine(p, q)

    def _paint_buttons(self, painter):
        palette = self.palette()
        for name, box in (('cancel', CANCEL), ('done', DONE)):
            color = palette.color(QPalette.ColorRole.Highlight) if name == 'done' else QColor(88, 85, 80)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color.lighter(118) if self._over == name else color)
            painter.drawRoundedRect(box, 6, 6)
            mark, c = QPainterPath(), box.center()
            for points in (((-5, 0), (-1.5, 4), (5.5, -4)),) if name == 'done' else (
                    ((-4, -4), (4, 4)), ((4, -4), (-4, 4))):
                mark.moveTo(c + QPointF(*points[0]))
                for point in points[1:]:
                    mark.lineTo(c + QPointF(*point))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(text_on(palette) if name == 'done' else Qt.GlobalColor.white, 2, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(mark)

    # -- mouse, pen and finger ---------------------------------------------------------------------

    def eventFilter(self, canvas, event):
        """Holding Space moves the canvas in Krita, also when the pointer is on the hand."""
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space = event.type() == QEvent.Type.KeyPress
        elif event.type() == QEvent.Type.FocusOut:
            self._space = False
        return False

    def event(self, event):
        # Take pen and finger events too. Krita would paint with the ones we leave.
        kind = event.type()
        if kind in (QEvent.Type.TabletPress, QEvent.Type.TabletMove, QEvent.Type.TabletRelease):
            where, left = pointer_at(event), event.button() == Qt.MouseButton.LeftButton
        elif kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            fingers = fingers_at(event)
            where, left = fingers[0] if fingers else None, True
        else:
            return super().event(event)
        if kind in (QEvent.Type.TabletPress, QEvent.Type.TouchBegin) and where is not None:
            # Qt only finds double-clicks for the mouse.
            again = self._tapped.isValid() and self._tapped.elapsed() < QApplication.doubleClickInterval()
            self._tapped.start()
            taken = self._press(where, left) if not again or not left else self._tap_twice(where)
        elif kind in (QEvent.Type.TabletMove, QEvent.Type.TouchUpdate) and where is not None:
            taken = self._move(where)
        else:
            taken = self._release(where)
        event.setAccepted(taken)
        return taken

    def mousePressEvent(self, event):
        event.setAccepted(self._press(pointer_at(event), event.button() == Qt.MouseButton.LeftButton))

    def mouseMoveEvent(self, event):
        event.setAccepted(self._move(pointer_at(event)))

    def mouseReleaseEvent(self, event):
        event.setAccepted(self._release(pointer_at(event)))

    def mouseDoubleClickEvent(self, event):
        left = event.button() == Qt.MouseButton.LeftButton
        event.setAccepted(self._tap_twice(pointer_at(event)) if left else self._press(pointer_at(event), left))

    def wheelEvent(self, event):
        # Zoom the canvas. Both start at the same corner, so the position is right too.
        QApplication.sendEvent(self.parentWidget(), event)

    def leaveEvent(self, event):
        self._over = None
        self.update()

    def _tap_twice(self, position):
        part = self._part_at(position)
        if part == 'light':
            self.light_moved.emit(DEFAULT_LIGHT)
        elif part == 'turn':
            self.palm_wanted.emit()
        else:
            return self._press(position, True)
        return True

    def _press(self, position, left):
        self._passing = not left or self._space
        if self._passing:
            return False
        self._dragging = self._part_at(position)
        self._from = self._last = position
        self._start = self._hand, self._screen.inverted()[0], self._card.topLeft()
        if self._dragging == 'light':
            self._move(position)
        elif self._dragging in ('turn', 'grip'):
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.update()
        return True

    def _move(self, position):
        if self._passing:
            return False
        part = self._dragging
        if part is None:
            self._show_what_is_under(position)
        elif part == 'move':
            self._drag_hand(position)
        elif part == 'tilt':
            self._drag_tilt(position)
        elif part == 'turn':
            way = self._turned.inverted()[0].map(position - self._last) * TURN_SPEED
            self.turned.emit(way.x(), way.y())
        elif part == 'light':
            offset = position - self._card.topLeft() - LIGHT
            self.light_moved.emit(light_at(self._turned.inverted()[0].map(offset), BALL))
        elif part == 'grip':
            corner = self._start[2] + position - self._from
            self._card.moveTopLeft(self._inside(corner.x(), corner.y()))
            self._set_mask()
            self.update()
        elif isinstance(part, int):
            self._drag_corner(part, position)
        self._last = position
        return True

    def _release(self, position):
        if self._passing:
            self._passing = False
            return False
        part, self._dragging = self._dragging, None
        if part == 'grip':
            size, m = self._hand[2] * self._zoom, self._middle
            left, top, right, bottom = (k * size + c for k, c in zip(self._near, (m.x(), m.y()) * 2))
            self._place = _describe(self._card.left(), left, right), _describe(self._card.top(), top, bottom)
        self._arrange()
        if position is not None:
            self._show_what_is_under(position)
            if part in ('done', 'cancel') and self._over == part:
                (self.done if part == 'done' else self.cancelled).emit()
        return True

    def _drag_hand(self, position):
        (_, center, size, *_), to_drawing, _ = self._start
        spot = center + to_drawing.map(position) - to_drawing.map(self._from)
        page = self._page
        self.placed.emit((max(page.left(), min(page.right(), spot.x())),
                          max(page.top(), min(page.bottom(), spot.y()))), size)

    def _drag_corner(self, i, position):
        """The corner follows the pointer, and the corner across from it stays where it is."""
        (box, center, size, tilt, *_), to_drawing, _ = self._start
        place = QTransform().translate(center.x(), center.y()).rotate(tilt).scale(size, size)
        corners = [place.map(p) for p in _corners(box)]
        fixed, diagonal = corners[(i + 2) % 4], corners[i] - corners[(i + 2) % 4]
        way = to_drawing.map(position) - to_drawing.map(self._from)
        grow = 1 + QPointF.dotProduct(way, diagonal) / QPointF.dotProduct(diagonal, diagonal)
        grow = max(MIN_SIZE / size, min(MAX_SIZE / size, grow))
        spot = fixed + (center - fixed) * grow
        self.placed.emit((spot.x(), spot.y()), size * grow)

    def _drag_tilt(self, position):
        (_, center, _, tilt, *_), to_drawing, _ = self._start
        a, b = to_drawing.map(self._from) - center, to_drawing.map(position) - center
        wanted = tilt + degrees(atan2(b.y(), b.x()) - atan2(a.y(), a.x()))
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            wanted = round(wanted / STEP) * STEP
        self.tilted.emit(wanted - self._hand[3])

    def _show_what_is_under(self, position):
        part, shape = self._part_at(position), Qt.CursorShape
        if isinstance(part, int):
            way = self._frame[part] - self._middle
            angle = degrees(atan2(way.y(), way.x())) % 180
            cursor = (shape.SizeHorCursor, shape.SizeFDiagCursor, shape.SizeVerCursor, shape.SizeBDiagCursor)[
                round(angle / 45) % 4]
        else:
            cursor = {'move': shape.SizeAllCursor, 'card': shape.ArrowCursor, 'turn': shape.OpenHandCursor,
                      'grip': shape.OpenHandCursor}.get(part, shape.PointingHandCursor)
        self.setCursor(cursor)
        if part != self._over:
            self._over = part
            self.setToolTip('Drag to resize the hand' if isinstance(part, int) else TIPS.get(part, ''))
            self.update()


def tools_over_canvas(window, document):
    """Tools on the canvas that is open now. None when there is no canvas to put them on."""
    view = window.activeView() if window else None
    area = window.qwindow().findChild(QMdiArea) if view else None
    page = area.currentSubWindow() if area else None
    if page is None:
        return None
    for scroller in page.findChildren(QAbstractScrollArea):
        if scroller.metaObject().className() == 'KisCanvasController':
            for canvas in scroller.viewport().children():
                if isinstance(canvas, QWidget) and canvas.isVisible():
                    return CanvasTools(view, canvas, document.bounds())
    return None


def _corners(box):
    return box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()


def _length(way):
    return hypot(way.x(), way.y())


def _direction(a, b):
    return (b - a) / (_length(b - a) or 1)


def _describe(value, low, high):
    """A place beside the hand keeps its distance when zooming. A place on the hand keeps its share."""
    if value < low:
        return 'before', value - low
    if value > high:
        return 'after', value - high
    return 'on', (value - low) / ((high - low) or 1)


def _position(place, low, high):
    where, amount = place
    return {'before': low + amount, 'after': high + amount, 'on': low + (high - low) * amount}[where]
