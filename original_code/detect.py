"""
Detection run - steps 1 to 6 together.

Train first (once):   python baseline.py
Then run:             python detect.py single_fault        # live from MQTT
                      python detect.py three_faults
                      python detect.py saved_data.jsonl    # offline from a file
Press Ctrl+C to stop; the final TP/TN/FP/FN and precision/recall/F1 are printed.
"""
import json
import sys

from baseline import load_baseline, load_thresholds
from features import extract_features, extract_faults
from score import score
from decide import Decider
from evaluate import Scoreboard

# Load what training produced (mu/sigma and thresholds)
baseline = load_baseline()
t_high, t_low = load_thresholds()
decider = Decider(t_high=t_high, t_low=t_low)
scoreboard = Scoreboard()
print(f"Loaded baseline ({len(baseline)} features), "
      f"T_HIGH={t_high:.2f}, T_LOW={t_low:.2f}")


def handle_message(msg):
    """Called for every message (live or from a file)."""
    feats = extract_features(msg)                 # step 2
    if feats is None:
        print("Skipped: missing field")
        return
    S, z, worst = score(feats, baseline)          # step 4
    flag, S_avg = decider.update(S)               # step 5
    faults = extract_faults(msg)                  # labels - scoring ONLY
    result = scoreboard.update(flag, faults)      # step 6

    status = "ANOMALY" if flag else "ok     "
    print(f"{status} S={S:5.2f} S_avg={S_avg:5.2f} worst={worst:<11s} "
          f"| labels={faults} -> {result} | {scoreboard.line()}")


def run_file(path):
    with open(path) as f:
        for line in f:
            if line.strip():
                handle_message(json.loads(line))


def run_live(stream):
    from receive import connect                   # step 1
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
    print("\n===== Final result =====")
    print(scoreboard.report())