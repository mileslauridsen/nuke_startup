# ColorPalette
## A color palette generation tool for the Foundry's Nuke
![example01](./imgs/color_palette_01.png "Example Color Palettes")

### Nuke UI
![example02](./imgs/color_palette_02.png "ColorPalette gizmo UI")

### Available Color Schemes
![example03](./imgs/color_palette_03.png "ColorPalette gizmo UI")
- Analogous
- Analogous Spectrum
- Complementary
- Split Complementary
- Triadic
- Square
- Rectangular
- Shades

### Knobs
##### Documentation
A button that opens the main github repo for this project in your default browser.
##### Color Schemes
A dropdown to select which color scheme to generate
##### Saturation Multiplier
For color schemes which generate 2 or 3 colors for the scheme, the remaining 2 are added as desaturated verions of the primaries using this value.
##### Update
Button to trigger updates to any unlocked color groups
##### Select and Lock
There are 5 colors available in each group. Once you've found a scheme you like for a group, toggle the Group lock so that further usage of the Update button doesn't affect it.

![example04](./imgs/color_palette_04.png "ColorPalette gizmo UI")

### Final Result
![example05](./imgs/color_palette_05.png "ColorPalette Labels")

### Export and load palettes

Use **Palette YAML Path** to choose a config file, then **Export YAML**.
When the path is blank the tool uses `NUKE_COLOR_PALETTE_YAML`, then
`~/.nuke/color_palette.yaml`. Consumers can also read a repository default
at `config/color_palette.yaml` if no user palette exists.

The version 1 file contains all 20 named colors (`color01`–`color20`),
unmodified float RGB and RGBA, derived hex and packed `0xRRGGBBFF` integer
values, the current global scheme and saturation control, and each group's
membership and lock state. A locked group can have been generated with a
different scheme; the global dropdown is not historical per-group provenance.

Exports use JSON-compatible YAML 1.2 so the same file can be loaded without
installing dependencies. Standard block-style YAML can be read if PyYAML
is installed (safe loader). Invalid or missing config files fall back to
the shipped palette for consumer calls. The **Load YAML** button instead
reports invalid/missing files and asks before replacing all 20 colors
(including locked groups). It restores lock/settings metadata where present.

**Apply sRGB to UI colors** encodes clamped RGB using the sRGB transfer
function for hex and tile color only; raw RGB(A) remains unchanged. This is
not an OCIO display/view transform or a gamut conversion, so it does not
guarantee an exact match to a color-managed ContactSheet viewer. Leave it
off for direct raw-channel packing, or convert to appropriate display
primaries before choosing UI colors. Values outside [0, 1] are clamped only
for the 8-bit representations.

### Use palette colors in other tools

```python
import palette_config

rgb = palette_config.get_palette_color("color01", fmt="rgb")
hex_value = palette_config.get_palette_color("color01", fmt="hex")
tile_color = palette_config.get_palette_color("color01")
palette_config.apply_palette_color(nuke.selectedNode(), "color02")
```

Named colors can be applied with **miles → Palette → Apply Palette Color...**.
**Reload Color Palette** invalidates the reader's cache for the active file.
The startup menu uses colors for newly created BackdropNode, StickyNote, Dot,
Read, Write, RayRender and gizmos created from its Nodes submenu. The
assignment map in `menu.py` can be changed to suit your preferences. Existing
scripts are not recolored on load; a manual action can recolor selected nodes.

### Tests

From the repository root run `python3 -m unittest discover -s tests -v`
to test the independent config module and mocked Nuke adapter. Before
deploying in a studio, also test the gizmo in a licensed Nuke 13–16+ GUI:
generate one unlocked group, export a temporary config, change a swatch,
load the config, undo once, create each configured node type, change the
config and reload. The Text2 font is the existing macOS Arial reference
and may need a platform-appropriate substitute.
