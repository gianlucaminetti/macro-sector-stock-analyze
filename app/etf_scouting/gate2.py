from __future__ import annotations

from bisect import bisect_left, bisect_right
import json
import math
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from statistics import mean, pstdev
from threading import Lock
from typing import Any

from app.etf_scouting.config import Gate2Config
from app.etf_scouting.data_provider import DEFAULT_CACHE_DIR, _atomic_write_bytes
from app.etf_scouting.gate1 import Gate1Evaluation
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata, PricePoint

ECB_RISK_FREE_CACHE_PATH = DEFAULT_CACHE_DIR / "ecb_risk_free.json"


_ECB_RATE_MEM_CACHE: dict[tuple[str, str, str | None], tuple[float, str]] = {}


def _fetch_ecb_deposit_rate_cached(
    cache_day: str, cache_path_str: str, as_of_iso: str | None = None
) -> tuple[float | None, str]:
    mem_key = (cache_day, cache_path_str, as_of_iso)
    if mem_key in _ECB_RATE_MEM_CACHE:
        return _ECB_RATE_MEM_CACHE[mem_key]

    cache_path = Path(cache_path_str)
    is_historical = bool(as_of_iso and as_of_iso < cache_day)

    if not is_historical and cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if payload.get("fetched_day") == cache_day and isinstance(payload.get("rate"), (int, float)):
                res = (float(payload["rate"]), str(payload.get("source", "BCE Deposit Rate (cache)")))
                _ECB_RATE_MEM_CACHE[mem_key] = res
                return res
        except (OSError, ValueError, TypeError):
            pass

    last_err = "BCE non disponibile"
    try:
        from modules.macro.ecb_macro_client import DEFAULT_ECB_SERIES, EcbMacroClient

        spec = next((item for item in DEFAULT_ECB_SERIES if item[0] == "ecb_deposit_rate"), None)
        if spec is None:
            raise ValueError("Serie ecb_deposit_rate non trovata in DEFAULT_ECB_SERIES")
        code, label, flow, key, unit = spec
        client = EcbMacroClient(timeout=5.0)
        if is_historical and as_of_iso:
            start_yr = max(1999, int(as_of_iso[:4]) - 1)
            pts = client.fetch_indicator_history(code, label, flow, key, unit, start_period=f"{start_yr}-01-01")
            eligible_pts = [p for p in pts if p.period <= as_of_iso]
            if eligible_pts:
                obs = eligible_pts[-1]
                res = (float(obs.value) / 100.0, f"BCE Deposit Rate storico ({obs.period}, FMH modules.macro.ecb_macro_client)")
                _ECB_RATE_MEM_CACHE[mem_key] = res
                return res
            last_err = f"Nessuna osservazione BCE <= {as_of_iso}"
        else:
            obs = client.fetch_indicator(code, label, flow, key, unit)
            if obs is not None:
                rate = float(obs.value) / 100.0
                src = f"BCE Deposit Rate ({obs.period}, FMH modules.macro.ecb_macro_client)"
                try:
                    _atomic_write_bytes(
                        cache_path,
                        json.dumps({"fetched_day": cache_day, "period": obs.period, "rate": rate, "source": src}).encode("utf-8"),
                    )
                except OSError:
                    pass
                res = (rate, src)
                _ECB_RATE_MEM_CACHE[mem_key] = res
                return res
    except Exception as exc:
        last_err = f"BCE errore: {exc}"

    if not is_historical and cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(payload.get("rate"), (int, float)):
                return float(payload["rate"]), f"{payload.get('source', 'BCE Deposit Rate')} (cache precedente)"
        except (OSError, ValueError, TypeError):
            pass

    # Non memorizzare errori transitori in cache in-memory
    return None, last_err


_fetch_ecb_deposit_rate_cached.cache_clear = _ECB_RATE_MEM_CACHE.clear  # type: ignore[attr-defined]


