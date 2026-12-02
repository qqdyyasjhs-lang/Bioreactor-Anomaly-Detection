"""
Bioreactor monitor - live data + anomaly detection for each subsystem.

Run:  click Run in PyCharm, or  python gui.py
Needs: baseline.json + thresholds.json  ->  run baseline.py once first.
       paho-mqtt for live data (file replay works without it).

Top bar  : pick a stream and press "Start live", or "Replay file..." to play
           a saved .jsonl file (handy for testing without the network).
Banner   : green SYSTEM NORMAL, or flashing red ANOMALY with the subsystems.
Middle   : one row per subsystem, top to bottom (Temperature / pH / Stirring):
           status + likely fault + reason + data | 3-minute graph | its own log
Bottom   : ONE vertical scoreboard table. Every anomaly type has its own row
           (TP, TN, FP, FN, precision, recall, F1, fault name correct),
           grouped by subsystem with an empty line between groups.
"""
import queue
import time
import tkinter as tk
from collections import deque
from tkinter import ttk, filedialog, messagebox

from monitor import Detector, LiveSource, FileSource, LABELS, table_rows
from score import SUBSYSTEMS, NORMAL_RANGES

STREAMS = ["nofaults", "single_fault", "three_faults", "variable_setpoints"]
HISTORY = 180                 # seconds shown on each graph
GRAPH_W, GRAPH_H = 400, 100
BAR_W, BAR_H = 260, 10

BG, CARD, INK, MUTED, LINE = "#f4f6f8", "#ffffff", "#15202b", "#5f6b7a", "#e2e7ec"
OK, BAD, BAD_LIGHT, IDLE = "#1f9d55", "#dc2626", "#fde2e2", "#9aa5b1"

INFO = {
    "heating":  {"key": "temperature", "unit": "°C",  "fmt": "{:.2f}",
                 "extras": [("Heater power", "heater")], "color": "#e4572e"},
    "ph":       {"key": "ph",          "unit": "pH",  "fmt": "{:.3f}",
                 "extras": [("Acid pump", "acid"), ("Base pump", "base")], "color": "#7c3aed"},
    "stirring": {"key": "rpm",         "unit": "rpm", "fmt": "{:.0f}",
                 "extras": [("Motor power", "motor")], "color": "#0b7fab"},
}


def section(parent, text):
    """Small grey heading inside a card."""
    tk.Label(parent, text=text, bg=CARD, fg=MUTED, anchor="w",
             font=("Helvetica", 10, "bold")).pack(fill="x", pady=(10, 2))


