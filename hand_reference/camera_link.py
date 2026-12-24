# SPDX-License-Identifier: GPL-3.0-or-later
"""Opens the camera window in the browser and hears from it which points it sees.

Krita can't use a webcam itself, but every browser can. A tiny web server, that only this computer can
reach, gives the page in the webcam folder to the browser. The page sends back 21 points, never video.
"""
import json
import os
import shutil
import sys
from secrets import token_urlsafe

from .qt import QDesktopServices, QHostAddress, QObject, QProcess, QTcpServer, QTimer, QUrl, pyqtSignal


FOLDER = os.path.join(os.path.dirname(__file__), 'webcam')
TYPES = {'index.html': 'text/html; charset=utf-8', 'page.css': 'text/css', 'page.js': 'text/javascript',
         'tracker.js': 'text/javascript', 'vision_bundle.mjs': 'text/javascript',
         'vision_wasm_module_internal.js': 'text/javascript',
         'vision_wasm_module_internal.wasm': 'application/wasm',
         'hand_landmarker.task': 'application/octet-stream'}
# The page may only talk to this server. That also stops the usage numbers MediaPipe sends to Google.
RULES = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'self'; "
         "style-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
PORT = 47826            # always the same when it is free, so the browser remembers the camera permission
QUIET = 5000            # milliseconds without a word before we believe the window is gone
BIGGEST = 20000         # no message from the page is longer than this


class CameraLink(QObject):
    hand = pyqtSignal(object)        # {'points': [[x, y, z] * 21], 'left': bool}, or points None
    state = pyqtSignal(str)          # asking, watching, blocked, save or closed

    def __init__(self, parent):
        super().__init__(parent)
        self.answer = {}             # what the camera window shows: status, count
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._welcome)
        self._waiting = {}           # what each connection has sent so far
        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.setInterval(QUIET)
        self._quiet.timeout.connect(lambda: self.state.emit('closed'))
        self._closing = QTimer(self)
        self._closing.setSingleShot(True)
        self._closing.setInterval(1500)
        self._closing.timeout.connect(self.close)

    def open(self):
        """Start the server and show the camera window. Raises RuntimeError when that is impossible."""
        self.close()
        here = QHostAddress.SpecialAddress.LocalHost
        if not (self._server.listen(here, PORT) or self._server.listen(here)):
            raise RuntimeError(self._server.errorString())
        self.answer = {'status': ''}
        self._newest = 0
        self._key = token_urlsafe(16)          # other pages can't guess the address
        self._host = '127.0.0.1:%d' % self._server.serverPort()
        self.address = 'http://%s/%s/index.html' % (self._host, self._key)
        if not show_window(self.address):
            self.close()
            raise RuntimeError('No web browser could be opened.')

    def finish(self):
        """Ask the window to close, and stop listening once it had time to hear that."""
        self._quiet.stop()
        self.answer = {'stop': True}
        self._closing.start()

    def close(self):
        self._quiet.stop()
        self._closing.stop()
        self._server.close()
        for socket in list(self._waiting):
            socket.abort()
        self._waiting.clear()

    # -- a very small web server ---------------------------------------------------

    def _welcome(self):
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            self._waiting[socket] = b''
            socket.readyRead.connect(lambda s=socket: self._read(s))
            socket.disconnected.connect(lambda s=socket: self._forget(s))

    def _forget(self, socket):
        self._waiting.pop(socket, None)
        socket.deleteLater()

    def _read(self, socket):
        if socket not in self._waiting:
            return
        self._waiting[socket] += bytes(socket.readAll())
        while b'\r\n\r\n' in self._waiting.get(socket, b''):
            head, rest = self._waiting[socket].split(b'\r\n\r\n', 1)
            first, *lines = head.decode('latin-1').split('\r\n')
            headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(':') for line in lines)}
            size = headers.get('content-length', '0')
            size = int(size) if size.isdigit() else BIGGEST + 1
            if size > BIGGEST or len(first.split(' ')) != 3:
                socket.abort()
                return
            if len(rest) < size:
                return
            self._waiting[socket] = rest[size:]
            method, path, _ = first.split(' ')
            self._reply(socket, method, path, headers.get('host'), rest[:size])
        if len(self._waiting.get(socket, b'')) > 2 * BIGGEST:
            socket.abort()

    def _reply(self, socket, method, path, host, body):
        key, _, name = path.lstrip('/').partition('/')
        if key != self._key or host != self._host:
            return self._send(socket, '404 Not Found', 'text/plain', b'')
        if method == 'GET' and name in TYPES:
            with open(os.path.join(FOLDER, name), 'rb') as file:
                return self._send(socket, '200 OK', TYPES[name], file.read())
        if method == 'POST' and name in ('hand', 'state'):
            self._send(socket, '200 OK', 'application/json', json.dumps(self.answer).encode())
            return self._hear(name, body)
        self._send(socket, '404 Not Found', 'text/plain', b'')

    def _send(self, socket, status, kind, content):
        head = ('HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: no-store\r\n'
                'X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n'
                'Content-Security-Policy: %s\r\n\r\n' % (status, kind, len(content), RULES))
        socket.write(head.encode() + content)
        socket.flush()          # so the page can go on while we draw the hand

    def _hear(self, name, body):
        if self._closing.isActive():
            return
        try:
            message = json.loads(body)
            if name == 'hand':
                self._quiet.start()
                if int(message['number']) < self._newest:
                    return      # it was overtaken by a newer one
                self._newest = int(message['number'])
                points = message['points']
                if points is not None:
                    points = [[float(v) for v in point] for point in points]
                    if len(points) != 21 or any(len(point) != 3 for point in points):
                        return
                self.hand.emit({'points': points, 'left': bool(message.get('left'))})
            else:
                # While the browser waits for the artist to allow the camera there is nothing to hear.
                self._quiet.stop()
                self._newest = 0            # the page may have been loaded again
                self.state.emit(str(message['what']))
        except (ValueError, KeyError, TypeError):
            pass        # not from our page


def show_window(address):
    """A small window of its own when Edge or Chrome is there, otherwise a tab in the usual browser."""
    if sys.platform == 'win32':
        roots = [os.environ.get(name, '') for name in ('ProgramFiles(x86)', 'ProgramFiles', 'LocalAppData')]
        found = [os.path.join(root, tail) for tail in
                 (r'Microsoft\Edge\Application\msedge.exe', r'Google\Chrome\Application\chrome.exe')
                 for root in roots if root]
    elif sys.platform == 'darwin':
        found = ['/Applications/%s.app/Contents/MacOS/%s' % (name, name) for name in ('Google Chrome', 'Microsoft Edge')]
    else:
        found = [shutil.which(name) or '' for name in
                 ('google-chrome', 'chromium', 'chromium-browser', 'microsoft-edge')]
    for program in found:
        if program and os.path.isfile(program):
            started = QProcess.startDetached(program, ['--app=' + address, '--window-size=520,520'])
            if started if isinstance(started, bool) else started[0]:
                return True
    return QDesktopServices.openUrl(QUrl(address))
