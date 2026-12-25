"""Nuke adapter for palette generation and config round-trip."""

import math
import nuke
import colorpalette
import palette_config
from nuke_color_transform import ProjectColor, create_image_transform

SCHEMES = (
    "Analogous", "Analogous Spectrum", "Complementary",
    "Split Complementary", "Triadic", "Square", "Rectangular", "Shades",
)
SCHEME_FUNCTIONS = {
    "Analogous": lambda rgb, sat: colorpalette.analogous(rgb, sat),
    "Analogous Spectrum": lambda rgb, sat: colorpalette.analogous_spectrum(rgb),
    "Complementary": lambda rgb, sat: colorpalette.complementary(rgb, sat),
    "Split Complementary": lambda rgb, sat: colorpalette.split_complement(rgb, sat),
    "Triadic": lambda rgb, sat: colorpalette.triadic(rgb, sat),
    "Square": lambda rgb, sat: colorpalette.square(rgb),
    "Rectangular": lambda rgb, sat: colorpalette.rectangular(rgb),
    "Shades": lambda rgb, sat: colorpalette.shades(rgb, dark=0.05),
}


def color_scheme_set(scheme, rgb, sat_mult):
    if scheme not in SCHEME_FUNCTIONS:
        raise ValueError("Color scheme not available: {}".format(scheme))
    return SCHEME_FUNCTIONS[scheme](tuple(rgb[:3]), sat_mult)


def update_groups(node=None):
    node = node if node is not None else nuke.thisNode()
    scheme = node["color_schemes_pulldown"].value()
    sat_mult = node["saturation_multiplier"].value()
    if scheme not in SCHEMES:
        nuke.message("Choose a valid color scheme.")
        return False
    # Compute updates before writing any knobs. Do not mutate knob.value().
    updates = []
    for i in range(4):
        if node["color_group_{:02d}_lock".format(i + 1)].value():
            continue
        names = palette_config.COLOR_NAMES[i * 5:(i + 1) * 5]
        colors = color_scheme_set(scheme, node[names[0]].value()[:3], sat_mult)
        for name, key in zip(names, palette_config.COLOR_NAMES[:5]):
            updates.append((name, list(colors[key]) + [1.0]))
    if updates:
        nuke.Undo.begin("Update ColorPalette")
        try:
            for name, rgba in updates:
                node[name].setValue(rgba)
        finally:
            nuke.Undo.end()
    return True


def _path(node):
    # An explicitly entered path takes precedence over environment and user defaults.
    knob = node.knob("export_path")
    return (knob.value().strip() or None) if knob is not None else None


def _rgba(value):
    value = tuple(value)
    return value + (1.0,) if len(value) == 3 else value


def _project_and_settings(node):
    project = ProjectColor(nuke)
    declared = node["linear_space"].value().strip()
    if not declared:
        if not nuke.ask("Confirm the palette's existing RGB values are in {}?".format(project.working)):
            raise ValueError("Linear space was not confirmed")
        node["linear_space"].setValue(project.working)
        node["linear_config_id"].setValue(project.config_id or "")
    elif declared != project.working or node["linear_config_id"].value() != (project.config_id or ""):
        raise ValueError("Palette does not match current project linear space/config. "
                         "Load its JSON in the matching project, or import with explicit conversion.")
    method = node["display_method"].value()
    if method == "Auto":
        method = "OCIO Display/View" if project.config is not None else "Direct sRGB"
    descriptor, transform = project.describe(
        method, node["display_target"].value().strip(),
        node["display_device"].value().strip(), node["display_view"].value().strip())
    return project, descriptor, transform


def _metadata(node):
    return dict(palette_name=node.name(), source_node=node.name(),
                scheme=node["color_schemes_pulldown"].value(),
                saturation_multiplier=node["saturation_multiplier"].value(),
                locks=[bool(node["color_group_{:02d}_lock".format(i)].value())
                       for i in range(1, 5)])


def _verify_native(node, replacement, transform):
    # No labels or ContactSheet filtering: compare the actual constants.
    for i, name in enumerate(palette_config.COLOR_NAMES, 1):
        constant = nuke.toNode("Constant{}".format(i))
        if constant is None:
            raise ValueError("Missing palette Constant")
        replacement.setInput(0, constant)
        expected = transform(_rgba(node[name].value())[:3])
        actual = [replacement.sample(ch, 0.5, 0.5)
                  for ch in ("rgba.red", "rgba.green", "rgba.blue")]
        if not all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-5)
                   for a, b in zip(actual, expected)):
            raise ValueError("Native transform differs from JSON processor: " + name)


