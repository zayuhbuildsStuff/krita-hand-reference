# SPDX-License-Identifier: GPL-3.0-or-later
"""The live 3D picture: turn the hand, bend its fingers, move the light."""
from math import hypot

from . import matrix as mx
from .hand_model import FINGERS, finger_bones
from .light_ball import DEFAULT_LIGHT, HELP, light_at, paint_ball
from .poses import blend, joint_limits
from .qt import (QColor, QEasingCurve, QPainter, QPalette, QPointF, QRadialGradient, QRectF, QSizePolicy, Qt,
                 QTimer, QVariantAnimation, QWidget, pointer_at, pyqtSignal)
from .widgets import EDGE, Choice, text_on

STRIP = 28           # height of the 'Editing' strip
BAR = 24             # height of the buttons on the picture
NARROW = 280         # below this width everything on the picture gets smaller
CENTERED = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
REACH = 26           # how close the pointer must be to grab a finger
SIDES = [('Palm', 'palm'), ('Back', 'back'), ('Side', 'side'), ('Front', 'front')]
SIDE_TIPS = ('Look at the palm', 'Look at the back of the hand', 'Look from the thumb side',
             'Fingers point at you')


def turn_for(side, left_hand):
    flip = -1 if left_hand else 1
    if side == 'front':
        return mx.multiply(mx.rotation('y', -22 * flip), mx.rotation('x', 62))
    return mx.rotation('y', {'palm': 0, 'back': 180, 'side': -72}[side] * flip)