def resolve_risk_free_rate(
    config: Gate2Config,
    *,
    cache_path: Path = ECB_RISK_FREE_CACHE_PATH,
    as_of: date | None = None,
) -> tuple[float, str]:
    if not config.use_ecb_risk_free_rate:
        return config.risk_free_rate_annual, "Configurazione statica"
    today_key = datetime.now(timezone.utc).date().isoformat()
    as_of_iso = as_of.isoformat() if as_of is not None else None
    rate, src = _fetch_ecb_deposit_rate_cached(today_key, str(cache_path), as_of_iso)
    if rate is not None:
        return rate, src
    return config.risk_free_rate_annual, f"Fallback statico ({src})"


def _slice_evaluation_window(
    points: list[PricePoint],
    window_years: int | None,
    reference_end_date: date | None = None,
) -> tuple[list[PricePoint], int | None, bool]:
    """Ritaglia la serie sulla finestra comune richiesta.
    Restituisce (eval_pts, applied_window_years, window_comparable).
    Richiede almeno il 95% della finestra nominale per evitare confronti 5Y/7Y dentro una finestra 10Y."""
    if not window_years or len(points) < 2:
        return points, None, True
    end_d = reference_end_date or points[-1].obs_date
    win_days = int(round(window_years * 365.25))
    start_d = end_d - timedelta(days=win_days)
    sliced = [p for p in points if start_d <= p.obs_date <= end_d]
    if len(sliced) >= 20 and (sliced[-1].obs_date - sliced[0].obs_date).days >= int(win_days * 0.95):
        return sliced, window_years, True
    return points, None, False


def log_linear_regression(points: list[PricePoint]) -> tuple[float | None, float | None]:
    """Regressione OLS di ln(P_t) su t (anni calendario ACT/365.25).

    Restituisce (cagr_reg, r_squared).
    """
    if len(points) < 2:
        return None, None
    t0 = points[0].obs_date
    xs: list[float] = []
    ys: list[float] = []
    for p in points:
        if p.adj_close_eur <= 0:
            continue
        xs.append((p.obs_date - t0).days / 365.25)
        ys.append(math.log(p.adj_close_eur))
    n = len(xs)
    if n < 2 or xs[-1] <= 0:
        return None, None

    x_mean = sum(xs) / n
    y_mean = sum(ys) / n
    sxx = sum((x - x_mean) ** 2 for x in xs)
    syy = sum((y - y_mean) ** 2 for y in ys)
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))

    if sxx <= 0:
        return None, None
    slope = sxy / sxx
    cagr_reg = math.exp(slope) - 1.0

    if syy <= 1e-18:
        r2 = 1.0 if abs(slope) <= 1e-12 else 0.0
    else:
        intercept = y_mean - slope * x_mean
        ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
        r2 = max(0.0, min(1.0, 1.0 - ss_res / syy))
    return cagr_reg, r2


def primary_linearity_score(cagr_reg: float | None, r2: float | None) -> float | None:
    if cagr_reg is None or r2 is None:
        return None
    if cagr_reg >= 0:
        return cagr_reg * r2
    # Trend negativo: un basso R² non deve attenuare la penalizzazione
    return cagr_reg


def max_drawdown_and_ulcer(points: list[PricePoint]) -> tuple[float | None, date | None, date | None, float | None]:
    """Calcola Max Drawdown (negativo, es. -0.25), date picco/valle e Ulcer Index (decimale)."""
    if len(points) < 2:
        return None, None, None, None
    peak_val = points[0].adj_close_eur
    peak_date = points[0].obs_date
    max_dd = 0.0
    dd_peak_date: date | None = peak_date
    dd_trough_date: date | None = peak_date
    sq_dds: list[float] = []

    for p in points:
        if p.adj_close_eur > peak_val:
            peak_val = p.adj_close_eur
            peak_date = p.obs_date
        dd = (p.adj_close_eur / peak_val) - 1.0
        sq_dds.append((dd * 100.0) ** 2)
        if dd < max_dd:
            max_dd = dd
            dd_peak_date = peak_date
            dd_trough_date = p.obs_date

    ulcer = math.sqrt(sum(sq_dds) / len(sq_dds)) / 100.0 if sq_dds else 0.0
    return max_dd, dd_peak_date, dd_trough_date, ulcer


