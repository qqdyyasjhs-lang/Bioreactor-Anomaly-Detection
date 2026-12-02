"""
Step 5 - Decide: turn the anomaly score S into a flag (ON = anomaly).

Method (from the lecture: windowed detection + hysteresis):

  1. Window:      keep the last N scores and use their AVERAGE, S_avg.
                  One noisy sample can't trigger the alarm on its own,
                  but a fault that lasts several seconds pushes the average up.

  2. Threshold +  two thresholds instead of one:
     hysteresis     S_avg >= T_HIGH  -> flag ON
                    S_avg <= T_LOW   -> flag OFF
                    in between       -> keep the previous state
                  This stops the flag flickering ON/OFF when S_avg hovers
                  around a single threshold.

Input:  S from score.py, one per message
Output: True (anomaly) / False (normal)
"""
from collections import deque

WINDOW = 10       # samples averaged (10 s at 1 msg/s)
T_HIGH = 3.5      # flag ON  above this (S_avg)
T_LOW = 3.0       # flag OFF below this

# Sensitivity per subsystem (change these, then run baseline.py again):
#   window = seconds averaged before deciding (longer = calmer, slower)
#   margin = T_HIGH = highest normal average x margin (bigger = less sensitive)
#   low    = where T_LOW sits between the normal average (0) and T_HIGH (1);
#            bigger = alarm switches off sooner after a fault (default 0.5)
# tune.py can find good values automatically.
# pH drifts slowly up and down while the pumps correct it, so it gets a
# longer window and a bigger margin than heating and stirring.
SETTINGS = {
    "heating":  {"window": 10, "margin": 1.1},
    "ph":       {"window": 30, "margin": 1.5},
    "stirring": {"window": 10, "margin": 1.1},
}


class Decider:
    def __init__(self, window=WINDOW, t_high=T_HIGH, t_low=T_LOW):
        if t_low >= t_high:
            raise ValueError("t_low must be smaller than t_high")
        self.scores = deque(maxlen=window)   # oldest score drops out automatically
        self.t_high = t_high
        self.t_low = t_low
        self.flag = False

    def update(self, S):
        """Add one score; return (flag, S_avg)."""
        self.scores.append(S)
        S_avg = sum(self.scores) / len(self.scores)

        # Don't decide until the window is full (first few seconds after start)
        if len(self.scores) < self.scores.maxlen:
            return self.flag, S_avg

        if not self.flag and S_avg >= self.t_high:
            self.flag = True          # turn ON
        elif self.flag and S_avg <= self.t_low:
            self.flag = False         # turn OFF
        # otherwise: keep the previous state (hysteresis)
        return self.flag, S_avg


class RangeCheck:
    """Fixed-range check for one feature (e.g. temperature 25-30 C).
    Uses the average of the last `window` readings, so one noisy
    reading at the edge of the range doesn't raise the alarm."""
    def __init__(self, lo, hi, window=WINDOW):
        self.lo, self.hi = lo, hi
        self.values = deque(maxlen=window)

    def update(self, value):
        """Add one reading; return (out_of_range, average)."""
        self.values.append(value)
        avg = sum(self.values) / len(self.values)
        if len(self.values) < self.values.maxlen:
            return False, avg                 # wait until the window is full
        return (avg < self.lo or avg > self.hi), avg


def calibrate(normal_scores, window=WINDOW, margin=1.1, low=0.5):
    """Pick thresholds from S values of NORMAL data (e.g. the nofaults stream).
    T_HIGH = highest windowed average seen on normal data, plus a 10% margin,
    so normal data should (almost) never raise the flag.
    T_LOW  = between the normal average and T_HIGH: low=0.5 is halfway,
             a bigger `low` puts T_LOW closer to T_HIGH (alarm switches off sooner)."""
    window_avgs = []
    buf = deque(maxlen=window)
    for S in normal_scores:
        buf.append(S)
        if len(buf) == window:
            window_avgs.append(sum(buf) / window)
    if not window_avgs:
        raise ValueError(f"Need at least {window} scores to calibrate")
    t_high = max(window_avgs) * margin
    typical = sum(window_avgs) / len(window_avgs)
    t_low = typical + low * (t_high - typical)
    return t_high, t_low


# ---------- quick test with simulated scores ----------
if __name__ == "__main__":
    import math
    import random
    random.seed(1)

    def fake_S(heater_shift=0.0):
        """S for 7 features of pure noise; heater_shift moves one feature."""
        z = [random.gauss(0, 1) for _ in range(7)]
        z[3] += heater_shift
        return math.sqrt(sum(v * v for v in z))

    # Calibrate on 900 normal samples (like 15 min of nofaults)
    t_high, t_low = calibrate([fake_S() for _ in range(900)])
    print(f"calibrated: T_HIGH = {t_high:.2f}, T_LOW = {t_low:.2f}")

    d = Decider(t_high=t_high, t_low=t_low)
    # 300 s normal, 60 s fault (heater 4 sigma high), 140 s normal
    truth = [False] * 300 + [True] * 60 + [False] * 140
    flags = [d.update(fake_S(4.0 if t else 0.0))[0] for t in truth]

    on = flags.index(True) if True in flags else None
    off = next((i for i in range(360, 500) if not flags[i]), None)
    print(f"fault 300-359: flag ON at t={on} (delay {on - 300 if on else '-'} s), "
          f"OFF at t={off} (delay {off - 360 if off else '-'} s)")
    print("false alarms in normal periods:",
          sum(f and not t for f, t in zip(flags, truth)))