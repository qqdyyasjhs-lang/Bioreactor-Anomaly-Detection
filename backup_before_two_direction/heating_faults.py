"""
Heating subsystem: one detector per fault type (they replace the single
statistical heating detector, which flagged every recovery period as a fault).

Found from the recorded simulator data:

  therm_voltage_bias  (thermistor VOLTAGE bias)  -> look at the temperature READING
      The reading suddenly drops 3-7 C below the set-point and stays there
      while the bias lasts. After the fault the reading jumps back up - often
      ABOVE the set-point, because the controller really overheated the water.
      So: alarm when the reading is more than THERM_ON C BELOW the set-point;
      clear when it is back within THERM_OFF C. Readings above the set-point
      (overheating after the fault) are recovery, not this fault.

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
THERM_OFF = 0.6         # alarm clears when less than this far below set-point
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
        t_slope = self._slope(self.temps)
        h_slope = self._slope(self.heats)
        h_z = (f["heater"] - self.mu_h) / self.sd_h

        # therm_voltage_bias: reading far BELOW the set-point (with hysteresis)
        self.therm = dev < -(THERM_OFF if self.therm else THERM_ON)

        # heater_power_loss: heater working harder, temperature still falling
        heater_up = h_z > PL_HEATER_Z or h_slope > PL_HEATER_SLOPE
        power_loss = (not self.therm) and dev < -PL_DROP and t_slope < 0 and heater_up

        flags = {"therm_voltage_bias": self.therm, "heater_power_loss": power_loss}
        reasons = {
            "therm_voltage_bias": f"temperature reading {-dev:.2f} C below set-point "
                                  f"(alarm at {THERM_ON:g} C)" if self.therm else "",
            "heater_power_loss": f"temperature {-dev:.2f} C below set-point and falling "
                                 f"({t_slope:+.3f} C/s) while heater works harder "
                                 f"({f['heater'] * 100:.0f}%)" if power_loss else "",
        }
        info = {"dev": dev, "t_slope": t_slope}
        return flags, reasons, info
