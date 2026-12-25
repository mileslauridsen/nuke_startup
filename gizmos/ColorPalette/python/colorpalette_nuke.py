"""Nuke adapter for palette generation and config round-trip."""

import nuke
import colorpalette
import palette_config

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


def export_palette_json(node=None):
    node = node if node is not None else nuke.thisNode()
    try:
        target = palette_config.resolve_palette_path(_path(node), for_write=True)
        if target.exists() and not nuke.ask("Overwrite existing palette?\n" + str(target)):
            return None
        palette = palette_config.build_palette(
            {name: _rgba(node[name].value()) for name in palette_config.COLOR_NAMES},
            palette_name=node.name(),
            source_node=node.name(),
            scheme=node["color_schemes_pulldown"].value(),
            saturation_multiplier=node["saturation_multiplier"].value(),
            locks=[bool(node["color_group_{:02d}_lock".format(i)].value())
                   for i in range(1, 5)],
            apply_srgb=bool(node["apply_srgb"].value()),
        )
        target = palette_config.write_palette(palette, target)
    except (OSError, ValueError, TypeError) as exc:
        nuke.message("Palette export failed: {}".format(exc))
        return None
    nuke.message("Palette exported:\n" + str(target))
    return target


def load_palette_json(node=None):
    node = node if node is not None else nuke.thisNode()
    try:
        palette = palette_config.read_palette(_path(node))
    except (OSError, ValueError, TypeError) as exc:
        nuke.message("Palette load failed: {}".format(exc))
        return False
    # An explicit load replaces all swatches, including locked groups.
    if not nuke.ask("Load palette and replace all 20 colors (including locked groups)?"):
        return False
    nuke.Undo.begin("Load ColorPalette")
    try:
        for name in palette_config.COLOR_NAMES:
            node[name].setValue(list(palette["colors"][name]["rgba"]))
        if palette.get("scheme") in SCHEMES:
            node["color_schemes_pulldown"].setValue(palette["scheme"])
        if "saturation_multiplier" in palette:
            node["saturation_multiplier"].setValue(palette["saturation_multiplier"])
        for i in range(1, 5):
            group = palette.get("groups", {}).get("group{:02d}".format(i))
            if group is not None:
                node["color_group_{:02d}_lock".format(i)].setValue(group["locked"])
        node["apply_srgb"].setValue(palette.get("packing") == "srgb_transfer")
    finally:
        nuke.Undo.end()
    return True