def risk_adjusted_metrics(
    points: list[PricePoint],
    *,
    risk_free_rate_annual: float = 0.0,
    trading_days_per_year: int = 252,
) -> tuple[float | None, float | None, float | None]:
    """Restituisce (volatilita_annua, sharpe, sortino) sui rendimenti semplici giornalieri."""
    if len(points) < 20:
        return None, None, None
    rets = [
        (curr.adj_close_eur / prev.adj_close_eur) - 1.0
        for prev, curr in zip(points, points[1:])
        if prev.adj_close_eur > 0 and curr.adj_close_eur > 0
    ]
    if len(rets) < 20:
        return None, None, None

    rf_daily = (1.0 + risk_free_rate_annual) ** (1.0 / trading_days_per_year) - 1.0
    mean_ret = mean(rets)
    excess = [r - rf_daily for r in rets]
    mean_excess = mean(excess)
    n = len(rets)
    var = sum((r - mean_ret) ** 2 for r in rets) / (n - 1)
    daily_vol = math.sqrt(var)
    ann_vol = daily_vol * math.sqrt(trading_days_per_year)

    sharpe = (mean_excess / daily_vol) * math.sqrt(trading_days_per_year) if daily_vol > 1e-12 else None

    downside = [min(0.0, r - rf_daily) for r in rets]
    downside_dev = math.sqrt(sum(d * d for d in downside) / n)
    sortino = (mean_excess / downside_dev) * math.sqrt(trading_days_per_year) if downside_dev > 1e-12 else None

    return ann_vol, sharpe, sortino


def annualized_horizon_return(points: list[PricePoint], years: int) -> float | None:
    """Rendimento composto annualizzato su orizzonte esatto di `years` anni fino all'ultima data."""
    if len(points) < 2:
        return None
    end = points[-1]
    target_start = date(end.obs_date.year - years, end.obs_date.month, min(end.obs_date.day, 28))
    # Prova data esatta se non è 29 febbraio
    try:
        target_start = date(end.obs_date.year - years, end.obs_date.month, end.obs_date.day)
    except ValueError:
        pass
    # Se la serie inizia molto dopo target_start (tolleranza 15 giorni), orizzonte non disponibile
    if (points[0].obs_date - target_start).days > 15:
        return None
    candidates = [p for p in points if p.obs_date <= target_start]
    start = candidates[-1] if candidates else points[0]
    elapsed_years = (end.obs_date - start.obs_date).days / 365.25
    if elapsed_years <= 0 or start.adj_close_eur <= 0:
        return None
    return (end.adj_close_eur / start.adj_close_eur) ** (1.0 / elapsed_years) - 1.0


def calendar_year_returns(points: list[PricePoint]) -> dict[str, float]:
    """Rendimenti per singolo anno solare (chiusura ultimo giorno anno precedente -> ultimo giorno anno)."""
    if len(points) < 2:
        return {}
    by_year: dict[int, list[PricePoint]] = {}
    for p in points:
        by_year.setdefault(p.obs_date.year, []).append(p)
    years = sorted(by_year)
    result: dict[str, float] = {}
    prev_year_close: float | None = None
    for yr in years:
        yr_pts = by_year[yr]
        if prev_year_close is not None and prev_year_close > 0:
            result[str(yr)] = round((yr_pts[-1].adj_close_eur / prev_year_close) - 1.0, 6)
        elif len(yr_pts) >= 2 and yr_pts[0].adj_close_eur > 0:
            # Primo anno parziale o iniziale
            result[str(yr)] = round((yr_pts[-1].adj_close_eur / yr_pts[0].adj_close_eur) - 1.0, 6)
        prev_year_close = yr_pts[-1].adj_close_eur
    return result


