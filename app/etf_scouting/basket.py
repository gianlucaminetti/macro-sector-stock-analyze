from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.etf_scouting.config import BasketConfig, Gate2Config
from app.etf_scouting.gate1 import Gate1Evaluation, classify_exposure_tier
from app.etf_scouting.gate2 import (
    Gate2Metrics,
    calendar_year_returns,
    log_linear_regression,
    max_drawdown_and_ulcer,
    primary_linearity_score,
    risk_adjusted_metrics,
)
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata, PricePoint


def _daily_returns_by_date(series: ETFMarketSeries) -> dict[date, float]:
    out: dict[date, float] = {}
    pts = series.points
    for prev, curr in zip(pts, pts[1:]):
        if prev.adj_close_eur > 0 and curr.adj_close_eur > 0:
            out[curr.obs_date] = (curr.adj_close_eur / prev.adj_close_eur) - 1.0
    return out


def pearson_correlation(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 20 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-18 or syy <= 1e-18:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))


def compute_correlation_matrix(
    isins: list[str],
    series_map: dict[str, ETFMarketSeries],
) -> dict[str, dict[str, float | None]]:
    rets = {isin: _daily_returns_by_date(series_map[isin]) for isin in isins if isin in series_map}
    matrix: dict[str, dict[str, float | None]] = {i: {} for i in isins}
    for i, a in enumerate(isins):
        matrix[a][a] = 1.0
        ra = rets.get(a, {})
        for b in isins[i + 1 :]:
            rb = rets.get(b, {})
            common_dates = sorted(set(ra) & set(rb))
            if len(common_dates) >= 20:
                corr = pearson_correlation([ra[d] for d in common_dates], [rb[d] for d in common_dates])
            else:
                corr = None
            matrix[a][b] = round(corr, 4) if corr is not None else None
            matrix[b][a] = matrix[a][b]
    return matrix


def compute_downside_correlation_matrix(
    isins: list[str],
    series_map: dict[str, ETFMarketSeries],
) -> dict[str, dict[str, float | None]]:
    """Correlazione sui giorni di ribasso ((r_a + r_b) / 2 < 0) per misurare la tenuta nei drawdown."""
    rets = {isin: _daily_returns_by_date(series_map[isin]) for isin in isins if isin in series_map}
    matrix: dict[str, dict[str, float | None]] = {i: {} for i in isins}
    for i, a in enumerate(isins):
        matrix[a][a] = 1.0
        ra = rets.get(a, {})
        for b in isins[i + 1 :]:
            rb = rets.get(b, {})
            common_dates = sorted(set(ra) & set(rb))
            down_a: list[float] = []
            down_b: list[float] = []
            for d in common_dates:
                va = ra[d]
                vb = rb[d]
                if (va + vb) * 0.5 < 0.0:
                    down_a.append(va)
                    down_b.append(vb)
            corr = pearson_correlation(down_a, down_b) if len(down_a) >= 20 else None
            matrix[a][b] = round(corr, 4) if corr is not None else None
            matrix[b][a] = matrix[a][b]
    return matrix


def classify_basket_role(etf: ETFMetadata) -> str:
    """Classifica il ruolo dell'ETF nel paniere: core, diversifier o defensive."""
    ac = (etf.asset_class or "").strip().casefold()
    tier = classify_exposure_tier(etf)
    if ac in {"bond", "money_market", "commodity"} or tier == "low_vol":
        return "defensive"
    if ac == "equity" and tier == "core_broad":
        return "core"
    return "diversifier"


_ROLE_LABELS = {
    "core": "Core",
    "diversifier": "Diversificatore",
    "defensive": "Difensivo",
}


def weights_overlap(w_a: dict[str, float], w_b: dict[str, float]) -> float | None:
    if not w_a or not w_b:
        return None
    common = set(w_a) & set(w_b)
    return round(sum(min(w_a[k], w_b[k]) for k in common), 4)


def compute_overlap_matrices(
    etfs: list[ETFMetadata],
) -> tuple[dict[str, dict[str, float | None]], dict[str, dict[str, float | None]]]:
    isins = [e.isin for e in etfs]
    by_isin = {e.isin: e for e in etfs}
    holdings_mat: dict[str, dict[str, float | None]] = {i: {} for i in isins}
    sector_mat: dict[str, dict[str, float | None]] = {i: {} for i in isins}
    for idx, a in enumerate(isins):
        ea = by_isin[a]
        holdings_mat[a][a] = 1.0 if ea.top_holdings else None
        sector_mat[a][a] = 1.0 if ea.sector_weights else None
        for b in isins[idx + 1 :]:
            eb = by_isin[b]
            ho = weights_overlap(ea.top_holdings, eb.top_holdings)
            so = weights_overlap(ea.sector_weights, eb.sector_weights)
            holdings_mat[a][b] = holdings_mat[b][a] = ho
            sector_mat[a][b] = sector_mat[b][a] = so
    return holdings_mat, sector_mat


