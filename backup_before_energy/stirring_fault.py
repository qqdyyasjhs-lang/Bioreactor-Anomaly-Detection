"""
Stirring subsystem: stirring_fault detector (set-point robust).

Old method: z-scores of rpm and motor power against FIXED normal values learned
from nofaults (about 1000 rpm, 85 % motor). When the rpm set-point changes
(variable_setpoints stream), rpm and motor power move away from those fixed
values and the detector alarms all the time.

New method: compare the rpm with the CURRENT set-point (sent in every message).
  error      = rpm - rpm set-point
  mean error = average error over the last WINDOW seconds (noise averages out)
  alarm      = |mean error| > LIMIT_RPM
LIMIT_RPM = 20 rpm is the project's control requirement ("within 20 RPM of the
set-point"); normal data stays well inside it (rpm sigma about 5 rpm).
Motor power is not used: how much power is needed depends on the set-point,
and nofaults only shows one set-point, so there is no "normal" to compare with.

After a set-point change the motor needs time to reach the new speed, so the
check is paused until the rpm first gets back within LIMIT_RPM of the new
set-point, or SETTLE_MAX seconds have passed - whichever comes first.

Only data from the stream is used; never the fault labels.
"""
from collections import deque

# --- manual settings ---
WINDOW = 10        # seconds averaged
LIMIT_RPM = 20.0   # alarm when the mean rpm error is bigger than this
SETTLE_MAX = 120   # longest pause after a set-point change (seconds)


class StirringDetector:
    def __init__(self, baseline):
        self.mu = baseline["rpm"]["mu"]          # used if no set-point is sent
        self.errors = deque(maxlen=WINDOW)
        self.last_sp = None
        self.settling = 0                        # seconds of pause left

    def update(self, f, setpoints):
        """Returns (flag, reason, mean_error)."""
        sp = setpoints.get("rpm", self.mu)
        if self.last_sp is not None and sp != self.last_sp:
            self.settling = SETTLE_MAX           # set-point changed: pause
            self.errors.clear()
        self.last_sp = sp

        error = f["rpm"] - sp
        self.errors.append(error)
        mean_err = sum(self.errors) / len(self.errors)

        if self.settling:
            if abs(error) <= LIMIT_RPM:          # reached the new set-point:
                self.settling = 0                # start a fresh average from here
                self.errors.clear()
                self.errors.append(error)
            else:
                self.settling -= 1
                return False, "", mean_err

        flag = len(self.errors) == WINDOW and abs(mean_err) > LIMIT_RPM
        reason = (f"rpm {mean_err:+.1f} from set-point {sp:g} "
                  f"(limit ±{LIMIT_RPM:g}, {WINDOW}-s average)") if flag else ""
        return flag, reason, mean_err