@dataclass
class Gate2Metrics:
    isin: str
    observations: int = 0
    start_date: str | None = None
    end_date: str | None = None
    evaluation_window_years: int | None = None
    window_comparable: bool = True
    risk_free_rate_used: float = 0.0
    cagr_reg: float | None = None
    r_squared: float | None = None
    primary_score: float | None = None
    stability_penalty: float = 0.0
    drawdown_penalty: float = 0.0
    final_score: float | None = None
    net_cagr_it: float | None = None
    tax_drag_annual_bps: float | None = None
    effective_tax_rate_it: float | None = None
    net_final_score: float | None = None
    calmar: float | None = None
    sharpe: float | None = None
    sortino: float | None = None
    volatility: float | None = None
    ulcer_index: float | None = None
    max_drawdown: float | None = None
    max_dd_peak_date: str | None = None
    max_dd_trough_date: str | None = None
    returns_by_horizon: dict[str, float | None] = field(default_factory=dict)
    calendar_returns: dict[str, float] = field(default_factory=dict)
    rolling_rank_std_3y: float | None = None
    rolling_rank_std_5y: float | None = None
    rank_instability: float | None = None
    tracking_difference_pct: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "isin": self.isin,
            "observations": self.observations,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "evaluation_window_years": self.evaluation_window_years,
            "window_comparable": self.window_comparable,
            "risk_free_rate_used": round(self.risk_free_rate_used, 6),
            "cagr_reg": round(self.cagr_reg, 6) if self.cagr_reg is not None else None,
            "r_squared": round(self.r_squared, 6) if self.r_squared is not None else None,
            "primary_score": round(self.primary_score, 6) if self.primary_score is not None else None,
            "stability_penalty": round(self.stability_penalty, 6),
            "drawdown_penalty": round(self.drawdown_penalty, 6),
            "final_score": round(self.final_score, 6) if self.final_score is not None else None,
            "net_cagr_it": round(self.net_cagr_it, 6) if self.net_cagr_it is not None else None,
            "tax_drag_annual_bps": round(self.tax_drag_annual_bps, 1) if self.tax_drag_annual_bps is not None else None,
            "effective_tax_rate_it": round(self.effective_tax_rate_it, 4) if self.effective_tax_rate_it is not None else None,
            "net_final_score": round(self.net_final_score, 6) if self.net_final_score is not None else None,
            "calmar": round(self.calmar, 4) if self.calmar is not None else None,
            "sharpe": round(self.sharpe, 4) if self.sharpe is not None else None,
            "sortino": round(self.sortino, 4) if self.sortino is not None else None,
            "volatility": round(self.volatility, 6) if self.volatility is not None else None,
            "ulcer_index": round(self.ulcer_index, 6) if self.ulcer_index is not None else None,
            "max_drawdown": round(self.max_drawdown, 6) if self.max_drawdown is not None else None,
            "max_dd_peak_date": self.max_dd_peak_date,
            "max_dd_trough_date": self.max_dd_trough_date,
            "returns_by_horizon": {
                k: (round(v, 6) if v is not None else None) for k, v in self.returns_by_horizon.items()
            },
            "calendar_returns": self.calendar_returns,
            "rolling_rank_std_3y": round(self.rolling_rank_std_3y, 4) if self.rolling_rank_std_3y is not None else None,
            "rolling_rank_std_5y": round(self.rolling_rank_std_5y, 4) if self.rolling_rank_std_5y is not None else None,
            "rank_instability": round(self.rank_instability, 4) if self.rank_instability is not None else None,
            "tracking_difference_pct": self.tracking_difference_pct,
        }