@dataclass
class BasketBacktestResult:
    selected_isins: list[str]
    weights: dict[str, float]
    constraints_satisfied: bool
    verification_level: str = "full"
    unverified_constraints: list[str] = field(default_factory=list)
    constraint_warnings: list[str] = field(default_factory=list)
    max_observed_correlation: float | None = None
    mean_observed_correlation: float | None = None
    max_observed_downside_correlation: float | None = None
    max_observed_holdings_overlap: float | None = None
    max_observed_sector_overlap: float | None = None
    portfolio_score: float | None = None
    basket_roles: dict[str, str] = field(default_factory=dict)
    validity: dict[str, Any] = field(default_factory=dict)
    start_date: str | None = None
    end_date: str | None = None
    rebalance_dates: list[str] = field(default_factory=list)
    equity_curve_gross: list[dict[str, Any]] = field(default_factory=list)
    metrics_gross: dict[str, Any] = field(default_factory=dict)
    correlation_matrix: dict[str, dict[str, float | None]] = field(default_factory=dict)
    downside_correlation_matrix: dict[str, dict[str, float | None]] = field(default_factory=dict)
    holdings_overlap_matrix: dict[str, dict[str, float | None]] = field(default_factory=dict)
    sector_overlap_matrix: dict[str, dict[str, float | None]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_isins": self.selected_isins,
            "weights": self.weights,
            "constraints_satisfied": self.constraints_satisfied,
            "verification_level": self.verification_level,
            "unverified_constraints": self.unverified_constraints,
            "constraint_warnings": self.constraint_warnings,
            "max_observed_correlation": self.max_observed_correlation,
            "mean_observed_correlation": self.mean_observed_correlation,
            "max_observed_downside_correlation": self.max_observed_downside_correlation,
            "max_observed_holdings_overlap": self.max_observed_holdings_overlap,
            "max_observed_sector_overlap": self.max_observed_sector_overlap,
            "portfolio_score": self.portfolio_score,
            "basket_roles": self.basket_roles,
            "validity": self.validity,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "rebalance_dates": self.rebalance_dates,
            "equity_curve_gross": self.equity_curve_gross,
            "metrics_gross": self.metrics_gross,
            "correlation_matrix": self.correlation_matrix,
            "downside_correlation_matrix": self.downside_correlation_matrix,
            "holdings_overlap_matrix": self.holdings_overlap_matrix,
            "sector_overlap_matrix": self.sector_overlap_matrix,
        }


def _subset_portfolio_score(
    subset: tuple[str, ...],
    gate2_map: dict[str, Gate2Metrics],
    gate2_config: Gate2Config,
    corr_mat: dict[str, dict[str, float | None]],
    down_corr_mat: dict[str, dict[str, float | None]],
    config: BasketConfig,
) -> tuple[float, float | None, float | None]:
    k = len(subset)
    if k == 0:
        return -999.0, None, None
    score_avg = sum(_effective_candidate_score(gate2_map[i], gate2_config) for i in subset) / k
    corrs: list[float] = []
    down_corrs: list[float] = []
    for a, b in itertools.combinations(subset, 2):
        c = corr_mat.get(a, {}).get(b)
        if c is not None:
            corrs.append(c)
        dc = down_corr_mat.get(a, {}).get(b)
        if dc is not None:
            down_corrs.append(dc)
    mean_c = (sum(corrs) / len(corrs)) if corrs else None
    mean_dc = (sum(down_corrs) / len(down_corrs)) if down_corrs else None
    pen = 0.0
    if mean_c is not None and config.correlation_penalty_weight > 0:
        pen += config.correlation_penalty_weight * max(0.0, mean_c)
    if mean_dc is not None and config.downside_correlation_penalty_weight > 0:
        pen += config.downside_correlation_penalty_weight * max(0.0, mean_dc)
    return score_avg - pen, (round(mean_c, 4) if mean_c is not None else None), (round(mean_dc, 4) if mean_dc is not None else None)


