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

  heater_power_loss   (heater POWER loss)        -> look at the heater ENERGY
      Every message says how much heat the heater really gave in that second
      (heater_energy_Wh) and how hard it was told to work (heater_pwm, 0..1).
      A healthy heater gives the same heat for the same power:
          heater output = heater_energy_Wh / heater_pwm  ~ NORMAL_OUTPUT Wh
      (nofaults recording: 0.038 on average, never below 0.034).
      When the heater loses power it gives only about half of that (~0.019),
      whatever the temperature is doing. So:
          alarm when  output / NORMAL_OUTPUT  <  PL_OUTPUT_LIMIT  (80 %)
      The temperature is NOT used, so this works the same at any set-point and
      is not confused by the other faults (they leave the output unchanged).
      When the heater is almost off (< PL_MIN_POWER) the ratio is too noisy,
      so the last decision is kept.

Only data from the stream is used; never the fault labels.
"""
from collections import deque

# --- manual settings (tuned on the recorded real streams) ---
THERM_ON = 4.0          # C below set-point that starts a therm_voltage_bias alarm
THERM_OFF = 2.0         # alarm clears when less than this far from set-point (or past it)
THERM_JUMP = 2.0        # reading must change at least this much within 2 s to START an alarm
THERM_RESET_SEC = 30    # after an alarm, reading near the set-point this long = rebound over
NORMAL_OUTPUT = 0.038   # Wh of heat per second at 100 % heater power (healthy heater)
PL_OUTPUT_LIMIT = 0.80  # heater_power_loss when the heater gives < 80 % of its normal heat
PL_MIN_POWER = 0.05     # below 5 % heater power the ratio is too noisy: keep last decision


class HeatingDetectors:
    def __init__(self, baseline):
        self.mu_t = baseline["temperature"]["mu"]        # used if no set-point is sent
        self.recent = deque(maxlen=3)                    # last 3 readings (2-s jump)
        self.sign = 0          # direction of the current therm fault: -1 low, +1 high
        self.blocked = 0       # direction not allowed to start (rebound after an alarm)
        self.near = 0          # seconds the reading has been near the set-point
        self.therm = False
        self.power_loss = False
        self.output = None     # heater output as a fraction of normal (1.0 = healthy)

    def update(self, f, setpoints):
        """f: features of this second (f["energy"] = heater_energy_Wh, or None);
        setpoints: from the message (may be {}).
        Returns ({fault: True/False}, {fault: reason text}, info)."""
        sp = setpoints.get("temperature", self.mu_t)
        dev = f["temperature"] - sp                      # + above, - below set-point
        self.recent.append(f["temperature"])
        jump = self.recent[-1] - self.recent[0]          # change over the last 2 s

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

        # heater_power_loss: heat really given (energy) vs heater power asked for
        energy = f.get("energy")
        if energy is not None and f["heater"] >= PL_MIN_POWER:
            self.output = energy / (f["heater"] * NORMAL_OUTPUT)
            self.power_loss = self.output < PL_OUTPUT_LIMIT
        power_loss = self.power_loss

        flags = {"therm_voltage_bias": self.therm, "heater_power_loss": power_loss}
        reasons = {
            "therm_voltage_bias": f"temperature reading {abs(dev):.2f} C "
                                  f"{'below' if dev < 0 else 'above'} set-point after a sudden "
                                  f"jump (alarm at {THERM_ON:g} C)" if self.therm else "",
            "heater_power_loss": f"heater gives only {self.output * 100:.0f}% of its normal "
                                 f"heat at {f['heater'] * 100:.0f}% power "
                                 f"(alarm below {PL_OUTPUT_LIMIT * 100:.0f}%)"
                                 if power_loss else "",
        }
        info = {"dev": dev, "output": self.output}
        return flags, reasons, info
