# SPDX-License-Identifier: Apache-2.0
"""Rates and times in whole clocks, with the error said aloud. Never a silent substitute."""

import math
from fractions import Fraction

from .errors import V3Error


def half_period(hz, rate, tolerance, line, fraction=False):
    """Clocks per half period of `rate` (whole, 1/65536 parts), the real rate, and its relative error."""
    if rate <= 0:
        raise V3Error("E_TIME_01", "the rate must be above 0", line)
    exact = Fraction(hz) / (2 * rate)
    h, part = max(1, round(exact)), 0
    if fraction and exact > 1 and h != exact:
        h, part = divmod(round(exact * 65536), 65536)
    real = Fraction(hz) / (2 * (h + Fraction(part, 65536)))
    err = real / rate - 1
    if abs(err) > tolerance:
        raise V3Error("E_TIME_03", f"{float(rate) / 1e6:g} MHz requested, nearest legal rate {float(real) / 1e6:.4g} MHz is {float(err) * 100:+.1f} % off, "
                                   f"outside the tolerance of {float(tolerance) * 100:g} %", line)
    if h > 0xFFFF:
        raise V3Error("E_TIME_02", "too slow for a 16-bit half period", line)
    return h, part, real, err


def at_least(clk, most, what, line):
    """Minimum times are rounded up, never to the nearest."""
    n = math.ceil(clk)
    if n > most:
        raise V3Error("E_TIME_02", f"{what}: {n} clocks do not fit, the most is {most}", line)
    return n


def queue_time(depth, words_per_second):
    return depth / words_per_second


def largest_service_gap(target, words_per_second, queues=1):
    """How long the host may stay away before `queues` empty queues in a row are full, in seconds."""
    return float(target["queue_depth"] * queues / words_per_second)
