"""
Detection run - steps 1 to 6 together, separately for each subsystem.

Train first (once):   python baseline.py
Then run:             python detect.py single_fault        # live from MQTT
                      python detect.py three_faults
                      python detect.py saved_data.jsonl    # offline from a file
Press Ctrl+C to stop; the final scoreboards are printed.

Every second it prints, for HEATING, PH and STIRRING:
    the data (sensor reading + actuator duty) and ok / ANOMALY
plus SYSTEM = ANOMALY if any subsystem is anomalous.
A subsystem is ANOMALY if its readings are statistically unusual OR a reading
with a fixed range (NORMAL_RANGES in score.py, e.g. temperature 25-30 C)
is outside it.
Every line is also saved to results.csv.
"""
import csv
import json
import sys

from baseline import load_baseline, load_thresholds, window_for
from extract import extract_features, extract_faults, extract_timestamp
from score import z_scores, subsystem_scores, SUBSYSTEMS, NORMAL_RANGES
from decide import Decider, RangeCheck
from evaluate import Scoreboard, fault_subsystems
from monitor import ANOMALY_TYPES, metric_texts

RESULTS_FILE = "results.csv"

# Load what training produced (mu/sigma and per-subsystem thresholds)
baseline = load_baseline()
thresholds = load_thresholds()
deciders = {sub: Decider(window=window_for(thresholds, sub),
                         t_high=thresholds[sub]["t_high"],
                         t_low=thresholds[sub]["t_low"]) for sub in SUBSYSTEMS}
system_board = Scoreboard()                       # whole bioreactor
boards = {sub: Scoreboard() for sub in SUBSYSTEMS}  # one per subsystem
type_boards = {x: Scoreboard() for types in ANOMALY_TYPES.values() for x in types}
range_checks = {name: RangeCheck(lo, hi) for name, (lo, hi) in NORMAL_RANGES.items()}

print(f"Loaded baseline ({len(baseline)} features)")
for sub, t in thresholds.items():
    print(f"  {sub:9s} T_HIGH={t['t_high']:.2f}  T_LOW={t['t_low']:.2f}")

# CSV: one row per second, data + flag for each subsystem
csv_file = open(RESULTS_FILE, "w", newline="")
writer = csv.writer(csv_file)
writer.writerow(["time",
                 "temperature_C", "heater_pwm", "heating_score", "heating_anomaly",
                 "pH", "acid_pwm", "base_pwm", "ph_score", "ph_anomaly",
                 "rpm", "motor_pwm", "stirring_score", "stirring_anomaly",
                 "system_anomaly", "fault_labels"])


def tag(flag):
    return "ANOMALY" if flag else "ok     "


def handle_message(msg):
    """Called for every message (live or from a file)."""
    f = extract_features(msg)                     # step 2
    if f is None:
        print("Skipped: missing field")
        return

    # step 4: one score per subsystem
    sub_S = subsystem_scores(z_scores(f, baseline))

    # fixed-range checks, e.g. temperature 25-30 C (on the 10-s average)
    out = {name: rc.update(f[name])[0] for name, rc in range_checks.items()}

    # step 5: one flag per subsystem (statistical anomaly OR out of range)
    flags, avgs = {}, {}
    for sub, feats in SUBSYSTEMS.items():
        flags[sub], avgs[sub] = deciders[sub].update(sub_S[sub])
        if any(out.get(n) for n in feats):
            flags[sub] = True
    system = any(flags.values())

    # step 6: labels - scoring ONLY, never used by the detector
    faults = extract_faults(msg)
    result = system_board.update(system, faults)
    mapped = fault_subsystems(faults)
    if mapped is not None:
        for sub in SUBSYSTEMS:
            boards[sub].update(flags[sub], ["fault"] if sub in mapped else [])
        for sub, types in ANOMALY_TYPES.items():
            for x in types:
                if x in faults:                            # this type really active
                    type_boards[x].update(flags[sub], ["fault"])

    print(f"HEATING {f['temperature']:6.2f}C heater {f['heater']:.2f} {tag(flags['heating'])}"
          f"| PH {f['ph']:5.3f} acid {f['acid']:.3f} base {f['base']:.3f} {tag(flags['ph'])}"
          f"| STIRRING {f['rpm']:6.1f}rpm motor {f['motor']:.2f} {tag(flags['stirring'])}"
          f"| SYSTEM {tag(system)}| labels={faults} -> {result}")

    writer.writerow([extract_timestamp(msg),
                     f["temperature"], f["heater"], round(avgs["heating"], 3), flags["heating"],
                     f["ph"], f["acid"], f["base"], round(avgs["ph"], 3), flags["ph"],
                     f["rpm"], f["motor"], round(avgs["stirring"], 3), flags["stirring"],
                     system, ";".join(faults) if faults else ""])


def run_file(path):
    with open(path) as fh:
        for line in fh:
            if line.strip():
                handle_message(json.loads(line))


def run_live(stream):
    from recieve import connect                   # step 1
    client = connect(stream, handle_message)
    client.loop_forever()


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else "single_fault"
    try:
        if source.endswith(".jsonl"):
            run_file(source)
        else:
            run_live(source)
    except KeyboardInterrupt:
        pass
    csv_file.close()
    head = (f"{'Subsystem / anomaly type':28s}{'TP':>6s}{'TN':>7s}{'FP':>7s}{'FN':>7s}"
            f"{'Precision':>11s}{'Recall':>8s}{'F1':>7s}")
    print("\n" + head)
    print("-" * len(head))

    def line(label, b, full=True):
        p, r, f1 = metric_texts(b)
        if full:
            print(f"{label:28s}{b.tp:6d}{b.tn:7d}{b.fp:7d}{b.fn:7d}{p:>11s}{r:>8s}{f1:>7s}")
        else:                                  # anomaly type: caught / missed only
            print(f"{label:28s}{b.tp:6d}{'–':>7s}{'–':>7s}{b.fn:7d}{'–':>11s}{r:>8s}{'–':>7s}")

    line("System (any anomaly)", system_board)
    for sub in SUBSYSTEMS:
        print()
        line(sub.capitalize() if sub != "ph" else "pH", boards[sub])
        for x in ANOMALY_TYPES[sub]:
            line(f"  └ {x}", type_boards[x], full=False)
    print("\n(anomaly-type rows: caught = TP, missed = FN; "
          "stirring_fault never occurs in the simulator)")
    print(f"\nPer-second data and flags saved to {RESULTS_FILE}")
