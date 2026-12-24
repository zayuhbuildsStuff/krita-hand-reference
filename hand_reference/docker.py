# SPDX-License-Identifier: GPL-3.0-or-later
"""The Hand Reference panel: pick a pose, turn it, add it to the drawing."""
import time

from krita import DockWidget, Krita

from . import matrix as mx
from . import renderer as r
from . import settings
from .canvas_tools import tools_over_canvas
from .hand_model import FINGERS
from .hand_view import HandView
from .placed_hands import SIZES, Editing, find_all, holds, place, view_and_pose
from .poses import PICTURE_ANGLE, POSES, joint_limits
from .qt import (QActionGroup, QBoxLayout, QButtonGroup, QCoreApplication, QHBoxLayout, QLabel, QMenu,
                 QPixmap, QPoint, QScrollArea, QStackedWidget, Qt, QTimer, QVBoxLayout, QWidget,
                 QWidgetAction)
from .webcam_page import WebcamPage
from .widgets import CONTROL, EDGE, GAP, AddButton, Button, Card, Choice, Grid, Swatch, row, slider

STYLES = [('Soft', r.SOFT), ('2 tones', r.TONES_2), ('3 tones', r.TONES_3), ('Lines', r.LINES)]
SKINS = [(.98, .85, .76), (.95, .76, .64), (.85, .62, .47), (.68, .46, .33), (.47, .31, .23), (.80, .80, .80)]
TABS = [('Pose', 0), ('Fingers', 1), ('Style', 2)]
HINTS = {0: 'Drag to turn the hand', 1: 'Drag a finger to bend it'}
OPTIONS = {'size': 'Large', 'faded': True, 'split': True, 'draw_layer': True}
SAVE_EVERY = 200        # milliseconds
FOLLOW_EVERY = 25       # the shortest pause between two live changes on the canvas
SIDE_BY_SIDE = 440      # from this width, a panel that is wider than tall splits in two


