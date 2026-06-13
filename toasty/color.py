"""Color-temperature math and gamma-ramp construction.

The gamma ramp is what the compositor uploads to the GPU LUT: three arrays of
``uint16`` (one per channel, each ``size`` long) in native byte order. We build
a linear ramp scaled by a per-channel white point (derived from the colour
temperature) and an overall brightness multiplier.
"""

from __future__ import annotations

import math
from array import array

# Sensible range for a f.lux-style app. 6500 K is roughly neutral daylight;
# lower values are progressively warmer (more orange/red).
MIN_TEMP = 1000
MAX_TEMP = 6500
NEUTRAL_TEMP = 6500

MIN_BRIGHTNESS = 0.2
MAX_BRIGHTNESS = 1.0


def temperature_to_rgb(temp_k: float) -> tuple[float, float, float]:
    """Approximate the RGB white point of a black body at ``temp_k`` kelvin.

    Returns each channel in the 0.0–1.0 range. Uses Tanner Helland's widely
    used approximation, which is cheap and visually faithful across 1000–6500 K.
    """
    temp = max(MIN_TEMP, min(MAX_TEMP, temp_k)) / 100.0

    # Red
    if temp <= 66:
        red = 255.0
    else:
        red = 329.698727446 * ((temp - 60) ** -0.1332047592)

    # Green
    if temp <= 66:
        green = 99.4708025861 * math.log(temp) - 161.1195681661
    else:
        green = 288.1221695283 * ((temp - 60) ** -0.0755148492)

    # Blue
    if temp >= 66:
        blue = 255.0
    elif temp <= 19:
        blue = 0.0
    else:
        blue = 138.5177312231 * math.log(temp - 10) - 305.0447927307

    return (
        _clamp8(red) / 255.0,
        _clamp8(green) / 255.0,
        _clamp8(blue) / 255.0,
    )


def build_ramp(
    size: int,
    whites: tuple[float, float, float],
    brightness: float = 1.0,
    gamma: float = 1.0,
) -> bytes:
    """Build a raw gamma table: R ramp, then G ramp, then B ramp (uint16)."""
    ramp = array("H", bytes(2 * 3 * size))  # native-endian uint16, zero-filled
    denom = (size - 1) if size > 1 else 1
    apply_gamma = gamma != 1.0
    inv_gamma = 1.0 / gamma if gamma else 1.0

    for channel in range(3):
        white = max(0.0, min(1.0, whites[channel])) * brightness
        base = channel * size
        for i in range(size):
            v = i / denom
            if apply_gamma:
                v = v ** inv_gamma
            val = int(v * white * 65535.0 + 0.5)
            if val > 65535:
                val = 65535
            elif val < 0:
                val = 0
            ramp[base + i] = val

    return ramp.tobytes()


def ramp_for(
    size: int,
    temp_k: float,
    brightness: float = 1.0,
    gamma: float = 1.0,
) -> bytes:
    """Gamma table for a given colour temperature and brightness."""
    return build_ramp(size, temperature_to_rgb(temp_k), brightness, gamma)


def identity_ramp(size: int) -> bytes:
    """A neutral linear ramp — restores the screen to its untinted default."""
    return build_ramp(size, (1.0, 1.0, 1.0), 1.0, 1.0)


def _clamp8(v: float) -> float:
    return max(0.0, min(255.0, v))
