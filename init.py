"""Startup paths for Foundry Nuke, independent of the current directory."""
from pathlib import Path
import nuke

GIZMO_PATH = Path(__file__).resolve().parent / "gizmos"
nuke.pluginAddPath(str(GIZMO_PATH))
for directory in sorted(GIZMO_PATH.iterdir()):
    if directory.is_dir():
        nuke.pluginAddPath(str(directory))
