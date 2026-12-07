"""
Monitoring core used by gui.py and detect.py (no GUI code in here).

Detector   - runs every detector on one message and returns everything shown:
             the data, and an anomaly flag for EACH ANOMALY TYPE and subsystem.
LiveSource - gets messages from the MQTT broker (settings in recieve.py).
FileSource - replays a saved .jsonl file (one message per line) for testing.

Anomaly types and how each one is detected (each has its own flag):
  Heating   therm_voltage_bias  temperature reading jumps far from set-point  (heating_faults.py)
            heater_power_loss   heater gives too little heat (heater_energy_Wh) for its power
  pH        ph_offset_bias      pH reading jumps far from set-point, ends with a jump back (ph_fault.py)
Only these three - they are the simulator's faults. Stirring is not monitored.
A subsystem is ANOMALY if any of its anomaly types is; the system if any subsystem is.
"""
import json
import threading
import time

from baseline import load_baseline, load_thresholds, window_for
from extract import (extract_features, extract_faults, extract_setpoints, extract_timestamp,
                     extract_energy, extract_dosages)
from score import z_scores, subsystem_scores
from decide import Decider
from evaluate import Scoreboard
from heating_faults import HeatingDetectors
from ph_fault import PhOffsetDetector

NAMES = {"temperature": ("temperature", "°C"), "heater": ("heater power", ""),
         "ph": ("pH", ""), "acid": ("acid pump", ""), "base": ("base pump", ""),
         "rpm": ("rpm", "rpm"), "motor": ("motor power", "")}

# Every anomaly type, grouped under the subsystem it belongs to:
# the simulator's three faults (see the brief).
ANOMALY_TYPES = {
    "heating":  ["therm_voltage_bias", "heater_power_loss"],
    "ph":       ["ph_offset_bias"],
}
SUBSYSTEMS = list(ANOMALY_TYPES)             # the subsystems we monitor: heating, ph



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

        self.heating = HeatingDetectors(self.baseline)
        self.ph = PhOffsetDetector(self.baseline)
        self.system_board = Scoreboard()
        self.boards = {sub: Scoreboard() for sub in SUBSYSTEMS}
        # every anomaly type has its OWN flag, so it gets a full TP/TN/FP/FN:
        #   TP its fault active + its alarm on      FP its alarm on, its fault not active
        #   FN its fault active + its alarm off     TN neither
        self.type_boards = {x: Scoreboard() for types in ANOMALY_TYPES.values() for x in types}
        self.count = 0

    def process(self, msg):
        """One message -> result dict, or None if a field is missing."""
        f = extract_features(msg)
        if f is None:
            return None
        self.count += 1
        f["energy"] = extract_energy(msg)          # heater_energy_Wh (heater_power_loss)
        dosages = extract_dosages(msg)
        f["acid_dose"] = dosages["acid"] if dosages else None
        f["base_dose"] = dosages["base"] if dosages else None
        setpoints = extract_setpoints(msg) or {}
        z = z_scores(f, self.baseline)
        sub_S = subsystem_scores(z)

        type_flags, type_reasons, scores = {}, {}, {}
        # heating: one detector per fault type
        hf, hr, hinfo = self.heating.update(f, setpoints)
        type_flags.update(hf)
        type_reasons.update(hr)
        scores["heating"] = -hinfo["dev"]                # C below set-point (for display)
        f["heater_output"] = hinfo["output"]             # heat given vs normal (1.0 = healthy)

        # pH: ph_offset_bias detector
        type_flags["ph_offset_bias"], type_reasons["ph_offset_bias"] = self.ph.update(f, setpoints)
        scores["ph"] = f["ph"] - setpoints.get("ph", self.baseline["ph"]["mu"])

        flags, reasons, names = {}, {}, {}
        for sub, types in ANOMALY_TYPES.items():
            active = [x for x in types if type_flags[x]]
            flags[sub] = bool(active)
            reasons[sub] = "; ".join(type_reasons[x] for x in active)
            if active:
                names[sub] = ", ".join(active)
        system = any(flags.values())

        faults = extract_faults(msg)               # labels - scoring ONLY
        result = self.system_board.update(system, faults)
        if faults is not None:
            for sub, types in ANOMALY_TYPES.items():
                self.boards[sub].update(flags[sub],
                                        ["fault"] if any(x in faults for x in types) else [])
                for x in types:
                    self.type_boards[x].update(type_flags[x], ["fault"] if x in faults else [])

        return {"n": self.count, "time": extract_timestamp(msg),
                "features": f, "setpoints": setpoints, "z": z, "scores": scores,
                "flags": flags, "type_flags": type_flags, "names": names,
                "reasons": reasons, "type_reasons": type_reasons,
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
