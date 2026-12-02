"""
Step 3 - Baseline: learn what "normal" looks like from the nofaults stream.

For each feature, compute:
    mu    = mean of the normal data
    sigma = standard deviation of the normal data
and save them to baseline.json. It also scores the same normal data and picks
alarm thresholds (T_HIGH / T_LOW, see decide.py) for EACH subsystem
(heating, pH, stirring), saved to thresholds.json.
Detection (steps 4-5) loads both files later.

Fixed normal ranges (NORMAL_RANGES in score.py, e.g. temperature 25-30 C)
are not learned: samples outside them are left out of the training data.

Run ONE of these:
    python baseline.py                      # live: collect from MQTT nofaults stream
    python baseline.py nofaults.jsonl       # offline: from a saved file
                                            # (one JSON message per line)
"""
import json
import os
import statistics
import sys

from extract import extract_features, extract_faults
from score import out_of_range, NORMAL_RANGES

N_TRAIN = 1800                   # samples to collect (1800 s = 30 min at 1 msg/s)
HERE = os.path.dirname(os.path.abspath(__file__))   # project folder, so it runs from anywhere
BASELINE_FILE = os.path.join(HERE, "baseline.json")
THRESHOLDS_FILE = os.path.join(HERE, "thresholds.json")

# Smallest sigma allowed per feature. Without this, a feature that barely
# changes in normal data (e.g. acid pump ~0, or a quantised sensor) gets a
# tiny or zero sigma, and z = (x - mu) / sigma explodes on any small wobble.
MIN_SIGMA = {
    "temperature": 0.01,   # deg C
    "ph":          0.02,   # pH probe noise/drift is at least ~0.02
    "rpm":         0.1,
    "heater":      0.001,  # duty cycles are 0..1
    "motor":       0.001,
    "acid":        0.001,
    "base":        0.001,
}


def train_baseline(samples):
    """samples: list of feature dicts from extract_features().
    Returns {feature: {"mu": .., "sigma": ..}}."""
    if len(samples) < 2:
        raise ValueError("Need at least 2 samples to compute a standard deviation")

    baseline = {}
    for name in samples[0]:
        values = [s[name] for s in samples]
        mu = statistics.mean(values)
        sigma = statistics.stdev(values)
        sigma = max(sigma, MIN_SIGMA.get(name, 1e-6))   # apply the floor
        baseline[name] = {"mu": mu, "sigma": sigma}
    return baseline


def save_baseline(baseline, path=BASELINE_FILE):
    with open(path, "w") as f:
        json.dump(baseline, f, indent=2)


def load_baseline(path=BASELINE_FILE):
    """Used by the detector at the start of a detection run."""
    with open(path) as f:
        return json.load(f)


def save_thresholds(thresholds, path=THRESHOLDS_FILE):
    """thresholds: {subsystem: {"t_high": .., "t_low": ..}}"""
    with open(path, "w") as f:
        json.dump(thresholds, f, indent=2)


def load_thresholds(path=THRESHOLDS_FILE):
    """Returns {subsystem: {"t_high": .., "t_low": ..}}.
    Falls back to defaults if thresholds.json hasn't been made yet."""
    from score import SUBSYSTEMS
    try:
        with open(path) as f:
            t = json.load(f)
        if all(sub in t for sub in SUBSYSTEMS):
            return t
        print(f"{path} is from an older version - using default thresholds")
    except FileNotFoundError:
        print(f"No {path} yet - using default thresholds")
    return {sub: {"t_high": 3.0, "t_low": 2.5} for sub in SUBSYSTEMS}


def window_for(thresholds, sub):
    """Window length for a subsystem's Decider: the one used in training,
    or the current SETTINGS if thresholds.json is from an older version."""
    from decide import SETTINGS
    return thresholds[sub].get("window", SETTINGS[sub]["window"])


def print_baseline(baseline, n):
    print(f"\nBaseline from {n} samples:")
    for name, b in baseline.items():
        print(f"  {name:12s} mu = {b['mu']:10.5f}   sigma = {b['sigma']:.5f}")


def finish(samples):
    """Compute, show and save the baseline, then calibrate one pair of
    thresholds per subsystem from the same normal data."""
    from score import z_scores, subsystem_scores, SUBSYSTEMS
    from decide import calibrate, WINDOW, SETTINGS

    baseline = train_baseline(samples)
    print_baseline(baseline, len(samples))
    save_baseline(baseline)
    print(f"Saved to {BASELINE_FILE}")

    if len(samples) < WINDOW:
        print(f"Too few samples to calibrate thresholds (need {WINDOW}); "
              f"defaults will be used")
        return

    # Score the normal data per subsystem -> T_HIGH / T_LOW for each
    normal = {sub: [] for sub in SUBSYSTEMS}
    for s in samples:
        for sub, S in subsystem_scores(z_scores(s, baseline)).items():
            normal[sub].append(S)
    thresholds = {}
    print("\nThresholds per subsystem:")
    for sub, scores in normal.items():
        cfg = SETTINGS[sub]
        if len(scores) < cfg["window"]:
            print(f"  {sub:9s} too few samples for a {cfg['window']} s window - defaults used")
            thresholds[sub] = {"t_high": 3.0, "t_low": 2.5, "window": cfg["window"]}
            continue
        t_high, t_low = calibrate(scores, window=cfg["window"], margin=cfg["margin"],
                                  low=cfg.get("low", 0.5))
        thresholds[sub] = {"t_high": t_high, "t_low": t_low, "window": cfg["window"]}
        print(f"  {sub:9s} T_HIGH = {t_high:.2f}   T_LOW = {t_low:.2f}   "
              f"(window {cfg['window']} s, margin x{cfg['margin']})")
    save_thresholds(thresholds)
    print(f"Saved to {THRESHOLDS_FILE}")


# ---------- Option A: offline, from a saved file ----------
def train_from_file(path):
    samples = []
    skipped = 0
    with open(path) as f:
        for line in f:
            if not line.strip():
                continue
            msg = json.loads(line)
            feats = extract_features(msg)
            if feats is None or extract_faults(msg):   # normal data only
                continue
            if out_of_range(feats):                      # outside the fixed range
                skipped += 1
                continue
            samples.append(feats)
    if skipped:
        print(f"Skipped {skipped} samples outside the normal ranges {NORMAL_RANGES}")
    finish(samples)


# ---------- Option B: live, from the MQTT nofaults stream ----------
def train_live():
    from recieve import connect      # imported here so offline mode works without paho
    samples = []

    def handle_message(msg):
        feats = extract_features(msg)
        if feats is None:
            print("Skipped: missing field. Keys in message:", list(msg.keys()))
            return
        if extract_faults(msg):          # should never happen on nofaults, but be safe
            return
        if out_of_range(feats):          # outside the fixed range -> not normal
            print("Skipped: outside normal range", out_of_range(feats))
            return
        samples.append(feats)
        if len(samples) % 30 == 0:
            print(f"  collected {len(samples)}/{N_TRAIN}")
        if len(samples) >= N_TRAIN:
            client.disconnect()          # stop collecting -> loop_forever() returns

    client = connect("nofaults", handle_message)
    print(f"Collecting {N_TRAIN} normal samples (~{N_TRAIN // 60} min)...")
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        print("\nStopped early - using what was collected so far")
    finish(samples)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        train_from_file(sys.argv[1])
    else:
        train_live()
