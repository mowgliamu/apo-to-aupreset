#!/usr/bin/env python3
"""
apo_to_aupreset.py — Convert EqualizerAPO text presets to macOS AUNBandEQ .aupreset files.

EqualizerAPO is the de facto standard text format for sharing parametric EQ
presets in the speaker/headphone measurement community (Spinorama, ASR, AutoEQ).

This tool converts those text files into Apple Audio Unit preset files that
load directly into AUNBandEQ (the built-in N-band parametric EQ on macOS),
which is hosted by Hosting AU, AU Lab, Logic, GarageBand, MainStage, and any
other AU host.

Usage:
    python apo_to_aupreset.py input.txt --name "My Preset" --output output.aupreset

The script also emits a sidecar JSON file with the parsed values, so you have
a verified record of what was converted.

The binary data blob format was reverse-engineered from a known-good preset
saved by AUNBandEQ via Hosting AU. See build_aunbandeq_data_blob() for the
format specification.
"""

from __future__ import annotations

import argparse
import json
import math
import plistlib
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


# ----------------------------------------------------------------------------
# AUNBandEQ constants — from <AudioToolbox/AUComponent.h>
# ----------------------------------------------------------------------------

FILTER_PARAMETRIC = 0          # Peaking / bell — APO "PK" or "PEQ"
FILTER_LP_BUTTERWORTH = 1      # 2nd order Butterworth low-pass — APO "LP"
FILTER_HP_BUTTERWORTH = 2      # 2nd order Butterworth high-pass — APO "HP"
FILTER_LP_RESONANT = 3         # Resonant low-pass — APO "LPQ"
FILTER_HP_RESONANT = 4         # Resonant high-pass — APO "HPQ"
FILTER_BANDPASS = 5
FILTER_BANDSTOP = 6
FILTER_LOWSHELF = 7            # APO "LS" or "LSC"
FILTER_HIGHSHELF = 8           # APO "HS" or "HSC"
FILTER_LOWSHELF_RESONANT = 9
FILTER_HIGHSHELF_RESONANT = 10

APO_TO_AUNBAND_FILTER = {
    "PK": FILTER_PARAMETRIC,    "PEQ": FILTER_PARAMETRIC,
    "LP": FILTER_LP_BUTTERWORTH, "HP": FILTER_HP_BUTTERWORTH,
    "LPQ": FILTER_LP_RESONANT,   "HPQ": FILTER_HP_RESONANT,
    "BP": FILTER_BANDPASS,       "BS": FILTER_BANDSTOP,
    "LS": FILTER_LOWSHELF,       "LSC": FILTER_LOWSHELF,
    "HS": FILTER_HIGHSHELF,      "HSC": FILTER_HIGHSHELF,
}

# AU component identifiers (FourCC codes packed as big-endian uint32)
AU_TYPE_FOURCC = "aufx"
AU_SUBTYPE_FOURCC = "nbeq"
AU_MFR_FOURCC = "appl"

# AUNBandEQ internally always allocates 16 bands. The numberOfBands key
# tells the plugin how many to actually use/display; the rest are inactive
# but still have stored parameter values.
MAX_BANDS = 16

# ParametricType key value — observed constant in saved presets.
PARAMETRIC_TYPE_CONSTANT = 11

# Default frequencies for the 16 internal band slots in AUNBandEQ. These
# are filled into "inactive" slots (slots >= numberOfBands) which the plugin
# ignores at runtime but which must be present in the data blob.
#
# Slots 9-15 are confirmed exact defaults observed in a saved 9-band preset.
# Slots 0-8 are extrapolated using the same log-spacing (ratio ~1.4450
# between adjacent slots, which is a clean 1/6-decade step). These values
# only matter when numberOfBands < the slot index, since AUNBandEQ only
# processes slots 0..(numberOfBands-1).
DEFAULT_BAND_FREQUENCIES = [
       40.00,     57.80,     83.50,    120.70,    174.40,    252.00,    364.11,    526.14,
      760.27,  1098.5605,  1587.4010, 2293.7671, 3314.4541, 4789.3291, 6920.4976, 10000.0000,
]


# ----------------------------------------------------------------------------
# Data classes
# ----------------------------------------------------------------------------

@dataclass
class Band:
    filter_type: int
    filter_type_name: str
    frequency: float
    gain: float
    q: float
    bandwidth: float
    bypassed: bool = False


@dataclass
class Preset:
    name: str
    preamp_db: float
    bands: list[Band]
    source: str = ""


# ----------------------------------------------------------------------------
# APO format parser (unchanged from v0.1)
# ----------------------------------------------------------------------------

PREAMP_PATTERN = re.compile(r"^\s*Preamp:\s*([-+]?\d+(?:\.\d+)?)\s*dB", re.I)

