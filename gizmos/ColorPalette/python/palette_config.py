"""Nuke-independent, versioned palette config and packed-color helpers."""

import copy
import datetime
import json
import math
import os
import re
import tempfile
import warnings
from pathlib import Path

from color_transform import LINEAR_SRGB, direct_srgb

COLOR_NAMES = tuple("color{:02d}".format(i) for i in range(1, 21))
# Match Constant1 through Constant20 in the shipped ColorPalette gizmo.
DEFAULT_RGB = (
    (0.4695375282, 0.08387654275, 0.4999999702),
    (0.2615590391, 0.08387654275, 0.4999999702),
    (0.08387654275, 0.1141725354, 0.4999999702),
    (0.08387654275, 0.3221510244, 0.4999999702),
    (0.08387654275, 0.4999999702, 0.4698704269),
    (0.25, 0.03908775747, 0.08484043181),
    (0.2, 0.03127020598, 0.06787234545),
    (0.15, 0.02345265448, 0.05090425909),
    (0.1, 0.01563510299, 0.03393617272),
    (0.05, 0.007817551494, 0.01696808636),
    (0.1284306645, 0.5, 0.4440882922),
    (0.4366569055, 0.1284306645, 0.5),
    (0.5, 0.4515196789, 0.1284306645),
    (0.4683284528, 0.3142153322, 0.5),
    (0.5, 0.4757598395, 0.3142153322),
    (0.25, 0.25, 0.25),
    (0.2, 0.2, 0.2),
    (0.15, 0.15, 0.15),
    (0.1, 0.1, 0.1),
    (0.05, 0.05, 0.05),
)
_CACHE = {}


def _channels(values, count):
    if not isinstance(values, (list, tuple)) or len(values) != count:
        raise ValueError("Expected {} numeric channels".format(count))
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) for v in values):
        raise ValueError("Color channels must be finite numbers")
    return tuple(float(v) for v in values)


def _pack_channels(rgb, apply_srgb=False):
    rgb = _channels(list(rgb)[:3], 3)
    def encode(c):
        c = max(0.0, min(1.0, c))
        if apply_srgb:
            c = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
        return int(round(c * 255))
    return tuple(encode(c) for c in rgb)


def rgb_to_hex(rgb, apply_srgb=False):
    return "#{:02X}{:02X}{:02X}".format(*_pack_channels(rgb, apply_srgb))


def rgb_to_tile_color(rgb, apply_srgb=False):
    r, g, b = _pack_channels(rgb, apply_srgb)
    return (r << 24) | (g << 16) | (b << 8) | 0xFF


def _color_entry(rgba, apply_srgb):
    rgba = _channels(rgba, 4)
    rgb = rgba[:3]
    return {"rgb": list(rgb), "rgba": list(rgba),
            "hex": rgb_to_hex(rgb, apply_srgb),
            "nuke_tile_color": rgb_to_tile_color(rgb, apply_srgb)}


def build_palette(swatches, palette_name="default", source_node="ColorPalette",
                  scheme="Analogous", saturation_multiplier=0.5, locks=None,
                  apply_srgb=False):
    """Construct schema v1 with raw RGB(A) and display packing metadata."""
    if set(swatches) != set(COLOR_NAMES):
        raise ValueError("Palette requires exactly color01 through color20")
    if locks is None:
        locks = [True] * 4
    if len(locks) != 4 or any(type(v) is not bool for v in locks):
        raise ValueError("Expected four group locks")
    saturation_multiplier = _channels([saturation_multiplier], 1)[0]
    if not isinstance(scheme, str):
        raise ValueError("Expected a color scheme name")
    if type(apply_srgb) is not bool:
        raise ValueError("apply_srgb must be boolean")
    return {
        "schema_version": 1,
        "palette_name": str(palette_name),
        "source_node": str(source_node),
        "color_space": "linear_rgb",
        "packing": "srgb_transfer" if apply_srgb else "raw",
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "scheme": scheme,
        "saturation_multiplier": saturation_multiplier,
        "groups": {
            "group{:02d}".format(i + 1): {
                "locked": locks[i], "colors": list(COLOR_NAMES[i * 5:(i + 1) * 5])
            } for i in range(4)
        },
        "colors": {name: _color_entry(swatches[name], apply_srgb)
                   for name in COLOR_NAMES},
    }


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing or invalid " + field)
    return value


