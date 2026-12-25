import importlib.util
import json
import math
import os
import re
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gizmos/ColorPalette/python"))
import palette_config as pc
import colorpalette as colors


class PaletteConfigTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "palette.json"
        pc._CACHE.clear()

    def test_default_matches_all_gizmo_constants(self):
        text = (ROOT / "gizmos/ColorPalette/ColorPalette.gizmo").read_text()
        values = {}
        for block in re.findall(r"(?ms)^ Constant \{\n(.*?)^ \}", text):
            color = re.search(r"(?m)^  color \{([^}]+)\}", block)
            name = re.search(r"(?m)^  name Constant(\d+)", block)
            if color and name:
                values["color{:02d}".format(int(name[1]))] = tuple(map(float, color[1].split()))
        self.assertEqual(len(values), 20)
        for name, rgba in values.items():
            self.assertEqual(tuple(pc.default_palette()["colors"][name]["rgba"]), rgba)

    def test_pack_and_srgb(self):
        self.assertEqual(pc.rgb_to_tile_color((1.5, -0.2, 0.5)), 0xFF0080FF)
        self.assertEqual(pc.rgb_to_hex((1.5, -0.2, 0.5)), "#FF0080")
        self.assertEqual(pc.rgb_to_hex((0.18, 0.18, 0.18), True), "#767676")
        self.assertEqual(pc.rgb_to_tile_color((1, 1, 1)), 0xFFFFFFFF)
        with self.assertRaises(ValueError):
            pc.rgb_to_hex((math.nan, 0, 0))

    def test_round_trip_and_formats(self):
        palette = pc.default_palette()
        palette["colors"]["color01"].update(rgb=[0.18, -0.1, 2.0], rgba=[0.18, -0.1, 2.0, 0.5])
        palette["packing"] = "srgb_transfer"
        pc.write_palette(palette, self.path)
        parsed = json.loads(self.path.read_text())
        self.assertEqual(parsed["colors"]["color01"]["hex"], "#7600FF")
        self.assertEqual(pc.get_palette_color("color1", "rgba", path=self.path),
                         (0.18, -0.1, 2.0, 0.5))
        self.assertEqual(pc.get_palette_color("color01", "tile_color", path=self.path), 0x7600FFFF)
        self.assertEqual(pc.get_palette_color("color21", default=42, path=self.path), 42)
        with self.assertRaises(ValueError):
            pc.get_palette_color("color01", "bad", path=self.path)

    def test_path_order_and_cache_invalidation(self):
        alternate = Path(self.temp.name) / "alternate.json"
        with patch.dict(os.environ, {"NUKE_COLOR_PALETTE_JSON": str(self.path)}):
            self.assertEqual(pc.resolve_palette_path(), self.path)
            self.assertEqual(pc.resolve_palette_path(alternate), alternate)
            palette = pc.default_palette()
            pc.write_palette(palette)
            self.assertEqual(pc.get_palette_color("color01", "rgb"), pc.DEFAULT_RGB[0])
            palette["colors"]["color01"].update(rgb=[1, 0, 0], rgba=[1, 0, 0, 1])
            pc.write_palette(palette)
            self.assertEqual(pc.get_palette_color("color01", "rgb"), (1, 0, 0))
            cached = pc.load_palette()
            cached["colors"]["color01"]["rgb"][0] = 0
            self.assertEqual(pc.load_palette()["colors"]["color01"]["rgb"][0], 1)
            palette["colors"]["color01"].update(rgb=[0, 1, 0], rgba=[0, 1, 0, 1])
            self.path.write_text(json.dumps(palette))
            self.assertEqual(pc.get_palette_color("color01", "rgb"), (0, 1, 0))

    def test_missing_and_invalid_config(self):
        self.assertEqual(pc.load_palette(self.path)["colors"]["color01"]["rgb"], list(pc.DEFAULT_RGB[0]))
        self.path.write_text('{"schema_version": 2}')
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            self.assertEqual(pc.load_palette(self.path)["colors"]["color01"]["rgb"], list(pc.DEFAULT_RGB[0]))
            pc.load_palette(self.path)
            self.assertEqual(len(caught), 1)
        with self.assertRaises(ValueError):
            pc.read_palette(self.path)
        broken = pc.default_palette()
        del broken["colors"]["color20"]
        with self.assertRaises(ValueError):
            pc.write_palette(broken, self.path)
        self.assertEqual(self.path.read_text(), '{"schema_version": 2}')

    def test_reject_non_json_and_nonstandard_numbers(self):
        self.path.write_text("schema_version: 1\n")
        with self.assertRaises(ValueError):
            pc.read_palette(self.path)
        self.path.write_text('{"schema_version": 1, "extra": NaN}')
        with self.assertRaisesRegex(ValueError, "Invalid JSON numeric constant"):
            pc.read_palette(self.path)

    def test_hue_and_luminance(self):
        self.assertAlmostEqual(colors.luma((1, 0, 0)), 0.2126)
        self.assertAlmostEqual(colors.luma((1, 1, 1)), 1.0)
        self.assertAlmostEqual(colors.hue_shift(0.4, 0.2, 0), 0.4)


if __name__ == "__main__":
    unittest.main()
