# apo-to-aupreset

Convert EqualizerAPO text presets to macOS Audio Unit `.aupreset` files for Apple's built-in `AUNBandEQ` plugin. Drop the generated file into your AU preset folder and it shows up in the plugin's preset dropdown — no manual band-by-band entry.

## Why this exists

The speaker and headphone measurement communities (Spinorama, AudioScienceReview, AutoEQ) publish parametric EQ presets in **EqualizerAPO format** — a plain-text format originating from the popular Windows tool. macOS has no native way to import these. Users either type all the values by hand into `AUNBandEQ` (tedious and error-prone) or buy a third-party plugin that accepts APO directly.

This tool automates the conversion. Generated presets are **byte-identical** to manually-saved AUNBandEQ presets — verified against ground-truth reference files.

## Installation

Requires Python 3.8+. No external dependencies — uses only the standard library.

```bash
git clone https://github.com/mowgliamu/apo-to-aupreset.git
cd apo-to-aupreset
```

## Usage

### Convert a preset

```bash
python apo_to_aupreset.py examples/eris_3_5_gen2_2025.txt \
-n "Eris ASR 2025" \
-o ~/Library/Audio/Presets/Apple/AUNBandEQ/Eris-ASR-2025.aupreset
```

Open AUNBandEQ in any AU host (Hosting AU, AU Lab, Logic, MainStage, GarageBand, etc.) and the preset appears in the dropdown.

A JSON sidecar is written alongside the `.aupreset` with the parsed parameter values — handy for verification, diffing presets, or piping into other tools.

### Just inspect a preset

```bash
python apo_to_aupreset.py examples/eris_3_5_gen2_2025.txt --dry-run
```

Prints a formatted table of all bands without writing files.

### Where AUNBandEQ presets live

User presets go in:

```
~/Library/Audio/Presets/Apple/AUNBandEQ/
```

Drop your generated `.aupreset` there. Active AU hosts pick it up immediately on the next plugin window open.

## Input format

Standard EqualizerAPO format. Example:

```
Preamp: -5.6 dB
Filter 1: ON PK  Fc  109 Hz Gain -5.14 dB Q 1.89
Filter 2: ON PK  Fc  252 Hz Gain +3.83 dB Q 1.39
Filter 3: ON HPQ Fc 48.7 Hz Gain  0.00 dB Q 1.60
```

Supported filter types (mapped to `AUNBandEQ` enum values):

| APO | Meaning | AUNBandEQ enum |
|-----|---------|----------------|
| `PK`, `PEQ` | Parametric / peaking | 0 |
| `LP` | 2nd-order Butterworth low-pass | 1 |
| `HP` | 2nd-order Butterworth high-pass | 2 |
| `LPQ` | Resonant low-pass | 3 |
| `HPQ` | Resonant high-pass | 4 |
| `BP` | Band-pass | 5 |
| `BS` | Band-stop | 6 |
| `LS`, `LSC` | Low shelf | 7 |
| `HS`, `HSC` | High shelf | 8 |

Lines starting with `#` or `;` are treated as comments. Blank lines are ignored. `AUNBandEQ` supports a maximum of 16 bands; extra filters in the input are dropped with a warning.

## Math: Q → Bandwidth

`AUNBandEQ` parameterizes filter width in **octaves**, not Q. The conversion follows Robert Bristow-Johnson's audio EQ cookbook:

```
BW(octaves) = (2 / ln 2) · asinh(1 / 2Q)
```

For high Q this approaches `1 / (Q · ln 2)`. Verified values:

| Q | BW (octaves) |
|---|--------------|
| 0.5 | 2.54 |
| 1.0 | 1.39 |
| 1.5 | 0.99 |
| 2.0 | 0.72 |
| 3.0 | 0.48 |
| 5.0 | 0.29 |
| 6.0 | 0.24 |

## The `.aupreset` format (reverse-engineered)

Apple does not officially document the `AUNBandEQ` preset format. It was reverse-engineered by inspecting presets saved manually via Hosting AU. As of v2 the generator produces byte-identical output to a manually-saved preset, validated end-to-end (loads and applies correctly in `AUNBandEQ`).

### Top-level plist keys

