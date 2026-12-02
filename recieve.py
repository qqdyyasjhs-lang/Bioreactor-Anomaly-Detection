"""
Step 1 - Receive raw JSON from the bioreactor simulator over MQTT.

Install:  pip install paho-mqtt
Network:  same settings as the team's ESP32 (Arduino) code:
            broker.hivemq.com      -> works on any network (public broker)
            engf0001.cs.ucl.ac.uk  -> UCL network / eduroam / UCL VPN only
          The laptop uses its own WiFi, so no eduroam login is needed here.
Run:      python recieve.py                 # print the nofaults stream
          python recieve.py single_fault    # or another stream
Other files use:  client = connect(stream, handle_message); client.loop_forever()
"""
import json
import sys

import paho.mqtt.client as mqtt

# Same as MQTT_HOST / MQTT_PORT in the Arduino code - switch both together.
BROKER = "engf0001.cs.ucl.ac.uk"  # UCL simulator broker (UCL network only)
#BROKER = "broker.hivemq.com"       # public broker, as in the Arduino code
PORT = 1883                        # standard unencrypted MQTT port
STREAMS = ("nofaults", "single_fault", "three_faults", "variable_setpoints")


def topic_for(stream):
    return f"bioreactor_sim/{stream}/telemetry/summary"


def connect(stream, handle_message):
    """Connect to the broker, subscribe to one stream, and call
    handle_message(dict) for every message. Returns the client:
    call client.loop_forever() to start receiving."""
    topic = topic_for(stream)

    # Runs when the connection to the broker succeeds.
    def on_connect(client, userdata, flags, reason_code, properties=None):
        print(f"Connected to {BROKER} (code {reason_code})")
        client.subscribe(topic)    # ask the broker to send us this topic
        print(f"Subscribed to {topic}")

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
    return client


if __name__ == "__main__":
    stream = sys.argv[1] if len(sys.argv) > 1 else "nofaults"
    client = connect(stream, lambda msg: print(json.dumps(msg, indent=2)))
    # Block here forever, handling incoming messages. Press Ctrl+C to stop.
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        client.disconnect()
        print("Stopped")
