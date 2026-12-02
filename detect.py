"""
Detection run without the GUI - uses the same detector as gui.py (monitor.Detector).

Train first (once):   python baseline.py
Then run:             python detect.py single_fault        # live from MQTT
                      python detect.py three_faults
                      python detect.py saved_data.jsonl    # offline from a file
Press Ctrl+C to stop; the scoreboard is printed.

Every second it prints, for HEATING, PH and STIRRING: the data, ok / ANOMALY
and which anomaly type, plus SYSTEM = ANOMALY if any subsystem is anomalous.
Every line is also saved to results.csv.

Scoreboard: each subsystem, with its anomaly types under it. Every anomaly type
has its own detector and flag, so every row has TP, TN, FP, FN, precision,
recall and F1.
"""
import csv
import json
import os
import sys

from monitor import Detector, ANOMALY_TYPES, SUBSYSTEMS, metric_texts

HERE = os.path.dirname(os.path.abspath(__file__))   # project folder, so it runs from anywhere
RESULTS_FILE = os.path.join(HERE, "results.csv")
TITLES = {"heating": "Heating", "ph": "pH"}

det = Detector()
print(f"Loaded baseline ({len(det.baseline)} features)")

csv_file = open(RESULTS_FILE, "w", newline="")
writer = csv.writer(csv_file)
types = [x for sub in SUBSYSTEMS for x in ANOMALY_TYPES[sub]]
writer.writerow(["time", "temperature_C", "heater_pwm", "heater_energy_Wh", "heater_output",
                 "pH", "acid_pwm", "base_pwm"]
                + [f"{sub}_anomaly" for sub in SUBSYSTEMS]
                + [f"{x}" for x in types] + ["system_anomaly", "fault_labels"])


def tag(flag):
    return "ANOMALY" if flag else "ok     "


def handle_message(msg):
    """Called for every message (live or from a file)."""
    r = det.process(msg)
    if r is None:
        print("Skipped: missing field")
        return
    f, flags, names = r["features"], r["flags"], r["names"]

    def part(sub, data):
        fault = f" ({names[sub]})" if sub in names else ""
        return f"{TITLES[sub].upper()} {data} {tag(flags[sub])}{fault}"

    print(" | ".join([
        part("heating", f"{f['temperature']:6.2f}C heater {f['heater']:.2f} output "
                        + (f"{f['heater_output'] * 100:3.0f}%" if f["heater_output"] is not None
                           else " --")),
        part("ph", f"{f['ph']:5.3f} acid {f['acid']:.3f} base {f['base']:.3f}"),
        f"SYSTEM {tag(r['system'])}", f"labels={r['faults']} -> {r['result']}"]))

    writer.writerow([r["time"], f["temperature"], f["heater"], f["energy"], f["heater_output"],
                     f["ph"], f["acid"], f["base"]]
                    + [flags[sub] for sub in SUBSYSTEMS]
                    + [r["type_flags"][x] for x in types]
                    + [r["system"], ";".join(r["faults"]) if r["faults"] else ""])


def print_table():
    head = (f"{'Subsystem / anomaly type':28s}{'TP':>6s}{'TN':>7s}{'FP':>7s}{'FN':>7s}"
            f"{'Precision':>11s}{'Recall':>8s}{'F1':>7s}")
    print("\n" + head)
    print("-" * len(head))

    def line(label, b):
        p, rc, f1 = metric_texts(b)
        print(f"{label:28s}{b.tp:6d}{b.tn:7d}{b.fp:7d}{b.fn:7d}{p:>11s}{rc:>8s}{f1:>7s}")

    line("System (any anomaly)", det.system_board)
    for sub in SUBSYSTEMS:
        print()
        line(TITLES[sub], det.boards[sub])
        for x in ANOMALY_TYPES[sub]:
            line(f"  └ {x}", det.type_boards[x])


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
    print_table()
    print(f"\nPer-second data and flags saved to {RESULTS_FILE}")
