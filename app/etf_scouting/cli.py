from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
from typing import Any

from app.etf_scouting.config import DEFAULT_CONFIG_PATH, DEFAULT_UNIVERSE_PATH, load_scouting_config
from app.etf_scouting.pipeline import run_etf_scouting


def _pct(val: float | None) -> str:
    return f"{val * 100:6.2f}%" if val is not None else "   n.d."


def _num(val: float | None, width: int = 6, digits: int = 2) -> str:
    return f"{val:{width}.{digits}f}" if val is not None else " " * (width - 4) + "n.d."


def export_ranking_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    fieldnames = [
        "rank",
        "ticker",
        "isin",
        "name",
        "area",
        "asset_class",
        "exposure_tier",
        "white_list_pct",
        "sector_label",
        "strategy",
        "income_policy",
        "domicile",
        "tax_efficiency",
        "ter_pct",
        "aum_eur_m",
        "aum_scope",
        "aum_source",
        "aum_as_of",
        "ter_source",
        "ter_as_of",
        "gate1_status",
        "history_years",
        "period_start",
        "period_end",
        "evaluation_window_years",
        "window_comparable",
        "in_basket",
        "effective_score_pct",
        "score_source",
        "cagr_reg_pct",
        "net_cagr_it_pct",
        "tax_drag_annual_bps",
        "r_squared",
        "primary_score_pct",
        "final_score_pct",
        "net_final_score_pct",
        "calmar",
        "sharpe",
        "sortino",
        "volatility_pct",
        "max_drawdown_pct",
        "ulcer_index_pct",
        "return_1y_pct",
        "return_3y_pct",
        "return_5y_pct",
        "rank_instability",
        "tracking_difference_pct",
        "price_source",
        "confidence",
        "quality_flags",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in report["ranking"]:
        g1 = row["gate1"]
        g2 = row["gate2"]
        md = row["market_data"]
        provenance = row.get("metadata_audit", {}).get("financial_fields", {})
        aum_source = provenance.get("aum_eur_m", {})
        ter_source = provenance.get("ter_pct", {})
        h = g2.get("returns_by_horizon") or {}
        writer.writerow(
            {
                "rank": row["rank"],
                "ticker": row.get("ticker", "n.d."),
                "isin": row["isin"],
                "name": row["name"],
                "area": row["area"],
                "asset_class": row.get("asset_class", ""),
                "exposure_tier": row.get("exposure_tier", ""),
                "white_list_pct": row.get("white_list_pct", 0.0),
                "sector_label": row.get("sector_label", ""),
                "strategy": row["strategy"],
                "income_policy": row["income_policy"],
                "domicile": row["domicile"],
                "tax_efficiency": (row.get("tax_efficiency") or {}).get("label", "n.d."),
                "ter_pct": row["ter_pct"],
                "aum_eur_m": row["aum_eur_m"],
                "aum_scope": row.get("aum_scope"),
                "aum_source": aum_source.get("source"),
                "aum_as_of": aum_source.get("as_of"),
                "ter_source": ter_source.get("source"),
                "ter_as_of": ter_source.get("as_of"),
                "gate1_status": g1["status"],
                "history_years": g1["history_years"],
                "period_start": g2.get("start_date") or "",
                "period_end": g2.get("end_date") or "",
                "evaluation_window_years": g2.get("evaluation_window_years") if g2.get("evaluation_window_years") is not None else "",
                "window_comparable": g2["window_comparable"] if "window_comparable" in g2 and g2["window_comparable"] is not None else "",
                "in_basket": row["in_basket"],
                "effective_score_pct": round(row["effective_score"] * 100, 2) if row.get("effective_score") is not None else "",
                "score_source": row.get("score_source", ""),
                "cagr_reg_pct": round(g2["cagr_reg"] * 100, 2) if g2["cagr_reg"] is not None else "",
                "net_cagr_it_pct": round(g2["net_cagr_it"] * 100, 2) if g2.get("net_cagr_it") is not None else "",
                "tax_drag_annual_bps": g2.get("tax_drag_annual_bps") if g2.get("tax_drag_annual_bps") is not None else "",
                "r_squared": g2["r_squared"],
                "primary_score_pct": round(g2["primary_score"] * 100, 2) if g2["primary_score"] is not None else "",
                "final_score_pct": round(g2["final_score"] * 100, 2) if g2["final_score"] is not None else "",
                "net_final_score_pct": round(g2["net_final_score"] * 100, 2) if g2.get("net_final_score") is not None else "",
                "calmar": g2["calmar"],
                "sharpe": g2["sharpe"],
                "sortino": g2["sortino"],
                "volatility_pct": round(g2["volatility"] * 100, 2) if g2["volatility"] is not None else "",
                "max_drawdown_pct": round(g2["max_drawdown"] * 100, 2) if g2["max_drawdown"] is not None else "",
                "ulcer_index_pct": round(g2["ulcer_index"] * 100, 2) if g2["ulcer_index"] is not None else "",
                "return_1y_pct": round(h["1Y"] * 100, 2) if h.get("1Y") is not None else "",
                "return_3y_pct": round(h["3Y"] * 100, 2) if h.get("3Y") is not None else "",
                "return_5y_pct": round(h["5Y"] * 100, 2) if h.get("5Y") is not None else "",
                "rank_instability": g2["rank_instability"],
                "tracking_difference_pct": g2["tracking_difference_pct"],
                "price_source": md["source"],
                "confidence": md["confidence"],
                "quality_flags": ";".join(row["quality_flags"]),
            }
        )
    return buf.getvalue()


_ASCENDING_SORT_FIELDS = {"rank", "isin", "ticker", "name", "area", "domicile", "ter_pct"}


def _sort_key(row: dict[str, Any], field: str, *, ascending: bool = False) -> tuple[int, Any]:
    g1 = row.get("gate1") or {}
    g2 = row.get("gate2") or {}
    if field in g2:
        val = g2.get(field)
    elif field in g1:
        val = g1.get(field)
    else:
        val = row.get(field)
    if val is None:
        return (1 if ascending else 0, "" if ascending else -1e9)
    bucket = 0 if ascending else 1
    if isinstance(val, (int, float)):
        return (bucket, float(val))
    return (bucket, str(val).casefold())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Motore di scouting quantitativo ETF UCITS (sola analisi)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--universe", type=Path, default=DEFAULT_UNIVERSE_PATH)
    parser.add_argument("--as-of", dest="as_of", default=None, help="Data limite YYYY-MM-DD")
    parser.add_argument("--income-policy", choices=["acc", "dist", "both"], default=None)
    parser.add_argument("--domicile", default=None, help="Domicilio preferito (es. Ireland)")
    parser.add_argument("--domicile-mode", choices=["preference", "required"], default=None)
    parser.add_argument("--no-hedge-filter", action="store_true", help="Disabilita vincolo EUR hedged extra-Eurozona")
    parser.add_argument("--max-ter", type=float, default=None)
    parser.add_argument("--min-aum", type=float, default=None)
    parser.add_argument("--max-corr", type=float, default=None)
    parser.add_argument("--max-hold-overlap", type=float, default=None)
    parser.add_argument("--max-sec-overlap", type=float, default=None)
    parser.add_argument("--refresh", action="store_true", help="Forza aggiornamento live dai provider")
    parser.add_argument("--sort-by", default="final_score")
    parser.add_argument("--export-json", type=Path, default=None)
    parser.add_argument("--export-csv", type=Path, default=None)
    args = parser.parse_args(argv)

    cfg, _ = load_scouting_config(args.config)
    if args.as_of:
        cfg.reproducibility.as_of_date = args.as_of
    if args.income_policy:
        cfg.gate1.income_policy = args.income_policy
    if args.domicile:
        cfg.gate1.preferred_domicile = args.domicile
    if args.domicile_mode:
        cfg.gate1.domicile_mode = args.domicile_mode
    if args.no_hedge_filter:
        cfg.gate1.require_eur_hedged_for_non_eurozone = False
    if args.max_ter is not None:
        cfg.gate1.max_ter_pct = args.max_ter
    if args.min_aum is not None:
        cfg.gate1.min_aum_eur_m = args.min_aum
    if args.max_corr is not None:
        cfg.basket.max_pairwise_correlation = args.max_corr
    if args.max_hold_overlap is not None:
        cfg.basket.max_holdings_overlap = args.max_hold_overlap
    if args.max_sec_overlap is not None:
        cfg.basket.max_sector_overlap = args.max_sec_overlap

    report = run_etf_scouting(
        config=cfg,
        config_path=args.config,
        universe_path=args.universe,
        force_refresh=args.refresh,
    )

    s = report["summary"]
    print("=== ETF UCITS SCOUTING ENGINE (SOLA ANALISI) ===")
    print(
        f"Universo: {s['universe_total']} | Idonei: {s['eligible_count']} | "
        f"Storia insufficiente: {s['insufficient_history_count']} | Esclusi: {s['excluded_count']}"
    )
    print(f"Config SHA-256: {report['reproducibility']['config_sha256'][:12]} | Seed: {cfg.reproducibility.seed}")
    print()

    rows = list(report["ranking"])
    if args.sort_by != "final_score":
        asc = args.sort_by in _ASCENDING_SORT_FIELDS
        rows.sort(key=lambda r: _sort_key(r, args.sort_by, ascending=asc), reverse=not asc)

    header = (
        f"{'#':>2} | {'ISIN':12} | {'Stato':12} | {'Area':6} | {'Pol':4} | {'TER':5} | "
        f"{'CAGR_r':>7} | {'R2':>5} | {'Score':>7} | {'Final':>7} | {'Calmar':>6} | {'Sharpe':>6} | {'MaxDD':>7} | {'5Y':>7} | Pan"
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        g1 = r["gate1"]
        g2 = r["gate2"]
        r5 = (g2.get("returns_by_horizon") or {}).get("5Y")
        st = g1["status"][:12]
        ter = f"{r['ter_pct']:4.2f}%" if r["ter_pct"] is not None else " n.d."
        print(
            f"{r['rank']:>2} | {r['isin']:12} | {st:12} | {r['area'][:6]:6} | {r['income_policy']:4} | {ter:5} | "
            f"{_pct(g2['cagr_reg'])} | {_num(g2['r_squared'], 5, 3)} | {_pct(g2['primary_score'])} | "
            f"{_pct(g2['final_score'])} | {_num(g2['calmar'], 6, 2)} | {_num(g2['sharpe'], 6, 2)} | "
            f"{_pct(g2['max_drawdown'])} | {_pct(r5)} | {'*' if r['in_basket'] else ' '}"
        )

    b = report["basket"]
    print("\n=== PANIERE PROPOSTO (PESI UGUALI, RIBILANCIAMENTO ANNUALE) ===")
    print("ETF:", ", ".join(b["selected_isins"]) if b["selected_isins"] else "nessuno")
    print(
        f"Vincoli soddisfatti: {b['constraints_satisfied']} | Max corr: {b['max_observed_correlation']} | "
        f"Max overlap holdings: {b['max_observed_holdings_overlap']} | Max overlap settori: {b['max_observed_sector_overlap']}"
    )
    for w in b["constraint_warnings"]:
        print("  [AVVISO]", w)
    mg = b.get("metrics_gross") or {}
    if mg:
        print(
            f"Backtest lordo ({b['start_date']} -> {b['end_date']}): "
            f"{mg['initial_capital_eur']:.2f} € -> {mg['final_value_eur']:.2f} € | "
            f"CAGR {_pct(mg['cagr_total']).strip()} | R2 {_num(mg['r_squared'], 4, 3).strip()} | "
            f"MaxDD {_pct(mg['max_drawdown']).strip()}"
        )

    tx = report.get("tax_italy")
    if tx:
        print("\n=== FISCALITA ITALIANA (26% NO-OFFSET ETF + BOLLO 0,2%) ===")
        print(
            f"Finale lordo: {tx['final_gross_eur']:.2f} € | Finale netto liquidabile: {tx['final_net_liquidable_eur']:.2f} € | "
            f"CAGR netto: {_pct(tx['net_cagr']).strip()}"
        )
        print(
            f"Imposte: distribuzioni {tx['total_distribution_tax_eur']:.2f} € | "
            f"ribilanciamenti {tx['total_rebalance_cg_tax_eur']:.2f} € | "
            f"bollo {tx['total_stamp_duty_eur']:.2f} € | "
            f"latente finale {tx['final_latent_tax_eur']:.2f} € | "
            f"minus non compensabili {tx['uncompensated_etf_losses_eur']:.2f} €"
        )

    print("\n" + report["disclaimer"])

    if args.export_json:
        args.export_json.parent.mkdir(parents=True, exist_ok=True)
        args.export_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Esportato JSON: {args.export_json}")
    if args.export_csv:
        args.export_csv.parent.mkdir(parents=True, exist_ok=True)
        args.export_csv.write_text(export_ranking_csv(report), encoding="utf-8")
        print(f"Esportato CSV: {args.export_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