def _verify_export_transform(node, project, descriptor, transform):
    # Use Nuke's own transform in the active project as a cross-check on the
    # separately loaded CPU configuration and context. No output rewiring.
    probe = None
    nuke.Undo.begin("Verify palette display transform")
    try:
        node.begin()
        try:
            raw = nuke.toNode("NoOp1")
            if raw is None:
                raise ValueError("ColorPalette contact sheet not found")
            probe = create_image_transform(nuke, project, descriptor, raw)
            _verify_native(node, probe, transform)
        finally:
            try:
                if probe is not None:
                    nuke.delete(probe)
            finally:
                node.end()
    finally:
        nuke.Undo.end()


def _build(node):
    swatches = {name: _rgba(node[name].value()) for name in palette_config.COLOR_NAMES}
    if node.knob("linear_space") is None:
        raise ValueError("This is a legacy ColorPalette node; create the updated gizmo "
                         "and load its v1 JSON before exporting v2.")
    project, descriptor, transform = _project_and_settings(node)
    if descriptor["method"] != "direct_srgb":
        _verify_export_transform(node, project, descriptor, transform)
    return palette_config.build_palette_v2(swatches, project.working, descriptor,
                                           transform, **_metadata(node))


def show_available_outputs(node=None):
    node = node if node is not None else nuke.thisNode()
    try:
        project = ProjectColor(nuke)
        if project.config is None:
            nuke.message("Native linear Rec.709: Direct sRGB is available.")
            return
        config = project.config
        pairs = ["{} / {}".format(d, v) for d in config.getDisplays()
                 for v in config.getViews(d)]
        spaces = [name for name in config.getColorSpaceNames()
                  if not config.getColorSpace(name).isData()]
        nuke.message("Working space: {}\nDisplay / view:\n{}\nColor spaces:\n{}"
                     .format(project.working, "\n".join(pairs), "\n".join(spaces)))
    except Exception as exc:
        nuke.message("Cannot list output spaces: {}".format(exc))


_OUTPUT_MARKER = "colorpalette_managed_output"
_OUTPUT_TAG = "nuke_startup.ColorPalette.display.v2"


def _owned_output(node):
    if node is None or node.name() != "PaletteDisplayOutput":
        return False
    marker = node.knob(_OUTPUT_MARKER)
    return (marker is not None and marker.value() == _OUTPUT_TAG and
            node.Class() in ("Expression", "OCIOColorSpace", "OCIODisplay"))


def _mark_output(node):
    marker = nuke.String_Knob(_OUTPUT_MARKER)
    marker.setValue(_OUTPUT_TAG)
    marker.setVisible(False)
    node.addKnob(marker)


def set_image_output(baked=False, node=None):
    """Switch the live contact sheet using validated native host transforms."""
    node = node if node is not None else nuke.thisNode()
    try:
        if baked:
            project, descriptor, transform = _project_and_settings(node)
            # Validate the requested processor on every swatch before changing graph.
            for name in palette_config.COLOR_NAMES:
                palette_config._channels(transform(_rgba(node[name].value())[:3]), 3)
        else:
            # Returning to raw always remains possible, even if OCIO is unavailable.
            descriptor = None
        nuke.Undo.begin("Set ColorPalette image output")
        try:
            node.begin()
            try:
                raw = nuke.toNode("NoOp1")
                output = nuke.toNode("Output1")
                if raw is None or output is None:
                    raise ValueError("ColorPalette output nodes not found")
                old = output.input(0)
                owned_name = "PaletteDisplayOutput"
                if old != raw and not _owned_output(old):
                    raise ValueError("Unexpected output connection; no custom nodes changed")
                replacement = raw
                try:
                    if baked:
                        replacement = create_image_transform(nuke, project, descriptor, raw)
                        # Validate Nuke's actual transform before connecting it.
                        _verify_native(node, replacement, transform)
                        _mark_output(replacement)
                        replacement.setInput(0, raw)
                    output.setInput(0, replacement)
                    if output.input(0) != replacement:
                        raise ValueError("Unable to connect output transform")
                except Exception:
                    if output.input(0) == replacement:
                        output.setInput(0, old)
                    if replacement != raw:
                        nuke.delete(replacement)
                    raise
                if old != raw:
                    nuke.delete(old)
                if baked:
                    replacement.setName(owned_name)
            finally:
                node.end()
            description = (descriptor.get("space") or
                           "{}/{}".format(descriptor.get("display"), descriptor.get("view"))) if baked else ""
            node["output_status"].setValue(
                "BAKED DISPLAY: {} — view Raw/identity".format(description) if baked
                else "SCENE-LINEAR: " + (node["linear_space"].value() or "unconfirmed"))
        finally:
            nuke.Undo.end()
        return True
    except Exception as exc:
        nuke.message("Palette output failed: {}".format(exc))
        return False


