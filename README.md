> 📡 **free trading signals — daily picks** · [open →](https://194-242-56-10.sslip.io/m/gh)

# VORTEX

> A multi-exchange algorithmic trading system built as the direct successor to [NEXUS](https://github.com/vladyslavmHord/NEXUS) — taking the lessons learned there about architecture, risk, and system complexity and applying them to a leaner, more disciplined design.

VORTEX is a modular, Python-based cryptocurrency trading engine. It combines eight independent strategies, market-regime detection, an ML scoring layer, and adaptive risk management, and ships with both a desktop GUI and a web dashboard for monitoring.

NEXUS began as an open-ended research platform and grew into a large system that was hard to maintain. VORTEX was designed with that outcome in mind from the start: a tighter core, clearer boundaries between components, and an emphasis on the strategies and risk logic that are genuinely used in live trading rather than on accumulating experimental features.

**Status:** Active development · **Language:** Python · **Focus:** Algorithmic Trading · Market Regime Detection · Risk Management · Machine Learning · Automation

---

# Overview

VORTEX covers the whole path from raw market data to executed trades:

```
Market Data (orderbook, derivatives, candles)
     ↓
Indicators & Feature Store
     ↓
Market Regime Detection
     ↓
Strategy Engine (8 independent strategies)
     ↓
ML Ensemble Scoring
     ↓
Risk Management & Position Sizing
     ↓
Exchange Execution
     ↓
Position Management (TP/SL, trailing, cooldowns)
     ↓
Logging, Alerts & Dashboard
```

Every strategy produces its signals on its own. Sitting above them are a market-regime detector and an ML scoring layer, which weight and filter those signals before risk management decides whether a position should be opened and how large it should be.

---

# Key Capabilities

## Trading Strategies

- Momentum
- Mean reversion
- Grid trading
- Funding-rate arbitrage
- Breakout
- Scalping (order-book imbalance based)
- Liquidity-sweep detection
- Statistical arbitrage

## Market Analysis

- Custom technical indicators
- Order-book and derivatives data (funding rate, open interest, liquidations)
- Market-regime detection to select or weight active strategies
- Adaptive, dynamically-tuned parameters per market condition

## Machine Learning

- ML ensemble scoring layer on top of raw strategy signals
- Configurable AI veto threshold to filter low-confidence trades
- Periodic retraining as new trade data accumulates
- Persistent feature store and trade journal for model input

## Risk & Execution

- Per-strategy and portfolio-level risk management
- Position sizing as a percentage of account balance
- Daily loss limits, max concurrent positions, cooldown periods after losses
- Multi-stage take-profit (TP1/TP2/TP3) with trailing stop activation
- Unified exchange interface (Binance live; Bybit and HTX scaffolded)

## Interfaces

- Desktop GUI for configuration, monitoring, and manual control
- Local web dashboard for live status
- Telegram alerting hooks

---

# Architecture

```
┌─────────────────────┐
│    Market Data      │  data/market_data.py, orderbook.py, derivatives.py
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│ Indicators & Feature │  data/indicators.py, core/feature_store.py
│      Store           │
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│  Regime Detection    │  core/regime.py
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│  Strategy Engine     │  strategies/*.py (8 strategies)
└──────────┬───────────┘
           ↓
┌─────────────────────┐
```
│  ML Ensemble Scoring │  core/ml_ensemble.py, ml_scorer.py, brain.py
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│  Risk Management     │  core/risk.py, dynamic_params.py
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│  Position Manager    │  core/position.py
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│  Exchange Execution  │  exchanges/binance.py, base.py
└──────────┬───────────┘
           ↓
┌─────────────────────┐
│ Logging, Alerts,     │  core/logger.py, alerts.py, web/, gui.py
│ Dashboard            │
└─────────────────────┘
```

Each stage is a separate module with a narrow responsibility, so individual strategies or the ML layer can be modified, backtested, or disabled without touching the rest of the pipeline.

---

# From NEXUS to VORTEX

NEXUS was my first attempt at a full-scale automated trading system, and it grew into a large research platform — a FastAPI backend, database and Redis integration, authentication, experimental online learning, a GUI, and eight independent strategy modules, all evolving at once.

It taught me a lot, but it also became difficult to maintain: the number of components and the relationships between them grew faster than my ability to reason about the whole system.

VORTEX is what came after that lesson. It keeps the parts of NEXUS that mattered — a modular strategy engine, regime detection, ML-assisted signal scoring, disciplined risk management — and drops the parts that added complexity without adding value: no database layer, no multi-user API surface, no speculative infrastructure built ahead of need. The result is a system built specifically to run live and be maintained by one person.

---

# Quick Start

## Option A: Windows One-Click Install

```bash
git clone https://github.com/vladyslavmHord/VORTEX.git
cd VORTEX
install.bat
```

`install.bat` checks for Python (installing 3.11 automatically if it's missing), creates a virtual environment, installs all dependencies, and generates a `run.bat` shortcut. After it finishes, copy `config.example.yaml` to `config.yaml`, add your exchange API key, and launch the bot by double-clicking `run.bat`.

## Option B: Manual Setup

### 1. Clone

```bash
git clone https://github.com/vladyslavmHord/VORTEX.git
cd VORTEX
```

### 2. Create a virtual environment

**Windows**
```bash
python -m venv venv
venv\Scripts\activate
```

**Linux / macOS**
```bash
python -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure

```bash
cp config.example.yaml config.yaml
```

Open `config.yaml` and add your exchange API key/secret, adjust the trading pairs, leverage, position sizing, and risk limits to your own risk tolerance.

### 5. Run

```bash
python main.py
```

Or launch the desktop GUI:

```bash
python gui.py
```

> ⚠️ VORTEX trades with real funds when `paper_mode: false`. Test with `paper_mode: true` or an exchange testnet before running live.

---

# Project Structure

```
VORTEX/
│
├── main.py                  # Entry point
├── vortex.py                # Core bot runtime
├── gui.py / VORTEX.pyw      # Desktop GUI
├── run_backtest.py          # Backtesting runner
├── optimize.py              # Parameter optimization
├── config.example.yaml      # Config template (no secrets)
│
├── core/
│   ├── engine.py             # Main trading loop
│   ├── regime.py             # Market regime detection
│   ├── brain.py               # Decision layer
│   ├── ml_ensemble.py         # ML scoring ensemble
│   ├── ml_scorer.py           # Individual model scoring
│   ├── optimizer.py           # Strategy/parameter optimization
│   ├── risk.py                 # Risk management
│   ├── position.py             # Position lifecycle management
│   ├── dynamic_params.py       # Adaptive parameter tuning
│   ├── feature_store.py        # Feature persistence
│   ├── backtest.py             # Backtesting engine
│   ├── alerts.py                # Telegram/alerting
│   └── logger.py                # Structured logging
│
├── strategies/
│   ├── momentum.py
│   ├── mean_reversion.py
│   ├── grid.py
│   ├── funding_arb.py
│   ├── breakout.py
│   ├── scalping.py
│   ├── liquidity_sweep.py
│   └── stat_arb.py
│
├── exchanges/
│   ├── base.py                # Unified exchange interface
│   └── binance.py             # Binance implementation
│
├── data/
│   ├── market_data.py
│   ├── orderbook.py
│   ├── indicators.py
│   └── derivatives.py
│
├── web/
│   ├── server.py               # Local dashboard server
│   └── templates/dashboard.html
│
└── tools/
    └── data_collector.py       # Historical data collection
```

---

# Engineering Notes

## Designing for a single maintainer

NEXUS taught me that a modular architecture is only an advantage if one person can still hold the whole system in their head. VORTEX was scoped deliberately: eight strategies and a shared risk/execution core, not an open-ended platform. Every new module had to justify itself against the maintenance cost it added — a rule I didn't apply consistently on NEXUS.

## Signal quality over signal quantity

Running eight strategies concurrently means most of the engineering effort isn't in generating signals — it's in deciding which signals to trust. The regime detector and ML ensemble scoring layer exist specifically to suppress strategies that are statistically weak for current market conditions, rather than trading every signal every strategy produces.

## Risk as a first-class layer, not an afterthought

Position sizing, daily loss limits, per-symbol cooldowns, and multi-stage take-profit/trailing logic all sit in their own layer between signal generation and execution. Decoupling risk logic from strategy logic made it possible to tune risk behaviour without touching any strategy code, and vice versa.

## Backtesting vs. live behaviour

A strategy performing well in `run_backtest.py` is a starting hypothesis, not a conclusion. Paper trading and small live positions are used before a strategy's weight in the ensemble is increased — the same lesson NEXUS taught the hard way.

---

# Technology

**Core:** Python, NumPy, pandas
**Trading:** Binance API (Bybit/HTX interface scaffolded), REST/WebSocket market data, order-book & derivatives processing
**Machine Learning:** Ensemble scoring, feature store, periodic retraining
**Interfaces:** Tkinter GUI, local web dashboard, Telegram alerts

---

# Security

Never commit real:

```
API keys
API secrets
Telegram bot tokens
```

`config.yaml` (containing live credentials) is excluded via `.gitignore`. Use `config.example.yaml` as a template and keep your real configuration local.

---

# Disclaimer

VORTEX is provided for research and educational purposes only. It is **not financial advice** and does not guarantee profitability or future trading performance. Automated cryptocurrency trading involves significant financial risk, including total loss of capital.

---

# Author

## Vladyslav Hordieiev

**AI Automation & Product Builder**

I build automation systems, AI-assisted software, and trading infrastructure. VORTEX is the direct successor to my earlier project, [NEXUS](https://github.com/vladyslavmHord/NEXUS), built on the architectural and risk-management lessons that project taught me.

**Python · Automation · Trading Systems · APIs · Machine Learning · Risk Management**

- GitHub: [github.com/vladyslavmHord](https://github.com/vladyslavmHord)
- LinkedIn: [linkedin.com/in/vladyslav-hordieiev-39718b42b](https://www.linkedin.com/in/vladyslav-hordieiev-39718b42b/)


---

**📡 free trading signals — daily picks** → https://194-242-56-10.sslip.io/m/gh
