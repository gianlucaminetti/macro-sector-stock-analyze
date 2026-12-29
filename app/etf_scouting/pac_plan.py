from __future__ import annotations

from bisect import bisect_right
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from math import isfinite
from random import Random
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.etf_scouting.gate1 import effective_italian_tax_rate, estimate_white_list_pct
from app.etf_scouting.gate2 import annualized_horizon_return
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata
from app.etf_scouting.pac import (
    ONE, ZERO, PacRequest, _money, _month, _run_window, _validate_total_return,
    pac_policies, pac_series_for, pair_details,
)

ALLOCATIONS = (0, 25, 50, 75, 100)
SCENARIOS = ("base", "early", "late")


class PlanRequest(PacRequest):
    months: int = Field(default=36, ge=12, le=360)
    initial_etf_pct: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=2)
    target_eur: Decimal = Field(gt=0, le=100_000_000, decimal_places=2)
    max_loss_eur: Decimal = Field(ge=0, le=100_000_000, decimal_places=2)
    income_needed_eur: Decimal = Field(default=ZERO, ge=0, le=1_000_000, decimal_places=2)
    annual_return_pct: Decimal | None = Field(default=None, ge=-50, le=50)
    prudent_return_cap_pct: Decimal | None = Field(default=None, ge=0, le=25)
    inflation_pct: Decimal = Field(default=Decimal("2.0"), ge=0, le=15)
    bootstrap_simulations: int = Field(default=300, ge=0, le=1000)
    annual_yield_pct: Decimal | None = Field(default=None, ge=0, le=25)
    payouts_per_year: Literal[1, 2, 4, 12] | None = None
    shock_pct: Decimal = Field(default=ZERO, ge=0, le=90)


class BasketPacRequest(BaseModel):
    isins: list[str] = Field(min_length=2, max_length=10)
    report_id: str | None = Field(default=None, max_length=64)
    initial_eur: Decimal = Field(default=ZERO, ge=0, le=100_000_000, decimal_places=2)
    amount_eur: Decimal = Field(gt=0, le=1_000_000, decimal_places=2)
    months: int = Field(default=120, ge=12, le=360)
    frequency_months: int = Field(default=1, ge=1, le=12)
    commission_eur: Decimal = Field(default=Decimal("1"), ge=0, le=1000, decimal_places=2)
    spread_bps: Decimal = Field(default=Decimal("10"), ge=0, le=500)
    annual_levy_pct: Decimal = Field(default=Decimal("0.20"), ge=0, le=5)
    inflation_pct: Decimal = Field(default=Decimal("2.0"), ge=0, le=15)
    annual_return_pct: Decimal | None = Field(default=None, ge=-50, le=50)
    prudent_return_cap_pct: Decimal | None = Field(default=Decimal("8.0"), ge=0, le=25)


def _derive_historical_return_pct(
    pair: tuple[ETFMetadata, ...], series: dict[str, ETFMarketSeries], today: date,
) -> tuple[Decimal, str]:
    rates_5y: list[float] = []
    fallback_rates: list[tuple[float, float]] = []
    for etf in pair:
        item = series[etf.isin]
        pts = [p for p in item.points if p.obs_date < today]
        _validate_total_return(item, pts)
        if len(pts) < 2:
            continue
        r5 = annualized_horizon_return(pts, 5)
        if r5 is not None and isfinite(r5):
            rates_5y.append(r5)
        else:
            elapsed = (pts[-1].obs_date - pts[0].obs_date).days / 365.25
            if elapsed >= 0.5:
                cagr = (pts[-1].adj_close_eur / pts[0].adj_close_eur) ** (1.0 / elapsed) - 1.0
                if isfinite(cagr):
                    fallback_rates.append((cagr, elapsed))

    if rates_5y:
        avg = sum(rates_5y) / len(rates_5y)
        pct = max(Decimal("-50"), min(Decimal("50"), Decimal(str(round(avg * 100.0, 2)))))
        return pct, "Media annua composta degli ultimi 5 anni (Total Return)"
    if fallback_rates:
        avg = sum(r for r, _ in fallback_rates) / len(fallback_rates)
        min_yrs = min(y for _, y in fallback_rates)
        pct = max(Decimal("-50"), min(Decimal("50"), Decimal(str(round(avg * 100.0, 2)))))
        return pct, f"Media annua composta sullo storico disponibile ({min_yrs:.1f} anni, < 5 anni)"
    raise ValueError("Storico insufficiente per calcolare il rendimento medio annuo dell'ETF.")


def _derive_historical_yield_and_payouts(
    pair: tuple[ETFMetadata, ...], series: dict[str, ETFMarketSeries], today: date,
) -> tuple[Decimal | None, Literal[1, 2, 4, 12], str]:
    dist = next((instrument for instrument in pair if instrument.income_policy == "dist"), None)
    if dist is None:
        return ZERO, 4, "Nessuna distribuzione (ETF ad accumulazione)"
    item = series[dist.isin]
    pts = [p for p in item.points if p.obs_date < today and isfinite(p.raw_close_eur) and p.raw_close_eur > 0]
    if len(pts) < 2:
        return None, 4, "Distribuzioni storiche non disponibili"
    end_d = pts[-1].obs_date
    try:
        five_y_ago = date(end_d.year - 5, end_d.month, end_d.day)
    except ValueError:
        five_y_ago = date(end_d.year - 5, end_d.month, 28)
    window_start = max(pts[0].obs_date, five_y_ago)
    elapsed_years = (end_d - window_start).days / 365.25
    if elapsed_years < 0.5:
        return None, 4, "Storico insufficiente per stimare le distribuzioni"

    price_dates = [p.obs_date for p in pts]
    price_vals = [p.raw_close_eur for p in pts]
    divs = [
        dv for dv in item.dividends
        if window_start <= dv.ex_date <= end_d and isfinite(dv.amount_eur) and dv.amount_eur > 0
    ]
    if not divs:
        return None, 4, "Nessuna distribuzione storica rilevata nel periodo"

    total_yield = 0.0
    for dv in divs:
        idx = bisect_right(price_dates, dv.ex_date) - 1
        ref_price = price_vals[max(0, idx)]
        if ref_price > 0:
            total_yield += dv.amount_eur / ref_price
    annual_yield_pct = max(Decimal("0"), min(Decimal("25"), Decimal(str(round((total_yield / elapsed_years) * 100.0, 2)))))
    obs_freq = len(divs) / elapsed_years
    payouts: Literal[1, 2, 4, 12] = min((1, 2, 4, 12), key=lambda f: abs(f - obs_freq))
    window_label = "ultimi 5 anni" if elapsed_years >= 4.9 else f"{elapsed_years:.1f} anni disponibili"
    return annual_yield_pct, payouts, f"Media storica {window_label} ({payouts} stacchi/anno)"


