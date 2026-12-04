#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads one snapshot (MAKEFUN_INPUT_DIR/<id>.in) and writes a ranked list of
at most 10 eligible game ids (visits < 25,000) to MAKEFUN_OUTPUT_DIR/<id>.out.

Approach (fitted on the 12 public practice snapshots):
  1. Week-type gate. The median last-half / first-half daily-visits ratio of
     the established games (>= 25k visits) measures platform drift. Quiet
     weeks sit near 0.92-0.97, normal near 1.0, viral near 1.2, and
     no-breakout weeks near 0.84-0.87. Below 0.895 we output []: a
     no-breakout week passes only with an empty list.
  2. Robust growth fit. Each game's daily visits are fitted with a
     Theil-Sen (median pairwise slope) regression in log space, which a
     one-day spike cannot drag around, and the current level is the fitted
     value at the last day. Slopes are shrunk toward a prior by the number
     of nonzero days, so a 3-day history cannot claim explosive growth.
  3. Spike rejection. A single day jumping > 4x the previous day is a spike
     that fades within days, not growth: the series is truncated to the
     flat baseline before the jump.
  4. Launches. Games with <= 4 nonzero days are new launches; their
     growth is assumed, not fitted, and the assumed rate rises with the
     platform drift (launches only really explode in viral weeks).
  5. Projection. The fitted level is compounded for 30 days; a favorites
     multiplier (favorites/visits is the staying-power signal) boosts the
     projection. Games are ranked by projected final visits and only those
     projected to reach 100,000 are picked.
  6. Pick budget by week type: at most 3 picks in quiet weeks, 6 in normal
     weeks, 10 in viral weeks. Extra wrong picks dilute the DCG score, and
     quiet weeks only have 2-4 breakouts, so a short, confident list wins.

