# Changelog

## v2.0 — Format fully reverse-engineered

Generated `.aupreset` files now load correctly in `AUNBandEQ`. Output is byte-identical to manually-saved presets, validated against ground-truth reference files.

### Fixed

- **Missing required top-level keys**: `ParametricType` (constant 11) and `numberOfBands` (1..16). Without these, `AUNBandEQ` silently rejected the preset and it didn't appear in the plugin's preset dropdown.
- **Incorrect data blob header**: was 8 bytes (`version`, `count`), is actually 12 bytes (8 zero bytes + `count`). The off-by-4 corruption shifted every parameter ID.
- **Incomplete parameter set**: only the active bands × 5 parameters were written. `AUNBandEQ` always allocates 16 internal band slots and expects all 81 parameter entries (`1 GlobalGain + 16 × 5`) regardless of `numberOfBands`. Inactive slots get default values; the plugin ignores them at runtime.
- **Parameter ordering**: parameters in the blob are grouped by type (all 16 Bypass values, then all 16 FilterType, etc.), not interleaved per band.

### Added

- Full format documentation in README, including binary blob layout, parameter ID scheme, and byte-level reference.
- Format reverse-engineering verified against manually-saved reference preset — generated output is now byte-identical.
- Eris 3.5 Gen 2 example updated to the July 2025 Spinorama-computed preset (preference score 5.16).

## v1.0 — Initial release

- APO format parser.
- Q-to-bandwidth conversion (Bristow-Johnson cookbook).
- Filter type mapping (APO ↔ AUNBandEQ enum).
- JSON sidecar with parsed parameter values.
- Generated `.aupreset` with best-guess binary format (did not load in `AUNBandEQ` — see v2).