def _evaluate_subset_constraints(
    subset: tuple[str, ...],
    corr_mat: dict[str, dict[str, float | None]],
    hold_mat: dict[str, dict[str, float | None]],
    sec_mat: dict[str, dict[str, float | None]],
    config: BasketConfig,
    *,
    down_corr_mat: dict[str, dict[str, float | None]] | None = None,
    etf_by_isin: dict[str, ETFMetadata] | None = None,
    pool_roles: set[str] | None = None,
    pool_distinct_areas: int = 0,
) -> tuple[bool, float, float | None, float | None, float | None, float | None, list[str]]:
    max_c: float | None = None
    max_dc: float | None = None
    max_h: float | None = None
    max_s: float | None = None
    excess = 0.0
    violations: list[str] = []
    use_proxy = config.missing_overlap_policy == "proxy_fallback"

    for a, b in itertools.combinations(subset, 2):
        c = corr_mat.get(a, {}).get(b)
        if c is None:
            excess += 1.0
            violations.append(f"Correlazione {a}/{b} non verificabile")
        if c is not None:
            max_c = c if max_c is None else max(max_c, c)
            if c > config.max_pairwise_correlation:
                excess += c - config.max_pairwise_correlation
                violations.append(f"Correlazione {a}/{b} = {c:.2f} > {config.max_pairwise_correlation:.2f}")

        if down_corr_mat is not None:
            dc = down_corr_mat.get(a, {}).get(b)
            if dc is not None:
                max_dc = dc if max_dc is None else max(max_dc, dc)
                if config.max_downside_correlation is not None and dc > config.max_downside_correlation:
                    excess += dc - config.max_downside_correlation
                    violations.append(
                        f"Correlazione ribassi {a}/{b} = {dc:.2f} > {config.max_downside_correlation:.2f}"
                    )

        # In proxy_fallback verifica che i due ETF non replichino lo stesso benchmark dichiarato
        if use_proxy and etf_by_isin:
            ea, eb = etf_by_isin.get(a), etf_by_isin.get(b)
            if (
                ea and eb and ea.benchmark_name and eb.benchmark_name
                and ea.benchmark_name.strip().casefold() == eb.benchmark_name.strip().casefold()
            ):
                excess += 0.5
                violations.append(f"Stesso benchmark dichiarato tra {a} e {b}: {ea.benchmark_name}")

        h = hold_mat.get(a, {}).get(b)
        if h is None:
            if not use_proxy:
                excess += 1.0
                violations.append(f"Sovrapposizione titoli {a}/{b} non verificabile")
        else:
            max_h = h if max_h is None else max(max_h, h)
            if h > config.max_holdings_overlap:
                excess += h - config.max_holdings_overlap
                label = (
                    "Limite superiore sovrapposizione titoli"
                    if config.holdings_overlap_mode == "upper_bound"
                    else "Sovrapposizione titoli osservata"
                )
                violations.append(f"{label} {a}/{b} = {h*100:.1f}% > {config.max_holdings_overlap*100:.1f}%")

        s = sec_mat.get(a, {}).get(b)
        if s is None:
            if not use_proxy:
                excess += 1.0
                violations.append(f"Sovrapposizione settori {a}/{b} non verificabile")
        else:
            max_s = s if max_s is None else max(max_s, s)
            if s > config.max_sector_overlap:
                excess += s - config.max_sector_overlap
                violations.append(f"Sovrapposizione settori {a}/{b} = {s*100:.1f}% > {config.max_sector_overlap*100:.1f}%")

    # Cap per area geografica (solo se il pool contiene almeno 2 aree distinte)
    if config.max_etfs_per_area is not None and etf_by_isin and pool_distinct_areas >= 2:
        area_counts: dict[str, int] = {}
        area_labels: dict[str, str] = {}
        for isin in subset:
            etf = etf_by_isin.get(isin)
            if not etf or not etf.area:
                continue
            key = etf.area.strip().casefold()
            area_counts[key] = area_counts.get(key, 0) + 1
            area_labels.setdefault(key, etf.area.strip())
        for key, cnt in area_counts.items():
            if cnt > config.max_etfs_per_area:
                excess += 0.4 * (cnt - config.max_etfs_per_area)
                violations.append(
                    f"Concentrazione area {area_labels[key]}: {cnt} ETF > max {config.max_etfs_per_area}"
                )

    # Struttura per ruoli Core + Diversificatori / Difensivi
    if config.construction_mode == "core_satellite" and etf_by_isin and pool_roles:
        sub_roles = {classify_basket_role(etf_by_isin[i]) for i in subset if i in etf_by_isin}
        if "core" in pool_roles and "core" not in sub_roles:
            excess += 0.45
            violations.append("Struttura Core + Diversificatori: richiesto almeno 1 ETF Core")
        if ({"diversifier", "defensive"} & pool_roles) and not ({"diversifier", "defensive"} & sub_roles):
            excess += 0.45
            violations.append("Struttura Core + Diversificatori: richiesto almeno 1 ETF Diversificatore o Difensivo")
        if "defensive" in pool_roles and len(subset) >= 3 and "defensive" not in sub_roles:
            excess += 0.35
            violations.append("Struttura Core + Diversificatori: richiesto almeno 1 ETF Difensivo disponibile nel pool")

    return (len(violations) == 0), excess, max_c, max_dc, max_h, max_s, violations


