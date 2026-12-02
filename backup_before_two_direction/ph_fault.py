"""
pH subsystem: ph_offset_bias detector.

Found from the recorded simulator data:
  - when the fault STARTS, the pH reading suddenly drops far below the
    set-point (to about 0.8-4.0; normal data never goes below ~4.7) and the
    base pump surges;
  - the controller then pulls the reading back to the set-point within a few
    seconds, so DURING the fault the data looks normal;
  - when the fault ENDS, the reading suddenly jumps far above the set-point
    (to about 8.5-9.2; normal data never goes above ~5.8) and the acid pump surges.
So: alarm starts at the big drop and stays on until the big jump back up.
A safety limit (MAX_ON) switches it off if the end jump is never seen.

Only data from the stream is used; never the fault labels.
"""

# --- manual settings (tuned on the recorded real streams) ---
DROP = 1.0      # pH this far BELOW the set-point = fault starts
RISE = 1.5      # pH this far ABOVE the set-point = fault ends
MAX_ON = 180    # seconds; switch the alarm off after this long without an end jump


class PhOffsetDetector:
    def __init__(self, baseline):
        self.mu = baseline["ph"]["mu"]          # used if no set-point is sent
        self.on = False
        self.on_for = 0

    def update(self, f, setpoints):
        """Returns (flag, reason)."""
        sp = setpoints.get("ph", self.mu)
        dev = f["ph"] - sp
        if not self.on and dev < -DROP:
            self.on, self.on_for = True, 0
        elif self.on and (dev > RISE or self.on_for >= MAX_ON):
            self.on = False
        if self.on:
            self.on_for += 1
        reason = (f"pH reading dropped {-dev:.2f} below set-point at the start; "
                  f"waiting for the jump back ({self.on_for} s)") if self.on else ""
        return self.on, reason
