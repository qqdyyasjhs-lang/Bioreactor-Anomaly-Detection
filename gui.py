"""
Bioreactor monitor - live data + anomaly detection for each subsystem.

Run:  click Run in PyCharm, or  python gui.py
Needs: baseline.json + thresholds.json  ->  run baseline.py once first.
       paho-mqtt for live data (file replay works without it).

Top bar     : pick a stream and press "Start live", or "Replay file..." to play
              a saved .jsonl file (handy for testing without the network).
Banner      : green SYSTEM NORMAL, or flashing red ANOMALY with the faults found.
Three cards : one per fault the simulator can produce -
                therm_voltage_bias : temperature reading vs set-point
                heater_power_loss  : heater_energy_Wh vs the energy a healthy
                                     heater gives at the same heater power
                ph_offset_bias     : pH reading vs set-point
              each with a NORMAL/ANOMALY badge, the value its detector uses vs
              the alarm level, and a 3-minute graph (red background = alarm).
Bottom      : scoreboard (only filled when the stream has fault labels)
              and a log of when each anomaly started and ended.
"""
import os
import queue
import time
import tkinter as tk
from collections import deque
from tkinter import ttk, filedialog, messagebox

from monitor import Detector, LiveSource, FileSource, ANOMALY_TYPES, SUBSYSTEMS, metric_texts
from heating_faults import THERM_ON, NORMAL_OUTPUT, PL_OUTPUT_LIMIT
from ph_fault import START as PH_START

STREAMS = ["nofaults", "single_fault", "three_faults", "variable_setpoints"]
HISTORY = 180                 # seconds shown on each graph
GRAPH_W, GRAPH_H = 380, 120
BAR_W, BAR_H = 380, 14

BG, CARD, INK, MUTED, LINE = "#f4f6f8", "#ffffff", "#15202b", "#5f6b7a", "#e2e7ec"
OK, BAD, BAD_LIGHT, IDLE = "#1f9d55", "#dc2626", "#fde2e2", "#9aa5b1"

SUB_TITLES = {"heating": "Heating", "ph": "pH"}     # scoreboard group rows

# One card per anomaly type, in this order.
TYPES = ["therm_voltage_bias", "heater_power_loss", "ph_offset_bias"]
INFO = {
    "therm_voltage_bias": {
        "title": "Therm voltage bias", "sub": "Heating  ·  thermometer reading",
        "key": "temperature", "ref": "setpoint", "ref_label": "Set-point",
        "unit": "°C", "fmt": "{:.2f}", "extras": [("Heater power", "heater")],
        "color": "#e4572e"},
    "heater_power_loss": {
        "title": "Heater power loss", "sub": "Heating  ·  heater energy each second",
        "key": "energy", "ref": "expected", "ref_label": "Expected at this heater power",
        "unit": "Wh", "fmt": "{:.4f}",
        "extras": [("Heater power", "heater"), ("Heater output vs normal", "heater_output")],
        "color": "#d97706"},
    "ph_offset_bias": {
        "title": "pH offset bias", "sub": "pH  ·  pH probe reading",
        "key": "ph", "ref": "setpoint", "ref_label": "Set-point",
        "unit": "pH", "fmt": "{:.3f}",
        "extras": [("Acid pump", "acid"), ("Acid dosage", "acid_dose"),
                   ("Base pump", "base"), ("Base dosage", "base_dose")],
        "color": "#7c3aed"},
}


def ref_value(x, r):
    """Dashed line of card x: the set-point, or for heater_power_loss the energy a
    healthy heater would give at this second's heater power."""
    if INFO[x]["ref"] == "expected":
        return r["features"]["heater"] * NORMAL_OUTPUT
    return r["setpoints"].get(INFO[x]["key"])


def setpoint_description(x, r):
    """Text shown directly below the card's current reading."""
    info = INFO[x]
    ref = ref_value(x, r)
    if ref is None:
        value = "--"
    else:
        value = info["fmt"].format(ref)
        if info["ref"] == "setpoint":
            value = f"{value} {info['unit']}"
    return f"{info['ref_label']} {value}"


