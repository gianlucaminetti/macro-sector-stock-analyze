from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_DOWN
from itertools import pairwise
from math import isfinite
import re
from statistics import median
from typing import Any

from pydantic import BaseModel, Field

from app.etf_scouting.config import load_etf_universe
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata

ZERO = Decimal("0")
ONE = Decimal("1")


class PacRequest(BaseModel):
    group: str = Field(min_length=1, max_length=80)
    report_id: str | None = Field(default=None, max_length=64)
    initial_eur: Decimal = Field(default=ZERO, ge=0, le=100_000_000, decimal_places=2)
    amount_eur: Decimal = Field(gt=0, le=1_000_000, decimal_places=2)
    months: int = Field(default=36, ge=12, le=120)
    frequency_months: int = Field(default=1, ge=1, le=12)
    start_month: date | None = None
    fractional: bool = False
    commission_eur: Decimal = Field(default=Decimal("1"), ge=0, le=1000, decimal_places=2)
    spread_bps: Decimal = Field(default=Decimal("10"), ge=0, le=500)
    distribution_tax_pct: Decimal = Field(default=Decimal("26"), ge=0, le=100)
    gain_tax_pct: Decimal = Field(default=Decimal("26"), ge=0, le=100)
    annual_levy_pct: Decimal = Field(default=Decimal("0.20"), ge=0, le=5)
    compare_tickers: list[str] = Field(default_factory=list, max_length=6)


_PAIR_STRIP_RE = re.compile(
    r"\b(?:ucits|etf|acc(?:umulating|umulation)?|dist(?:ributing|ribution)?|dis|inc(?:ome)?|cap(?:italisation|italization)?|"
    r"1c|1d|2c|2d|3c|3d|eur|usd|gbp|chf|dr|plc|icav|s\.?a\.?|c|d)\b",
    re.IGNORECASE,
)


def _normalize_pair_base_name(name: str) -> str:
    cleaned = _PAIR_STRIP_RE.sub(" ", name)
    cleaned = re.sub(r"[^a-zA-Z0-9]+", " ", cleaned).strip().lower()
    return cleaned


def load_pac_pairs(universe: list[ETFMetadata] | None = None) -> dict[str, tuple[ETFMetadata, ETFMetadata]]:
    if universe is None:
        universe, _ = load_etf_universe()
    grouped: dict[str, list[ETFMetadata]] = defaultdict(list)
    used_isins: set[str] = set()
    for etf in universe:
        if etf.pac_group and etf.issuer_verified:
            grouped[etf.pac_group].append(etf)
    pairs: dict[str, tuple[ETFMetadata, ETFMetadata]] = {}
    for group, classes in grouped.items():
        if len(classes) != 2 or {item.income_policy for item in classes} != {"acc", "dist"}:
            continue
        acc, dist = sorted(classes, key=lambda item: item.income_policy)
        if (
            acc.benchmark_name and acc.benchmark_name == dist.benchmark_name
            and acc.issuer == dist.issuer and acc.replication == dist.replication
            and acc.currency_hedged_eur == dist.currency_hedged_eur
            and all(item.listing_currency == "EUR" and pac_tickers(item) for item in classes)
        ):
            pairs[group] = (acc, dist)
            used_isins.update({acc.isin, dist.isin})

    # Scoperta automatica coppie Acc/Dist su profili verificati (Xetra + catalogo)
    auto_buckets: dict[tuple[str, str, str, bool, str], list[ETFMetadata]] = defaultdict(list)
    for etf in universe:
        if (
            etf.isin in used_isins
            or etf.income_policy not in {"acc", "dist"}
            or not (etf.issuer_verified or etf.profile_verified)
            or etf.listing_currency != "EUR"
            or not pac_tickers(etf)
            or not etf.issuer
            or etf.issuer == "n.d."
        ):
            continue
        base_name = _normalize_pair_base_name(etf.benchmark_name or etf.name)
        if len(base_name) < 8:
            continue
        key = (
            etf.issuer.strip().casefold(),
            base_name,
            (etf.replication or "unknown").casefold(),
            bool(etf.currency_hedged_eur),
            (etf.asset_class or "equity").casefold(),
        )
        auto_buckets[key].append(etf)

    for classes in auto_buckets.values():
        accs = [c for c in classes if c.income_policy == "acc"]
        dists = [c for c in classes if c.income_policy == "dist"]
        if len(accs) == 1 and len(dists) == 1:
            acc, dist = accs[0], dists[0]
            group_id = f"auto-{acc.isin.lower()}-{dist.isin.lower()}"
            pairs[group_id] = (acc, dist)
    return pairs


