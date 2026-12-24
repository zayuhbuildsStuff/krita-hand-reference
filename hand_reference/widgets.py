# SPDX-License-Identifier: GPL-3.0-or-later
"""The small building blocks of the panel. Colors follow the Krita theme."""
from .qt import (QAbstractButton, QColor, QEvent, QHBoxLayout, QLabel, QPainter, QPalette, QPen, QPointF,
                 QRectF, QSize, QSizePolicy, QSlider, Qt, QWidget, pointer_at, pyqtSignal)

EDGE = 12        # space around the panel's content
GAP = 8          # space between things
LABEL = 76       # width of the label column
CONTROL = 28     # height of buttons and choices
RADIUS = 6


def mix(a, b, t):
    return QColor(*(int(x + (y - x) * t) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


def tint(widget, amount):
    """The panel's background, moved a bit toward its text color."""
    palette = widget.palette()
    return mix(palette.color(QPalette.ColorRole.Window), palette.color(QPalette.ColorRole.WindowText), amount)


def text_on(palette):
    """The theme's text color for highlighted parts, or black or white if that is hard to read."""
    def brightness(color):
        r, g, b = (x / 12.92 if x <= .04 else ((x + .055) / 1.055) ** 2.4 for x in color.getRgbF()[:3])
        return .2126 * r + .7152 * g + .0722 * b

    def contrast(color):
        low, high = sorted((brightness(color), brightness(palette.color(QPalette.ColorRole.Highlight))))
        return (high + .05) / (low + .05)

    wanted = palette.color(QPalette.ColorRole.HighlightedText)
    return wanted if contrast(wanted) >= 3 else max(QColor(25, 25, 25), QColor(255, 255, 255), key=contrast)


class _KeyFocus:
    """Shows a focus ring only when the keyboard is used."""
    _ring = False

    def focusInEvent(self, event):
        self._ring = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._ring = False
        super().focusOutEvent(event)


class Choice(_KeyFocus, QWidget):
    """A row of options where one is chosen. Set on_picture when it floats over the 3D view."""
    picked = pyqtSignal(object)

    def __init__(self, options, value=None, on_picture=False, tips=()):
        super().__init__()
        self._options, self.value, self._on_picture, self._tips = options, value, on_picture, tips
        self._hover = -1
        self.short = False       # show only first letters
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedHeight(24 if on_picture else CONTROL)
        size = QSizePolicy.Policy
        self.setSizePolicy(size.Fixed if on_picture else size.Expanding, size.Fixed)

    def set_value(self, value):
        self.value = value
        self.update()

    def sizeHint(self):
        widest = max(self.fontMetrics().horizontalAdvance(name[:1] if self.short else name)
                     for name, _ in self._options)
        return QSize((widest + 16) * len(self._options), self.height())

    def minimumSizeHint(self):
        return QSize(40, self.height()) if not self._on_picture else self.sizeHint()

    def _cell(self, i):
        width = self.width() / len(self._options)
        return QRectF(i * width, 0, width, self.height())

    def _at(self, position):
        return max(0, min(len(self._options) - 1, int(position.x() * len(self._options) / max(1, self.width()))))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        if self._on_picture:
            track, text = QColor(28, 27, 25, 150), QColor(255, 255, 255, 225)
            chosen, chosen_text = QColor(255, 255, 255, 235), QColor(35, 34, 32)
            hover = QColor(255, 255, 255, 36)
        else:
            track, text = tint(self, .09), palette.color(QPalette.ColorRole.WindowText)
            chosen, chosen_text = palette.color(QPalette.ColorRole.Highlight), text_on(palette)
            hover = tint(self, .17)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        for i, (name, value) in enumerate(self._options):
            cell = self._cell(i)
            is_chosen = value == self.value and self.value is not None
            if is_chosen or i == self._hover:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(chosen if is_chosen else hover)
                painter.drawRoundedRect(cell.adjusted(2, 2, -2, -2), RADIUS - 2, RADIUS - 2)
            painter.setPen(chosen_text if is_chosen else text)
            painter.drawText(cell, Qt.AlignmentFlag.AlignCenter, self.fontMetrics().elidedText(
                name[:1] if self.short else name, Qt.TextElideMode.ElideRight, int(cell.width()) - 4))
        if self._ring:
            _focus_ring(painter, self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pick(self._at(pointer_at(event)))

    def mouseMoveEvent(self, event):
        self._hover = self._at(pointer_at(event))
        self.setToolTip(self._tips[self._hover] if self._tips else '')
        self.update()

    def leaveEvent(self, event):
        self._hover = -1
        self.update()

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        values = [value for _, value in self._options]
        now = values.index(self.value) if self.value in values else -1 if step > 0 else len(values)
        self._pick(max(0, min(len(values) - 1, now + step)))

    def _pick(self, i):
        self.set_value(self._options[i][1])
        self.picked.emit(self.value)


class Card(_KeyFocus, QAbstractButton):
    """A picture with a name under it."""
    removed = pyqtSignal()
    PICTURE = 50

    def __init__(self, name, removable=False, plus=False):
        super().__init__()
        self.setText(name)
        self.setCheckable(not plus)
        font = self.font()
        font.setPointSizeF(font.pointSizeF() * .92)
        self.setFont(font)
        self._removable, self._plus, self.picture = removable, plus, None
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)

    def sizeHint(self):
        name = min(self.fontMetrics().horizontalAdvance(self.text()) + 8, 84)
        return QSize(max(self.PICTURE + 8, name), self.PICTURE + 8 + self.fontMetrics().height())

    def set_picture(self, picture):
        self.picture = picture
        self.update()

    def _cross(self):
        return QRectF(self.width() - 19, 3, 16, 16)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette, area = self.palette(), QRectF(self.rect()).adjusted(1, 1, -1, -1)
        highlight = palette.color(QPalette.ColorRole.Highlight)
        color = None
        if self.isChecked():
            color = mix(palette.color(QPalette.ColorRole.Window), highlight, .45)
        elif self.underMouse():
            color = tint(self, .12)
        if color:
            painter.setPen(QPen(highlight, 2) if self.isChecked() else Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(area, RADIUS, RADIUS)
        size = self.PICTURE
        box = QRectF((self.width() - size) / 2, 4, size, size)
        if self._plus:
            painter.setPen(QPen(tint(self, .45), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(8, 8, -8, -8), RADIUS, RADIUS)
            painter.setPen(QPen(tint(self, .8), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            c = box.center()
            painter.drawLine(c - QPointF(6, 0), c + QPointF(6, 0))
            painter.drawLine(c - QPointF(0, 6), c + QPointF(0, 6))
        elif self.picture:
            painter.drawPixmap(box.topLeft(), self.picture)
        painter.setPen(palette.color(QPalette.ColorRole.WindowText))
        label = QRectF(2, 4 + size, self.width() - 4, self.fontMetrics().height())
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, int(label.width())))
        if self._removable and self.underMouse():
            cross = self._cross()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(28, 27, 25, 190))
            painter.drawEllipse(cross)
            painter.setPen(QPen(Qt.GlobalColor.white, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            c = cross.center()
            painter.drawLine(c - QPointF(3, 3), c + QPointF(3, 3))
            painter.drawLine(c - QPointF(3, -3), c + QPointF(3, -3))
        if self._ring:
            _focus_ring(painter, self)

    def mousePressEvent(self, event):
        if self._removable and self._cross().contains(pointer_at(event)):
            self.removed.emit()
            return
        super().mousePressEvent(event)


class Grid(QWidget):
    """Cards in as many columns as fit."""

    def __init__(self, space=4):
        super().__init__()
        self._cards, self._space = [], space
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_cards(self, cards):
        self._cards = cards
        for card in cards:
            card.setParent(self)
            card.show()
        self._arrange()

    def _columns(self, width):
        smallest = max(card.sizeHint().width() for card in self._cards)
        return max(1, min(len(self._cards), (width + self._space) // (smallest + self._space)))

    def height_for(self, width):
        if not self._cards:
            return 0
        rows = -(-len(self._cards) // self._columns(width))
        return rows * (self._cards[0].sizeHint().height() + self._space) - self._space

    def _arrange(self):
        if not self._cards:
            return
        columns, tall = self._columns(self.width()), self._cards[0].sizeHint().height()
        wide = (self.width() - self._space * (columns - 1)) / columns
        for i, card in enumerate(self._cards):
            x = round(i % columns * (wide + self._space))
            card.setGeometry(x, i // columns * (tall + self._space), int(wide), tall)
        self.setFixedHeight(self.height_for(self.width()))

    def resizeEvent(self, event):
        self._arrange()


class Swatch(_KeyFocus, QAbstractButton):
    def __init__(self, color):
        super().__init__()
        self._color = QColor.fromRgbF(*color)
        self.setCheckable(True)
        self.setFixedSize(CONTROL, CONTROL)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QRectF(self.rect()).center()
        if self.isChecked():
            painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Highlight), 2.5))
            painter.drawEllipse(center, 12.5, 12.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(center, 9.5, 9.5)
        if self._ring:
            _focus_ring(painter, self)


class Button(_KeyFocus, QAbstractButton):
    """A plain button. The main one is filled with the theme's highlight color."""

    def __init__(self, text, main=False, height=CONTROL):
        super().__init__()
        self.setText(text)
        self._main = main
        self.setFixedHeight(height)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        size = QSizePolicy.Policy
        self.setSizePolicy(size.Expanding if main else size.Preferred, size.Fixed)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 24, self.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        color, text = tint(self, .12), palette.color(QPalette.ColorRole.WindowText)
        if self._main:
            color, text = palette.color(QPalette.ColorRole.Highlight), text_on(palette)
            font = self.font()
            font.setBold(True)
            painter.setFont(font)
        if not self.isEnabled():
            color, text = tint(self, .05), tint(self, .4)
        elif self.isDown():
            color = color.darker(118)
        elif self.underMouse():
            color = color.lighter(112)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        painter.setPen(text)
        painter.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self.text())
        if self._ring:
            _focus_ring(painter, self, text)


class AddButton(_KeyFocus, QAbstractButton):
    """The main button, with a small arrow part that opens the options."""
    options_wanted = pyqtSignal()
    ARROW = 32

    def __init__(self, text):
        super().__init__()
        self.setText(text)
        self.setFixedHeight(38)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _on_arrow(self, x):
        return x >= self.width() - self.ARROW

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette, area = self.palette(), QRectF(self.rect())
        color, text = palette.color(QPalette.ColorRole.Highlight), text_on(palette)
        if self.isDown():
            color = color.darker(118)
        elif self.underMouse():
            color = color.lighter(110)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(area, RADIUS, RADIUS)
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(text)
        painter.drawText(area.adjusted(4, 0, -self.ARROW - 4, 0), Qt.AlignmentFlag.AlignCenter, painter.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, self.width() - self.ARROW - 8))
        faint = QColor(text)
        faint.setAlpha(80)
        painter.setPen(QPen(faint, 1))
        x = area.right() - self.ARROW
        painter.drawLine(QPointF(x, 9), QPointF(x, area.height() - 9))
        painter.setPen(QPen(text, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        c = QPointF(area.right() - self.ARROW / 2, area.center().y())
        painter.drawPolyline(c + QPointF(-4, -2), c + QPointF(0, 2), c + QPointF(4, -2))
        if self._ring:
            _focus_ring(painter, self, text)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            self.setToolTip('Choose size, fading and layers' if self._on_arrow(event.pos().x())
                            else 'Put this hand on your drawing')
        return super().event(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._on_arrow(pointer_at(event).x()):
            self.options_wanted.emit()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Down:
            self.options_wanted.emit()
            return
        super().keyPressEvent(event)


def row(name, control):
    """A label and a control, lined up with the other rows."""
    line = QHBoxLayout()
    line.setSpacing(GAP)
    label = QLabel(name)
    label.setFixedWidth(LABEL)
    line.addWidget(label)
    if isinstance(control, QWidget):
        line.addWidget(control, 1)
    else:
        line.addLayout(control, 1)
    return line


def slider(low, high, value):
    made = QSlider(Qt.Orientation.Horizontal)
    made.setRange(low, high)
    made.setValue(int(value))
    made.setFixedHeight(CONTROL)
    return made


def _focus_ring(painter, widget, color=None):
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(color or widget.palette().color(QPalette.ColorRole.WindowText), 1, Qt.PenStyle.DotLine))
    painter.drawRoundedRect(QRectF(widget.rect()).adjusted(1.5, 1.5, -1.5, -1.5), RADIUS - 1, RADIUS - 1)