def run_equal_weight_backtest(
    selected_isins: list[str],
    series_map: dict[str, ETFMarketSeries],
    initial_capital_eur: float,
    gate2_config: Gate2Config,
    *,
    effective_risk_free_rate: float | None = None,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    if not selected_isins:
        return [], [], {}
    price_maps: dict[str, dict[date, float]] = {}
    for isin in selected_isins:
        s = series_map.get(isin)
        if not s or not s.points:
            return [], [], {}
        price_maps[isin] = {p.obs_date: p.adj_close_eur for p in s.points if p.adj_close_eur > 0}

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in price_maps.values())))
    if len(common_dates) < 2:
        return [], [], {}

    n = len(selected_isins)
    first_d = common_dates[0]
    shares = {isin: (initial_capital_eur / n) / price_maps[isin][first_d] for isin in selected_isins}
    rebalance_dates: list[str] = []
    curve: list[dict[str, Any]] = []
    synth_points: list[PricePoint] = []
    prev_year = first_d.year

    for d in common_dates:
        total_val = sum(shares[isin] * price_maps[isin][d] for isin in selected_isins)
        if d.year > prev_year:
            # Ribilanciamento annuale a pesi uguali alla prima seduta del nuovo anno
            target_each = total_val / n
            shares = {isin: target_each / price_maps[isin][d] for isin in selected_isins}
            rebalance_dates.append(d.isoformat())
            prev_year = d.year
        curve.append({"date": d.isoformat(), "value_eur": round(total_val, 2)})
        synth_points.append(PricePoint(obs_date=d, adj_close_eur=total_val, raw_close_eur=total_val))

    rf_rate = (
        gate2_config.risk_free_rate_annual
        if effective_risk_free_rate is None
        else effective_risk_free_rate
    )
    cagr_r, r2 = log_linear_regression(synth_points)
    p_score = primary_linearity_score(cagr_r, r2)
    max_dd, peak_d, trough_d, ulcer = max_drawdown_and_ulcer(synth_points)
    vol, sharpe, sortino = risk_adjusted_metrics(
        synth_points,
        risk_free_rate_annual=rf_rate,
        trading_days_per_year=gate2_config.trading_days_per_year,
    )
    calmar = (cagr_r / abs(max_dd)) if (cagr_r is not None and max_dd is not None and abs(max_dd) > 1e-9) else None
    total_return = (synth_points[-1].adj_close_eur / synth_points[0].adj_close_eur) - 1.0
    years = (synth_points[-1].obs_date - synth_points[0].obs_date).days / 365.25
    cagr_total = (1.0 + total_return) ** (1.0 / years) - 1.0 if years > 0 else None

    metrics = {
        "initial_capital_eur": round(initial_capital_eur, 2),
        "final_value_eur": round(synth_points[-1].adj_close_eur, 2),
        "total_return": round(total_return, 6),
        "cagr_total": round(cagr_total, 6) if cagr_total is not None else None,
        "cagr_reg": round(cagr_r, 6) if cagr_r is not None else None,
        "r_squared": round(r2, 6) if r2 is not None else None,
        "primary_score": round(p_score, 6) if p_score is not None else None,
        "calmar": round(calmar, 4) if calmar is not None else None,
        "sharpe": round(sharpe, 4) if sharpe is not None else None,
        "sortino": round(sortino, 4) if sortino is not None else None,
        "volatility": round(vol, 6) if vol is not None else None,
        "ulcer_index": round(ulcer, 6) if ulcer is not None else None,
        "max_drawdown": round(max_dd, 6) if max_dd is not None else None,
        "max_dd_peak_date": peak_d.isoformat() if peak_d else None,
        "max_dd_trough_date": trough_d.isoformat() if trough_d else None,
        "calendar_returns": calendar_year_returns(synth_points),
        "history_years": round(years, 2),
    }
    return curve, rebalance_dates, metrics


def effective_ranking_score(m: Gate2Metrics, gate2_config: Gate2Config) -> tuple[float | None, str]:
    """Criterio unico di scoring condiviso tra classifica, selezione paniere ed export (Voce 10)."""
    if gate2_config.rank_by_net_tax:
        if m.net_final_score is not None:
            return m.net_final_score, "net_it_computed"
        return None, "tax_unverified"
    if m.final_score is not None:
        return m.final_score, "gross"
    return None, "missing"


def _effective_candidate_score(m: Gate2Metrics, gate2_config: Gate2Config) -> float:
    val, _ = effective_ranking_score(m, gate2_config)
    return val if val is not None else -999.0