PAC_EXCHANGES = {
    ".DE": {"GER", "XETRA"}, ".MI": {"MIL", "XMIL"}, ".AS": {"AMS", "XAMS"}, ".PA": {"PAR", "XPAR"},
}


def pac_tickers(etf: ETFMetadata) -> list[str]:
    if etf.income_policy not in {"acc", "dist"}:
        return []
    if not etf.issuer_verified:
        # Cross-checked profiles certify only the matched Xetra listing.
        if not etf.profile_verified or etf.listing_currency != "EUR" or "Xetra" not in etf.exchanges:
            return []
        return [ticker for ticker in etf.yahoo_tickers if ticker.endswith(".DE")]
    return [ticker for ticker in etf.yahoo_tickers if ticker[-3:] in PAC_EXCHANGES]


def pac_series_for(etf: ETFMetadata, series: dict[str, ETFMarketSeries]) -> ETFMarketSeries:
    item = series.get(etf.isin)
    if (
        not item or item.ticker_used not in pac_tickers(etf) or item.original_currency != "EUR"
        or item.exchange_used not in PAC_EXCHANGES[item.ticker_used[-3:]] or not item.points
    ):
        raise ValueError(f"Quotazione in euro non verificabile per {etf.isin}.")
    return item


def pac_policies(instruments: tuple[ETFMetadata, ...]) -> dict[str, ETFMetadata]:
    policies = {}
    for instrument in instruments:
        if instrument.income_policy == "acc":
            policies["acc"] = instrument
        elif instrument.income_policy == "dist":
            policies["dist_reinvest"] = policies["dist_cash"] = instrument
    return policies


def _clean_display_name(name: str) -> str:
    cleaned = re.sub(
        r"\s*[-–(]?\s*\b(?:acc(?:umulating|umulation)?|dist(?:ributing|ribution)?|dis|inc(?:ome)?|cap(?:italisation|italization)?)\b\s*\)?$",
        "",
        name.strip(),
        flags=re.IGNORECASE,
    )
    return cleaned.strip(" -–(") or name.strip()


def pair_details(group: str, pair: tuple[ETFMetadata, ...]) -> dict[str, Any]:
    first = pair[0]
    if len(pair) == 2:
        bm_values = [(e.benchmark_name or "").strip() for e in pair]
        if all(bm_values) and len({bm.casefold() for bm in bm_values}) == 1:
            base = f"{first.issuer} · {bm_values[0]}"
            pair_basis = "benchmark_verified"
        else:
            clean_name = _clean_display_name(first.name)
            issuer_prefix = "" if first.issuer.casefold() in clean_name.casefold() else f"{first.issuer} · "
            base = f"{issuer_prefix}{clean_name}"
            pair_basis = "name_matched"
        tag = "indice verificato" if pair_basis == "benchmark_verified" else "abbinata per nome"
        label = f"{base} (Acc / Dist · {pair[0].isin} / {pair[1].isin} · {tag})"
    else:
        pair_basis = "single"
        label = first.name
    return {
        "group": group,
        "label": label,
        "pair_basis": pair_basis,
        "benchmark": first.benchmark_name if (pair_basis == "benchmark_verified" or len(pair) == 1) else None,
        "hedged_eur": first.currency_hedged_eur,
        "classes": [
            {
                "isin": etf.isin,
                "name": etf.name,
                "income_policy": etf.income_policy,
                "ter_pct": etf.ter_pct,
                "source_url": etf.source_url,
                "ticker": pac_tickers(etf)[0],
            }
            for etf in pair
        ],
    }


def _money(amount: Decimal) -> float:
    return float(round(amount, 2))


def _month(day: date) -> int:
    return day.year * 12 + day.month - 1