```xml
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
<key>ParametricType</key>   <integer>11</integer>           <!-- required constant -->
<key>data</key>             <data>...</data>                <!-- binary blob, see below -->
<key>manufacturer</key>     <integer>1634758764</integer>   <!-- 'appl' -->
<key>name</key>             <string>My Preset</string>
<key>numberOfBands</key>    <integer>9</integer>            <!-- 1..16, required -->
<key>subtype</key>          <integer>1851942257</integer>   <!-- 'nbeq' -->
<key>type</key>             <integer>1635083896</integer>   <!-- 'aufx' -->
<key>version</key>          <integer>0</integer>
</dict>
</plist>
```

`ParametricType` and `numberOfBands` are required — the plugin silently rejects presets missing either key.

### Binary `data` blob

All integers big-endian. Layout:

```
bytes  0..7    8 zero bytes  (reserved / padding)
bytes  8..11   uint32  parameter_count  (always 81 for AUNBandEQ)
bytes 12..659  parameter entries, each 8 bytes:
uint32  parameter_id
float32 parameter_value
```

`AUNBandEQ` always allocates 16 internal band slots, so the blob always contains 81 parameter entries: 1 `GlobalGain` + 16 bands × 5 params. Inactive slots (slot index ≥ `numberOfBands`) are present but ignored at runtime.

### Parameter ID scheme

| ID | Meaning | Type |
|----|---------|------|
| `0` | GlobalGain (preamp), in dB | float32 |
| `1000 + N` | Band N Bypass (1.0 in reference; ignored by plugin) | float32 |
| `2000 + N` | Band N FilterType (AUNBandEQ enum value) | float32 |
| `3000 + N` | Band N Frequency, in Hz | float32 |
| `4000 + N` | Band N Gain, in dB | float32 |
| `5000 + N` | Band N Bandwidth, in octaves | float32 |

Where `N` is the band slot index (`0..15`).

### Parameter ordering in the blob

Parameters are **grouped by type**, not interleaved per band:

```
GlobalGain
Band 0 Bypass, Band 1 Bypass, ..., Band 15 Bypass
Band 0 FilterType, Band 1 FilterType, ..., Band 15 FilterType
Band 0 Frequency, ..., Band 15 Frequency
Band 0 Gain, ..., Band 15 Gain
Band 0 Bandwidth, ..., Band 15 Bandwidth
```

Total: 1 + 16 × 5 = 81 entries × 8 bytes + 12-byte header = **660 bytes**.

## Examples

The `examples/` directory contains real published presets:

- `eris_3_5_gen2_2025.txt` — PreSonus Eris 3.5 2nd edition, computed July 2025 by Spinorama from ErinsAudioCorner Klippel NFS data. Targets flat anechoic response with a preference score uplift from 1.11 → 5.16.

    PRs welcome with other speaker presets — anything from spinorama.org or the AudioScienceReview forum.

## Roadmap

- [x] ~~Verify data blob format against a known-working reference preset~~ — done in v2, byte-identical
- [ ] Swift CLI version using the real AU framework (cleaner, native, no reverse-engineering)
- [ ] Auto-fetch presets from spinorama.org by speaker name
- [ ] Support for headphone EQ targets (AutoEQ format → `AUGraphicEQ` or `AUNBandEQ`)
- [ ] Batch convert a directory of APO files
- [ ] Validate filter parameters are in `AUNBandEQ`'s legal ranges (frequency 20–20000 Hz, Q within range per filter type, etc.)
- [ ] Reverse-engineer default frequencies for inactive band slots 0-8 (currently extrapolated; doesn't affect playback)

## Contributing

PRs welcome. Especially valuable:

- Additional speaker presets in `examples/` (commit the `.txt`, the converter generates the rest)
- Format extensions for other Apple AU plugins (`AUGraphicEQ`, `AUParametricEQ`, `AUDynamicsProcessor`)
- Edge cases in APO parsing (escape sequences, alternate filter notations)

## License

MIT — see [LICENSE](LICENSE).

## Credits

EQ presets sourced from Pierre Aubert's [Spinorama](https://www.spinorama.org/) and the [AudioScienceReview](https://www.audiosciencereview.com/) community. Speaker measurements by [Erin's Audio Corner](https://www.erinsaudiocorner.com/) (Klippel NFS).

Format reverse-engineering done by comparing programmatically-generated `.aupreset` files against ones saved manually from `AUNBandEQ` in Hosting AU, until byte-identical output was achieved.
