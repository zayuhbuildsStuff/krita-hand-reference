// SPDX-License-Identifier: GPL-3.0-or-later
// The camera window: shows the picture, draws the found hand on it and says what is going on.
const at = id => document.getElementById(id);
const video = at('video'), drawing = at('drawing'), save = at('save'), cameras = at('cameras');
const FINGERS = [[0, 1, 2, 3, 4], [0, 5, 6, 7, 8], [5, 9, 10, 11, 12], [9, 13, 14, 15, 16], [13, 17, 18, 19, 20], [0, 17]];
const PROBLEMS = {
  NotAllowedError: 'The camera is blocked for this window. Click the camera or lock sign at the top, allow the camera, then try again.',
  NotFoundError: 'No camera found. Plug one in, then try again.',
  NotReadableError: 'Another app is using the camera. Close that app, then try again.',
};
const worker = new Worker('tracker.js', { type: 'module' });
let camera = null, ready = false, ended = false, sending = false, silent = 0;

const tell = (what, extra) => fetch('state', { method: 'POST', body: JSON.stringify({ what, ...extra }) }).catch(() => {});

function note(text, canRetry) {
  at('note').hidden = !text;
  at('noteText').textContent = text;
  at('retry').hidden = !canRetry;
  save.disabled = Boolean(text);
  at('status').hidden = Boolean(text);
}

async function openCamera() {
  note('Allow the camera when the browser asks');
  tell('asking');
  const wanted = localStorage.getItem('camera');
  const size = { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } };
  try {
    camera?.getTracks().forEach(track => track.stop());
    camera = await navigator.mediaDevices.getUserMedia({ video: wanted ? { ...size, deviceId: { ideal: wanted } } : size });
  } catch (error) {
    note(PROBLEMS[error.name] || `The camera did not start. ${error.message}`, true);
    return tell('blocked');
  }
  const track = camera.getVideoTracks()[0];
  track.onended = () => {           // a loose plug, or the computer slept
    if (ended) return;
    note('The camera stopped. Starting it again');
    setTimeout(openCamera, 1000);
  };
  video.srcObject = camera;
  await video.play();
  listCameras(track.getSettings().deviceId);
  if (ready) watch(); else note('Getting ready');
}

async function listCameras(current) {
  const found = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput');
  cameras.replaceChildren(...found.map((d, i) => new Option(d.label || `Camera ${i + 1}`, d.deviceId, false, d.deviceId === current)));
  cameras.hidden = found.length < 2;
}

// Hand the camera's pictures to the tracker, directly where the browser can do that.
function watch() {
  note('');
  tell('watching');
  if (window.MediaStreamTrackProcessor) {
    const { readable } = new MediaStreamTrackProcessor({ track: camera.getVideoTracks()[0], maxBufferSize: 1 });
    worker.postMessage({ stream: readable }, [readable]);
  } else if (!sending) {
    sending = true;
    sendPicture();
  }
}

async function sendPicture() {
  if (ended) return;
  if (!video.videoWidth) return setTimeout(sendPicture, 200);
  const picture = await createImageBitmap(video);
  worker.postMessage({ picture }, [picture]);
}

function draw(hand) {
  drawing.width = video.videoWidth;
  drawing.height = video.videoHeight;
  if (!hand.points) return;
  const pen = drawing.getContext('2d');
  pen.lineCap = pen.lineJoin = 'round';
  for (const [color, width] of [['#1c1b1999', 8], ['#ffcd46', 4]]) {
    pen.strokeStyle = color;
    pen.lineWidth = width;
    pen.beginPath();
    for (const line of FINGERS) line.forEach((p, i) => pen[i ? 'lineTo' : 'moveTo'](hand.points[p][0], hand.points[p][1]));
    pen.stroke();
  }
}

function finish(text) {
  ended = true;
  camera?.getTracks().forEach(track => track.stop());
  worker.terminate();
  note(text);
  window.close();                 // some browsers only let the artist close it
}

worker.onmessage = ({ data }) => {
  if (ended) return;
  if (data.ready) { ready = true; if (camera?.active) watch(); }
  if (data.failed) { note(`Hand tracking did not start. ${data.failed}`); tell('blocked'); }
  if (data.next) sendPicture();
  if (data.hand) draw(data.hand);
  if (!('panel' in data)) return;
  silent = data.panel ? 0 : silent + 1;
  if (data.panel?.stop) return finish('Done. You can close this window.');
  if (silent > 20) return finish('Krita is not answering. Close this window and start the webcam again.');
  if (!data.panel) return;
  at('status').textContent = data.panel.status;
  at('count').hidden = !data.panel.count;
  at('count').textContent = data.panel.count || '';
  save.textContent = data.panel.count ? 'Cancel' : 'Save pose';
};
worker.onerror = () => { note('Hand tracking did not start. Try another browser.'); tell('blocked'); };

save.onclick = () => tell('save');
at('retry').onclick = openCamera;
cameras.onchange = () => { ended = true; localStorage.setItem('camera', cameras.value); location.reload(); };
window.onpagehide = () => { if (!ended) navigator.sendBeacon('state', JSON.stringify({ what: 'closed' })); };
if (matchMedia('(display-mode: standalone)').matches) window.resizeTo(520, 560);
openCamera();