def _stratified_pool(candidates: list[ETFMetadata], max_pool: int = 18) -> list[ETFMetadata]:
    """Seleziona un pool diversificato di massimo `max_pool` candidati per evitare che la combinatoria
    sia saturata da duplicati dello stesso indice/area."""
    if len(candidates) <= max_pool:
        return candidates
    buckets: dict[tuple[str, str, str], list[ETFMetadata]] = {}
    for etf in candidates:
        key = (etf.asset_class.casefold(), etf.area.casefold(), classify_exposure_tier(etf))
        buckets.setdefault(key, []).append(etf)
    bucket_keys = list(buckets.keys())
    selected: list[ETFMetadata] = []
    seen_isins: set[str] = set()
    seen_benchmarks: dict[str, int] = {}
    round_idx = 0
    while len(selected) < max_pool:
        added_this_round = False
        for key in bucket_keys:
            items = buckets[key]
            while round_idx < len(items):
                etf = items[round_idx]
                bm = (etf.benchmark_name or "").strip().casefold()
                if etf.isin not in seen_isins and (not bm or seen_benchmarks.get(bm, 0) < 2):
                    selected.append(etf)
                    seen_isins.add(etf.isin)
                    if bm:
                        seen_benchmarks[bm] = seen_benchmarks.get(bm, 0) + 1
                    added_this_round = True
                    break
                round_idx_tmp = items.index(etf) + 1
                if round_idx_tmp >= len(items):
                    break
                items.pop(round_idx)
            if len(selected) >= max_pool:
                break
        round_idx += 1
        if not added_this_round:
            break
    if len(selected) < max_pool:
        for etf in candidates:
            if etf.isin not in seen_isins:
                selected.append(etf)
                seen_isins.add(etf.isin)
                if len(selected) >= max_pool:
                    break
    return selected


