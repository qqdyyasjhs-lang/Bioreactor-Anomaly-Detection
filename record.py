"""
Record raw messages from the MQTT broker into a local file, so you can
train and test later without the network (and keep the data for your report).

Run:    python record.py                      # nofaults stream, until you press Stop / Ctrl+C
        python record.py nofaults 900         # stop by itself after 900 s (15 min)
        python record.py single_fault 600
Saves:  data/<stream>_<date>_<time>.jsonl     (one JSON message per line)

Use the saved file later, no network needed:
        python baseline.py data/nofaults_....jsonl       # train from it (seconds, not 15 min)
        python detect.py   data/single_fault_....jsonl   # test detection on it
        gui.py -> "Replay file..."                       # watch it in the GUI
"""
import json
import os
import sys
import time

from recieve import connect, BROKER


def main():
    stream = sys.argv[1] if len(sys.argv) > 1 else "nofaults"
    seconds = int(sys.argv[2]) if len(sys.argv) > 2 else None

    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, f"{stream}_{time.strftime('%Y%m%d_%H%M%S')}.jsonl")
    out = open(path, "w")
    count = 0
    start = time.time()

    def handle_message(msg):
        nonlocal count
        out.write(json.dumps(msg) + "\n")
        out.flush()                       # saved straight away, even if it crashes
        count += 1
        if count % 30 == 0:
            print(f"  {count} messages saved ({int(time.time() - start)} s)")
        if seconds and time.time() - start >= seconds:
            client.disconnect()           # makes loop_forever() return

    client = connect(stream, handle_message)
    print(f"Recording '{stream}' from {BROKER} into {path}"
          + (f" for {seconds} s" if seconds else " - press Stop / Ctrl+C to finish"))
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        client.disconnect()
    out.close()
    print(f"\nSaved {count} messages to {path}")


if __name__ == "__main__":
    main()