_SINGLE_METRICS_CACHE_LOCK = Lock()
_SINGLE_METRICS_CACHE: dict[tuple[Any, ...], Gate2Metrics] = {}


def compute_single_etf_metrics(
    etf: ETFMetadata,
    series: ETFMarketSeries | None,
    config: Gate2Config,
    *,
    reference_end_date: date | None = None,
    effective_risk_free_rate: float | None = None,
) -> Gate2Metrics:
    rf_rate = config.risk_free_rate_annual if effective_risk_free_rate is None else effective_risk_free_rate
    if not series or len(series.points) < 2:
        return Gate2Metrics(
            isin=etf.isin,
            window_comparable=False,
            risk_free_rate_used=rf_rate,
            tracking_difference_pct=etf.tracking_difference_pct,
        )

    pts = series.points
    cache_key = (
        etf.isin,
        series.fetched_at,
        len(pts),
        pts[0].obs_date,
        pts[-1].obs_date,
        pts[0].adj_close_eur,
        pts[-1].adj_close_eur,
        config.evaluation_window_years,
        reference_end_date,
        round(rf_rate, 8),
        config.trading_days_per_year,
        etf.tracking_difference_pct,
    )
    with _SINGLE_METRICS_CACHE_LOCK:
        cached = _SINGLE_METRICS_CACHE.get(cache_key)
    if cached is not None:
        return replace(
            cached,
            returns_by_horizon=dict(cached.returns_by_horizon),
            calendar_returns=dict(cached.calendar_returns),
        )

    eval_pts, applied_win, comparable = _slice_evaluation_window(pts, config.evaluation_window_years, reference_end_date)
    cagr_reg, r2 = log_linear_regression(eval_pts)
    p_score = primary_linearity_score(cagr_reg, r2)
    max_dd, peak_d, trough_d, ulcer = max_drawdown_and_ulcer(eval_pts)
    ann_vol, sharpe, sortino = risk_adjusted_metrics(
        eval_pts,
        risk_free_rate_annual=rf_rate,
        trading_days_per_year=config.trading_days_per_year,
    )
    calmar = (cagr_reg / abs(max_dd)) if (cagr_reg is not None and max_dd is not None and abs(max_dd) > 1e-9) else None
    horizons = {f"{y}Y": annualized_horizon_return(pts, y) for y in (1, 2, 3, 4, 5)}
    cal_rets = calendar_year_returns(pts)

    metrics = Gate2Metrics(
        isin=etf.isin,
        observations=len(eval_pts),
        start_date=eval_pts[0].obs_date.isoformat(),
        end_date=eval_pts[-1].obs_date.isoformat(),
        evaluation_window_years=applied_win,
        window_comparable=comparable,
        risk_free_rate_used=rf_rate,
        cagr_reg=cagr_reg,
        r_squared=r2,
        primary_score=p_score,
        final_score=p_score,
        calmar=calmar,
        sharpe=sharpe,
        sortino=sortino,
        volatility=ann_vol,
        ulcer_index=ulcer,
        max_drawdown=max_dd,
        max_dd_peak_date=peak_d.isoformat() if peak_d else None,
        max_dd_trough_date=trough_d.isoformat() if trough_d else None,
        returns_by_horizon=horizons,
        calendar_returns=cal_rets,
        tracking_difference_pct=etf.tracking_difference_pct,
    )
    with _SINGLE_METRICS_CACHE_LOCK:
        if len(_SINGLE_METRICS_CACHE) > 8000:
            _SINGLE_METRICS_CACHE.clear()
        _SINGLE_METRICS_CACHE[cache_key] = metrics
    return replace(
        metrics,
        returns_by_horizon=dict(metrics.returns_by_horizon),
        calendar_returns=dict(metrics.calendar_returns),
    )