def build_diversified_basket(
    universe: list[ETFMetadata],
    series_map: dict[str, ETFMarketSeries],
    gate1_map: dict[str, Gate1Evaluation],
    gate2_map: dict[str, Gate2Metrics],
    basket_config: BasketConfig,
    gate2_config: Gate2Config,
    *,
    effective_risk_free_rate: float | None = None,
    previous_basket: dict[str, Any] | None = None,
    current_macro_regime: str | None = None,
    as_of_date_str: str | None = None,
) -> BasketBacktestResult:
    allowed_statuses = {"eligible", "insufficient_history"} if basket_config.include_insufficient_history else {"eligible"}
    candidates = [
        etf
        for etf in universe
        if gate1_map[etf.isin].status in allowed_statuses
        and effective_ranking_score(gate2_map[etf.isin], gate2_config)[0] is not None
        # Voce 09: con finestra comune esplicita, escludi dal paniere serie non comparabili
        and (gate2_config.evaluation_window_years is None or gate2_map[etf.isin].window_comparable)
        and etf.isin in series_map
        and len(series_map[etf.isin].points) >= 20
        # Evita di inserire nel paniere ETF dist privi di eventi dividendo (che bloccherebbero la simulazione fiscale)
        and not (
            etf.income_policy == "dist"
            and basket_config.missing_overlap_policy == "proxy_fallback"
            and (not series_map[etf.isin].dividends or any(p.raw_close_eur <= 0 for p in series_map[etf.isin].points))
        )
    ]
    candidates.sort(key=lambda e: _effective_candidate_score(gate2_map[e.isin], gate2_config), reverse=True)
    # Pre-selezione stratificata fino a 18 candidati per determinismo, rapidità e diversificazione reale
    pool = _stratified_pool(candidates, max_pool=18)
    # Se esiste un paniere precedente con ETF ancora nei candidati, assicurati che sia valutabile nel pool
    prev_isins_raw = [str(x).strip().upper() for x in ((previous_basket or {}).get("selected_isins") or []) if str(x).strip()]
    if prev_isins_raw:
        cand_by_isin = {e.isin: e for e in candidates}
        pool_set = {e.isin for e in pool}
        for p_isin in prev_isins_raw:
            if p_isin in cand_by_isin and p_isin not in pool_set:
                pool.append(cand_by_isin[p_isin])
                pool_set.add(p_isin)

    pool_isins = [e.isin for e in pool]
    etf_by_isin = {e.isin: e for e in pool}
    pool_roles = {classify_basket_role(e) for e in pool}
    pool_distinct_areas = len({e.area.strip().casefold() for e in pool if e.area and e.area.strip()})

    corr_mat = compute_correlation_matrix(pool_isins, series_map)
    down_corr_mat = compute_downside_correlation_matrix(pool_isins, series_map)
    hold_mat, sec_mat = compute_overlap_matrices(pool)
    coverage = {etf.isin: sum(etf.top_holdings.values()) for etf in pool}
    sector_coverage = {etf.isin: sum(etf.sector_weights.values()) for etf in pool}
    verified_holdings = {
        a: {
            b: (
                min(1.0, overlap + max(0.0, 1.0 - coverage[a]) + max(0.0, 1.0 - coverage[b]))
                if overlap is not None else None
            )
            for b, overlap in row.items()
        }
        for a, row in hold_mat.items()
    }

    today_str = as_of_date_str or date.today().isoformat()

    if not pool:
        return BasketBacktestResult(
            selected_isins=[],
            weights={},
            constraints_satisfied=False,
            constraint_warnings=["Nessun ETF idoneo disponibile per la costruzione del paniere."],
            correlation_matrix=corr_mat,
            downside_correlation_matrix=down_corr_mat,
            holdings_overlap_matrix=hold_mat,
            sector_overlap_matrix=sec_mat,
            validity={
                "status": "empty",
                "valid_since": today_str,
                "last_verified_date": today_str,
                "macro_regime": current_macro_regime,
                "change_reason": "Nessun ETF idoneo disponibile per costruire il paniere.",
                "stability_note": "",
                "added_isins": [],
                "removed_isins": prev_isins_raw,
                "previous_isins": prev_isins_raw,
            },
        )

    min_k = basket_config.min_etfs
    max_k = min(basket_config.max_etfs, len(pool))
    k_values = list(range(max_k, min_k - 1, -1))
    if not k_values and basket_config.allow_relaxed_fallback and max_k >= 1:
        k_values = [max_k]

    best_feasible: tuple[float, int, tuple[str, ...], float | None, float | None, float | None, float | None, float | None] | None = None
    best_relaxed: tuple[float, float, int, tuple[str, ...], float | None, float | None, float | None, float | None, float | None, list[str]] | None = None

    overlap_for_constraints = (
        verified_holdings if basket_config.holdings_overlap_mode == "upper_bound" else hold_mat
    )

    for k in k_values:
        for subset in itertools.combinations(pool_isins, k):
            ok, excess, mc, mdc, mh, ms, viols = _evaluate_subset_constraints(
                subset,
                corr_mat,
                overlap_for_constraints,
                sec_mat,
                basket_config,
                down_corr_mat=down_corr_mat,
                etf_by_isin=etf_by_isin,
                pool_roles=pool_roles,
                pool_distinct_areas=pool_distinct_areas,
            )
            p_score, mean_c, _ = _subset_portfolio_score(
                subset, gate2_map, gate2_config, corr_mat, down_corr_mat, basket_config
            )
            if ok and k >= min_k:
                if (
                    best_feasible is None
                    or p_score > best_feasible[0] + 1e-12
                    or (abs(p_score - best_feasible[0]) <= 1e-12 and k > best_feasible[1])
                ):
                    best_feasible = (p_score, k, subset, mc, mean_c, mdc, mh, ms)
            else:
                # Fallback: minimizza l'eccesso sui vincoli, poi massimizza lo score di portafoglio
                if best_relaxed is None or (excess < best_relaxed[0] - 1e-9) or (
                    abs(excess - best_relaxed[0]) <= 1e-9
                    and (
                        p_score > best_relaxed[1] + 1e-12
                        or (abs(p_score - best_relaxed[1]) <= 1e-12 and k > best_relaxed[2])
                    )
                ):
                    best_relaxed = (excess, p_score, k, subset, mc, mean_c, mdc, mh, ms, viols)

    warnings: list[str] = []
    if len(candidates) > len(pool):
        warnings.append(f"Ricerca limitata ai primi {len(pool)} ETF per punteggio su {len(candidates)} candidati.")
    chosen_score: float | None = None
    mean_c_chosen: float | None = None
    mdc: float | None = None
    if best_feasible is not None:
        chosen_score, _, chosen, mc, mean_c_chosen, mdc, mh, ms = best_feasible
        satisfied = True
    elif best_relaxed is not None:
        _, chosen_score, _, relaxed_chosen, r_mc, r_mean_c, r_mdc, r_mh, r_ms, viols = best_relaxed
        satisfied = False
        if basket_config.allow_relaxed_fallback:
            chosen = relaxed_chosen
            mc, mean_c_chosen, mdc, mh, ms = r_mc, r_mean_c, r_mdc, r_mh, r_ms
            warnings.append(
                "Nessun paniere soddisfa integralmente tutti i vincoli: selezionato il miglior compromesso con avvisi."
            )
        else:
            chosen = ()
            chosen_score = mc = mean_c_chosen = mdc = mh = ms = None
            warnings.append(
                "Nessun paniere con tutti i vincoli verificati sulle serie e sulle posizioni disponibili."
            )
        warnings.extend(viols[:6])
    else:
        chosen = ()
        satisfied = False
        mc = mean_c_chosen = mdc = mh = ms = None

    # --- Validità temporale e isteresi anti-churn ---
    validity: dict[str, Any] = {
        "status": "initial",
        "valid_since": today_str,
        "last_verified_date": today_str,
        "macro_regime": current_macro_regime,
        "previous_macro_regime": None,
        "change_reason": "Prima definizione del paniere per questa configurazione.",
        "stability_note": "",
        "added_isins": list(chosen),
        "removed_isins": [],
        "previous_isins": [],
    }
    if previous_basket and prev_isins_raw:
        prev_macro = previous_basket.get("macro_regime")
        prev_valid_since = str(previous_basket.get("valid_since") or today_str)
        prev_change_reason = str(previous_basket.get("change_reason") or "Definizione precedente del paniere.")
        macro_changed = bool(
            current_macro_regime and prev_macro
            and str(current_macro_regime).strip().casefold() != str(prev_macro).strip().casefold()
        )
        validity["previous_macro_regime"] = prev_macro
        validity["previous_isins"] = list(prev_isins_raw)

        if set(prev_isins_raw) == set(chosen):
            validity["status"] = "maintained"
            validity["valid_since"] = prev_valid_since
            validity["change_reason"] = prev_change_reason
            validity["added_isins"] = []
            validity["removed_isins"] = []
            validity["stability_note"] = (
                f"Paniere confermato dal {prev_valid_since}: la combinazione ottimale è invariata."
            )
        elif chosen:
            prev_tuple = tuple(prev_isins_raw)
            prev_in_pool = all(i in etf_by_isin for i in prev_tuple)
            prev_ok = False
            prev_viols: list[str] = []
            prev_score_today: float | None = None
            prev_mc = prev_mean_c = prev_mdc = prev_mh = prev_ms = None
            if prev_in_pool and len(prev_tuple) >= min_k and len(prev_tuple) <= basket_config.max_etfs:
                prev_ok, _, prev_mc, prev_mdc, prev_mh, prev_ms, prev_viols = _evaluate_subset_constraints(
                    prev_tuple,
                    corr_mat,
                    overlap_for_constraints,
                    sec_mat,
                    basket_config,
                    down_corr_mat=down_corr_mat,
                    etf_by_isin=etf_by_isin,
                    pool_roles=pool_roles,
                    pool_distinct_areas=pool_distinct_areas,
                )
                prev_score_today, prev_mean_c, _ = _subset_portfolio_score(
                    prev_tuple, gate2_map, gate2_config, corr_mat, down_corr_mat, basket_config
                )

            score_delta = (
                (chosen_score - prev_score_today)
                if (chosen_score is not None and prev_score_today is not None)
                else None
            )
            hysteresis = basket_config.rebalance_hysteresis_pct
            # Mantieni il paniere precedente se è ancora valido, il regime macro non è cambiato
            # e il miglioramento del candidato alternativo è sotto la soglia di isteresi.
            if (
                prev_in_pool
                and (prev_ok or not satisfied)
                and not macro_changed
                and score_delta is not None
                and score_delta < hysteresis
            ):
                chosen = prev_tuple
                chosen_score = prev_score_today
                mc, mean_c_chosen, mdc, mh, ms = prev_mc, prev_mean_c, prev_mdc, prev_mh, prev_ms
                satisfied = prev_ok
                validity["status"] = "maintained"
                validity["valid_since"] = prev_valid_since
                validity["change_reason"] = prev_change_reason
                validity["added_isins"] = []
                validity["removed_isins"] = []
                validity["stability_note"] = (
                    f"Paniere mantenuto dal {prev_valid_since}: regime macro invariato e scarto del candidato "
                    f"alternativo ({score_delta * 100:+.2f}%) inferiore alla soglia anti-rotazione ({hysteresis * 100:.2f}%)."
                )
            else:
                added = [i for i in chosen if i not in set(prev_isins_raw)]
                removed = [i for i in prev_isins_raw if i not in set(chosen)]
                reasons: list[str] = []
                if macro_changed:
                    reasons.append(f"cambio regime macro (da «{prev_macro}» a «{current_macro_regime}»)")
                if not prev_in_pool:
                    dropped = [i for i in prev_isins_raw if i not in etf_by_isin]
                    reasons.append(f"ETF non più idonei in Gate 1 / finestra comune ({', '.join(dropped)})")
                elif not prev_ok and satisfied:
                    first_v = prev_viols[0] if prev_viols else "vincoli di diversificazione non più rispettati"
                    reasons.append(f"vincoli non più soddisfatti dal paniere precedente ({first_v})")
                elif score_delta is not None and score_delta >= hysteresis:
                    reasons.append(
                        f"miglioramento significativo dello score di portafoglio ({score_delta * 100:+.2f}% ≥ soglia {hysteresis * 100:.2f}%)"
                    )
                if not reasons:
                    reasons.append("aggiornamento condizioni di mercato e classifica")
                validity["status"] = "changed"
                validity["valid_since"] = today_str
                validity["added_isins"] = added
                validity["removed_isins"] = removed
                validity["change_reason"] = "Modificato per: " + "; ".join(reasons) + "."
                validity["stability_note"] = (
                    f"Aggiornato il {today_str} (precedente valido dal {prev_valid_since})."
                )

    unverified_constraints: list[str] = []
    verification_level = "full" if satisfied else "relaxed"
    if chosen and basket_config.missing_overlap_policy == "proxy_fallback":
        missing_hold = [isin for isin in chosen if not etf_by_isin[isin].top_holdings]
        missing_sec = [isin for isin in chosen if not etf_by_isin[isin].sector_weights]
        missing_bm = [isin for isin in chosen if not (etf_by_isin[isin].benchmark_name or "").strip()]
        distinct_bm = (
            not missing_bm
            and len({(etf_by_isin[isin].benchmark_name or "").strip().casefold() for isin in chosen}) == len(chosen)
        )
        if missing_hold:
            unverified_constraints.append("holdings_overlap")
        if missing_sec:
            unverified_constraints.append("sector_overlap")
        if missing_bm and (missing_hold or missing_sec):
            unverified_constraints.append("benchmarks")
        if missing_hold or missing_sec:
            if distinct_bm and len(chosen) >= 2:
                verification_level = "partial" if satisfied else "relaxed"
                warnings.append(
                    "Holdings/settori non pubblicati per "
                    + ", ".join(sorted(set(missing_hold + missing_sec)))
                    + ": diversificazione verificata tramite correlazione giornaliera e benchmark distinti "
                    "(sovrapposizione titoli/settori non verificata)."
                )
            else:
                verification_level = "correlation_only" if satisfied else "relaxed"
                # Voce 08: se mancano holdings, settori e benchmark, NON dichiarare i vincoli integralmente verificati
                if missing_hold and missing_sec and missing_bm:
                    satisfied = False
                warnings.append(
                    "Proposta parziale: diversificazione verificata solo su correlazione giornaliera "
                    "(holdings, settori o benchmark non verificabili per "
                    + ", ".join(sorted(set(missing_hold + missing_sec + missing_bm) or set(chosen)))
                    + ")."
                )
    if chosen and basket_config.holdings_overlap_mode == "observed":
        partial = [
            isin for isin in chosen
            if etf_by_isin[isin].top_holdings and coverage.get(isin, 0.0) < 0.99
        ]
        if partial:
            unverified_constraints.append("holdings_partial_coverage")
            if verification_level == "full":
                verification_level = "partial"
            warnings.append(
                "Sovrapposizione titoli valutata sulle top holdings pubblicate (copertura parziale per: "
                + ", ".join(partial)
                + ")."
            )
    if chosen:
        partial_sec = [
            isin for isin in chosen
            if etf_by_isin[isin].sector_weights and sector_coverage.get(isin, 0.0) < 0.99
        ]
        if partial_sec:
            unverified_constraints.append("sector_partial_coverage")
            if verification_level == "full":
                verification_level = "partial"
            warnings.append(
                "Sovrapposizione settori valutata su pesi settoriali parziali per: "
                + ", ".join(partial_sec)
                + "."
            )

    if len(pool) < basket_config.min_etfs:
        satisfied = False
        warnings.append(
            f"Disponibili solo {len(pool)} ETF idonei rispetto al minimo richiesto ({basket_config.min_etfs})."
        )

    selected_list = list(chosen)
    weights = {isin: round(1.0 / len(selected_list), 6) for isin in selected_list}
    basket_roles = {
        isin: _ROLE_LABELS.get(classify_basket_role(etf_by_isin[isin]), "Diversificatore")
        for isin in selected_list
        if isin in etf_by_isin
    }
    curve, reb_dates, metrics = run_equal_weight_backtest(
        selected_list,
        series_map,
        basket_config.initial_capital_eur,
        gate2_config,
        effective_risk_free_rate=effective_risk_free_rate,
    )

    return BasketBacktestResult(
        selected_isins=selected_list,
        weights=weights,
        constraints_satisfied=satisfied,
        verification_level=verification_level,
        unverified_constraints=unverified_constraints,
        constraint_warnings=warnings,
        max_observed_correlation=mc,
        mean_observed_correlation=mean_c_chosen,
        max_observed_downside_correlation=mdc,
        max_observed_holdings_overlap=mh,
        max_observed_sector_overlap=ms,
        portfolio_score=round(chosen_score, 6) if chosen_score is not None else None,
        basket_roles=basket_roles,
        validity=validity,
        start_date=curve[0]["date"] if curve else None,
        end_date=curve[-1]["date"] if curve else None,
        rebalance_dates=reb_dates,
        equity_curve_gross=curve,
        metrics_gross=metrics,
        correlation_matrix=corr_mat,
        downside_correlation_matrix=down_corr_mat,
        holdings_overlap_matrix=hold_mat,
        sector_overlap_matrix=sec_mat,
    )
