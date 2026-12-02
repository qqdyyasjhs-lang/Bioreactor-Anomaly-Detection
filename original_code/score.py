"""
Step 4 - Anomaly score.

For each feature:   z = (x - mu) / sigma          (how many sigmas from normal)
Combined score:     S = sqrt(z1^2 + z2^2 + ... )  (overall distance from normal)

Input:  features from extract_features()   e.g. {"temperature": 35.1, "heater": 0.52, ...}
        baseline from load_baseline()       e.g. {"temperature": {"mu": 35.0, "sigma": 0.05}, ...}
Output: S (one number), plus the z of each feature (to see WHICH one is unusual)

Note: S is never negative. On normal data it is usually around sqrt(number of
features) (~2.6 for 7 features); a fault pushes it much higher.
"""
import math


def z_scores(features, baseline):
    """{feature: z}. Only features that are in the baseline are scored."""
    z = {}
    for name, b in baseline.items():
        if name in features:
            z[name] = (features[name] - b["mu"]) / b["sigma"]
    return z


def combined_score(z):
    """S = sqrt(sum of z^2). One number for the whole system."""
    return math.sqrt(sum(v * v for v in z.values()))


def score(features, baseline):
    """Convenience: returns (S, z_dict, worst_feature).
    worst_feature = the feature with the largest |z| - useful for printing,
    and later for guessing which fault it is (e.g. 'heater' or 'acid')."""
    z = z_scores(features, baseline)
    S = combined_score(z)
    worst = max(z, key=lambda name: abs(z[name])) if z else None
    return S, z, worst


# ---------- quick test ----------
if __name__ == "__main__":
    baseline = {
        "temperature": {"mu": 35.0, "sigma": 0.05},
        "ph":          {"mu": 6.9,  "sigma": 0.01},
        "rpm":         {"mu": 300., "sigma": 1.5},
        "heater":      {"mu": 0.40, "sigma": 0.02},
        "motor":       {"mu": 0.32, "sigma": 0.01},
        "acid":        {"mu": 0.005, "sigma": 0.001},
        "base":        {"mu": 0.001, "sigma": 0.001},
    }

    normal = {"temperature": 35.03, "ph": 6.91, "rpm": 298.9,
              "heater": 0.41, "motor": 0.32, "acid": 0.006, "base": 0.001}
    S, z, worst = score(normal, baseline)
    print(f"normal:  S = {S:5.2f}   worst = {worst} (z = {z[worst]:+.2f})")

    # thermistor bias: PID has pulled temperature back, but heater works harder
    fault = dict(normal, heater=0.50)
    S, z, worst = score(fault, baseline)
    print(f"fault:   S = {S:5.2f}   worst = {worst} (z = {z[worst]:+.2f})")
    print("z per feature:", {k: round(v, 2) for k, v in z.items()})
