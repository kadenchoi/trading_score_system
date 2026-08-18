from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

CONFIG_PATH = Path(__file__).with_name("strategy_config.json")
DEFAULT_STRATEGY = "middle"


def load_all_strategies() -> Dict[str, Dict[str, Any]]:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if DEFAULT_STRATEGY not in data:
        raise ValueError(f"strategy_config.json must include '{DEFAULT_STRATEGY}'.")
    return data


def get_strategy(name: str | None = None) -> Dict[str, Any]:
    strategies = load_all_strategies()
    key = (name or DEFAULT_STRATEGY).lower()
    if key not in strategies:
        raise ValueError(f"Unknown strategy: {key}. Available: {', '.join(strategies)}")
    cfg = deepcopy(strategies[key])
    cfg["key"] = key
    return cfg


def get_strategy_from_position(position: Dict[str, Any]) -> Dict[str, Any]:
    snapshot = position.get("strategy_snapshot")
    if snapshot:
        try:
            cfg = json.loads(snapshot)
            if isinstance(cfg, dict) and "indicators" in cfg and "risk" in cfg:
                cfg.setdefault("key", position.get("strategy") or DEFAULT_STRATEGY)
                return cfg
        except (TypeError, json.JSONDecodeError):
            pass
    return get_strategy(position.get("strategy") or DEFAULT_STRATEGY)


def strategy_snapshot(cfg: Dict[str, Any]) -> str:
    return json.dumps(cfg, separators=(",", ":"), sort_keys=True)
