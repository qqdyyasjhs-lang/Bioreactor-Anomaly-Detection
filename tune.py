"""
Tuning - try many settings automatically and keep the most accurate ones.

Uses ONLY recorded files (no network, takes seconds):
    python record.py nofaults 1800        # once
    python record.py three_faults 1800    # once
    python record.py single_fault 1800    # once (used to double-check)

    python tune.py data/nofaults_X.jsonl data/three_faults_X.jsonl
    python tune.py data/nofaults_X.jsonl data/three_faults_X.jsonl --check data/single_fault_X.jsonl
    python tune.py ... --apply      # also write the best settings into decide.py / baseline.py

For EACH subsystem separately it tries every combination of:
    window      seconds averaged                      (decide.py SETTINGS)
    margin      T_HIGH = max normal score x margin     (decide.py SETTINGS)
    low         where T_LOW sits between the typical
                normal score (0) and T_HIGH (1)        (decide.py SETTINGS)
    sigma x     MIN_SIGMA of that subsystem's readings
                multiplied by this                     (baseline.py MIN_SIGMA)
trains on the nofaults file, runs detection on the fault file, and scores
it with evaluate.py. Best = highest F1 for that subsystem (fewer FP breaks ties).
The fault labels are used ONLY for scoring, as the brief allows.

FP are split into:
    after fault - within AFTER seconds after a fault of that subsystem ended
                  (the process is still recovering; partly unavoidable)
    in normal   - anywhere else (detector too sensitive)
"""
import itertools
import json
import re
import sys

import baseline as B
from extract import extract_features, extract_faults
from score import z_scores, subsystem_scores, SUBSYSTEMS
from decide import Decider, calibrate, SETTINGS
from evaluate import Scoreboard, fault_subsystems

GRID = {
    "window": [5, 10, 15, 20, 30],
    "margin": [1.1, 1.5, 2.0, 3.0, 5.0],
    "low":    [0.3, 0.5, 0.7, 0.9],
    "sigma":  [1, 3, 10, 20, 50, 100],
}
AFTER = 60          # seconds after a fault that count as "after fault"


def load(path):
    msgs = []
    with open(path) as fh:
        for line in fh:
            if line.strip():
                msgs.append(json.loads(line))
    return msgs


def run_subsystem(sub, cfg, train, test):
    """Train + detect one subsystem with one setting. Returns stats dict."""
    feats = SUBSYSTEMS[sub]
    saved = dict(B.MIN_SIGMA)
    for f in feats:
        B.MIN_SIGMA[f] = saved[f] * cfg["sigma"]
    try:
        base = B.train_baseline(train)
    finally:
        B.MIN_SIGMA.clear()
        B.MIN_SIGMA.update(saved)
    base = {f: base[f] for f in feats}

    normal = [subsystem_scores(z_scores(s, base))[sub] for s in train]
    if len(normal) < cfg["window"]:
        return None
    t_high, t_low = calibrate(normal, window=cfg["window"], margin=cfg["margin"],
                              low=cfg["low"])
    dec = Decider(window=cfg["window"], t_high=t_high, t_low=t_low)

    board = Scoreboard()
    fp_after = fp_normal = 0
    since_fault = 10 ** 9
    for feats_now, mapped in test:
        flag, _ = dec.update(subsystem_scores(z_scores(feats_now, base))[sub])
        if mapped is None:
            continue
        truth = sub in mapped
        since_fault = 0 if truth else since_fault + 1
        board.update(flag, ["fault"] if truth else [])
        if flag and not truth:
            if since_fault <= AFTER:
                fp_after += 1
            else:
                fp_normal += 1
    return {"board": board, "fp_after": fp_after, "fp_normal": fp_normal,
            "t_high": t_high, "t_low": t_low}


