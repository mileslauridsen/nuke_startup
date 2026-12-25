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


def default_palette():
    # A fresh object prevents callers mutating cached or built-in values.
    palette = build_palette({name: rgb + (1.0,)
                             for name, rgb in zip(COLOR_NAMES, DEFAULT_RGB)})
    palette.pop("exported_at")
    return palette


def resolve_palette_path(path=None, for_write=False):
    """Explicit path > environment > user file > optional repository default."""
    configured = path or os.environ.get("NUKE_COLOR_PALETTE_YAML")
    if configured:
        return Path(os.path.expandvars(os.path.expanduser(str(configured)))).resolve()
    user = Path.home() / ".nuke" / "color_palette.yaml"
    repo = Path(__file__).resolve().parents[3] / "config" / "color_palette.yaml"
    return user if for_write or user.exists() or not repo.exists() else repo


def _validate_palette(data):
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Unsupported palette schema; expected schema_version: 1")
    if data.get("color_space") != "linear_rgb":
        raise ValueError("Expected raw linear_rgb palette colors")
    packing = data.get("packing", "raw")
    if packing not in ("raw", "srgb_transfer"):
        raise ValueError("Unknown palette packing mode")
    colors = data.get("colors")
    if not isinstance(colors, dict) or set(colors) != set(COLOR_NAMES):
        raise ValueError("Palette must contain exactly color01 through color20")
    cleaned = copy.deepcopy(data)
    for name in COLOR_NAMES:
        item = colors[name]
        if not isinstance(item, dict):
            raise ValueError("Invalid entry for " + name)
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


def _read_data(path):
    with path.open("r", encoding="utf-8") as handle:
        contents = handle.read()
    try:
        return json.loads(contents)
    except ValueError:
        # Exported files are JSON-compatible YAML 1.2. Optional PyYAML
        # allows users to read hand-authored, block-style YAML as well.
        try:
            import yaml
        except ImportError as exc:
            raise ValueError("Block-style YAML requires PyYAML; JSON-compatible YAML is supported without it") from exc
        try:
            return yaml.safe_load(contents)
        except yaml.YAMLError as exc:
            raise ValueError("Invalid YAML: {}".format(exc)) from exc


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
    """Atomically export a JSON-compatible YAML 1.2 file (no dependency)."""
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


def get_palette_color(name, fmt="tile_color", default=None, path=None):
    """Return a named color as packed Nuke int, hex string, RGB or RGBA tuple."""
    if fmt not in ("tile_color", "hex", "rgb", "rgba"):
        raise ValueError("Unknown color format: " + str(fmt))
    match = re.fullmatch(r"color(\d{1,2})", str(name).lower())
    key = "color{:02d}".format(int(match.group(1))) if match else str(name)
    entry = load_palette(path)["colors"].get(key)
    if entry is None:
        return default
    if fmt == "tile_color":
        return entry["nuke_tile_color"]
    return tuple(entry[fmt]) if fmt in ("rgb", "rgba") else entry[fmt]


def apply_palette_color(node, color_name, knob="tile_color", path=None):
    """Set a packed color knob if present; return whether it was applied."""
    color = get_palette_color(color_name, path=path)
    target = node.knob(knob)
    if target is None or color is None:
        return False
    target.setValue(color)
    return True
