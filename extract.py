"""
Step 2 - Extract features from one raw JSON message.

Message format (from the lecture slides, "Understanding the MQTT Stream"):

{"window": {"start": 1760286536, "end": 1760286537, "seconds": 1, "samples": 11},
 "temperature_C": {"mean": 22.37, "min": 22.35, "max": 22.40},
 "pH":            {"mean": 7.07,  "min": 6.90,  "max": 7.14},
 "rpm":           {"mean": 291.31, "min": 274.17, "max": 307.03},
 "actuators_avg": {"heater_pwm": 0.99, "motor_pwm": 0.32,
                   "acid_pwm": 0.0050, "base_pwm": 0.00038},
 "dosing_L": {"acid": 3.35e-05, "base": 1.79e-05},
 "heater_energy_Wh": 0.039,
 "photoevents": 11,
 "setpoints": {"temperature_C": 35.0, "pH": 6.9, "rpm": 300.0},
 "faults": {"last_active": [], "counts": {}}}      <- only when labels are enabled

Output of extract_features():
 {"temperature": 22.37, "ph": 7.07, "rpm": 291.31,
  "heater": 0.99, "motor": 0.32, "acid": 0.005, "base": 0.00038}
"""

# feature name -> path of keys to reach the value inside the JSON
FEATURE_PATHS = {
    # sensor readings (mean over the last 1-second window)
    "temperature": ("temperature_C", "mean"),
    "ph":          ("pH", "mean"),
    "rpm":         ("rpm", "mean"),
    # actuator duty cycles (0..1) - these show faults the PID loop hides
    "heater":      ("actuators_avg", "heater_pwm"),
    "motor":       ("actuators_avg", "motor_pwm"),
    "acid":        ("actuators_avg", "acid_pwm"),
    "base":        ("actuators_avg", "base_pwm"),
}

# Where the setpoints are (needed later for the variable_setpoints stream)
SETPOINT_PATHS = {
    "temperature": ("setpoints", "temperature_C"),
    "ph":          ("setpoints", "pH"),
    "rpm":         ("setpoints", "rpm"),
}


def get_path(msg, path):
    """Follow a path of keys into nested dicts; return None if any key is missing."""
    value = msg
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def extract_features(msg):
    """JSON dict -> {feature: float}. Returns None if a feature is missing,
    so the caller can skip that message instead of crashing."""
    features = {}
    for name, path in FEATURE_PATHS.items():
        value = get_path(msg, path)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None                      # missing or not a number
        features[name] = float(value)
    return features


def extract_setpoints(msg):
    """{"temperature": 35.0, "ph": 6.9, "rpm": 300.0}, or None if missing."""
    setpoints = {}
    for name, path in SETPOINT_PATHS.items():
        value = get_path(msg, path)
        if not isinstance(value, (int, float)):
            return None
        setpoints[name] = float(value)
    return setpoints


def extract_energy(msg):
    """Heat the heater really gave in this 1-second window (Wh), or None.
    Used by the heater_power_loss detector: a weak heater gives less heat
    for the same heater_pwm."""
    value = msg.get("heater_energy_Wh")
    return float(value) if isinstance(value, (int, float)) else None


def extract_dosages(msg):
    """Acid and base dosages in litres for this 1-second window."""
    dosing = msg.get("dosing_L")
    if not isinstance(dosing, dict):
        return None
    result = {}
    for name in ("acid", "base"):
        value = dosing.get(name)
        result[name] = float(value) if isinstance(value, (int, float)) else None
    return result


def extract_timestamp(msg):
    """End time of the 1-second window (Unix seconds), or None.
    Useful for logging and for spotting repeated/missed messages."""
    return get_path(msg, ("window", "end"))


def extract_faults(msg):
    """List of currently active fault names - FOR SCORING ONLY.
    Never feed this into the detector.

      "faults": {"last_active": [{"name": "therm_voltage_bias", "id": null}], ...}
                  -> ["therm_voltage_bias"]     (plain strings are accepted too)
      "faults": {"last_active": [], ...}  -> []    (no fault right now)
      no "faults" key                     -> None  (labels switched off)

    'counts' is a running total of how often each fault has happened,
    NOT what is active now, so it is ignored here."""
    faults = msg.get("faults")
    if not isinstance(faults, dict):
        return None
    active = faults.get("last_active", [])
    if not isinstance(active, list):
        return []
    # The live simulator sends each fault as {"name": "...", "id": ...};
    # older examples sent plain strings. Accept both.
    return [str(f.get("name")) if isinstance(f, dict) else str(f) for f in active]


# ---------- quick test with the exact message from the slides ----------
if __name__ == "__main__":
    example = {
        "window": {"start": 1760286536, "end": 1760286537, "seconds": 1, "samples": 11},
        "temperature_C": {"mean": 22.37, "min": 22.35, "max": 22.40},
        "pH": {"mean": 7.07, "min": 6.90, "max": 7.14},
        "rpm": {"mean": 291.31, "min": 274.17, "max": 307.03},
        "actuators_avg": {"heater_pwm": 0.99, "motor_pwm": 0.32,
                          "acid_pwm": 0.0050, "base_pwm": 0.00038},
        "dosing_L": {"acid": 3.35e-05, "base": 1.79e-05},
        "heater_energy_Wh": 0.039, "photoevents": 11,
        "setpoints": {"temperature_C": 35.0, "pH": 6.9, "rpm": 300.0},
        "faults": {"last_active": [], "counts": {}},
    }
    print("features: ", extract_features(example))
    print("setpoints:", extract_setpoints(example))
    print("time:     ", extract_timestamp(example))
    print("faults:   ", extract_faults(example))

    example["faults"] = {"last_active": ["therm_voltage_bias"],
                         "counts": {"therm_voltage_bias": 4}}
    print("faults:   ", extract_faults(example), "(with an active fault)")

    del example["faults"]
    print("faults:   ", extract_faults(example), "(labels switched off)")