def key(stats, has_faults, cfg):
    """Higher is better. Ties go to the LESS sensitive setting (bigger margin,
    longer window), which is safer on new data."""
    b = stats["board"]
    if has_faults:
        return (round(b.f1(), 4), -b.fp, -b.fn, cfg["margin"], cfg["window"])
    # no faults of this kind in the file: avoid FP, and stay conservative
    return (0, -b.fp, 0, cfg["margin"], cfg["window"])


def prepare(path):
    out = []
    for m in load(path):
        f = extract_features(m)
        if f is not None:
            out.append((f, fault_subsystems(extract_faults(m))))
    return out


def describe(stats):
    b = stats["board"]
    return (f"TP={b.tp:4d} FP={b.fp:4d} (after fault {stats['fp_after']}, "
            f"in normal {stats['fp_normal']}) FN={b.fn:4d}  "
            f"precision={b.precision():.3f} recall={b.recall():.3f} F1={b.f1():.3f}")


def apply(best):
    """Write the chosen settings into decide.py and baseline.py."""
    d = open("decide.py").read()
    lines = "\n".join(f'    "{sub}": {" " * (9 - len(sub))}{{"window": {c["window"]}, '
                      f'"margin": {c["margin"]}, "low": {c["low"]}}},'
                      for sub, c in best.items())
    d = re.sub(r"SETTINGS = \{\n.*?\n\}", "SETTINGS = {\n" + lines + "\n}", d, flags=re.S)
    open("decide.py", "w").write(d)

    b = open("baseline.py").read()
    for sub, c in best.items():
        for f in SUBSYSTEMS[sub]:
            new = B.MIN_SIGMA[f] * c["sigma"]
            b = re.sub(rf'("{f}":\s*)[0-9.eE-]+', rf"\g<1>{new:g}", b, count=1)
    open("baseline.py", "w").write(b)
    print("\nWritten to decide.py (SETTINGS) and baseline.py (MIN_SIGMA).")
    print("Now run:  python baseline.py <nofaults file>   to make new thresholds.")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        print(__doc__)
        sys.exit(1)
    check = None
    if "--check" in sys.argv:
        check = sys.argv[sys.argv.index("--check") + 1]
        args = [a for a in args if a != check]
    train = [extract_features(m) for m in load(args[0])
             if extract_features(m) is not None and not extract_faults(m)]
    test = prepare(args[1])
    if not any(m is not None for _, m in test):
        sys.exit("The fault file has no fault labels - can't score it.")
    print(f"Training samples: {len(train)}   test samples: {len(test)}\n")

    best = {}
    for sub in SUBSYSTEMS:
        has_faults = any(m and sub in m for _, m in test)
        current = {**SETTINGS[sub], "low": SETTINGS[sub].get("low", 0.5), "sigma": 1}
        now = run_subsystem(sub, current, train, test)
        results = []
        for w, mg, lo, sg in itertools.product(*GRID.values()):
            cfg = {"window": w, "margin": mg, "low": lo, "sigma": sg}
            stats = run_subsystem(sub, cfg, train, test)
            if stats:
                results.append((key(stats, has_faults, cfg), cfg, stats))
        results.sort(key=lambda r: r[0], reverse=True)
        _, cfg, stats = results[0]
        best[sub] = cfg

        print(f"===== {sub.upper()} =====" + ("" if has_faults else
              "   (no faults of this subsystem in the file - only FP minimised)"))
        print(f"  current : {current}\n            {describe(now)}")
        print(f"  best    : {cfg}\n            {describe(stats)}")
        print("  next best:")
        for _, c, s in results[1:4]:
            print(f"    {c}  F1={s['board'].f1():.3f} FP={s['board'].fp} FN={s['board'].fn}")
        if check:
            chk = prepare(check)
            s = run_subsystem(sub, cfg, train, chk)
            print(f"  check on {check}:\n            {describe(s)}")
        print()

    if "--apply" in sys.argv:
        apply(best)
    else:
        print("Add --apply to write the best settings into the code.")


if __name__ == "__main__":
    main()