class HandReferenceDocker(DockWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Hand Reference')
        self._renderer = r.Renderer()
        self._view = r.View()
        self._pose = dict(POSES[0][1])
        self._picked_pose = dict(self._pose)
        self._finger = 'index'
        self._ready = False
        self._saved_from_webcam = None
        self._editing = None          # the placed hand that is being changed
        self._tools = None            # the frame, light ball and turn ball around that hand
        self._can_edit = False        # there is a hand on the canvas
        self._load_choices()
        self.setWidget(self._build())
        # Changes come in many small steps while dragging. Save and update the canvas now and then.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(SAVE_EVERY)
        self._later.timeout.connect(self._follow_change)
        self._rest = QTimer(self)            # runs out when the artist stops moving things
        self._rest.setSingleShot(True)
        self._rest.setInterval(300)
        self._rest.timeout.connect(self._keep_change)
        # Krita does not tell plugins when layers change, so look every so often.
        self._watch = QTimer(self)
        self._watch.setInterval(500)
        self._watch.timeout.connect(self._watch_canvas)
        QCoreApplication.instance().aboutToQuit.connect(self._shut_down)

    def canvasChanged(self, canvas):
        """Krita requires this. The panel does not depend on the canvas."""

    def showEvent(self, event):
        super().showEvent(event)
        self._watch.start()
        self._watch_canvas()
        if not self._ready:
            self._ready = True
            self._draw_pictures()
            self._show_hint()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._watch.stop()
        if self._webcam.on and not event.spontaneous():     # not when Krita is only minimized
            self._stop_webcam()

    def _shut_down(self):
        self._webcam.close_now()
        self._remove_tools()
        self._watch.stop()
        self._later.stop()
        self._rest.stop()
        self._renderer.close()

    # -- layout ----------------------------------------------------------------

    def _build(self):
        self._stage = HandView(self._renderer, self._view, self._pose)
        self._stage.side_picked.connect(self._side_picked)
        self._stage.view_picked.connect(lambda: self._webcam.keep_angle())
        self._stage.changed.connect(self._changed)
        self._stage.turned.connect(self._turned)
        self._stage.finger_picked.connect(self._pick_finger)
        self._stage.finger_clicked.connect(self._open_finger)
        self._stage.finger_dragged.connect(self._pose_edited)

        self._tabs = Choice(TABS, 0)
        self._tabs.picked.connect(self._open_tab)
        self._pages = QStackedWidget()
        self._webcam = WebcamPage()
        self._webcam.moved.connect(self._follow_hand)
        self._webcam.save_now.connect(self._save_webcam_pose)
        self._webcam.count_changed.connect(self._show_count)
        self._webcam.closed.connect(self._stop_webcam)
        self._webcam.can_save.connect(lambda can: self._webcam_save.setEnabled(can))
        for page in (self._pose_page(), self._fingers_page(), self._style_page(), _page(self._webcam)):
            self._pages.addWidget(page)
        self._add = AddButton('Add to canvas')
        self._add.clicked.connect(self._add_to_canvas)
        self._add.options_wanted.connect(self._show_options)

        self._edit = Button('Edit hand', height=38)
        self._edit.setToolTip('Change a hand that is already on the canvas')
        self._edit.clicked.connect(self._choose_hand)
        self._cancel = Button('Cancel', height=38)
        self._cancel.clicked.connect(lambda: self._stop_editing(keep=False))
        self._done = Button('Done', main=True, height=38)
        self._done.clicked.connect(lambda: self._stop_editing(keep=True))
        self._webcam_done = Button('Done', height=38)
        self._webcam_done.setToolTip('Close the camera and use this pose')
        self._webcam_done.clicked.connect(self._stop_webcam)
        self._webcam_save = Button('Save pose', main=True, height=38)
        self._webcam_save.clicked.connect(self._webcam.save)
        bar = QHBoxLayout()
        bar.setSpacing(GAP)
        for button in (self._edit, self._add, self._cancel, self._done, self._webcam_done, self._webcam_save):
            bar.addWidget(button)
        for button in (self._edit, self._cancel, self._done, self._webcam_done, self._webcam_save):
            button.hide()

        controls = QWidget()
        column = QVBoxLayout(controls)
        column.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
        column.setSpacing(EDGE)
        column.addWidget(self._tabs)
        column.addWidget(self._pages, 1)
        column.addLayout(bar)
        self._body = _Body(self._stage, controls, self._controls_height)
        return self._body

    def _controls_height(self, width):
        """How tall the controls want to be, so the picture can take the rest."""
        if self._webcam.on:                  # few controls, so the hand gets the room
            return self._webcam.sizeHint().height() + self._webcam_save.height() + 3 * EDGE
        grid = self._pose_grid.height_for(width - 2 * EDGE)
        other = max(self._pages.widget(i).widget().sizeHint().height() for i in (1, 2))
        return self._tabs.height() + self._add.height() + 4 * EDGE + max(CONTROL + GAP + grid, other)

    def _pose_page(self):
        self._pose_grid = Grid()
        self._fill_pose_grid()
        webcam = Button('Pose with your webcam')
        webcam.setToolTip('The 3D hand copies your real hand')
        webcam.clicked.connect(self._start_webcam)
        return _page(_stack([webcam, self._pose_grid]))

    def _fill_pose_grid(self):
        old = getattr(self, '_pose_cards', []) + [getattr(self, '_save_card', None)]
        self._pose_cards = []
        self._pose_buttons = QButtonGroup(self)
        for i, (name, pose) in enumerate(self._all_poses()):
            card = Card(name, removable=i >= len(POSES))
            card.clicked.connect(lambda _, pose=pose: self._pick_pose(pose))
            card.removed.connect(lambda i=i: self._remove_pose(i - len(POSES)))
            card.setChecked(pose == self._picked_pose)
            self._pose_buttons.addButton(card)
            self._pose_cards.append(card)
        self._save_card = Card('Save pose', plus=True)
        self._save_card.setToolTip('Keep the pose you see now')
        self._save_card.clicked.connect(self._save_pose)
        self._pose_grid.set_cards(self._pose_cards + [self._save_card])
        for card in old:
            if card:
                card.hide()
                card.deleteLater()

    def _all_poses(self):
        return POSES + [('Mine %d' % (i + 1), pose) for i, pose in enumerate(self._my_poses)]

    def _fingers_page(self):
        self._finger_choice = Choice([(f.capitalize(), f) for f in FINGERS], self._finger)
        self._finger_choice.picked.connect(self._pick_finger)
        rows = [self._finger_choice]
        self._sliders = []
        for i in range(3):
            made = slider(0, 1, 0)
            made.valueChanged.connect(lambda value, i=i: self._bend_finger(i, value))
            line = row('', made)
            self._sliders.append((line.itemAt(0).widget(), made))
            rows.append(line)
        self._reset = Button('Reset fingers')
        self._reset.setToolTip('Go back to the pose you picked')
        self._reset.clicked.connect(lambda: self._pick_pose(self._picked_pose))
        self._reset.setEnabled(False)
        rows.append(self._reset)
        self._show_finger()
        return _page(_stack(rows))

    def _style_page(self):
        self._style_cards = []
        buttons = QButtonGroup(self)
        for name, style in STYLES:
            card = Card(name)
            card.setChecked(style == self._view.style)
            card.clicked.connect(lambda _, style=style: self._change_look('style', style))
            buttons.addButton(card)
            self._style_cards.append(card)
        grid = Grid()
        grid.set_cards(self._style_cards)
        self._model = Choice([('Real hand', False), ('Simple shapes', True)], self._view.shapes)
        self._model.picked.connect(lambda value: self._change_look('shapes', value))
        self._lens = slider(8, 75, self._view.lens)
        self._lens.setToolTip('Left is flat. Right makes near parts look bigger.')
        self._lens.valueChanged.connect(self._change_lens)
        skins = QHBoxLayout()
        skins.setSpacing(4)
        skin_buttons = QButtonGroup(self)
        self._swatches = []
        for color in SKINS:
            swatch = Swatch(color)
            swatch.setChecked(tuple(color) == tuple(self._view.skin))
            swatch.clicked.connect(lambda _, color=color: self._change_look('skin', color))
            skin_buttons.addButton(swatch)
            skins.addWidget(swatch)
            self._swatches.append((swatch, color))
        skins.addStretch()
        return _page(_stack([grid, row('Model', self._model), row('Skin', skins), row('Perspective', self._lens)]))

    # -- pictures on the cards -----------------------------------------------------

    def _draw_pictures(self):
        try:
            for card, (name, pose) in zip(self._pose_cards, self._all_poses()):
                view = self._small_view(r.SOFT)
                if name in PICTURE_ANGLE:
                    axis, degrees = PICTURE_ANGLE[name]
                    view.turn = mx.rotation(axis, -degrees if view.left_hand else degrees)
                card.set_picture(self._picture(view, pose))
            for card, (_, style) in zip(self._style_cards, STYLES):
                view = self._small_view(style)
                view.turn = self._view.turn
                card.set_picture(self._picture(view, self._pose))
        except RuntimeError:
            pass   # the big picture already shows the reason

    def _small_view(self, style):
        view = r.View()
        view.style, view.zoom = style, 1.15
        view.left_hand, view.skin, view.shapes = self._view.left_hand, self._view.skin, self._view.shapes
        return view

    def _picture(self, view, pose):
        scale = self.devicePixelRatioF()
        size = int(Card.PICTURE * scale)
        picture = QPixmap.fromImage(self._renderer.render(view, pose, size, size, line_width=.8 * scale))
        picture.setDevicePixelRatio(scale)
        return picture

    # -- actions ---------------------------------------------------------------------

    def _open_tab(self, tab):
        self._pages.setCurrentIndex(tab)
        self._stage.set_bending(tab == 1, self._finger)
        if tab == 2:
            self._draw_pictures()
        self._show_hint()

    def _open_finger(self, finger):
        """A click on a finger is the quickest way to bend it."""
        if self._webcam.on:
            return
        self._pick_finger(finger)
        self._tabs.set_value(1)
        self._open_tab(1)

    def _show_hint(self):
        """Tell each trick until the artist has used it once."""
        hint = HINTS.get(self._tabs.value)
        if hint and hint not in self._seen_hints:
            self._stage.say(hint)
        else:
            self._stage.hide_message()

    def _hint_used(self, hint):
        if hint not in self._seen_hints:
            self._seen_hints.append(hint)
            settings.save('seen_hints', self._seen_hints)

    def _turned(self):
        self._hint_used(HINTS[0])
        self._webcam.keep_angle()

    def _side_picked(self, left):
        self._webcam.fix_side(left)
        self._look_changed()

    def _look_changed(self):
        self._stage.refresh()
        self._draw_pictures()

    def _change_look(self, name, value):
        setattr(self._view, name, value)
        self._look_changed()

    def _change_lens(self, value):
        self._view.lens = value
        self._stage.refresh()

    def _pick_pose(self, pose):
        self._picked_pose = dict(pose)
        self._stage.show_pose(self._picked_pose)
        self._show_finger(self._picked_pose)
        self._reset.setEnabled(False)

    def _save_pose(self):
        self._stage.finish_motion()
        self._my_poses.append({f: tuple(angles) for f, angles in self._pose.items()})
        self._picked_pose = dict(self._my_poses[-1])
        self._poses_changed()
        self._stage.say('Pose saved', 1.5)

    def _show_new_pose(self):
        """Scroll to the pose that was just saved with the webcam."""
        if self._saved_from_webcam:
            QTimer.singleShot(0, lambda: self._pages.widget(0).ensureWidgetVisible(self._save_card))

    def _remove_pose(self, i):
        del self._my_poses[i]
        self._poses_changed()

    def _poses_changed(self):
        settings.save('my_poses', self._my_poses)
        self._fill_pose_grid()
        self._draw_pictures()

    def _pick_finger(self, finger):
        self._finger = finger
        self._finger_choice.set_value(finger)
        self._stage.set_bending(True, finger)
        self._show_finger()

    def _show_finger(self, pose=None):
        angles = (pose or self._pose)[self._finger]
        for (label, made), (name, low, high), angle in zip(self._sliders, joint_limits(self._finger), angles):
            made.blockSignals(True)
            label.setText(name)
            made.setRange(low, high)
            made.setValue(round(angle))
            made.blockSignals(False)

    def _pose_edited(self):
        self._hint_used(HINTS[1])
        self._reset.setEnabled(True)
        self._show_finger()

    def _bend_finger(self, joint, value):
        self._stage.finish_motion()
        angles = list(self._pose[self._finger])
        angles[joint] = value
        self._pose[self._finger] = tuple(angles)
        self._reset.setEnabled(True)
        self._stage.refresh()

    def _add_to_canvas(self):
        document = Krita.instance().activeDocument()
        if document is None:
            self._stage.say('Open or create a drawing first', 4)
            return
        self._stage.finish_motion()
        try:
            place(document, self._renderer, self._view, self._pose, self._options)
        except RuntimeError as error:
            self._stage.say('Could not add the hand. %s' % error, 6)
            return
        self._stage.say('Added. Draw on the new layer above it.' if self._options['draw_layer'] else 'Added', 4)
        self._watch_canvas()

    # -- posing with the webcam ----------------------------------------------------------

    def _start_webcam(self):
        self._stage.finish_motion()
        try:
            self._webcam.start(self._renderer.model)
        except RuntimeError as error:
            self._stage.say('Could not open the camera window. %s' % error, 6)
            return
        self._saved_from_webcam = None
        self._stage.hide_message()
        self._show_webcam(True)

    def _follow_hand(self, pose, turn, left):
        self._stage.follow(pose, turn, left)

    def _show_count(self, count):
        self._webcam_save.setText('Cancel' if count else 'Save pose')
        if count:
            self._stage.say('Hold still: %d' % count)
        else:
            self._stage.hide_message()

    def _save_webcam_pose(self):
        self._save_pose()
        self._saved_from_webcam = self._picked_pose
        self._webcam.hold(1.5)

    def _stop_webcam(self):
        self._webcam.stop()
        self._show_webcam(False)
        self._pick_pose(self._saved_from_webcam or self._pose)
        self._draw_pictures()
        self._show_new_pose()
        self._show_hint()

    def _show_webcam(self, on):
        self._tabs.setVisible(not on)
        self._pages.setCurrentIndex(3 if on else self._tabs.value)
        self._stage.set_bending(not on and self._tabs.value == 1, self._finger)
        self._show_buttons()
        self._body.arrange()

    # -- changing a hand on the canvas -------------------------------------------------

    def _watch_canvas(self):
        document = Krita.instance().activeDocument()
        if self._editing:
            if self._editing.group() is None:
                self._leave_editing()            # the hand was deleted or its drawing closed
            elif not self._editing.is_in(document):
                self._stop_editing(keep=True)    # the artist went to another drawing
            return
        self._can_edit = document is not None and bool(find_all(document))
        self._show_buttons()

    def _choose_hand(self):
        document = Krita.instance().activeDocument()
        hands = find_all(document) if document else []
        active = document.activeNode() if document else None
        chosen = [hand for hand in hands if active is not None and holds(hand[0], active)] or hands
        if len(chosen) == 1:
            self._start_editing(document, *chosen[0])
        elif chosen:
            self._ask_which(document, chosen)

    def _ask_which(self, document, hands):
        """A small pop-up with a picture of every hand on the canvas."""
        menu, grid, cards = QMenu(self), Grid(), []
        for group, state in hands:
            view, pose = view_and_pose(state)
            card = Card(group.name())
            card.set_picture(self._picture(view, pose))
            card.clicked.connect(menu.close)
            card.clicked.connect(lambda _, g=group, s=state: self._start_editing(document, g, s))
            cards.append(card)
        grid.set_cards(cards)
        wide = min(len(cards), 3) * (max(card.sizeHint().width() for card in cards) + GAP) + 2 * EDGE
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
        column.setSpacing(GAP)
        column.addWidget(QLabel('Which hand?'))
        column.addWidget(grid)
        grid.setFixedSize(wide - 2 * EDGE, grid.height_for(wide - 2 * EDGE))
        content = QWidgetAction(menu)
        content.setDefaultWidget(holder)
        menu.addAction(content)
        menu.exec(self._edit.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))

    def _start_editing(self, document, group, state):
        self._stage.finish_motion()
        self._before_editing = self._view.dump(), dict(self._pose), self._picked_pose
        editing = Editing(document, self._renderer, group, state)
        view, pose = view_and_pose(state)
        self._load(view.dump(), pose, pose)
        self._later.stop()                       # nothing changed yet, so leave the canvas alone
        self._editing = editing
        self._later.setInterval(FOLLOW_EVERY)
        self._show_editing(group.name())
        self._tools = tools_over_canvas(Krita.instance().activeWindow(), document)
        if self._tools:
            self._tools.placed.connect(self._hand_placed)
            self._tools.tilted.connect(self._stage.tilt_by)
            self._tools.turned.connect(self._hand_turned)
            self._tools.palm_wanted.connect(lambda: self._stage.look_from('palm'))
            self._tools.light_moved.connect(self._light_moved)
            self._tools.done.connect(lambda: self._finish_on_canvas(keep=True))
            self._tools.cancelled.connect(lambda: self._finish_on_canvas(keep=False))
            self._show_tools()
        self._stage.say('Change it here or right on the canvas', 3)

    def _stop_editing(self, keep):
        self._stage.finish_motion()
        self._later.stop()
        self._rest.stop()
        editing, self._editing, problem = self._editing, None, ''
        try:
            if keep:
                editing.finish(self._view, self._pose)
            else:
                editing.cancel()
        except RuntimeError as error:
            problem = 'Could not change the hand. %s' % error
        self._leave_editing()
        if not keep:
            self._load(*self._before_editing)
        if problem:
            self._stage.say(problem, 6)

    def _light_moved(self, light):
        self._view.light = light
        self._stage.refresh()

    def _hand_placed(self, center, size):
        self._editing.put(center, size)
        self._changed()

    def _hand_turned(self, right, down):
        self._stage.turn_by(right, down)
        self._webcam.keep_angle()

    def _finish_on_canvas(self, keep):
        if self._webcam.on:
            self._stop_webcam()
        self._stop_editing(keep)

    def _show_tools(self):
        if self._tools and self._editing:
            self._tools.show_hand(*self._editing.place(self._view, self._pose),
                                  self._view.tilt, self._view.turn, self._view.light)

    def _remove_tools(self):
        if self._tools:
            self._tools.remove()
            self._tools = None

    def _leave_editing(self):
        self._editing = None
        self._remove_tools()
        self._rest.stop()
        self._later.setInterval(SAVE_EVERY)
        self._show_editing('')
        self._show_hint()
        self._watch_canvas()

    def _show_editing(self, name):
        self._stage.set_editing(name)
        self._show_buttons()

    def _show_buttons(self):
        webcam, editing = self._webcam.on, self._editing is not None and not self._webcam.on
        for button in (self._webcam_done, self._webcam_save):
            button.setVisible(webcam)
        for button in (self._cancel, self._done):
            button.setVisible(editing)
        self._add.setVisible(not webcam and not editing)
        self._edit.setVisible(self._can_edit and not webcam and not editing)

    def _load(self, look, pose, picked_pose):
        """Put other choices in the panel and show them on every control."""
        self._view.load(look)
        self._pose.update(pose)
        self._picked_pose = dict(picked_pose)
        self._show_finger()
        self._reset.setEnabled(self._pose != self._picked_pose)
        for card, (_, known) in zip(self._pose_cards, self._all_poses()):
            _check(card, known == self._picked_pose)
        for card, (_, style) in zip(self._style_cards, STYLES):
            _check(card, style == self._view.style)
        for swatch, color in self._swatches:
            _check(swatch, tuple(color) == tuple(self._view.skin))
        self._model.set_value(self._view.shapes)
        self._lens.blockSignals(True)
        self._lens.setValue(int(self._view.lens))
        self._lens.blockSignals(False)
        self._stage.view_loaded()
        self._draw_pictures()

    def _show_options(self):
        menu = QMenu(self)
        for name, text in (('faded', 'Faded, so you can draw over it'),
                           ('split', 'Lines, shadow and color on separate layers'),
                           ('draw_layer', 'Add an empty layer to draw on')):
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(self._options[name])
            action.toggled.connect(lambda on, name=name: self._set_option(name, on))
        menu.addSection('Size')
        sizes = QActionGroup(menu)
        for size in SIZES:
            action = menu.addAction(size)
            action.setCheckable(True)
            action.setChecked(size == self._options['size'])
            action.triggered.connect(lambda _, size=size: self._set_option('size', size))
            sizes.addAction(action)
        height = menu.sizeHint().height()
        right = self._add.mapToGlobal(QPoint(self._add.width() - menu.sizeHint().width(), -height - 4))
        menu.exec(right)

    def _set_option(self, name, value):
        self._options[name] = value
        settings.save('options', self._options)

    # -- memory ------------------------------------------------------------------------

    def _load_choices(self):
        self._view.skin = SKINS[1]
        self._view.load(settings.load('look', {}))
        self._options = dict(OPTIONS, **settings.load('options', {}))
        self._seen_hints = settings.load('seen_hints', [])
        self._my_poses = [{f: tuple(angles) for f, angles in pose.items()}
                          for pose in settings.load('my_poses', [])]

    def _changed(self):
        self._show_tools()
        if not self._later.isActive():
            self._later.start()

    def _follow_change(self):
        if not self._editing:
            look = self._view.dump()
            del look['turn'], look['tilt']       # a new session starts with the palm
            settings.save('look', look)
            return
        started = time.monotonic()
        self._editing.show(self._view, self._pose)
        # On big canvases this is slower. Pause a little longer too, so Krita can breathe.
        self._later.setInterval(int(max(FOLLOW_EVERY, 500 * (time.monotonic() - started))))
        self._rest.start()

    def _keep_change(self):
        if self._editing:
            self._editing.remember(self._view, self._pose)


