from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections import deque
from tkinter import ttk
from typing import Any

import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

from metrics import build_measurement_rows, summarize_result
from ping_service import run_ping

# ── Constants ──────────────────────────────────────────────────────────────

_HISTORY_LIMIT       = 5
_POLL_INTERVAL_MS    = 100
_CONTINUOUS_DELAY_MS = 2000

# ── Colour palette ─────────────────────────────────────────────────────────

BG       = "#0e0e1a"
PANEL    = "#161626"
CARD     = "#1c1c30"
INPUT_BG = "#1e1e38"
ACCENT   = "#4f9eff"
SUCCESS  = "#00c9a7"
DANGER   = "#ff5252"
WARNING  = "#ffb347"
TEXT     = "#dde0f5"
DIMMED   = "#66668a"
BORDER   = "#2a2a44"

FONT_SM  = ("Segoe UI", 9)
FONT_REG = ("Segoe UI", 11)
FONT_MED = ("Segoe UI", 12)
FONT_NUM = ("Segoe UI", 18, "bold")

# Maps state name → (colour, label) for the header indicator dot.
_INDICATOR: dict[str, tuple[str, str]] = {
    "running": (WARNING, "PING…"),
    "ok":      (SUCCESS, "OK"),
    "error":   (DANGER,  "ОШИБКА"),
    "idle":    (DIMMED,  "IDLE"),
}


# ── Module-level helpers ───────────────────────────────────────────────────

def _ms_str(value: float | None) -> str:
    """Format a latency value for display, returning '—' when absent."""
    return f"{value} мс" if value is not None else "—"


def _fmt_time(timestamp: str) -> str:
    """Extract HH:MM:SS from an ISO-8601 timestamp string."""
    return timestamp.split("T")[-1] if "T" in timestamp else timestamp


# ── Matplotlib theme setup ─────────────────────────────────────────────────

def _configure_matplotlib() -> None:
    plt.rcParams.update({
        "figure.facecolor": CARD,
        "axes.facecolor":   INPUT_BG,
        "axes.edgecolor":   BORDER,
        "axes.labelcolor":  DIMMED,
        "axes.titlecolor":  TEXT,
        "axes.titlesize":   12,
        "axes.labelsize":   10,
        "xtick.color":      DIMMED,
        "ytick.color":      DIMMED,
        "xtick.labelsize":  9,
        "ytick.labelsize":  9,
        "text.color":       TEXT,
        "grid.color":       BORDER,
        "grid.linewidth":   0.8,
        "legend.facecolor": CARD,
        "legend.edgecolor": BORDER,
        "legend.fontsize":  9,
    })


# ── ttk theme setup ────────────────────────────────────────────────────────

def _apply_ttk_style(root: tk.Tk) -> None:
    s = ttk.Style(root)
    s.theme_use("clam")

    s.configure(".",
        background=BG, foreground=TEXT,
        fieldbackground=INPUT_BG, bordercolor=BORDER,
        troughcolor=PANEL, selectbackground=ACCENT,
        selectforeground="white", font=FONT_REG,
    )
    s.configure("TFrame", background=BG)
    s.configure("TLabel", background=BG, foreground=TEXT, font=FONT_REG)

    for name, bg, active_bg in [
        ("Ping.TButton", ACCENT,    "#3a88ef"),
        ("Cont.TButton", "#6c47ff", "#5535d4"),
        ("Stop.TButton", DANGER,    "#dd3333"),
    ]:
        s.configure(name,
            background=bg, foreground="white",
            font=("Segoe UI", 11, "bold"),
            padding=(20, 10), relief="flat", borderwidth=0,
        )
        s.map(name,
            background=[("active", active_bg), ("disabled", CARD)],
            foreground=[("disabled", DIMMED)],
        )

    s.configure("Treeview",
        background=CARD, foreground=TEXT,
        fieldbackground=CARD, bordercolor=BORDER,
        font=FONT_REG, rowheight=38,
    )
    s.configure("Treeview.Heading",
        background=PANEL, foreground=ACCENT,
        font=("Segoe UI", 11, "bold"),
        relief="flat", borderwidth=0, padding=10,
    )
    s.map("Treeview",
        background=[("selected", ACCENT)],
        foreground=[("selected", "white")],
    )