def copy_palette_color(node=None):
    node = node if node is not None else nuke.thisNode()
    try:
        palette = _build(node)
        color = palette["colors"][node["copy_color"].value()]
        fmt = node["copy_format"].value()
        value = color[fmt]
        if isinstance(value, list):
            value = ", ".join("{:.9g}".format(c) for c in value)
        elif fmt == "nuke_tile_color":
            value = "0x{:08X}".format(value)
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            from PySide2.QtWidgets import QApplication
        QApplication.clipboard().setText(str(value))
    except Exception as exc:
        nuke.message("Palette copy failed: {}".format(exc))


def export_palette_json(node=None):
    node = node if node is not None else nuke.thisNode()
    try:
        target = palette_config.resolve_palette_path(_path(node), for_write=True)
        if target.exists() and not nuke.ask("Overwrite existing palette?\n" + str(target)):
            return None
        palette = _build(node)
        target = palette_config.write_palette(palette, target)
    except Exception as exc:
        nuke.message("Palette export failed: {}".format(exc))
        return None
    nuke.message("Palette exported:\n" + str(target))
    return target


def load_palette_json(node=None):
    node = node if node is not None else nuke.thisNode()
    try:
        palette = palette_config.read_palette(_path(node))
        if node.knob("linear_space") is None:
            raise ValueError("Create the updated ColorPalette gizmo before loading")
        project = ProjectColor(nuke)
        version = palette["schema_version"]
        if version == 1:
            if not nuke.ask("Legacy palette has unspecified primaries. Confirm its RGB values "
                            "are already in {}?".format(project.working)):
                return False
            swatches = {name: palette["colors"][name]["rgba"] for name in palette_config.COLOR_NAMES}
            descriptor = None
        else:
            space = palette["linear_space"]
            descriptor = palette["display_output"]
            # An identically named color space in another configuration need not
            # be equivalent. Require the original config for OCIO palettes.
            if descriptor["method"] != "direct_srgb" and descriptor["config_id"] != project.config_id:
                raise ValueError("Palette OCIO config differs from current project")
            if space != project.working and not nuke.ask(
                    "Convert stored linear colors from {} to {} on import?"
                    .format(space, project.working)):
                return False
            convert = project.linear_conversion(space)
            swatches = {}
            for name in palette_config.COLOR_NAMES:
                rgba = palette["colors"][name]["linear_rgba"]
                swatches[name] = list(palette_config._channels(convert(rgba[:3]), 3)) + [rgba[3]]
        node.begin()
        try:
            output = nuke.toNode("Output1")
            raw = nuke.toNode("NoOp1")
            if output is None or raw is None:
                raise ValueError("ColorPalette output nodes not found")
            previous = output.input(0)
            if previous != raw and not _owned_output(previous):
                raise ValueError("Unexpected output connection; no colors changed")
        finally:
            node.end()
        if not nuke.ask("Load palette and replace all 20 colors (including locked groups)?"):
            return False
    except Exception as exc:
        nuke.message("Palette load failed: {}".format(exc))
        return False
    nuke.Undo.begin("Load ColorPalette")
    try:
        for name, rgba in swatches.items():
            node[name].setValue(rgba)
        if palette.get("scheme") in SCHEMES:
            node["color_schemes_pulldown"].setValue(palette["scheme"])
        if "saturation_multiplier" in palette:
            node["saturation_multiplier"].setValue(palette["saturation_multiplier"])
        for i in range(1, 5):
            group = palette.get("groups", {}).get("group{:02d}".format(i))
            if group is not None:
                node["color_group_{:02d}_lock".format(i)].setValue(group["locked"])
        node["linear_space"].setValue(project.working)
        node["linear_config_id"].setValue(project.config_id or "")
        if descriptor is not None:
            node["display_method"].setValue(
                "Auto" if descriptor["method"] == "direct_srgb" and project.working != palette["linear_space"]
                else {"direct_srgb": "Direct sRGB", "ocio_view": "OCIO Display/View",
                      "ocio_space": "OCIO Color Space"}[descriptor["method"]])
            node["display_target"].setValue(descriptor.get("space", "") if descriptor["method"] == "ocio_space" else "")
            node["display_device"].setValue(descriptor.get("display", ""))
            node["display_view"].setValue(descriptor.get("view", ""))
        else:
            node["display_method"].setValue("Auto")
            for key in ("display_target", "display_device", "display_view"):
                node[key].setValue("")
        # Reset baked state on import, so loading cannot silently retain an old view.
        node.begin()
        try:
            output = nuke.toNode("Output1")
            raw = nuke.toNode("NoOp1")
            if output is not None and raw is not None and output.input(0) != raw:
                old = output.input(0)
                if not _owned_output(old):
                    raise ValueError("Unexpected output connection")
                output.setInput(0, raw)
                nuke.delete(old)
        finally:
            node.end()
        node["output_status"].setValue("SCENE-LINEAR")
    except Exception as exc:
        nuke.message("Palette load incomplete; undo to restore previous palette: {}".format(exc))
        return False
    finally:
        nuke.Undo.end()
    return True
