# SPDX-License-Identifier: GPL-3.0-or-later
"""Webcam mode: the 3D hand copies the artist's real hand until the pose is saved."""
import time

from . import matrix as mx
from . import settings
from .camera_link import CameraLink
from .hand_model import FINGERS
from .hand_tracking import Reader, Steady
from .qt import QLabel, QTimer, QVBoxLayout, QWidget, pyqtSignal
from .widgets import GAP, Choice, row

STATUS = {
    'opening': 'Opening the camera window',
    'asking': 'Allow the camera in the new window',
    'watching': 'Starting the hand tracker',
    'blocked': 'The camera did not start. The camera window says what to do.',
    'lost': 'Show one hand to the camera',
    'following': 'Following your hand',
}
SWITCH_AFTER = 8        # pictures in a row before we believe it is the other hand
LOST_AFTER = .6         # seconds


class WebcamPage(QWidget):
    moved = pyqtSignal(object, object, bool)     # pose, turn (None keeps the angle), left hand
    save_now = pyqtSignal()
    count_changed = pyqtSignal(int)              # seconds until saving, 0 when not counting
    can_save = pyqtSignal(bool)                  # a hand is in view
    closed = pyqtSignal()                        # the camera window is gone

    def __init__(self):
        super().__init__()
        self._link = CameraLink(self)
        self._link.hand.connect(self._see)
        self._link.state.connect(self._hear)
        self._reader = None
        self.on = False
        kept = settings.load('webcam', {})
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._angle = Choice([('Follow', True), ('Keep', False)], kept.get('follow', True),
                             tips=('The 3D hand turns with yours', 'Only the fingers follow. Turn the hand by dragging.'))
        self._timer = Choice([('Off', 0), ('3 s', 3), ('10 s', 10)], kept.get('timer', 3),
                             tips=('Save at once', 'Time to get your hand ready', 'Time to get your hand ready'))
        for choice in (self._angle, self._timer):
            choice.picked.connect(self._keep_choices)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(GAP)
        column.addWidget(self._status)
        column.addLayout(row('Angle', self._angle))
        column.addLayout(row('Timer', self._timer))
        column.addStretch()
        self._count = 0
        self._second = QTimer(self)
        self._second.setInterval(1000)
        self._second.timeout.connect(self._tick)

    def start(self, model):
        """Raises RuntimeError when the camera window can't be opened."""
        self.on = False
        self._reader = Reader(model)
        self._calm_pose, self._calm_turn = Steady(1.2, .03), Steady(1.0, 2.0)
        self._left, self._other, self._side_fixed = None, 0, False
        self._seen_at = self._hold_until = 0
        self._say('opening')
        self._link.open()
        self.on = True

    def stop(self):
        self.on = False
        self._set_count(0)
        self._link.finish()

    def close_now(self):
        """Krita is quitting."""
        self._second.stop()
        self._link.close()

    def save(self):
        """Start counting down, or stop when it already counts."""
        if self._count:
            self._set_count(0)
        elif not self._following():
            return
        elif self._timer.value:
            self._set_count(self._timer.value)
        else:
            self.save_now.emit()

    def hold(self, seconds):
        """Show the saved pose for a moment before following again."""
        self._hold_until = time.monotonic() + seconds

    def keep_angle(self):
        """The artist turned the 3D hand, so stop turning it with the real one."""
        if self._angle.value:
            self._angle.set_value(False)
            self._keep_choices()

    def fix_side(self, left):
        """The artist said which hand it is, so stop guessing."""
        self._left, self._side_fixed = left, True
        if self._reader:
            self._reader.forget()

    # -- from the camera window ------------------------------------------------------

    def _hear(self, what):
        if not self.on:
            return
        if what == 'save':
            self.save()
        elif what == 'closed':
            self.closed.emit()
        elif what in STATUS:
            self._seen_at = 0
            self._say(what)

    def _see(self, hand):
        if not self.on:
            return
        now = time.monotonic()
        points = hand['points']
        if not points:
            if now - self._seen_at > LOST_AFTER:
                self._say('lost')
            return
        self._seen_at = now
        self._say('following')
        left = self._side(hand['left'])
        pose, turn = self._reader.read(points, left)
        flat = self._calm_pose([angle for finger in FINGERS for angle in pose[finger]], now)
        pose = {finger: tuple(flat[i * 3:i * 3 + 3]) for i, finger in enumerate(FINGERS)}
        rows = self._calm_turn([v for line in turn[:2] for v in line[:3]], now)
        across = mx.cross(rows[:3], rows[3:])
        turn = mx.orthonormal([rows[:3] + [0.0], rows[3:] + [0.0], across + [0.0], [0.0, 0.0, 0.0, 1.0]])
        if now >= self._hold_until:
            self.moved.emit(pose, turn if self._angle.value else None, left)

    def _side(self, left):
        """The tracker sometimes mixes up left and right for a moment. Wait until it is sure."""
        if self._left is None:
            self._left = left
        elif left != self._left and not self._side_fixed:
            self._other += 1
            if self._other >= SWITCH_AFTER:
                self._left, self._other = left, 0
                self._calm_turn = Steady(1.0, 2.0)
                self._reader.forget()
        else:
            self._other = 0
        return self._left

    # -- small things ------------------------------------------------------------------

    def _following(self):
        return self.on and time.monotonic() - self._seen_at < 2

    def _say(self, what):
        self._status.setText(STATUS[what])
        self._link.answer['status'] = STATUS[what]
        self.can_save.emit(what == 'following' or self._count > 0)

    def _tick(self):
        if self._count > 1:
            self._set_count(self._count - 1)
            return
        self._set_count(0)
        if self._following():
            self.save_now.emit()

    def _set_count(self, count):
        self._count = count
        self._link.answer['count'] = count
        if not count:
            self._second.stop()
        elif not self._second.isActive():
            self._second.start()
        self.count_changed.emit(count)

    def _keep_choices(self, _=None):
        settings.save('webcam', {'follow': self._angle.value, 'timer': self._timer.value})
