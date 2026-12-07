# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX Trading Bot — Desktop GUI
Десктопное приложение: Старт/Стоп, переключение PAPER/LIVE,
сигналы, позиции, сделки, логи, настройки.
Запуск: двойной клик VORTEX.pyw или python gui.py
"""

import sys
import os
import time
import threading
import logging
import yaml
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, filedialog
import csv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")

# ═══════════════════════════════════════════════════════════
#  ЦВЕТА
# ═══════════════════════════════════════════════════════════

C = {
    "bg":       "#0d1117",
    "bg2":      "#161b22",
    "bg3":      "#21262d",
    "border":   "#30363d",
    "text":     "#c9d1d9",
    "dim":      "#8b949e",
    "blue":     "#58a6ff",
    "green":    "#3fb950",
    "red":      "#f85149",
    "yellow":   "#d29922",
    "orange":   "#d18616",
    "purple":   "#bc8cff",
}

REGIME_COLORS = {
    "trend_up":   C["green"],
    "trend_down": C["red"],
    "ranging":    C["yellow"],
    "volatile":   C["orange"],
    "squeeze":    C["purple"],
}

# ═══════════════════════════════════════════════════════════
#  LOG HANDLER
# ═══════════════════════════════════════════════════════════

class GuiLogHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.buffer: list[str] = []
        self._max = 2000

    def emit(self, record):
        msg = self.format(record)
        self.buffer.append(msg)
        if len(self.buffer) > self._max:
            del self.buffer[:len(self.buffer) - self._max]

gui_log_handler = GuiLogHandler()
gui_log_handler.setLevel(logging.INFO)
gui_log_handler.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S"
))

# ═══════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════

def load_config() -> dict:
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}

def save_config(config: dict):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.dump(config, f, default_flow_style=False, allow_unicode=True)

# ═══════════════════════════════════════════════════════════
#  MAIN APP
# ═══════════════════════════════════════════════════════════

class VortexApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("VORTEX Trading Bot")
        self.root.geometry("1200x780")
        self.root.minsize(1000, 650)
        self.root.configure(bg=C["bg"])

        self.config = load_config()
        self.engine = None
        self.running = False
        self._log_index = 0

        logging.getLogger().addHandler(gui_log_handler)

        self._build_header()
        self._build_tabs()
        self._build_tab_dashboard()
        self._build_tab_signals()
        self._build_tab_positions()
        self._build_tab_trades()
        self._build_tab_analytics()
        self._build_tab_ai()
        self._build_tab_backtest()
        self._build_tab_logs()
        self._build_tab_settings()

        self._refresh()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ─────────────────────────────────────────────────
    #  HEADER
    # ─────────────────────────────────────────────────

    def _build_header(self):
        hdr = tk.Frame(self.root, bg=C["bg2"], height=60)
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)

        # Logo
        tk.Label(hdr, text="  VORTEX", font=("Segoe UI", 16, "bold"),
                 fg=C["blue"], bg=C["bg2"]).pack(side="left", padx=(12, 0))
        tk.Label(hdr, text="Trading Bot", font=("Segoe UI", 10),
                 fg=C["dim"], bg=C["bg2"]).pack(side="left", padx=(6, 0))

        # ── Правая часть ──
        right = tk.Frame(hdr, bg=C["bg2"])
        right.pack(side="right", padx=12)

        # Кнопки СТАРТ / СТОП
        self.btn_start = tk.Button(
            right, text="  СТАРТ  ", font=("Segoe UI", 11, "bold"),
            fg="#fff", bg="#238636", activebackground="#2ea043",
            relief="flat", cursor="hand2", command=self._start_bot)
        self.btn_start.pack(side="left", padx=4)

        self.btn_stop = tk.Button(
            right, text="  СТОП  ", font=("Segoe UI", 11, "bold"),
            fg="#fff", bg=C["red"], activebackground="#da3633",
            relief="flat", cursor="hand2", command=self._stop_bot, state="disabled")
        self.btn_stop.pack(side="left", padx=(4, 16))

        # ── Переключатель PAPER / LIVE ──
        mode_frame = tk.Frame(right, bg=C["bg2"])
        mode_frame.pack(side="left", padx=(0, 16))

        self.btn_paper = tk.Button(
            mode_frame, text=" PAPER ", font=("Segoe UI", 10, "bold"),
            fg="#000", bg=C["yellow"], relief="flat", cursor="hand2",
            command=lambda: self._switch_mode(True))
        self.btn_paper.pack(side="left")

        self.btn_live = tk.Button(
            mode_frame, text=" LIVE ", font=("Segoe UI", 10, "bold"),
            fg=C["dim"], bg=C["bg3"], relief="flat", cursor="hand2",
            command=lambda: self._switch_mode(False))
        self.btn_live.pack(side="left")

        self._update_mode_buttons()

        # ── Статус ──
        status_frame = tk.Frame(right, bg=C["bg2"])
        status_frame.pack(side="left", padx=(0, 8))

        self.status_dot = tk.Label(status_frame, text="\u25cf", font=("Segoe UI", 14),
                                   fg=C["dim"], bg=C["bg2"])
        self.status_dot.pack(side="left")

        self.status_label = tk.Label(status_frame, text="Остановлен",
                                     font=("Segoe UI", 10),
                                     fg=C["dim"], bg=C["bg2"])
        self.status_label.pack(side="left", padx=(4, 8))

        self.scan_label = tk.Label(status_frame, text="",
                                   font=("Segoe UI", 9), fg=C["dim"], bg=C["bg2"])
        self.scan_label.pack(side="left")

        # ── Звонок уведомлений ──
        notif_frame = tk.Frame(right, bg=C["bg2"])
        notif_frame.pack(side="left", padx=(8, 0))

        self._sound_on = tk.BooleanVar(value=True)
        self.btn_sound = tk.Checkbutton(
            notif_frame, text="🔔", font=("Segoe UI", 12),
            variable=self._sound_on, fg=C["yellow"], bg=C["bg2"],
            selectcolor=C["bg2"], activebackground=C["bg2"],
            indicatoron=False, relief="flat", cursor="hand2",
            command=self._toggle_sound)
        self.btn_sound.pack(side="left")

        self._notif_badge = tk.Label(
            notif_frame, text="", font=("Segoe UI", 8, "bold"),
            fg="#fff", bg=C["red"])
        self._notif_badge.pack(side="left", padx=(2, 0))

    def _update_mode_buttons(self):
        is_paper = self.config.get("paper_mode", True)
        if is_paper:
            self.btn_paper.config(fg="#000", bg=C["yellow"])
            self.btn_live.config(fg=C["dim"], bg=C["bg3"])
        else:
            self.btn_paper.config(fg=C["dim"], bg=C["bg3"])
            self.btn_live.config(fg="#fff", bg=C["red"])

    def _switch_mode(self, paper: bool):
        if self.running:
            messagebox.showwarning("VORTEX",
                "Сначала остановите бота (СТОП), потом переключайте режим.")
            return

        if not paper:
            # Переход на LIVE
            api_key = self.config.get("exchanges", {}).get("binance", {}).get("api_key", "")
            if not api_key:
                messagebox.showwarning("VORTEX",
                    "Для LIVE режима нужны API ключи!\n\n"
                    "1. Перейдите во вкладку 'Настройки'\n"
                    "2. Введите API Key и API Secret\n"
                    "3. Нажмите 'Сохранить'\n"
                    "4. Потом переключите на LIVE")
                return

            if not messagebox.askyesno("VORTEX — ВНИМАНИЕ!",
                    "Вы переключаетесь на РЕАЛЬНУЮ торговлю!\n\n"
                    "Бот будет открывать РЕАЛЬНЫЕ позиции\n"
                    "на РЕАЛЬНЫЕ деньги на Binance Futures.\n\n"
                    "Вы уверены?"):
                return

        self.config["paper_mode"] = paper
        save_config(self.config)
        self._update_mode_buttons()

        mode_text = "PAPER (бумажная)" if paper else "LIVE (реальная)"
        messagebox.showinfo("VORTEX", f"Режим: {mode_text}\nНажмите СТАРТ для запуска.")

    def _toggle_sound(self):
        from core.alerts import alert_manager
        alert_manager.toggle_sound(self._sound_on.get())

    # ─────────────────────────────────────────────────
    #  TABS
    # ─────────────────────────────────────────────────

    def _build_tabs(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Dark.TNotebook", background=C["bg"], borderwidth=0)
        style.configure("Dark.TNotebook.Tab",
                        background=C["bg2"], foreground=C["dim"],
                        padding=[14, 6], font=("Segoe UI", 10))
        style.map("Dark.TNotebook.Tab",
                  background=[("selected", C["bg3"])],
                  foreground=[("selected", C["blue"])])

        self.notebook = ttk.Notebook(self.root, style="Dark.TNotebook")
        self.notebook.pack(fill="both", expand=True)

    # ─────────────────────────────────────────────────
    #  TAB 1: Обзор
    # ─────────────────────────────────────────────────

    def _build_tab_dashboard(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Обзор  ")

        # Карточки
        cards_frame = tk.Frame(frame, bg=C["bg"])
        cards_frame.pack(fill="x", padx=12, pady=(12, 6))

        self.dash_cards = {}
        card_defs = [
            ("pnl",       "Общий PnL"),
            ("trades",    "Сделок"),
            ("winrate",   "Winrate"),
            ("positions", "Позиции"),
            ("drawdown",  "Просадка"),
            ("risk",      "Риск"),
            ("balance",   "Баланс"),
            ("brain",     "ИИ"),
        ]
        for i, (key, label) in enumerate(card_defs):
            card = tk.Frame(cards_frame, bg=C["bg2"],
                            highlightbackground=C["border"], highlightthickness=1)
            card.grid(row=0, column=i, padx=3, pady=4, sticky="nsew")
            cards_frame.columnconfigure(i, weight=1)

            tk.Label(card, text=label, font=("Segoe UI", 8),
                     fg=C["dim"], bg=C["bg2"]).pack(pady=(6, 0))
            val = tk.Label(card, text="—", font=("Segoe UI", 16, "bold"),
                           fg=C["blue"], bg=C["bg2"])
            val.pack(pady=(0, 6))
            self.dash_cards[key] = val

        # Позиции
        tk.Label(frame, text="Открытые позиции", font=("Segoe UI", 11, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(anchor="w", padx=14, pady=(8, 2))

        cols = ("pair", "side", "entry", "pnl", "strategy", "score", "sl", "tp1", "age")
        heads = ("Пара", "Сторона", "Вход", "PnL%", "Стратегия", "Score", "SL", "TP1", "Время")
        self.dash_pos_tree = self._make_tree(frame, cols, heads, height=5)

        # Стратегии
        tk.Label(frame, text="Стратегии", font=("Segoe UI", 11, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(anchor="w", padx=14, pady=(8, 2))

        cols2 = ("name", "trades", "wins", "winrate", "pnl")
        heads2 = ("Стратегия", "Сделок", "Побед", "Winrate", "PnL%")
        self.dash_strat_tree = self._make_tree(frame, cols2, heads2, height=5)

        # ── Уведомления ──
        notif_header = tk.Frame(frame, bg=C["bg"])
        notif_header.pack(fill="x", padx=14, pady=(8, 2))

        tk.Label(notif_header, text="Уведомления", font=("Segoe UI", 11, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(side="left")

        self._notif_count_label = tk.Label(
            notif_header, text="", font=("Segoe UI", 9),
            fg=C["dim"], bg=C["bg"])
        self._notif_count_label.pack(side="right")

        notif_frame = tk.Frame(frame, bg=C["bg2"],
                               highlightbackground=C["border"], highlightthickness=1)
        notif_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        self._notif_text = tk.Text(
            notif_frame, font=("Consolas", 9), wrap="word",
            bg=C["bg2"], fg=C["text"], borderwidth=0,
            highlightthickness=0, height=6, state="disabled",
            cursor="arrow")
        self._notif_text.pack(fill="both", expand=True, padx=4, pady=4)

        self._notif_text.tag_configure("title_green", foreground="#3fb950",
                                        font=("Consolas", 9, "bold"))
        self._notif_text.tag_configure("title_red", foreground="#f85149",
                                        font=("Consolas", 9, "bold"))
        self._notif_text.tag_configure("title_blue", foreground="#58a6ff",
                                        font=("Consolas", 9, "bold"))
        self._notif_text.tag_configure("title_orange", foreground="#f0883e",
                                        font=("Consolas", 9, "bold"))
        self._notif_text.tag_configure("msg", foreground="#8b949e")
        self._notif_text.tag_configure("time", foreground="#484f58")

        self._last_notif_count = 0

    # ─────────────────────────────────────────────────
    #  TAB 2: Сигналы
    # ─────────────────────────────────────────────────

    def _build_tab_signals(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Сигналы  ")

        # Верхняя панель
        top = tk.Frame(frame, bg=C["bg"])
        top.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(top, text="Сигналы по парам — точки входа, SL, TP",
                 font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(side="left")

        self.sig_info_label = tk.Label(top, text="",
                                       font=("Segoe UI", 9), fg=C["dim"], bg=C["bg"])
        self.sig_info_label.pack(side="right")

        # Таблица — компактная с ключевыми данными
        cols = ("pair", "price", "regime", "conf", "side",
                "score", "strategy", "entry", "sl", "tp1", "rr", "reasons")
        heads = ("Пара", "Цена", "Режим", "Увер.", "Напр.",
                 "Score", "Стратегия", "Вход", "SL", "TP1", "R:R", "Причины")
        widths = (72, 75, 78, 40, 50,
                  42, 85, 75, 75, 75, 40, 220)

        self.sig_tree = self._make_tree(frame, cols, heads, height=16, widths=widths)

        # Детали — развёрнутое описание по клику
        tk.Label(frame, text="Подробности (клик по строке выше)",
                 font=("Segoe UI", 10, "bold"),
                 fg=C["dim"], bg=C["bg"]).pack(anchor="w", padx=14, pady=(6, 2))

        detail_frame = tk.Frame(frame, bg=C["bg2"],
                                highlightbackground=C["border"], highlightthickness=1)
        detail_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        self.sig_detail = scrolledtext.ScrolledText(
            detail_frame, font=("Consolas", 10), wrap="word",
            bg=C["bg2"], fg=C["text"], insertbackground=C["text"],
            borderwidth=0, highlightthickness=0, height=10, state="disabled")
        self.sig_detail.pack(fill="both", expand=True, padx=4, pady=4)

        self.sig_detail.tag_configure("header", foreground=C["blue"], font=("Consolas", 10, "bold"))
        self.sig_detail.tag_configure("good", foreground=C["green"])
        self.sig_detail.tag_configure("bad", foreground=C["red"])
        self.sig_detail.tag_configure("dim", foreground=C["dim"])
        self.sig_detail.tag_configure("yellow", foreground=C["yellow"])

        self.sig_tree.bind("<<TreeviewSelect>>", self._on_signal_select)

    def _on_signal_select(self, event):
        sel = self.sig_tree.selection()
        if not sel or not self.engine:
            return
        pair = self.sig_tree.item(sel[0])["values"][0]
        analysis = self.engine.get_pair_analysis()
        data = analysis.get(pair, {})
        if not data:
            return

        min_score = self.config.get("min_score", 60)
        self.sig_detail.config(state="normal")
        self.sig_detail.delete("1.0", "end")

        # Заголовок
        regime = data.get('regime', '?').upper().replace('_', ' ')
        conf = data.get('confidence', 0)
        self.sig_detail.insert("end",
            f"  {pair}   Цена: {data.get('price', 0):.6g}   "
            f"Режим: {regime} ({conf:.0f}%)   "
            f"Стратегии: {', '.join(data.get('active_strategies', []))}\n",
            "header")
        self.sig_detail.insert("end", "  " + "─" * 100 + "\n", "dim")

        sigs = data.get("signals", [])
        if not sigs:
            self.sig_detail.insert("end", "\n  Сигналов нет — ни одна стратегия не нашла точку входа\n", "dim")
        else:
            for i, s in enumerate(sigs):
                score = s.get('score', 0)
                side = s.get('side', '?').upper()
                strat = s.get('strategy', '?')
                entry = s.get('entry', 0)
                sl = s.get('sl', 0)
                tp1 = s.get('tp1', 0)
                tp2 = s.get('tp2', 0)
                tp3 = s.get('tp3', 0)
                atr = s.get('atr', 0)
                reasons = s.get('reasons', [])

                # R:R расчёт
                risk = abs(entry - sl) if entry and sl else 0
                reward1 = abs(tp1 - entry) if tp1 and entry else 0
                rr = f"{reward1 / risk:.1f}" if risk > 0 else "—"

                # SL в % от входа
                sl_pct = abs(entry - sl) / entry * 100 if entry > 0 else 0
                tp1_pct = abs(tp1 - entry) / entry * 100 if entry > 0 else 0
                tp2_pct = abs(tp2 - entry) / entry * 100 if entry > 0 else 0
                tp3_pct = abs(tp3 - entry) / entry * 100 if entry > 0 else 0

                passed = score >= min_score
                tag = "good" if passed else ("yellow" if score >= min_score * 0.7 else "dim")
                mark = "  ГОТОВ К ВХОДУ" if passed else ""

                self.sig_detail.insert("end", f"\n  [{strat}]  {side}  Score: {score}/100{mark}\n", tag)
                self.sig_detail.insert("end",
                    f"    Вход:  {entry:.6g}\n"
                    f"    SL:    {sl:.6g}  ({sl_pct:.2f}% от входа)\n"
                    f"    TP1:   {tp1:.6g}  ({tp1_pct:.2f}%)   R:R = {rr}\n"
                    f"    TP2:   {tp2:.6g}  ({tp2_pct:.2f}%)\n"
                    f"    TP3:   {tp3:.6g}  ({tp3_pct:.2f}%)\n"
                    f"    ATR:   {atr:.6g}\n")

                if reasons:
                    self.sig_detail.insert("end", f"    Причины: ", "dim")
                    self.sig_detail.insert("end", f"{', '.join(reasons)}\n")

        self.sig_detail.config(state="disabled")

    # ─────────────────────────────────────────────────
    #  TAB 3: Позиции
    # ─────────────────────────────────────────────────

    def _build_tab_positions(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Позиции  ")

        toolbar = tk.Frame(frame, bg=C["bg"])
        toolbar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(toolbar, text="Открытые позиции", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(side="left")

        tk.Button(toolbar, text="Закрыть выбранную", font=("Segoe UI", 9),
                  fg=C["red"], bg=C["bg3"], relief="flat",
                  cursor="hand2", command=self._close_selected).pack(side="right", padx=4)

        tk.Button(toolbar, text="Закрыть ВСЕ", font=("Segoe UI", 9),
                  fg="#fff", bg=C["red"], relief="flat",
                  cursor="hand2", command=self._close_all).pack(side="right", padx=4)

        cols = ("pair", "side", "entry", "pnl_pct", "pnl_usdt", "qty",
                "strategy", "regime", "score", "sl", "tp1", "be", "age")
        heads = ("Пара", "Сторона", "Вход", "PnL%", "PnL $", "Кол-во",
                 "Стратегия", "Режим", "Score", "SL", "TP1", "БУ", "Время")
        widths = (80, 60, 80, 60, 70, 80, 80, 70, 50, 80, 80, 35, 60)

        self.pos_tree = self._make_tree(frame, cols, heads, height=22, widths=widths)

    # ─────────────────────────────────────────────────
    #  TAB 4: Сделки
    # ─────────────────────────────────────────────────

    def _build_tab_trades(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Сделки  ")

        tk.Label(frame, text="История сделок (сохраняется на диск)",
                 font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(anchor="w", padx=14, pady=(10, 4))

        cols = ("pair", "side", "entry", "exit", "pnl_pct", "r_mult",
                "strategy", "regime", "score", "reason",
                "tp1_hit", "duration", "max_pnl", "reasons")
        heads = ("Пара", "Сторона", "Вход", "Выход", "PnL%", "R",
                 "Стратегия", "Режим", "Score", "Причина закрытия",
                 "TP1?", "Длит.", "Макс PnL%", "Причины входа")
        widths = (72, 55, 75, 75, 55, 45,
                  80, 65, 42, 80,
                  35, 55, 60, 250)
        self.trades_tree = self._make_tree(frame, cols, heads, height=26, widths=widths)

    # ─────────────────────────────────────────────────
    #  TAB 5: Аналитика
    # ─────────────────────────────────────────────────

    def _build_tab_analytics(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Аналитика  ")

        # Toolbar
        toolbar = tk.Frame(frame, bg=C["bg"])
        toolbar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(toolbar, text="Аналитика и графики", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(side="left")

        tk.Button(toolbar, text="Экспорт CSV", font=("Segoe UI", 9),
                  fg=C["green"], bg=C["bg3"], relief="flat",
                  cursor="hand2", command=self._export_csv).pack(side="right", padx=4)

        tk.Button(toolbar, text="Обновить графики", font=("Segoe UI", 9),
                  fg=C["blue"], bg=C["bg3"], relief="flat",
                  cursor="hand2", command=self._draw_charts).pack(side="right", padx=4)

        # Два графика рядом
        charts_frame = tk.Frame(frame, bg=C["bg"])
        charts_frame.pack(fill="both", expand=True, padx=12, pady=(4, 4))

        # Левая половина — Equity Curve
        left = tk.Frame(charts_frame, bg=C["bg2"],
                        highlightbackground=C["border"], highlightthickness=1)
        left.pack(side="left", fill="both", expand=True, padx=(0, 4))

        tk.Label(left, text="Equity Curve (кумулятивный PnL%)",
                 font=("Segoe UI", 10, "bold"),
                 fg=C["blue"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(6, 2))

        self._equity_canvas_frame = tk.Frame(left, bg=C["bg2"])
        self._equity_canvas_frame.pack(fill="both", expand=True, padx=4, pady=4)

        # Правая половина — Brain Heatmap
        right = tk.Frame(charts_frame, bg=C["bg2"],
                         highlightbackground=C["border"], highlightthickness=1)
        right.pack(side="right", fill="both", expand=True, padx=(4, 0))

        tk.Label(right, text="Brain: Стратегия × Режим (avg R)",
                 font=("Segoe UI", 10, "bold"),
                 fg=C["blue"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(6, 2))

        self._brain_canvas_frame = tk.Frame(right, bg=C["bg2"])
        self._brain_canvas_frame.pack(fill="both", expand=True, padx=4, pady=4)

        # Нижняя панель — Brain статус
        bottom = tk.Frame(frame, bg=C["bg2"],
                          highlightbackground=C["border"], highlightthickness=1)
        bottom.pack(fill="x", padx=12, pady=(0, 8))

        self._analytics_label = tk.Label(bottom, text="Запустите бота для сбора данных",
                                          font=("Consolas", 10), fg=C["dim"], bg=C["bg2"],
                                          anchor="w", justify="left")
        self._analytics_label.pack(fill="x", padx=8, pady=6)

        self._charts_drawn = False

    def _draw_charts(self):
        """Отрисовать графики equity curve и brain heatmap"""
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        except ImportError:
            self._analytics_label.config(
                text="matplotlib не установлен! pip install matplotlib",
                fg=C["red"])
            return

        if not self.engine:
            self._analytics_label.config(text="Бот не запущен", fg=C["yellow"])
            return

        trades = self.engine.tracker.get_recent_trades(500)
        if not trades:
            self._analytics_label.config(text="Нет сделок для анализа", fg=C["yellow"])
            return

        # ── Equity Curve ──
        for w in self._equity_canvas_frame.winfo_children():
            w.destroy()

        fig1, ax1 = plt.subplots(figsize=(5.5, 3.2), dpi=90)
        fig1.patch.set_facecolor("#161b22")
        ax1.set_facecolor("#0d1117")

        cumulative = []
        total = 0
        for t in trades:
            total += t.get("pnl_pct", 0)
            cumulative.append(total)

        x = list(range(1, len(cumulative) + 1))
        colors = ["#3fb950" if c >= 0 else "#f85149"
                  for c in cumulative]

        ax1.fill_between(x, cumulative, 0,
                         where=[c >= 0 for c in cumulative],
                         color="#3fb950", alpha=0.15)
        ax1.fill_between(x, cumulative, 0,
                         where=[c < 0 for c in cumulative],
                         color="#f85149", alpha=0.15)
        ax1.plot(x, cumulative, color="#58a6ff", linewidth=1.5)
        ax1.axhline(y=0, color="#30363d", linewidth=0.8)

        ax1.set_xlabel("Сделка #", color="#8b949e", fontsize=8)
        ax1.set_ylabel("Cumulative PnL%", color="#8b949e", fontsize=8)
        ax1.tick_params(colors="#8b949e", labelsize=7)
        ax1.spines["top"].set_visible(False)
        ax1.spines["right"].set_visible(False)
        ax1.spines["bottom"].set_color("#30363d")
        ax1.spines["left"].set_color("#30363d")

        fig1.tight_layout(pad=1.5)
        canvas1 = FigureCanvasTkAgg(fig1, master=self._equity_canvas_frame)
        canvas1.draw()
        canvas1.get_tk_widget().pack(fill="both", expand=True)
        plt.close(fig1)

        # ── Brain Heatmap ──
        for w in self._brain_canvas_frame.winfo_children():
            w.destroy()

        brain_status = self.engine.brain.get_status()
        sr_data = self.engine.brain.strategy_regime

        if not sr_data:
            tk.Label(self._brain_canvas_frame,
                     text="Brain ещё не обучен",
                     font=("Segoe UI", 10), fg=C["dim"], bg=C["bg2"]).pack(pady=20)
        else:
            strategies = sorted(set(k.split("|")[0] for k in sr_data))
            regimes = sorted(set(k.split("|")[1] for k in sr_data))

            if strategies and regimes:
                fig2, ax2 = plt.subplots(figsize=(5.5, 3.2), dpi=90)
                fig2.patch.set_facecolor("#161b22")
                ax2.set_facecolor("#0d1117")

                import numpy as np
                data_matrix = []
                for s in strategies:
                    row = []
                    for r in regimes:
                        key = f"{s}|{r}"
                        stats = sr_data.get(key)
                        if stats and stats.get("count", 0) > 0:
                            avg_r = stats["total_r"] / stats["count"]
                            row.append(round(avg_r, 2))
                        else:
                            row.append(0)
                    data_matrix.append(row)

                arr = list(data_matrix)  # simple list-based approach
                # Draw colored cells
                for i, s in enumerate(strategies):
                    for j, r in enumerate(regimes):
                        val = data_matrix[i][j]
                        if val > 0.5:
                            color = "#238636"
                        elif val > 0:
                            color = "#1a4428"
                        elif val < -0.5:
                            color = "#da3633"
                        elif val < 0:
                            color = "#5c1a1a"
                        else:
                            color = "#21262d"
                        ax2.add_patch(plt.Rectangle((j, i), 1, 1,
                                      facecolor=color, edgecolor="#30363d"))
                        ax2.text(j + 0.5, i + 0.5, f"{val:+.1f}R",
                                ha="center", va="center", color="#c9d1d9",
                                fontsize=7, fontweight="bold")

                ax2.set_xlim(0, len(regimes))
                ax2.set_ylim(0, len(strategies))
                ax2.set_xticks([x + 0.5 for x in range(len(regimes))])
                ax2.set_yticks([y + 0.5 for y in range(len(strategies))])
                regime_labels = [r.replace("_", "\n") for r in regimes]
                ax2.set_xticklabels(regime_labels, fontsize=7, color="#8b949e")
                ax2.set_yticklabels(strategies, fontsize=7, color="#8b949e")
                ax2.invert_yaxis()
                ax2.tick_params(length=0)

                fig2.tight_layout(pad=1.5)
                canvas2 = FigureCanvasTkAgg(fig2, master=self._brain_canvas_frame)
                canvas2.draw()
                canvas2.get_tk_widget().pack(fill="both", expand=True)
                plt.close(fig2)

        # ── Status text ──
        stats = self.engine.tracker.get_stats()
        total_trades = stats.get("total_trades", 0)
        wr = stats.get("winrate", 0)
        pf = stats.get("profit_factor", 0)
        best = stats.get("best_trade", 0)
        worst = stats.get("worst_trade", 0)
        learned = brain_status.get("total_learned", 0)
        best_combo = brain_status.get("best_combo", "—")
        best_r = brain_status.get("best_combo_r", 0)

        self._analytics_label.config(
            text=f"Сделок: {total_trades}  |  Winrate: {wr:.1f}%  |  "
                 f"Profit Factor: {pf}  |  Лучшая: {best:+.2f}%  |  "
                 f"Худшая: {worst:+.2f}%  |  "
                 f"Brain: {learned} изучено, лучшая комбо: {best_combo} ({best_r:+.1f}R)",
            fg=C["text"])

        self._charts_drawn = True

    def _update_analytics(self):
        """Авто-обновление аналитики (только если графики уже отрисованы)"""
        # Не перерисовываем каждые 2с — только обновляем текст статуса
        if not self.engine:
            return
        if not self._charts_drawn:
            return
        try:
            stats = self.engine.tracker.get_stats()
            brain_st = self.engine.brain.get_status()
            self._analytics_label.config(
                text=f"Сделок: {stats.get('total_trades', 0)}  |  "
                     f"Winrate: {stats.get('winrate', 0):.1f}%  |  "
                     f"PF: {stats.get('profit_factor', 0)}  |  "
                     f"PnL: {stats.get('total_pnl', 0):+.2f}%  |  "
                     f"Brain: {brain_st.get('total_learned', 0)} сделок изучено",
                fg=C["text"])
        except Exception:
            pass

    def _export_csv(self):
        """Экспорт сделок в CSV"""
        if not self.engine:
            messagebox.showinfo("VORTEX", "Бот не запущен — нет данных для экспорта")
            return

        trades = self.engine.tracker.get_recent_trades(500)
        if not trades:
            messagebox.showinfo("VORTEX", "Нет сделок для экспорта")
            return

        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile=f"vortex_trades_{time.strftime('%Y%m%d')}.csv")
        if not path:
            return

        try:
            fields = ["pair", "side", "entry", "exit", "pnl_pct", "r_multiple",
                       "strategy", "regime", "score", "reason", "duration",
                       "tp1_hit", "tp2_hit", "max_pnl_pct", "min_pnl_pct",
                       "qty", "initial_qty", "open_time", "close_time", "reasons"]
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                for t in trades:
                    row = dict(t)
                    if isinstance(row.get("reasons"), list):
                        row["reasons"] = "; ".join(row["reasons"])
                    writer.writerow(row)
            messagebox.showinfo("VORTEX",
                f"Экспортировано {len(trades)} сделок\n{path}")
        except Exception as e:
            messagebox.showerror("VORTEX", f"Ошибка экспорта: {e}")

    # ─────────────────────────────────────────────────
    #  TAB 6: ИИ Мозг
    # ─────────────────────────────────────────────────

    def _build_tab_ai(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  🧠 ИИ Мозг  ")

        # ── Верхняя панель: карточки ИИ ──
        cards_frame = tk.Frame(frame, bg=C["bg"])
        cards_frame.pack(fill="x", padx=12, pady=(10, 6))

        self.ai_cards = {}
        ai_card_defs = [
            ("ml_status",   "ML Ансамбль"),
            ("ml_samples",  "Обучающих"),
            ("ml_accuracy", "Точность"),
            ("veto_count",  "Вето сегодня"),
            ("fs_snaps",    "Снимков"),
            ("fs_contexts", "Контекстов"),
            ("retrain",     "До ретрейна"),
            ("win_prob",    "Win Prob"),
        ]
        for i, (key, label) in enumerate(ai_card_defs):
            card = tk.Frame(cards_frame, bg=C["bg2"],
                            highlightbackground=C["border"], highlightthickness=1)
            card.grid(row=0, column=i, padx=3, pady=4, sticky="nsew")
            cards_frame.columnconfigure(i, weight=1)
            tk.Label(card, text=label, font=("Segoe UI", 8),
                     fg=C["dim"], bg=C["bg2"]).pack(pady=(6, 0))
            val = tk.Label(card, text="—", font=("Segoe UI", 14, "bold"),
                           fg=C["blue"], bg=C["bg2"])
            val.pack(pady=(0, 6))
            self.ai_cards[key] = val

        # ── Кнопка сброса ──
        btn_frame = tk.Frame(frame, bg=C["bg"])
        btn_frame.pack(fill="x", padx=12, pady=(0, 8))
        tk.Button(btn_frame, text="Сбросить память ИИ", font=("Segoe UI", 9),
                  fg=C["red"], bg=C["bg3"], relief="flat", cursor="hand2",
                  command=self._reset_ai_memory).pack(side="right", padx=4)

        # ── Средняя часть: две колонки ──
        mid = tk.Frame(frame, bg=C["bg"])
        mid.pack(fill="both", expand=True, padx=12, pady=(0, 4))

        # Левая: Модели
        left = tk.Frame(mid, bg=C["bg2"],
                        highlightbackground=C["border"], highlightthickness=1)
        left.pack(side="left", fill="both", expand=True, padx=(0, 4))

        tk.Label(left, text="Модели XGBoost (Ансамбль)",
                 font=("Segoe UI", 11, "bold"),
                 fg=C["blue"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(8, 4))

        cols_m = ("model", "weight", "accuracy", "data_window")
        heads_m = ("Модель", "Вес", "Точность", "Окно данных")
        widths_m = (120, 80, 80, 150)
        self.ai_models_tree = self._make_tree(left, cols_m, heads_m, height=4, widths=widths_m)

        # Правая: Память (FeatureStore)
        right = tk.Frame(mid, bg=C["bg2"],
                         highlightbackground=C["border"], highlightthickness=1)
        right.pack(side="right", fill="both", expand=True, padx=(4, 0))

        tk.Label(right, text="Память рынка (FeatureStore)",
                 font=("Segoe UI", 11, "bold"),
                 fg=C["blue"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(8, 4))

        cols_f = ("pair", "snapshots", "regime", "vol_pct", "btc_corr")
        heads_f = ("Пара", "Снимков", "Режим", "Vol %", "BTC Корр.")
        widths_f = (90, 70, 100, 70, 80)
        self.ai_memory_tree = self._make_tree(right, cols_f, heads_f, height=4, widths=widths_f)

        # ── Нижняя часть: ИИ-Вето лог и калибровка ──
        bottom = tk.Frame(frame, bg=C["bg"])
        bottom.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        # Вето лог
        veto_frame = tk.Frame(bottom, bg=C["bg2"],
                              highlightbackground=C["border"], highlightthickness=1)
        veto_frame.pack(side="left", fill="both", expand=True, padx=(0, 4))

        tk.Label(veto_frame, text="ИИ-Вето лог (отклонённые сделки)",
                 font=("Segoe UI", 11, "bold"),
                 fg=C["red"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(8, 4))

        self.ai_veto_text = scrolledtext.ScrolledText(
            veto_frame, font=("Consolas", 9), wrap="word",
            bg=C["bg2"], fg=C["text"], insertbackground=C["text"],
            borderwidth=0, highlightthickness=0, height=8, state="disabled")
        self.ai_veto_text.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.ai_veto_text.tag_configure("veto", foreground=C["red"])
        self.ai_veto_text.tag_configure("reason", foreground=C["yellow"])
        self.ai_veto_text.tag_configure("time", foreground=C["dim"])

        # Калибровка
        cal_frame = tk.Frame(bottom, bg=C["bg2"],
                             highlightbackground=C["border"], highlightthickness=1)
        cal_frame.pack(side="right", fill="both", expand=True, padx=(4, 0))

        tk.Label(cal_frame, text="Калибровка ИИ (предсказал vs реальность)",
                 font=("Segoe UI", 11, "bold"),
                 fg=C["green"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(8, 4))

        cols_c = ("bucket", "predicted", "actual", "count")
        heads_c = ("Предсказал", "Среднее предск.", "Реально", "Сделок")
        widths_c = (90, 110, 90, 70)
        self.ai_calibration_tree = self._make_tree(cal_frame, cols_c, heads_c, height=6, widths=widths_c)

        self._ai_veto_index = 0

    def _update_ai(self):
        """Обновление вкладки ИИ Мозг."""
        if not self.engine:
            return

        status = self.engine.get_status()
        ml_st = status.get("ml", {})
        feat_st = status.get("features", {})

        # ── Карточки ──
        ml_ready = ml_st.get("ready", False)
        self.ai_cards["ml_status"].config(
            text="АКТИВЕН" if ml_ready else "Обучается",
            fg=C["green"] if ml_ready else C["yellow"])
        self.ai_cards["ml_samples"].config(
            text=str(ml_st.get("samples", 0)), fg=C["blue"])

        accs = ml_st.get("accuracy", {})
        if accs:
            avg_acc = sum(accs.values()) / len(accs)
            self.ai_cards["ml_accuracy"].config(
                text=f"{avg_acc:.1%}",
                fg=C["green"] if avg_acc > 0.55 else C["yellow"] if avg_acc > 0.5 else C["red"])
        else:
            self.ai_cards["ml_accuracy"].config(text="—", fg=C["dim"])

        # Вето счётчик (из логов)
        veto_lines = [l for l in gui_log_handler.buffer[-500:] if "VETO" in l]
        self.ai_cards["veto_count"].config(
            text=str(len(veto_lines)),
            fg=C["red"] if len(veto_lines) > 10 else C["yellow"] if len(veto_lines) > 0 else C["green"])

        self.ai_cards["fs_snaps"].config(
            text=str(feat_st.get("snapshots", 0)), fg=C["blue"])
        self.ai_cards["fs_contexts"].config(
            text=str(feat_st.get("trade_contexts", 0)), fg=C["blue"])

        retrain_left = ml_st.get("trades_since_retrain", 0)
        self.ai_cards["retrain"].config(
            text=f"{20 - retrain_left}", fg=C["blue"])

        # Средняя Win Probability
        cal = ml_st.get("calibration", {})
        if cal.get("calibrated"):
            buckets = cal.get("buckets", {})
            if buckets:
                total_actual = sum(b["actual_avg"] * b["count"] for b in buckets.values())
                total_count = sum(b["count"] for b in buckets.values())
                avg_win = total_actual / total_count if total_count > 0 else 0
                self.ai_cards["win_prob"].config(
                    text=f"{avg_win:.1%}",
                    fg=C["green"] if avg_win > 0.5 else C["red"])
            else:
                self.ai_cards["win_prob"].config(text="—", fg=C["dim"])
        else:
            self.ai_cards["win_prob"].config(text="< 20 сд.", fg=C["dim"])

        # ── Модели ──
        self.ai_models_tree.delete(*self.ai_models_tree.get_children())
        weights = ml_st.get("weights", {})
        accuracy = ml_st.get("accuracy", {})
        model_names = {"short": "Краткосрок (7д)", "medium": "Среднесрок (30д)", "full": "Вся история"}
        for key in ["short", "medium", "full"]:
            w = weights.get(key, 0)
            a = accuracy.get(key, 0)
            name = model_names.get(key, key)
            tag = "green" if a > 0.55 else "yellow" if a > 0.5 else "red"
            self.ai_models_tree.insert("", "end", values=(
                name, f"{w:.1%}", f"{a:.1%}",
                {"short": "Последние 7 дней", "medium": "Последние 30 дней", "full": "Все данные"}.get(key, "")
            ), tags=(tag,))

        # ── Память ──
        self.ai_memory_tree.delete(*self.ai_memory_tree.get_children())
        try:
            for pair in self.engine.config.get("pairs", []):
                snaps = len(self.engine.feature_store.get_recent_snapshots(pair, hours=720))
                regime_ctx = self.engine.feature_store.get_regime_context(pair)
                vol_pct = self.engine.feature_store.get_volatility_percentile(pair)
                btc_corr = self.engine.feature_store.get_cross_asset_correlation(pair, "BTCUSDT")
                regime_name = regime_ctx.get("current_regime", "?")
                tag = "green" if vol_pct < 0.5 else "yellow" if vol_pct < 0.8 else "red"
                self.ai_memory_tree.insert("", "end", values=(
                    pair, snaps, regime_name.upper().replace("_", " "),
                    f"{vol_pct:.0%}", f"{btc_corr:+.2f}",
                ), tags=(tag,))
        except Exception:
            pass

        # ── Вето лог ──
        new_veto = [l for l in gui_log_handler.buffer[self._ai_veto_index:] if "VETO" in l]
        if new_veto:
            self.ai_veto_text.config(state="normal")
            for line in new_veto:
                self.ai_veto_text.insert("end", line + "\n", "veto")
            self.ai_veto_text.see("end")
            self.ai_veto_text.config(state="disabled")
            self._ai_veto_index = len(gui_log_handler.buffer)

        # ── Калибровка ──
        self.ai_calibration_tree.delete(*self.ai_calibration_tree.get_children())
        if cal.get("calibrated"):
            for bucket_key, data in sorted(cal.get("buckets", {}).items()):
                pred_avg = data.get("predicted_avg", 0)
                actual_avg = data.get("actual_avg", 0)
                count = data.get("count", 0)
                diff = actual_avg - pred_avg
                tag = "green" if abs(diff) < 0.1 else "yellow" if abs(diff) < 0.2 else "red"
                self.ai_calibration_tree.insert("", "end", values=(
                    f"{float(bucket_key):.0%}",
                    f"{pred_avg:.0%}",
                    f"{actual_avg:.0%}",
                    count,
                ), tags=(tag,))

    def _reset_ai_memory(self):
        if messagebox.askyesno("Сброс ИИ", "Вы уверены, что хотите полностью очистить память ML-ансамбля?\nВсе накопленные знания (140+ сделок) будут удалены, и обучение начнется с нуля."):
            import os
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_save", "models", "ensemble_state.json")
            if os.path.exists(path):
                try:
                    os.remove(path)
                except Exception as e:
                    messagebox.showerror("Ошибка", str(e))
                    return
            
            if self.engine:
                from core.ml_ensemble import ml_ensemble
                ml_ensemble._X = []
                ml_ensemble._y = []
                ml_ensemble._timestamps = []
                ml_ensemble._fitted = False
                ml_ensemble._model_accuracy = {"short": 0.5, "medium": 0.5, "full": 0.5}
                ml_ensemble._model_weights = {"short": 0.4, "medium": 0.35, "full": 0.25}
                ml_ensemble._predictions_log = []
                ml_ensemble._trades_since_retrain = 0

                # ТАКЖЕ ОЧИЩАЕМ ИСТОРИЮ СДЕЛОК, иначе при старте они загрузятся снова
                if self.engine.tracker:
                    self.engine.tracker.trade_journal = []
                    self.engine.tracker.stats = {
                        "total_trades": 0, "wins": 0, "losses": 0, "total_pnl": 0.0,
                        "max_drawdown": 0.0, "peak_pnl": 0.0, "consecutive_wins": 0,
                        "consecutive_losses": 0, "max_consec_wins": 0, "max_consec_losses": 0,
                        "best_trade": 0.0, "worst_trade": 0.0,
                    }
                    self.engine.tracker.save_to_disk()

            messagebox.showinfo("ИИ", "Память ИИ и история сделок успешно сброшены! Модель начнет обучаться заново.")
            self._update_ai()


    # ─────────────────────────────────────────────────
    #  TAB 7: Бэктест
    # ─────────────────────────────────────────────────

    def _build_tab_backtest(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Бэктест  ")

        self._bt_result = None
        self._bt_running = False

        # ── Верхняя панель: настройки ──
        top = tk.Frame(frame, bg=C["bg2"],
                       highlightbackground=C["border"], highlightthickness=1)
        top.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(top, text="Настройки бэктеста", font=("Segoe UI", 11, "bold"),
                 fg=C["blue"], bg=C["bg2"]).grid(row=0, column=0, columnspan=6,
                                                   sticky="w", padx=8, pady=(6, 4))

        self._bt_vars = {}

        # Row 1: pair, TF, klines
        self._bt_field(top, 1, 0, "Пара", "bt_pair",
                       self.config.get("pairs", ["BTCUSDT"])[0], w=12)
        self._bt_field(top, 1, 2, "TF", "bt_tf",
                       self.config.get("timeframe", "15m"), w=6)
        self._bt_field(top, 1, 4, "Свечей", "bt_klines", "1000", w=8)

        # Row 2: balance, leverage, size, min_score
        self._bt_field(top, 2, 0, "Баланс $", "bt_balance", "10000", w=10)
        self._bt_field(top, 2, 2, "Плечо", "bt_leverage",
                       str(self.config.get("leverage", 5)), w=5)
        self._bt_field(top, 2, 4, "Размер %", "bt_size",
                       str(self.config.get("position_size_pct", 2)), w=6)

        # Row 3: кнопки
        btn_row = tk.Frame(top, bg=C["bg2"])
        btn_row.grid(row=3, column=0, columnspan=6, pady=(6, 8), padx=8, sticky="w")

        self._bt_start_btn = tk.Button(
            btn_row, text="  ЗАПУСТИТЬ БЭКТЕСТ  ",
            font=("Segoe UI", 10, "bold"), fg="#fff", bg="#238636",
            activebackground="#2ea043", relief="flat", cursor="hand2",
            command=self._run_backtest)
        self._bt_start_btn.pack(side="left")

        self._bt_all_btn = tk.Button(
            btn_row, text="  ВСЕ ПАРЫ  ",
            font=("Segoe UI", 10, "bold"), fg="#fff", bg="#1f6feb",
            activebackground="#388bfd", relief="flat", cursor="hand2",
            command=self._run_backtest_all)
        self._bt_all_btn.pack(side="left", padx=(8, 0))

        self._bt_opt_btn = tk.Button(
            btn_row, text="  ОПТИМИЗАЦИЯ  ",
            font=("Segoe UI", 10, "bold"), fg="#fff", bg="#8b5cf6",
            activebackground="#a78bfa", relief="flat", cursor="hand2",
            command=self._run_optimizer)
        self._bt_opt_btn.pack(side="left", padx=(8, 0))

        self._bt_progress = tk.Label(btn_row, text="", font=("Segoe UI", 9),
                                      fg=C["dim"], bg=C["bg2"])
        self._bt_progress.pack(side="left", padx=12)

        # ── Результат: статистика ──
        mid = tk.Frame(frame, bg=C["bg2"],
                       highlightbackground=C["border"], highlightthickness=1)
        mid.pack(fill="x", padx=12, pady=(4, 4))

        self._bt_stats_label = tk.Label(
            mid, text="Нажмите 'ЗАПУСТИТЬ БЭКТЕСТ' для тестирования стратегий на истории",
            font=("Consolas", 10), fg=C["dim"], bg=C["bg2"],
            anchor="w", justify="left", wraplength=1100)
        self._bt_stats_label.pack(fill="x", padx=8, pady=8)

        # ── Результат: график + таблица сделок ──
        bottom = tk.Frame(frame, bg=C["bg"])
        bottom.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        # Левая — equity curve
        self._bt_chart_frame = tk.Frame(bottom, bg=C["bg2"],
                                         highlightbackground=C["border"],
                                         highlightthickness=1)
        self._bt_chart_frame.pack(side="left", fill="both", expand=True, padx=(0, 4))

        # Правая — таблица стратегий
        right = tk.Frame(bottom, bg=C["bg2"],
                         highlightbackground=C["border"], highlightthickness=1)
        right.pack(side="right", fill="both", expand=True, padx=(4, 0))

        tk.Label(right, text="Результаты по стратегиям",
                 font=("Segoe UI", 10, "bold"),
                 fg=C["blue"], bg=C["bg2"]).pack(anchor="w", padx=8, pady=(6, 2))

        cols = ("strategy", "trades", "winrate", "pnl", "avg_r")
        heads = ("Стратегия", "Сделок", "WR%", "PnL%", "Avg R")
        widths = (100, 55, 55, 65, 55)
        self._bt_strat_tree = self._make_tree(right, cols, heads, height=10, widths=widths)

    def _bt_field(self, parent, row, col, label, key, default, w=10):
        tk.Label(parent, text=label, font=("Segoe UI", 9),
                 fg=C["dim"], bg=C["bg2"]).grid(row=row, column=col, padx=(8, 2), pady=2, sticky="e")
        var = tk.StringVar(value=default)
        tk.Entry(parent, textvariable=var, font=("Consolas", 10), width=w,
                 bg=C["bg"], fg=C["text"], insertbackground=C["text"],
                 borderwidth=1, relief="solid",
                 highlightbackground=C["border"]).grid(row=row, column=col + 1, padx=(2, 8), pady=2)
        self._bt_vars[key] = var

    def _run_backtest(self):
        if self._bt_running:
            return
        self._bt_running = True
        self._bt_start_btn.config(state="disabled")
        self._bt_progress.config(text="Загрузка данных...", fg=C["yellow"])

        def _run():
            try:
                from exchanges.binance import BinanceExchange
                from core.backtest import BacktestConfig, BacktestEngine

                # Exchange для загрузки данных (paper mode, публичные API)
                ex = BinanceExchange(api_key="", api_secret="", testnet=False)

                cfg = BacktestConfig(
                    pair=self._bt_vars["bt_pair"].get().strip().upper(),
                    timeframe=self._bt_vars["bt_tf"].get().strip(),
                    kline_limit=int(_num(self._bt_vars["bt_klines"].get(), 1000)),
                    initial_balance=_num(self._bt_vars["bt_balance"].get(), 10000),
                    leverage=int(_num(self._bt_vars["bt_leverage"].get(), 5)),
                    position_size_pct=_num(self._bt_vars["bt_size"].get(), 2),
                    min_score=self.config.get("min_score", 60),
                    sl_mult=self.config.get("sl_mult", 1.2),
                    tp1_mult=self.config.get("tp1_mult", 1.5),
                    tp2_mult=self.config.get("tp2_mult", 2.5),
                    tp3_mult=self.config.get("tp3_mult", 4.0),
                    tp1_close_pct=self.config.get("tp1_close_pct", 0.15),
                    tp2_close_pct=self.config.get("tp2_close_pct", 0.2),
                    trail_atr_mult=self.config.get("trail_atr_mult", 2.5),
                )

                engine = BacktestEngine(ex, cfg, self.config)
                self._bt_result = engine.result

                # Прогресс в отдельном потоке
                def _poll_progress():
                    if self._bt_result and self._bt_result.status == "running":
                        p = self._bt_result.progress
                        self._bt_progress.config(
                            text=f"Прогресс: {p*100:.0f}%...", fg=C["yellow"])
                        self.root.after(500, _poll_progress)

                self.root.after(100, _poll_progress)

                result = engine.run()
                self._bt_result = result

                # Отрисовываем результат в GUI thread
                self.root.after(0, lambda: self._show_backtest_result(result))

            except Exception as e:
                self.root.after(0, lambda: self._bt_stats_label.config(
                    text=f"Ошибка: {e}", fg=C["red"]))
            finally:
                self._bt_running = False
                self.root.after(0, lambda: self._bt_start_btn.config(state="normal"))
                self.root.after(0, lambda: self._bt_progress.config(text=""))

        threading.Thread(target=_run, daemon=True).start()

    def _show_backtest_result(self, result):
        """Отобразить результат бэктеста"""
        if result.status == "error":
            self._bt_stats_label.config(text=f"Ошибка: {result.error}", fg=C["red"])
            return

        r = result

        # Статистика
        lines = [
            f"Пара: {r.pair} | TF: {r.timeframe} | Свечей: {r.klines_count} | "
            f"Период: {r.duration_hours:.0f} часов",
            f"",
            f"Сделок: {r.total_trades}  |  Побед: {r.wins}  |  Поражений: {r.losses}  |  "
            f"Winrate: {r.winrate:.1f}%",
            f"Общий PnL: {r.total_pnl_pct:+.2f}%  |  "
            f"Баланс: ${r.initial_balance:,.0f} → ${r.final_balance:,.0f}",
            f"Profit Factor: {r.profit_factor}  |  Avg R: {r.avg_r:+.2f}  |  "
            f"Sharpe: {r.sharpe}",
            f"Макс. просадка: {r.max_drawdown_pct:.1f}%  |  "
            f"Лучшая: {r.best_trade:+.2f}%  |  Худшая: {r.worst_trade:+.2f}%",
            f"Avg Win: {r.avg_win:+.2f}%  |  Avg Loss: {r.avg_loss:.2f}%",
        ]

        color = C["green"] if r.total_pnl_pct > 0 else C["red"]
        self._bt_stats_label.config(text="\n".join(lines), fg=color)

        # Equity curve
        for w in self._bt_chart_frame.winfo_children():
            w.destroy()

        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

            fig, ax = plt.subplots(figsize=(5.5, 3.5), dpi=90)
            fig.patch.set_facecolor("#161b22")
            ax.set_facecolor("#0d1117")

            eq = r.equity_curve
            x = list(range(len(eq)))
            init = r.initial_balance

            ax.fill_between(x, eq, init,
                            where=[e >= init for e in eq],
                            color="#3fb950", alpha=0.15)
            ax.fill_between(x, eq, init,
                            where=[e < init for e in eq],
                            color="#f85149", alpha=0.15)
            ax.plot(x, eq, color="#58a6ff", linewidth=1.5)
            ax.axhline(y=init, color="#30363d", linewidth=0.8, linestyle="--")

            ax.set_xlabel("Сделка #", color="#8b949e", fontsize=8)
            ax.set_ylabel("Баланс $", color="#8b949e", fontsize=8)
            ax.set_title(f"{r.pair} Backtest: {r.total_pnl_pct:+.2f}%",
                         color="#c9d1d9", fontsize=10)
            ax.tick_params(colors="#8b949e", labelsize=7)
            for spine in ["top", "right"]:
                ax.spines[spine].set_visible(False)
            for spine in ["bottom", "left"]:
                ax.spines[spine].set_color("#30363d")

            fig.tight_layout(pad=1.5)
            canvas = FigureCanvasTkAgg(fig, master=self._bt_chart_frame)
            canvas.draw()
            canvas.get_tk_widget().pack(fill="both", expand=True)
            plt.close(fig)
        except Exception as e:
            tk.Label(self._bt_chart_frame, text=f"График: {e}",
                     fg=C["red"], bg=C["bg2"]).pack(pady=20)

        # Strategy breakdown table
        self._bt_strat_tree.delete(*self._bt_strat_tree.get_children())
        for name, data in sorted(r.strategy_breakdown.items(),
                                   key=lambda x: x[1]["pnl"], reverse=True):
            pv = data["pnl"]
            self._bt_strat_tree.insert("", "end", values=(
                name, data["trades"],
                f"{data['winrate']}%", f"{pv:+.2f}",
                f"{data['avg_r']:+.2f}",
            ), tags=("green" if pv > 0 else "red",))

    def _run_backtest_all(self):
        """Запуск бэктеста по всем парам из конфига"""
        if self._bt_running:
            return
        self._bt_running = True
        self._bt_start_btn.config(state="disabled")
        self._bt_all_btn.config(state="disabled")
        self._bt_progress.config(text="Загрузка данных...", fg=C["yellow"])

        def _run():
            try:
                from exchanges.binance import BinanceExchange
                from core.backtest import BacktestConfig, MultiPairBacktest

                ex = BinanceExchange(api_key="", api_secret="", testnet=False)
                pairs = self.config.get("pairs", ["BTCUSDT"])

                cfg = BacktestConfig(
                    pair="MULTI",
                    timeframe=self._bt_vars["bt_tf"].get().strip(),
                    kline_limit=int(_num(self._bt_vars["bt_klines"].get(), 1000)),
                    initial_balance=_num(self._bt_vars["bt_balance"].get(), 10000),
                    leverage=int(_num(self._bt_vars["bt_leverage"].get(), 5)),
                    position_size_pct=_num(self._bt_vars["bt_size"].get(), 2),
                    min_score=self.config.get("min_score", 60),
                    sl_mult=self.config.get("sl_mult", 1.2),
                    tp1_mult=self.config.get("tp1_mult", 1.5),
                    tp2_mult=self.config.get("tp2_mult", 2.5),
                    tp3_mult=self.config.get("tp3_mult", 4.0),
                    tp1_close_pct=self.config.get("tp1_close_pct", 0.15),
                    tp2_close_pct=self.config.get("tp2_close_pct", 0.2),
                    trail_atr_mult=self.config.get("trail_atr_mult", 2.5),
                )

                multi = MultiPairBacktest(ex, pairs, cfg, self.config)
                self._bt_multi = multi

                def _poll():
                    r = multi.result
                    if r.status == "running":
                        self._bt_progress.config(
                            text=f"Пара {r.pairs_done + 1}/{r.pairs_total}  "
                                 f"({r.progress * 100:.0f}%)",
                            fg=C["yellow"])
                        self.root.after(500, _poll)

                self.root.after(100, _poll)

                result = multi.run()
                self.root.after(0, lambda: self._show_multi_result(result))

            except Exception as e:
                self.root.after(0, lambda: self._bt_stats_label.config(
                    text=f"Ошибка: {e}", fg=C["red"]))
            finally:
                self._bt_running = False
                self.root.after(0, lambda: self._bt_start_btn.config(state="normal"))
                self.root.after(0, lambda: self._bt_all_btn.config(state="normal"))
                self.root.after(0, lambda: self._bt_progress.config(text=""))

        threading.Thread(target=_run, daemon=True).start()

    def _show_multi_result(self, result):
        """Отобразить результат мульти-бэктеста"""
        if result.status == "error":
            self._bt_stats_label.config(text=f"Ошибка: {result.error}", fg=C["red"])
            return

        r = result
        n_pairs = len(r.pair_results)

        lines = [
            f"ВСЕ ПАРЫ ({n_pairs} шт) | Сделок: {r.total_trades} | "
            f"Побед: {r.wins} | Поражений: {r.losses} | WR: {r.winrate:.1f}%",
            f"Общий PnL: {r.total_pnl_pct:+.2f}%  |  "
            f"Баланс: ${r.initial_balance:,.0f} → ${r.final_balance:,.0f}",
            f"PF: {r.profit_factor}  |  Avg R: {r.avg_r:+.2f}  |  "
            f"Sharpe: {r.sharpe}  |  Макс. просадка: {r.max_drawdown_pct:.1f}%",
            f"",
            f"Топ пары по PnL:",
        ]

        sorted_pairs = sorted(r.pair_breakdown.items(),
                               key=lambda x: x[1]["pnl"], reverse=True)
        for pair, d in sorted_pairs[:5]:
            lines.append(f"  {pair:>14s}  {d['trades']:>3} сд.  "
                         f"WR {d['winrate']:>5.1f}%  PnL {d['pnl']:>+7.2f}%  "
                         f"R {d['avg_r']:>+.2f}  DD {d['max_dd']:.1f}%")

        if len(sorted_pairs) > 5:
            worst = sorted_pairs[-3:]
            lines.append(f"Худшие:")
            for pair, d in reversed(worst):
                lines.append(f"  {pair:>14s}  {d['trades']:>3} сд.  "
                             f"WR {d['winrate']:>5.1f}%  PnL {d['pnl']:>+7.2f}%  "
                             f"R {d['avg_r']:>+.2f}")

        color = C["green"] if r.total_pnl_pct > 0 else C["red"]
        self._bt_stats_label.config(text="\n".join(lines), fg=color)

        # Equity curve
        for w in self._bt_chart_frame.winfo_children():
            w.destroy()

        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

            fig, ax = plt.subplots(figsize=(5.5, 3.5), dpi=90)
            fig.patch.set_facecolor("#161b22")
            ax.set_facecolor("#0d1117")

            eq = r.equity_curve
            x = list(range(len(eq)))
            init = r.initial_balance

            ax.fill_between(x, eq, init,
                            where=[e >= init for e in eq],
                            color="#3fb950", alpha=0.15)
            ax.fill_between(x, eq, init,
                            where=[e < init for e in eq],
                            color="#f85149", alpha=0.15)
            ax.plot(x, eq, color="#58a6ff", linewidth=1.5)
            ax.axhline(y=init, color="#30363d", linewidth=0.8, linestyle="--")

            ax.set_xlabel("Сделка #", color="#8b949e", fontsize=8)
            ax.set_ylabel("Баланс $", color="#8b949e", fontsize=8)
            ax.set_title(f"Все пары ({n_pairs}): {r.total_pnl_pct:+.2f}%",
                         color="#c9d1d9", fontsize=10)
            ax.tick_params(colors="#8b949e", labelsize=7)
            for spine in ["top", "right"]:
                ax.spines[spine].set_visible(False)
            for spine in ["bottom", "left"]:
                ax.spines[spine].set_color("#30363d")

            fig.tight_layout(pad=1.5)
            canvas = FigureCanvasTkAgg(fig, master=self._bt_chart_frame)
            canvas.draw()
            canvas.get_tk_widget().pack(fill="both", expand=True)
            plt.close(fig)
        except Exception as e:
            tk.Label(self._bt_chart_frame, text=f"График: {e}",
                     fg=C["red"], bg=C["bg2"]).pack(pady=20)

        # Strategy breakdown table
        self._bt_strat_tree.delete(*self._bt_strat_tree.get_children())
        for name, data in sorted(r.strategy_breakdown.items(),
                                   key=lambda x: x[1]["pnl"], reverse=True):
            pv = data["pnl"]
            self._bt_strat_tree.insert("", "end", values=(
                name, data["trades"],
                f"{data['winrate']}%", f"{pv:+.2f}",
                f"{data['avg_r']:+.2f}",
            ), tags=("green" if pv > 0 else "red",))

    def _run_optimizer(self):
        """Запуск walk-forward оптимизации."""
        if self._bt_running:
            return
        self._bt_running = True
        self._bt_start_btn.config(state="disabled")
        self._bt_all_btn.config(state="disabled")
        self._bt_opt_btn.config(state="disabled")
        self._bt_progress.config(text="Оптимизация...", fg="#a78bfa")

        def _run():
            try:
                from exchanges.binance import BinanceExchange
                from core.optimizer import OptConfig, WalkForwardOptimizer

                ex = BinanceExchange(api_key="", api_secret="", testnet=False)

                cfg = OptConfig(
                    pair=self._bt_vars["bt_pair"].get().strip().upper(),
                    timeframe=self._bt_vars["bt_tf"].get().strip(),
                    kline_limit=int(_num(self._bt_vars["bt_klines"].get(), 2000)),
                    initial_balance=_num(self._bt_vars["bt_balance"].get(), 10000),
                    leverage=int(_num(self._bt_vars["bt_leverage"].get(), 5)),
                    position_size_pct=_num(self._bt_vars["bt_size"].get(), 2),
                    fast_mode=True,
                    n_windows=3,
                    metric="sharpe",
                )

                opt = WalkForwardOptimizer(ex, cfg, self.config)
                self._bt_optimizer = opt

                def _poll():
                    r = opt.result
                    if r.status == "running":
                        self._bt_progress.config(
                            text=f"Оптимизация: {r.progress * 100:.0f}%",
                            fg="#a78bfa")
                        self.root.after(500, _poll)

                self.root.after(100, _poll)

                result = opt.run()
                self.root.after(0, lambda: self._show_opt_result(result))

            except Exception as e:
                self.root.after(0, lambda: self._bt_stats_label.config(
                    text=f"Ошибка оптимизации: {e}", fg=C["red"]))
            finally:
                self._bt_running = False
                self.root.after(0, lambda: self._bt_start_btn.config(state="normal"))
                self.root.after(0, lambda: self._bt_all_btn.config(state="normal"))
                self.root.after(0, lambda: self._bt_opt_btn.config(state="normal"))
                self.root.after(0, lambda: self._bt_progress.config(text=""))

        threading.Thread(target=_run, daemon=True).start()

    def _show_opt_result(self, result):
        """Отобразить результат оптимизации."""
        if result.status == "error":
            self._bt_stats_label.config(text=f"Ошибка: {result.error}", fg=C["red"])
            return

        r = result
        lines = [
            f"WALK-FORWARD ОПТИМИЗАЦИЯ",
            f"Окон: {len(r.windows)} | Комбинаций: {r.total_combos_tested} | "
            f"Время: {r.duration_sec:.0f}с",
            f"",
            f"Лучшие параметры (консенсус):",
        ]

        for k, v in r.best_params.items():
            lines.append(f"  {k}: {v}")

        lines.append(f"")
        lines.append(f"Средний In-Sample score: {r.best_in_sample_score:.4f}")
        lines.append(f"Средний Out-of-Sample score: {r.best_oos_score:.4f}")
        lines.append(f"")
        lines.append(f"Walk-Forward окна:")

        for w in r.windows:
            degradation = ""
            if w["train_score"] > 0:
                deg_pct = (1 - w["test_score"] / w["train_score"]) * 100
                degradation = f"  деградация: {deg_pct:.0f}%"
            lines.append(
                f"  #{w['window']}: Train={w['train_score']:.3f} → "
                f"OOS={w['test_score']:.3f}{degradation}"
            )

        lines.append(f"")
        lines.append(f"Применить: скопируйте параметры в config.yaml")

        color = C["green"] if r.best_oos_score > 0 else C["yellow"]
        self._bt_stats_label.config(text="\n".join(lines), fg=color)

        # Очистить графики
        for w in self._bt_chart_frame.winfo_children():
            w.destroy()

        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

            fig, ax = plt.subplots(figsize=(5.5, 3.5), dpi=90)
            fig.patch.set_facecolor("#161b22")
            ax.set_facecolor("#0d1117")

            # Bar chart: train vs OOS по окнам
            windows = [f"W{w['window']}" for w in r.windows]
            train_scores = [w["train_score"] for w in r.windows]
            test_scores = [w["test_score"] for w in r.windows]

            x_pos = list(range(len(windows)))
            bar_w = 0.35

            ax.bar([p - bar_w/2 for p in x_pos], train_scores, bar_w,
                   color="#388bfd", alpha=0.7, label="Train (IS)")
            ax.bar([p + bar_w/2 for p in x_pos], test_scores, bar_w,
                   color="#3fb950", alpha=0.7, label="Test (OOS)")

            ax.set_xticks(x_pos)
            ax.set_xticklabels(windows)
            ax.set_ylabel("Score", color="#8b949e", fontsize=8)
            ax.set_title("Walk-Forward: Train vs OOS",
                         color="#c9d1d9", fontsize=10)
            ax.legend(facecolor="#161b22", edgecolor="#30363d",
                      labelcolor="#c9d1d9", fontsize=8)
            ax.tick_params(colors="#8b949e", labelsize=7)
            for spine in ["top", "right"]:
                ax.spines[spine].set_visible(False)
            for spine in ["bottom", "left"]:
                ax.spines[spine].set_color("#30363d")

            fig.tight_layout(pad=1.5)
            canvas = FigureCanvasTkAgg(fig, master=self._bt_chart_frame)
            canvas.draw()
            canvas.get_tk_widget().pack(fill="both", expand=True)
            plt.close(fig)
        except Exception as e:
            tk.Label(self._bt_chart_frame, text=f"График: {e}",
                     fg=C["red"], bg=C["bg2"]).pack(pady=20)

        # Strategy breakdown — показываем параметры
        self._bt_strat_tree.delete(*self._bt_strat_tree.get_children())
        for k, v in r.best_params.items():
            self._bt_strat_tree.insert("", "end", values=(
                k, str(v), "", "", ""
            ))

    def _update_backtest(self):
        """Обновление прогресса бэктеста"""
        pass  # прогресс обновляется через poll в _run_backtest

    # ─────────────────────────────────────────────────
    #  TAB 7: Логи
    # ─────────────────────────────────────────────────

    def _build_tab_logs(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Логи  ")

        toolbar = tk.Frame(frame, bg=C["bg"])
        toolbar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(toolbar, text="Лог бота", font=("Segoe UI", 11, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(side="left")
        tk.Button(toolbar, text="Очистить", font=("Segoe UI", 9),
                  fg=C["dim"], bg=C["bg3"], relief="flat",
                  command=self._clear_logs).pack(side="right")

        log_path = os.path.join(LOG_DIR, f"vortex_{time.strftime('%Y%m%d')}.log")
        tk.Label(toolbar, text=f"Файл: {log_path}", font=("Consolas", 8),
                 fg=C["dim"], bg=C["bg"]).pack(side="left", padx=(16, 0))

        self.log_text = scrolledtext.ScrolledText(
            frame, font=("Consolas", 10), wrap="word",
            bg=C["bg"], fg=C["text"], insertbackground=C["text"],
            selectbackground=C["bg3"], borderwidth=0,
            highlightthickness=0, state="disabled")
        self.log_text.pack(fill="both", expand=True, padx=12, pady=(4, 12))

        self.log_text.tag_configure("error", foreground=C["red"])
        self.log_text.tag_configure("trade", foreground=C["green"])
        self.log_text.tag_configure("warn", foreground=C["yellow"])
        self.log_text.tag_configure("info", foreground=C["text"])

    # ─────────────────────────────────────────────────
    #  TAB 6: Настройки
    # ─────────────────────────────────────────────────

    def _build_tab_settings(self):
        frame = tk.Frame(self.notebook, bg=C["bg"])
        self.notebook.add(frame, text="  Настройки  ")

        canvas = tk.Canvas(frame, bg=C["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=C["bg"])
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True, padx=12, pady=10)
        scrollbar.pack(side="right", fill="y")
        # Скролл только когда мышь над settings canvas (не глобально)
        def _on_mousewheel(e):
            canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        canvas.bind("<MouseWheel>", _on_mousewheel)
        inner.bind("<MouseWheel>", _on_mousewheel)

        self.settings_vars = {}

        # API
        self._sec(inner, "API Ключи Binance")
        ex = self.config.get("exchanges", {}).get("binance", {})
        self._sentry(inner, "API Key", "api_key", ex.get("api_key", ""), w=50)
        self._sentry(inner, "API Secret", "api_secret", ex.get("api_secret", ""), w=50, show="*")

        # Режим
        self._sec(inner, "Режим работы")
        self._scheck(inner, "Paper Mode (бумажная торговля)", "paper_mode",
                     self.config.get("paper_mode", True))
        self._sentry(inner, "Paper баланс ($)", "paper_balance",
                     str(self.config.get("paper_balance", 10000)))

        # Основные
        self._sec(inner, "Основные параметры")
        self._sentry(inner, "Плечо (leverage)", "leverage",
                     str(self.config.get("leverage", 5)))
        self._sentry(inner, "Макс. позиций", "max_positions",
                     str(self.config.get("max_positions", 10)))
        self._sentry(inner, "Размер позиции (% баланса)", "position_size_pct",
                     str(self.config.get("position_size_pct", 2.0)))
        self._sentry(inner, "Мин. Score (0-100)", "min_score",
                     str(self.config.get("min_score", 60)))
        self._sentry(inner, "Интервал скана (сек)", "scan_interval",
                     str(self.config.get("scan_interval", 10)))
        self._sentry(inner, "Основной таймфрейм", "timeframe",
                     self.config.get("timeframe", "15m"))
        self._sentry(inner, "Старший таймфрейм", "higher_tf",
                     self.config.get("higher_tf", "1h"))

        # TP/SL
        self._sec(inner, "TP / SL (множители ATR)")
        for k, lbl, dflt in [
            ("sl_mult", "SL множитель", 1.2), ("tp1_mult", "TP1 множитель", 1.5),
            ("tp2_mult", "TP2 множитель", 2.5), ("tp3_mult", "TP3 множитель", 4.0),
            ("tp1_close_pct", "TP1 фиксация (%)", 0.15),
            ("tp2_close_pct", "TP2 фиксация (%)", 0.20),
            ("trail_atr_mult", "Trailing ATR множитель", 2.5),
        ]:
            self._sentry(inner, lbl, k, str(self.config.get(k, dflt)))

        # Риск-менеджмент
        self._sec(inner, "Риск-менеджмент")
        self._sentry(inner, "Дневной лимит убытка (%)", "daily_loss_limit_pct",
                     str(self.config.get("daily_loss_limit_pct", 5.0)))
        self._sentry(inner, "Макс. убытков подряд → кулдаун", "max_consec_losses_cooldown",
                     str(self.config.get("max_consec_losses_cooldown", 5)))
        self._sentry(inner, "Кулдаун (минут)", "cooldown_minutes",
                     str(self.config.get("cooldown_minutes", 30)))
        self._sentry(inner, "Макс. новых за скан", "max_new_per_scan",
                     str(self.config.get("max_new_per_scan", 2)))
        self._sentry(inner, "Кулдаун между открытиями (сек)", "open_cooldown_sec",
                     str(self.config.get("open_cooldown_sec", 30)))
        self._sentry(inner, "Макс. сделок в день", "max_daily_trades",
                     str(self.config.get("max_daily_trades", 30)))

        # ИИ Мозг
        self._sec(inner, "🧠 ИИ Мозг (ML Ensemble)")
        self._sentry(inner, "Порог AI Veto (вероятность)", "ai_veto_threshold",
                     str(self.config.get("ai_veto_threshold", 0.45)))
        self._sentry(inner, "Ретрейн каждые N сделок", "ml_retrain_every",
                     str(self.config.get("ml_retrain_every", 20)))
        self._sentry(inner, "Мин. сэмплов для обучения", "ml_min_samples",
                     str(self.config.get("ml_min_samples", 30)))
        self._scheck(inner, "Включить AI Veto (отклонять плохие сделки)", "ai_veto_enabled",
                     self.config.get("ai_veto_enabled", True))
        self._scheck(inner, "Включить Smart Context Veto", "context_veto_enabled",
                     self.config.get("context_veto_enabled", True))
        self._scheck(inner, "Динамический SL/TP (DynamicParams)", "dynamic_params_enabled",
                     self.config.get("dynamic_params_enabled", True))

        # Стратегии
        self._sec(inner, "Стратегии (вкл/выкл)")
        strats = {
            "momentum": "Momentum (тренд)",
            "mean_reversion": "Mean Reversion (откаты)",
            "breakout": "Breakout (пробои)",
            "grid": "Grid (сетка)",
            "scalping": "Scalping (микро-сделки)",
            "funding_arb": "Funding Arbitrage",
            "liquidity_sweep": "Liquidity Sweep (Smart Money)",
        }
        for key, label in strats.items():
            en = self.config.get("strategies", {}).get(key, {}).get("enabled", False)
            self._scheck(inner, label, f"strat_{key}", en)

        # Telegram
        self._sec(inner, "Telegram уведомления")
        self._sentry(inner, "Token", "telegram_token",
                     self.config.get("telegram_token", ""), w=50)
        self._sentry(inner, "Chat ID", "telegram_chat_id",
                     self.config.get("telegram_chat_id", ""))

        # Пары
        self._sec(inner, "Торговые пары")
        tk.Label(inner, text="По одной на строку:", font=("Segoe UI", 9),
                 fg=C["dim"], bg=C["bg"]).pack(anchor="w", padx=20, pady=(2, 2))
        self.pairs_text = tk.Text(inner, font=("Consolas", 10), width=30, height=10,
                                  bg=C["bg2"], fg=C["text"], insertbackground=C["text"],
                                  borderwidth=1, relief="solid",
                                  highlightbackground=C["border"])
        self.pairs_text.pack(anchor="w", padx=20, pady=(0, 8))
        self.pairs_text.insert("1.0", "\n".join(self.config.get("pairs", [])))

        # Сохранить
        sf = tk.Frame(inner, bg=C["bg"])
        sf.pack(fill="x", padx=20, pady=(12, 20))
        tk.Button(sf, text="  Сохранить настройки  ", font=("Segoe UI", 11, "bold"),
                  fg="#fff", bg="#238636", activebackground="#2ea043",
                  relief="flat", cursor="hand2", command=self._save_settings).pack(side="left")
        self.save_lbl = tk.Label(sf, text="", font=("Segoe UI", 10),
                                 fg=C["green"], bg=C["bg"])
        self.save_lbl.pack(side="left", padx=12)

    # ─── helpers ───

    def _sec(self, p, title):
        tk.Label(p, text=title, font=("Segoe UI", 12, "bold"),
                 fg=C["blue"], bg=C["bg"]).pack(anchor="w", padx=16, pady=(16, 2))
        tk.Frame(p, bg=C["border"], height=1).pack(fill="x", padx=16, pady=(0, 6))

    def _sentry(self, p, label, key, default="", w=20, show=""):
        row = tk.Frame(p, bg=C["bg"])
        row.pack(fill="x", padx=20, pady=2)
        tk.Label(row, text=label, font=("Segoe UI", 10), width=28, anchor="w",
                 fg=C["dim"], bg=C["bg"]).pack(side="left")
        var = tk.StringVar(value=default)
        e = tk.Entry(row, textvariable=var, font=("Consolas", 10), width=w,
                     bg=C["bg2"], fg=C["text"], insertbackground=C["text"],
                     borderwidth=1, relief="solid", highlightbackground=C["border"])
        if show:
            e.config(show=show)
        e.pack(side="left", padx=(8, 0))
        self.settings_vars[key] = var

    def _scheck(self, p, label, key, default=False):
        row = tk.Frame(p, bg=C["bg"])
        row.pack(fill="x", padx=20, pady=2)
        var = tk.BooleanVar(value=default)
        tk.Checkbutton(row, text=label, variable=var, font=("Segoe UI", 10),
                       fg=C["text"], bg=C["bg"], selectcolor=C["bg2"],
                       activebackground=C["bg"], activeforeground=C["text"]
                       ).pack(side="left")
        self.settings_vars[key] = var

    # ─────────────────────────────────────────────────
    #  TREEVIEW HELPER
    # ─────────────────────────────────────────────────

    def _make_tree(self, parent, columns, headings, height=10, widths=None):
        style = ttk.Style()
        style.configure("D.Treeview", background=C["bg"], foreground=C["text"],
                        fieldbackground=C["bg"], borderwidth=0, font=("Consolas", 10))
        style.configure("D.Treeview.Heading", background=C["bg2"],
                        foreground=C["dim"], borderwidth=0, font=("Segoe UI", 9, "bold"))
        style.map("D.Treeview",
                  background=[("selected", C["bg3"])],
                  foreground=[("selected", C["blue"])])

        tf = tk.Frame(parent, bg=C["bg"])
        tf.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        tree = ttk.Treeview(tf, columns=columns, show="headings",
                            height=height, style="D.Treeview")
        for i, (col, head) in enumerate(zip(columns, headings)):
            w = widths[i] if widths and i < len(widths) else 85
            tree.heading(col, text=head)
            tree.column(col, width=w, minwidth=40)

        sb = ttk.Scrollbar(tf, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        tree.tag_configure("green", foreground=C["green"])
        tree.tag_configure("red", foreground=C["red"])
        tree.tag_configure("blue", foreground=C["blue"])
        tree.tag_configure("yellow", foreground=C["yellow"])
        tree.tag_configure("purple", foreground=C["purple"])
        tree.tag_configure("orange", foreground=C["orange"])

        return tree

    # ═══════════════════════════════════════════════════════════
    #  СТАРТ / СТОП
    # ═══════════════════════════════════════════════════════════

    def _start_bot(self):
        if self.running:
            return

        # Сразу блокируем кнопку чтобы избежать двойного клика
        self.btn_start.config(state="disabled")

        self.config = load_config()

        if not self.config.get("paper_mode", True):
            api_key = self.config.get("exchanges", {}).get("binance", {}).get("api_key", "")
            if not api_key:
                messagebox.showwarning("VORTEX",
                    "Для LIVE торговли нужны API ключи!\n"
                    "Вкладка 'Настройки' → API Key / Secret → Сохранить")
                return
            if not messagebox.askyesno("VORTEX — LIVE",
                    "Запуск в LIVE режиме.\n"
                    "Бот будет торговать на РЕАЛЬНЫЕ деньги.\n\n"
                    "Продолжить?"):
                return

        # Лог файл
        os.makedirs(LOG_DIR, exist_ok=True)
        fh = logging.FileHandler(
            os.path.join(LOG_DIR, f"vortex_{time.strftime('%Y%m%d')}.log"),
            encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"))
        logging.getLogger().addHandler(fh)
        logging.getLogger().setLevel(logging.DEBUG)

        def _run():
            try:
                from exchanges.binance import BinanceExchange
                from core.engine import VortexEngine
                from core.logger import VortexLogger, TelegramNotifier

                tg = TelegramNotifier(
                    token=self.config.get("telegram_token", ""),
                    chat_id=self.config.get("telegram_chat_id", ""))
                vlogger = VortexLogger(telegram=tg)

                ex_cfg = self.config.get("exchanges", {}).get("binance", {})
                exchange = BinanceExchange(
                    api_key=ex_cfg.get("api_key", ""),
                    api_secret=ex_cfg.get("api_secret", ""),
                    testnet=ex_cfg.get("testnet", False))

                self.engine = VortexEngine(exchange, self.config, vlogger)
                self.running = True
                self.engine.start()
            except Exception as e:
                logging.getLogger("vortex.gui").error(f"Ошибка запуска: {e}", exc_info=True)
                self.running = False

        threading.Thread(target=_run, daemon=True).start()

        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.btn_paper.config(state="disabled")
        self.btn_live.config(state="disabled")
        self.status_dot.config(fg=C["yellow"])
        self.status_label.config(text="Запускается...", fg=C["yellow"])
        self._update_mode_buttons()

    def _stop_bot(self):
        if not self.running:
            return
        if self.engine:
            try:
                self.engine.stop()
            except Exception:
                pass

        self.running = False
        self.engine = None

        self.btn_start.config(state="normal")
        self.btn_stop.config(state="disabled")
        self.btn_paper.config(state="normal")
        self.btn_live.config(state="normal")
        self.status_dot.config(fg=C["dim"])
        self.status_label.config(text="Остановлен", fg=C["dim"])
        self.scan_label.config(text="")

    # ═══════════════════════════════════════════════════════════
    #  ПОЗИЦИИ: закрытие
    # ═══════════════════════════════════════════════════════════

    def _close_selected(self):
        sel = self.pos_tree.selection()
        if not sel:
            messagebox.showinfo("VORTEX", "Выберите позицию")
            return
        pair = self.pos_tree.item(sel[0])["values"][0]
        if not messagebox.askyesno("VORTEX", f"Закрыть {pair}?"):
            return
        if self.engine:
            pos = self.engine.tracker.get_position(pair)
            if pos:
                price = self.engine.market_data.get_price(pair)
                if price and price > 0:
                    self.engine.tracker.force_close(pair, price, "MANUAL_GUI")

    def _close_all(self):
        if not self.engine:
            return
        n = self.engine.tracker.count()
        if n == 0:
            messagebox.showinfo("VORTEX", "Нет открытых позиций")
            return
        if not messagebox.askyesno("VORTEX", f"Закрыть ВСЕ {n} позиций?"):
            return
        self.engine.tracker.force_close_all(
            lambda pair: self.engine.market_data.get_price(pair))

    # ═══════════════════════════════════════════════════════════
    #  СОХРАНЕНИЕ НАСТРОЕК
    # ═══════════════════════════════════════════════════════════

    def _save_settings(self):
        c = dict(self.config)

        ex = c.setdefault("exchanges", {}).setdefault("binance", {})
        ex["api_key"] = self.settings_vars["api_key"].get()
        ex["api_secret"] = self.settings_vars["api_secret"].get()

        c["paper_mode"] = self.settings_vars["paper_mode"].get()
        c["paper_balance"] = _num(self.settings_vars["paper_balance"].get(), 10000)
        c["leverage"] = int(_num(self.settings_vars["leverage"].get(), 5))
        c["max_positions"] = int(_num(self.settings_vars["max_positions"].get(), 10))
        c["position_size_pct"] = _num(self.settings_vars["position_size_pct"].get(), 2.0)
        c["min_score"] = int(_num(self.settings_vars["min_score"].get(), 60))
        c["scan_interval"] = int(_num(self.settings_vars["scan_interval"].get(), 10))
        c["timeframe"] = self.settings_vars["timeframe"].get() or "15m"
        c["higher_tf"] = self.settings_vars["higher_tf"].get() or "1h"

        for k in ["sl_mult", "tp1_mult", "tp2_mult", "tp3_mult",
                  "tp1_close_pct", "tp2_close_pct", "trail_atr_mult"]:
            c[k] = _num(self.settings_vars[k].get(), c.get(k, 1.0))

        # Риск-менеджмент
        c["daily_loss_limit_pct"] = _num(self.settings_vars["daily_loss_limit_pct"].get(), 5.0)
        c["max_consec_losses_cooldown"] = int(_num(self.settings_vars["max_consec_losses_cooldown"].get(), 5))
        c["cooldown_minutes"] = int(_num(self.settings_vars["cooldown_minutes"].get(), 30))
        c["max_new_per_scan"] = int(_num(self.settings_vars["max_new_per_scan"].get(), 2))
        c["open_cooldown_sec"] = int(_num(self.settings_vars["open_cooldown_sec"].get(), 30))
        c["max_daily_trades"] = int(_num(self.settings_vars["max_daily_trades"].get(), 30))

        # ИИ параметры
        c["ai_veto_threshold"] = _num(self.settings_vars["ai_veto_threshold"].get(), 0.45)
        c["ml_retrain_every"] = int(_num(self.settings_vars["ml_retrain_every"].get(), 20))
        c["ml_min_samples"] = int(_num(self.settings_vars["ml_min_samples"].get(), 30))
        c["ai_veto_enabled"] = self.settings_vars["ai_veto_enabled"].get()
        c["context_veto_enabled"] = self.settings_vars["context_veto_enabled"].get()
        c["dynamic_params_enabled"] = self.settings_vars["dynamic_params_enabled"].get()

        strats = c.setdefault("strategies", {})
        for name in ["momentum", "mean_reversion", "breakout", "grid",
                     "scalping", "funding_arb", "liquidity_sweep"]:
            strats.setdefault(name, {})["enabled"] = self.settings_vars.get(
                f"strat_{name}", tk.BooleanVar(value=False)).get()

        c["telegram_token"] = self.settings_vars["telegram_token"].get()
        c["telegram_chat_id"] = self.settings_vars["telegram_chat_id"].get()

        raw = self.pairs_text.get("1.0", "end").strip()
        c["pairs"] = [p.strip() for p in raw.split("\n") if p.strip()]

        save_config(c)
        self.config = c
        self._update_mode_buttons()

        self.save_lbl.config(text="Сохранено! Перезапустите бота.", fg=C["green"])
        self.root.after(5000, lambda: self.save_lbl.config(text=""))

    # ═══════════════════════════════════════════════════════════
    #  ОБНОВЛЕНИЕ UI
    # ═══════════════════════════════════════════════════════════

    def _refresh(self):
        try:
            self._update_header()
            self._update_notif_badge()

            # Обновляем только активную вкладку (экономим CPU)
            tab_idx = self.notebook.index("current")
            if tab_idx == 0:
                self._update_dashboard()
            elif tab_idx == 1:
                self._update_signals()
            elif tab_idx == 2:
                self._update_positions()
            elif tab_idx == 3:
                self._update_trades()
            elif tab_idx == 4:
                self._update_analytics()
            elif tab_idx == 5:
                self._update_ai()
            elif tab_idx == 6:
                self._update_backtest()
            elif tab_idx == 7:
                self._update_logs()
            # tab 8 (settings) не обновляется автоматически

        except Exception as e:
            logging.getLogger("vortex.gui").error(f"Refresh error: {e}", exc_info=True)

        self.root.after(2000, self._refresh)

    def _update_header(self):
        if self.running and self.engine:
            self.status_dot.config(fg=C["green"])
            self.status_label.config(text="Работает", fg=C["green"])
            self.scan_label.config(text=f"Сканов: {self.engine._scan_count}")
        elif not self.running:
            pass  # уже обновлено при стопе

    def _update_dashboard(self):
        if not self.engine:
            return
        stats = self.engine.tracker.get_stats()
        risk_st = self.engine.risk.get_risk_status()
        status = self.engine.get_status()

        pnl = stats.get("total_pnl", 0)
        self.dash_cards["pnl"].config(
            text=f"{pnl:+.2f}%", fg=C["green"] if pnl >= 0 else C["red"])
        self.dash_cards["trades"].config(
            text=f"{stats.get('total_trades', 0)}", fg=C["blue"])
        wr = stats.get("winrate", 0)
        self.dash_cards["winrate"].config(
            text=f"{wr:.1f}%", fg=C["green"] if wr >= 50 else C["yellow"])
        self.dash_cards["positions"].config(
            text=f"{stats.get('open_positions', 0)}/{status.get('max_positions', 10)}",
            fg=C["blue"])
        dd = stats.get("max_drawdown", 0)
        self.dash_cards["drawdown"].config(
            text=f"{dd:.2f}%", fg=C["red"] if dd > 5 else C["text"])
        stopped = risk_st.get("daily_stopped", False)
        self.dash_cards["risk"].config(
            text="СТОП" if stopped else "OK",
            fg=C["red"] if stopped else C["green"])

        # ИИ Brain + ML + FeatureStore
        brain_st = status.get("brain", {})
        ml_st = status.get("ml", {})
        feat_st = status.get("features", {})
        
        learned = brain_st.get("total_learned", 0)
        snapshots = feat_st.get("snapshots", 0)
        ml_ready = ml_st.get("ready", False)

        if ml_ready:
            self.dash_cards["brain"].config(
                text=f"{learned} ⚡ {snapshots} 🧠", fg=C["green"])
        else:
            self.dash_cards["brain"].config(
                text=f"{learned} ⚡ {snapshots} 🧠", fg=C["yellow"])

        # Баланс
        if status.get("paper_mode"):
            bal = self.config.get("paper_balance", 10000)
            realized = stats.get("total_pnl", 0) * bal / 100
            total_bal = bal + realized
        else:
            total_bal = status.get("live_balance", 0)
            # Если баланс ещё не загружен — попробовать напрямую
            if total_bal == 0 and self.engine:
                try:
                    b = self.engine.exchange.get_balance()
                    total_bal = b.total
                    self.engine._live_balance = total_bal
                except Exception:
                    pass

        self.dash_cards["balance"].config(
            text=f"${total_bal:,.2f}",
            fg=C["green"] if total_bal > 0 else C["red"])

        # Позиции
        self._fill_positions(self.dash_pos_tree, mini=True)

        # Стратегии
        self.dash_strat_tree.delete(*self.dash_strat_tree.get_children())
        for name, s in stats.get("strategy_breakdown", {}).items():
            pv = s.get("pnl", 0)
            self.dash_strat_tree.insert("", "end", values=(
                name, s.get("trades", 0), s.get("wins", 0),
                f"{s.get('winrate', 0)}%", f"{pv:+.2f}%"
            ), tags=("green" if pv >= 0 else "red",))

        # Уведомления
        self._update_notifications()

    def _update_notif_badge(self):
        """Легковесное обновление бейджа (каждые 2с на любой вкладке)."""
        try:
            from core.alerts import alert_manager
            unread = alert_manager.get_unread_count()
            if unread > 0:
                self._notif_badge.config(text=f" {unread} ", bg=C["red"])
            else:
                self._notif_badge.config(text="", bg=C["bg2"])
        except Exception:
            pass

    def _update_notifications(self):
        """Обновить панель уведомлений и бейдж."""
        from core.alerts import alert_manager

        notifs = alert_manager.get_notifications(20)
        unread = alert_manager.get_unread_count()

        # Badge в хедере
        if unread > 0:
            self._notif_badge.config(text=f" {unread} ", bg=C["red"])
        else:
            self._notif_badge.config(text="", bg=C["bg2"])

        # Counter label
        total = len(alert_manager.notifications)
        self._notif_count_label.config(text=f"Всего: {total}")

        # Текстовый виджет — перерисовываем только если есть новое
        if total == self._last_notif_count:
            return
        self._last_notif_count = total

        # Отмечаем прочитанными при открытой вкладке "Обзор"
        alert_manager.mark_read()

        self._notif_text.config(state="normal")
        self._notif_text.delete("1.0", "end")

        for n in notifs:
            # Выбор тега заголовка по цвету
            if "green" in n.color or "#3fb950" in n.color:
                title_tag = "title_green"
            elif "red" in n.color or "#f85" in n.color:
                title_tag = "title_red"
            elif "orange" in n.color or "#f08" in n.color:
                title_tag = "title_orange"
            else:
                title_tag = "title_blue"

            self._notif_text.insert("end", f"{n.title}", title_tag)
            self._notif_text.insert("end", f"  {n.message}", "msg")
            self._notif_text.insert("end", f"  {n.age_str()}\n", "time")

        self._notif_text.config(state="disabled")

    def _update_signals(self):
        if not self.engine:
            return

        analysis = self.engine.get_pair_analysis()
        min_score = self.config.get("min_score", 60)

        self.sig_info_label.config(
            text=f"Пар: {len(analysis)} | Мин. score: {min_score} | "
                 f"Обновлено: {time.strftime('%H:%M:%S')}")

        self.sig_tree.delete(*self.sig_tree.get_children())

        # Сортируем по лучшему score
        items = []
        for pair, data in analysis.items():
            sigs = data.get("signals", [])
            best_score = sigs[0].get("score", 0) if sigs else 0
            items.append((pair, data, best_score))
        items.sort(key=lambda x: x[2], reverse=True)

        for pair, data, best_score in items:
            regime = data.get("regime", "?")
            confidence = data.get("confidence", 0)
            sigs = data.get("signals", [])

            best_side = sigs[0].get("side", "—").upper() if sigs else "—"
            best_strat = sigs[0].get("strategy", "—") if sigs else "—"
            reasons = ", ".join(sigs[0].get("reasons", [])) if sigs else ""
            all_strats = ", ".join(data.get("active_strategies", []))

            # Цвет по score
            if best_score >= min_score:
                tag = "green" if best_side == "LONG" else "red"
            elif best_score >= min_score * 0.7:
                tag = "yellow"
            else:
                tag = ""

            # Цвет режима в отдельный tag
            regime_display = regime.upper().replace("_", " ")

            # Данные лучшего сигнала для колонок entry/sl/tp1/rr
            best_entry = f"{sigs[0].get('entry', 0):.6g}" if sigs else "—"
            best_sl = f"{sigs[0].get('sl', 0):.6g}" if sigs else "—"
            best_tp1 = f"{sigs[0].get('tp1', 0):.6g}" if sigs else "—"
            if sigs:
                e = sigs[0].get("entry", 0)
                s = sigs[0].get("sl", 0)
                t = sigs[0].get("tp1", 0)
                risk_v = abs(e - s) if e and s else 0
                reward_v = abs(t - e) if t and e else 0
                rr_str = f"{reward_v / risk_v:.1f}" if risk_v > 0 else "—"
            else:
                rr_str = "—"

            self.sig_tree.insert("", "end", values=(
                pair,
                f"{data.get('price', 0):.6g}",
                regime_display,
                f"{confidence:.0f}",
                best_side,
                best_score,
                best_strat,
                best_entry,
                best_sl,
                best_tp1,
                rr_str,
                reasons,
            ), tags=(tag,))

    def _fill_positions(self, tree, mini=False):
        tree.delete(*tree.get_children())
        if not self.engine:
            return
        for pair, pos in self.engine.tracker.get_open_positions().items():
            pnl_pct = pos.get("pnl_pct", 0)
            tag = "green" if pnl_pct >= 0 else "red"
            if mini:
                tree.insert("", "end", values=(
                    pair, pos["side"].upper(), f"{pos['entry']:.6g}",
                    f"{pnl_pct:+.2f}", pos["strategy"], pos.get("score", 0),
                    f"{pos['trail_sl']:.6g}", f"{pos['tp1']:.6g}",
                    _age(pos["open_time"]),
                ), tags=(tag,))
            else:
                tree.insert("", "end", values=(
                    pair, pos["side"].upper(), f"{pos['entry']:.6g}",
                    f"{pnl_pct:+.2f}", f"{pos.get('unrealized_pnl_usdt', 0):+.2f}",
                    f"{pos['qty']:.4g}", pos["strategy"], pos.get("regime", ""),
                    pos.get("score", 0), f"{pos['trail_sl']:.6g}",
                    f"{pos['tp1']:.6g}", "+" if pos.get("breakeven_set") else "-",
                    _age(pos["open_time"]),
                ), tags=(tag,))

    def _update_positions(self):
        self._fill_positions(self.pos_tree, mini=False)

    def _update_trades(self):
        if not self.engine:
            return
        self.trades_tree.delete(*self.trades_tree.get_children())
        for t in reversed(self.engine.tracker.get_recent_trades(100)):
            pv = t.get("pnl_pct", 0)
            dur = t.get("duration", "")
            if isinstance(dur, (int, float)):
                if dur < 60:
                    dur = f"{int(dur)}с"
                elif dur < 3600:
                    dur = f"{int(dur // 60)}м"
                else:
                    dur = f"{int(dur // 3600)}ч {int((dur % 3600) // 60)}м"
            max_pnl = t.get("max_pnl_pct", 0)
            reasons = ", ".join(t.get("reasons", [])) if isinstance(t.get("reasons"), list) else str(t.get("reasons", ""))
            self.trades_tree.insert("", "end", values=(
                t.get("pair", ""),
                t.get("side", "").upper(),
                f"{t.get('entry', 0):.6g}",
                f"{t.get('exit', 0):.6g}",
                f"{pv:+.2f}",
                f"{t.get('r_multiple', 0):+.1f}R",
                t.get("strategy", ""),
                t.get("regime", ""),
                t.get("score", 0),
                t.get("reason", ""),
                "+" if t.get("tp1_hit") else "-",
                dur,
                f"{max_pnl:+.2f}" if isinstance(max_pnl, (int, float)) else str(max_pnl),
                reasons,
            ), tags=("green" if pv >= 0 else "red",))

    def _update_logs(self):
        buf = gui_log_handler.buffer
        new = buf[self._log_index:]
        if not new:
            return
        self.log_text.config(state="normal")
        for line in new:
            tag = "info"
            if "ERROR" in line:
                tag = "error"
            elif "TRADE" in line:
                tag = "trade"
            elif "WARNING" in line:
                tag = "warn"
            self.log_text.insert("end", line + "\n", tag)
        self._log_index = len(buf)
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _clear_logs(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")
        gui_log_handler.buffer.clear()
        self._log_index = 0

    # ═══════════════════════════════════════════════════════════
    #  CLOSE
    # ═══════════════════════════════════════════════════════════

    def _on_close(self):
        if self.running:
            if messagebox.askyesno("VORTEX", "Бот работает. Остановить и выйти?"):
                self._stop_bot()
                self.root.destroy()
        else:
            self.root.destroy()

    def run(self):
        self.root.mainloop()


# ═══════════════════════════════════════════════════════════
#  HELPERS
# ═══════════════════════════════════════════════════════════

def _num(s, default=0):
    try:
        return float(s)
    except (ValueError, TypeError):
        return default

def _age(t):
    e = time.time() - t
    if e < 60:    return f"{int(e)}с"
    if e < 3600:  return f"{int(e // 60)}м"
    return f"{int(e // 3600)}ч {int((e % 3600) // 60)}м"


if __name__ == "__main__":
    app = VortexApp()
    app.run()
