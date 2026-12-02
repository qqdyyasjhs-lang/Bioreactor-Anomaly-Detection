"""
Monitoring core used by gui.py (no GUI code in here).

Detector   - runs steps 2-6 on one message and returns everything the GUI shows:
             the data, a score and an anomaly flag for each subsystem.
LiveSource - gets messages from the MQTT broker (settings in recieve.py).
FileSource - replays a saved .jsonl file (one message per line) for testing.

Both sources put messages into a queue.Queue; the GUI takes them out.
"""
import json
import threading
import time

from baseline import load_baseline, load_thresholds, window_for
from extract import extract_features, extract_faults, extract_setpoints, extract_timestamp
from score import z_scores, subsystem_scores, SUBSYSTEMS, NORMAL_RANGES
from decide import Decider, RangeCheck

NAMES = {"temperature": ("temperature", "°C"), "heater": ("heater power", ""),
         "ph": ("pH", ""), "acid": ("acid pump", ""), "base": ("base pump", ""),
         "rpm": ("rpm", "rpm"), "motor": ("motor power", "")}
from evaluate import Scoreboard, fault_subsystems

# Every anomaly type, grouped under the subsystem it belongs to.
# The first three are the simulator's faults (see the brief); stirring_fault is
# our own catch-all - the simulator never produces a stirring fault.
ANOMALY_TYPES = {
    "heating":  ["therm_voltage_bias", "heater_power_loss"],
    "ph":       ["ph_offset_bias"],
    "stirring": ["stirring_fault"],
}


def metric_texts(b, digits=3):
    """Precision / Recall / F1 as text; "–" where it can't be calculated (0 / 0)."""
    p = f"{b.precision():.{digits}f}" if b.tp + b.fp else "–"
    r = f"{b.recall():.{digits}f}" if b.tp + b.fn else "–"
    f = f"{b.f1():.{digits}f}" if (b.tp + b.fp) and (b.tp + b.fn) else "–"
    return p, r, f


class Detector:
    def __init__(self):
        self.baseline = load_baseline()            # FileNotFoundError if not trained
        self.thresholds = load_thresholds()
        self.deciders = {sub: Decider(window=window_for(self.thresholds, sub),
                                      t_high=self.thresholds[sub]["t_high"],
                                      t_low=self.thresholds[sub]["t_low"])
                         for sub in SUBSYSTEMS}
        self.range_checks = {name: RangeCheck(lo, hi)
                             for name, (lo, hi) in NORMAL_RANGES.items()}
        self.system_board = Scoreboard()
        self.boards = {sub: Scoreboard() for sub in SUBSYSTEMS}
        # per anomaly type: only "caught" (TP) and "missed" (FN) - a false alarm
        # can't be blamed on one type without guessing the fault name
        self.type_boards = {x: Scoreboard() for types in ANOMALY_TYPES.values() for x in types}
        self.count = 0

    def process(self, msg):
        """One message -> result dict, or None if a field is missing."""
        f = extract_features(msg)
        if f is None:
            return None
        self.count += 1
        z = z_scores(f, self.baseline)
        sub_S = subsystem_scores(z)

        # fixed-range checks (e.g. temperature 25-30 C, on the 10-s average)
        ranges = {name: rc.update(f[name]) for name, rc in self.range_checks.items()}

        flags, scores, worst, reasons = {}, {}, {}, {}
        for sub, feats in SUBSYSTEMS.items():
            stat_flag, scores[sub] = self.deciders[sub].update(sub_S[sub])
            scored = [n for n in feats if n in z]
            worst[sub] = max(scored, key=lambda n: abs(z[n])) if scored else None
            bad_range = [n for n in feats if n in ranges and ranges[n][0]]
            flags[sub] = stat_flag or bool(bad_range)
            if bad_range:
                n = bad_range[0]
                lo, hi = NORMAL_RANGES[n]
                avg = ranges[n][1]
                name, unit = NAMES[n]
                reasons[sub] = (f"{name} {avg:.2f} {unit} {'above' if avg > hi else 'below'} "
                                f"normal range {lo:g}-{hi:g} {unit}")
            elif stat_flag and worst[sub]:
                reasons[sub] = (f"{NAMES[worst[sub]][0]} {z[worst[sub]]:+.1f} σ "
                                f"from normal")
            else:
                reasons[sub] = ""
        system = any(flags.values())

        faults = extract_faults(msg)               # labels - scoring ONLY
        result = self.system_board.update(system, faults)
        mapped = fault_subsystems(faults)
        if mapped is not None:
            for sub in SUBSYSTEMS:
                self.boards[sub].update(flags[sub], ["fault"] if sub in mapped else [])
            for sub, types in ANOMALY_TYPES.items():
                for x in types:
                    if x in faults:                        # this type really active
                        self.type_boards[x].update(flags[sub], ["fault"])

        return {"n": self.count, "time": extract_timestamp(msg),
                "features": f, "setpoints": extract_setpoints(msg) or {},
                "z": z, "scores": scores, "flags": flags, "worst": worst,
                "reasons": reasons, "ranges": ranges,
                "system": system, "faults": faults, "result": result}


class LiveSource:
    """Receive from MQTT in a background thread."""
    def __init__(self, stream, out_queue):
        self.stream, self.q = stream, out_queue
        self.client = None

    def start(self):
        from recieve import connect, BROKER        # needs paho-mqtt
        self.broker = BROKER
        self.client = connect(self.stream, self.q.put)   # may raise OSError
        self.client.loop_start()                   # paho runs its own thread

    def stop(self):
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()
            self.client = None


class FileSource:
    """Replay a .jsonl file at `speed` messages per second."""
    def __init__(self, path, out_queue, speed=10):
        self.path, self.q, self.speed = path, out_queue, speed
        self._stop = threading.Event()
        self.done = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        with open(self.path) as fh:
            for line in fh:
                if self._stop.is_set():
                    break
                if line.strip():
                    try:
                        self.q.put(json.loads(line))
                    except json.JSONDecodeError:
                        continue
                    time.sleep(1 / self.speed)
        self.done = True

    def stop(self):
        self._stop.set()
