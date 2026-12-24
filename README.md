# Hand Reference: a 3D hand pose plugin for Krita

Drawing hands is hard. This free, open source Krita plugin gives you a 3D hand model that you can pose, light and put
right on your canvas to draw over. No separate app needed.

[![Watch the video: Hand Reference, a free 3D hand pose plugin for Krita](images/video.png)](../../raw/master/images/hand-reference.mp4)

**[Download hand-reference.zip](../../releases/latest/download/hand-reference.zip)** (10 MB, for Krita 5.3 and 6)

## What it does

- **12 ready-made poses.** Bend any finger further, and save your own poses.
- **Edit it on the canvas.** Get the angle and foreshortening you need: move, resize, tilt and turn the hand right on your drawing, and drag the light around it.
- **Come back to it later.** A hand stays editable, also after you save and reopen the .kra file.
- **Pose with your webcam.** Hold up your own hand and the 3D hand copies it.
- **Left and right hands**, from any side, with different skin tones.
- **Made for drawing over.** The hand comes in faded, with an empty layer above it.

![Moving, tilting, turning and lighting a 3D hand pose on the Krita canvas](images/on-canvas.gif)

Pick the look that helps you most: soft shading, 2 tones, 3 tones, only lines, or simple shapes.

![The same hand reference in five styles: soft shading, 2 tones, 3 tones, line art and simple shapes](images/styles.png)

![The ready-made hand poses, the finger sliders and the drawing styles in the panel](images/panel.png)

## How to install it in Krita

1. Download [hand-reference.zip](../../releases/latest/download/hand-reference.zip). Don't unpack it.
2. In Krita, choose **Tools > Scripts > Import Python Plugin from File...** and pick the zip.
3. Say **Yes** when Krita asks to enable the plugin, then restart Krita.
4. Open the panel with **Settings > Dockers > Hand Reference**.

To update, do the same with the newer zip. Your saved poses stay.

## How to use it as a drawing reference

![The Hand Reference plugin in Krita, with a 3D hand model being posed on the canvas](images/krita.png)

1. Click a pose, then drag the hand to turn it.
2. Press **Add to canvas** and draw on the layer called **Draw here**.
3. Press **Edit hand** to change the hand. Press the check mark when you are happy with it.

The full guide is inside Krita: **Settings > Configure Krita > Python Plugin Manager**, then click Hand Reference.

## Where it works

| | |
|---|---|
| Krita 6.0 and 5.3 on Windows | Tested |
| macOS and Linux | Not tested yet. Please tell me how it goes! |
| Older Krita versions | Not tested |

The webcam opens in a small Edge or Chrome window. Without those, it opens in your usual browser.

## Your privacy

The webcam video never leaves your computer and is not saved. The hand tracking is part of the plugin and works
without internet. The plugin also blocks the usage reports that the tracking software normally sends to Google.

## Something not working?

[Tell me about it](../../issues/new/choose). It helps to know your Krita version and what you did just before.

## Licence

Hand Reference is free software under the [GNU General Public License, version 3 or later](LICENSE).
What you draw with it is yours.

It includes work by others:

- The hand model is the generic hand from WebXR Input Profiles, by Amazon
  ([MIT licence](hand_reference/LICENSE-hand-model.md)).
- The hand tracking is MediaPipe, by Google ([Apache licence 2.0](hand_reference/webcam/LICENSE-mediapipe.txt)).

The music and some sounds in the video come from [Mixkit](https://mixkit.co/license/). The licence above does not cover them.

This is a community plugin. It is not made by the Krita team.

## For developers

The plugin is the `hand_reference` folder plus `hand_reference.desktop`. Run `python make_zip.py` to pack it.
