"""One-way cleanup for database tables owned by removed legacy products."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine


# Child tables precede their parents. Names are fixed here so no external input
# can influence destructive SQL.
LEGACY_TABLES = (
    "leader_forward_signals",
    "premarket_prelude_snapshots",
    "premarket_fused_score_snapshots",
    "leader_first_board_backtest_runs",
    "leader_minute_backtest_runs",
    "leader_sweep_backtest_runs",
    "limit_up_radar_observations",
    "limit_up_radar_frames",
    "limit_up_live_trace_snapshots",
    "limit_up_concept_strength_snapshots",
    "limit_up_signal_snapshots",
    "limit_up_history_replays",
    "limit_up_minute_backfill_attempts",
    "limit_up_preboard_point_actions",
    "limit_up_preboard_point_day_scopes",
    "limit_up_preboard_point_feature_rows",
    "limit_up_preboard_point_model_versions",
    "limit_up_transaction_feature_scopes",
    "limit_up_transaction_features",
    "limit_up_transaction_pair_manifests",
    "risk_events",
    "simulation_positions",
    "simulation_trades",
    "simulation_orders",
    "simulation_accounts",
    "portfolio_group_items",
    "portfolio_groups",
    "strategy_replay_attempts",
    "strategy_replay_runs",
    "backtest_factor_outcomes",
    "backtest_factor_snapshots",
    "backtest_signal_events",
    "backtest_daily_positions",
    "backtest_daily_equity",
    "backtest_metrics",
    "backtest_trades",
    "backtest_orders",
    "backtest_runs",
    "quant_tail_preview_cache",
    "quant_recommendations",
    "quant_stock_signals",
    "quant_signal_runs",
    "quant_strategy_templates",
    "market_timing_panel",
    # 2026-12-29 一接二(j12)与断板反包(fbb)产品下线
    "j12_pool_entries",
    "j12_signals",
    "j12_backtest_runs",
    "j12_backtest_rebuild_runs",
    "fbb_pool_entries",
    "fbb_signals",
    "fbb_live_scan_runs",
    "fbb_backtest_runs",
    "fbb_backtest_rebuild_runs",
    "fbb_quiz_questions",
)


def drop_legacy_product_tables(engine: Engine) -> None:
    """Drop the fixed legacy-product table set if any table still exists."""

    with engine.begin() as connection:
        for table_name in LEGACY_TABLES:
            connection.execute(text(f'DROP TABLE IF EXISTS "{table_name}" CASCADE'))


__all__ = ["LEGACY_TABLES", "drop_legacy_product_tables"]
