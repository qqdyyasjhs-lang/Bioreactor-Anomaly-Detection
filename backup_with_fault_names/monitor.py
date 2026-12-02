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
from identify import FaultNamer, FAULT_NAMES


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
        self.namer = FaultNamer()
        self.name_boards = {name: Scoreboard() for name in FAULT_NAMES}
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

        # name the fault(s) from the data only; score names against labels
        names = self.namer.update(z, flags)
        guessed = set(names.values())
        if faults is not None:
            for name, board in self.name_boards.items():
                board.update(name in guessed, [name] if name in faults else [])

        return {"n": self.count, "time": extract_timestamp(msg), "names": names,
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
