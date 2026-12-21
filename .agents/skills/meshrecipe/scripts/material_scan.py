# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read a stand-alone static blend in a disposable Blender process."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pbr_worker import open_static
from records import write

if __name__ == "__main__":
    src, dst = map(Path, sys.argv[sys.argv.index("--") + 1:])
    write(dst, open_static(src))