class App:
    def __init__(self, root):
        self.root = root
        root.title("Bioreactor Monitor")
        root.configure(bg=BG)
        root.minsize(1240, 860)

        self.q = queue.Queue()
        self.source = None
        self.detector = None
        self.flash_on = False
        self.anomaly_start = {}                    # subsystem -> message number
        self.hist = {sub: {"v": deque(maxlen=HISTORY), "sp": deque(maxlen=HISTORY),
                           "flag": deque(maxlen=HISTORY)} for sub in SUBSYSTEMS}
        self.cards = {}
        self.last = None

        self._build_top()
        self._build_banner()
        self._build_rows()
        self._build_table()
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
        self.banner = tk.Label(self.root, text="", font=("Helvetica", 18, "bold"),
                               fg="white", bg=IDLE, pady=8)
        self.banner.pack(fill="x", padx=16, pady=(10, 0))
        self.label_line = tk.Label(self.root, text="", bg=BG, fg=MUTED, anchor="w")
        self.label_line.pack(fill="x", padx=18, pady=(2, 0))

    def _build_rows(self):
        """One horizontal row per subsystem, stacked top to bottom."""
        for sub in SUBSYSTEMS:
            info = INFO[sub]
            outer = tk.Frame(self.root, bg=info["color"])
            outer.pack(fill="x", padx=16, pady=(8, 0))
            row = tk.Frame(outer, bg=CARD, padx=12, pady=8)
            row.pack(fill="x", padx=(5, 0))           # coloured strip on the left

            # left: status + data
            left = tk.Frame(row, bg=CARD, width=300)
            left.pack(side="left", fill="y")
            head = tk.Frame(left, bg=CARD)
            head.pack(fill="x")
            tk.Label(head, text=LABELS[sub], font=("Helvetica", 15, "bold"),
                     bg=CARD, fg=INK).pack(side="left")
            badge = tk.Label(head, text="—", font=("Helvetica", 11, "bold"),
                             fg="white", bg=IDLE, padx=8, pady=2)
            badge.pack(side="left", padx=10)
            vrow = tk.Frame(left, bg=CARD)
            vrow.pack(fill="x")
            value = tk.Label(vrow, text="--", font=("Menlo", 22, "bold"), bg=CARD, fg=INK)
            value.pack(side="left")
            tk.Label(vrow, text=" " + info["unit"], bg=CARD, fg=MUTED).pack(side="left")
            setpoint = tk.Label(left, text="Set-point --", bg=CARD, fg=MUTED, anchor="w")
            setpoint.pack(fill="x")
            extras = {}
            for label, key in info["extras"]:
                r = tk.Frame(left, bg=CARD)
                r.pack(fill="x")
                tk.Label(r, text=label, bg=CARD, fg=MUTED).pack(side="left")
                extras[key] = tk.Label(r, text="--", bg=CARD, fg=INK, font=("Menlo", 11))
                extras[key].pack(side="left", padx=8)
            score_lbl = tk.Label(left, text="Anomaly score --", bg=CARD, fg=INK, anchor="w")
            score_lbl.pack(fill="x", pady=(4, 0))
            bar = tk.Canvas(left, width=BAR_W, height=BAR_H, bg="#eef1f4", highlightthickness=0)
            bar.pack(anchor="w")
            fault = tk.Label(left, text="", bg=CARD, fg=BAD, anchor="w", justify="left",
                             font=("Helvetica", 11, "bold"), wraplength=300)
            fault.pack(fill="x", pady=(4, 0))

            # middle: graph
            graph = tk.Canvas(row, width=GRAPH_W, height=GRAPH_H, bg=CARD,
                              highlightbackground=LINE, highlightthickness=1)
            graph.pack(side="left", padx=12)

            # right: this subsystem's anomaly log
            logf = tk.Frame(row, bg=CARD)
            logf.pack(side="left", fill="both", expand=True)
            tk.Label(logf, text="ANOMALY LOG", bg=CARD, fg=MUTED, anchor="w",
                     font=("Helvetica", 10, "bold")).pack(fill="x")
            log = tk.Listbox(logf, height=6, font=("Menlo", 10), bd=0,
                             highlightthickness=1, highlightbackground=LINE,
                             activestyle="none")
            log.pack(fill="both", expand=True)

            self.cards[sub] = {"badge": badge, "fault": fault, "value": value,
                               "setpoint": setpoint, "extras": extras, "graph": graph,
                               "score": score_lbl, "bar": bar, "log": log}

    def _build_table(self):
        """The vertical scoreboard: one row per anomaly type, grouped."""
        frame = tk.LabelFrame(self.root, text=" Scoreboard (needs fault labels) ",
                              bg=CARD, fg=INK, padx=8, pady=6)
        frame.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        cols = ("TP", "TN", "FP", "FN", "Precision", "Recall", "F1", "Name correct")
        self.table = ttk.Treeview(frame, columns=cols, height=12)
        self.table.heading("#0", text="Anomaly", anchor="w")
        self.table.column("#0", width=260, anchor="w")
        for c in cols:
            self.table.heading(c, text=c)
            self.table.column(c, width=95, anchor="center")
        self.table.tag_configure("group", font=("Helvetica", 12, "bold"))
        self.table.pack(fill="both", expand=True)
        self.table_ids = []

    def draw_table(self):
        self.table.delete(*self.table_ids)
        self.table_ids = []
        for row in table_rows(self.detector):
            if row is None:                                  # empty line between groups
                self.table_ids.append(self.table.insert("", "end", text="", values=()))
                continue
            label, b, name, group = row
            values = (b.tp, b.tn, b.fp, b.fn, f"{b.precision():.2f}", f"{b.recall():.2f}",
                      f"{b.f1():.2f}", name)
            self.table_ids.append(self.table.insert("", "end", text=label, values=values,
                                                    tags=("group",) if group else ()))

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
        for c in self.cards.values():
            c["log"].delete(0, "end")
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
                                 "Check the BROKER setting in recieve.py and your network.")
            self.show_idle()
            return
        self.status.config(text=f"Live: {self.source.broker} / {stream} - waiting for data",
                           fg=OK)
        self._running(True)

    def start_file(self):
        path = filedialog.askopenfilename(title="Saved messages (.jsonl)",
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
            for sub in SUBSYSTEMS:
                h = self.hist[sub]
                h["v"].append(r["features"][INFO[sub]["key"]])
                h["sp"].append(r["setpoints"].get(INFO[sub]["key"]))
                h["flag"].append(r["flags"][sub])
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
        """Each subsystem writes to the log in its own card."""
        stamp = time.strftime("%H:%M:%S")
        for sub in SUBSYSTEMS:
            log = self.cards[sub]["log"]
            if r["flags"][sub] and sub not in self.anomaly_start:
                self.anomaly_start[sub] = r["n"]
                log.insert("end", f"{stamp} ANOMALY: {r['names'].get(sub, '?')}")
                log.itemconfig("end", fg=BAD)
                log.insert("end", f"         {r['reasons'][sub]}")
                log.itemconfig("end", fg=MUTED)
                log.see("end")
            elif not r["flags"][sub] and sub in self.anomaly_start:
                dur = r["n"] - self.anomaly_start.pop(sub)
                log.insert("end", f"{stamp} normal again after {dur} s")
                log.itemconfig("end", fg=OK)
                log.see("end")

    # ------------------------------------------------------------ drawing
    def show_idle(self):
        self.banner.config(text="Waiting for data", bg=IDLE)
        self.label_line.config(text="")

    def redraw(self):
        r, d = self.last, self.detector
        bad = [f"{LABELS[s]} ({r['names'].get(s, '?')})" for s in SUBSYSTEMS if r["flags"][s]]
        if bad:
            self.banner.config(text="⚠  ANOMALY:  " + ",  ".join(bad))
        else:
            self.banner.config(text="✓  SYSTEM NORMAL", bg=OK)

        if r["faults"] is None:
            self.label_line.config(text=f"{r['n']} messages   |   no fault labels in this stream")
        else:
            truth = ", ".join(r["faults"]) if r["faults"] else "none"
            self.label_line.config(text=f"{r['n']} messages   |   simulator's real fault now: "
                                        f"{truth}   ->   {r['result']}")
        for sub in SUBSYSTEMS:
            self.draw_card(sub, r)
        self.draw_table()

    def draw_card(self, sub, r):
        c, info, f = self.cards[sub], INFO[sub], r["features"]
        flag = r["flags"][sub]

        # status
        c["badge"].config(text="ANOMALY" if flag else "NORMAL", bg=BAD if flag else OK)
        c["fault"].config(text=(f"Likely fault: {r['names'].get(sub, '?')}\n"
                                f"Reason: {r['reasons'][sub]}") if flag else "")

        # data
        c["value"].config(text=info["fmt"].format(f[info["key"]]), fg=BAD if flag else INK)
        sp = r["setpoints"].get(info["key"])
        text = "Set-point " + (info["fmt"].format(sp) if sp is not None else "--")
        if info["key"] in NORMAL_RANGES:
            lo, hi = NORMAL_RANGES[info["key"]]
            text += f"    |    Normal range {lo:g}–{hi:g} {info['unit']}"
        c["setpoint"].config(text=text)
        for key, lbl in c["extras"].items():
            lbl.config(text=f"{f[key] * 100:.1f} %")
        self.draw_graph(sub)

        # detection
        t_high = self.detector.thresholds[sub]["t_high"]
        score = r["scores"][sub]
        c["score"].config(text=f"Anomaly score {score:.2f}   (alarm at {t_high:.2f})")
        bar = c["bar"]
        bar.delete("all")
        full = t_high * 2
        bar.create_rectangle(0, 0, min(score / full, 1) * BAR_W, BAR_H,
                             fill=BAD if flag else info["color"], outline="")
        x = t_high / full * BAR_W
        bar.create_line(x, 0, x, BAR_H, fill=INK, width=2)


    def draw_graph(self, sub):
        g, h, color = self.cards[sub]["graph"], self.hist[sub], INFO[sub]["color"]
        g.delete("all")
        vals = list(h["v"])
        if len(vals) < 2:
            return
        sps = [s for s in h["sp"] if s is not None]
        lo, hi = min(vals + sps), max(vals + sps)
        if hi - lo < 1e-9:
            hi, lo = hi + 1, lo - 1
        pad = (hi - lo) * 0.1
        lo, hi = lo - pad, hi + pad
        step = GRAPH_W / (HISTORY - 1)

        def x(i):
            return GRAPH_W - (len(vals) - 1 - i) * step

        def y(v):
            return GRAPH_H - (v - lo) / (hi - lo) * GRAPH_H

        for i, fl in enumerate(h["flag"]):          # red background = anomaly
            if fl:
                g.create_rectangle(x(i) - step / 2, 0, x(i) + step / 2, GRAPH_H,
                                   fill=BAD_LIGHT, outline="")
        sp_pts = [(x(i), y(s)) for i, s in enumerate(h["sp"]) if s is not None]
        if len(sp_pts) > 1:
            g.create_line(*[c for p in sp_pts for c in p], fill=MUTED, dash=(4, 3))
        key = INFO[sub]["key"]
        if key in NORMAL_RANGES:                    # normal-range limits, if in view
            for lim in NORMAL_RANGES[key]:
                if lo <= lim <= hi:
                    g.create_line(0, y(lim), GRAPH_W, y(lim), fill=BAD, dash=(2, 4))
        g.create_line(*[c for i, v in enumerate(vals) for c in (x(i), y(v))],
                      fill=color, width=2)
        fmt = INFO[sub]["fmt"]
        g.create_text(4, 2, text=fmt.format(hi), anchor="nw", fill=MUTED, font=("Helvetica", 9))
        g.create_text(4, GRAPH_H - 2, text=fmt.format(lo), anchor="sw", fill=MUTED,
                      font=("Helvetica", 9))
        g.create_text(GRAPH_W - 4, GRAPH_H - 2, text=f"last {len(vals)} s", anchor="se",
                      fill=MUTED, font=("Helvetica", 9))


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
