import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gizmos/ColorPalette/python"))
import palette_config as pc


class Knob:
    def __init__(self, value):
        self.v = value
    def value(self):
        return self.v
    def setValue(self, value):
        self.v = value


class Node:
    def __init__(self):
        self.knobs = {k: Knob(list(rgb) + [1]) for k, rgb in zip(pc.COLOR_NAMES, pc.DEFAULT_RGB)}
        self.knobs.update({k: Knob(v) for k, v in {
            "color_schemes_pulldown": "Analogous",
            "saturation_multiplier": 0.5, "apply_srgb": False,
            "export_path": "", "tile_color": 0,
            **{"color_group_{:02d}_lock".format(i): True for i in range(1, 5)},
        }.items()})
    def __getitem__(self, name):
        return self.knobs[name]
    def knob(self, name):
        return self.knobs.get(name)
    def name(self):
        return "ColorPalette1"


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.undo = []
        self.messages = []
        self.fake = types.SimpleNamespace(
            Undo=types.SimpleNamespace(begin=lambda title: self.undo.append(title),
                                       end=lambda: self.undo.append("end")),
            message=self.messages.append, ask=lambda message: True)
        self.mod_patch = patch.dict(sys.modules, {"nuke": self.fake})
        self.mod_patch.start()
        self.addCleanup(self.mod_patch.stop)
        import importlib
        import colorpalette_nuke
        self.adapter = importlib.reload(colorpalette_nuke)
        self.node = Node()

    def test_all_schemes_and_invalid(self):
        for scheme in self.adapter.SCHEMES:
            palette = self.adapter.color_scheme_set(scheme, [0.4, 0.1, 0.5, 1], .5)
            self.assertEqual(set(palette), set(pc.COLOR_NAMES[:5]))
            self.assertTrue(all(len(c) == 3 for c in palette.values()))
        with self.assertRaises(ValueError):
            self.adapter.color_scheme_set("", [0.4, 0.1, 0.5], .5)

    def test_generation_only_unlocked(self):
        before = {name: list(self.node[name].value()) for name in pc.COLOR_NAMES}
        seed = self.node["color01"].value()
        self.node["color_group_01_lock"].setValue(False)
        self.assertTrue(self.adapter.update_groups(self.node))
        self.assertEqual(len(seed), 4)
        self.assertNotEqual(self.node["color02"].value(), before["color02"])
        self.assertEqual(self.node["color06"].value(), before["color06"])
        self.assertEqual(self.undo, ["Update ColorPalette", "end"])
        self.node["color_schemes_pulldown"].setValue("")
        self.assertFalse(self.adapter.update_groups(self.node))

    def test_export_load_and_decline_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "palette.json"
            self.node["export_path"].setValue(str(path))
            self.node["apply_srgb"].setValue(True)
            saved = list(self.node["color01"].value())
            self.assertEqual(self.adapter.export_palette_json(self.node), path)
            self.node["color01"].setValue([0, 0, 0, 1])
            self.fake.ask = lambda _: False
            self.assertIsNone(self.adapter.export_palette_json(self.node))
            self.assertFalse(self.adapter.load_palette_json(self.node))
            self.fake.ask = lambda _: True
            self.assertTrue(self.adapter.load_palette_json(self.node))
            self.assertEqual(self.node["color01"].value(), saved)
            self.assertTrue(self.node["apply_srgb"].value())
            self.assertEqual(self.undo, ["Load ColorPalette", "end"])
            self.assertTrue(pc.apply_palette_color(self.node, "color01", path=path))
            self.assertEqual(self.node["tile_color"].value(), pc.rgb_to_tile_color(saved, True))
            self.node["export_path"].setValue(str(path.parent / "missing.json"))
            self.assertFalse(self.adapter.load_palette_json(self.node))
            self.assertEqual(self.node["color01"].value(), saved)


if __name__ == "__main__":
    unittest.main()
