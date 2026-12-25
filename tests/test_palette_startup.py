import runpy
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gizmos/ColorPalette/python"))
import palette_config


class Menu:
    def __init__(self):
        self.commands = {}
        self.menus = {}
    def addMenu(self, name):
        return self.menus.setdefault(name, Menu())
    def addCommand(self, name, callback, *args):
        self.commands[name] = callback


class StartupTest(unittest.TestCase):
    def test_absolute_directory_paths(self):
        seen = []
        fake = types.SimpleNamespace(pluginAddPath=seen.append)
        with patch.dict(sys.modules, {"nuke": fake}):
            runpy.run_path(str(ROOT / "init.py"))
            runpy.run_path(str(ROOT / "gizmos/ColorPalette/init.py"))
        self.assertIn(str(ROOT / "gizmos"), seen)
        self.assertIn(str(ROOT / "gizmos/ColorPalette/python"), seen)
        self.assertTrue(all(Path(p).is_absolute() and Path(p).is_dir() for p in seen))

    def test_menu_callbacks_and_curve_average(self):
        callbacks = []
        menus = {name: Menu() for name in ("Nodes", "Nuke")}
        class CurveNode:
            def Class(self):
                return "CurveTool"
            def __getitem__(self, key):
                curves = [types.SimpleNamespace(keys=lambda: [types.SimpleNamespace(y=1),
                                                              types.SimpleNamespace(y=3)])] * 3
                return types.SimpleNamespace(animations=lambda: curves)
        fake = types.SimpleNamespace(
            knobDefault=lambda *args: None,
            addOnUserCreate=lambda callback, args=(), nodeClass="*": callbacks.append((callback, args, nodeClass)),
            menu=menus.__getitem__, selectedNodes=lambda: [CurveNode()],
        )
        qt = types.SimpleNamespace(QtWidgets=object())
        with patch.dict(sys.modules, {"nuke": fake, "nukescripts": types.SimpleNamespace(), "PySide6": qt}):
            namespace = runpy.run_path(str(ROOT / "menu.py"))
        mapped = {cls: args[0] for _, args, cls in callbacks if args}
        self.assertEqual(mapped, namespace["NODE_PALETTE_COLORS"])
        palette_menu = menus["Nuke"].menus["miles"].menus["Palette"]
        self.assertIn("Apply Palette Color...", palette_menu.commands)
        self.assertIn("Reload Color Palette", palette_menu.commands)
        self.assertIn("nuke_startup/ColorPalette", menus["Nodes"].commands)
        self.assertEqual(namespace["curve_tool_min"]("".join(["min", "avg"])), (2.0, 2.0, 2.0))
        self.assertEqual(namespace["curve_tool_max"]("".join(["max", "avg"])), (2.0, 2.0, 2.0))


if __name__ == "__main__":
    unittest.main()