def _starting_prices(
    pair: tuple[ETFMetadata, ...], series: dict[str, ETFMarketSeries], today: date,
) -> tuple[date, dict[str, Decimal]]:
    listings = {}
    for etf in pair:
        item = pac_series_for(etf, series)
        listings[etf.isin] = {
            point.obs_date: Decimal(str(point.raw_close_eur))
            for point in item.points if point.obs_date < today
            and isfinite(point.raw_close_eur) and point.raw_close_eur > 0
        }
    latest = max(set.intersection(*(set(prices) for prices in listings.values())), default=None)
    if latest is None or (today - latest).days > 7:
        raise ValueError("Chiusura in euro utilizzabile assente negli ultimi sette giorni. Aggiorna i dati prima di pianificare.")
    return latest, {isin: prices[latest] for isin, prices in listings.items()}


def _paths(
    request: PlanRequest, annual_return_pct: Decimal, annual_yield_pct: Decimal, payouts_per_year: int,
    start_prices: dict[str, Decimal],
    pair: tuple[ETFMetadata, ...], today: date, start: date, scenario: str,
) -> tuple[list[date], dict[str, dict[date, Decimal]], dict[date, Decimal]]:
    dist = next((instrument for instrument in pair if instrument.income_policy == "dist"), None)
    growth = (ONE + annual_return_pct / 100) ** (ONE / 12)
    decline = ONE - request.shock_pct / 100
    days = []
    prices: dict[str, dict[date, Decimal]] = {instrument.isin: {} for instrument in pair}
    dividends = {}
    current = start_prices.copy()
    if request.initial_eur:
        days.append(today)
        first_month = _month(today) + 1
        year, month = divmod(first_month, 12)
        elapsed = (date(year, month + 1, 1) - today).days
        initial_growth = (ONE + annual_return_pct / 100) ** (Decimal(elapsed) / Decimal("365.25"))
        for isin in current:
            prices[isin][today] = current[isin]
            current[isin] *= initial_growth * (decline if scenario == "early" else ONE)
    else:
        first_month = _month(start)
    last_month = _month(start) + request.months - 1
    for month_code in range(first_month, last_month + 1):
        year, month = divmod(month_code, 12)
        first = date(year, month + 1, 1)
        last = first.replace(day=monthrange(first.year, first.month)[1])
        days.extend((first, last))
        factor = growth
        if (
            (scenario == "early" and not request.initial_eur and month_code == first_month)
            or (scenario == "late" and month_code == last_month)
        ):
            factor *= decline
        for isin in current:
            prices[isin][first] = current[isin]
            current[isin] *= factor
        if dist and annual_yield_pct > ZERO and (month_code - first_month + 1) % (12 // payouts_per_year) == 0:
            payout = current[dist.isin] * annual_yield_pct / (100 * payouts_per_year)
            dividends[last] = payout
            current[dist.isin] -= payout
        for isin in current:
            prices[isin][last] = current[isin]
    return days, prices, dividends


def _historical_monthly_returns(series: ETFMarketSeries, today: date) -> list[float]:
    pts = [p for p in series.points if p.obs_date < today and isfinite(p.adj_close_eur) and p.adj_close_eur > 0]
    by_month: dict[int, float] = {}
    for p in pts:
        by_month[_month(p.obs_date)] = p.adj_close_eur
    months_sorted = sorted(by_month)
    rets: list[float] = []
    for prev_m, cur_m in zip(months_sorted, months_sorted[1:]):
        if cur_m - prev_m == 1 and by_month[prev_m] > 0:
            rets.append((by_month[cur_m] / by_month[prev_m]) - 1.0)
    return rets


def _resolve_plan_return_pct(
    instruments: tuple[ETFMetadata, ...],
    series: dict[str, ETFMarketSeries],
    request: PlanRequest,
    today: date,
) -> tuple[Decimal, Decimal | None, str]:
    """Determina il rendimento annuo del piano in modo identico per ETF principale e confronti."""
    if request.annual_return_pct is not None:
        eff = request.annual_return_pct
        src = "Rendimento annuo impostato manualmente"
        if eff > Decimal("9.0"):
            src += " (attenzione: stima > 9% annuo, verificare prudenza)"
        return eff, None, src
    raw_hist, src = _derive_historical_return_pct(instruments, series, today)
    eff = raw_hist
    if request.prudent_return_cap_pct is not None and eff > request.prudent_return_cap_pct:
        eff = request.prudent_return_cap_pct
        src = (
            f"Cap prudenziale {float(request.prudent_return_cap_pct):.2f}% "
            f"(da {src}: {float(raw_hist):.2f}%)"
        )
    return eff, raw_hist, src


def _run_block_bootstrap(
    monthly_returns: list[float],
    *,
    request: PlanRequest,
    today: date,
    start: date,
    payment_dates: list[date],
    initial_etf_eur: Decimal,
    amount_etf_eur: Decimal,
    cash_reserve_eur: Decimal,
    start_price_eur: Decimal,
    deflator_years: float,
    policy: str = "acc",
    annual_yield_pct: Decimal = ZERO,
    payouts_per_year: int = 4,
    simulations: int = 300,
    block_size: int = 6,
    seed: int = 42,
) -> dict[str, Any] | None:
    if simulations <= 0 or len(monthly_returns) < max(12, block_size) or start_price_eur <= ZERO:
        return None
    rng = Random(seed)
    n = len(monthly_returns)
    infl_rate = float(request.inflation_pct) / 100.0
    deflator = (1.0 + infl_rate) ** deflator_years if (infl_rate > 0 and deflator_years > 0) else 1.0
    is_dist = policy in {"dist_reinvest", "dist_cash"}
    reinvest = policy != "dist_cash"
    payout_step = max(1, 12 // max(1, payouts_per_year))
    payout_frac = (annual_yield_pct / Decimal(100 * max(1, payouts_per_year))) if is_dist else ZERO

    # Costruisce lo stesso calendario esatto di _paths (incluso eventuale gap tra today e start_month)
    days: list[date] = []
    initial_elapsed_frac: float | None = None
    if request.initial_eur:
        days.append(today)
        first_month = _month(today) + 1
        y0, m0 = divmod(first_month, 12)
        elapsed_days = (date(y0, m0 + 1, 1) - today).days
        initial_elapsed_frac = elapsed_days / 30.4375
    else:
        first_month = _month(start)
    last_month = _month(start) + request.months - 1
    month_slots: list[tuple[date, date, bool]] = []
    for month_code in range(first_month, last_month + 1):
        yr, mo = divmod(month_code, 12)
        first_d = date(yr, mo + 1, 1)
        last_d = first_d.replace(day=monthrange(first_d.year, first_d.month)[1])
        days.extend((first_d, last_d))
        is_payout = bool(is_dist and payout_frac > ZERO and (month_code - first_month + 1) % payout_step == 0)
        month_slots.append((first_d, last_d, is_payout))

    payments: dict[date, Decimal] = dict.fromkeys(payment_dates, amount_etf_eur)
    if request.initial_eur:
        payments[today] = initial_etf_eur

    needed_steps = len(month_slots) + (1 if initial_elapsed_frac is not None else 0)
    target_dec = request.target_eur
    finals_net: list[float] = []
    reach_count = 0

    for _ in range(simulations):
        path: list[float] = []
        while len(path) < needed_steps:
            idx0 = rng.randint(0, n - block_size)
            path.extend(monthly_returns[idx0 : idx0 + block_size])

        prices: dict[date, Decimal] = {}
        dividends: dict[date, Decimal] = {}
        current = start_price_eur
        step_idx = 0

        if initial_elapsed_frac is not None:
            prices[today] = current
            r0 = max(-0.999999, path[0])
            init_factor = Decimal(str((1.0 + r0) ** initial_elapsed_frac))
            current = max(Decimal("0.000001"), current * init_factor)
            step_idx = 1

        for first_d, last_d, is_payout in month_slots:
            prices[first_d] = current
            r_m = max(-0.999999, path[step_idx])
            step_idx += 1
            current = max(Decimal("0.000001"), current * Decimal(str(1.0 + r_m)))
            if is_payout:
                payout = current * payout_frac
                dividends[last_d] = payout
                current = max(Decimal("0.000001"), current - payout)
            prices[last_d] = current

        outcome = _run_window(
            days,
            prices,
            dividends if is_dist else {},
            request,
            reinvest,
            False,
            payments=payments,
        )
        net_dec = cash_reserve_eur + Decimal(str(outcome["account_net_eur"]))
        finals_net.append(_money(net_dec))
        if net_dec >= target_dec:
            reach_count += 1

    finals_net.sort()

    def _pctile(q: float) -> float:
        idx = min(len(finals_net) - 1, max(0, int(round(q * (len(finals_net) - 1)))))
        return round(finals_net[idx], 2)

    p10 = _pctile(0.10)
    p50 = _pctile(0.50)
    p90 = _pctile(0.90)
    return {
        "simulations": simulations,
        "block_months": block_size,
        "policy": policy,
        "p10_net_eur": p10,
        "p50_net_eur": p50,
        "p90_net_eur": p90,
        "p10_real_eur": round(p10 / deflator, 2),
        "p50_real_eur": round(p50 / deflator, 2),
        "p90_real_eur": round(p90 / deflator, 2),
        "prob_reach_target_pct": round((reach_count / simulations) * 100.0, 1),
    }


def evaluate_plan(
    pair: tuple[ETFMetadata, ...],
    series: dict[str, ETFMarketSeries],
    request: PlanRequest,
    today: date,
) -> dict[str, Any]:
    quote_day, start_prices = _starting_prices(pair, series, today)
    effective_return_pct, raw_hist_return_pct, return_source = _resolve_plan_return_pct(
        pair, series, request, today
    )
    derived_yield_pct, derived_payouts, derived_yield_source = _derive_historical_yield_and_payouts(pair, series, today)
    effective_yield_pct = request.annual_yield_pct if request.annual_yield_pct is not None else derived_yield_pct
    if effective_yield_pct is None:
        raise ValueError(f"{derived_yield_source}. Impossibile stimare i proventi della classe a distribuzione.")
    effective_payouts = request.payouts_per_year if request.payouts_per_year is not None else derived_payouts
    yield_source = (
        "Distribuzioni impostate manualmente"
        if request.annual_yield_pct is not None or request.payouts_per_year is not None
        else derived_yield_source
    )
    month_code = _month(today) + 1
    year, month = divmod(month_code, 12)
    earliest = date(year, month + 1, 1)
    start = request.start_month or earliest
    if start < earliest or start.day != 1:
        raise ValueError("Scegli il primo giorno di un mese futuro.")
    if _month(start) - month_code > 12:
        raise ValueError("Scegli un mese iniziale entro i prossimi dodici mesi.")
    payment_months = range(_month(start), _month(start) + request.months, request.frequency_months)
    payment_dates = [date(month // 12, month % 12 + 1, 1) for month in payment_months]
    count = len(payment_dates)
    deposits = request.initial_eur + request.amount_eur * count
    policies = pac_policies(pair)
    comparisons = {"cash": {"allocation_pct": 0, "policy": "cash", "scenarios": {}}}
    for share in ALLOCATIONS[1:]:
        for policy in policies:
            comparisons[f"{share}-{policy}"] = {"allocation_pct": share, "policy": policy, "scenarios": {}}
    active_scenarios = SCENARIOS if request.shock_pct > ZERO else ("base",)
    for scenario in active_scenarios:
        days, prices, dividends = _paths(
            request, effective_return_pct, effective_yield_pct, effective_payouts,
            start_prices, pair, today, start, scenario,
        )
        for option in comparisons.values():
            policy = option["policy"]
            allocation = option["allocation_pct"]
            initial_pct = request.initial_etf_pct if allocation and request.initial_etf_pct is not None else allocation
            initial = (request.initial_eur * initial_pct / 100).quantize(Decimal("0.01"))
            amount = (request.amount_eur * allocation / 100).quantize(Decimal("0.01"))
            option["initial_etf_eur"] = _money(initial)
            payments = dict.fromkeys(payment_dates, amount)
            if request.initial_eur:
                payments[today] = initial
            cash = (request.amount_eur - amount) * count + request.initial_eur - initial
            instrument = policies.get(policy, pair[0])
            outcome = _run_window(
                days, prices[instrument.isin], dividends if policy.startswith("dist") else {},
                request, policy != "dist_cash", True, payments=payments,
            )
            account = cash + Decimal(str(outcome["account_net_eur"]))
            paid_out = Decimal(str(outcome["cash_distributed_eur"]))
            last_year = Decimal(str(outcome["last_year_cash_eur"]))
            costs = Decimal(str(outcome["trading_cost_eur"]))
            max_loss = ZERO
            curve = []
            infl_rate = float(request.inflation_pct) / 100.0
            for point in outcome["curve"]:
                day = date.fromisoformat(point["date"])
                cash_at_date = request.initial_eur - initial + (request.amount_eur - amount) * bisect_right(payment_dates, day)
                etf_paid = Decimal(str(point["paid_in_eur"]))
                max_loss = max(max_loss, etf_paid - Decimal(str(point["total_eur"])))
                avail_nom = Decimal(str(point["available_eur"])) + cash_at_date
                elapsed_yrs = max(0.0, (day - today).days / 365.25)
                defl = (1.0 + infl_rate) ** elapsed_yrs if infl_rate > 0 else 1.0
                avail_real = float(avail_nom) / defl
                curve.append({
                    "date": point["date"],
                    "paid_in_eur": _money(etf_paid + cash_at_date),
                    "available_eur": _money(avail_nom),
                    "available_real_eur": round(avail_real, 2),
                })
            final_elapsed_yrs = max(0.0, (days[-1] - today).days / 365.25)
            final_defl = (1.0 + infl_rate) ** final_elapsed_yrs if infl_rate > 0 else 1.0
            available_real_final = (
                curve[-1]["available_real_eur"] if curve else round(float(account) / final_defl, 2)
            )
            target_gap = max(ZERO, request.target_eur - account)
            option["scenarios"][scenario] = {
                "available_eur": _money(account),
                "available_real_eur": available_real_final,
                "income_last_year_eur": _money(last_year),
                "income_total_eur": _money(paid_out),
                "trading_cost_eur": _money(costs),
                "loss_eur": _money(max_loss),
                "target_gap_eur": _money(target_gap),
                "curve": curve,
                "meets_limits": (
                    target_gap == ZERO and max_loss <= request.max_loss_eur
                    and last_year >= request.income_needed_eur
                ),
            }
    for option in comparisons.values():
        option["meets_limits"] = all(result["meets_limits"] for result in option["scenarios"].values())

    # Bootstrap a blocchi su rendimenti mensili storici reali (per fasce P10/P50/P90)
    primary_inst = next((e for e in pair if e.income_policy == "acc"), pair[0])
    primary_policy_key = "acc" if "acc" in policies else next(iter(policies))
    bootstrap_by_alloc: dict[str, Any] = {}
    final_defl_years = max(0.0, (days[-1] - today).days / 365.25)
    if request.bootstrap_simulations > 0:
        # 0% ETF = sola liquidità certa (nessuna simulazione stocastica)
        cash_final = float(deposits)
        cash_defl = (1.0 + float(request.inflation_pct) / 100.0) ** final_defl_years if request.inflation_pct > ZERO else 1.0
        bootstrap_by_alloc["0"] = {
            "simulations": 0,
            "block_months": 0,
            "policy": "cash",
            "p10_net_eur": round(cash_final, 2),
            "p50_net_eur": round(cash_final, 2),
            "p90_net_eur": round(cash_final, 2),
            "p10_real_eur": round(cash_final / cash_defl, 2),
            "p50_real_eur": round(cash_final / cash_defl, 2),
            "p90_real_eur": round(cash_final / cash_defl, 2),
            "prob_reach_target_pct": 100.0 if cash_final + 1e-9 >= float(request.target_eur) else 0.0,
        }
        for pol_key, inst in policies.items():
            m_rets = _historical_monthly_returns(series[inst.isin], today)
            if len(m_rets) < 12:
                continue
            for share in ALLOCATIONS[1:]:
                init_pct = request.initial_etf_pct if request.initial_etf_pct is not None else Decimal(share)
                init_etf = (request.initial_eur * init_pct / 100).quantize(Decimal("0.01"))
                rate_etf = (request.amount_eur * Decimal(share) / 100).quantize(Decimal("0.01"))
                cash_reserve = (request.amount_eur - rate_etf) * count + request.initial_eur - init_etf
                bs = _run_block_bootstrap(
                    m_rets,
                    request=request,
                    today=today,
                    start=start,
                    payment_dates=payment_dates,
                    initial_etf_eur=init_etf,
                    amount_etf_eur=rate_etf,
                    cash_reserve_eur=cash_reserve,
                    start_price_eur=start_prices[inst.isin],
                    deflator_years=final_defl_years,
                    policy=pol_key,
                    annual_yield_pct=effective_yield_pct,
                    payouts_per_year=int(effective_payouts),
                    simulations=request.bootstrap_simulations,
                )
                if bs:
                    bootstrap_by_alloc[f"{share}-{pol_key}"] = bs
                    if pol_key == primary_policy_key:
                        bootstrap_by_alloc[str(share)] = bs

    # Sintesi vantaggio interesse composto & differimento fiscale (su 100% ETF)
    compounding_summary: dict[str, Any] = {"paid_in_eur": _money(deposits)}
    opt_acc = comparisons.get("100-acc")
    opt_dr = comparisons.get("100-dist_reinvest")
    opt_dc = comparisons.get("100-dist_cash")
    if opt_acc:
        acc_fin = opt_acc["scenarios"]["base"]["available_eur"]
        compounding_summary["acc_final_eur"] = acc_fin
        compounding_summary["acc_real_eur"] = opt_acc["scenarios"]["base"]["available_real_eur"]
        compounding_summary["acc_gain_eur"] = round(acc_fin - _money(deposits), 2)
    if opt_acc and opt_dr:
        dr_fin = opt_dr["scenarios"]["base"]["available_eur"]
        diff = round(opt_acc["scenarios"]["base"]["available_eur"] - dr_fin, 2)
        compounding_summary["acc_vs_dist_reinvest_eur"] = diff
        compounding_summary["acc_vs_dist_reinvest_pct"] = round((diff / dr_fin) * 100.0, 2) if dr_fin > 0 else 0.0
    if opt_dr and opt_dc:
        dc_tot = opt_dc["scenarios"]["base"]["available_eur"] + opt_dc["scenarios"]["base"]["income_total_eur"]
        compounding_summary["reinvest_vs_cash_eur"] = round(
            opt_dr["scenarios"]["base"]["available_eur"] - dc_tot, 2
        )

    return {
        "target_date": days[-1].isoformat(),
        "start": start.isoformat(),
        "contribution_count": count,
        "initial_date": today.isoformat() if request.initial_eur else None,
        "initial_eur": _money(request.initial_eur),
        "target_eur": _money(request.target_eur),
        "paid_in_eur": _money(deposits),
        "pair": pair_details(request.group, pair),
        "quote_date": quote_day.isoformat(),
        "quotes": {isin: _money(price) for isin, price in start_prices.items()},
        "quote_tickers": {etf.isin: series[etf.isin].ticker_used for etf in pair},
        "annual_return_pct": float(effective_return_pct),
        "raw_historical_return_pct": float(raw_hist_return_pct) if raw_hist_return_pct is not None else None,
        "annual_return_source": return_source,
        "inflation_pct": float(request.inflation_pct),
        "annual_yield_pct": float(effective_yield_pct),
        "payouts_per_year": int(effective_payouts),
        "yield_source": yield_source,
        "has_dist": any(instrument.income_policy == "dist" for instrument in pair),
        "shock_pct": float(request.shock_pct),
        "cash_only_gap_eur": _money(max(ZERO, request.target_eur - deposits)),
        "cash_only_rate_eur": _money((max(ZERO, request.target_eur - request.initial_eur) / count).quantize(
            Decimal("0.01"), rounding=ROUND_UP,
        )),
        "comparisons": list(comparisons.values()),
        "bootstrap": bootstrap_by_alloc,
        "compounding_summary": compounding_summary,
        "assumptions": [
            (
                f"La simulazione applica un rendimento totale annuo costante pari al {float(effective_return_pct):.2f}% ({return_source})."
                if request.shock_pct == ZERO
                else f"I tre scenari applicano un rendimento totale annuo costante pari al {float(effective_return_pct):.2f}% ({return_source}). "
                     "Lo stress iniziale cade all’inizio del mese successivo al versamento immediato, oppure a fine primo mese se parti con le sole rate. Lo stress finale cade alla liquidazione."
            ),
            "Le due classi partono dall’ultima chiusura comune. Il rendimento impostato include i costi del fondo e precede costi del broker e imposte personali. La liquidità ha rendimento nominale zero.",
            "Le rate entrano a inizio mese. Gli stacchi ipotetici sono sottratti alla quotazione a fine mese con la frequenza impostata. Il reinvestimento avviene al versamento successivo.",
            "Il versamento iniziale è simulato subito all’ultima chiusura comune disponibile, come operazione separata dalle rate. Lo spread e la commissione si applicano se vengono acquistate quote.",
            "Il capitale disponibile alla scadenza esclude i proventi prelevati. Per la perdita sui versamenti, si considera il massimo ammanco di fine mese, inclusi i proventi già incassati.",
            "Il fabbisogno annuo è verificato sugli ultimi dodici mesi. I proventi possono variare negli altri anni.",
            "Il test verifica solo gli scenari impostati. I risultati non sono probabilità, perdite massime possibili o indicazioni sul momento di ingresso.",
        ],
    }


def evaluate_plan_comparison(
    etf: ETFMetadata,
    series: ETFMarketSeries,
    request: PlanRequest,
    today: date,
    *,
    input_token: str | None = None,
) -> dict[str, Any]:
    """Valuta la proiezione futura di un ETF di confronto (es. da analisi manuale) con gli stessi parametri del piano."""
    raw_ticker = series.ticker_used or (etf.yahoo_tickers[0] if etf.yahoo_tickers else etf.isin)
    tok_clean = (input_token or "").strip().upper()
    if tok_clean and tok_clean != etf.isin.upper() and tok_clean.split(".")[0] != raw_ticker.upper().split(".")[0]:
        ticker = f"{tok_clean} ({raw_ticker})"
    else:
        ticker = raw_ticker
    base_info: dict[str, Any] = {
        "token": input_token or etf.isin,
        "isin": etf.isin,
        "ticker": ticker,
        "name": etf.name,
        "source": series.source,
    }
    valid_points = [
        p for p in series.points
        if p.obs_date < today and isfinite(p.raw_close_eur) and p.raw_close_eur > 0
        and isfinite(p.adj_close_eur) and p.adj_close_eur > 0
    ]
    if len(valid_points) < 2:
        return {**base_info, "income_policy": etf.income_policy, "error": series.error or "Serie storica in EUR non disponibile."}

    latest_pt = valid_points[-1]
    if (today - latest_pt.obs_date).days > 7:
        return {
            **base_info,
            "income_policy": etf.income_policy,
            "error": f"Ultima chiusura ({latest_pt.obs_date.isoformat()}) troppo distante per la proiezione.",
        }

    policy = etf.income_policy
    inferred = False
    if policy == "unknown":
        recent_divs = [dv for dv in series.dividends if dv.ex_date < today and dv.amount_eur > 0]
        if recent_divs:
            policy = "dist"
            inferred = True
        elif len(valid_points) >= 60:
            policy = "acc"
            inferred = True
        else:
            return {**base_info, "income_policy": policy, "error": "Politica dei proventi non verificata."}

    comp_etf = ETFMetadata(
        isin=etf.isin,
        name=etf.name,
        issuer=etf.issuer,
        asset_class=etf.asset_class,
        strategy=etf.strategy,
        area=etf.area,
        currency_hedged_eur=etf.currency_hedged_eur,
        listing_currency="EUR",
        income_policy=policy,
        domicile=etf.domicile,
        aum_eur_m=etf.aum_eur_m,
        ter_pct=etf.ter_pct,
        replication=etf.replication,
        exchanges=etf.exchanges,
        yahoo_tickers=[ticker],
        issuer_verified=True,
    )
    comp_series = {comp_etf.isin: series}
    try:
        effective_return_pct, _raw_hist, return_source = _resolve_plan_return_pct(
            (comp_etf,), comp_series, request, today
        )
    except ValueError as exc:
        return {**base_info, "income_policy": policy, "error": str(exc)}

    derived_yield_pct, derived_payouts, derived_yield_source = _derive_historical_yield_and_payouts(
        (comp_etf,), comp_series, today,
    )
    effective_yield_pct = request.annual_yield_pct if request.annual_yield_pct is not None else derived_yield_pct
    if effective_yield_pct is None:
        return {**base_info, "income_policy": policy, "error": derived_yield_source}
    effective_payouts = request.payouts_per_year if request.payouts_per_year is not None else derived_payouts

    month_code = _month(today) + 1
    year, month = divmod(month_code, 12)
    earliest = date(year, month + 1, 1)
    start = request.start_month or earliest
    payment_months = range(_month(start), _month(start) + request.months, request.frequency_months)
    payment_dates = [date(m // 12, m % 12 + 1, 1) for m in payment_months]
    count = len(payment_dates)
    start_prices = {comp_etf.isin: Decimal(str(latest_pt.raw_close_eur))}
    policies = pac_policies((comp_etf,))
    primary_policy = "acc" if policy == "acc" else "dist_reinvest"

    active_scenarios = SCENARIOS if request.shock_pct > ZERO else ("base",)
    scenario_paths = {
        sc: _paths(
            request, effective_return_pct, effective_yield_pct, effective_payouts,
            start_prices, (comp_etf,), today, start, sc,
        )
        for sc in active_scenarios
    }
    alloc_results: dict[str, dict[str, Any]] = {}
    for share in ALLOCATIONS[1:]:
        pol_map: dict[str, dict[str, Any]] = {}
        for pol_key in policies:
            initial_pct = request.initial_etf_pct if request.initial_etf_pct is not None else Decimal(share)
            initial = (request.initial_eur * initial_pct / 100).quantize(Decimal("0.01"))
            amount = (request.amount_eur * Decimal(share) / 100).quantize(Decimal("0.01"))
            payments = dict.fromkeys(payment_dates, amount)
            if request.initial_eur:
                payments[today] = initial
            cash = (request.amount_eur - amount) * count + request.initial_eur - initial

            base_account = ZERO
            base_curve: list[dict[str, Any]] = []
            worst_loss = ZERO
            worst_gap = ZERO
            min_last_year: Decimal | None = None
            all_meet = True

            for sc in active_scenarios:
                days, prices, dividends = scenario_paths[sc]
                outcome = _run_window(
                    days, prices[comp_etf.isin], dividends if pol_key.startswith("dist") else {},
                    request, pol_key != "dist_cash", True, payments=payments,
                )
                account = cash + Decimal(str(outcome["account_net_eur"]))
                last_year = Decimal(str(outcome["last_year_cash_eur"]))
                max_loss = ZERO
                curve = []
                for point in outcome["curve"]:
                    day = date.fromisoformat(point["date"])
                    cash_at_date = request.initial_eur - initial + (request.amount_eur - amount) * bisect_right(payment_dates, day)
                    etf_paid = Decimal(str(point["paid_in_eur"]))
                    max_loss = max(max_loss, etf_paid - Decimal(str(point["total_eur"])))
                    curve.append({
                        "date": point["date"],
                        "available_eur": _money(Decimal(str(point["available_eur"])) + cash_at_date),
                    })
                target_gap = max(ZERO, request.target_eur - account)
                if sc == "base":
                    base_account = account
                    base_curve = curve
                worst_loss = max(worst_loss, max_loss)
                worst_gap = max(worst_gap, target_gap)
                min_last_year = last_year if min_last_year is None else min(min_last_year, last_year)
                if not (target_gap == ZERO and max_loss <= request.max_loss_eur and last_year >= request.income_needed_eur):
                    all_meet = False

            pol_map[pol_key] = {
                "available_eur": _money(base_account),
                "income_last_year_eur": _money(min_last_year if min_last_year is not None else ZERO),
                "loss_eur": _money(worst_loss),
                "target_gap_eur": _money(worst_gap),
                "meets_limits": all_meet,
                "curve": base_curve,
            }
        alloc_results[str(share)] = pol_map

    return {
        **base_info,
        "income_policy": policy,
        "policy_inferred": inferred,
        "primary_policy": primary_policy,
        "quote_date": latest_pt.obs_date.isoformat(),
        "quote_eur": _money(Decimal(str(latest_pt.raw_close_eur))),
        "annual_return_pct": float(effective_return_pct),
        "annual_return_source": return_source,
        "annual_yield_pct": float(effective_yield_pct),
        "yield_source": (
            "Distribuzioni impostate manualmente"
            if request.annual_yield_pct is not None or request.payouts_per_year is not None
            else derived_yield_source
        ),
        "allocations": alloc_results,
    }


def simulate_basket_pac(
    etfs: list[ETFMetadata],
    series: dict[str, ETFMarketSeries],
    request: BasketPacRequest,
    today: date,
) -> dict[str, Any]:
    """Simula un PAC multi-ETF su un paniere diversificato (1–30 anni), confrontando:
    1. Ribilanciamento tramite nuove rate (cashflow): zero vendite e zero tasse anticipate;
    2. Ribilanciamento annuale tramite vendite: paga 26% (o 12,5% White List) sulle plusvalenze realizzate.
    Gestisce saldo di cassa per ordini sotto commissione e ritenute sui proventi per classi dist.
    """
    if len(etfs) < 2:
        raise ValueError("Servono almeno 2 ETF per simulare un PAC multi-ETF sul paniere.")

    n = len(etfs)
    n_dec = Decimal(n)
    half_spread = request.spread_bps / Decimal("20000")
    fee = request.commission_eur
    levy_rate_monthly = request.annual_levy_pct / Decimal("1200")
    infl_rate = float(request.inflation_pct) / 100.0

    # Deriva il rendimento annuo di ciascun ETF (manuale oppure storico 5Y con cap prudenziale; nessun dato inventato)
    monthly_growth: dict[str, Decimal] = {}
    tax_rates: dict[str, Decimal] = {}
    dist_schedules: dict[str, tuple[Decimal, int]] = {}  # isin -> (payout_yield_fraction, payout_step_months)
    etf_summaries: list[dict[str, Any]] = []
    for etf in etfs:
        s = series.get(etf.isin)
        if etf.income_policy not in {"acc", "dist"}:
            raise ValueError(f"Politica dei proventi non verificata per {etf.isin}.")
        if request.annual_return_pct is not None:
            ret_pct = request.annual_return_pct
            src = "Impostato manualmente"
        elif s and len(s.points) >= 2:
            ret_pct, src = _derive_historical_return_pct((etf,), {etf.isin: s}, today)
            if request.prudent_return_cap_pct is not None and ret_pct > request.prudent_return_cap_pct:
                src = f"Cap prudenziale {float(request.prudent_return_cap_pct):.2f}% (storico: {float(ret_pct):.2f}%)"
                ret_pct = request.prudent_return_cap_pct
        else:
            raise ValueError(
                f"Storico prezzi assente per {etf.isin}: imposta un rendimento annuo manuale o aggiorna i dati."
            )

        eff_tax = Decimal(str(round(effective_italian_tax_rate(etf), 4)))
        wl_pct, _ = estimate_white_list_pct(etf)
        tax_rates[etf.isin] = eff_tax
        monthly_growth[etf.isin] = (ONE + ret_pct / Decimal("100")) ** (ONE / Decimal("12"))

        yield_pct_out = 0.0
        if etf.income_policy == "dist":
            if s and len(s.points) >= 2:
                y_pct, payouts, _ = _derive_historical_yield_and_payouts((etf,), {etf.isin: s}, today)
                if y_pct is None:
                    raise ValueError(
                        f"Distribuzioni storiche non disponibili per {etf.isin} (classe dist): "
                        "impossibile stimare correttamente la ritenuta sui proventi."
                    )
                payout_step = max(1, 12 // payouts)
                dist_schedules[etf.isin] = (y_pct / Decimal(100 * payouts), payout_step)
                yield_pct_out = float(y_pct)
            else:
                raise ValueError(
                    f"Serie dividendi assente per {etf.isin} (classe dist): "
                    "impossibile modellare la fiscalità dei proventi nel PAC multi-ETF."
                )

        etf_summaries.append({
            "isin": etf.isin,
            "name": etf.name,
            "area": etf.area,
            "asset_class": etf.asset_class,
            "income_policy": etf.income_policy,
            "white_list_pct": round(wl_pct, 1),
            "effective_tax_rate_pct": round(float(eff_tax) * 100.0, 2),
            "annual_return_pct": float(ret_pct),
            "annual_yield_pct": yield_pct_out,
            "return_source": src,
        })

    isins = [e.isin for e in etfs]
    start_month_code = _month(today) + 1

    def _run_mode(mode: Literal["cashflow", "annual_sell"]) -> dict[str, Any]:
        vals = {i: ZERO for i in isins}
        basis = {i: ZERO for i in isins}
        cash = ZERO
        paid_in = ZERO
        rebalance_tax = ZERO
        distribution_tax = ZERO
        trading_costs = ZERO
        levy_acc = ZERO
        uncomp_losses = ZERO
        curve: list[dict[str, Any]] = []

        def _buy(isin_key: str, gross_budget: Decimal) -> Decimal:
            nonlocal cash, trading_costs
            if gross_budget <= fee or gross_budget <= ZERO:
                return ZERO
            net_after_fee = gross_budget - fee
            spread_cost = net_after_fee * half_spread
            invested = net_after_fee - spread_cost
            if invested <= ZERO:
                return ZERO
            vals[isin_key] += invested
            basis[isin_key] += gross_budget
            cash -= gross_budget
            trading_costs += fee + spread_cost
            return gross_budget

        # Versamento iniziale equamente ripartito (l'eventuale eccedenza sotto commissione resta in cassa)
        if request.initial_eur > ZERO:
            paid_in += request.initial_eur
            cash += request.initial_eur
            per_etf = cash / n_dec
            for i in isins:
                _buy(i, per_etf)

        for m_idx in range(request.months):
            m_code = start_month_code + m_idx
            yr, mo = divmod(m_code, 12)
            obs_d = date(yr, mo + 1, monthrange(yr, mo + 1)[1])

            # 1. Rata periodica (si somma all'eventuale cassa residua da rate precedenti o cedole nette)
            if m_idx % request.frequency_months == 0:
                paid_in += request.amount_eur
                cash += request.amount_eur
                deploy_budget = cash
                if mode == "cashflow":
                    tot_after = sum(vals.values(), ZERO) + deploy_budget
                    target_each = tot_after / n_dec
                    deficits = {i: max(ZERO, target_each - vals[i]) for i in isins}
                    tot_def = sum(deficits.values(), ZERO)
                    if tot_def > ZERO:
                        allocs = {i: deploy_budget * (deficits[i] / tot_def) for i in isins if deficits[i] > ZERO}
                    else:
                        allocs = {i: deploy_budget / n_dec for i in isins}
                    for i, amt in allocs.items():
                        _buy(i, amt)
                else:
                    per_etf = deploy_budget / n_dec
                    for i in isins:
                        _buy(i, per_etf)

            # 2. Crescita mensile, bollo mensile pro-rata ed eventuali stacchi dist (reinvestiti in cassa al netto)
            for i in isins:
                vals[i] *= monthly_growth[i]
                levy_acc += vals[i] * levy_rate_monthly
                sched = dist_schedules.get(i)
                if sched and vals[i] > ZERO and (m_idx + 1) % sched[1] == 0:
                    y_frac, _ = sched
                    gross_div = vals[i] * y_frac
                    vals[i] = max(ZERO, vals[i] - gross_div)
                    tax_div = gross_div * tax_rates[i]
                    distribution_tax += tax_div
                    cash += gross_div - tax_div

            # 3. Ribilanciamento annuale tramite vendite (solo in modalità annual_sell)
            if mode == "annual_sell" and (m_idx + 1) % 12 == 0 and (m_idx + 1) < request.months:
                tot_pre = sum(vals.values(), ZERO) + cash
                target_each = tot_pre / n_dec
                for i in isins:
                    if vals[i] > target_each and vals[i] > ZERO:
                        sell_amt = vals[i] - target_each
                        sell_cost = fee + sell_amt * half_spread
                        if sell_amt <= sell_cost:
                            continue
                        frac = sell_amt / vals[i]
                        sold_basis = basis[i] * frac
                        realized = (sell_amt - sell_cost) - sold_basis
                        tax = realized * tax_rates[i] if realized > ZERO else ZERO
                        if realized < ZERO:
                            uncomp_losses += abs(realized)
                        rebalance_tax += tax
                        trading_costs += sell_cost
                        vals[i] -= sell_amt
                        basis[i] -= sold_basis
                        cash += max(ZERO, sell_amt - tax - sell_cost)
                deficits = {i: max(ZERO, target_each - vals[i]) for i in isins}
                tot_def = sum(deficits.values(), ZERO)
                if cash > ZERO and tot_def > ZERO:
                    deploy_cash = cash
                    for i in isins:
                        if deficits[i] > ZERO:
                            _buy(i, deploy_cash * (deficits[i] / tot_def))

            # 4. Valore netto liquidabile a fine mese (inclusa cassa residua, no-offset minusvalenze ETF)
            exit_fees = ZERO
            latent_tax = ZERO
            gross_tot = ZERO
            for i in isins:
                if vals[i] <= ZERO:
                    continue
                gross_tot += vals[i]
                liq_i = max(ZERO, vals[i] * (ONE - half_spread) - fee)
                exit_fees += vals[i] - liq_i
                gain_i = max(ZERO, liq_i - basis[i])
                latent_tax += gain_i * tax_rates[i]
            net_val = max(ZERO, gross_tot - exit_fees - latent_tax - levy_acc) + cash
            elapsed_yrs = max(0.0, (obs_d - today).days / 365.25)
            defl = (1.0 + infl_rate) ** elapsed_yrs if infl_rate > 0 else 1.0
            curve.append({
                "date": obs_d.isoformat(),
                "paid_in_eur": _money(paid_in),
                "net_eur": _money(net_val),
                "real_eur": round(float(net_val) / defl, 2),
            })

        # Calcola costi di uscita finali coerenti con l'ultima liquidazione
        final_exit_fees = ZERO
        for i in isins:
            if vals[i] > ZERO:
                liq_i = max(ZERO, vals[i] * (ONE - half_spread) - fee)
                final_exit_fees += vals[i] - liq_i

        last = curve[-1]
        return {
            "paid_in_eur": last["paid_in_eur"],
            "final_net_eur": last["net_eur"],
            "final_real_eur": last["real_eur"],
            "cash_residual_eur": _money(cash),
            "distribution_tax_paid_eur": _money(distribution_tax),
            "rebalance_tax_paid_eur": _money(rebalance_tax),
            "annual_levy_eur": _money(levy_acc),
            "trading_cost_eur": _money(trading_costs + final_exit_fees),
            "uncompensated_losses_eur": _money(uncomp_losses),
            "curve": curve,
        }

    cf = _run_mode("cashflow")
    sell = _run_mode("annual_sell")
    advantage = round(cf["final_net_eur"] - sell["final_net_eur"], 2)
    return {
        "etfs": etf_summaries,
        "months": request.months,
        "inflation_pct": float(request.inflation_pct),
        "paid_in_eur": cf["paid_in_eur"],
        "cashflow_rebalance": cf,
        "annual_sell_rebalance": sell,
        "cashflow_advantage_eur": advantage,
        "rebalance_tax_saved_eur": sell["rebalance_tax_paid_eur"],
        "assumptions": [
            "Confronto su paniere multi-ETF a pesi target uguali (1/N) con aliquota italiana effettiva per singolo ETF (26% o 12,5% quota White List) e divieto di compensazione minusvalenze ETF.",
            "Le quote sotto soglia commissione restano nel saldo di cassa e vengono investite non appena sufficienti, senza dispersione di capitale.",
            "Per eventuali ETF a distribuzione, i proventi stimati dallo storico vengono sottratti al capitale, tassati alla fonte e accreditati netti in cassa per il reinvestimento.",
            "Ribilanciamento da flussi (cashflow): ogni nuova rata acquista gli ETF più sottopeso rispetto al target, evitando vendite e differendo l'imposta sulle plusvalenze.",
            "Ribilanciamento annuale tramite vendite: ogni 12 mesi vende gli ETF sovrappesati (pagando l'imposta sulle plusvalenze realizzate) per riallineare i pesi.",
            f"Potere d'acquisto reale deflazionato al {float(request.inflation_pct):.2f}% annuo sulle date effettive.",
        ],
    }


