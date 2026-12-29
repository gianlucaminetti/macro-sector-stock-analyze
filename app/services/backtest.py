from math import sqrt
from statistics import mean, pstdev

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnalysisSnapshot


def performance_metrics(returns: list[float], periods_per_year: int = 12) -> dict[str, float | None]:
    if not returns:
        return {"total_return": None, "annualized_volatility": None, "max_drawdown": None, "hit_rate": None}
    wealth, peak, max_drawdown = 1.0, 1.0, 0.0
    for value in returns:
        wealth *= 1 + value
        peak = max(peak, wealth)
        max_drawdown = min(max_drawdown, wealth / peak - 1)
    return {
        "total_return": round(wealth - 1, 6),
        "annualized_volatility": round(pstdev(returns) * sqrt(periods_per_year), 6),
        "max_drawdown": round(max_drawdown, 6),
        "hit_rate": round(mean(value > 0 for value in returns), 6),
    }


def _insufficient(reason: str, snapshot_count: int = 0, history_days: int = 0) -> dict:
    return {
        "status": "evidenza insufficiente",
        "executed": False,
        "reason": reason,
        "snapshot_count": snapshot_count,
        "history_days": history_days,
        "bias_controls": {
            "look_ahead": "controllato usando raccomandazioni e prezzi salvati nello snapshot iniziale",
            "survivorship": "nessun titolo privo di prezzo finale viene escluso silenziosamente",
            "delistings": "il calcolo si arresta se manca un prezzo finale o un delisting return",
        },
        "required_data": [
            "universo titoli storico point-in-time",
            "prezzi total return",
            "delisting returns",
            "fondamentali con data di pubblicazione",
            "benchmark settoriali e generali",
        ],
    }


def _naive(value):
    return value.replace(tzinfo=None) if value.tzinfo else value


def backtest_status(db: Session | None = None, minimum_history_days: int = 30) -> dict:
    if db is None:
        return _insufficient(
            "Il dataset corrente non contiene ancora snapshot point-in-time reali sufficienti."
        )
    snapshots = list(
        db.scalars(
            select(AnalysisSnapshot)
            .where(AnalysisSnapshot.mode != "demo")
            .order_by(AnalysisSnapshot.created_at.asc())
        )
    )
    if len(snapshots) < 2:
        return _insufficient(
            "Servono almeno due snapshot reali per misurare una performance.", len(snapshots), 0
        )
    history_days = (_naive(snapshots[-1].created_at) - _naive(snapshots[0].created_at)).days
    if history_days < minimum_history_days:
        return _insufficient(
            f"Storico reale di {history_days} giorni: ne servono almeno {minimum_history_days}.",
            len(snapshots),
            history_days,
        )

    portfolio_returns: list[float] = []
    benchmark_returns: list[float] = []
    relative_hits: list[bool] = []
    missing_terminal: list[str] = []
    interval_days: list[int] = []
    evaluated_recommendations = 0
    for start, end in zip(snapshots, snapshots[1:]):
        start_prices = {row["symbol"]: row for row in start.price_observations}
        end_prices = {row["symbol"]: row for row in end.price_observations}
        start_benchmarks = {row["symbol"]: row for row in start.benchmarks}
        end_benchmarks = {row["symbol"]: row for row in end.benchmarks}
        interval_stock_returns: list[float] = []
        interval_benchmark_returns: list[float] = []
        for recommendation in start.stock_scores:
            symbol = str(recommendation.get("ticker", "")).upper()
            first, last = start_prices.get(symbol), end_prices.get(symbol)
            if not first or not last or not first.get("price") or not last.get("price"):
                missing_terminal.append(f"{symbol}@snapshot-{start.id}")
                continue
            if first.get("currency") and last.get("currency") and first["currency"] != last["currency"]:
                missing_terminal.append(f"{symbol}@valuta-non-confrontabile")
                continue
            stock_return = float(last["price"]) / float(first["price"]) - 1
            sector = recommendation.get("sector")
            benchmark = next(
                (row for row in start.benchmarks if row.get("sector") == sector), None
            )
            benchmark_end = end_benchmarks.get(benchmark["symbol"]) if benchmark else None
            if not benchmark or not benchmark_end or not benchmark.get("price") or not benchmark_end.get("price"):
                missing_terminal.append(f"benchmark-{sector}@snapshot-{start.id}")
                continue
            benchmark_return = float(benchmark_end["price"]) / float(benchmark["price"]) - 1
            interval_stock_returns.append(stock_return)
            interval_benchmark_returns.append(benchmark_return)
            relative_hits.append(stock_return > benchmark_return)
            evaluated_recommendations += 1
        if interval_stock_returns:
            portfolio_returns.append(mean(interval_stock_returns))
            benchmark_returns.append(mean(interval_benchmark_returns))
            interval_days.append(max(1, (_naive(end.created_at) - _naive(start.created_at)).days))

    if missing_terminal:
        return _insufficient(
            "Backtest non eseguito per evitare survivorship bias: mancano prezzi finali o benchmark per "
            + ", ".join(sorted(set(missing_terminal))[:10]),
            len(snapshots),
            history_days,
        )
    if not portfolio_returns or not benchmark_returns:
        return _insufficient(
            "Snapshot maturi presenti, ma non esistono coppie complete titolo/benchmark confrontabili.",
            len(snapshots),
            history_days,
        )

    periods_per_year = max(1, round(365 / mean(interval_days)))
    metrics = performance_metrics(portfolio_returns, periods_per_year)
    benchmark_metrics = performance_metrics(benchmark_returns, periods_per_year)
    metrics["hit_rate"] = round(mean(relative_hits), 6)
    metrics["excess_return"] = round(
        float(metrics["total_return"]) - float(benchmark_metrics["total_return"]), 6
    )
    return {
        "status": "eseguito",
        "executed": True,
        "reason": "Performance calcolata esclusivamente da snapshot point-in-time reali e maturi.",
        "snapshot_count": len(snapshots),
        "history_days": history_days,
        "evaluated_recommendations": evaluated_recommendations,
        "metrics": metrics,
        "benchmark_metrics": benchmark_metrics,
        "bias_controls": {
            "look_ahead": "ogni intervallo usa solo la shortlist congelata al suo inizio",
            "survivorship": "copertura terminale completa richiesta; nessuna esclusione silenziosa",
            "delistings": "assenza di prezzo finale/delisting return blocca il calcolo",
        },
        "limitations": [
            "rendimenti price-return; dividendi inclusi solo se già incorporati nei prezzi del provider",
            "benchmark settoriale ETF disponibile nello snapshot iniziale",
            "nessuna promessa di rendimento futuro",
        ],
    }
