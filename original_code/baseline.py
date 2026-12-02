"""
Step 3 - Baseline: learn what "normal" looks like from the nofaults stream.

For each feature, compute:
    mu    = mean of the normal data
    sigma = standard deviation of the normal data
and save them to baseline.json. Detection (steps 4-5) loads this file later.

Run ONE of these:
    python baseline.py                      # live: collect from MQTT nofaults stream
    python baseline.py nofaults.jsonl       # offline: from a saved file
                                            # (one JSON message per line)
"""
import json
import statistics
import sys

from features import extract_features, extract_faults

N_TRAIN = 900                    # samples to collect (900 s = 15 min at 1 msg/s)
BASELINE_FILE = "baseline.json"

# Smallest sigma allowed per feature. Without this, a feature that barely
# changes in normal data (e.g. acid pump ~0, or a quantised sensor) gets a
# tiny or zero sigma, and z = (x - mu) / sigma explodes on any small wobble.
MIN_SIGMA = {
    "temperature": 0.01,   # deg C
    "ph":          0.001,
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


def print_baseline(baseline, n):
    print(f"\nBaseline from {n} samples:")
    for name, b in baseline.items():
        print(f"  {name:12s} mu = {b['mu']:10.5f}   sigma = {b['sigma']:.5f}")


def finish(samples):
    """Compute, show and save the baseline."""
    baseline = train_baseline(samples)
    print_baseline(baseline, len(samples))
    save_baseline(baseline)
    print(f"Saved to {BASELINE_FILE}")


# ---------- Option A: offline, from a saved file ----------
def train_from_file(path):
    samples = []
    with open(path) as f:
        for line in f:
            if not line.strip():
                continue
            msg = json.loads(line)
            feats = extract_features(msg)
            if feats is not None and not extract_faults(msg):   # normal data only
                samples.append(feats)
    finish(samples)


# ---------- Option B: live, from the MQTT nofaults stream ----------
def train_live():
    from receive import connect      # imported here so offline mode works without paho
    samples = []

    def handle_message(msg):
        feats = extract_features(msg)
        if feats is None:
            print("Skipped: missing field. Keys in message:", list(msg.keys()))
            return
        if extract_faults(msg):          # should never happen on nofaults, but be safe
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
