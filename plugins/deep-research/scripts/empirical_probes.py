#!/usr/bin/env python3
"""
Deep Research v3.5 (CI-12) — Reusable Zero-Dependency Empirical Falsifier Probes.
Pure Python 3.9+ stdlib across Linux, macOS, and Windows 11. Zero pip dependencies.

Subcommands (all emit SHA-256-hashed JSON receipts with `fetch_method='empirical_probe'`):
  1. `stat-recheck`:
       - Exact rational (`Fraction`/`Decimal`, zero binary64 float rounding!) GRIM &
         Analytic-GRIMMER consistency checks with `scrutiny` v1.0.0 mathematical parity
         (`data_type`, `items_averaged`, `digits_x`, `digits_sd`, `bessel`, `rounding`),
         full multi-sum enumeration, exact Q^2 boundary comparisons, and tri-state verdicts
         (`CONSISTENT` | `INCONSISTENT` | `INAPPLICABLE_OR_SATURATED`).
       - Seeded nonparametric bootstrap CI & exact `Decimal` denominator/percentage checks.
  2. `license-firewall`:
       - Layer 1: Pure-stdlib recursive-descent SPDX 2.3.1 / 3.0.1 AST parser (`+ > WITH > AND > OR`,
         case-uniform operators, `simple-expression` left of `WITH`, `LicenseRef-`/`AdditionRef-`)
         over a 7-tier contamination policy lattice.
       - Layer 2: Mandatory raw `LICENSE*`, `.dist-info/licenses/*`, and manifest/lockfile
         audit that fails closed (`UNHYDRATED_LOCKFILE` / `UNKNOWN_FAIL_CLOSED`).
       - Layer 3: Native binary & vendored-source scanner (`.so`/`.pyd`/`.dll`/`.exe`/`.a`)
         separating banned GPL payloads from whitelisted `GCC-exception-3.1` runtime libraries.
  3. `bench-http`:
       - Timed HTTP p50/p95/p99 latency + status + rate-limit header probe.
  4. `colab-dispatch`:
       - Optional zero-hardcode wrapper for `bitflux-colab --slot auto` (dry-run by default).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_receipt(
    probe: str,
    verdict: str,
    summary: str,
    inputs: Dict[str, Any],
    details: Dict[str, Any],
    *,
    ok: bool = True,
) -> Dict[str, Any]:
    """Build a deterministic SHA-256-hashed empirical_probe receipt."""
    canonical = json.dumps(
        {"probe": probe, "verdict": verdict, "inputs": inputs, "details": details},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "ok": bool(ok),
        "probe": probe,
        "source_tier": "primary",
        "fetch_method": "empirical_probe",
        "timestamp_utc": _utc_now(),
        "verdict": verdict,
        "summary": summary,
        "receipt_sha256": sha,
        "inputs": inputs,
        "details": details,
    }


# ===========================================================================
# 1. Exact Rational GRIM & Analytic-GRIMMER + Bootstrap CI + Denominator Check
# ===========================================================================

VALID_ROUNDING_MODES = ("half_up", "half_even", "half_down", "truncate", "ceiling", "any")
ALL_CONCRETE_ROUNDING_MODES = ("half_up", "half_even", "half_down", "truncate", "ceiling")
VALID_DATA_TYPES = ("integer_scale", "continuous", "weighted", "trimmed")


def _parse_decimal_with_digits(val_str: str, explicit_digits: Optional[int] = None) -> Tuple[Decimal, int]:
    cleaned = str(val_str).strip()
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid decimal number '{val_str}'") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite decimal number '{val_str}'")
    if explicit_digits is not None:
        digits = int(explicit_digits)
        if digits < 0:
            raise ValueError(f"explicit_digits must be >= 0, got {digits}")
    else:
        exp = dec.as_tuple().exponent
        digits = abs(int(exp)) if isinstance(exp, int) and exp < 0 else 0
    return dec, digits


def _round_fraction_exact(val: Fraction, digits: int, mode: str) -> Decimal:
    """Exact arbitrary-precision rounding over Q -> Decimal (zero binary64 float bugs!)."""
    scale = 10**digits
    scaled = val * scale
    neg = scaled < 0
    abs_scaled = -scaled if neg else scaled
    num, den = abs_scaled.numerator, abs_scaled.denominator
    q, r = divmod(num, den)
    twice_r = 2 * r

    if mode == "half_up":
        if twice_r >= den:
            q += 1
    elif mode == "half_even":
        if twice_r > den or (twice_r == den and (q % 2 == 1)):
            q += 1
    elif mode == "half_down":
        if twice_r > den:
            q += 1
    elif mode == "truncate":
        pass
    elif mode == "ceiling":
        if r > 0 and not neg:
            q += 1
    else:
        raise ValueError(f"Unsupported rounding mode: {mode}")

    signed_q = -q if neg else q
    return Decimal(signed_q).scaleb(-digits)


def _sd_variance_interval_exact(
    sd_dec: Decimal,
    digits_sd: int,
    mode: str,
) -> Tuple[Fraction, bool, Fraction, bool]:
    """
    Exact Q^2 variance interval `(var_lo, lo_inclusive, var_hi, hi_inclusive)` such that
    `round_exact(sqrt(var), digits_sd, mode) == sd_dec` for a single concrete rounding mode.
    """
    s_frac = Fraction(sd_dec)
    unit = Fraction(1, 10**digits_sd)
    half = unit / 2
    last_digit = int(abs(sd_dec.scaleb(digits_sd))) % 10

    if mode == "half_up":
        lo = max(Fraction(0), s_frac - half)
        hi = s_frac + half
        return lo * lo, True, hi * hi, False
    if mode == "half_even":
        lo = max(Fraction(0), s_frac - half)
        hi = s_frac + half
        if last_digit % 2 == 0:
            return lo * lo, True, hi * hi, True
        if lo == 0:
            return Fraction(0), True, hi * hi, False
        return lo * lo, False, hi * hi, False
    if mode == "half_down":
        lo = max(Fraction(0), s_frac - half)
        hi = s_frac + half
        if lo == 0:
            return Fraction(0), True, hi * hi, True
        return lo * lo, False, hi * hi, True
    if mode == "truncate":
        lo = s_frac
        hi = s_frac + unit
        return lo * lo, True, hi * hi, False
    if mode == "ceiling":
        if s_frac == 0:
            return Fraction(0), True, Fraction(0), True
        lo = max(Fraction(0), s_frac - unit)
        return lo * lo, False, s_frac * s_frac, True
    raise ValueError(f"Unsupported rounding mode: {mode}")


def _exact_sqrt_matches_sd(var_frac: Fraction, sd_dec: Decimal, digits_sd: int, mode: str) -> bool:
    """
    Test `round_exact(sqrt(var_frac), digits_sd, mode) == sd_dec` PURELY over Q!
    Zero floats, zero approximate sqrt precision loss even on exact decimal midpoints.
    """
    if var_frac < 0 or sd_dec < 0:
        return False
    modes_to_try = ALL_CONCRETE_ROUNDING_MODES if mode == "any" else (mode,)
    for m in modes_to_try:
        v_lo, lo_inc, v_hi, hi_inc = _sd_variance_interval_exact(sd_dec, digits_sd, m)
        ok_lo = (var_frac >= v_lo) if lo_inc else (var_frac > v_lo)
        ok_hi = (var_frac <= v_hi) if hi_inc else (var_frac < v_hi)
        if ok_lo and ok_hi:
            return True
    return False


def _floor_frac(f: Fraction) -> int:
    return f.numerator // f.denominator


def _ceil_frac(f: Fraction) -> int:
    return -((-f.numerator) // f.denominator)


def _first_int_in_bound(f: Fraction, inclusive: bool) -> int:
    if f.denominator == 1:
        return f.numerator if inclusive else (f.numerator + 1)
    return _ceil_frac(f)


def _last_int_in_bound(f: Fraction, inclusive: bool) -> int:
    if f.denominator == 1:
        return f.numerator if inclusive else (f.numerator - 1)
    return _floor_frac(f)


def grim_check(
    mean_str: str,
    n: int,
    *,
    items_averaged: int = 1,
    digits_x: Optional[int] = None,
    rounding: str = "half_up",
    data_type: str = "integer_scale",
) -> Dict[str, Any]:
    """
    Exact rational GRIM test (Brown & Heathers 2017; scrutiny v1.0.0 precondition parity).
    Returns tri-state verdict: CONSISTENT | INCONSISTENT | INAPPLICABLE_OR_SATURATED.
    """
    if rounding not in VALID_ROUNDING_MODES:
        raise ValueError(f"Invalid rounding mode '{rounding}'")
    if data_type not in VALID_DATA_TYPES:
        raise ValueError(f"Invalid data_type '{data_type}'")
    x_dec, d_x = _parse_decimal_with_digits(mean_str, digits_x)

    if data_type != "integer_scale":
        return {
            "verdict": "INAPPLICABLE_OR_SATURATED",
            "reason": f"non_integer_scale_estimator({data_type})",
            "n": n,
            "items_averaged": items_averaged,
            "digits_x": d_x,
            "valid_sums": [],
        }
    if n < 1 or items_averaged < 1:
        return {
            "verdict": "INAPPLICABLE_OR_SATURATED",
            "reason": "invalid_n_or_items",
            "n": n,
            "items_averaged": items_averaged,
            "digits_x": d_x,
            "valid_sums": [],
        }

    denom = n * items_averaged
    scale = 10**d_x
    if denom >= scale:
        return {
            "verdict": "INAPPLICABLE_OR_SATURATED",
            "reason": f"granularity_saturated(N*items={denom} >= 10^{d_x}={scale})",
            "n": n,
            "items_averaged": items_averaged,
            "digits_x": d_x,
            "valid_sums": [],
        }

    x_frac = Fraction(x_dec)
    unit = Fraction(1, scale)
    s_lo = _floor_frac((x_frac - unit) * denom) - 1
    s_hi = _ceil_frac((x_frac + unit) * denom) + 1
    modes = ALL_CONCRETE_ROUNDING_MODES if rounding == "any" else (rounding,)

    valid_sums: List[int] = []
    for s_int in range(s_lo, s_hi + 1):
        val = Fraction(s_int, denom)
        if any(_round_fraction_exact(val, d_x, m) == x_dec for m in modes):
            valid_sums.append(s_int)

    return {
        "verdict": "CONSISTENT" if valid_sums else "INCONSISTENT",
        "reason": "exact_rational_match" if valid_sums else "no_integer_sum_rounds_to_mean",
        "n": n,
        "items_averaged": items_averaged,
        "digits_x": d_x,
        "rounding": rounding,
        "valid_sums": valid_sums[:20],
        "valid_sum_count": len(valid_sums),
    }


def grimmer_check(
    mean_str: str,
    sd_str: str,
    n: int,
    *,
    items_averaged: int = 1,
    digits_x: Optional[int] = None,
    digits_sd: Optional[int] = None,
    bessel: bool = True,
    rounding: str = "half_up",
    data_type: str = "integer_scale",
) -> Dict[str, Any]:
    """
    Exact rational Analytic-GRIMMER test (Anaya 2016; Allard 2018; scrutiny v1.0.0 multi-sum parity).
    Uses O(1) exact rational Q^2 closed-form variance bounds + parity check per valid sum (zero
    float rounding bugs, zero inner loop explosion, consistent rounding mode across mean & SD).
    """
    if rounding not in VALID_ROUNDING_MODES:
        raise ValueError(f"Invalid rounding mode '{rounding}'")
    if data_type not in VALID_DATA_TYPES:
        raise ValueError(f"Invalid data_type '{data_type}'")
    x_dec, d_x = _parse_decimal_with_digits(mean_str, digits_x)
    sd_dec, d_sd = _parse_decimal_with_digits(sd_str, digits_sd)

    if data_type != "integer_scale":
        return {
            "verdict": "INAPPLICABLE_OR_SATURATED",
            "reason": f"non_integer_scale_estimator({data_type})",
            "grim_verdict": "INAPPLICABLE_OR_SATURATED",
        }
    if n < 2 or items_averaged < 1 or sd_dec < 0:
        return {
            "verdict": "INAPPLICABLE_OR_SATURATED",
            "reason": "invalid_n_items_or_negative_sd",
            "grim_verdict": "INAPPLICABLE_OR_SATURATED",
        }

    # Enumerate ALL GRIM-consistent integer sums S = sum(y_i) where observation x_i = y_i / k
    denom = n * items_averaged
    scale_x = 10**d_x
    x_frac = Fraction(x_dec)
    unit_x = Fraction(1, scale_x)
    s_lo = _floor_frac((x_frac - unit_x) * denom) - 1
    s_hi = _ceil_frac((x_frac + unit_x) * denom) + 1
    if (s_hi - s_lo) > 5000:
        return {
            "verdict": "INAPPLICABLE_OR_SATURATED",
            "reason": f"mean_interval_too_wide({s_hi - s_lo}_sums)",
            "grim_verdict": "INAPPLICABLE_OR_SATURATED",
        }

    modes = ALL_CONCRETE_ROUNDING_MODES if rounding == "any" else (rounding,)
    valid_by_mode: Dict[str, List[int]] = {m: [] for m in modes}
    any_valid_sum = False
    for s_int in range(s_lo, s_hi + 1):
        val = Fraction(s_int, denom)
        for m in modes:
            if _round_fraction_exact(val, d_x, m) == x_dec:
                valid_by_mode[m].append(s_int)
                any_valid_sum = True

    grim_saturated = denom >= scale_x
    if not any_valid_sum:
        return {
            "verdict": "INCONSISTENT",
            "reason": "failed_grim_mean_granularity",
            "grim_verdict": "INCONSISTENT",
            "n": n,
            "items_averaged": items_averaged,
            "bessel": bessel,
            "digits_x": d_x,
            "digits_sd": d_sd,
        }

    v_denom = (n - 1) if bessel else n
    k2 = items_averaged * items_averaged
    var_scale = v_denom * k2

    witness: Optional[Dict[str, Any]] = None
    tested_sums = 0
    for m in modes:
        cand_sums = valid_by_mode[m]
        if not cand_sums:
            continue
        v_lo, lo_inc, v_hi, hi_inc = _sd_variance_interval_exact(sd_dec, d_sd, m)
        for s_int in cand_sums:
            tested_sums += 1
            # Minimum integer sum of squares for N integers summing to s_int
            q, r = divmod(s_int, n)
            t_min = (n - r) * (q * q) + r * ((q + 1) * (q + 1))

            # Exact O(1) rational T bounds: var = (N*T - S^2) / (N * k^2 * v_denom)
            base_ss = Fraction(s_int * s_int, n)
            t_lo_f = v_lo * var_scale + base_ss
            t_hi_f = v_hi * var_scale + base_ss
            t_lo = max(t_min, _first_int_in_bound(t_lo_f, lo_inc))
            t_hi = _last_int_in_bound(t_hi_f, hi_inc)
            if t_lo > t_hi:
                continue

            # Parity check: T must satisfy T % 2 == s_int % 2
            t_cand = t_lo if (t_lo % 2 == s_int % 2) else (t_lo + 1)
            if t_cand <= t_hi and (n * t_cand - s_int * s_int) >= 0:
                witness = {"sum_y": s_int, "sum_y_sq": t_cand, "min_sum_y_sq": t_min, "rounding_mode": m}
                break
        if witness is not None:
            break

    return {
        "verdict": "CONSISTENT" if witness is not None else "INCONSISTENT",
        "reason": "exact_rational_sd_witness_found" if witness is not None else "no_integer_variance_satisfies_parity_and_bounds",
        "grim_verdict": "INAPPLICABLE_OR_SATURATED" if grim_saturated else "CONSISTENT",
        "n": n,
        "items_averaged": items_averaged,
        "bessel": bessel,
        "digits_x": d_x,
        "digits_sd": d_sd,
        "rounding": rounding,
        "candidate_sums_tested": tested_sums,
        "witness": witness,
    }


def bootstrap_ci(
    values: Sequence[float],
    *,
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 42,
) -> Dict[str, Any]:
    """Deterministic pure-stdlib percentile bootstrap CI for mean & median."""
    nums = [float(v) for v in values]
    n = len(nums)
    if n < 2:
        return {"ok": False, "error": "Need at least 2 observations for bootstrap CI"}
    rng = random.Random(int(seed))
    means: List[float] = []
    medians: List[float] = []
    for _ in range(max(100, min(20_000, int(n_boot)))):
        sample = [nums[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
        s_sorted = sorted(sample)
        mid = n // 2
        medians.append(s_sorted[mid] if n % 2 else (s_sorted[mid - 1] + s_sorted[mid]) / 2.0)
    means.sort()
    medians.sort()
    lo_i = max(0, int(math.floor((alpha / 2.0) * len(means))))
    hi_i = min(len(means) - 1, int(math.ceil((1.0 - alpha / 2.0) * len(means))) - 1)
    obs_mean = sum(nums) / n
    s_obs = sorted(nums)
    obs_med = s_obs[n // 2] if n % 2 else (s_obs[n // 2 - 1] + s_obs[n // 2]) / 2.0
    return {
        "ok": True,
        "n": n,
        "n_boot": len(means),
        "seed": int(seed),
        "alpha": float(alpha),
        "mean": round(obs_mean, 6),
        "mean_ci": [round(means[lo_i], 6), round(means[hi_i], 6)],
        "median": round(obs_med, 6),
        "median_ci": [round(medians[lo_i], 6), round(medians[hi_i], 6)],
    }


def denominator_check(
    numerator: int,
    denominator: int,
    reported_pct: str,
    *,
    rounding: str = "any",
) -> Dict[str, Any]:
    """Verify exact Decimal consistency between numerator/denominator and reported percentage."""
    if denominator <= 0:
        return {"verdict": "INAPPLICABLE_OR_SATURATED", "reason": "non_positive_denominator"}
    pct_dec, digits = _parse_decimal_with_digits(reported_pct.rstrip("%"))
    exact_pct = Fraction(numerator * 100, denominator)
    modes = ALL_CONCRETE_ROUNDING_MODES if rounding == "any" else (rounding,)
    matched_modes = [m for m in modes if _round_fraction_exact(exact_pct, digits, m) == pct_dec]
    exact_dec_approx = round(float(exact_pct), max(4, digits + 2))
    return {
        "verdict": "CONSISTENT" if matched_modes else "INCONSISTENT",
        "numerator": numerator,
        "denominator": denominator,
        "reported_pct": str(pct_dec),
        "exact_pct": exact_dec_approx,
        "digits": digits,
        "matched_rounding_modes": matched_modes,
    }


# ===========================================================================
# 2. 3-Layer Fail-Closed SPDX 2.3.1 / 3.0.1 Contamination Firewall
# ===========================================================================

SPDX_TIERS: Dict[str, int] = {
    "CC0_PUBLIC_DOMAIN": 0,
    "PERMISSIVE_ALLOW": 1,
    "ATTRIBUTION_DATA_ONLY": 2,
    "WEAK_COPYLEFT_BOUNDARY": 3,
    "STRONG_COPYLEFT_CONTAMINATION": 4,
    "NON_COMMERCIAL_RESTRICTED": 5,
    "UNKNOWN_FAIL_CLOSED": 5,
}

TIER_BY_RANK_NAME: Dict[int, str] = {
    0: "CC0_PUBLIC_DOMAIN",
    1: "PERMISSIVE_ALLOW",
    2: "ATTRIBUTION_DATA_ONLY",
    3: "WEAK_COPYLEFT_BOUNDARY",
    4: "STRONG_COPYLEFT_CONTAMINATION",
    5: "UNKNOWN_FAIL_CLOSED",
}

_LICENSE_TIER_MAP: Dict[str, str] = {
    # Tier 0: Public domain / CC0
    "cc0-1.0": "CC0_PUBLIC_DOMAIN",
    "0bsd": "CC0_PUBLIC_DOMAIN",
    "unlicense": "CC0_PUBLIC_DOMAIN",
    # Tier 1: Permissive
    "mit": "PERMISSIVE_ALLOW",
    "mit-0": "PERMISSIVE_ALLOW",
    "apache-2.0": "PERMISSIVE_ALLOW",
    "bsd-2-clause": "PERMISSIVE_ALLOW",
    "bsd-3-clause": "PERMISSIVE_ALLOW",
    "bsd-2-clause-patent": "PERMISSIVE_ALLOW",
    "isc": "PERMISSIVE_ALLOW",
    "zlib": "PERMISSIVE_ALLOW",
    "psf-2.0": "PERMISSIVE_ALLOW",
    "python-2.0": "PERMISSIVE_ALLOW",
    "bsl-1.0": "PERMISSIVE_ALLOW",
    "artistic-2.0": "PERMISSIVE_ALLOW",
    "unicode-3.0": "PERMISSIVE_ALLOW",
    "unicode-dfs-2016": "PERMISSIVE_ALLOW",
    "blueoak-1.0.0": "PERMISSIVE_ALLOW",
    "hpnd": "PERMISSIVE_ALLOW",
    "bzip2-1.0.6": "PERMISSIVE_ALLOW",
    "curl": "PERMISSIVE_ALLOW",
    "libpng-2.0": "PERMISSIVE_ALLOW",
    "ncsa": "PERMISSIVE_ALLOW",
    "postgresql": "PERMISSIVE_ALLOW",
    # Tier 2: Attribution data-only
    "cc-by-4.0": "ATTRIBUTION_DATA_ONLY",
    "cc-by-3.0": "ATTRIBUTION_DATA_ONLY",
    "cc-by-2.0": "ATTRIBUTION_DATA_ONLY",
    # Tier 3: Weak copyleft
    "mpl-2.0": "WEAK_COPYLEFT_BOUNDARY",
    "lgpl-2.1-only": "WEAK_COPYLEFT_BOUNDARY",
    "lgpl-2.1-or-later": "WEAK_COPYLEFT_BOUNDARY",
    "lgpl-3.0-only": "WEAK_COPYLEFT_BOUNDARY",
    "lgpl-3.0-or-later": "WEAK_COPYLEFT_BOUNDARY",
    "lgpl-2.1": "WEAK_COPYLEFT_BOUNDARY",
    "lgpl-3.0": "WEAK_COPYLEFT_BOUNDARY",
    "epl-2.0": "WEAK_COPYLEFT_BOUNDARY",
    "epl-1.0": "WEAK_COPYLEFT_BOUNDARY",
    "cddl-1.0": "WEAK_COPYLEFT_BOUNDARY",
    "cc-by-sa-4.0": "WEAK_COPYLEFT_BOUNDARY",
    "cc-by-sa-3.0": "WEAK_COPYLEFT_BOUNDARY",
    # Tier 4: Strong copyleft (viral)
    "gpl-2.0-only": "STRONG_COPYLEFT_CONTAMINATION",
    "gpl-2.0-or-later": "STRONG_COPYLEFT_CONTAMINATION",
    "gpl-3.0-only": "STRONG_COPYLEFT_CONTAMINATION",
    "gpl-3.0-or-later": "STRONG_COPYLEFT_CONTAMINATION",
    "gpl-2.0": "STRONG_COPYLEFT_CONTAMINATION",
    "gpl-3.0": "STRONG_COPYLEFT_CONTAMINATION",
    "agpl-3.0-only": "STRONG_COPYLEFT_CONTAMINATION",
    "agpl-3.0-or-later": "STRONG_COPYLEFT_CONTAMINATION",
    "agpl-3.0": "STRONG_COPYLEFT_CONTAMINATION",
    "sspl-1.0": "STRONG_COPYLEFT_CONTAMINATION",
    "eupl-1.2": "STRONG_COPYLEFT_CONTAMINATION",
    "osl-3.0": "STRONG_COPYLEFT_CONTAMINATION",
    # Tier 5: Non-commercial restricted (absolute hard block)
    "cc-by-nc-4.0": "NON_COMMERCIAL_RESTRICTED",
    "cc-by-nc-3.0": "NON_COMMERCIAL_RESTRICTED",
    "cc-by-nc-sa-4.0": "NON_COMMERCIAL_RESTRICTED",
    "cc-by-nc-nd-4.0": "NON_COMMERCIAL_RESTRICTED",
    "inc-nc": "NON_COMMERCIAL_RESTRICTED",
}

WHITELISTED_EXCEPTION_BASES: Dict[str, frozenset] = {
    "gcc-exception-3.1": frozenset({"gpl-3.0-only", "gpl-3.0-or-later", "gpl-3.0"}),
    "gcc-exception-2.0": frozenset({"gpl-2.0-only", "gpl-2.0-or-later", "gpl-2.0"}),
    "classpath-exception-2.0": frozenset({"gpl-2.0-only", "gpl-2.0-or-later", "gpl-2.0"}),
    "llvm-exception": frozenset({"apache-2.0"}),
    "autoconf-exception-3.0": frozenset({"gpl-3.0-only", "gpl-3.0-or-later", "gpl-3.0"}),
    "bison-exception-2.2": frozenset(
        {"gpl-2.0-only", "gpl-2.0-or-later", "gpl-2.0", "gpl-3.0-only", "gpl-3.0-or-later", "gpl-3.0"}
    ),
    "libtool-exception": frozenset(
        {"gpl-2.0-only", "gpl-2.0-or-later", "gpl-2.0", "gpl-3.0-only", "gpl-3.0-or-later", "gpl-3.0"}
    ),
}

_SPDX_TOKEN_RE = re.compile(r"(?:(\()|(\))|([+])|([A-Za-z0-9._:-]+))")
_VALID_ID_RE = re.compile(
    r"^(?:DocumentRef-[A-Za-z0-9.-]+:(?:LicenseRef|AdditionRef)-[A-Za-z0-9.-]+|"
    r"(?:LicenseRef|AdditionRef)-[A-Za-z0-9.-]+|"
    r"[A-Za-z0-9][A-Za-z0-9.-]*)$"
)


class SpdxSyntaxError(ValueError):
    pass


def _tokenize_spdx(expr: str) -> List[Tuple[str, str]]:
    tokens: List[Tuple[str, str]] = []
    pos = 0
    n = len(expr)
    while pos < n:
        had_ws = False
        while pos < n and expr[pos].isspace():
            had_ws = True
            pos += 1
        if pos >= n:
            break
        m = _SPDX_TOKEN_RE.match(expr, pos)
        if not m:
            raise SpdxSyntaxError(f"Illegal character at offset {pos}: {expr[pos:pos+12]!r}")
        if m.group(1):
            tokens.append(("LPAREN", "("))
        elif m.group(2):
            tokens.append(("RPAREN", ")"))
        elif m.group(3):
            if had_ws or not tokens or tokens[-1][0] != "IDENT":
                raise SpdxSyntaxError("Whitespace forbidden before '+' operator (must attach directly to license ID)")
            tokens.append(("PLUS", "+"))
        else:
            word = m.group(4)
            wl = word.lower()
            if wl in ("and", "or", "with"):
                # Normative SPDX 2.3.1 (uppercase) & 3.0.1 (all-upper or all-lower; mixed-case INVALID!)
                if word not in (wl, wl.upper()):
                    raise SpdxSyntaxError(f"Mixed-case SPDX operator forbidden: {word!r}")
                tokens.append((wl.upper(), word))
            else:
                if not _VALID_ID_RE.match(word):
                    raise SpdxSyntaxError(f"Invalid SPDX identifier: {word!r}")
                tokens.append(("IDENT", word))
        pos = m.end()
    return tokens


def _has_forbidden_compound_sentinel(node: Dict[str, Any]) -> bool:
    op = node.get("op")
    if op == "SIMPLE":
        return str(node.get("id") or "").strip().lower() in ("none", "noassertion")
    if op == "WITH":
        return _has_forbidden_compound_sentinel(node["license"]) or str(node.get("exception") or "").strip().lower() in ("none", "noassertion")
    if op in ("AND", "OR"):
        return _has_forbidden_compound_sentinel(node["left"]) or _has_forbidden_compound_sentinel(node["right"])
    return False


class _SpdxParser:
    """
    Normative SPDX 2.3.1 Annex D / 3.0.1 Annex B recursive-descent parser.
    Precedence: `+` (tightest) > `WITH` > `AND` > `OR` (loosest).
    """

    def __init__(self, tokens: List[Tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> Optional[Tuple[str, str]]:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def consume(self, expected: Optional[str] = None) -> Tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise SpdxSyntaxError("Unexpected end of SPDX expression")
        if expected and tok[0] != expected:
            raise SpdxSyntaxError(f"Expected {expected}, got {tok[0]} ({tok[1]!r})")
        self.pos += 1
        return tok

    def parse(self) -> Dict[str, Any]:
        if not self.tokens:
            raise SpdxSyntaxError("Empty SPDX expression")
        node = self.parse_or()
        if self.peek() is not None:
            raise SpdxSyntaxError(f"Trailing unexpected token: {self.peek()!r}")
        if node.get("op") != "SIMPLE" and _has_forbidden_compound_sentinel(node):
            raise SpdxSyntaxError("NONE / NOASSERTION forbidden inside compound SPDX expression")
        return node

    def parse_or(self) -> Dict[str, Any]:
        left = self.parse_and()
        while self.peek() and self.peek()[0] == "OR":  # type: ignore[index]
            self.consume("OR")
            right = self.parse_and()
            left = {"op": "OR", "left": left, "right": right}
        return left

    def parse_and(self) -> Dict[str, Any]:
        left = self.parse_primary()
        while self.peek() and self.peek()[0] == "AND":  # type: ignore[index]
            self.consume("AND")
            right = self.parse_primary()
            left = {"op": "AND", "left": left, "right": right}
        return left

    def parse_primary(self) -> Dict[str, Any]:
        tok = self.peek()
        if tok is None:
            raise SpdxSyntaxError("Unexpected end of expression in primary")
        if tok[0] == "LPAREN":
            self.consume("LPAREN")
            inner = self.parse_or()
            self.consume("RPAREN")
            # Normative invariant: compound parenthesized expression CANNOT be left operand of WITH!
            if self.peek() and self.peek()[0] == "WITH":  # type: ignore[index]
                raise SpdxSyntaxError("WITH left operand must be a simple-expression, not parenthesized compound")
            return inner
        if tok[0] == "IDENT":
            _, ident = self.consume("IDENT")
            has_plus = False
            if self.peek() and self.peek()[0] == "PLUS":  # type: ignore[index]
                ilow = ident.lower()
                # Normative invariant: `+` forbidden on LicenseRef-/AdditionRef- and `-only`/`-or-later`
                if "licenseref-" in ilow or "additionref-" in ilow or ilow.endswith(("-only", "-or-later")):
                    raise SpdxSyntaxError(f"'+' operator forbidden on {ident!r}")
                self.consume("PLUS")
                has_plus = True
            simple = {"op": "SIMPLE", "id": ident, "plus": has_plus}
            if self.peek() and self.peek()[0] == "WITH":  # type: ignore[index]
                self.consume("WITH")
                exc_tok = self.consume("IDENT")
                if self.peek() and self.peek()[0] == "PLUS":  # type: ignore[index]
                    raise SpdxSyntaxError("'+' forbidden on exception identifier")
                return {"op": "WITH", "license": simple, "exception": exc_tok[1]}
            return simple
        raise SpdxSyntaxError(f"Unexpected token {tok!r}")


def _eval_spdx_ast(node: Dict[str, Any]) -> Tuple[int, str, List[str]]:
    """
    Evaluate SPDX AST over the 7-tier contamination lattice:
      - eval(A AND B) = max(eval(A), eval(B))
      - eval(A OR B)  = min(eval(A), eval(B))
      - eval(L WITH E) honors strictly whitelisted `(base, exception)` pairs, failing closed otherwise.
    Returns `(risk_rank, tier_name, notes)`.
    """
    op = node["op"]
    if op == "SIMPLE":
        lid = str(node["id"]).strip()
        low = lid.lower()
        if low in ("none", "noassertion", "") or "licenseref-" in low or "additionref-" in low:
            return 5, "UNKNOWN_FAIL_CLOSED", [f"unresolved_id:{lid}"]
        tier = _LICENSE_TIER_MAP.get(low)
        if tier is None:
            # Handle legacy `-only` / `-or-later` / `+` variants
            if low.endswith(("-only", "-or-later")):
                tier = _LICENSE_TIER_MAP.get(re.sub(r"-(?:only|or-later)$", "", low))
            if tier is None:
                return 5, "UNKNOWN_FAIL_CLOSED", [f"unknown_spdx_id:{lid}"]
        return SPDX_TIERS[tier], tier, []

    if op == "WITH":
        l_rank, l_tier, notes = _eval_spdx_ast(node["license"])
        base_id = str(node["license"]["id"]).strip()
        base_low = base_id.lower()
        exc = str(node["exception"]).strip()
        exc_low = exc.lower()
        if l_tier == "NON_COMMERCIAL_RESTRICTED":
            return 5, "NON_COMMERCIAL_RESTRICTED", notes + [f"nc_uncured_by_exception:{exc}"]
        allowed_bases = WHITELISTED_EXCEPTION_BASES.get(exc_low)
        if allowed_bases is not None and base_low in allowed_bases:
            if l_tier in ("STRONG_COPYLEFT_CONTAMINATION", "WEAK_COPYLEFT_BOUNDARY"):
                return 1, "PERMISSIVE_ALLOW", notes + [f"whitelisted_runtime_exception:{base_id} WITH {exc}"]
            return l_rank, l_tier, notes + [f"whitelisted_exception:{base_id} WITH {exc}"]
        if "additionref-" in exc_low:
            return 5, "UNKNOWN_FAIL_CLOSED", notes + [f"unknown_addition_ref:{exc}"]
        return 5, "UNKNOWN_FAIL_CLOSED", notes + [f"unwhitelisted_or_mismatched_exception:{base_id} WITH {exc}"]

    if op == "AND":
        r1, t1, n1 = _eval_spdx_ast(node["left"])
        r2, t2, n2 = _eval_spdx_ast(node["right"])
        if r1 >= r2:
            # Prefer NON_COMMERCIAL_RESTRICTED label over UNKNOWN_FAIL_CLOSED if both rank 5
            if r1 == 5 and r2 == 5 and "NON_COMMERCIAL_RESTRICTED" in (t1, t2):
                return 5, "NON_COMMERCIAL_RESTRICTED", n1 + n2
            return r1, t1, n1 + n2
        return r2, t2, n1 + n2

    if op == "OR":
        r1, t1, n1 = _eval_spdx_ast(node["left"])
        r2, t2, n2 = _eval_spdx_ast(node["right"])
        if r1 <= r2:
            return r1, t1, n1
        return r2, t2, n2

    return 5, "UNKNOWN_FAIL_CLOSED", ["unknown_ast_node"]


def evaluate_spdx_expression(expr: str, *, surface: str = "permissive") -> Dict[str, Any]:
    """
    Parse & evaluate an SPDX 2.3.1 / 3.0.1 license expression against target surface:
      - `cc0`: requires rank <= 0
      - `permissive` (default): requires rank <= 1 (MIT/Apache/BSD/CC0)
      - `runtime-data`: requires rank <= 2 (allows CC-BY data attribution)
    """
    raw = str(expr or "").strip()
    if not raw or raw.upper() in ("NONE", "NOASSERTION", "NULL"):
        return {
            "ok": False,
            "expression": raw,
            "tier": "UNKNOWN_FAIL_CLOSED",
            "risk_rank": 5,
            "policy_action": "BLOCK",
            "error": "missing_or_noassertion_spdx",
            "notes": [],
        }
    try:
        tokens = _tokenize_spdx(raw)
        ast = _SpdxParser(tokens).parse()
        rank, tier, notes = _eval_spdx_ast(ast)
    except (SpdxSyntaxError, RecursionError) as exc:  # hostile nesting must fail closed, not crash
        return {
            "ok": False,
            "expression": raw[:500],
            "tier": "UNKNOWN_FAIL_CLOSED",
            "risk_rank": 5,
            "policy_action": "BLOCK",
            "error": str(exc),
            "notes": [],
        }

    max_allowed = {"cc0": 0, "permissive": 1, "runtime-data": 2}.get(surface, 1)
    allowed = rank <= max_allowed
    return {
        "ok": True,
        "expression": raw,
        "tier": tier,
        "risk_rank": rank,
        "policy_action": "ALLOW" if allowed else "BLOCK",
        "surface": surface,
        "notes": notes,
    }


def _classify_raw_license_text(text: str) -> str:
    """Layer-2 fallback heuristic over raw LICENSE* text when SPDX metadata is missing/free-text."""
    low = str(text or "")[:12_000].lower()
    if not low.strip():
        return "NOASSERTION"
    if "gnu affero general public license" in low:
        return "AGPL-3.0-or-later"
    # Check LGPL BEFORE GPL because LGPL texts reference "GNU General Public License"!
    if "gnu lesser general public license" in low or "gnu library general public license" in low:
        return "LGPL-3.0-or-later" if "version 3" in low else "LGPL-2.1-or-later"
    if "gnu general public license" in low:
        if "version 3" in low:
            return "GPL-3.0-or-later"
        if "version 2" in low:
            return "GPL-2.0-or-later"
        return "GPL-3.0-only"
    # After the GNU family: the GPL text itself mentions "noncommercial" distribution
    if "noncommercial" in low or "non-commercial" in low or "cc-by-nc" in low:
        return "CC-BY-NC-4.0"
    if "mozilla public license" in low and "2.0" in low:
        return "MPL-2.0"
    if "creative commons attribution 4.0" in low or "cc-by-4.0" in low:
        return "CC-BY-4.0"
    if "cc0 1.0" in low or "creative commons zero" in low:
        return "CC0-1.0"
    if "apache license" in low and "version 2.0" in low:
        return "Apache-2.0"
    if "permission is hereby granted, free of charge" in low and "the above copyright notice" in low:
        return "MIT"
    if "redistribution and use in source and binary forms" in low:
        if "neither the name of" in low:
            return "BSD-3-Clause"
        return "BSD-2-Clause"
    if "permission to use, copy, modify, and/or distribute this software" in low:
        return "ISC"
    if "the unlicense" in low or "this is free and unencumbered software released into the public domain" in low:
        return "Unlicense"
    return "NOASSERTION"


_BANNED_GPL_BIN_RE = re.compile(r"^(?:form|tform|sage|libclass|libgsl|libfftw3|libgmp)(?:[._-]|$)", re.IGNORECASE)
_GCC_EXC_BIN_RE = re.compile(r"^(?:libgfortran|libgcc_s|libstdc\+\+|libquadmath)(?:[._-]|$)", re.IGNORECASE)
_NATIVE_EXTS = frozenset({".so", ".pyd", ".dll", ".exe", ".a", ".dylib"})


def audit_path_license_firewall(target_path: Path, *, surface: str = "permissive") -> Dict[str, Any]:
    """
    Run full 3-Layer Fail-Closed SPDX Firewall over a local repo/directory:
      - Layer 1: Manifest SPDX expressions (`package.json`, `package-lock.json`, `Cargo.toml`, `pyproject.toml`).
      - Layer 2: Unhydrated lockfile detection (`Cargo.lock`, `go.mod`, `requirements.txt`) + raw `LICENSE*` scan.
      - Layer 3: Native binary / vendored payload audit (`.so`, `.pyd`, `.dll`, `.exe`, `.a`, `.dylib`).
    """
    root = target_path.expanduser().resolve()
    findings: List[Dict[str, Any]] = []
    blockers: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    license_evidence_found = False

    if not root.exists():
        return {"verdict": "UNKNOWN_FAIL_CLOSED", "error": f"Path does not exist: {root}", "findings": [], "blockers": []}

    # Layer 2: Root LICENSE* / COPYING* files (exclude Apache NOTICE attribution files!)
    lic_files = sorted(p for p in root.iterdir() if p.is_file() and re.match(r"^(?:license|copying)", p.name, re.I))
    for lf in lic_files[:6]:
        license_evidence_found = True
        inferred = _classify_raw_license_text(lf.read_text(encoding="utf-8", errors="ignore"))
        ev = evaluate_spdx_expression(inferred, surface=surface)
        rec = {"layer": "layer2_license_file", "file": lf.name, "inferred_spdx": inferred, **ev}
        findings.append(rec)
        if ev["policy_action"] == "BLOCK":
            blockers.append(rec)

    # Layer 1: package.json & package-lock.json
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        license_evidence_found = True
        try:
            d = json.loads(pkg_json.read_text(encoding="utf-8"))
            expr = str(d.get("license") or "")
            ev = evaluate_spdx_expression(expr, surface=surface)
            rec = {"layer": "layer1_manifest", "file": "package.json", **ev}
            findings.append(rec)
            if ev["policy_action"] == "BLOCK":
                blockers.append(rec)
        except Exception as exc:
            blockers.append({"layer": "layer1_manifest", "file": "package.json", "tier": "UNKNOWN_FAIL_CLOSED", "error": str(exc)})

    pkg_lock = root / "package-lock.json"
    if pkg_lock.is_file():
        license_evidence_found = True
        try:
            d = json.loads(pkg_lock.read_text(encoding="utf-8"))
            pkgs = d.get("packages") or {}
            checked = 0
            blocked_deps = 0
            for pname, pmeta in pkgs.items():
                if not pname or not isinstance(pmeta, dict):
                    continue
                checked += 1
                expr = str(pmeta.get("license") or "")
                ev = evaluate_spdx_expression(expr, surface=surface)
                if ev["policy_action"] == "BLOCK":
                    blocked_deps += 1
                    blockers.append({"layer": "layer1_lockfile", "file": "package-lock.json", "package": pname, **ev})
            findings.append({"layer": "layer1_lockfile", "file": "package-lock.json", "packages_checked": checked, "blocked": blocked_deps})
        except Exception as exc:
            blockers.append({"layer": "layer1_lockfile", "file": "package-lock.json", "tier": "UNKNOWN_FAIL_CLOSED", "error": str(exc)})

    # Layer 1: Cargo.toml / pyproject.toml
    cargo_toml = root / "Cargo.toml"
    if cargo_toml.is_file():
        license_evidence_found = True
        txt = cargo_toml.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'^\s*license\s*=\s*"([^"]+)"', txt, re.MULTILINE)
        expr = m.group(1) if m else ""
        ev = evaluate_spdx_expression(expr, surface=surface)
        rec = {"layer": "layer1_manifest", "file": "Cargo.toml", **ev}
        findings.append(rec)
        if ev["policy_action"] == "BLOCK":
            blockers.append(rec)

    pyproj = root / "pyproject.toml"
    if pyproj.is_file():
        license_evidence_found = True
        txt = pyproj.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'^\s*license\s*=\s*"([^"]+)"', txt, re.MULTILINE)
        if not m:
            m = re.search(r'license\s*=\s*\{\s*text\s*=\s*"([^"]+)"', txt)
        expr = m.group(1) if m else ""
        ev = evaluate_spdx_expression(expr, surface=surface)
        rec = {"layer": "layer1_manifest", "file": "pyproject.toml", **ev}
        findings.append(rec)
        if ev["policy_action"] == "BLOCK":
            blockers.append(rec)

    # Layer 2: Unhydrated lockfiles MUST FAIL CLOSED (DR-20261223-3784 H2(b)!)
    for lock_name in ("Cargo.lock", "go.mod", "requirements.txt"):
        lp = root / lock_name
        if lp.is_file():
            blockers.append(
                {
                    "layer": "layer2_unhydrated_lockfile",
                    "file": lock_name,
                    "tier": "UNKNOWN_FAIL_CLOSED",
                    "policy_action": "BLOCK",
                    "verdict": "UNHYDRATED_LOCKFILE",
                    "detail": f"{lock_name} omits transitive SPDX metadata; hydrate via registry or inspect vendored LICENSE* files before passing.",
                }
            )

    # Layer 3: Native binaries & vendored payload scan
    scanned_bins = 0
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in (".git", "node_modules", "__pycache__", ".venv", "venv", "target")]
        for fn in fns:
            fp = Path(dp) / fn
            fl = fn.lower()
            if fp.suffix.lower() in _NATIVE_EXTS or ".so." in fl:
                scanned_bins += 1
                rel = fp.relative_to(root).as_posix()
                if _BANNED_GPL_BIN_RE.match(fl):
                    blockers.append(
                        {
                            "layer": "layer3_native_binary",
                            "file": rel,
                            "tier": "STRONG_COPYLEFT_CONTAMINATION",
                            "policy_action": "BLOCK",
                            "detail": "Matched banned GPL runtime binary signature.",
                        }
                    )
                elif _GCC_EXC_BIN_RE.match(fl):
                    warnings.append(
                        {
                            "layer": "layer3_native_binary",
                            "file": rel,
                            "tier": "PERMISSIVE_ALLOW",
                            "detail": "Whitelisted GCC-exception-3.1 runtime library (logged explicitly).",
                        }
                    )
                else:
                    rec = {
                        "layer": "layer3_native_binary",
                        "file": rel,
                        "tier": "UNKNOWN_FAIL_CLOSED",
                        "policy_action": "BLOCK" if surface in ("cc0", "permissive") else "WARN",
                        "detail": "Compiled binary present; verify upstream source license & dynamic linking boundary.",
                    }
                    if surface in ("cc0", "permissive"):
                        blockers.append(rec)
                    else:
                        warnings.append(rec)

    if not license_evidence_found and not blockers:
        blockers.append({"layer": "layer2_empty", "tier": "UNKNOWN_FAIL_CLOSED", "policy_action": "BLOCK", "detail": "No license manifest or LICENSE* file found."})

    findings.append({"layer": "layer3_native_binary_summary", "binaries_scanned": scanned_bins})

    verdict = "PASS" if not blockers else ("UNHYDRATED_LOCKFILE" if all(b.get("verdict") == "UNHYDRATED_LOCKFILE" for b in blockers) else "BLOCK")
    return {
        "verdict": verdict,
        "surface": surface,
        "target": str(root),
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "blockers": blockers[:50],
        "warnings": warnings[:50],
        "findings": findings[:50],
    }


def audit_python_env_spdx(*, surface: str = "permissive", limit: int = 200) -> Dict[str, Any]:
    """Layer 1+2+3 audit of installed Python distributions (`importlib.metadata` PEP 639 + `.dist-info/licenses/*` + native binaries)."""
    pep639 = 0
    legacy_spdx = 0
    fallback_license_file = 0
    unresolved = 0
    binaries_scanned = 0
    blockers: List[Dict[str, Any]] = []
    checked = 0

    for dist in list(importlib.metadata.distributions())[:limit]:
        checked += 1
        meta = dist.metadata
        name = str(meta.get("Name") or dist.name or "unknown")
        expr = str(meta.get("License-Expression") or "").strip()
        legacy = str(meta.get("License") or "").strip()

        # Layer-3 scan of bundled native binaries inside the wheel
        for f in (dist.files or []):
            fn = Path(str(f)).name.lower()
            if Path(fn).suffix in _NATIVE_EXTS or ".so." in fn:
                binaries_scanned += 1
                if _BANNED_GPL_BIN_RE.match(fn):
                    blockers.append(
                        {
                            "package": name,
                            "source": "layer3_wheel_native_binary",
                            "file": str(f),
                            "tier": "STRONG_COPYLEFT_CONTAMINATION",
                            "policy_action": "BLOCK",
                        }
                    )

        if expr:
            pep639 += 1
            ev = evaluate_spdx_expression(expr, surface=surface)
            if ev["policy_action"] == "BLOCK":
                blockers.append({"package": name, "source": "PEP-639", **ev})
            continue
        if legacy and len(legacy) <= 120:
            ev = evaluate_spdx_expression(legacy, surface=surface)
            if ev["ok"] and ev["tier"] != "UNKNOWN_FAIL_CLOSED":
                legacy_spdx += 1
                if ev["policy_action"] == "BLOCK":
                    blockers.append({"package": name, "source": "legacy_License", **ev})
                continue
        # Layer-2 fallback: inspect bundled LICENSE* files inside .dist-info
        inferred = "NOASSERTION"
        for f in (dist.files or []):
            if re.search(r"(?:^|/)(?:license|copying)", str(f), re.I):
                try:
                    raw_t = dist.read_text(str(f)) or ""
                    inferred = _classify_raw_license_text(raw_t)
                    if inferred != "NOASSERTION":
                        break
                except Exception:
                    pass
        if inferred != "NOASSERTION":
            fallback_license_file += 1
            ev = evaluate_spdx_expression(inferred, surface=surface)
            if ev["policy_action"] == "BLOCK":
                blockers.append({"package": name, "source": "layer2_dist_info_license", "inferred": inferred, **ev})
        else:
            unresolved += 1
            blockers.append({"package": name, "source": "missing_metadata", "tier": "UNKNOWN_FAIL_CLOSED", "policy_action": "BLOCK"})

    return {
        "verdict": "PASS" if not blockers else "BLOCK",
        "surface": surface,
        "checked": checked,
        "pep639_count": pep639,
        "legacy_spdx_count": legacy_spdx,
        "layer2_fallback_count": fallback_license_file,
        "unresolved_count": unresolved,
        "binaries_scanned": binaries_scanned,
        "blocker_count": len(blockers),
        "blockers": blockers[:50],
    }


def audit_github_repo_spdx(repo_slug: str, *, surface: str = "permissive") -> Dict[str, Any]:
    """Query GitHub SPDX via `gh api` (or zero-key public GitHub API) and fail closed on spdx=null/NOASSERTION."""
    slug = str(repo_slug or "").strip().strip("/")
    if ".." in slug or not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", slug):
        return {"verdict": "UNKNOWN_FAIL_CLOSED", "error": f"Invalid GitHub repo slug: {slug}"}
    data: Dict[str, Any] = {}
    gh = shutil.which("gh")
    if gh:
        try:
            p = subprocess.run([gh, "api", f"repos/{slug}/license"], capture_output=True, text=True, timeout=12)
            if p.returncode == 0 and p.stdout.strip():
                data = json.loads(p.stdout)
        except Exception:
            data = {}
    if not data:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{slug}/license",
            headers={"User-Agent": "AntigravityDeepResearch/3.5", "Accept": "application/vnd.github+json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                data = json.loads(resp.read(512_000).decode("utf-8", errors="replace"))
        except Exception as exc:
            return {"verdict": "UNKNOWN_FAIL_CLOSED", "repo": slug, "error": str(exc)}
    spdx_id = str(((data.get("license") or {}).get("spdx_id")) or "")
    ev = evaluate_spdx_expression(spdx_id, surface=surface)
    return {"repo": slug, "github_spdx_id": spdx_id, "verdict": "PASS" if ev["policy_action"] == "ALLOW" else "BLOCK", **ev}


# ===========================================================================
# 3. HTTP Latency & Rate-Limit Probe (`bench-http`)
# ===========================================================================


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 2)
    return round(sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f), 2)


def bench_http(
    url: str,
    *,
    requests_count: int = 5,
    method: str = "HEAD",
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """Pure-stdlib timed HTTP probe measuring p50/p95/p99 latency + rate-limit headers."""
    clean_url = str(url or "").strip()
    if not clean_url.lower().startswith(("http://", "https://")):
        return {
            "url": clean_url,
            "method": str(method).upper(),
            "requests": 0,
            "succeeded": 0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
            "statuses": {},
            "rate_limit_headers": {},
            "errors": ["Only http:// and https:// URLs are permitted for bench-http."],
        }
    n = max(1, min(20, int(requests_count)))
    m = method.upper() if method.upper() in ("HEAD", "GET") else "HEAD"
    latencies: List[float] = []
    statuses: Dict[str, int] = {}
    rl_headers: Dict[str, str] = {}
    errors: List[str] = []

    for _ in range(n):
        req = urllib.request.Request(clean_url, headers={"User-Agent": "AntigravityDeepResearch/3.5"}, method=m)
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if m == "GET":
                    resp.read(65_536)
                dt = (time.monotonic() - t0) * 1000.0
                latencies.append(dt)
                st = str(resp.status)
                statuses[st] = statuses.get(st, 0) + 1
                for hk, hv in resp.headers.items():
                    hkl = hk.lower()
                    if any(tok in hkl for tok in ("ratelimit", "rate-limit", "retry-after", "x-api-pool", "x-concurrency")):
                        rl_headers[hkl] = str(hv)
        except urllib.error.HTTPError as he:
            dt = (time.monotonic() - t0) * 1000.0
            latencies.append(dt)
            st = str(he.code)
            statuses[st] = statuses.get(st, 0) + 1
            if he.headers:
                for hk, hv in he.headers.items():
                    hkl = hk.lower()
                    if any(tok in hkl for tok in ("ratelimit", "rate-limit", "retry-after", "x-api-pool")):
                        rl_headers[hkl] = str(hv)
        except Exception as exc:
            errors.append(str(exc))

    latencies.sort()
    return {
        "url": url,
        "method": m,
        "requests": n,
        "succeeded": len(latencies),
        "p50_ms": _percentile(latencies, 50),
        "p95_ms": _percentile(latencies, 95),
        "p99_ms": _percentile(latencies, 99),
        "min_ms": round(latencies[0], 2) if latencies else 0.0,
        "max_ms": round(latencies[-1], 2) if latencies else 0.0,
        "statuses": statuses,
        "rate_limit_headers": rl_headers,
        "errors": errors[:5],
    }


# ===========================================================================
# 4. Optional `bitflux-colab --slot auto` Dispatch Wrapper (`colab-dispatch`)
# ===========================================================================


def colab_dispatch(
    command_args: Sequence[str],
    *,
    slot: str = "auto",
    execute: bool = False,
    timeout: int = 120,
) -> Dict[str, Any]:
    """Zero-hardcode optional wrapper around `bitflux-colab --slot auto` (dry-run by default)."""
    cli = shutil.which("bitflux-colab")
    full_cmd = [cli or "bitflux-colab", "--slot", slot, *list(command_args)]
    if not cli:
        return {
            "available": False,
            "executed": False,
            "command": full_cmd,
            "note": "bitflux-colab not found in PATH; install Bitflux or run probe locally.",
        }
    if not execute:
        return {
            "available": True,
            "executed": False,
            "dry_run": True,
            "command": full_cmd,
            "note": "Dry-run mode (pass --execute to invoke bitflux-colab).",
        }
    t0 = time.monotonic()
    try:
        p = subprocess.run(full_cmd, capture_output=True, text=True, timeout=max(5, min(600, int(timeout))))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "available": True,
            "executed": True,
            "returncode": None,
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "error": type(exc).__name__,
        }
    return {
        "available": True,
        "executed": True,
        "returncode": p.returncode,
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "stdout_tail": (p.stdout or "")[-4000:],
        "stderr_tail": (p.stderr or "")[-1500:],
    }


# ===========================================================================
# CLI Entrypoint
# ===========================================================================


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deep Research v3.5 (CI-12) Empirical Falsifier Probes")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("stat-recheck", help="Exact rational GRIM / GRIMMER, bootstrap CI & denominator check")
    p_st.add_argument("--mean", default="", help="Reported mean string (preserve trailing zeros, e.g. '3.40')")
    p_st.add_argument("--sd", default="", help="Optional reported SD string for Analytic-GRIMMER")
    p_st.add_argument("--n", type=int, default=0, help="Sample size N")
    p_st.add_argument("--items", type=int, default=1, help="Items averaged per observation (default: 1)")
    p_st.add_argument("--digits-x", type=int, default=None)
    p_st.add_argument("--digits-sd", type=int, default=None)
    p_st.add_argument("--population-sd", action="store_true", help="Use ddof=0 (N) instead of sample ddof=1 (N-1)")
    p_st.add_argument("--rounding", default="half_up", choices=list(VALID_ROUNDING_MODES))
    p_st.add_argument("--data-type", default="integer_scale", choices=list(VALID_DATA_TYPES))
    p_st.add_argument("--bootstrap", default="", help="Comma-separated numbers for deterministic bootstrap CI")
    p_st.add_argument("--seed", type=int, default=42)
    p_st.add_argument("--num", type=int, default=None, help="Numerator for denominator consistency check")
    p_st.add_argument("--den", type=int, default=None, help="Denominator for denominator consistency check")
    p_st.add_argument("--pct", default="", help="Reported percentage string for denominator check")

    p_lf = sub.add_parser("license-firewall", help="3-layer fail-closed SPDX 2.3.1/3.0.1 license firewall")
    p_lf.add_argument("--expr", default="", help="Evaluate a single SPDX license expression")
    p_lf.add_argument("--path", default="", help="Scan local repo/directory (manifests, lockfiles, LICENSE*, binaries)")
    p_lf.add_argument("--github", default="", help="Query GitHub repo slug (owner/repo) SPDX license")
    p_lf.add_argument("--python-env", action="store_true", help="Audit local installed Python wheels")
    p_lf.add_argument("--surface", default="permissive", choices=["cc0", "permissive", "runtime-data"])

    p_bh = sub.add_parser("bench-http", help="Measure HTTP p50/p95/p99 latency and rate-limit headers")
    p_bh.add_argument("url")
    p_bh.add_argument("--requests", type=int, default=5)
    p_bh.add_argument("--method", default="HEAD", choices=["HEAD", "GET"])
    p_bh.add_argument("--timeout", type=float, default=10.0)

    p_cd = sub.add_parser("colab-dispatch", help="Optional bitflux-colab --slot auto probe dispatcher")
    p_cd.add_argument("--slot", default="auto")
    p_cd.add_argument("--execute", action="store_true")
    p_cd.add_argument("--timeout", type=int, default=120)
    p_cd.add_argument("colab_args", nargs=argparse.REMAINDER)

    ns = parser.parse_args(argv)
    if ns.cmd == "stat-recheck":
        details: Dict[str, Any] = {}
        verdicts: List[str] = []
        if ns.mean:
            if ns.sd:
                res = grimmer_check(
                    ns.mean,
                    ns.sd,
                    ns.n,
                    items_averaged=ns.items,
                    digits_x=ns.digits_x,
                    digits_sd=ns.digits_sd,
                    bessel=not ns.population_sd,
                    rounding=ns.rounding,
                    data_type=ns.data_type,
                )
                details["grimmer"] = res
                verdicts.append(res["verdict"])
            else:
                res = grim_check(
                    ns.mean,
                    ns.n,
                    items_averaged=ns.items,
                    digits_x=ns.digits_x,
                    rounding=ns.rounding,
                    data_type=ns.data_type,
                )
                details["grim"] = res
                verdicts.append(res["verdict"])
        if ns.bootstrap:
            vals = [float(x.strip()) for x in ns.bootstrap.split(",") if x.strip()]
            details["bootstrap"] = bootstrap_ci(vals, seed=ns.seed)
        if ns.num is not None and ns.den is not None and ns.pct:
            dc = denominator_check(ns.num, ns.den, ns.pct, rounding=ns.rounding)
            details["denominator"] = dc
            verdicts.append(dc["verdict"])
        overall = "INCONSISTENT" if "INCONSISTENT" in verdicts else ("CONSISTENT" if "CONSISTENT" in verdicts else "INAPPLICABLE_OR_SATURATED")
        receipt = make_receipt(
            "stat-recheck",
            overall,
            f"stat-recheck verdict={overall}",
            {"mean": ns.mean, "sd": ns.sd, "n": ns.n, "items": ns.items, "bessel": not ns.population_sd, "rounding": ns.rounding, "data_type": ns.data_type},
            details,
        )
    elif ns.cmd == "license-firewall":
        if ns.expr:
            ev = evaluate_spdx_expression(ns.expr, surface=ns.surface)
            receipt = make_receipt(
                "license-firewall",
                ev["policy_action"],
                f"SPDX '{ns.expr}' -> {ev['tier']} ({ev['policy_action']})",
                {"expr": ns.expr, "surface": ns.surface},
                ev,
                ok=ev["policy_action"] == "ALLOW",
            )
        elif ns.path:
            aud = audit_path_license_firewall(Path(ns.path), surface=ns.surface)
            receipt = make_receipt(
                "license-firewall",
                aud["verdict"],
                f"Path firewall {aud['verdict']}: {aud.get('blocker_count', 0)} blockers, {aud.get('warning_count', 0)} warnings",
                {"path": ns.path, "surface": ns.surface},
                aud,
                ok=aud["verdict"] == "PASS",
            )
        elif ns.github:
            aud = audit_github_repo_spdx(ns.github, surface=ns.surface)
            receipt = make_receipt(
                "license-firewall",
                aud["verdict"],
                f"GitHub {ns.github} ({aud.get('github_spdx_id') or 'null'}) -> {aud['verdict']}",
                {"github": ns.github, "surface": ns.surface},
                aud,
                ok=aud["verdict"] == "PASS",
            )
        elif ns.python_env:
            aud = audit_python_env_spdx(surface=ns.surface)
            receipt = make_receipt(
                "license-firewall",
                aud["verdict"],
                f"Python env SPDX audit: {aud['checked']} dists ({aud['pep639_count']} PEP-639, {aud['blocker_count']} blockers)",
                {"python_env": True, "surface": ns.surface},
                aud,
                ok=aud["verdict"] == "PASS",
            )
        else:
            receipt = make_receipt("license-firewall", "ERROR", "Specify --expr, --path, --github, or --python-env", {}, {}, ok=False)
    elif ns.cmd == "bench-http":
        bh = bench_http(ns.url, requests_count=ns.requests, method=ns.method, timeout=ns.timeout)
        receipt = make_receipt(
            "bench-http",
            "OK" if bh["succeeded"] > 0 else "ERROR",
            f"HTTP {bh['method']} {ns.url}: p50={bh['p50_ms']}ms, p95={bh['p95_ms']}ms, p99={bh['p99_ms']}ms",
            {"url": ns.url, "requests": ns.requests, "method": ns.method},
            bh,
            ok=bh["succeeded"] > 0,
        )
    else:
        cargs = [a for a in ns.colab_args if a != "--"]
        cd = colab_dispatch(cargs, slot=ns.slot, execute=ns.execute, timeout=ns.timeout)
        receipt = make_receipt(
            "colab-dispatch",
            "EXECUTED" if cd.get("executed") else ("DRY_RUN" if cd.get("dry_run") else "UNAVAILABLE"),
            cd.get("note") or f"bitflux-colab rc={cd.get('returncode')}",
            {"slot": ns.slot, "execute": ns.execute, "args": cargs},
            cd,
            ok=cd.get("returncode", 0) == 0,
        )

    print(json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
