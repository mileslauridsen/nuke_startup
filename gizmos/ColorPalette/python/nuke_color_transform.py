"""Resolve the Nuke project color management, not the process-global OCIO config."""
import hashlib
import os
import sys
from pathlib import Path

from color_transform import LINEAR_SRGB, direct_srgb, make_ocio_transform, srgb_expression


def _value(node, name):
    knob = node.knob(name)
    if knob is None:
        raise ValueError("Nuke does not expose " + name)
    return str(knob.value()).strip()


def _file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _config_path(nuke, root):
    selected = _value(root, "OCIO_config")
    # Foundry gives the OCIO environment override priority.
    override = os.environ.get("OCIO")
    if override:
        path = Path(os.path.expandvars(os.path.expanduser(override)))
        if not path.is_file():
            raise ValueError("OCIO override is not a readable config file")
        return path.resolve()
    if selected.lower() == "custom":
        knob = root.knob("customOCIOConfigPath")
        path = Path(os.path.expanduser(os.path.expandvars(knob.evaluate())))
        if not path.is_absolute():
            project = Path(nuke.root().name()).parent
            path = project / path
        if not path.is_file():
            raise ValueError("Custom project OCIO config cannot be resolved")
        return path.resolve()
    # Bundled configs are under the installation's OCIOConfigs/configs.
    # Resolve exactly the selected entry; never guess an unrelated config.
    roots = [Path(sys.executable).resolve().parent / "plugins"]
    roots.extend(Path(p) for p in nuke.pluginPath())
    candidates = set()
    for base in roots:
        for directory in (base, base / "OCIOConfigs", base / "OCIOConfigs" / "configs",
                          base / "configs"):
            for target in (directory / selected / "config.ocio", directory / (selected + ".ocio")):
                if target.is_file():
                    candidates.add(target.resolve())
    if len(candidates) != 1:
        raise ValueError("Cannot uniquely resolve the selected OCIO config. "
                         "Choose an explicit custom config in Project Settings.")
    return candidates.pop()


def _canonical_space(config, name):
    space = config.getColorSpace(name)
    # Some Nuke versions present a role followed by its concrete space.
    if space is None and name.endswith(")") and " (" in name:
        role, concrete = name.rsplit(" (", 1)
        space = config.getColorSpace(role)
        if space is None or space.getName() != concrete[:-1]:
            space = None
    if space is None or space.isData():
        raise ValueError("Unknown or data color space: " + name)
    return space


def _sdr_encoding(space, confirm):
    """Resolve SDR semantics, not just whether OCIO can convert a target."""
    encoding = (getattr(space, "getEncoding", lambda: "")() or "").strip().lower()
    if encoding == "sdr-video":
        return encoding
    if encoding:
        raise ValueError("UI colors require an SDR display encoding, not " + encoding)
    if not confirm("OCIO color space '{}' has no encoding tag. Confirm that it "
                   "is display-referred SDR RGB (not log, linear or HDR)?"
                   .format(space.getName())):
        raise ValueError("Untagged display encoding not confirmed")
    return "confirmed-sdr"


def _view_space(config, display, view):
    # OCIO <=2.5 returns the shared view token instead of the resolved name.
    resolver = getattr(config, "getResolvedDisplayViewColorSpaceName", None)
    name = (resolver(display, view) if resolver else
            config.getDisplayViewColorSpaceName(display, view))
    if name == "<USE_DISPLAY_NAME>":
        name = display
    return _canonical_space(config, name)