def _rolling_window_end_dates(start: date, end: date, window_years: int, step_months: int) -> list[date]:
    first_end = start + timedelta(days=int(round(window_years * 365.25)))
    if first_end > end:
        return []
    dates: list[date] = []
    cur = first_end
    step_days = max(28, int(round(step_months * 30.4375)))
    while cur <= end:
        dates.append(cur)
        cur = cur + timedelta(days=step_days)
    if not dates or (end - dates[-1]).days >= 15:
        dates.append(end)
    return dates


def _compute_rolling_rank_std(
    series_map: dict[str, ETFMarketSeries],
    isins: list[str],
    window_years: int,
    step_months: int,
) -> dict[str, float]:
    valid_series = {i: series_map[i] for i in isins if i in series_map and len(series_map[i].points) >= 60}
    if len(valid_series) < 2:
        return {}

    global_start = min(s.points[0].obs_date for s in valid_series.values())
    global_end = max(s.points[-1].obs_date for s in valid_series.values())
    end_dates = _rolling_window_end_dates(global_start, global_end, window_years, step_months)
    if len(end_dates) < 2:
        return {}

    # Pre-calcola date e somme prefisse (O(1) per finestra) per evitare milioni di cicli e math.log ripetuti.
    prepared: dict[str, tuple[list[date], list[float], list[float], list[float], list[float], list[float]]] = {}
    for isin, s in valid_series.items():
        pts = [p for p in s.points if p.adj_close_eur > 0]
        if len(pts) < 60:
            continue
        t0 = pts[0].obs_date
        dates_list: list[date] = []
        px = [0.0]
        py = [0.0]
        pxx = [0.0]
        pyy = [0.0]
        pxy = [0.0]
        sx = sy = sxx = syy = sxy = 0.0
        for p in pts:
            dates_list.append(p.obs_date)
            x = (p.obs_date - t0).days / 365.25
            y = math.log(p.adj_close_eur)
            sx += x
            sy += y
            sxx += x * x
            syy += y * y
            sxy += x * y
            px.append(sx)
            py.append(sy)
            pxx.append(sxx)
            pyy.append(syy)
            pxy.append(sxy)
        prepared[isin] = (dates_list, px, py, pxx, pyy, pxy)

    if len(prepared) < 2:
        return {}

    rank_history: dict[str, list[float]] = {i: [] for i in prepared}
    win_days = int(round(window_years * 365.25))
    min_span = int(win_days * 0.85)

    for end_d in end_dates:
        start_d = end_d - timedelta(days=win_days)
        window_scores: list[tuple[str, float]] = []
        for isin, (dates_list, px, py, pxx, pyy, pxy) in prepared.items():
            lo = bisect_left(dates_list, start_d)
            hi = bisect_right(dates_list, end_d)
            n = hi - lo
            if n < 60:
                continue
            if (dates_list[hi - 1] - dates_list[lo]).days < min_span:
                continue
            sx = px[hi] - px[lo]
            sy = py[hi] - py[lo]
            sxx_val = (pxx[hi] - pxx[lo]) - (sx * sx) / n
            if sxx_val <= 1e-18:
                continue
            sxy_val = (pxy[hi] - pxy[lo]) - (sx * sy) / n
            syy_val = (pyy[hi] - pyy[lo]) - (sy * sy) / n
            slope = sxy_val / sxx_val
            cagr_r = math.exp(slope) - 1.0
            if syy_val <= 1e-18:
                r2 = 1.0 if abs(slope) <= 1e-12 else 0.0
            else:
                r2 = max(0.0, min(1.0, (sxy_val * sxy_val) / (sxx_val * syy_val)))
            sc = primary_linearity_score(cagr_r, r2)
            if sc is not None:
                window_scores.append((isin, sc))
        if len(window_scores) < 2:
            continue
        window_scores.sort(key=lambda item: (-item[1], item[0]))
        denom = len(window_scores) - 1
        for rank_idx, (isin, _sc) in enumerate(window_scores):
            # Rango normalizzato in [0, 1]: 0 = migliore, 1 = peggiore
            rank_history[isin].append(rank_idx / denom)

    result: dict[str, float] = {}
    for isin, ranks in rank_history.items():
        if len(ranks) >= 2:
            result[isin] = pstdev(ranks)
    return result


