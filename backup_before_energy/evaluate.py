"""
Step 6 - Evaluate: compare the detector's flag with the true fault labels.

For every message:
    flag ON  + fault active  -> TP (true positive:  caught a real fault)
    flag OFF + no fault      -> TN (true negative:  correctly quiet)
    flag ON  + no fault      -> FP (false positive: false alarm)
    flag OFF + fault active  -> FN (false negative: missed a fault)

Then:
    precision = TP / (TP + FP)   of all alarms, how many were real
    recall    = TP / (TP + FN)   of all real faults, how many were caught
    F1        = 2 * precision * recall / (precision + recall)

The labels come from extract_faults() and are used ONLY here, never by the detector.
"""


# Guess which subsystem a fault label belongs to from words in its name.
# CHECK THESE against the real fault names in the simulator's messages
# and edit if needed (a name that matches nothing is printed as a warning).
FAULT_KEYWORDS = {
    "heating":  ("therm", "heat", "temp"),
    "ph":       ("ph", "acid", "base", "pump", "dos"),
    "stirring": ("motor", "rpm", "stir", "hall", "speed"),
}
# The brief's fault names (exact match is used before the keywords above)
KNOWN_FAULTS = {
    "therm_voltage_bias": "heating",
    "heater_power_loss":  "heating",
    "ph_offset_bias":     "ph",
}
_warned = set()


def fault_subsystems(faults):
    """List of active fault names -> set of subsystems they affect.
    Returns None if labels are off, or if a fault name can't be matched
    (then that message isn't used for the per-subsystem scoreboards)."""
    if faults is None:
        return None
    subs = set()
    for name in faults:
        if name in KNOWN_FAULTS:
            subs.add(KNOWN_FAULTS[name])
            continue
        hits = [sub for sub, words in FAULT_KEYWORDS.items()
                if any(w in name.lower() for w in words)]
        if not hits:
            if name not in _warned:
                print(f"WARNING: don't know which subsystem fault '{name}' "
                      f"belongs to - add it to FAULT_KEYWORDS in evaluate.py")
                _warned.add(name)
            return None
        subs.update(hits)
    return subs


class Scoreboard:
    def __init__(self):
        self.tp = self.tn = self.fp = self.fn = 0
        self.unlabelled = 0          # messages with no "faults" field

    def update(self, flag, faults):
        """flag: True/False from decide.py. faults: list from extract_faults(),
        or None if labels are switched off. Returns "TP"/"TN"/"FP"/"FN" or "--"."""
        if faults is None:
            self.unlabelled += 1
            return "--"
        truth = len(faults) > 0
        if flag and truth:
            self.tp += 1
            return "TP"
        if not flag and not truth:
            self.tn += 1
            return "TN"
        if flag and not truth:
            self.fp += 1
            return "FP"
        self.fn += 1
        return "FN"

    def precision(self):
        d = self.tp + self.fp
        return self.tp / d if d else 0.0

    def recall(self):
        d = self.tp + self.fn
        return self.tp / d if d else 0.0

    def f1(self):
        p, r = self.precision(), self.recall()
        return 2 * p * r / (p + r) if (p + r) else 0.0

    def line(self):
        """Short running total for printing every message."""
        return f"TP={self.tp} TN={self.tn} FP={self.fp} FN={self.fn}"

    def report(self):
        """Full summary at the end of a run."""
        total = self.tp + self.tn + self.fp + self.fn
        acc = (self.tp + self.tn) / total if total else 0.0
        text = (f"{self.line()}  (labelled messages: {total})\n"
                f"accuracy  = {acc:.3f}\n"
                f"precision = {self.precision():.3f}\n"
                f"recall    = {self.recall():.3f}\n"
                f"F1        = {self.f1():.3f}")
        if self.unlabelled:
            text += f"\n({self.unlabelled} messages had no labels and were not scored)"
        return text


# ---------- quick test ----------
if __name__ == "__main__":
    sb = Scoreboard()
    for flag, faults in [(False, []), (True, ["heater_fault"]), (True, []),
                         (False, ["ph_bias"]), (True, ["ph_bias"]), (False, None)]:
        print(flag, faults, "->", sb.update(flag, faults))
    print(sb.report())
