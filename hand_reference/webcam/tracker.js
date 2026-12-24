// SPDX-License-Identifier: GPL-3.0-or-later
// Finds a hand in the camera picture and tells the Krita panel where its points are.
// Runs apart from the page, so it keeps full speed while the window is behind Krita.
import { HandLandmarker } from './vision_bundle.mjs';

const here = name => new URL(name, self.location).href;
const AT_ONCE = 4;           // messages on their way to Krita
let tracker, last = 0, sent = 0, waiting = 0;

async function start() {
  const files = {
    wasmLoaderPath: here('vision_wasm_module_internal.js'),
    wasmBinaryPath: here('vision_wasm_module_internal.wasm'),
  };
  tracker = await HandLandmarker.createFromOptions(files, {
    baseOptions: { modelAssetPath: here('hand_landmarker.task'), delegate: 'CPU' },
    runningMode: 'VIDEO', numHands: 1,
  });
  postMessage({ ready: true });
}

function look(picture) {
  last = Math.max(last + 1, performance.now());
  const wide = picture.displayWidth || picture.width, high = picture.displayHeight || picture.height;
  const found = tracker.detectForVideo(picture, last);
  if (!found.landmarks.length) return { points: null };
  return {
    points: found.landmarks[0].map(p => [p.x * wide, p.y * high, p.z * wide]),
    left: found.handedness[0][0].categoryName === 'Left',
    wide, high,
  };
}

// A few messages may be on their way at once, so a single slow answer does not stop the hand.
// When Krita is busy, pictures are skipped.
async function tellPanel(hand) {
  if (waiting >= AT_ONCE) return;
  waiting++;
  hand.number = ++sent;
  try {
    const answer = await fetch(here('hand'), { method: 'POST', body: JSON.stringify(hand) });
    postMessage({ panel: await answer.json() });
  } catch {
    postMessage({ panel: null });
  }
  waiting--;
}

function handle(picture) {
  try {
    const hand = look(picture);
    postMessage({ hand });
    tellPanel(hand);
  } finally {
    picture.close();
  }
}

async function readFrames(stream) {
  const reader = stream.getReader();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    handle(value);
  }
}

onmessage = ({ data }) => {
  if (data.stream) readFrames(data.stream);
  if (data.picture) {
    handle(data.picture);
    postMessage({ next: true });
  }
};

start().catch(error => postMessage({ failed: String(error) }));
