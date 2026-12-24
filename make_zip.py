# SPDX-License-Identifier: GPL-3.0-or-later
"""Packs the plugin into hand-reference.zip, ready for Krita's plugin importer."""
import os
import zipfile

os.chdir(os.path.dirname(os.path.abspath(__file__)))
with zipfile.ZipFile('hand-reference.zip', 'w', zipfile.ZIP_DEFLATED) as pack:
    pack.write('hand_reference.desktop')
    for folder, inside, files in os.walk('hand_reference'):
        inside[:] = sorted(name for name in inside if name != '__pycache__')
        pack.write(folder)      # Krita only finds a plugin whose folder is listed too.
        for name in sorted(files):
            pack.write(os.path.join(folder, name))
print('Made hand-reference.zip')
