#!/usr/bin/env python3
"""How often does Gate A misjudge? Simulation behind docs/analysis/2026-12-25_p1-decisions.html, section 5. Not a measurement.

Assumptions: task time is lognormal with the median (12.05 s) and mean (28.00 s) of arXiv 2611.08697 Fig. 4; the R of one
task is beta distributed around the true R with a standard deviation of 0.2 (a guess), independent of the task time.
R = sum of running time / sum of task time, compared with 30 % and 50 % after the conversion to the reference core (k).
"""
import math
import random

MEDIAN, MEAN, SD, RUNS, BOOT = 12.05, 28.00, .2, 1500, 200
SIGMA = math.sqrt(2 * math.log(MEAN / MEDIAN))
rnd = random.Random(3)


def convert(r, k):
    return r * k / (1 - r + r * k)


def tasks(true_r, n):
    sd = min(SD, .8 * math.sqrt(true_r * (1 - true_r)))
    m = true_r * (1 - true_r) / sd ** 2 - 1
    return [(rnd.lognormvariate(math.log(MEDIAN), SIGMA), rnd.betavariate(true_r * m, (1 - true_r) * m)) for _ in range(n)]


def ratio(s):
    return sum(t * r for t, r in s) / sum(t for t, _ in s)


print("one number against the two lines; % of runs: fail / user decides / pass")
for n in (12, 40):
    for r in (.2, .25, .3, .35, .4, .45, .5, .6):
        v = [ratio(tasks(r, n)) for _ in range(RUNS)]
        low, high = sum(x < .3 for x in v), sum(x >= .5 for x in v)
        print(f"  {n} tasks, true R {r:.0%}: {100 * low / RUNS:.0f} / {100 * (RUNS - low - high) / RUNS:.0f} / {100 * high / RUNS:.0f}")

print("40 tasks, k = 1.8, true R as the Mac would show it; % of runs that fail: one number / whole 95 % interval below 30 %")
for r in (.08, .15, .2):
    one = both = 0
    for _ in range(300):
        s = tasks(r, 40)
        one += convert(ratio(s), 1.8) < .3
        b = sorted(ratio(rnd.choices(s, k=40)) for _ in range(BOOT))
        both += convert(b[int(.975 * BOOT) - 1], 1.8) < .3
    print(f"  true R {r:.0%}: {100 * one / 300:.0f} / {100 * both / 300:.0f}")