def _display_descriptor(linear_space, output):
    _text(linear_space, "linear_space")
    if not isinstance(output, dict):
        raise ValueError("Expected display_output descriptor")
    method = output.get("method")
    if method == "direct_srgb":
        if linear_space != LINEAR_SRGB or output.get("space") != "sRGB":
            raise ValueError("Direct sRGB requires explicitly declared linear Rec.709 primaries")
    elif method in ("ocio_view", "ocio_space"):
        _text(output.get("config_id"), "config_id")
        _text(output.get("context_id"), "context_id")
        if output.get("encoding") not in ("sdr-video", "confirmed-sdr"):
            raise ValueError("OCIO display output requires a declared or explicitly confirmed SDR encoding")
        if method == "ocio_view":
            _text(output.get("display"), "display")
            _text(output.get("view"), "view")
        else:
            _text(output.get("space"), "space")
    else:
        raise ValueError("Unknown display method")
    return copy.deepcopy(output)


def _v2_entry(linear, display):
    linear = _channels(linear, 4)
    display = _channels(display, 4)
    if linear[3] != display[3]:
        raise ValueError("Color conversion must preserve alpha")
    return {"linear_rgba": list(linear), "display_rgba": list(display),
            "hex": rgb_to_hex(display[:3]),
            "nuke_tile_color": rgb_to_tile_color(display[:3])}


def build_palette_v2(swatches, linear_space, display_output, transform=None,
                     **metadata):
    """Always store canonical linear and derived display floats for all colors.

    For direct sRGB no OCIO is required. Other methods require a host or
    explicitly configured OCIO transform; never substitute an approximation.
    """
    output = _display_descriptor(linear_space, display_output)
    if output["method"] == "direct_srgb":
        transform = direct_srgb
    if not callable(transform):
        raise ValueError("A display transform is required")
    palette = build_palette(swatches, **metadata)
    palette.pop("color_space")
    palette.pop("packing")
    palette.update(schema_version=2, linear_space=linear_space, display_output=output)
    palette["colors"] = {}
    for name in COLOR_NAMES:
        rgba = _channels(swatches[name], 4)
        display = _channels(transform(rgba[:3]), 3) + (rgba[3],)
        palette["colors"][name] = _v2_entry(rgba, display)
    return _validate_palette(palette)


def default_palette():
    # A fresh object prevents callers mutating cached or built-in values.
    palette = build_palette({name: rgb + (1.0,)
                             for name, rgb in zip(COLOR_NAMES, DEFAULT_RGB)})
    palette.pop("exported_at")
    return palette


def resolve_palette_path(path=None, for_write=False):
    """Explicit path > environment > user file > optional repository default."""
    configured = path or os.environ.get("NUKE_COLOR_PALETTE_JSON")
    if configured:
        return Path(os.path.expandvars(os.path.expanduser(str(configured)))).resolve()
    user = Path.home() / ".nuke" / "color_palette.json"
    repo = Path(__file__).resolve().parents[3] / "config" / "color_palette.json"
    return user if for_write or user.exists() or not repo.exists() else repo


def _validate_palette(data):
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] not in (1, 2):
        raise ValueError("Unsupported palette schema; expected schema_version: 1 or 2")
    version = data["schema_version"]
    if version == 1:
        if data.get("color_space") != "linear_rgb":
            raise ValueError("Expected raw linear_rgb palette colors")
        packing = data.get("packing", "raw")
        if packing not in ("raw", "srgb_transfer"):
            raise ValueError("Unknown palette packing mode")
    else:
        _display_descriptor(data.get("linear_space"), data.get("display_output"))
    colors = data.get("colors")
    if not isinstance(colors, dict) or set(colors) != set(COLOR_NAMES):
        raise ValueError("Palette must contain exactly color01 through color20")
    cleaned = copy.deepcopy(data)
    for name in COLOR_NAMES:
        item = colors[name]
        if not isinstance(item, dict):
            raise ValueError("Invalid entry for " + name)
        if version == 2:
            linear = _channels(item.get("linear_rgba"), 4)
            display = _channels(item.get("display_rgba"), 4)
            if data["display_output"]["method"] == "direct_srgb":
                expected = direct_srgb(linear[:3])
                if any(not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-10)
                       for a, b in zip(display[:3], expected)):
                    raise ValueError("Direct display values disagree with linear values: " + name)
            cleaned["colors"][name] = _v2_entry(linear, display)
            continue
        rgb = _channels(item.get("rgb"), 3)
        rgba = _channels(item.get("rgba", list(rgb) + [1.0]), 4)
        if rgba[:3] != rgb:
            raise ValueError("RGB and RGBA disagree for " + name)
        # Recompute derived fields rather than trusting stale or mismatched packed values.
        cleaned["colors"][name] = _color_entry(rgba, packing == "srgb_transfer")
    groups = data.get("groups", {})
    if not isinstance(groups, dict):
        raise ValueError("groups must be a mapping")
    for i in range(4):
        key = "group{:02d}".format(i + 1)
        if key in groups:
            group = groups[key]
            if not isinstance(group, dict) or type(group.get("locked")) is not bool:
                raise ValueError("Invalid group " + key)
            if group.get("colors") != list(COLOR_NAMES[i * 5:(i + 1) * 5]):
                raise ValueError("Invalid group color membership for " + key)
    if "scheme" in data and not isinstance(data["scheme"], str):
        raise ValueError("Invalid scheme")
    if "saturation_multiplier" in data:
        _channels([data["saturation_multiplier"]], 1)
    return cleaned