# ── Widget factory helpers ─────────────────────────────────────────────────

def _tk_entry(parent: tk.Widget, textvariable: tk.Variable,
              width: int, font: tuple = FONT_MED) -> tk.Entry:
    return tk.Entry(
        parent, textvariable=textvariable, width=width,
        bg=INPUT_BG, fg=TEXT, insertbackground=TEXT,
        relief="flat", font=font,
        highlightthickness=1,
        highlightcolor=ACCENT, highlightbackground=BORDER,
    )


def _tk_spinbox(parent: tk.Widget, textvariable: tk.Variable,
                width: int, **kw: Any) -> tk.Spinbox:
    return tk.Spinbox(
        parent, textvariable=textvariable, width=width,
        bg=INPUT_BG, fg=TEXT, buttonbackground=PANEL,
        relief="flat", font=FONT_MED,
        highlightthickness=1,
        highlightcolor=ACCENT, highlightbackground=BORDER,
        **kw,
    )


# ── Main application class ─────────────────────────────────────────────────

class MonitorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Network Monitor")
        self.root.configure(bg=BG)
        self.root.minsize(1280, 820)

        _configure_matplotlib()
        _apply_ttk_style(root)

        self._result_queue: queue.Queue = queue.Queue()
        self._history: deque[dict] = deque(maxlen=_HISTORY_LIMIT)
        self._is_running    = False
        self._continuous    = False
        self._continuous_job: str | None = None

        self._build_ui()
        self._poll_queue()

    # ── UI construction ────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        self._build_header()
        self._build_controls()
        self._build_stats_row()
        self._build_main_area()
        self._build_statusbar()

    def _build_header(self) -> None:
        hdr = tk.Frame(self.root, bg=PANEL, height=62)
        hdr.pack(fill=tk.X)
        hdr.pack_propagate(False)

        tk.Label(
            hdr, text="◈  NETWORK MONITOR",
            font=("Segoe UI", 17, "bold"), bg=PANEL, fg=ACCENT,
        ).pack(side=tk.LEFT, padx=24, pady=14)

        right = tk.Frame(hdr, bg=PANEL)
        right.pack(side=tk.RIGHT, padx=24, pady=14)

        self._dot_label = tk.Label(right, text="●", font=("Segoe UI", 15),
                                   bg=PANEL, fg=DIMMED)
        self._dot_label.pack(side=tk.LEFT, padx=(0, 6))

        self._dot_text = tk.Label(right, text="IDLE",
                                  font=("Segoe UI", 10, "bold"), bg=PANEL, fg=DIMMED)
        self._dot_text.pack(side=tk.LEFT)

    def _build_controls(self) -> None:
        outer = tk.Frame(self.root, bg=PANEL)
        outer.pack(fill=tk.X, padx=16, pady=(10, 0))

        inner = tk.Frame(outer, bg=PANEL)
        inner.pack(fill=tk.X, padx=14, pady=14)

        for col, text in enumerate(["ХОСТ / URL", "ПАКЕТОВ", "ТАЙМАУТ (МС)"]):
            tk.Label(inner, text=text, font=FONT_SM, bg=PANEL, fg=DIMMED).grid(
                row=0, column=col, sticky=tk.W,
                padx=(0, 0) if col == 0 else (20, 0),
            )

        self._host_var = tk.StringVar(value="google.com")
        host_entry = _tk_entry(inner, self._host_var, 46, font=("Segoe UI", 13))
        host_entry.grid(row=1, column=0, sticky=tk.EW, padx=(0, 14), pady=(4, 0))
        host_entry.bind("<Return>", lambda _e: self._start_single())

        self._count_var = tk.IntVar(value=4)
        _tk_spinbox(inner, self._count_var, 6, from_=1, to=32).grid(
            row=1, column=1, padx=(20, 14), pady=(4, 0),
        )

        self._timeout_var = tk.IntVar(value=1000)
        _tk_spinbox(inner, self._timeout_var, 8,
                    from_=100, to=10000, increment=100).grid(
            row=1, column=2, padx=(20, 28), pady=(4, 0),
        )

        btn_frame = tk.Frame(inner, bg=PANEL)
        btn_frame.grid(row=1, column=3, pady=(4, 0))

        self._btn_ping = ttk.Button(btn_frame, text="▶  PING",
                                    style="Ping.TButton", command=self._start_single)
        self._btn_ping.pack(side=tk.LEFT, padx=(0, 8))

        self._btn_continuous = ttk.Button(btn_frame, text="↺  НЕПРЕРЫВНО",
                                          style="Cont.TButton",
                                          command=self._start_continuous)
        self._btn_continuous.pack(side=tk.LEFT, padx=(0, 8))

        self._btn_stop = ttk.Button(btn_frame, text="■  СТОП",
                                    style="Stop.TButton", command=self._stop,
                                    state=tk.DISABLED)
        self._btn_stop.pack(side=tk.LEFT)

        inner.columnconfigure(0, weight=1)

    def _build_stats_row(self) -> None:
        frame = tk.Frame(self.root, bg=BG)
        frame.pack(fill=tk.X, padx=16, pady=(12, 0))

        self._stat_vars: dict[str, tk.StringVar] = {}
        for key, label, color in [
            ("avg",  "AVG ЗАДЕРЖКА", ACCENT),
            ("min",  "MIN ЗАДЕРЖКА", SUCCESS),
            ("max",  "MAX ЗАДЕРЖКА", WARNING),
            ("loss", "ПОТЕРИ",       DANGER),
        ]:
            card = tk.Frame(frame, bg=CARD)
            card.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

            tk.Label(card, text=label, font=FONT_SM, bg=CARD, fg=DIMMED).pack(
                anchor=tk.W, padx=18, pady=(14, 2),
            )
            var = tk.StringVar(value="—")
            self._stat_vars[key] = var
            tk.Label(card, textvariable=var, font=FONT_NUM, bg=CARD, fg=color).pack(
                anchor=tk.W, padx=18, pady=(0, 14),
            )

    def _build_main_area(self) -> None:
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)

        self._build_history_panel(main)
        self._build_charts_panel(main)

    def _build_history_panel(self, parent: tk.Frame) -> None:
        left = tk.Frame(parent, bg=CARD, width=480)
        left.pack(side=tk.LEFT, fill=tk.BOTH, padx=(0, 10))
        left.pack_propagate(False)

        tk.Label(left, text="ПОСЛЕДНИЕ ЗАПРОСЫ",
                 font=("Segoe UI", 10, "bold"), bg=CARD, fg=DIMMED).pack(
            anchor=tk.W, padx=14, pady=(14, 4),
        )

        tree_frame = tk.Frame(left, bg=CARD)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 10))

        cols = ("host", "avg_ms", "loss", "time")
        self._tree = ttk.Treeview(tree_frame, columns=cols, show="headings")
        for col, heading, w, anchor in [
            ("host",   "Хост",    190, tk.W),
            ("avg_ms", "Avg, мс",  90, tk.CENTER),
            ("loss",   "Потери",   90, tk.CENTER),
            ("time",   "Время",   100, tk.CENTER),
        ]:
            self._tree.heading(col, text=heading)
            self._tree.column(col, width=w, anchor=anchor)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical",
                            command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self._tree.pack(fill=tk.BOTH, expand=True)

    def _build_charts_panel(self, parent: tk.Frame) -> None:
        right = tk.Frame(parent, bg=BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._lat_canvas  = self._build_chart_card(right, top=True)
        self._loss_canvas = self._build_chart_card(right, top=False)

    def _build_chart_card(self, parent: tk.Frame, *, top: bool) -> FigureCanvasTkAgg:
        title = "ЗАДЕРЖКА (последний хост)" if top else "ПОТЕРИ ПАКЕТОВ (история)"
        card = tk.Frame(parent, bg=CARD)
        card.pack(fill=tk.BOTH, expand=True, pady=(0, 10) if top else 0)

        tk.Label(card, text=title, font=("Segoe UI", 10, "bold"),
                 bg=CARD, fg=DIMMED).pack(anchor=tk.W, padx=14, pady=(12, 2))

        fig, ax = plt.subplots(figsize=(7, 3.4))
        fig.patch.set_facecolor(CARD)
        canvas = FigureCanvasTkAgg(fig, master=card)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        if top:
            self._lat_fig, self._lat_ax, self._lat_canvas = fig, ax, canvas
            self._refresh_latency_chart([], "")
        else:
            self._loss_fig, self._loss_ax, self._loss_canvas = fig, ax, canvas
            self._refresh_loss_chart()

        return canvas

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self.root, bg=PANEL, height=34)
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        bar.pack_propagate(False)
        self._status_var = tk.StringVar(value="Готов к работе.")
        tk.Label(bar, textvariable=self._status_var,
                 font=FONT_SM, bg=PANEL, fg=DIMMED, anchor=tk.W).pack(
            fill=tk.X, padx=18, pady=8,
        )

    # ── Status indicator ───────────────────────────────────────────────────

    def _set_indicator(self, state: str) -> None:
        color, text = _INDICATOR.get(state, _INDICATOR["idle"])
        self._dot_label.configure(fg=color)
        self._dot_text.configure(fg=color, text=text)

    # ── Button state helpers ───────────────────────────────────────────────

    def _set_buttons_busy(self) -> None:
        self._btn_ping.configure(state=tk.DISABLED)
        self._btn_continuous.configure(state=tk.DISABLED)

    def _set_buttons_idle(self) -> None:
        self._btn_ping.configure(state=tk.NORMAL)
        self._btn_continuous.configure(state=tk.NORMAL)
        self._btn_stop.configure(state=tk.DISABLED)

    # ── Button handlers ────────────────────────────────────────────────────

    def _start_single(self) -> None:
        if not self._is_running:
            self._run_ping_async()

    def _start_continuous(self) -> None:
        if self._is_running:
            return
        self._continuous = True
        self._btn_stop.configure(state=tk.NORMAL)
        self._set_buttons_busy()
        self._run_ping_async()

    def _stop(self) -> None:
        self._continuous = False
        if self._continuous_job is not None:
            self.root.after_cancel(self._continuous_job)
            self._continuous_job = None
        self._set_buttons_idle()
        self._set_indicator("idle")
        self._set_status("Остановлено.")

    # ── Ping logic ─────────────────────────────────────────────────────────

    def _run_ping_async(self) -> None:
        host = self._host_var.get().strip()
        if not host:
            self._set_status("Введите хост.")
            return

        self._is_running = True
        self._set_buttons_busy()
        self._set_indicator("running")
        self._set_status(f"Пингую {host}…")

        threading.Thread(
            target=self._ping_worker,
            args=(host, self._count_var.get(), self._timeout_var.get()),
            daemon=True,
        ).start()

    def _ping_worker(self, host: str, count: int, timeout_ms: int) -> None:
        try:
            result = run_ping(host, count=count, timeout_ms=timeout_ms)
            self._result_queue.put(
                ("ok", summarize_result(result), build_measurement_rows(result))
            )
        except Exception as exc:
            self._result_queue.put(("error", str(exc), []))

    # ── Queue polling ──────────────────────────────────────────────────────

    def _poll_queue(self) -> None:
        try:
            while True:
                self._handle_result(self._result_queue.get_nowait())
        except queue.Empty:
            pass
        self.root.after(_POLL_INTERVAL_MS, self._poll_queue)

    def _handle_result(self, item: tuple) -> None:
        self._is_running = False
        kind = item[0]

        if kind == "error":
            self._set_indicator("error")
            self._set_status(f"Ошибка: {item[1]}")
            if not self._continuous:
                self._set_buttons_idle()
            else:
                self._schedule_next()
            return

        _, summary, measurements = item
        self._history.append({"summary": summary, "measurements": measurements})

        self._refresh_stats(summary)
        self._refresh_table()
        self._refresh_latency_chart(measurements, str(summary["host"]))
        self._refresh_loss_chart()

        avg  = summary["avg_latency_ms"]
        loss = summary["packet_loss_percent"]
        self._set_indicator("ok")
        self._set_status(
            f"{summary['host']}  │  avg {_ms_str(avg)}  │  "
            f"потери {loss}%  │  {summary['timestamp']}"
        )

        if not self._continuous:
            self._set_buttons_idle()
        else:
            self._schedule_next()

    def _schedule_next(self) -> None:
        if self._continuous:
            self._set_indicator("running")
            self._continuous_job = self.root.after(
                _CONTINUOUS_DELAY_MS, self._run_ping_async,
            )

    # ── Stats cards ────────────────────────────────────────────────────────

    def _refresh_stats(self, summary: dict) -> None:
        self._stat_vars["avg"].set(_ms_str(summary["avg_latency_ms"]))
        self._stat_vars["min"].set(_ms_str(summary["min_latency_ms"]))
        self._stat_vars["max"].set(_ms_str(summary["max_latency_ms"]))
        self._stat_vars["loss"].set(f"{summary['packet_loss_percent']}%")

    # ── History table ──────────────────────────────────────────────────────

    def _refresh_table(self) -> None:
        self._tree.delete(*self._tree.get_children())
        for entry in reversed(self._history):
            s = entry["summary"]
            self._tree.insert("", tk.END, values=(
                s["host"],
                _ms_str(s["avg_latency_ms"]).replace(" мс", ""),
                f"{s['packet_loss_percent']}%",
                _fmt_time(str(s["timestamp"])),
            ))

    # ── Chart helpers ──────────────────────────────────────────────────────

    def _style_ax(self, ax: Any, title: str,
                  xlabel: str, ylabel: str) -> None:
        ax.set_facecolor(INPUT_BG)
        ax.set_title(title, fontsize=12, color=TEXT, pad=8)
        ax.set_xlabel(xlabel, fontsize=10, color=DIMMED, labelpad=6)
        ax.set_ylabel(ylabel, fontsize=10, color=DIMMED, labelpad=6)
        ax.tick_params(colors=DIMMED, labelsize=9)
        for spine in ax.spines.values():
            spine.set_edgecolor(BORDER)
        ax.grid(True, color=BORDER, linewidth=0.8, alpha=0.7, zorder=0)

    def _refresh_latency_chart(self, measurements: list[dict], host: str) -> None:
        ax = self._lat_ax
        ax.clear()
        title = f"Задержка — {host}" if host else "Нет данных"
        self._style_ax(ax, title, "Пакет №", "Задержка, мс")

        x = [int(r["sequence"])           for r in measurements if r["response_time_ms"] is not None]
        y = [float(r["response_time_ms"]) for r in measurements if r["response_time_ms"] is not None]

        if x and y:
            ax.plot(x, y, marker="o", linewidth=2.2, markersize=8,
                    color=ACCENT, zorder=3)
            ax.fill_between(x, y, alpha=0.15, color=ACCENT, zorder=2)
            avg_val = sum(y) / len(y)
            ax.axhline(avg_val, color=WARNING, linewidth=1.4,
                       linestyle="--", alpha=0.8,
                       label=f"avg  {avg_val:.1f} мс", zorder=4)
            ax.legend(loc="upper right")
        else:
            ax.text(0.5, 0.5, "Нет данных", ha="center", va="center",
                    transform=ax.transAxes, color=DIMMED, fontsize=13)

        self._lat_fig.tight_layout(pad=2.2)
        self._lat_canvas.draw_idle()

    def _refresh_loss_chart(self) -> None:
        ax = self._loss_ax
        ax.clear()
        self._style_ax(ax, "Потери пакетов", "Хост", "Потери, %")
        ax.set_ylim(0, 100)

        hosts  = [e["summary"]["host"]                       for e in self._history]
        losses = [float(e["summary"]["packet_loss_percent"]) for e in self._history]

        if not hosts:
            ax.text(0.5, 0.5, "Нет данных", ha="center", va="center",
                    transform=ax.transAxes, color=DIMMED, fontsize=13)
        else:
            colors = [DANGER if loss > 0 else SUCCESS for loss in losses]
            bars = ax.bar(hosts, losses, color=colors,
                          edgecolor=BORDER, linewidth=0.8, width=0.5, zorder=3)
            for bar, loss in zip(bars, losses):
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    max(loss, 3) + 1.5,
                    f"{loss:.0f}%",
                    ha="center", va="bottom",
                    fontsize=10, fontweight="bold", color=TEXT, zorder=4,
                )
            plt.setp(ax.get_xticklabels(), rotation=15, ha="right", fontsize=9)

        self._loss_fig.tight_layout(pad=2.2)
        self._loss_canvas.draw_idle()

    # ── Status text ────────────────────────────────────────────────────────

    def _set_status(self, text: str) -> None:
        self._status_var.set(text)


# ── Entry point ────────────────────────────────────────────────────────────

def run_gui() -> None:
    root = tk.Tk()
    MonitorApp(root)
    root.mainloop()


if __name__ == "__main__":
    run_gui()