def _validate_total_return(series: ETFMarketSeries, points: list[PricePoint]) -> None:
    if (
        series.has_incomplete_adj_close
        or any("close grezzo" in warning for warning in series.warnings)
        or any(not isfinite(p.adj_close_eur) or p.adj_close_eur <= 0 for p in points)
    ):
        raise ValueError("Serie total return non verificabile.")


def _historical_payments(days: list[date], request: PacRequest) -> dict[date, Decimal]:
    by_month: dict[int, date] = {}
    for day in days:
        by_month.setdefault(_month(day), day)
    first_month = _month(days[0])
    months = range(first_month, first_month + request.months)
    if any(month not in by_month for month in months):
        raise ValueError("Storico incompleto: manca almeno un mese della finestra PAC.")
    payments = {
        by_month[month]: request.amount_eur
        for month in range(first_month, first_month + request.months, request.frequency_months)
    }
    payments[days[0]] += request.initial_eur
    return payments


def _validate_distributions(
    series: ETFMarketSeries, start: date, end: date, distributing: bool, max_gap_days: int | None = None,
) -> dict[date, Decimal]:
    events: dict[date, Decimal] = defaultdict(Decimal)
    dates = {point.obs_date for point in series.points}
    for event in series.dividends:
        if start < event.ex_date <= end:
            if event.ex_date not in dates or not isfinite(event.amount_eur) or event.amount_eur <= 0:
                raise ValueError("Evento dividendo senza un prezzo valido nella stessa seduta.")
            events[event.ex_date] += Decimal(str(event.amount_eur))

    anchors = [start, *sorted(events), end]
    if max_gap_days and any((b - a).days > max_gap_days for a, b in pairwise(anchors)):
        raise ValueError("Copertura dei dividendi insufficiente nel periodo comune.")
    if distributing and not events:
        raise ValueError("Dividendi della classe a distribuzione assenti nella finestra.")
    if not distributing and events:
        raise ValueError("La fonte riporta distribuzioni per la classe ad accumulazione.")

    points = [p for p in series.points if start <= p.obs_date <= end]
    for previous, current in pairwise(points):
        adjustment = (current.adj_close_eur / current.raw_close_eur) / (
            previous.adj_close_eur / previous.raw_close_eur
        )
        implied = previous.raw_close_eur * (1 - 1 / adjustment)
        recorded = float(events.get(current.obs_date, ZERO))
        if abs(implied - recorded) > max(0.005, 0.00015 * previous.raw_close_eur):
            raise ValueError("Dividendi e prezzi rettificati non si riconciliano nel periodo selezionato.")
    return events


def _run_window(
    days: list[date],
    prices: dict[date, Decimal],
    events: dict[date, Decimal],
    request: PacRequest,
    reinvest: bool,
    keep_curve: bool,
    *,
    payments: dict[date, Decimal],
) -> dict[str, Any]:
    cash = shares = basis = contributions = paid_out = net_dividends = last_year_cash = ZERO
    dividend_tax = levy = trade_cost = ZERO
    fee = request.commission_eur
    half_spread = request.spread_bps / 20_000
    gain_rate = request.gain_tax_pct / 100
    income_rate = request.distribution_tax_pct / 100
    levy_rate = request.annual_levy_pct / 100
    previous_day = days[0]
    last_year_start = _month(days[-1]) - 11
    curve = []

    for i, day in enumerate(days):
        price = prices[day]
        levy += shares * prices[previous_day] * levy_rate * (day - previous_day).days / 365
        gross_div = shares * events.get(day, ZERO)
        withholding = gross_div * income_rate
        net_div = gross_div - withholding
        dividend_tax += withholding
        net_dividends += net_div
        if reinvest:
            cash += net_div
        else:
            paid_out += net_div
            if _month(day) >= last_year_start:
                last_year_cash += net_div

        payment = payments.get(day, ZERO)
        if payment > ZERO:
            contributions += payment
            cash += payment
            ask = price * (ONE + half_spread)
            precision = Decimal("0.00000001") if request.fractional else ONE
            quantity = (max(ZERO, cash - fee) / ask).quantize(precision, rounding=ROUND_DOWN)
            if quantity > ZERO:
                spent = quantity * ask + fee
                shares += quantity
                cash -= spent
                basis += spent
                trade_cost += fee + quantity * (ask - price)

        month_end = i == len(days) - 1 or _month(days[i + 1]) != _month(day)
        if month_end:
            bid = price * (ONE - half_spread)
            liquidation = max(ZERO, shares * bid - fee)
            gain_tax = max(ZERO, liquidation - basis) * gain_rate
            account = cash + liquidation - gain_tax - levy
            if keep_curve:
                curve.append({
                    "date": day.isoformat(), "paid_in_eur": _money(contributions),
                    "available_eur": _money(account), "total_eur": _money(account + paid_out),
                })
        previous_day = day

    exit_cost = shares * price - liquidation
    return {
        "paid_in_eur": _money(contributions),
        "account_net_eur": _money(account),
        "cash_distributed_eur": _money(paid_out),
        "last_year_cash_eur": _money(last_year_cash),
        "total_net_eur": _money(account + paid_out),
        "cash_residual_eur": _money(cash),
        "net_dividends_eur": _money(net_dividends),
        "dividend_tax_eur": _money(dividend_tax),
        "exit_gain_tax_eur": _money(gain_tax),
        "annual_levy_eur": _money(levy),
        "trading_cost_eur": _money(trade_cost + exit_cost),
        "curve": curve,
    }


