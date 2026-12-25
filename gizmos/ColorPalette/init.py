from pathlib import Path
import nuke

nuke.pluginAddPath(str(Path(__file__).resolve().parent / "python"))
