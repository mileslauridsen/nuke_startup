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

### Color-managed outputs (schema v2)

The palette has exactly two color representations: canonical scene-linear RGBA
and derived display RGBA. Both are always stored for all 20 swatches. Linear
values (including negative and HDR values) remain untouched by output selection.
Hex and packed Nuke tile colors are generated from display RGB only, clamped
and rounded at the 8-bit boundary. Direct sRGB uses a linear toe extension
for negative RGB (12.92 × channel), rather than a reflected power curve.
Alpha remains unchanged; Nuke tile colors
are deliberately opaque (0xRRGGBBFF).

1. Establish your scene-linear working space in Nuke's Project Settings.
   The first export, copy, or baked preview asks you to confirm existing swatches
   belong to that space; it does not guess existing palette primaries.
2. Choose **Display Method**:
   - **Auto** uses the selected OCIO config's default display/view in OCIO
     projects, or direct sRGB encoding in native linear Rec.709 projects.
   - **OCIO Display/View** uses the named display and view (blank = config
     defaults). Enter an SDR display/view appropriate for RGB UI colors.
   - **OCIO Color Space** uses a named encoded SDR target. The config's
     color-space processor does the gamut and transfer conversion without
     applying a separate view transform.
   - **Direct sRGB** is only for explicitly confirmed native linear Rec.709
     (sRGB primaries), never an ACEScg shortcut.
   **List Available Outputs** shows the current config's names. OCIO targets
   tagged `sdr-video` are accepted; known log, linear, HDR, EDR and other
   non-SDR encodings are rejected for UI packing. Untagged legacy targets
   require explicit confirmation that the selected target is SDR display RGB.
   Hex from a different SDR display is not automatically sRGB.
3. **Show Scene-Linear** returns to the original contact sheet; **Show Baked
   Display (View Raw)** applies the selected transform to the sheet after all
   labels and swatches. Changing display settings does not modify the source
   colors; press the baked-output button again to apply the new view.
   The output status identifies the baked transform. View baked output through
   Raw/identity, or handle its display-space encoding explicitly downstream.
4. **Copy Color Value** copies the selected named color and representation.
   **Export JSON** always exports both representations, independently of the
   current image branch. Confirm overwrites.

Nuke's bundled OCIO Python binding is used only when an OCIO conversion is
requested, with no new installation. The project-selected config is resolved
from the OCIO environment override, custom config, or an unambiguous installed
config file. If this cannot be resolved, select the exact custom config in
Project Settings. A separately loaded config is not assumed to match the
host: all 20 constants are checked against a native Nuke transform before OCIO
export or baked preview. Config/cache and context identifiers are hashed; raw
config paths and context values are not exported. The non-Nuke reader uses only
Python's standard library and does not need OCIO to read stored colors.

Example color (excerpt, not a complete file):

```json
{
  "schema_version": 2,
  "linear_space": "Linear Rec.709 (sRGB primaries)",
  "display_output": {"method": "direct_srgb", "space": "sRGB"},
  "colors": {
    "color01": {
      "linear_rgba": [0.18, 0.18, 0.18, 1.0],
      "display_rgba": [0.4613561295, 0.4613561295, 0.4613561295, 1.0],
      "hex": "#767676",
      "nuke_tile_color": 1987475199
    }
  }
}
```

OCIO display descriptors additionally record `config_id`, `context_id` and
either `display`/`view` or the target `space`, plus the encoding
`sdr-video` or `confirmed-sdr`. All twenty entries are mandatory.
Offline readers derive packed values from stored display floats; they cannot
revalidate a full OCIO transformation without its configuration.

### Export path, migration and loading

Use **Palette JSON Path** or leave blank to use
`NUKE_COLOR_PALETTE_JSON`, then `~/.nuke/color_palette.json`.
Consumers also use `config/color_palette.json` as a repository fallback.
The JSON still stores global scheme/saturation settings and four group locks.
Locked groups may have been created with other schemes.

Version 1 files remain readable with exactly their old raw RGB and UI packing,
but their primaries are unspecified. Create the updated gizmo, load the v1
file and confirm the existing floats' linear space before exporting v2.
When loading v2 the original OCIO config must match. If the working space
differs within that config, explicitly approve conversion to the current
working space; the linear palette is converted and the display rendition is
regenerated on the next export. Loading reverts to the scene-linear image output
and asks before replacing locked colors. A changed project config is never
silently treated as the previous palette's config. Return to its matching
project before re-exporting. Failed conversion or invalid export leaves the
existing JSON untouched. Invalid/missing consumer files retain the legacy
fallback to bundled defaults (invalid files emit warnings); explicit **Load
JSON** rejects invalid/missing input.

### Use palette colors in other tools

```python
import palette_config

linear = palette_config.get_palette_color("color01", fmt="rgba", output="linear")
display = palette_config.get_palette_color("color01", fmt="rgba", output="display")
hex_value = palette_config.get_palette_color("color01", fmt="hex", output="display")
tile_color = palette_config.get_palette_color("color01")
palette_config.apply_palette_color(nuke.selectedNode(), "color02")
```

Existing RGB(A) calls default to canonical linear; hex and tile-color calls
default to display. Asking for packed linear colors is an error. Existing
startup callbacks call the packed-color helper, which now explicitly uses
display values.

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
generate one unlocked group, export a temporary config using a native linear
Rec.709 project then an ACEScg OCIO project; verify all 20 linear/display values
and packed colors. Select a different view, export again and confirm no linear
change. Match the baked sheet in Raw against the scene-linear sheet with the
same normal Viewer view (neutral gain/gamma). Verify output switching,
invalid display/view errors, copied values, v1 migration, v2 load, Undo,
startup callbacks, config changes and reload. Nuke GUI and actual OCIO
version testing are required before marking this draft ready. The Text2 font is the existing macOS Arial reference
and may need a platform-appropriate substitute.
