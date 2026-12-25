"""Dependency-free transfer functions and optional host OCIO processor adapter."""
import math

LINEAR_SRGB = "Linear Rec.709 (sRGB primaries)"


def srgb_encode(value):
    """Extended sRGB transfer, preserving finite out-of-range floats."""
    if not math.isfinite(value):
        raise ValueError("Non-finite RGB channel")
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1.0 / 2.4) - 0.055


def direct_srgb(rgb):
    return tuple(srgb_encode(c) for c in rgb)


def srgb_expression(channel):
    # Nuke Expression uses the same piecewise curve; do not clamp float pixels.
    return "{c} <= 0.0031308 ? 12.92*{c} : 1.055*pow(max({c},0),1.0/2.4)-0.055".format(c=channel)


def make_ocio_transform(config, source, *, target=None, display=None, view=None, context=None, ocio=None):
    """Build a cached-at-call-site CPU processor from an explicitly supplied config.

    Never obtain a process-global config here: a host must resolve its own
    active project configuration first. No OCIO import at module import time.
    """
    if ocio is None:
        try:
            import PyOpenColorIO as ocio
        except ImportError as exc:
            raise ValueError("OpenColorIO bindings unavailable") from exc
    if config.getColorSpace(source) is None:
        raise ValueError("Unknown linear color space: " + source)
    if target is not None:
        if display is not None or view is not None or config.getColorSpace(target) is None:
            raise ValueError("Invalid OCIO target")
        transform = ocio.ColorSpaceTransform(src=source, dst=target)
    else:
        if display not in list(config.getDisplays()) or view not in list(config.getViews(display)):
            raise ValueError("Unknown OCIO display/view")
        transform = ocio.DisplayViewTransform(src=source, display=display, view=view)
    proc = (config.getProcessor(context, transform, ocio.TRANSFORM_DIR_FORWARD) if context is not None else
            config.getProcessor(transform)).getDefaultCPUProcessor()
    def apply(rgb):
        values = list(rgb)
        result = proc.applyRGB(values)
        return tuple(values if result is None else result)
    return apply