class App:
    def __init__(self, root):
        self.root = root
        root.title("Bioreactor Monitor")
        root.configure(bg=BG)
        root.minsize(1240, 820)

        self.q = queue.Queue()
        self.source = None
        self.detector = None
        self.flash_on = False
        self.anomaly_start = {}                    # anomaly type -> message it started
        self.hist = {x: {"v": deque(maxlen=HISTORY), "sp": deque(maxlen=HISTORY),
                         "flag": deque(maxlen=HISTORY)} for x in TYPES}
        self.cards = {}
        self.last = None

        self._build_top()
        self._build_banner()
        self._build_cards()
        self._build_bottom()
        self.show_idle()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll)
        root.after(500, self.flash)

    # ------------------------------------------------------------ layout
    def _build_top(self):
        bar = tk.Frame(self.root, bg=CARD, padx=16, pady=10,
                       highlightbackground=LINE, highlightthickness=1)
        bar.pack(fill="x")
        tk.Label(bar, text="Bioreactor Monitor", font=("Helvetica", 18, "bold"),
                 bg=CARD, fg=INK).pack(side="left")

        right = tk.Frame(bar, bg=CARD)
        right.pack(side="right")
        tk.Label(right, text="Stream", bg=CARD, fg=MUTED).pack(side="left", padx=(0, 4))
        self.stream_var = tk.StringVar(value="single_fault")
        ttk.Combobox(right, textvariable=self.stream_var, values=STREAMS,
                     width=18, state="readonly").pack(side="left")
        self.live_btn = ttk.Button(right, text="Start live", command=self.start_live)
        self.live_btn.pack(side="left", padx=6)
        self.file_btn = ttk.Button(right, text="Replay file...", command=self.start_file)
        self.file_btn.pack(side="left")
        self.stop_btn = ttk.Button(right, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)

        self.status = tk.Label(bar, text="Not running", bg=CARD, fg=MUTED)
        self.status.pack(side="right", padx=16)

    def _build_banner(self):
        self.banner = tk.Label(self.root, text="", font=("Helvetica", 20, "bold"),
                               fg="white", bg=IDLE, pady=10)
        self.banner.pack(fill="x", padx=16, pady=(14, 0))
        self.label_line = tk.Label(self.root, text="", bg=BG, fg=MUTED, anchor="w")
        self.label_line.pack(fill="x", padx=18, pady=(4, 0))

    def _build_cards(self):
        row = tk.Frame(self.root, bg=BG)
        row.pack(fill="x", padx=16, pady=10)
        for i, sub in enumerate(TYPES):
            info = INFO[sub]
            outer = tk.Frame(row, bg=info["color"], padx=0, pady=0)
            outer.grid(row=0, column=i, padx=6, sticky="nsew")
            row.columnconfigure(i, weight=1)
            card = tk.Frame(outer, bg=CARD, padx=14, pady=12)
            card.pack(fill="both", expand=True, pady=(5, 0))

            head = tk.Frame(card, bg=CARD)
            head.pack(fill="x")
            tk.Label(head, text=info["title"], font=("Helvetica", 15, "bold"),
                     bg=CARD, fg=INK).pack(side="left")
            badge = tk.Label(head, text="—", font=("Helvetica", 11, "bold"),
                             fg="white", bg=IDLE, padx=10, pady=3)
            badge.pack(side="right")
            tk.Label(card, text=info["sub"], bg=CARD, fg=MUTED, anchor="w",
                     font=("Helvetica", 10)).pack(fill="x")

            vrow = tk.Frame(card, bg=CARD)
            vrow.pack(fill="x", pady=(6, 0))
            value = tk.Label(vrow, text="--", font=("Menlo", 34, "bold"), bg=CARD, fg=INK)
            value.pack(side="left")
            tk.Label(vrow, text=" " + info["unit"], font=("Helvetica", 13),
                     bg=CARD, fg=MUTED).pack(side="left", anchor="s", pady=(0, 8))
            setpoint = tk.Label(card, text="Set-point --", bg=CARD, fg=MUTED, anchor="w")
            setpoint.pack(fill="x")

            extras = {}
            for label, key in info["extras"]:
                r = tk.Frame(card, bg=CARD)
                r.pack(fill="x")
                tk.Label(r, text=label, bg=CARD, fg=MUTED).pack(side="left")
                extras[key] = tk.Label(r, text="--", bg=CARD, fg=INK, font=("Menlo", 11))
                extras[key].pack(side="right")

            score_lbl = tk.Label(card, text="Anomaly score --", bg=CARD, fg=MUTED, anchor="w")
            score_lbl.pack(fill="x", pady=(8, 2))
            bar = tk.Canvas(card, width=BAR_W, height=BAR_H, bg="#eef1f4", highlightthickness=0)
            bar.pack()
            graph = tk.Canvas(card, width=GRAPH_W, height=GRAPH_H, bg=CARD,
                              highlightbackground=LINE, highlightthickness=1)
            graph.pack(pady=(10, 0))
            reason = tk.Label(card, text="", bg=CARD, fg=BAD, anchor="w",
                              font=("Helvetica", 11, "bold"))
            reason.pack(fill="x", pady=(6, 0))

            self.cards[sub] = {"badge": badge, "value": value, "setpoint": setpoint,
                               "extras": extras, "score": score_lbl, "bar": bar,
                               "graph": graph, "reason": reason}

    def _build_bottom(self):
        bottom = tk.Frame(self.root, bg=BG)
        bottom.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        bottom.columnconfigure(0, weight=3)
        bottom.columnconfigure(1, weight=2)

        left = tk.LabelFrame(bottom, text=" Scoreboard (needs fault labels) ",
                             bg=CARD, fg=INK, padx=8, pady=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(6, 6))
        cols = ("TP", "TN", "FP", "FN", "Precision", "Recall", "F1")
        self.table = ttk.Treeview(left, columns=cols, height=10)
        self.table.heading("#0", text="Subsystem / anomaly type", anchor="w")
        self.table.column("#0", width=230, anchor="w")
        for c in cols:
            self.table.heading(c, text=c)
            self.table.column(c, width=62, anchor="center")
        self.table.tag_configure("group", font=("Helvetica", 12, "bold"))
        self.table.tag_configure("type", foreground=MUTED)
        empty = ("",) * len(cols)
        self.table.insert("", "end", iid="System", text="System (any anomaly)",
                          values=empty, tags=("group",))
        for sub in SUBSYSTEMS:                # subsystem row, its anomaly types under it
            self.table.insert("", "end", iid=sub, text=SUB_TITLES[sub], values=empty,
                              tags=("group",), open=True)
            for x in ANOMALY_TYPES[sub]:
                self.table.insert(sub, "end", iid=x, text=f"└ {x}", values=empty,
                                  tags=("type",))
        self.table.pack(fill="both", expand=True)
        tk.Label(left, text="Each anomaly type has its own detector and its own alarm.",
                 bg=CARD, fg=MUTED, anchor="w", font=("Helvetica", 10)).pack(fill="x")

        right = tk.LabelFrame(bottom, text=" Anomaly log ", bg=CARD, fg=INK, padx=8, pady=8)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 6))
        self.log = tk.Listbox(right, height=6, font=("Menlo", 11), bd=0,
                              highlightthickness=0, activestyle="none")
        self.log.pack(fill="both", expand=True)

    # ------------------------------------------------------------ start/stop
    def _new_detector(self):
        try:
            self.detector = Detector()
        except FileNotFoundError:
            messagebox.showerror("No baseline",
                                 "baseline.json not found.\n\nRun baseline.py once first "
                                 "(it learns what normal data looks like).")
            return False
        for h in self.hist.values():
            for d in h.values():
                d.clear()
        self.anomaly_start.clear()

        self.q = queue.Queue()
        self.log.delete(0, "end")
        return True

    def start_live(self):
        if not self._new_detector():
            return
        stream = self.stream_var.get()
        self.source = LiveSource(stream, self.q)
        self.status.config(text=f"Connecting ({stream})...", fg=MUTED)
        self.root.update_idletasks()
        try:
            self.source.start()
        except ImportError:
            self.source = None
            messagebox.showerror("paho-mqtt missing",
                                 "Install it first:  pip install paho-mqtt\n"
                                 "(or in PyCharm: Settings > Python Interpreter > +)")
            self.show_idle()
            return
        except OSError as e:
            self.source = None
            messagebox.showerror("Can't connect",
                                 f"Could not reach the MQTT broker:\n{e}\n\n"
                                 "The simulator server only works on the UCL network:\n"
                                 "use eduroam on campus or turn on the UCL VPN.\n\n"
                                 "No network? Use Replay file... instead.")
            self.show_idle()
            return
        self.status.config(text=f"Live: {self.source.broker} / {stream} - waiting for data",
                           fg=OK)
        self._running(True)

    def start_file(self):
        data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
        path = filedialog.askopenfilename(title="Saved messages (.jsonl)",
                                          initialdir=data_dir if os.path.isdir(data_dir) else None,
                                          filetypes=[("JSON lines", "*.jsonl"), ("All", "*")])
        if not path or not self._new_detector():
            return
        self.source = FileSource(path, self.q, speed=10)
        self.source.start()
        self.status.config(text=f"Replaying {path.split('/')[-1]} (10x speed)", fg=OK)
        self._running(True)

    def stop(self):
        if self.source:
            self.source.stop()
            self.source = None
        self.status.config(text="Stopped", fg=MUTED)
        self._running(False)

    def _running(self, on):
        self.live_btn.config(state="disabled" if on else "normal")
        self.file_btn.config(state="disabled" if on else "normal")
        self.stop_btn.config(state="normal" if on else "disabled")

    def on_close(self):
        self.stop()
        self.root.destroy()

    # ------------------------------------------------------------ update loop
    def poll(self):
        """Every 100 ms: process all waiting messages, then redraw once."""
        got = False
        for _ in range(200):
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                break
            r = self.detector.process(msg) if self.detector else None
            if r is None:
                continue
            got = True
            self.last = r
            for x in TYPES:
                h = self.hist[x]
                h["v"].append(r["features"].get(INFO[x]["key"]))
                h["sp"].append(ref_value(x, r))
                h["flag"].append(r["type_flags"][x])

            self.log_changes(r)
        if got:
            self.redraw()
        if isinstance(self.source, FileSource) and self.source.done and self.q.empty():
            self.stop()
            self.status.config(text="Replay finished")
        self.root.after(100, self.poll)

    def flash(self):
        """Blink the banner while there is an anomaly."""
        self.flash_on = not self.flash_on
        if self.last and self.last["system"]:
            self.banner.config(bg=BAD if self.flash_on else "#b91c1c")
        self.root.after(500, self.flash)

    def log_changes(self, r):
        stamp = time.strftime("%H:%M:%S")
        for x in TYPES:
            on = r["type_flags"][x]
            if on and x not in self.anomaly_start:
                self.anomaly_start[x] = r["n"]
                self.log.insert("end", f"{stamp}  {x}: ANOMALY ({r['type_reasons'][x]})")
                self.log.itemconfig("end", fg=BAD)
            elif not on and x in self.anomaly_start:
                dur = r["n"] - self.anomaly_start.pop(x)
                self.log.insert("end", f"{stamp}  {x}: back to normal after {dur} s")
                self.log.itemconfig("end", fg=OK)
        self.log.see("end")

    # ------------------------------------------------------------ drawing
    def show_idle(self):
        self.banner.config(text="Waiting for data", bg=IDLE)
        self.label_line.config(text="")

    def redraw(self):
        r = self.last
        bad = [x for x in TYPES if r["type_flags"][x]]
        if bad:
            self.banner.config(text="⚠  ANOMALY DETECTED:  " + ", ".join(bad))
        else:
            self.banner.config(text="✓  SYSTEM NORMAL", bg=OK)
        if r["faults"] is None:
            self.label_line.config(text=f"{r['n']} messages   |   no fault labels in this stream")
        else:
            truth = ", ".join(r["faults"]) if r["faults"] else "none"
            self.label_line.config(text=f"{r['n']} messages   |   simulator's real fault now: "
                                        f"{truth}   ->   {r['result']}")

        for x in TYPES:
            self.draw_card(x, r)
        self.draw_table()

    def draw_card(self, x, r):
        c, info, f = self.cards[x], INFO[x], r["features"]
        flag = r["type_flags"][x]
        fmt = info["fmt"]
        c["badge"].config(text="ANOMALY" if flag else "NORMAL", bg=BAD if flag else OK)
        v = f.get(info["key"])
        c["value"].config(text="--" if v is None else fmt.format(v), fg=BAD if flag else INK)
        c["setpoint"].config(text=setpoint_description(x, r))
        for key, lbl in c["extras"].items():
            ev = f.get(key)
            if key in ("acid_dose", "base_dose"):
                text = "--" if ev is None else f"{ev * 1000:.4f} mL"
            elif ev is None:
                text = "--"
            else:
                text = f"{ev * 100:.1f} %"
            lbl.config(text=text,
                       fg=BAD if key == "heater_output" and flag else INK)

        # the number this card's detector works on, and its alarm level
        if x == "heater_power_loss":
            out = f.get("heater_output")
            t_high = 1 - PL_OUTPUT_LIMIT                 # alarm when 20 % of the heat is missing
            if out is None:
                score = 0.0
                c["score"].config(text="Heater output --  (heater almost off)")
            else:
                score = max(0.0, 1 - out)
                c["score"].config(text=f"Heater gives {out * 100:.0f} % of its normal heat   "
                                       f"(alarm below {PL_OUTPUT_LIMIT * 100:.0f} %)")
        else:
            sp = r["setpoints"].get(info["key"])
            dev = (v - sp) if (v is not None and sp is not None) else 0.0
            score = abs(dev)
            if x == "therm_voltage_bias":
                t_high = THERM_ON
                c["score"].config(text=f"Reading vs set-point {dev:+.2f} °C   "
                                       f"(alarm beyond ±{THERM_ON:g} °C after a jump)")
            else:
                t_high = PH_START
                c["score"].config(text=f"Reading vs set-point {dev:+.2f}   "
                                       f"(alarm beyond ±{PH_START:g} after a jump)")
        bar = c["bar"]
        bar.delete("all")
        full = t_high * 2
        bar.create_rectangle(0, 0, max(0, min(score / full, 1)) * BAR_W, BAR_H,
                             fill=BAD if flag else info["color"], outline="")
        xl = t_high / full * BAR_W
        bar.create_line(xl, 0, xl, BAR_H, fill=INK, width=2)

        c["reason"].config(text=f"Reason: {r['type_reasons'][x]}" if flag else "")
        self.draw_graph(x)

    def draw_graph(self, x_type):
        info = INFO[x_type]
        g, h, color = self.cards[x_type]["graph"], self.hist[x_type], info["color"]
        g.delete("all")
        vals, refs = list(h["v"]), list(h["sp"])
        n = len(vals)
        nums = [v for v in vals + refs if v is not None]
        if n < 2 or not nums:
            return
        lo, hi = min(nums), max(nums)
        if hi - lo < 1e-9:
            hi, lo = hi + 1, lo - 1
        pad = (hi - lo) * 0.1
        lo, hi = lo - pad, hi + pad
        step = GRAPH_W / (HISTORY - 1)

        def x(i):
            return GRAPH_W - (n - 1 - i) * step

        def y(v):
            return GRAPH_H - (v - lo) / (hi - lo) * GRAPH_H

        for i, fl in enumerate(h["flag"]):          # red background = alarm
            if fl:
                g.create_rectangle(x(i) - step / 2, 0, x(i) + step / 2, GRAPH_H,
                                   fill=BAD_LIGHT, outline="")
        ref_pts = [(x(i), y(s)) for i, s in enumerate(refs) if s is not None]
        if len(ref_pts) > 1:                        # dashed: set-point / expected energy
            g.create_line(*[c for p in ref_pts for c in p], fill=MUTED, dash=(4, 3))
        pts = [(x(i), y(v)) for i, v in enumerate(vals) if v is not None]
        if len(pts) > 1:
            g.create_line(*[c for p in pts for c in p], fill=color, width=2)
        fmt = info["fmt"]
        g.create_text(4, 2, text=fmt.format(hi), anchor="nw", fill=MUTED, font=("Helvetica", 9))
        g.create_text(4, GRAPH_H - 2, text=fmt.format(lo), anchor="sw", fill=MUTED,
                      font=("Helvetica", 9))
        g.create_text(GRAPH_W - 4, 2, text=f"dashed = {info['ref_label'].lower()}",
                      anchor="ne", fill=MUTED, font=("Helvetica", 9))
        g.create_text(GRAPH_W - 4, GRAPH_H - 2, text=f"last {n} s", anchor="se",
                      fill=MUTED, font=("Helvetica", 9))

    def draw_table(self):
        d = self.detector
        rows = [("System", d.system_board)] + [(s, d.boards[s]) for s in SUBSYSTEMS]
        for iid, b in rows:
            self.table.item(iid, values=(b.tp, b.tn, b.fp, b.fn, *metric_texts(b)))
        for types in ANOMALY_TYPES.values():          # full scores per anomaly type
            for x in types:
                b = d.type_boards[x]
                self.table.item(x, values=(b.tp, b.tn, b.fp, b.fn, *metric_texts(b)))


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