FILTER_PATTERN = re.compile(
    r"""^\s*Filter\s+\d+:\s+
        (?P<state>ON|OFF)\s+
        (?P<ftype>\w+)\s+
        Fc\s+(?P<fc>\d+(?:\.\d+)?)\s*Hz
        (?:\s+Gain\s+(?P<gain>[-+]?\d+(?:\.\d+)?)\s*dB)?
        (?:\s+Q\s+(?P<q>\d+(?:\.\d+)?))?
    """,
    re.I | re.VERBOSE,
)


def q_to_bandwidth_octaves(q: float) -> float:
    """Convert filter Q to bandwidth in octaves (Bristow-Johnson formula)."""
    if q <= 0:
        raise ValueError(f"Q must be positive, got {q}")
    return (2.0 / math.log(2.0)) * math.asinh(1.0 / (2.0 * q))


def parse_apo(text: str, name: str = "APO Preset") -> Preset:
    """Parse EqualizerAPO-format text into a Preset."""
    preamp = 0.0
    bands: list[Band] = []

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].split(";", 1)[0].rstrip()
        if not line.strip():
            continue

        m = PREAMP_PATTERN.match(line)
        if m:
            preamp = float(m.group(1))
            continue

        m = FILTER_PATTERN.match(line)
        if m:
            ftype = m.group("ftype").upper()
            if ftype not in APO_TO_AUNBAND_FILTER:
                print(f"Warning: unknown filter type '{ftype}', skipping", file=sys.stderr)
                continue

            fc = float(m.group("fc"))
            gain = float(m.group("gain")) if m.group("gain") else 0.0
            q = float(m.group("q")) if m.group("q") else 0.707

            bands.append(Band(
                filter_type=APO_TO_AUNBAND_FILTER[ftype],
                filter_type_name=ftype,
                frequency=fc, gain=gain, q=q,
                bandwidth=q_to_bandwidth_octaves(q),
                bypassed=(m.group("state").upper() == "OFF"),
            ))

    if len(bands) > MAX_BANDS:
        print(f"Warning: APO has {len(bands)} filters but AUNBandEQ supports max "
              f"{MAX_BANDS}. Extra filters will be dropped.", file=sys.stderr)
        bands = bands[:MAX_BANDS]

    return Preset(name=name, preamp_db=preamp, bands=bands)


# ----------------------------------------------------------------------------
# AUNBandEQ binary data blob — reverse-engineered format
# ----------------------------------------------------------------------------
#
# The data blob stored under the 'data' key in the .aupreset plist has this
# layout (all integers big-endian):
#
#   bytes 0..7    : 8 zero bytes (reserved / flags / padding, value always 0)
#   bytes 8..11   : uint32 parameter count (always 81 for AUNBandEQ:
#                   1 GlobalGain + 16 bands × 5 params)
#   bytes 12..    : 81 parameter entries, each 8 bytes:
#                       uint32 parameter_id
#                       float32 parameter_value
#
# Parameter IDs use these base values, with the band index N added:
#       0          GlobalGain (single entry, no band index)
#       1000 + N   BypassBand N
#       2000 + N   FilterType N
#       3000 + N   Frequency N
#       4000 + N   Gain N
#       5000 + N   Bandwidth N
#
# Parameters are GROUPED BY TYPE in the blob, not interleaved by band:
#   GlobalGain, then all 16 Bypass values, then all 16 FilterType values,
#   then all 16 Frequency values, etc.
#
# All 16 internal bands always have parameter entries, even if numberOfBands
# < 16. Unused bands get default values.
#
# Note: BypassBand uses 1.0 across all bands in the reference preset, despite
# all bands being active in the plugin UI. The actual gating is done by the
# numberOfBands top-level key, not by the bypass parameter. We match this
# convention.
# ----------------------------------------------------------------------------


def fourcc_to_int(s: str) -> int:
    if len(s) != 4:
        raise ValueError(f"FourCC must be 4 chars, got {s!r}")
    return struct.unpack(">I", s.encode("ascii"))[0]


def build_aunbandeq_data_blob(preset: Preset) -> bytes:
    """Build the binary 'data' blob for an AUNBandEQ .aupreset.

    See the format documentation above. The blob always contains parameter
    entries for all 16 internal bands, with active bands filled from the
    preset and unused bands set to safe defaults.
    """
    num_active = len(preset.bands)

    # Header: 8 zero bytes + uint32 parameter count
    total_params = 1 + MAX_BANDS * 5  # 81
    blob = bytes(8) + struct.pack(">I", total_params)

    # GlobalGain (parameter ID 0, single entry)
    blob += struct.pack(">If", 0, preset.preamp_db)

    # Bypass values (parameter ID 1000+N). Match reference: always 1.0.
    for i in range(MAX_BANDS):
        blob += struct.pack(">If", 1000 + i, 1.0)

    # FilterType values (parameter ID 2000+N)
    for i in range(MAX_BANDS):
        ft = float(preset.bands[i].filter_type) if i < num_active else 0.0
        blob += struct.pack(">If", 2000 + i, ft)

    # Frequency values (parameter ID 3000+N)
    for i in range(MAX_BANDS):
        if i < num_active:
            freq = preset.bands[i].frequency
        else:
            freq = DEFAULT_BAND_FREQUENCIES[i]
        blob += struct.pack(">If", 3000 + i, freq)

    # Gain values (parameter ID 4000+N)
    for i in range(MAX_BANDS):
        gain = preset.bands[i].gain if i < num_active else 0.0
        blob += struct.pack(">If", 4000 + i, gain)

    # Bandwidth values (parameter ID 5000+N)
    for i in range(MAX_BANDS):
        bw = preset.bands[i].bandwidth if i < num_active else 0.5
        blob += struct.pack(">If", 5000 + i, bw)

    return blob


