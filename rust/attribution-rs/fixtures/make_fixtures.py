"""Reset the attribution fixtures: a fresh folder, a missing folder, and one with an existing credit."""

import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))

for name in ("fresh", "newdir", "existing"):
    shutil.rmtree(os.path.join(ROOT, name), ignore_errors=True)

os.makedirs(os.path.join(ROOT, "fresh"), exist_ok=True)
existing = os.path.join(ROOT, "existing")
os.makedirs(existing, exist_ok=True)
with open(os.path.join(existing, "Zakuinfo.txt"), "w", encoding="utf-8", newline="\n") as handle:
    handle.write("-- fetched by zakuro-cli\n")
