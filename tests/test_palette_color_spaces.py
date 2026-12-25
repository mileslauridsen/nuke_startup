import copy
import math
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gizmos/ColorPalette/python"))
import palette_config as pc
from color_transform import LINEAR_SRGB, direct_srgb, make_ocio_transform
from nuke_color_transform import ProjectColor, _sdr_encoding, _view_space
from unittest.mock import patch


class DualOutputTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "palette.json"
        self.swatches = {n: rgb + (1.,) for n, rgb in zip(pc.COLOR_NAMES, pc.DEFAULT_RGB)}
        self.swatches["color01"] = (0.18, 0.18, 0.18, 0.5)
        self.swatches["color02"] = (-0.1, .5, 2.0, 0.3)
        self.direct = {"method": "direct_srgb", "space": "sRGB"}

    def test_dual_export_and_read_without_ocio(self):
        p = pc.build_palette_v2(self.swatches, LINEAR_SRGB, self.direct)
        pc.write_palette(p, self.path)
        data = pc.read_palette(self.path)
        self.assertEqual(data["schema_version"], 2)
        for name in pc.COLOR_NAMES:
            entry = data["colors"][name]
            self.assertEqual(set(entry), {"linear_rgba", "display_rgba", "hex", "nuke_tile_color"})
            self.assertEqual(tuple(entry["linear_rgba"]), self.swatches[name])
            self.assertEqual(entry["display_rgba"][3], self.swatches[name][3])
        self.assertEqual(data["colors"]["color01"]["hex"], "#767676")
        self.assertAlmostEqual(data["colors"]["color01"]["display_rgba"][0], .4613561295)
        self.assertEqual(data["colors"]["color02"]["linear_rgba"], [-.1, .5, 2., .3])
        self.assertLess(data["colors"]["color02"]["display_rgba"][0], 0)
        self.assertGreater(data["colors"]["color02"]["display_rgba"][2], 1)
        self.assertEqual(pc.get_palette_color("color01", "rgba", path=self.path), self.swatches["color01"])
        self.assertEqual(pc.get_palette_color("color01", "rgba", path=self.path, output="display")[:3],
                         direct_srgb(self.swatches["color01"][:3]))
        self.assertEqual(pc.get_palette_color("color01", path=self.path), 0x767676FF)
        with self.assertRaises(ValueError):
            pc.get_palette_color("color01", "hex", path=self.path, output="linear")

    def test_mandatory_renditions_and_stale_fields(self):
        p = pc.build_palette_v2(self.swatches, LINEAR_SRGB, self.direct)
        pc.write_palette(p, self.path)
        saved = self.path.read_bytes()
        for missing in ("linear_rgba", "display_rgba"):
            broken = copy.deepcopy(p)
            del broken["colors"]["color20"][missing]
            with self.assertRaises(ValueError):
                pc.write_palette(broken, self.path)
            self.assertEqual(self.path.read_bytes(), saved)
        broken = copy.deepcopy(p)
        broken["colors"]["color01"]["display_rgba"][0] = math.nan
        with self.assertRaises(ValueError):
            pc.write_palette(broken, self.path)
        broken = copy.deepcopy(p)
        broken["colors"]["color01"]["display_rgba"][3] = 1.
        with self.assertRaises(ValueError):
            pc.write_palette(broken, self.path)
        p["colors"]["color01"]["hex"] = "#000000"
        p["colors"]["color01"]["nuke_tile_color"] = 0
        pc.write_palette(p, self.path)
        self.assertEqual(pc.read_palette(self.path)["colors"]["color01"]["hex"], "#767676")

    def test_ocio_rendition_distinct_and_changes_only_display(self):
        spec = dict(method="ocio_view", config_id="config", context_id="context", encoding="sdr-video", display="sRGB", view="Film")
        before = copy.deepcopy(self.swatches)
        one = pc.build_palette_v2(self.swatches, "ACEScg", spec, lambda rgb: tuple(v * .5 for v in rgb))
        other = pc.build_palette_v2(self.swatches, "ACEScg", {**spec, "view": "Alternate"},
                                    lambda rgb: tuple(v * .75 for v in rgb))
        for name in pc.COLOR_NAMES:
            self.assertEqual(one["colors"][name]["linear_rgba"], other["colors"][name]["linear_rgba"])
            self.assertNotEqual(one["colors"][name]["display_rgba"], other["colors"][name]["display_rgba"])
        self.assertEqual(self.swatches, before)
        with self.assertRaises(ValueError):
            pc.build_palette_v2(self.swatches, "ACEScg", self.direct)
        with self.assertRaises(ValueError):
            pc.build_palette_v2(self.swatches, "ACEScg", spec)
        with self.assertRaises(ValueError):
            pc.build_palette_v2(self.swatches, "ACEScg", spec, lambda rgb: (math.inf, 0, 0))

    def test_fake_ocio_processor_passes_explicit_context_and_target(self):
        calls = []
        class Config:
            def getColorSpace(self, name):
                return object() if name in ("ACEScg", "sRGB") else None
            def getDisplays(self):
                return ["Monitor"]
            def getViews(self, display):
                return ["Film"]
            def getProcessor(self, *args):
                calls.append(args)
                return types.SimpleNamespace(getDefaultCPUProcessor=lambda: types.SimpleNamespace(
                    applyRGB=lambda rgb: [x * .5 for x in rgb]))
        fake = types.SimpleNamespace(
            ColorSpaceTransform=lambda **kw: kw, DisplayViewTransform=lambda **kw: kw, TRANSFORM_DIR_FORWARD="forward")
        cfg = Config()
        transform = make_ocio_transform(cfg, "ACEScg", display="Monitor", view="Film", context="shot", ocio=fake)
        self.assertEqual(transform((1, .5, 0)), (.5, .25, 0))
        self.assertEqual(calls, [("shot", {"src": "ACEScg", "display": "Monitor", "view": "Film"}, "forward")])
        make_ocio_transform(cfg, "ACEScg", target="sRGB", ocio=fake)
        self.assertEqual(calls[-1], ({"src": "ACEScg", "dst": "sRGB"},))
        with self.assertRaises(ValueError):
            make_ocio_transform(cfg, "ACEScg", display="Monitor", view="Bad", ocio=fake)

    def test_sdr_semantic_validation(self):
        def space(tag, name="Test"):
            return types.SimpleNamespace(getEncoding=lambda: tag, getName=lambda: name, isData=lambda: False)
        never = lambda _: self.fail("Tagged SDR or invalid encoding should not ask")
        self.assertEqual(_sdr_encoding(space("sdr-video"), never), "sdr-video")
        for invalid in ("log", "hdr-video", "edr-video", "scene-linear", "display-linear", "data"):
            with self.subTest(encoding=invalid), self.assertRaises(ValueError):
                _sdr_encoding(space(invalid), never)
        self.assertEqual(_sdr_encoding(space(""), lambda _: True), "confirmed-sdr")
        with self.assertRaises(ValueError):
            _sdr_encoding(space(""), lambda _: False)
        config = types.SimpleNamespace(
            getDisplayViewColorSpaceName=lambda d, v: "<USE_DISPLAY_NAME>",
            getColorSpace=lambda name: space("sdr-video", name))
        self.assertEqual(_view_space(config, "sRGB", "ACES").getName(), "sRGB")
        cfg = dict(method="ocio_space", config_id="id", context_id="ctx", space="LogC")
        for tag in (None, "log", "hdr-video"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                pc.build_palette_v2(self.swatches, "ACEScg", {**cfg, "encoding": tag}, lambda rgb: rgb)

    def test_project_describe_rejects_log_hdr_targets_before_processor(self):
        def space(name, encoding):
            return types.SimpleNamespace(getName=lambda: name, getEncoding=lambda: encoding, isData=lambda: False)
        spaces = {"Monitor": space("Monitor", "sdr-video"), "LogC": space("LogC", "log"),
                  "PQ": space("PQ", "hdr-video")}
        project = ProjectColor.__new__(ProjectColor)
        project.config = types.SimpleNamespace(getColorSpace=spaces.get,
            getDisplayViewColorSpaceName=lambda display, view: view)
        project.working = "ACEScg"
        project.nuke = types.SimpleNamespace(ask=lambda _: False)
        project.config_id = "id"
        project.context_id = "ctx"
        project.context = "context"
        project.ocio = object()
        with patch("nuke_color_transform.make_ocio_transform", return_value=lambda x: x) as factory:
            for invalid in ("LogC", "PQ"):
                with self.assertRaises(ValueError):
                    project.describe("OCIO Color Space", target=invalid)
                with self.assertRaises(ValueError):
                    project.describe("OCIO Display/View", display="Monitor", view=invalid)
            factory.assert_not_called()
            for method, kwargs in (("OCIO Color Space", {"target": "Monitor"}),
                                   ("OCIO Display/View", {"display": "Monitor", "view": "Monitor"})):
                output, _ = project.describe(method, **kwargs)
                self.assertEqual(output["encoding"], "sdr-video")
            self.assertEqual(factory.call_count, 2)

    def test_legacy_display_packing_unchanged(self):
        p = pc.default_palette()
        p["packing"] = "srgb_transfer"
        pc.write_palette(p, self.path)
        value = pc.get_palette_color("color01", "rgb", path=self.path)
        self.assertEqual(value, pc.DEFAULT_RGB[0])
        self.assertEqual(pc.get_palette_color("color01", path=self.path), pc.rgb_to_tile_color(value, True))


if __name__ == "__main__":
    unittest.main()
