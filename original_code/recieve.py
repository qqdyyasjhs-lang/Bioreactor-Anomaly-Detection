"""
Step 1 - Receive raw JSON from the bioreactor simulator over MQTT.

Install:  pip install paho-mqtt
Network:  must be on the UCL network or the UCL VPN.
Run:      python receive.py
"""
import json
import paho.mqtt.client as mqtt

BROKER = "engf0001.cs.ucl.ac.uk"   # the simulator's MQTT broker
PORT = 1883                        # standard unencrypted MQTT port
STREAM = "nofaults"                # nofaults | single_fault | three_faults | variable_setpoints
TOPIC = f"bioreactor_sim/{STREAM}/telemetry/summary"


def handle_message(msg):
    """Called once per second with the message as a Python dict.
    This is where steps 2-6 (extract, score, decide, evaluate) will plug in."""
    print(json.dumps(msg, indent=2))


# Runs when the connection to the broker succeeds.
def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"Connected to {BROKER} (code {reason_code})")
    client.subscribe(TOPIC)        # ask the broker to send us this topic
    print(f"Subscribed to {TOPIC}")


# Runs every time a message arrives on the topic.
def on_message(client, userdata, message):
    try:
        data = json.loads(message.payload.decode("utf-8"))   # bytes -> text -> dict
    except (UnicodeDecodeError, json.JSONDecodeError):
        print("Skipped a message that wasn't valid JSON")
        return
    handle_message(data)


# paho-mqtt version 2 needs CallbackAPIVersion; version 1 doesn't have it.
try:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
except AttributeError:
    client = mqtt.Client()

client.on_connect = on_connect     # register the callbacks
client.on_message = on_message
client.connect(BROKER, PORT, keepalive=60)

# Block here forever, handling incoming messages. Press Ctrl+C to stop.
try:
    client.loop_forever()
except KeyboardInterrupt:
    client.disconnect()
    print("Stopped")