class HandView(QWidget):
    changed = pyqtSignal()               # the hand looks different now
    turned = pyqtSignal()                # the artist turned it by hand
    side_picked = pyqtSignal(bool)       # left or right hand
    view_picked = pyqtSignal()           # Palm, Back, Side or Front
    finger_picked = pyqtSignal(str)
    finger_dragged = pyqtSignal()
    finger_clicked = pyqtSignal(str)     # while not bending

    def __init__(self, renderer, view, pose):
        super().__init__()
        self._renderer, self._view, self.pose = renderer, view, pose
        self._last, self._dragging, self._grab = None, None, None
        self._bending, self._editing = False, ''
        self._message, self._message_strength, self._message_stays = '', 0.0, False
        self._pressed_at = QPointF()
        self.setMinimumSize(180, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

        self._hand = Choice([('Left', True), ('Right', False)], view.left_hand, on_picture=True,
                            tips=('Left hand', 'Right hand'))
        self._hand.setParent(self)
        self._hand.picked.connect(self._pick_hand)
        self._sides = Choice(SIDES, 'palm', on_picture=True, tips=SIDE_TIPS)
        self._sides.setParent(self)
        self._sides.picked.connect(self.look_from)

        self._pose_motion = _motion(self, 200, self._step_pose)
        self._turn_motion = _motion(self, 260, self._step_turn)
        self._frame_motion = _motion(self, 200, self._step_frame)
        self._frame_motion.finished.connect(self._release_frame)
        self._message_motion = _motion(self, 350, self._step_message)
        self._message_timer = QTimer(self)
        self._message_timer.setSingleShot(True)
        self._message_timer.timeout.connect(self.hide_message)

    # -- called by the panel -------------------------------------------------

    def refresh(self):
        self.update()
        self.changed.emit()

    def view_loaded(self):
        """The panel put other choices in the view."""
        self._hand.set_value(self._view.left_hand)
        self._sides.set_value(None)
        self.refresh()

    def set_editing(self, name):
        """Show which hand on the canvas this picture belongs to. Empty when it is a new hand."""
        self._editing = name
        self.resizeEvent(None)
        self.update()

    def show_pose(self, pose):
        """Move the fingers smoothly into a new pose."""
        self._pose_from, self._pose_to = dict(self.pose), pose
        self._pose_motion.stop()
        self._pose_motion.start()

    def follow(self, pose, turn, left):
        """Copy a real hand. Without a turn the hand keeps its angle."""
        self.pose.update(pose)
        if left != self._view.left_hand:
            self._view.left_hand = left
            self._hand.set_value(left)
            self._mirror_turn()
        if turn:
            self._view.turn, self._view.tilt = turn, 0.0
            self._sides.set_value(None)
        self.refresh()

    def turn_by(self, right, down):
        self.finish_motion()
        self._view.roll_over(right, down)
        self._sides.set_value(None)
        self.refresh()

    def tilt_by(self, degrees):
        self.finish_motion()
        self._view.lean(degrees)
        self._sides.set_value(None)
        self.refresh()

    def finish_motion(self):
        """Jump to the end of any movement, so what is drawn is final."""
        for motion in (self._pose_motion, self._turn_motion, self._frame_motion):
            if motion.state() == QVariantAnimation.State.Running:
                motion.setCurrentTime(motion.duration())

    def set_bending(self, on, finger):
        """While bending, dragging a finger moves that finger."""
        self._bending = on
        self._view.picked = finger if on else None
        self._view.pick_color = self.palette().color(QPalette.ColorRole.Highlight).getRgbF()[:3]
        self.update()

    def say(self, message, seconds=0):
        """Show a short message on the picture. It stays when seconds is 0."""
        self._message_timer.stop()
        self._message_motion.stop()
        self._message, self._message_strength, self._message_stays = message, 1.0, not seconds
        if seconds:
            self._message_timer.start(int(seconds * 1000))
        self.update()

    def hide_message(self):
        if self._message and self._message_motion.state() != QVariantAnimation.State.Running:
            self._message_timer.stop()
            self._message_motion.start()

    # -- movement --------------------------------------------------------------

    def _step_pose(self, t):
        self.pose.update(self._pose_to if t >= 1 else blend(self._pose_from, self._pose_to, t))
        self.refresh()

    def _step_turn(self, t):
        self._view.turn = mx.between(self._turn_from, self._turn_to, t)
        self._view.tilt = self._tilt_from * (1 - t)
        self.refresh()

    def _step_frame(self, t):
        (a, ra), (b, rb) = self._frame_from, self._frame_to
        self._view.frame = [x + (y - x) * t for x, y in zip(a, b)], ra + (rb - ra) * t
        self.update()

    def _release_frame(self):
        self._view.frame = None

    def _step_message(self, t):
        self._message_strength = 1 - t
        if t >= 1:
            self._message = ''
        self.update()

    def look_from(self, side):
        self._sides.set_value(side)
        self._turn_from, self._turn_to = self._view.turn, turn_for(side, self._view.left_hand)
        self._tilt_from = self._view.tilt
        self._view.zoom = 1.0
        self._turn_motion.stop()
        self._turn_motion.start()
        self.view_picked.emit()

    def _mirror_turn(self):
        """The angle that makes the other hand the mirror image of this one."""
        flip = mx.scaling(-1, 1, 1)
        self._view.turn = mx.multiply(flip, self._view.turn, flip)
        self._view.tilt = -self._view.tilt

    def _pick_hand(self, left):
        if left == self._view.left_hand:
            return
        self._view.left_hand = left
        self._mirror_turn()
        self.side_picked.emit(left)
        self.refresh()

    # -- painting ----------------------------------------------------------------

    def _top(self):
        return STRIP if self._editing else 0

    def _hand_height(self):
        """The hand is drawn above the row of buttons, and above a hint while there is one."""
        hint = self._message_box().height() + 10 if self._message and self._message_stays else 0
        return max(80, self.height() - self._top() - BAR - EDGE - int(hint * self._message_strength))

    def _joints(self, pose):
        """All joints as (x, y, depth), with y counted from the top of the hand's area."""
        return self._renderer.joints_on_screen(self._view, pose, self.width(), self._hand_height())

    def resizeEvent(self, event):
        self._hand.short = self.width() < NARROW
        self._hand.setGeometry(EDGE, self._top() + EDGE, self._hand.sizeHint().width(), BAR)
        wide = min(self.width() - 2 * EDGE, 244)
        self._sides.setGeometry((self.width() - wide) // 2, self.height() - EDGE - BAR, wide, BAR)

    def paintEvent(self, event):
        painter = QPainter(self)
        # Toned paper, like artists use, so light and dark skin both stand out.
        paper = QRadialGradient(self.width() / 2, self.height() * .42, max(self.width(), self.height()) * .75)
        paper.setColorAt(0, QColor(146, 142, 134))
        paper.setColorAt(1, QColor(104, 101, 96))
        painter.fillRect(self.rect(), paper)
        scale = self.devicePixelRatioF()
        width, height = max(1, int(self.width() * scale)), max(1, int(self._hand_height() * scale))
        try:
            picture = self._renderer.render(self._view, self.pose, width, height, line_width=1.1 * scale)
        except Exception as error:   # show it in the panel instead of breaking Krita's painting
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(self.rect().adjusted(EDGE, 48, -EDGE, -48), CENTERED,
                             'The 3D view could not start.\n%s' % error)
            return
        picture.setDevicePixelRatio(scale)
        painter.drawImage(0, self._top(), picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._editing:
            self._paint_strip(painter)
        self._paint_light(painter)
        self._paint_message(painter)

    def _paint_strip(self, painter):
        palette, strip = self.palette(), QRectF(0, 0, self.width(), STRIP)
        painter.fillRect(strip, palette.color(QPalette.ColorRole.Highlight))
        painter.setPen(text_on(palette))
        painter.drawText(strip, Qt.AlignmentFlag.AlignCenter, self.fontMetrics().elidedText(
            'Editing: ' + self._editing, Qt.TextElideMode.ElideRight, self.width() - 2 * EDGE))

    def _ball_size(self):
        return 16 if self.width() < NARROW else 22

    def _ball(self):
        size = self._ball_size()
        return QPointF(self.width() - EDGE - size, self._top() + EDGE + size)

    def _paint_light(self, painter):
        ball, center = self._ball_size(), self._ball()
        paint_ball(painter, center, ball, self._view.light)
        if self.width() < NARROW:
            return
        painter.setPen(QColor(255, 255, 255, 225))
        painter.drawText(QRectF(center.x() - 40, center.y() + ball + 1, 80, 18), Qt.AlignmentFlag.AlignCenter, 'Light')

    def _message_box(self):
        room = self.width() - 2 * EDGE - 24
        text = self.fontMetrics().boundingRect(0, 0, room, 200, CENTERED, self._message)
        box = QRectF(0, 0, text.width() + 24, text.height() + 12)
        box.moveCenter(QPointF(self.width() / 2, 0))
        box.moveBottom(self.height() - EDGE - BAR - 10)
        return box

    def _paint_message(self, painter):
        if not self._message:
            return
        box = self._message_box()
        painter.setOpacity(self._message_strength)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(28, 27, 25, 205))
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(box, CENTERED, self._message)
        painter.setOpacity(1)

    # -- mouse and pen -------------------------------------------------------------

    def _on_light(self, position):
        offset = position - self._ball()
        return hypot(offset.x(), offset.y()) <= self._ball_size() + 5

    def _finger_at(self, position):
        spots, position = self._joints(self.pose), position - QPointF(0, self._top())
        best, found = REACH, None
        for finger in FINGERS:
            first, last = finger_bones(finger)
            for i in range(first, last):
                (x0, y0, d0), (x1, y1, d1) = spots[i], spots[i + 1]
                dx, dy = x1 - x0, y1 - y0
                t = ((position.x() - x0) * dx + (position.y() - y0) * dy) / (dx * dx + dy * dy or 1)
                t = max(0.0, min(1.0, t))
                away = hypot(position.x() - x0 - dx * t, position.y() - y0 - dy * t)
                away += (d0 + (d1 - d0) * t) * 8      # of two overlapping fingers, take the near one
                nearest = min(d for _, _, d in spots) * 8
                if away - nearest < best:
                    best, found = away - nearest, finger
        return found

    def mousePressEvent(self, event):
        self.finish_motion()
        self._last = self._pressed_at = pointer_at(event)
        if event.button() == Qt.MouseButton.RightButton:
            self._dragging = 'roll'
        elif self._on_light(self._last):
            self._dragging = 'light'
            self._move_light(self._last)
            self.refresh()
        else:
            finger = self._finger_at(self._last) if self._bending else None
            self._dragging = 'finger' if finger else 'turn'
            if finger:
                self._grab = finger
                self._view.picked = finger
                self._view.frame = self._renderer.model.frame(self._renderer.model.joints(self.pose))
                self.finger_picked.emit(finger)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.hide_message()

    def mouseMoveEvent(self, event):
        now = pointer_at(event)
        if not self._dragging:
            self._show_what_is_under(now)
            return
        move, self._last = now - self._last, now
        if self._dragging == 'light':
            self._move_light(now)
        elif self._dragging == 'finger':
            self._bend(move)
        elif self._dragging == 'roll':
            self.tilt_by(move.x() * .6)
            return
        else:
            self.turn_by(move.x() * .6, move.y() * .6)
            return
        self.refresh()

    def mouseReleaseEvent(self, event):
        if self._dragging == 'finger':
            model = self._renderer.model
            self._frame_from, self._frame_to = self._view.frame, model.frame(model.joints(self.pose))
            self._frame_motion.start()
            self.finger_dragged.emit()
        elif self._dragging == 'turn':
            moved = pointer_at(event) - self._pressed_at
            finger = None if self._bending else self._finger_at(pointer_at(event))
            if hypot(moved.x(), moved.y()) > 4:
                self.turned.emit()
            elif finger:
                self.finger_clicked.emit(finger)
        self._dragging = None
        self._show_what_is_under(pointer_at(event))

    def mouseDoubleClickEvent(self, event):
        if self._on_light(pointer_at(event)):
            self._view.light = DEFAULT_LIGHT
            self.refresh()

    def wheelEvent(self, event):
        zoom = self._view.zoom * 1.0015 ** event.angleDelta().y()
        self._view.zoom = max(.6, min(4.0, zoom))
        self.update()
        event.accept()

    def _show_what_is_under(self, position):
        if self._on_light(position):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(HELP)
        elif self._finger_at(position):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip('' if self._bending else 'Click to bend this finger')
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.setToolTip('')

    def _move_light(self, position):
        self._view.light = light_at(position - self._ball(), self._ball_size())

    def _bend(self, move):
        """Turn the finger's joints so its tip follows the pointer."""
        finger, angles = self._grab, list(self.pose[self._grab])
        tip = finger_bones(finger)[1]

        def tip_with(values):
            pose = dict(self.pose)
            pose[finger] = tuple(values)
            x, y, _ = self._joints(pose)[tip]
            return x, y

        x, y = tip_with(angles)
        effect = []                  # how far the tip moves per degree of each joint
        for i in range(3):
            nudged = list(angles)
            nudged[i] += 2
            nx, ny = tip_with(nudged)
            effect.append(((nx - x) / 2, (ny - y) / 2))
        # Damped least squares: the smallest joint change that makes this move.
        a = sum(e[0] * e[0] for e in effect) + .25
        b = sum(e[0] * e[1] for e in effect)
        c = sum(e[1] * e[1] for e in effect) + .25
        size = a * c - b * b
        u = (c * move.x() - b * move.y()) / size
        v = (a * move.y() - b * move.x()) / size
        for i, (_, low, high) in enumerate(joint_limits(finger)):
            change = max(-12.0, min(12.0, effect[i][0] * u + effect[i][1] * v))
            angles[i] = max(low, min(high, angles[i] + change))
        self.pose[finger] = tuple(angles)
        self.finger_dragged.emit()


def _motion(parent, milliseconds, step):
    motion = QVariantAnimation(parent)
    motion.setDuration(milliseconds)
    motion.setStartValue(0.0)
    motion.setEndValue(1.0)
    motion.setEasingCurve(QEasingCurve.Type.OutCubic)
    motion.valueChanged.connect(step)
    return motion