def _check(button, on):
    """Check or uncheck a button in a group where normally one must stay checked."""
    group = button.group()
    group.setExclusive(False)
    button.setChecked(on)
    group.setExclusive(True)


class _Body(QWidget):
    """Picture above the controls, or beside them when the panel is wide and low."""

    def __init__(self, stage, controls, controls_height):
        super().__init__()
        self._controls, self._controls_height = controls, controls_height
        self._layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._layout.addWidget(stage, 1)
        self._layout.addWidget(controls)
        self.setMinimumSize(230, 330)

    def resizeEvent(self, event):
        self.arrange()

    def arrange(self):
        width, height = self.width(), self.height()
        if width >= SIDE_BY_SIDE and width > height:
            self._layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._controls.setMinimumSize(0, 0)
            self._controls.setMaximumHeight(16777215)
            self._controls.setFixedWidth(max(230, min(340, width // 2)))
        else:
            self._layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self._controls.setMinimumWidth(0)
            self._controls.setMaximumWidth(16777215)
            room = height - max(180, int(min(width * .85, height * .5)))
            self._controls.setFixedHeight(min(self._controls_height(width), max(150, room)))


def _page(content):
    """Scrolls only when the panel is too small to show everything."""
    area = QScrollArea()
    area.setWidget(content)
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setAlignment(Qt.AlignmentFlag.AlignTop)
    area.setMinimumSize(0, 0)
    return area


def _stack(items):
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(GAP)
    for item in items:
        column.addWidget(item) if isinstance(item, QWidget) else column.addLayout(item)
    column.addStretch()
    return holder
