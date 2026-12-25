import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gizmos/ColorPalette/python"))
import palette_config as pc
from color_transform import LINEAR_SRGB, direct_srgb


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
            "saturation_multiplier": 0.5,
            "linear_space": "", "linear_config_id": "", "display_method": "Auto",
            "display_target": "", "display_device": "", "display_view": "",
            "output_status": "SCENE-LINEAR",
            "export_path": "", "tile_color": 0,
            **{"color_group_{:02d}_lock".format(i): True for i in range(1, 5)},
        }.items()})
    def __getitem__(self, name):
        return self.knobs[name]
    def knob(self, name):
        return self.knobs.get(name)
    def name(self):
        return "ColorPalette1"
    def begin(self):
        pass
    def end(self):
        pass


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
        project = types.SimpleNamespace(
            config=None, working=LINEAR_SRGB, config_id=None,
            describe=lambda *args: ({"method": "direct_srgb", "space": "sRGB"}, direct_srgb),
            linear_conversion=lambda space: lambda rgb: tuple(rgb))
        self.project_patch = patch.object(self.adapter, "ProjectColor", return_value=project)
        self.project_patch.start()
        self.addCleanup(self.project_patch.stop)
        raw = object()
        self.fake.toNode = lambda name: {
            "NoOp1": raw, "Output1": types.SimpleNamespace(input=lambda n: raw)
        }.get(name)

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
            self.node["display_method"].setValue("Direct sRGB")
            saved = list(self.node["color01"].value())
            self.assertEqual(self.adapter.export_palette_json(self.node), path)
            data = pc.read_palette(path)
            self.assertEqual(data["schema_version"], 2)
            self.assertEqual(data["linear_space"], LINEAR_SRGB)
            self.assertEqual(data["colors"]["color01"]["linear_rgba"], saved)
            self.node["color01"].setValue([0, 0, 0, 1])
            self.fake.ask = lambda _: False
            self.assertIsNone(self.adapter.export_palette_json(self.node))
            self.assertFalse(self.adapter.load_palette_json(self.node))
            self.fake.ask = lambda _: True
            self.assertTrue(self.adapter.load_palette_json(self.node))
            self.assertEqual(self.node["color01"].value(), saved)
            self.assertEqual(self.node["display_method"].value(), "Direct sRGB")
            self.assertEqual(self.undo, ["Load ColorPalette", "end"])
            self.assertTrue(pc.apply_palette_color(self.node, "color01", path=path))
            self.assertEqual(self.node["tile_color"].value(), pc.rgb_to_tile_color(saved, True))
            self.node["export_path"].setValue(str(path.parent / "missing.json"))
            self.assertFalse(self.adapter.load_palette_json(self.node))
            self.assertEqual(self.node["color01"].value(), saved)


    def test_legacy_load_requires_explicit_linear_space(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "palette.json"
            pc.write_palette(pc.default_palette(), path)
            self.node["export_path"].setValue(str(path))
            self.fake.ask = lambda _: False
            self.assertFalse(self.adapter.load_palette_json(self.node))
            self.assertEqual(self.node["linear_space"].value(), "")
            self.fake.ask = lambda _: True
            self.assertTrue(self.adapter.load_palette_json(self.node))
            self.assertEqual(self.node["linear_space"].value(), LINEAR_SRGB)
            self.assertEqual(self.adapter.export_palette_json(self.node), path)
            self.assertEqual(pc.read_palette(path)["schema_version"], 2)

    def test_failed_transform_does_not_replace_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "palette.json"
            self.node["export_path"].setValue(str(path))
            self.assertEqual(self.adapter.export_palette_json(self.node), path)
            previous = path.read_bytes()
            self.node["linear_space"].setValue("ACEScg")
            self.assertIsNone(self.adapter.export_palette_json(self.node))
            self.assertEqual(path.read_bytes(), previous)


    def test_baked_output_and_rollback(self):
        class GraphNode:
            def __init__(self, name, rgba=None):
                self.label = name
                self.rgba = rgba
                self.connection = None
                self.knobs = {}
            def Class(self):
                return "Expression"
            def knob(self, name):
                return self.knobs.get(name)
            def addKnob(self, knob):
                self.knobs[knob.name] = knob
            def name(self):
                return self.label
            def setName(self, value):
                self.label = value
            def input(self, index):
                return self.connection
            def setInput(self, index, value):
                self.connection = value
            def sample(self, channel, x, y):
                index = ("rgba.red", "rgba.green", "rgba.blue").index(channel)
                return direct_srgb(self.connection.rgba[:3])[index]
        raw = GraphNode("NoOp1")
        output = GraphNode("Output1")
        output.setInput(0, raw)
        nodes = {"NoOp1": raw, "Output1": output}
        for i, name in enumerate(pc.COLOR_NAMES, 1):
            nodes["Constant{}".format(i)] = GraphNode(name, self.node[name].value())
        deleted = []
        self.fake.toNode = nodes.get
        self.fake.delete = deleted.append
        class Marker(Knob):
            def __init__(self, name):
                super().__init__("")
                self.name = name
            def setVisible(self, visibility):
                pass
        self.fake.String_Knob = Marker
        with patch.object(self.adapter, "create_image_transform", return_value=GraphNode("temp")):
            self.assertTrue(self.adapter.set_image_output(True, self.node))
        baked = output.input(0)
        self.assertEqual(baked.name(), "PaletteDisplayOutput")
        self.assertIn("BAKED DISPLAY", self.node["output_status"].value())
        broken = GraphNode("broken")
        broken.sample = lambda *a: 0
        with patch.object(self.adapter, "create_image_transform", return_value=broken):
            self.assertFalse(self.adapter.set_image_output(True, self.node))
        self.assertIs(output.input(0), baked)
        self.assertIn(broken, deleted)
        self.assertTrue(self.adapter.set_image_output(False, self.node))
        self.assertIs(output.input(0), raw)
        self.assertIn(baked, deleted)
        unrelated = GraphNode("PaletteDisplayOutput")
        output.setInput(0, unrelated)
        self.assertFalse(self.adapter.set_image_output(False, self.node))
        self.assertIs(output.input(0), unrelated)
        self.assertNotIn(unrelated, deleted)


if __name__ == "__main__":
    unittest.main()
