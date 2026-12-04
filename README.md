[![make.fun · u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/Kikuk00/makefun-u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/Kikuk00/makefun-u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

# Undervisited Radar: Rank the Next Roblox Breakout

A Python 3.13 (standard library only) program that reads one snapshot of
Roblox game records from `MAKEFUN_INPUT_DIR/<id>.in` and writes a ranked
shortlist of at most 10 eligible games (under 25,000 visits) most likely to
pass 100,000 visits within the next 30 days to `MAKEFUN_OUTPUT_DIR/<id>.out`.

## Approach

1. **Week-type gate.** The median last-half / first-half daily-visits ratio
   of the established games (>= 25k visits) measures platform drift. Quiet
   weeks sit near 0.92–0.97, normal near 1.0, viral near 1.2, and
   no-breakout weeks near 0.84–0.87. Below 0.895 the program outputs `[]` —
   a no-breakout week passes only with an empty list.
2. **Robust growth fit.** Each game's daily visits are fitted with a
   Theil–Sen (median pairwise slope) regression in log space, so a one-day
   spike cannot drag the trend around, and the current level is the fitted
   value at the last day. Slopes are shrunk toward a prior by the number of
   nonzero days, so a 3-day history cannot claim explosive growth.
3. **Spike rejection.** A single day jumping more than 4x the previous day
   is a spike that fades within days, not growth: the series is truncated
   to the flat baseline before the jump.
4. **Launches.** Games with at most 4 nonzero days are new launches; their
   growth is assumed, not fitted, and the assumed rate rises with the
   platform drift — launches only really explode in viral weeks.
5. **Projection.** The fitted level is compounded for 30 days and boosted
   by a favorites multiplier (`favorites / visits` is the staying-power
   signal). Games are ranked by projected final visits; only those projected
   to reach 100,000 are picked.
6. **Pick budget by week type.** At most 3 picks in quiet weeks, 6 in
   normal weeks, 10 in viral weeks. Extra wrong picks dilute the DCG score,
   and quiet weeks only have 2–4 breakouts, so a short, confident list wins.

## Results on the public examples

| case | type | score | bar |
| --- | --- | --- | --- |
| ex1 | example | 1.000 | 1.0 |
| p01–p03 | quiet | 0.469 / 0.469 / 0.765 | 0.4 |
| p04–p06 | normal | 0.723 / 0.637 / 0.448 | 0.4 |
| p07–p09 | viral | 0.658 / 0.775 / 0.738 | 0.4 |
| p10–p12 | no-breakout | 1.000 / 1.000 / 1.000 | 0.4 |

13/13 passed, 100/100 dev points. Each run takes ~50 ms (cap: 2 s),
is deterministic (identical bytes on repeat runs), and never writes next to
itself — on any error it writes `{"ranked":[]}` and exits 0.
