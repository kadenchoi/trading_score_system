# Trade Score System v2 — Long / Middle / Short Config

Local Streamlit dashboard with strategy-aware scoring and position memory.

## Strategy profiles

| Strategy | Typical holding | Market bars | Trend MAs | Targets |
|---|---:|---:|---:|---:|
| Short Term | 1–10 trading days | 1h | 20 / 50 / 200 | 1R / 2R / 3R |
| Middle Term | 2–12 weeks | 1d | 20 / 50 / 200 | 1.5R / 2.5R / 4R |
| Long Term | 3–18 months | 1wk | 10 / 20 / 40 | 2R / 3.5R / 6R |

All values are editable in `strategy_config.json`.

## Important design choice: strategy snapshot

When you save a buy, the app stores:

- exact entry price
- shares
- Buy Score / grade
- initial stop
- T1 / T2 / T3
- selected strategy key
- the **full strategy config snapshot used at entry**

This means editing `strategy_config.json` later affects **new trades only**. Existing open trades keep the rules they were opened with.

Existing v1 databases are automatically migrated. Old positions default to `middle` strategy.

## Score weights

### Short Term
- Trend 20
- Location 15
- Momentum 25
- Volume 20
- Structure 15
- Risk/Reward 5

Short trades prioritize momentum, volume and structure.

### Middle Term
- Trend 25
- Location 20
- Momentum 20
- Volume 15
- Structure 10
- Risk/Reward 10

Balanced default swing setup.

### Long Term
- Trend 30
- Location 25
- Momentum 15
- Volume 10
- Structure 10
- Risk/Reward 10

Long positions prioritize trend and entry location more than short-term momentum noise.

## Automatic exits

Every strategy has configurable:

- initial ATR stop distance
- support buffer
- maximum stop percentage
- T1 / T2 / T3 R multiples
- ATR trailing distance after T2
- ATR trailing distance after T3
- Sell Score thresholds such as RSI floor, heavy red volume and pullback ATR

## Install

```bash
cd trade_score_system
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Config file

Edit:

```text
strategy_config.json
```

The app has a **Strategy Config** tab that shows all active values.

## Data note

The current implementation uses yfinance for research/personal decision support. It does not place broker orders.