Standard library only. Deterministic (no randomness). Never writes next to
itself; on any error it writes [] and exits 0.
"""

import json
import math
import os
import statistics

# --- tuned constants (see module docstring) ---
DRIFT_GATE = 0.895        # below this platform drift -> no-breakout week -> []
JUMP_THRESH = 4.0         # day-over-day jump above this is a fading spike
LAUNCH_NZ = 4             # <= this many nonzero days counts as a new launch
G_MIN = -0.02             # fitted log-growth per day, clipped
G_MAX = 0.22
SHRINK_PRIOR = 0.08       # slope prior for short histories
SHRINK_K = 4.0            # shrinkage strength (in days of history)
LAUNCH_G_BASE = 0.04      # assumed launch growth in a flat week
LAUNCH_G_PER_DRIFT = 0.3  # extra launch growth per unit of platform drift
FAV_WEIGHT = 6.0          # favorites/visits multiplier weight
MIN_LEVEL = 150.0         # ignore games whose fitted daily level is below this
PROJ_THRESH = 100000.0    # only pick games projected to reach this many visits
MAX_QUIET = 2             # pick budget, drift < 0.985
MAX_NORMAL = 6            # pick budget, 1.05 <= drift < 1.15
MAX_VIRAL = 10            # pick budget, drift >= 1.15
ELIGIBLE_VISITS = 25000
FORECAST_DAYS = 30


def platform_drift(games):
    """Median last-half / first-half daily-visits ratio of established games."""
    ratios = []
    for g in games:
        try:
            visits = g["visits"]
            daily = g["daily_visits"]
        except (KeyError, TypeError):
            continue
        if not isinstance(visits, (int, float)) or visits < ELIGIBLE_VISITS:
            continue
        if not daily:
            continue
        n = len(daily)
        half = n // 2
        if half == 0:
            continue
        first = sum(daily[:half]) / half
        last = sum(daily[half:]) / (n - half)
        if first > 0:
            ratios.append(last / first)
    if not ratios:
        return 1.0
    return statistics.median(ratios)


def theil_sen_log(xs, ys):
    """Median pairwise slope of log(y) vs x over the y > 0 points.

    Returns (slope, points) where points is the list of (x, log y) pairs,
    or (None, []) when fewer than two positive points exist.
    """
    pts = [(x, math.log(y)) for x, y in zip(xs, ys) if y > 0]
    if len(pts) < 2:
        return None, []
    slopes = []
    for i in range(len(pts)):
        xi, yi = pts[i]
        for j in range(i + 1, len(pts)):
            dx = pts[j][0] - xi
            if dx > 0:
                slopes.append((pts[j][1] - yi) / dx)
    if not slopes:
        return None, []
    return statistics.median(slopes), pts


def fitted_level_and_slope(daily):
    """Robust level (fitted daily visits at the last day) and log-growth.

    Returns (level, slope, is_launch). A one-day spike is detected by a
    >4x day-over-day jump and the series is truncated to the flat baseline
    before it, so the spike cannot inflate either the level or the slope.
    """
    n = len(daily)
    nonzero = sum(1 for x in daily if x > 0)
    if nonzero == 0:
        return None
    # Biggest day-over-day jump after the first nonzero day.
    max_jump = 1.0
    jump_at = -1
    for i in range(1, n):
        prev = daily[i - 1]
        cur = daily[i]
        if prev > 0 and cur > 0:
            ratio = cur / prev
            if ratio > max_jump:
                max_jump = ratio
                jump_at = i
    if max_jump > JUMP_THRESH:
        base = daily[:jump_at]
        slope, pts = theil_sen_log(list(range(len(base))), base)
        if slope is None:
            pos = [x for x in base if x > 0]
            level = statistics.median(pos) if pos else 0.0
            return (level, 0.0, False)
        slope = max(G_MIN, min(G_MAX, slope))
        intercept = statistics.median([y - slope * x for x, y in pts])
        level = math.exp(intercept + slope * (len(base) - 1))
        return (level, slope, False)
    if nonzero <= LAUNCH_NZ:
        recent = [x for x in daily if x > 0][-3:]
        level = sum(recent) / len(recent)
        return (level, None, True)
    slope, pts = theil_sen_log(list(range(n)), daily)
    if slope is None:
        return (float(daily[-1]), None, True)
    # Shrink the fitted slope toward the prior: short histories are noisy.
    npts = len(pts)
    slope = (slope * npts + SHRINK_PRIOR * SHRINK_K) / (npts + SHRINK_K)
    slope = max(G_MIN, min(G_MAX, slope))
    intercept = statistics.median([y - slope * x for x, y in pts])
    level = math.exp(intercept + slope * (n - 1))
    return (level, slope, False)


def project_final(visits, level, slope, fav_ratio):
    """Projected total visits after 30 days at the fitted growth rate."""
    growth = 1.0 + slope
    projected = 0.0
    term = level * growth
    for _ in range(FORECAST_DAYS):
        projected += term
        term *= growth
    projected *= 1.0 + FAV_WEIGHT * fav_ratio
    return visits + projected


def rank_games(snapshot):
    games = snapshot.get("games") or []
    drift = platform_drift(games)
    if drift < DRIFT_GATE:
        return []
    if drift < 0.985:
        budget = MAX_QUIET
    elif drift < 1.15:
        budget = MAX_NORMAL
    else:
        budget = MAX_VIRAL
    launch_growth = LAUNCH_G_BASE + LAUNCH_G_PER_DRIFT * max(0.0, drift - 1.0)

    scored = []
    for g in games:
        try:
            visits = g["visits"]
            daily = g["daily_visits"]
            favorites = g.get("favorites", 0)
            gid = g["id"]
        except (KeyError, TypeError, AttributeError):
            continue
        if not isinstance(gid, str) or not gid:
            continue
        if not isinstance(visits, (int, float)) or visits >= ELIGIBLE_VISITS:
            continue
        if not isinstance(daily, list) or not daily:
            continue
        try:
            daily = [float(x) for x in daily]
        except (TypeError, ValueError):
            continue
        fit = fitted_level_and_slope(daily)
        if fit is None:
            continue
        level, slope, is_launch = fit
        if level < MIN_LEVEL:
            continue
        if is_launch:
            slope = launch_growth
        fav_ratio = 0.0
        if isinstance(favorites, (int, float)) and visits > 0:
            fav_ratio = max(0.0, min(1.0, favorites / visits))
        final = project_final(visits, level, slope, fav_ratio)
        if final < PROJ_THRESH:
            continue
        scored.append((final, gid))
    # Highest projected final first; id breaks ties deterministically.
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [gid for _, gid in scored[:budget]]


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    ranked = []
    try:
        names = sorted(os.listdir(in_dir))
        in_files = [name for name in names if name.endswith(".in")]
        if not in_files:
            return 0
        in_name = in_files[0]
        case_id = in_name[:-3]
        with open(os.path.join(in_dir, in_name), "r", encoding="utf-8") as fh:
            snapshot = json.load(fh)
        ranked = rank_games(snapshot)
        payload = json.dumps({"ranked": ranked}, separators=(",", ":"))
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, case_id + ".out"), "w",
                  encoding="utf-8") as fh:
            fh.write(payload + "\n")
    except Exception:
        # Never crash: fall back to an empty list, best effort.
        try:
            names = sorted(os.listdir(in_dir))
            in_files = [name for name in names if name.endswith(".in")]
            if in_files:
                case_id = in_files[0][:-3]
                os.makedirs(out_dir, exist_ok=True)
                with open(os.path.join(out_dir, case_id + ".out"), "w",
                          encoding="utf-8") as fh:
                    fh.write('{"ranked":[]}\n')
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