def write_aupreset(preset: Preset, output_path: Path) -> None:
    """Write a complete AUNBandEQ .aupreset file."""
    plist_dict = {
        # ParametricType is a constant observed in saved presets. Required —
        # AUNBandEQ rejects the preset without it.
        "ParametricType": PARAMETRIC_TYPE_CONSTANT,
        # The binary parameter blob (see build_aunbandeq_data_blob).
        "data": build_aunbandeq_data_blob(preset),
        # Component identifiers.
        "manufacturer": fourcc_to_int(AU_MFR_FOURCC),
        # User-visible preset name.
        "name": preset.name,
        # Required — tells AUNBandEQ how many of the 16 internal bands to use.
        "numberOfBands": len(preset.bands),
        "subtype": fourcc_to_int(AU_SUBTYPE_FOURCC),
        "type": fourcc_to_int(AU_TYPE_FOURCC),
        "version": 0,
    }

    with open(output_path, "wb") as f:
        plistlib.dump(plist_dict, f, fmt=plistlib.FMT_XML, sort_keys=True)


def write_json_sidecar(preset: Preset, output_path: Path) -> None:
    """Write a JSON sidecar with the parsed values for manual-entry fallback."""
    out = {
        "name": preset.name,
        "source": preset.source,
        "global_gain_db": preset.preamp_db,
        "num_bands": len(preset.bands),
        "bands": [
            {
                "band_index": i,
                "filter_type_apo": b.filter_type_name,
                "filter_type_aunband_enum": b.filter_type,
                "frequency_hz": round(b.frequency, 4),
                "gain_db": round(b.gain, 4),
                "q": round(b.q, 4),
                "bandwidth_octaves": round(b.bandwidth, 4),
                "bypassed": b.bypassed,
            }
            for i, b in enumerate(preset.bands)
        ],
    }
    with open(output_path, "w") as f:
        json.dump(out, f, indent=2)


def print_summary(preset: Preset) -> None:
    print(f"\nPreset: {preset.name}")
    print(f"Preamp / Global Gain: {preset.preamp_db:+.2f} dB")
    print(f"Bands: {len(preset.bands)}\n")
    print(f"  {'#':>2}  {'Type':<5}  {'Freq (Hz)':>10}  "
          f"{'Gain (dB)':>10}  {'Q':>6}  {'BW (oct)':>9}  {'State':<6}")
    print(f"  {'-'*2}  {'-'*5}  {'-'*10}  {'-'*10}  {'-'*6}  {'-'*9}  {'-'*6}")
    for i, b in enumerate(preset.bands):
        state = "OFF" if b.bypassed else "ON"
        print(f"  {i+1:>2}  {b.filter_type_name:<5}  "
              f"{b.frequency:>10.2f}  {b.gain:>+10.2f}  "
              f"{b.q:>6.2f}  {b.bandwidth:>9.3f}  {state:<6}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert EqualizerAPO text presets to macOS AUNBandEQ .aupreset files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("input", type=Path, help="Input APO-format .txt file")
    parser.add_argument("-o", "--output", type=Path, help="Output .aupreset path")
    parser.add_argument("-n", "--name", default=None, help="Preset name")
    parser.add_argument("--dry-run", action="store_true", help="Parse only, don't write")
    parser.add_argument("--no-json", action="store_true", help="Skip JSON sidecar")
    args = parser.parse_args(argv)

    if not args.input.exists():
        print(f"Error: input not found: {args.input}", file=sys.stderr)
        return 1
    if not args.dry_run and args.output is None:
        print("Error: --output required (or use --dry-run)", file=sys.stderr)
        return 1

    name = args.name or args.input.stem
    preset = parse_apo(args.input.read_text(), name=name)
    preset.source = str(args.input)

    print_summary(preset)

    if args.dry_run:
        return 0

    output_path: Path = args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_aupreset(preset, output_path)
    print(f"\nWrote .aupreset: {output_path}")

    if not args.no_json:
        json_path = output_path.with_suffix(".json")
        write_json_sidecar(preset, json_path)
        print(f"Wrote JSON sidecar: {json_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
