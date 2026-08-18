from __future__ import annotations

from datetime import date
import pandas as pd
import streamlit as st

from engine import fetch_history, buy_score, sell_score, updated_dynamic_stop
from strategy import (
    load_all_strategies,
    get_strategy,
    get_strategy_from_position,
    strategy_snapshot,
)
from db import (
    init_db,
    add_position,
    get_open_positions,
    update_position_state,
    close_position,
)

st.set_page_config(page_title="Trade Score System", page_icon="📈", layout="wide")
init_db()
strategies = load_all_strategies()
strategy_keys = list(strategies.keys())

st.title("📈 Trade Score System")
st.caption("Strategy-aware Buy Score + entry memory + automatic exit plan + dynamic Sell Score")

with st.sidebar:
    st.header("Strategy profiles")
    for key in strategy_keys:
        cfg = strategies[key]
        st.markdown(
            f"**{cfg['display_name']}**  \n"
            f"{cfg['holding_period']} · {cfg['data']['interval']} bars"
        )
    st.divider()
    st.markdown(
        """
**Sell Score**
- 0–29: HOLD
- 30–49: CAUTION
- 50–69: TIGHTEN STOP
- 70–89: EXIT / REDUCE
- 90–100: EXIT ALL
        """
    )
    st.warning("Decision-support only. It does not place broker orders.")

tab1, tab2, tab3 = st.tabs(["🔎 Analyze / Record Buy", "💼 Open Positions", "⚙️ Strategy Config"])

with tab1:
    col1, col2 = st.columns([1, 2])
    with col1:
        ticker = st.text_input("Ticker", value="MSFT").strip().upper()
        strategy_key = st.selectbox(
            "Strategy",
            strategy_keys,
            index=strategy_keys.index("middle") if "middle" in strategy_keys else 0,
            format_func=lambda k: f"{strategies[k]['display_name']} · {strategies[k]['holding_period']}",
        )
        cfg = get_strategy(strategy_key)
        st.caption(
            f"Data: {cfg['data']['period']} / {cfg['data']['interval']} · "
            f"MA {cfg['indicators']['fast_ma']}/{cfg['indicators']['slow_ma']}/{cfg['indicators']['regime_ma']}"
        )
        as_of = st.date_input("Analyze as of", value=date.today())
        custom_entry = st.number_input(
            "Your actual buy price (0 = use latest close)",
            min_value=0.0,
            value=0.0,
            step=0.01,
        )
        run = st.button("Analyze", type="primary", use_container_width=True)

    if run and ticker:
        try:
            hist = fetch_history(ticker, config=cfg)
            hist = hist[hist.index.date <= as_of]
            if hist.empty:
                st.error("No data before selected date.")
            else:
                entry = custom_entry if custom_entry > 0 else None
                result = buy_score(hist, cfg, entry_price=entry)
                st.session_state["analysis_result"] = result
                st.session_state["analysis_ticker"] = ticker
                st.session_state["analysis_date"] = as_of.isoformat()
                st.session_state["analysis_strategy"] = strategy_key
        except Exception as e:
            st.error(str(e))

    result = st.session_state.get("analysis_result")
    analysis_ticker = st.session_state.get("analysis_ticker")
    analysis_strategy = st.session_state.get("analysis_strategy")

    if result and analysis_ticker == ticker and analysis_strategy == strategy_key:
        plan = result["plan"]
        target_r = plan["target_r"]

        st.subheader(f"{result['strategy_name']} analysis")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Buy Score", f'{result["score"]}/100', result["grade"])
        m2.metric("Reference close", f'${result["latest_close"]:.2f}')
        m3.metric("RSI", f'{result["rsi"]:.1f}')
        m4.metric("ATR", f'${result["atr"]:.2f}')

        st.subheader("Score breakdown")
        bd = pd.DataFrame(
            [
                {
                    "Category": k,
                    "Score": result["breakdown"][k],
                    "Max": result["max_scores"][k],
                }
                for k in result["breakdown"]
            ]
        )
        st.dataframe(bd, use_container_width=True, hide_index=True)

        st.subheader("Automatic exit plan")
        p1, p2, p3, p4, p5 = st.columns(5)
        p1.metric("Entry", f'${plan["entry"]:.2f}')
        p2.metric("Initial Stop", f'${plan["initial_stop"]:.2f}')
        p3.metric(f"T1 = +{target_r[0]:g}R", f'${plan["t1"]:.2f}')
        p4.metric(f"T2 = +{target_r[1]:g}R", f'${plan["t2"]:.2f}')
        p5.metric(f"T3 = +{target_r[2]:g}R", f'${plan["t3"]:.2f}')

        st.caption(
            f'Support: ${plan["support"]:.2f} · Risk/share: ${plan["risk_per_share"]:.2f} · '
            f'Initial stop ≈ {plan["risk_per_share"] / plan["entry"] * 100:.1f}% below entry'
        )

        with st.expander("Why this score?"):
            st.write(" · ".join(result["reasons"]) if result["reasons"] else "No positive conditions triggered.")

        st.divider()
        st.subheader("Record this buy")
        c1, c2, c3 = st.columns(3)
        with c1:
            actual_price = st.number_input(
                "Recorded entry price",
                min_value=0.01,
                value=float(plan["entry"]),
                step=0.01,
                key=f"recorded_entry_{strategy_key}_{ticker}",
            )
        with c2:
            shares = st.number_input("Shares", min_value=0.0001, value=10.0, step=1.0)
        with c3:
            notes = st.text_input("Notes", value="")

        if st.button("💾 Save position", type="primary"):
            try:
                save_cfg = get_strategy(strategy_key)
                save_hist = fetch_history(ticker, config=save_cfg)
                selected_date = date.fromisoformat(st.session_state.get("analysis_date", date.today().isoformat()))
                save_hist = save_hist[save_hist.index.date <= selected_date]
                exact_result = buy_score(save_hist, save_cfg, entry_price=float(actual_price))
                pid = add_position(
                    ticker=ticker,
                    shares=float(shares),
                    entry_price=float(actual_price),
                    entry_date=selected_date.isoformat(),
                    buy_score=exact_result["score"],
                    buy_grade=exact_result["grade"],
                    plan=exact_result["plan"],
                    strategy=strategy_key,
                    strategy_snapshot=strategy_snapshot(save_cfg),
                    notes=notes,
                )
                st.success(
                    f"Saved position #{pid} as {save_cfg['display_name']}. "
                    "The strategy snapshot is locked to this trade."
                )
            except Exception as e:
                st.error(str(e))