def evaluate_gate2_universe(
    universe: list[ETFMetadata],
    series_map: dict[str, ETFMarketSeries],
    gate1_map: dict[str, Gate1Evaluation],
    config: Gate2Config,
    *,
    effective_risk_free_rate: float | None = None,
) -> dict[str, Gate2Metrics]:
    rf_rate = (
        resolve_risk_free_rate(config)[0]
        if effective_risk_free_rate is None
        else effective_risk_free_rate
    )
    # Data di riferimento comune per la finestra di valutazione (ultima seduta osservata tra gli idonei)
    eligible_end_dates = [
        series_map[etf.isin].points[-1].obs_date
        for etf in universe
        if gate1_map[etf.isin].status == "eligible"
        and etf.isin in series_map
        and series_map[etf.isin].points
    ]
    ref_end_date = max(eligible_end_dates) if eligible_end_dates else None

    metrics_map: dict[str, Gate2Metrics] = {}
    for etf in universe:
        metrics_map[etf.isin] = compute_single_etf_metrics(
            etf,
            series_map.get(etf.isin),
            config,
            reference_end_date=ref_end_date,
            effective_risk_free_rate=rf_rate,
        )

    # Calcola stabilità rolling sul pool degli ETF comparabili non esclusi da Gate 1
    ranking_pool = [
        etf.isin
        for etf in universe
        if gate1_map[etf.isin].status in {"eligible", "insufficient_history"}
        and metrics_map[etf.isin].primary_score is not None
        and (config.evaluation_window_years is None or metrics_map[etf.isin].window_comparable)
    ]

    std_3y = (
        _compute_rolling_rank_std(series_map, ranking_pool, 3, config.rolling_step_months)
        if 3 in config.rolling_windows_years
        else {}
    )
    std_5y = (
        _compute_rolling_rank_std(series_map, ranking_pool, 5, config.rolling_step_months)
        if 5 in config.rolling_windows_years
        else {}
    )

    for etf in universe:
        m = metrics_map[etf.isin]
        m.rolling_rank_std_3y = std_3y.get(etf.isin)
        m.rolling_rank_std_5y = std_5y.get(etf.isin)
        parts = [v for v in (m.rolling_rank_std_3y, m.rolling_rank_std_5y) if v is not None]
        if parts:
            m.rank_instability = sum(parts) / len(parts)
            m.stability_penalty = config.stability_penalty_weight * m.rank_instability
        else:
            m.rank_instability = None
            m.stability_penalty = 0.0

        # Penalità di serenità (Ulcer Index + Max Drawdown) quando abilitata
        if config.drawdown_penalty_weight > 0.0 and (m.ulcer_index is not None or m.max_drawdown is not None):
            ulcer_norm = min(1.0, (m.ulcer_index or 0.0) / 0.15)
            dd_norm = min(1.0, abs(m.max_drawdown or 0.0) / 0.40)
            stress = 0.6 * ulcer_norm + 0.4 * dd_norm
            m.drawdown_penalty = config.drawdown_penalty_weight * stress
        else:
            m.drawdown_penalty = 0.0

        total_penalty = min(0.85, m.stability_penalty + m.drawdown_penalty)
        if m.primary_score is not None:
            if m.primary_score >= 0:
                adjusted = m.primary_score * max(0.0, 1.0 - total_penalty)
            else:
                adjusted = m.primary_score * (1.0 + total_penalty)
            # Micro tie-breaker se domicilio preferito (Irlanda)
            if gate1_map[etf.isin].domicile_preferred:
                adjusted += config.domicile_preference_tiebreak
            m.final_score = adjusted

    return metrics_map
