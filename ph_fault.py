"""
pH subsystem: ph_offset_bias detector (works for offsets in EITHER direction).

The fault adds an offset to the pH electrode signal. From the recorded data:
  - when the fault STARTS, the reading suddenly jumps far from the set-point
    (in our recordings always down, to about 0.8-4.0; normal data stays within
    about -0.3 / +0.8 of the set-point);
  - the controller then pulls the reading back to the set-point within a few
    seconds, so DURING the fault the data looks normal;
  - when the fault ENDS, the reading jumps far the OTHER way (to about 8.5-9.2
    after a downward offset) before the controller pulls it back again.
So: the alarm starts at a big SUDDEN jump away from the set-point (either
direction) - slow drifts (e.g. pH pulled along by a temperature change) don't count -
remembers that direction, and stops at the big jump the other way.
Right after an alarm ends, the rebound in the other direction must not start a
new alarm, so starts in that direction are blocked until the reading has been
back near the set-point for RESET_SEC seconds. A safety limit (MAX_ON) ends an alarm that never sees its end jump.
 A pH set-point change holds the current flag unchanged for SETPOINT_GRACE_SEC
 seconds so controller/set-point transitions are not mistaken for sensor jumps.

Only data from the stream is used; never the fault labels.
"""

from collections import deque

# --- manual settings (tuned on the recorded real streams) ---
START = 1.5     # reading this far from the set-point (either way) = fault starts
END = 1.5       # reading this far the OTHER way = fault ends
JUMP = 1.5      # ...and it must be a sudden jump: change of at least this within 2 s
RESET = 0.5     # after an alarm, back within this of the set-point...
RESET_SEC = 30  # ...for this many seconds = rebound over
MAX_ON = 180    # seconds; end the alarm after this long without an end jump
SETPOINT_GRACE_SEC = 5  # hold the flag unchanged after a pH set-point change


class PhOffsetDetector:
    def __init__(self, baseline):
        self.mu = baseline["ph"]["mu"]          # used if no set-point is sent
        self.previous_sp = self.mu
        self.on = False
        self.sign = 0          # direction of the current fault: -1 down, +1 up
        self.blocked = 0       # direction not allowed to start (rebound), 0 = none
        self.on_for = 0
        self.near = 0          # seconds the reading has been near the set-point
        self.setpoint_grace = 0
        self.recent = deque(maxlen=3)            # last 3 readings (2-s jump)

    def update(self, f, setpoints):
        """Returns (flag, reason)."""
        sp = setpoints.get("ph", self.mu)

        if sp != self.previous_sp:
            self.previous_sp = sp
            self.setpoint_grace = SETPOINT_GRACE_SEC
            self.recent.clear()

        if self.setpoint_grace > 0:
            reason = (f"pH set-point changed; flag held unchanged "
                      f"for {self.setpoint_grace} s")
            self.setpoint_grace -= 1
            return self.on, reason

        dev = f["ph"] - sp
        self.recent.append(f["ph"])
        jump = self.recent[-1] - self.recent[0]  # change over the last 2 s
        self.near = self.near + 1 if abs(dev) < RESET else 0
        if self.blocked and self.near >= RESET_SEC:
            self.blocked = 0                    # rebound over

        if not self.on:
            d = 1 if dev > 0 else -1
            if abs(dev) > START and abs(jump) > JUMP and (jump > 0) == (d > 0) \
                    and d != self.blocked:
                self.on, self.sign, self.on_for = True, d, 0
        elif self.sign * dev < -END or self.on_for >= MAX_ON:
            self.on = False
            self.blocked = -self.sign           # ignore the rebound the other way

        if self.on:
            self.on_for += 1
        way = "below" if self.sign < 0 else "above"
        reason = (f"pH reading jumped {START:g}+ {way} set-point at the start; "
                  f"waiting for the jump back ({self.on_for} s)") if self.on else ""
        return self.on, reason