with tab2:
    st.subheader("Open positions")
    positions = get_open_positions()

    if not positions:
        st.info("No open positions yet.")
    else:
        rows = []
        detailed = []

        for pos in positions:
            try:
                pos_cfg = get_strategy_from_position(pos)
                hist = fetch_history(pos["ticker"], config=pos_cfg)
                sr = sell_score(hist, pos, pos_cfg)
                new_stop, hits = updated_dynamic_stop(pos, sr, pos_cfg)

                update_position_state(
                    pos["id"],
                    highest_price=sr["highest_price"],
                    current_stop=new_stop,
                    t1_hit=hits["t1_hit"],
                    t2_hit=hits["t2_hit"],
                    t3_hit=hits["t3_hit"],
                )

                current = sr["latest_close"]
                pnl = (current - pos["entry_price"]) * pos["shares"]
                pnl_pct = (current / pos["entry_price"] - 1) * 100
                rows.append(
                    {
                        "ID": pos["id"],
                        "Ticker": pos["ticker"],
                        "Strategy": pos_cfg["display_name"],
                        "Entry": round(pos["entry_price"], 2),
                        "Price": round(current, 2),
                        "P/L %": round(pnl_pct, 2),
                        "P/L $": round(pnl, 2),
                        "Buy Score": f'{pos["buy_score"]} {pos["buy_grade"]}',
                        "Sell Score": sr["score"],
                        "Action": sr["label"],
                        "Dynamic Stop": round(new_stop, 2),
                        "R": sr["r_multiple"],
                        "T1": round(pos["t1"], 2),
                        "T2": round(pos["t2"], 2),
                        "T3": round(pos["t3"], 2),
                    }
                )
                detailed.append((pos, pos_cfg, sr, new_stop, hits))
            except Exception as e:
                rows.append(
                    {
                        "ID": pos["id"],
                        "Ticker": pos["ticker"],
                        "Strategy": pos.get("strategy", "middle"),
                        "Entry": pos["entry_price"],
                        "Price": None,
                        "P/L %": None,
                        "P/L $": None,
                        "Buy Score": f'{pos["buy_score"]} {pos["buy_grade"]}',
                        "Sell Score": None,
                        "Action": f"ERROR: {e}",
                        "Dynamic Stop": pos["current_stop"],
                        "R": None,
                        "T1": pos["t1"],
                        "T2": pos["t2"],
                        "T3": pos["t3"],
                    }
                )

        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        for pos, pos_cfg, sr, new_stop, hits in detailed:
            target_r = pos_cfg["risk"]["target_r"]
            with st.expander(
                f'{pos["ticker"]} · {pos_cfg["display_name"]} · Sell Score {sr["score"]} · {sr["label"]}'
            ):
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Entry", f'${pos["entry_price"]:.2f}')
                c2.metric("Current", f'${sr["latest_close"]:.2f}')
                c3.metric("Dynamic Stop", f'${new_stop:.2f}')
                c4.metric("R multiple", f'{sr["r_multiple"]:.2f}R')

                st.write("Reasons:", " · ".join(sr["reasons"]) if sr["reasons"] else "No major exit warning.")
                st.write(
                    f'Target states — T1 +{target_r[0]:g}R: {"✅" if hits["t1_hit"] else "—"}  '
                    f'T2 +{target_r[1]:g}R: {"✅" if hits["t2_hit"] else "—"}  '
                    f'T3 +{target_r[2]:g}R: {"✅" if hits["t3_hit"] else "—"}'
                )
                st.caption(
                    f"After T2: trail {pos_cfg['risk']['trail_atr_after_t2']} ATR · "
                    f"After T3: trail {pos_cfg['risk']['trail_atr_after_t3']} ATR. "
                    "This position uses its saved strategy snapshot."
                )

        st.divider()
        st.subheader("Close a position")
        ids = [p["id"] for p in positions]
        selected_id = st.selectbox(
            "Position",
            ids,
            format_func=lambda pid: next(
                f'#{p["id"]} {p["ticker"]} [{p.get("strategy", "middle")}] @ ${p["entry_price"]:.2f}'
                for p in positions if p["id"] == pid
            ),
        )
        exit_price = st.number_input("Actual exit price", min_value=0.01, value=1.0, step=0.01)
        close_note = st.text_input("Close note", value="")
        if st.button("Close position"):
            close_position(int(selected_id), float(exit_price), close_note)
            st.success("Position closed. Refresh the page to update the table.")

