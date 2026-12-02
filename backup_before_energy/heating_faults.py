"""
Heating subsystem: one detector per fault type (they replace the single
statistical heating detector, which flagged every recovery period as a fault).

Found from the recorded simulator data:

  therm_voltage_bias  (thermistor VOLTAGE bias)  -> look at the temperature READING
      The reading suddenly JUMPS 3-7 C away from the set-point (in our recordings
      always down) and stays there while the bias lasts. After the fault the
      reading jumps back - often PAST the set-point, because the controller
      really over-heated the water, which then cools slowly.
      So: alarm when the reading jumps (> THERM_JUMP C in 2 s) to more than
      THERM_ON C from the set-point, either direction; clear when it is back
      within THERM_OFF C or past it. The return from over-heating cannot start a
      new alarm (blocked until the reading has stayed near the set-point for
      THERM_RESET_SEC seconds).

  heater_power_loss   (heater POWER loss)        -> look at the heater POWER
      The heater gets weaker. The controller pushes the heater power up, but
      the temperature still falls below the set-point.
      So: alarm when ALL of these hold:
        - temperature below the set-point by more than PL_DROP C
        - temperature falling (slope over PL_TEMP_WINDOW s < 0)
        - heater working harder than normal: heater z > PL_HEATER_Z
          (mu and sigma from baseline.json) OR heater power rising faster
          than PL_HEATER_SLOPE per second over PL_HEATER_WINDOW s
      Recovery after the fault is different: heater high but temperature RISING.

Only data from the stream is used; never the fault labels.
"""
from collections import deque

# --- manual settings (tuned on the recorded real streams) ---
THERM_ON = 2.0          # C below set-point that starts a therm_voltage_bias alarm
THERM_OFF = 0.6         # alarm clears when less than this far from set-point (or past it)
THERM_JUMP = 1.0        # reading must change at least this much within 2 s to START an alarm
THERM_RESET_SEC = 30    # after an alarm, reading near the set-point this long = rebound over
PL_DROP = 0.05          # C below set-point needed for heater_power_loss
PL_TEMP_WINDOW = 5      # seconds used for the temperature slope
PL_HEATER_WINDOW = 10   # seconds used for the heater-power slope
PL_HEATER_SLOPE = 0.002 # heater power rising faster than this (per second) = "working harder"
PL_HEATER_Z = 0.0       # or heater power this many sigmas above normal


class HeatingDetectors:
    def __init__(self, baseline):
        self.mu_t = baseline["temperature"]["mu"]        # used if no set-point is sent
        self.mu_h = baseline["heater"]["mu"]
        self.sd_h = baseline["heater"]["sigma"]
        self.temps = deque(maxlen=PL_TEMP_WINDOW + 1)
        self.recent = deque(maxlen=3)                    # last 3 readings (2-s jump)
        self.sign = 0          # direction of the current therm fault: -1 low, +1 high
        self.blocked = 0       # direction not allowed to start (rebound after an alarm)
        self.near = 0          # seconds the reading has been near the set-point
        self.heats = deque(maxlen=PL_HEATER_WINDOW + 1)
        self.therm = False

    @staticmethod
    def _slope(q):
        return (q[-1] - q[0]) / (len(q) - 1) if len(q) > 1 else 0.0

    def update(self, f, setpoints):
        """f: features of this second; setpoints: from the message (may be {}).
        Returns ({fault: True/False}, {fault: reason text})."""
        sp = setpoints.get("temperature", self.mu_t)
        dev = f["temperature"] - sp                      # + above, - below set-point
        self.temps.append(f["temperature"])
        self.heats.append(f["heater"])
        self.recent.append(f["temperature"])
        jump = self.recent[-1] - self.recent[0]          # change over the last 2 s
        t_slope = self._slope(self.temps)
        h_slope = self._slope(self.heats)
        h_z = (f["heater"] - self.mu_h) / self.sd_h

        # therm_voltage_bias: reading JUMPS far from the set-point (either way) and
        # stays there; ends when the reading is back near / past the set-point.
        # After the alarm, the rebound the other way (e.g. real overheating) may not
        # start a new alarm until the reading is back near the set-point.
        self.near = self.near + 1 if abs(dev) < THERM_OFF else 0
        if self.blocked and self.near >= THERM_RESET_SEC:
            self.blocked = 0
        if not self.therm:
            d = 1 if dev > 0 else -1
            if abs(dev) > THERM_ON and abs(jump) > THERM_JUMP and d != self.blocked \
                    and (jump > 0) == (d > 0):
                self.therm, self.sign = True, d
        elif self.sign * dev < THERM_OFF:
            self.therm = False
            self.blocked = -self.sign

        # heater_power_loss: heater working harder, temperature still falling
        heater_up = h_z > PL_HEATER_Z or h_slope > PL_HEATER_SLOPE
        power_loss = (not self.therm) and dev < -PL_DROP and t_slope < 0 and heater_up

        flags = {"therm_voltage_bias": self.therm, "heater_power_loss": power_loss}
        reasons = {
            "therm_voltage_bias": f"temperature reading {abs(dev):.2f} C "
                                  f"{'below' if dev < 0 else 'above'} set-point after a sudden "
                                  f"jump (alarm at {THERM_ON:g} C)" if self.therm else "",
            "heater_power_loss": f"temperature {-dev:.2f} C below set-point and falling "
                                 f"({t_slope:+.3f} C/s) while heater works harder "
                                 f"({f['heater'] * 100:.0f}%)" if power_loss else "",
        }
        info = {"dev": dev, "t_slope": t_slope}
        return flags, reasons, info
