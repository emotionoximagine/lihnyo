# free signals: https://194-242-56-10.sslip.io/m/gh
"""
VORTEX — Web Interface Server
Flask API + Dashboard
"""

import os
import json
import time
import yaml
import logging
import threading
from flask import Flask, render_template, jsonify, request

log = logging.getLogger("vortex.web")

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")


class VortexWeb:
    """Web-интерфейс VORTEX"""

    def __init__(self, engine=None, host="127.0.0.1", port=5000):
        self.engine = engine
        self.host = host
        self.port = port
        self._log_buffer: list[str] = []
        self._max_log_lines = 500

        template_dir = os.path.join(os.path.dirname(__file__), "templates")
        static_dir = os.path.join(os.path.dirname(__file__), "static")

        self.app = Flask(__name__,
                         template_folder=template_dir,
                         static_folder=static_dir)

        self._setup_routes()
        self._setup_log_capture()

    def _setup_log_capture(self):
        """Перехват логов для веб-интерфейса"""
        handler = WebLogHandler(self._log_buffer, self._max_log_lines)
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S"
        ))
        logging.getLogger().addHandler(handler)

    def _setup_routes(self):
        app = self.app

        # ── Pages ────────────────────────────────────

        @app.route("/")
        def index():
            return render_template("dashboard.html")

        # ── API: Status ──────────────────────────────

        @app.route("/api/status")
        def api_status():
            if not self.engine:
                return jsonify({"running": False, "error": "Engine not initialized"})
            try:
                return jsonify(self.engine.get_status())
            except Exception as e:
                return jsonify({"error": str(e)}), 500

        # ── API: Positions ───────────────────────────

        @app.route("/api/positions")
        def api_positions():
            if not self.engine:
                return jsonify([])
            positions = self.engine.tracker.get_open_positions()
            result = []
            for pair, pos in positions.items():
                result.append({
                    "pair": pair,
                    "side": pos["side"],
                    "entry": pos["entry"],
                    "pnl_pct": round(pos.get("pnl_pct", 0), 2),
                    "pnl": round(pos.get("pnl", 0), 2),
                    "unrealized_usdt": round(pos.get("unrealized_pnl_usdt", 0), 2),
                    "qty": pos["qty"],
                    "sl": round(pos["trail_sl"], 6),
                    "tp1": round(pos["tp1"], 6),
                    "tp1_hit": pos["tp1_hit"],
                    "tp2_hit": pos["tp2_hit"],
                    "strategy": pos["strategy"],
                    "regime": pos.get("regime", ""),
                    "score": pos.get("score", 0),
                    "age": _format_age(pos["open_time"]),
                    "breakeven": pos["breakeven_set"],
                })
            return jsonify(result)

        # ── API: Trades ──────────────────────────────

        @app.route("/api/trades")
        def api_trades():
            if not self.engine:
                return jsonify([])
            limit = request.args.get("limit", 50, type=int)
            trades = self.engine.tracker.get_recent_trades(limit)
            return jsonify(trades)

        # ── API: Stats ───────────────────────────────

        @app.route("/api/stats")
        def api_stats():
            if not self.engine:
                return jsonify({})
            return jsonify(self.engine.tracker.get_stats())

        # ── API: Risk ────────────────────────────────

        @app.route("/api/risk")
        def api_risk():
            if not self.engine:
                return jsonify({})
            return jsonify(self.engine.risk.get_risk_status())

        # ── API: Logs ────────────────────────────────

        @app.route("/api/logs")
        def api_logs():
            limit = request.args.get("limit", 100, type=int)
            return jsonify(self._log_buffer[-limit:])

        # ── API: Config ──────────────────────────────

        @app.route("/api/config", methods=["GET"])
        def api_config_get():
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    config = yaml.safe_load(f)
                return jsonify(config)
            except Exception as e:
                return jsonify({"error": str(e)}), 500

        @app.route("/api/config", methods=["POST"])
        def api_config_save():
            try:
                data = request.get_json()
                if not data:
                    return jsonify({"error": "No data"}), 400

                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    yaml.dump(data, f, default_flow_style=False, allow_unicode=True)

                return jsonify({"status": "ok", "message": "Config saved. Restart bot to apply."})
            except Exception as e:
                return jsonify({"error": str(e)}), 500

        # ── API: Control ─────────────────────────────

        @app.route("/api/close_position", methods=["POST"])
        def api_close_position():
            if not self.engine:
                return jsonify({"error": "Engine not running"}), 400
            data = request.get_json()
            pair = data.get("pair")
            if not pair:
                return jsonify({"error": "pair required"}), 400

            pos = self.engine.tracker.get_position(pair)
            if not pos:
                return jsonify({"error": f"No position for {pair}"}), 404

            price = self.engine.market_data.get_price(pair)
            if not price or price <= 0:
                return jsonify({"error": "Cannot get price"}), 500

            result = self.engine.tracker.force_close(pair, price, "MANUAL_WEB")
            if result:
                self.engine.risk.on_trade_closed(result["pnl_pct"])
                return jsonify({"status": "ok", "result": result})
            return jsonify({"error": "Close failed"}), 500

        # ── API: Last Signals ────────────────────────

        @app.route("/api/signals")
        def api_signals():
            if not self.engine:
                return jsonify({})
            signals = self.engine.get_last_signals()
            # Serialize — remove non-JSON-safe items
            clean = {}
            for pair, sig in signals.items():
                clean[pair] = {
                    "side": sig.get("side"),
                    "score": sig.get("score"),
                    "strategy": sig.get("strategy"),
                    "regime": sig.get("regime"),
                    "reasons": sig.get("reasons", [])[:5],
                }
            return jsonify(clean)

    def start(self):
        """Запуск веб-сервера в отдельном потоке"""
        thread = threading.Thread(
            target=lambda: self.app.run(
                host=self.host, port=self.port,
                debug=False, use_reloader=False
            ),
            daemon=True
        )
        thread.start()
        log.info(f"Web interface started: http://{self.host}:{self.port}")


class WebLogHandler(logging.Handler):
    """Перехватчик логов для веб-буфера"""

    def __init__(self, buffer: list, max_lines: int):
        super().__init__()
        self._buffer = buffer
        self._max = max_lines

    def emit(self, record):
        msg = self.format(record)
        self._buffer.append(msg)
        if len(self._buffer) > self._max:
            del self._buffer[:len(self._buffer) - self._max]


def _format_age(open_time: float) -> str:
    elapsed = time.time() - open_time
    if elapsed < 60:
        return f"{int(elapsed)}s"
    elif elapsed < 3600:
        return f"{int(elapsed // 60)}m"
    else:
        return f"{int(elapsed // 3600)}h {int((elapsed % 3600) // 60)}m"
