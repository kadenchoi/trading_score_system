from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Dict, Any, Optional, Tuple
import math

import numpy as np
import pandas as pd
import yfinance as yf

from strategy import get_strategy


@dataclass
class TradePlan:
    entry: float
    support: float
    initial_stop: float
    risk_per_share: float
    t1: float
    t2: float
    t3: float
    atr: float
    target_r: list[float]

    def as_dict(self):
        return asdict(self)


def fetch_history(
    ticker: str,
    strategy: str | None = None,
    config: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    cfg = config or get_strategy(strategy)
    ticker = ticker.strip().upper()
    data_cfg = cfg["data"]
    df = yf.download(
        ticker,
        period=data_cfg["period"],
        interval=data_cfg["interval"],
        auto_adjust=True,
        progress=False,
        multi_level_index=False,
    )
    if df is None or df.empty:
        raise ValueError(f"No market data returned for {ticker}")

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]

    expected = {"Open", "High", "Low", "Close", "Volume"}
    missing = expected - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns for {ticker}: {sorted(missing)}")

    return df.dropna(subset=["Open", "High", "Low", "Close"]).copy()


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return (100 - (100 / (1 + rs))).fillna(100)


def add_indicators(df: pd.DataFrame, config: Dict[str, Any]) -> pd.DataFrame:
    x = df.copy()
    ind = config["indicators"]

    fast = int(ind["fast_ma"])
    slow = int(ind["slow_ma"])
    regime = int(ind["regime_ma"])
    rsi_n = int(ind["rsi"])
    atr_n = int(ind["atr"])
    vol_n = int(ind["volume_ma"])
    breakout_n = int(ind["breakout_lookback"])
    support_n = int(ind["support_lookback"])
    resistance_n = int(ind["resistance_lookback"])

    x["FAST_MA"] = x["Close"].rolling(fast).mean()
    x["SLOW_MA"] = x["Close"].rolling(slow).mean()
    x["REGIME_MA"] = x["Close"].rolling(regime).mean()

    ema12 = x["Close"].ewm(span=12, adjust=False).mean()
    ema26 = x["Close"].ewm(span=26, adjust=False).mean()
    x["MACD"] = ema12 - ema26
    x["MACD_SIGNAL"] = x["MACD"].ewm(span=9, adjust=False).mean()
    x["MACD_HIST"] = x["MACD"] - x["MACD_SIGNAL"]
    x["RSI"] = _rsi(x["Close"], rsi_n)

    prev_close = x["Close"].shift(1)
    tr = pd.concat(
        [
            x["High"] - x["Low"],
            (x["High"] - prev_close).abs(),
            (x["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    x["ATR"] = tr.rolling(atr_n).mean()
    x["VOL_MA"] = x["Volume"].rolling(vol_n).mean()
    x["BREAKOUT_PREV"] = x["High"].shift(1).rolling(breakout_n).max()
    x["SUPPORT_PREV"] = x["Low"].shift(1).rolling(support_n).min()
    x["RESISTANCE_PREV"] = x["High"].shift(1).rolling(resistance_n).max()
    return x


def _safe(v: Any, fallback: float = 0.0) -> float:
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return fallback
        return f
    except Exception:
        return fallback


def _minimum_bars(config: Dict[str, Any]) -> int:
    ind = config["indicators"]
    return max(
        int(ind["regime_ma"]),
        int(ind["resistance_lookback"]),
        int(ind["breakout_lookback"]),
    ) + 10


def make_trade_plan(
    row: pd.Series,
    config: Dict[str, Any],
    entry_price: Optional[float] = None,
) -> TradePlan:
    risk_cfg = config["risk"]
    entry = _safe(entry_price if entry_price is not None else row["Close"])
    atr = max(_safe(row.get("ATR")), entry * 0.005)

    candidates = []
    for key in ("FAST_MA", "SLOW_MA", "SUPPORT_PREV"):
        v = _safe(row.get(key), fallback=np.nan)
        if not math.isnan(v) and 0 < v < entry:
            candidates.append(v)

    support = max(candidates) if candidates else entry - float(risk_cfg["initial_atr"]) * atr
    structure_stop = support - float(risk_cfg["support_buffer_atr"]) * atr
    minimum_atr_stop = entry - float(risk_cfg["initial_atr"]) * atr
    initial_stop = min(structure_stop, minimum_atr_stop)

    max_stop_pct = float(risk_cfg["max_stop_pct"])
    if initial_stop <= 0 or (entry - initial_stop) / entry > max_stop_pct:
        initial_stop = entry - min(float(risk_cfg["fallback_atr"]) * atr, entry * max_stop_pct)

    min_risk_pct = float(risk_cfg["min_risk_pct"])
    risk = max(entry - initial_stop, entry * min_risk_pct)
    target_r = [float(v) for v in risk_cfg["target_r"]]

    return TradePlan(
        entry=round(entry, 4),
        support=round(support, 4),
        initial_stop=round(entry - risk, 4),
        risk_per_share=round(risk, 4),
        t1=round(entry + target_r[0] * risk, 4),
        t2=round(entry + target_r[1] * risk, 4),
        t3=round(entry + target_r[2] * risk, 4),
        atr=round(atr, 4),
        target_r=target_r,
    )


def _weighted_breakdown(ratios: Dict[str, float], config: Dict[str, Any]) -> Dict[str, int]:
    weights = config["score_weights"]
    out = {}
    for key, weight in weights.items():
        out[key] = int(round(float(weight) * min(max(ratios.get(key, 0.0), 0.0), 1.0)))
    return out


def buy_score(
    df: pd.DataFrame,
    config: Dict[str, Any],
    entry_price: Optional[float] = None,
) -> Dict[str, Any]:
    x = add_indicators(df, config)
    min_bars = _minimum_bars(config)
    if len(x) < min_bars:
        raise ValueError(f"Need at least {min_bars} bars for {config['display_name']} score.")

    row = x.iloc[-1]
    prev = x.iloc[-2]
    close = _safe(row["Close"])
    atr = max(_safe(row["ATR"]), close * 0.005)
    buy_cfg = config["buy"]
    reasons = []
    ratios = {k: 0.0 for k in config["score_weights"]}

    # TREND
    if close > _safe(row["FAST_MA"]):
        ratios["Trend"] += 0.25
        reasons.append("Price > fast MA")
    if _safe(row["FAST_MA"]) > _safe(row["SLOW_MA"]):
        ratios["Trend"] += 0.25
        reasons.append("Fast MA > slow MA")
    if _safe(row["SLOW_MA"]) > _safe(row["REGIME_MA"]):
        ratios["Trend"] += 0.25
        reasons.append("Slow MA > regime MA")
    slope_bars = min(5, max(2, len(x) - 1))
    if _safe(row["FAST_MA"]) > _safe(x["FAST_MA"].iloc[-1 - slope_bars]):
        ratios["Trend"] += 0.25
        reasons.append("Fast MA rising")

    # LOCATION
    fast_ma = _safe(row["FAST_MA"])
    slow_ma = _safe(row["SLOW_MA"])
    dist_fast = abs(close - fast_ma) / atr if atr else 99
    dist_slow = abs(close - slow_ma) / atr if atr else 99
    if dist_fast <= float(buy_cfg["near_fast_ma_atr"]):
        ratios["Location"] += 0.40
        reasons.append("Near fast MA")
    elif dist_fast <= float(buy_cfg["near_fast_ma_atr"]) * 2:
        ratios["Location"] += 0.20
    if dist_slow <= float(buy_cfg["near_slow_ma_atr"]):
        ratios["Location"] += 0.25
        reasons.append("Near slow MA")
    elif close > slow_ma:
        ratios["Location"] += 0.10
    resistance = _safe(row["RESISTANCE_PREV"])
    if resistance > 0:
        pct_from_high = (close / resistance) - 1
        if -0.10 <= pct_from_high <= 0.04:
            ratios["Location"] += 0.20
            reasons.append("Near prior resistance / breakout zone")
    if close >= slow_ma:
        ratios["Location"] += 0.15

    # MOMENTUM
    rsi = _safe(row["RSI"])
    constructive_low, constructive_high = map(float, buy_cfg["constructive_rsi"])
    acceptable_low, acceptable_high = map(float, buy_cfg["acceptable_rsi"])
    if constructive_low <= rsi <= constructive_high:
        ratios["Momentum"] += 0.40
        reasons.append("RSI in constructive zone")
    elif acceptable_low <= rsi <= acceptable_high:
        ratios["Momentum"] += 0.20
    if _safe(row["MACD"]) > _safe(row["MACD_SIGNAL"]):
        ratios["Momentum"] += 0.35
        reasons.append("MACD bullish")
    hist_compare_idx = -min(4, len(x))
    if _safe(row["MACD_HIST"]) > _safe(x["MACD_HIST"].iloc[hist_compare_idx]):
        ratios["Momentum"] += 0.25
        reasons.append("MACD histogram improving")

    # VOLUME
    vol = _safe(row["Volume"])
    vol_ma = max(_safe(row["VOL_MA"]), 1.0)
    if close > _safe(prev["Close"]) and vol >= float(buy_cfg["strong_volume_multiple"]) * vol_ma:
        ratios["Volume"] += 0.55
        reasons.append("Up bar on strong volume")
    elif close > _safe(prev["Close"]) and vol >= float(buy_cfg["normal_volume_multiple"]) * vol_ma:
        ratios["Volume"] += 0.35
    balance_bars = int(buy_cfg["volume_balance_bars"])
    recent = x.iloc[-balance_bars:].copy()
    direction_up = recent["Close"] >= recent["Close"].shift(1)
    up_vol = recent.loc[direction_up, "Volume"].sum()
    down_vol = recent.loc[~direction_up, "Volume"].sum()
    if down_vol == 0 or up_vol > 1.1 * down_vol:
        ratios["Volume"] += 0.45
        reasons.append("Recent up-volume dominates")

    # STRUCTURE
    breakout = _safe(row["BREAKOUT_PREV"])
    if breakout > 0 and close > breakout:
        ratios["Structure"] += 0.60
        reasons.append("Breakout above lookback high")
    hl_bars = int(buy_cfg["higher_low_bars"])
    if len(x) >= hl_bars * 2:
        recent_low = _safe(x["Low"].iloc[-hl_bars:].min())
        prior_low = _safe(x["Low"].iloc[-hl_bars * 2:-hl_bars].min())
        if recent_low > prior_low:
            ratios["Structure"] += 0.40
            reasons.append("Higher-low structure")

    # RISK / REWARD
    plan = make_trade_plan(row, config, entry_price=entry_price)
    room = max(_safe(row["RESISTANCE_PREV"]) - plan.entry, 0)
    r = max(plan.risk_per_share, 1e-9)
    rr_to_old_high = room / r
    stop_pct = plan.risk_per_share / plan.entry
    if rr_to_old_high >= float(buy_cfg["rr_full_score"]):
        ratios["RiskReward"] += 0.60
        reasons.append("Good R:R to prior resistance")
    elif rr_to_old_high >= float(buy_cfg["rr_partial_score"]):
        ratios["RiskReward"] += 0.30
    if stop_pct <= float(buy_cfg["good_stop_pct"]):
        ratios["RiskReward"] += 0.40
        reasons.append("Stop distance is efficient")
    elif stop_pct <= float(buy_cfg["acceptable_stop_pct"]):
        ratios["RiskReward"] += 0.20

    breakdown = _weighted_breakdown(ratios, config)
    total = min(int(sum(breakdown.values())), 100)
    grade = "A+" if total >= 85 else "A" if total >= 75 else "B" if total >= 65 else "C" if total >= 50 else "D"

    return {
        "score": total,
        "grade": grade,
        "breakdown": breakdown,
        "max_scores": config["score_weights"],
        "reasons": reasons,
        "latest_close": round(close, 4),
        "rsi": round(rsi, 2),
        "atr": round(atr, 4),
        "plan": plan.as_dict(),
        "strategy": config["key"],
        "strategy_name": config["display_name"],
        "indicator_row": row,
    }


def sell_score(df: pd.DataFrame, position: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
    x = add_indicators(df, config)
    row = x.iloc[-1]
    prev = x.iloc[-2]
    sell_cfg = config["sell"]

    close = _safe(row["Close"])
    entry = float(position["entry_price"])
    initial_stop = float(position["initial_stop"])
    current_stop = float(position["current_stop"])
    risk = max(entry - initial_stop, entry * float(config["risk"]["min_risk_pct"]))
    r_multiple = (close - entry) / risk
    highest = max(float(position["highest_price"]), close)

    score = 0
    reasons = []
    if close <= initial_stop:
        score = 100
        reasons.append("Initial stop breached")
    elif close <= current_stop:
        score = max(score, 95)
        reasons.append("Dynamic stop breached")

    if close < _safe(row["FAST_MA"]):
        score += 15
        reasons.append("Close < fast MA")
    if close < _safe(row["SLOW_MA"]):
        score += 20
        reasons.append("Close < slow MA")
    if _safe(row["MACD"]) < _safe(row["MACD_SIGNAL"]):
        score += 10
        reasons.append("MACD bearish")
    if _safe(row["RSI"]) < float(sell_cfg["rsi_floor"]):
        score += 10
        reasons.append("RSI below strategy floor")

    vol_ma = max(_safe(row["VOL_MA"]), 1.0)
    if close < _safe(prev["Close"]) and _safe(row["Volume"]) >= float(sell_cfg["heavy_red_volume_multiple"]) * vol_ma:
        score += 10
        reasons.append("Heavy-volume red bar")
    support = _safe(row["SUPPORT_PREV"])
    if support > 0 and close < support:
        score += 15
        reasons.append("Support breakdown")

    atr = max(_safe(row["ATR"]), close * 0.005)
    if highest - close >= float(sell_cfg["pullback_atr"]) * atr:
        score += 10
        reasons.append("ATR pullback from highest close")
    if r_multiple >= float(sell_cfg["profit_r_for_weakening"]) and _safe(row["MACD_HIST"]) < _safe(prev["MACD_HIST"]):
        score += 5
        reasons.append("Profitable position + weakening momentum")
    if r_multiple >= float(sell_cfg["extended_r"]) and _safe(row["RSI"]) > float(sell_cfg["extended_rsi"]):
        score += 5
        reasons.append("Large R gain + extended RSI")

    score = min(int(score), 100)
    label = "EXIT ALL" if score >= 90 else "EXIT / REDUCE" if score >= 70 else "TIGHTEN STOP" if score >= 50 else "CAUTION" if score >= 30 else "HOLD"
    return {
        "score": score,
        "label": label,
        "reasons": reasons,
        "latest_close": round(close, 4),
        "r_multiple": round(r_multiple, 2),
        "highest_price": round(highest, 4),
        "atr": round(atr, 4),
        "row": row,
    }


def updated_dynamic_stop(
    position: Dict[str, Any],
    sell_result: Dict[str, Any],
    config: Dict[str, Any],
) -> Tuple[float, Dict[str, bool]]:
    entry = float(position["entry_price"])
    initial_stop = float(position["initial_stop"])
    current_stop = float(position["current_stop"])
    highest = float(sell_result["highest_price"])
    atr = float(sell_result["atr"])
    risk_cfg = config["risk"]

    t1, t2, t3 = float(position["t1"]), float(position["t2"]), float(position["t3"])
    hits = {
        "t1_hit": bool(position["t1_hit"]) or highest >= t1,
        "t2_hit": bool(position["t2_hit"]) or highest >= t2,
        "t3_hit": bool(position["t3_hit"]) or highest >= t3,
    }

    new_stop = max(current_stop, initial_stop)
    if hits["t1_hit"]:
        new_stop = max(new_stop, entry)
    if hits["t2_hit"]:
        new_stop = max(new_stop, highest - float(risk_cfg["trail_atr_after_t2"]) * atr)
    if hits["t3_hit"]:
        new_stop = max(new_stop, highest - float(risk_cfg["trail_atr_after_t3"]) * atr)
    return round(new_stop, 4), hits