with tab3:
    st.subheader("Long / Middle / Short strategy configuration")
    summary_rows = []
    for key in strategy_keys:
        c = strategies[key]
        summary_rows.append(
            {
                "Strategy": c["display_name"],
                "Holding": c["holding_period"],
                "Bars": c["data"]["interval"],
                "MA": f"{c['indicators']['fast_ma']}/{c['indicators']['slow_ma']}/{c['indicators']['regime_ma']}",
                "T1/T2/T3": "/".join(f"{v:g}R" for v in c["risk"]["target_r"]),
                "Initial ATR": c["risk"]["initial_atr"],
                "Trail after T2": f"{c['risk']['trail_atr_after_t2']} ATR",
                "Trail after T3": f"{c['risk']['trail_atr_after_t3']} ATR",
            }
        )
    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

    selected_config_key = st.selectbox(
        "Inspect config",
        strategy_keys,
        index=strategy_keys.index("middle") if "middle" in strategy_keys else 0,
        key="inspect_strategy",
        format_func=lambda k: strategies[k]["display_name"],
    )
    inspect = strategies[selected_config_key]

    st.markdown(f"### {inspect['display_name']}")
    st.write(inspect["description"])

    weights_df = pd.DataFrame(
        [{"Score category": k, "Max points": v} for k, v in inspect["score_weights"].items()]
    )
    st.dataframe(weights_df, use_container_width=True, hide_index=True)

    with st.expander("Full JSON config"):
        st.json(inspect)

    st.info(
        "Edit strategy_config.json to tune the three profiles. New trades use the edited config; "
        "existing trades keep the strategy snapshot saved when they were opened."
    )