def _reject_non_json_constant(value):
    raise ValueError("Invalid JSON numeric constant: " + value)


def _read_data(path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle, parse_constant=_reject_non_json_constant)


def read_palette(path=None):
    """Strict read for the gizmo's explicit Load button (never silently restores defaults)."""
    target = resolve_palette_path(path)
    return _validate_palette(_read_data(target))


def load_palette(path=None, force_reload=False):
    """Read config for consumers, cached per resolved path + file signature."""
    target = resolve_palette_path(path)
    try:
        stat = target.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        signature = None
    cached = _CACHE.get(target)
    if not force_reload and cached is not None and cached[0] == signature:
        return copy.deepcopy(cached[1])
    try:
        if signature is None:
            raise FileNotFoundError(str(target))
        palette = read_palette(target)
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        if signature is not None or target.exists():
            warnings.warn("Unable to read palette {}; using built-in defaults: {}".format(target, exc))
        palette = default_palette()
    _CACHE[target] = (signature, palette)
    return copy.deepcopy(palette)


def write_palette(palette, path=None):
    """Atomically export a JSON file using the Python standard library."""
    target = resolve_palette_path(path, for_write=True)
    palette = _validate_palette(palette)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=".palette-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(palette, handle, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(str(temporary), str(target))
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    _CACHE.pop(target, None)
    return target


def get_palette_color(name, fmt="tile_color", default=None, path=None, output=None):
    """Read linear or display output, defaulting by requested format.

    v1 raw floats remain available for compatibility; explicitly requested
    display RGB(A) reproduces the legacy packing policy, not a claimed OCIO view.
    """
    if fmt not in ("tile_color", "hex", "rgb", "rgba"):
        raise ValueError("Unknown color format: " + str(fmt))
    if output is None:
        output = "display" if fmt in ("tile_color", "hex") else "linear"
    if output not in ("linear", "display"):
        raise ValueError("Unknown palette output: " + str(output))
    if output == "linear" and fmt in ("tile_color", "hex"):
        raise ValueError("Packed colors require display output")
    match = re.fullmatch(r"color(\d{1,2})", str(name).lower())
    key = "color{:02d}".format(int(match.group(1))) if match else str(name)
    palette = load_palette(path)
    entry = palette["colors"].get(key)
    if entry is None:
        return default
    if fmt in ("tile_color", "hex"):
        return entry["nuke_tile_color" if fmt == "tile_color" else "hex"]
    if palette["schema_version"] == 2:
        rgba = entry[output + "_rgba"]
    else:
        rgba = entry["rgba"]
        if output == "display":
            rgb = tuple(max(0.0, min(1.0, c)) for c in rgba[:3])
            if palette.get("packing") == "srgb_transfer":
                rgb = direct_srgb(rgb)
            rgba = tuple(rgb) + (rgba[3],)
    return tuple(rgba[:3] if fmt == "rgb" else rgba)


def apply_palette_color(node, color_name, knob="tile_color", path=None):
    """Set a packed display color knob if present."""
    color = get_palette_color(color_name, path=path, output="display")
    target = node.knob(knob)
    if target is None or color is None:
        return False
    target.setValue(color)
    return True