def compare_pac(
    pair: tuple[ETFMetadata, ...], series: dict[str, ETFMarketSeries], request: PacRequest, today: date
) -> dict[str, Any]:
    date_limit = today.replace(day=1)
    price_maps = {}
    for etf in pair:
        item = pac_series_for(etf, series)
        _validate_total_return(item, item.points)
        if any(not isfinite(p.raw_close_eur) or p.raw_close_eur <= 0 for p in item.points):
            raise ValueError(f"Prezzi di negoziazione in euro non verificabili per {etf.isin}.")
        price_maps[etf.isin] = {
            p.obs_date: Decimal(str(p.raw_close_eur)) for p in item.points if p.obs_date < date_limit
        }
    calendars = [set(prices) for prices in price_maps.values()]
    common = sorted(set.intersection(*calendars))
    by_month: dict[int, list[date]] = defaultdict(list)
    for day in common:
        by_month[_month(day)].append(day)
    if not common:
        raise ValueError("Quotazioni storiche sufficienti non disponibili.")
    same_venue = len({series[etf.isin].exchange_used for etf in pair}) == 1
    incomplete_months = {
        _month(day)
        for day in set.union(*calendars) - set(common)
        if common[0] <= day <= common[-1]
    } if same_venue else set()
    earliest, latest = _month(common[0]), _month(date_limit) - 1
    windows: dict[int, list[date]] = {}
    for start in range(earliest, latest - request.months + 2):
        end = start + request.months
        if any(month not in by_month or month in incomplete_months for month in range(start, end)):
            continue
        days = [day for month in range(start, end) for day in by_month[month]]
        next_month = date(end // 12, end % 12 + 1, 1)
        if days[0].day > 7 or (next_month - days[-1]).days > 7:
            continue
        if any((b - a).days > 7 for a, b in pairwise(days)):
            continue
        windows[start] = days

    requested = _month(request.start_month) if request.start_month else None
    if not windows or (requested is not None and requested not in windows):
        raise ValueError(
            f"Storico insufficiente per la durata e il mese richiesti. Le quotazioni utilizzabili vanno "
            f"dal {common[0].isoformat()} al {common[-1].isoformat()}. Scegli una durata o un mese iniziale diversi."
        )
    valid_windows = {}
    invalid_windows: dict[int, str] = {}
    for month, days in windows.items():
        events = {}
        try:
            for etf in pair:
                item = series[etf.isin]
                if any(days[0] <= day <= days[-1] for day in item.split_dates):
                    raise ValueError(f"Frazionamento delle quote nella finestra per {etf.isin}.")
                distributions = _validate_distributions(
                    item, days[0], days[-1], distributing=etf.income_policy == "dist",
                    max_gap_days=145 if (etf.income_policy == "dist" and etf.issuer == "Vanguard") else None,
                )
                aligned: dict[date, Decimal] = defaultdict(Decimal)
                for day, amount in distributions.items():
                    aligned[days[bisect_left(days, day)]] += amount
                events[etf.isin] = aligned
        except ValueError as exc:
            invalid_windows[month] = str(exc)
            continue
        valid_windows[month] = (days, events, _historical_payments(days, request))
    selected = requested if requested is not None else max(windows)
    if selected not in valid_windows:
        raise ValueError(invalid_windows[selected])
    first = next(iter(valid_windows.values()))[0][0]
    last = next(reversed(valid_windows.values()))[0][-1]
    scenarios = {}
    selected_index = list(valid_windows).index(selected)
    for key, etf in pac_policies(pair).items():
        outcomes = [
            _run_window(
                days, price_maps[etf.isin], events[etf.isin], request, key != "dist_cash",
                start == selected, payments=payments,
            )
            for start, (days, events, payments) in valid_windows.items()
        ]
        current = outcomes[selected_index]
        totals = [outcome["total_net_eur"] for outcome in outcomes]
        current["historical_windows"] = len(totals)
        current["worst_net_eur"] = min(totals)
        current["median_net_eur"] = round(median(totals), 2)
        current["below_contributions_count"] = sum(
            outcome["total_net_eur"] < outcome["paid_in_eur"] for outcome in outcomes
        )
        scenarios[key] = current
    compounding_summary: dict[str, Any] = {}
    primary_key = "acc" if "acc" in scenarios else ("dist_reinvest" if "dist_reinvest" in scenarios else next(iter(scenarios)))
    prim = scenarios[primary_key]
    compounding_summary["paid_in_eur"] = prim["paid_in_eur"]
    compounding_summary["primary_policy"] = primary_key
    compounding_summary["primary_total_net_eur"] = prim["total_net_eur"]
    compounding_summary["net_gain_eur"] = round(prim["total_net_eur"] - prim["paid_in_eur"], 2)
    compounding_summary["net_gain_pct"] = (
        round((prim["total_net_eur"] / prim["paid_in_eur"] - 1.0) * 100.0, 2)
        if prim["paid_in_eur"] > 0
        else 0.0
    )
    if "acc" in scenarios and "dist_reinvest" in scenarios:
        diff_acc = round(scenarios["acc"]["total_net_eur"] - scenarios["dist_reinvest"]["total_net_eur"], 2)
        compounding_summary["acc_vs_dist_reinvest_eur"] = diff_acc
        compounding_summary["acc_vs_dist_reinvest_pct"] = (
            round((diff_acc / scenarios["dist_reinvest"]["total_net_eur"]) * 100.0, 2)
            if scenarios["dist_reinvest"]["total_net_eur"] > 0
            else 0.0
        )
    if "dist_reinvest" in scenarios and "dist_cash" in scenarios:
        compounding_summary["reinvest_vs_cash_eur"] = round(
            scenarios["dist_reinvest"]["total_net_eur"] - scenarios["dist_cash"]["total_net_eur"], 2
        )

    return {
        "pair": pair_details(request.group, pair),
        "inputs": request.model_dump(mode="json"),
        "start": windows[selected][0].isoformat(),
        "end": windows[selected][-1].isoformat(),
        "coverage": {"start": first.isoformat(), "end": last.isoformat(), "rejected_windows": len(invalid_windows)},
        "data": {
            isin: {"source": item.source, "ticker": item.ticker_used, "fetched_at": item.fetched_at}
            for isin, item in series.items()
        },
        "scenarios": scenarios,
        "compounding_summary": compounding_summary,
        "assumptions": [
            "Versamento iniziale e prima rata alla prima seduta comune, con un unico acquisto. Rate successive alla chiusura della prima seduta comune del mese previsto. Liquidazione all’ultima chiusura del periodo.",
            "Dividendi accreditati alla data ex come approssimazione. Il reinvestimento avviene al successivo acquisto programmato.",
            *(["Per quotazioni su borse diverse si usano le sedute comuni. Uno stacco in un giorno non comune viene registrato alla prima seduta comune successiva."] if not same_venue else []),
            "Spread totale imputato per metà all’acquisto e per metà alla vendita. La commissione si applica a ogni ordine eseguito, inclusa la liquidazione. I costi correnti del fondo sono già riflessi nei prezzi storici.",
            "Le quote frazionarie sono calcolate fino a otto decimali. L’opzione richiede il supporto del broker per la quotazione selezionata.",
            "Fiscalità parametrica. Il prelievo annuo è stimato sul valore investito giorno per giorno e sottratto a liquidazione. I proventi prelevati restano a valore nominale.",
            "Le finestre storiche mensili si sovrappongono. La frequenza sotto i versamenti descrive il campione storico e non stima una probabilità futura.",
        ],
    }


def simulate_pac_comparison(
    etf: ETFMetadata,
    series: ETFMarketSeries,
    request: PacRequest,
    window_start: date,
    window_end: date,
    *,
    input_token: str | None = None,
) -> dict[str, Any]:
    """Simula un ETF di confronto (es. da analisi manuale) sulla stessa finestra storica [window_start, window_end]."""
    label = etf.name
    ticker = series.ticker_used or (etf.yahoo_tickers[0] if etf.yahoo_tickers else etf.isin)
    base_info: dict[str, Any] = {
        "token": input_token or etf.isin,
        "isin": etf.isin,
        "ticker": ticker,
        "name": label,
        "source": series.source,
        "fetched_at": series.fetched_at,
    }
    if len(series.points) < 2:
        return {**base_info, "income_policy": etf.income_policy, "error": series.error or "Serie storica in EUR non disponibile."}

    if any(window_start <= day <= window_end for day in series.split_dates):
        return {**base_info, "income_policy": etf.income_policy, "error": "Serie con frazionamento (split) nel periodo selezionato."}

    in_window = [p for p in series.points if window_start <= p.obs_date <= window_end]
    if len(in_window) < 2 or (in_window[0].obs_date - window_start).days > 7 or (window_end - in_window[-1].obs_date).days > 7:
        return {
            **base_info,
            "income_policy": etf.income_policy,
            "error": (
                f"Storico disponibile ({series.start_date.isoformat()} → {series.end_date.isoformat()}) "
                f"non copre l’intera finestra {window_start.isoformat()} → {window_end.isoformat()}."
            ),
        }

    days = [p.obs_date for p in in_window]
    policy = etf.income_policy
    try:
        if _month(days[0]) != _month(window_start) or _month(days[-1]) != _month(window_end):
            raise ValueError("Storico incompleto: i mesi iniziale e finale devono coincidere con il PAC principale.")
        payments = _historical_payments(days, request)
        if any((b - a).days > 7 for a, b in pairwise(days)):
            raise ValueError("Storico incompleto: interruzione superiore a sette giorni.")
        _validate_total_return(series, in_window)
        if any(not isfinite(p.raw_close_eur) or p.raw_close_eur <= 0 for p in in_window):
            raise ValueError("Prezzi di negoziazione in euro non verificabili.")
        inferred = policy == "unknown" and any(days[0] < dv.ex_date <= days[-1] for dv in series.dividends)
        if inferred:
            policy = "dist"
        if policy == "unknown":
            raise ValueError("Politica dei proventi non verificata.")
        raw_events = _validate_distributions(series, days[0], days[-1], distributing=policy == "dist")
    except ValueError as exc:
        return {**base_info, "income_policy": policy, "error": str(exc)}
    prices = {p.obs_date: Decimal(str(p.raw_close_eur)) for p in in_window}

    if policy == "acc":
        outcome = _run_window(days, prices, {}, request, reinvest=True, keep_curve=True, payments=payments)
        scenarios = {"acc": outcome}
        primary_key = "acc"
    else:
        scenarios = {
            "dist_reinvest": _run_window(days, prices, raw_events, request, reinvest=True, keep_curve=True, payments=payments),
            "dist_cash": _run_window(days, prices, raw_events, request, reinvest=False, keep_curve=True, payments=payments),
        }
        primary_key = "dist_reinvest"

    return {
        **base_info,
        "income_policy": policy,
        "policy_inferred": inferred,
        "start": days[0].isoformat(),
        "end": days[-1].isoformat(),
        "primary_scenario": primary_key,
        "scenarios": scenarios,
    }