class ProjectColor:
    """One immutable snapshot of the project-selected OCIO config/context."""

    def __init__(self, nuke):
        self.nuke = nuke
        root = nuke.root()
        self.config = None
        self.context = None
        self.config_id = None
        self.context_id = None
        if _value(root, "colorManagement").lower() != "ocio":
            # Native Nuke linear RGB uses sRGB primaries.
            if _value(root, "workingSpaceLUT").lower() != "linear":
                raise ValueError("Expected native linear project working space")
            self.working = LINEAR_SRGB
            return
        try:
            import PyOpenColorIO as ocio
        except ImportError as exc:
            raise ValueError("Nuke's OCIO Python bindings are unavailable") from exc
        self.ocio = ocio
        path = _config_path(nuke, root)
        self.config = ocio.Config.CreateFromFile(str(path))
        self.config.validate()
        self.context = self.config.getCurrentContext()
        # Hash config contents plus OCIO cache ID to identify referenced
        # transforms without publishing private paths or environment values.
        identifier = _file_digest(path) + "|" + self.config.getCacheID(self.context)
        self.config_id = hashlib.sha256(identifier.encode()).hexdigest()
        self.context_id = hashlib.sha256(self.context.getCacheID().encode()).hexdigest()
        space = _canonical_space(self.config, _value(root, "workingSpaceLUT"))
        encoding = getattr(space, "getEncoding", lambda: "")()
        if encoding and encoding.lower() not in ("scene-linear", "linear"):
            raise ValueError("Project working space is not declared scene-linear")
        self.working = space.getName()

    def describe(self, method, target="", display="", view=""):
        if method == "Direct sRGB":
            if self.working != LINEAR_SRGB:
                raise ValueError("Direct sRGB is only available in native linear Rec.709; "
                                 "use an OCIO encoded target for other spaces")
            return {"method": "direct_srgb", "space": "sRGB"}, direct_srgb
        if self.config is None:
            raise ValueError("Select OCIO color management for an OCIO output")
        d = {"config_id": self.config_id, "context_id": self.context_id}
        if method == "OCIO Display/View":
            display = display or self.config.getDefaultDisplay()
            view = view or self.config.getDefaultView(display)
            space = _view_space(self.config, display, view)
            if space.getName() == self.working:
                raise ValueError("View resolves to the working space, not an SDR display color")
            d.update(method="ocio_view", display=display, view=view,
                     encoding=_sdr_encoding(space, self.nuke.ask))
            transform = make_ocio_transform(self.config, self.working, display=display,
                                            view=view, context=self.context, ocio=self.ocio)
        elif method == "OCIO Color Space":
            if not target:
                raise ValueError("Choose an encoded SDR OCIO color space")
            space = _canonical_space(self.config, target)
            if space.getName() == self.working:
                raise ValueError("Choose an encoded SDR display color space, not the working space")
            d.update(method="ocio_space", space=space.getName(),
                     encoding=_sdr_encoding(space, self.nuke.ask))
            transform = make_ocio_transform(self.config, self.working, target=d["space"],
                                            context=self.context, ocio=self.ocio)
        else:
            raise ValueError("Unknown display method")
        return d, transform

    def linear_conversion(self, source):
        if source == self.working:
            return lambda rgb: tuple(rgb)
        if self.config is None:
            raise ValueError("Import requires the same linear space or an OCIO project")
        space = _canonical_space(self.config, source)
        encoding = getattr(space, "getEncoding", lambda: "")()
        if encoding and encoding.lower() not in ("linear", "scene-linear"):
            raise ValueError("Imported color space is not scene-linear")
        return make_ocio_transform(self.config, space.getName(), target=self.working,
                                   context=self.context, ocio=self.ocio)


def _set_enum(node, names, value):
    for name in names:
        knob = node.knob(name)
        if knob is not None:
            knob.setValue(value)
            if str(knob.value()) != value:
                raise ValueError("Nuke did not accept {}: {}".format(name, value))
            return
    raise ValueError("Required Nuke knob missing: " + "/".join(names))


def create_image_transform(nuke, project, descriptor, source):
    """Create a native node on the contact sheet, matching the JSON transform."""
    method = descriptor["method"]
    result = None
    try:
        if method == "direct_srgb":
            result = nuke.nodes.Expression()
            for i, name in enumerate(("r", "g", "b", "a")):
                result["channel{}".format(i)].setValue("rgba." + ("red", "green", "blue", "alpha")[i])
                result["expr{}".format(i)].setValue(srgb_expression(name) if i < 3 else "a")
        elif method == "ocio_space":
            result = nuke.nodes.OCIOColorSpace()
            _set_enum(result, ("in_colorspace",), project.working)
            _set_enum(result, ("out_colorspace",), descriptor["space"])
        elif method == "ocio_view":
            result = nuke.nodes.OCIODisplay()
            # Some releases infer input from the current project working space.
            if result.knob("in_colorspace") is not None:
                _set_enum(result, ("in_colorspace",), project.working)
            _set_enum(result, ("display", "ociodisplay"), descriptor["display"])
            _set_enum(result, ("view", "ocioview"), descriptor["view"])
        else:
            raise ValueError("Unsupported display method")
        result.setInput(0, source)
        return result
    except Exception:
        if result is not None:
            nuke.delete(result)
        raise
