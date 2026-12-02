"""
Step 5b - Name the fault (optional task 6 in the brief).

When a subsystem is flagged ANOMALY, guess WHICH fault it is from the
pattern in the stream data. Uses only the readings, never the labels.

How each fault shows up (the controller hides sensor faults, so the
actuators give them away):

  therm_voltage_bias  thermometer reads wrong. The controller heats until the
                      wrong reading equals the set-point, so the heater power
                      moves (up OR down) while the reading soon looks normal.
  heater_power_loss   heater is weaker. The controller turns the heater power
                      UP; if it can't keep up, the temperature reading drops.
  ph_offset_bias      pH probe reads wrong. The controller doses acid or base
                      to "fix" it, so the pumps change.

Rules (z = how many sigmas from normal, averaged over NAME_WINDOW seconds):
  pH ANOMALY                                  -> ph_offset_bias
  heating ANOMALY, heater z < -HEATER_Z       -> therm_voltage_bias
                   (a weaker heater can never make the heater work LESS)
  heating ANOMALY, heater z > +HEATER_Z and
                   temperature z < -TEMP_DROP_Z -> heater_power_loss
  heating ANOMALY, otherwise                  -> therm_voltage_bias
  stirring ANOMALY                            -> unknown (no stirring fault
                                                 is listed in the brief)
The two heating faults can look very similar; check the name scoreboard.
"""
from collections import deque

NAME_WINDOW = 10      # seconds of z averaged before naming
HEATER_Z = 2.0        # heater power this many sigmas from normal = "moved"
TEMP_DROP_Z = 2.0     # temperature this many sigmas BELOW normal = "dropping"

FAULT_NAMES = ["therm_voltage_bias", "heater_power_loss", "ph_offset_bias"]


class FaultNamer:
    def __init__(self, window=NAME_WINDOW):
        self.window = window
        self.history = {}                     # feature -> recent z values

    def update(self, z, flags):
        """z: {feature: z} for this second; flags: {subsystem: True/False}.
        Returns {subsystem: fault name} for each flagged subsystem."""
        for name, value in z.items():
            self.history.setdefault(name, deque(maxlen=self.window)).append(value)
        avg = {n: sum(h) / len(h) for n, h in self.history.items()}

        names = {}
        if flags.get("ph"):
            names["ph"] = "ph_offset_bias"
        if flags.get("heating"):
            heater = avg.get("heater", 0.0)
            temp = avg.get("temperature", 0.0)
            if heater < -HEATER_Z:
                names["heating"] = "therm_voltage_bias"
            elif heater > HEATER_Z and temp < -TEMP_DROP_Z:
                names["heating"] = "heater_power_loss"
            else:
                names["heating"] = "therm_voltage_bias"
        if flags.get("stirring"):
            names["stirring"] = "stirring_fault"
        return names
