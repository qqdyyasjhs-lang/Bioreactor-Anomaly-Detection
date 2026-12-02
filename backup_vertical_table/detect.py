"""
Detection run without the GUI - same detector as gui.py (monitor.Detector).

Train first (once):   python baseline.py
Then run:             python detect.py single_fault        # live from MQTT
                      python detect.py three_faults
                      python detect.py saved_data.jsonl    # offline from a file
Press Ctrl+C to stop; the scoreboard table is printed.

Every second it prints, for TEMPERATURE, PH and STIRRING: the data, ok / ANOMALY
and the likely fault name, plus SYSTEM = ANOMALY if any subsystem is anomalous.
Every line is also saved to results.csv.

The final scoreboard is ONE vertical table: every anomaly type has its own row
(TP, TN, FP, FN, precision, recall, F1, fault name correct), grouped by
subsystem, with an empty line between groups - the same table as in the GUI.
"""
import csv
import json
import sys

from monitor import Detector, LABELS, table_rows

RESULTS_FILE = "results.csv"

det = Detector()
print(f"Loaded baseline ({len(det.baseline)} features)")
for sub, t in det.thresholds.items():
    print(f"  {LABELS[sub]:11s} T_HIGH={t['t_high']:.2f}  T_LOW={t['t_low']:.2f}")

csv_file = open(RESULTS_FILE, "w", newline="")
writer = csv.writer(csv_file)
writer.writerow(["time",
                 "temperature_C", "heater_pwm", "temperature_score", "temperature_anomaly",
                 "temperature_fault",
                 "pH", "acid_pwm", "base_pwm", "ph_score", "ph_anomaly", "ph_fault",
                 "rpm", "motor_pwm", "stirring_score", "stirring_anomaly", "stirring_fault",
                 "system_anomaly", "fault_labels"])


def tag(flag):
    return "ANOMALY" if flag else "ok     "


def handle_message(msg):
    """Called for every message (live or from a file)."""
    r = det.process(msg)
    if r is None:
        print("Skipped: missing field")
        return
    f, flags, names, avgs = r["features"], r["flags"], r["names"], r["scores"]

    def part(sub, data):
        fault = f" ({names[sub]})" if sub in names else ""
        return f"{LABELS[sub].upper()} {data} {tag(flags[sub])}{fault}"

    print(" | ".join([
        part("heating", f"{f['temperature']:6.2f}C heater {f['heater']:.2f}"),
        part("ph", f"{f['ph']:5.3f} acid {f['acid']:.3f} base {f['base']:.3f}"),
        part("stirring", f"{f['rpm']:6.1f}rpm motor {f['motor']:.2f}"),
        f"SYSTEM {tag(r['system'])}", f"labels={r['faults']} -> {r['result']}"]))

    writer.writerow([r["time"],
                     f["temperature"], f["heater"], round(avgs["heating"], 3), flags["heating"],
                     names.get("heating", ""),
                     f["ph"], f["acid"], f["base"], round(avgs["ph"], 3), flags["ph"],
                     names.get("ph", ""),
                     f["rpm"], f["motor"], round(avgs["stirring"], 3), flags["stirring"],
                     names.get("stirring", ""),
                     r["system"], ";".join(r["faults"]) if r["faults"] else ""])


def print_table():
    head = (f"{'Anomaly':28s}{'TP':>6s}{'TN':>7s}{'FP':>7s}{'FN':>7s}"
            f"{'Precision':>11s}{'Recall':>8s}{'F1':>7s}{'Name correct':>14s}")
    print("\n" + head)
    print("-" * len(head))
    for row in table_rows(det):
        if row is None:
            print()
            continue
        label, b, name, _ = row
        print(f"{label:28s}{b.tp:6d}{b.tn:7d}{b.fp:7d}{b.fn:7d}"
              f"{b.precision():11.2f}{b.recall():8.2f}{b.f1():7.2f}{name:>14s}")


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
