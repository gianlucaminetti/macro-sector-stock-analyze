from typing import Any

from app.models import AnalysisRun, AnalysisSnapshot


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def build_snapshot(
    run: AnalysisRun, result: dict[str, Any], complete_universe: dict[str, Any]
) -> AnalysisSnapshot:
    prices: dict[str, dict[str, Any]] = {}
    for row in complete_universe.get("instruments", []):
        symbol = str(row.get("symbol") or row.get("ticker") or "").upper()
        price = _number(row.get("fundamentals", {}).get("NPRICE"))
        price = price if price is not None else _number(row.get("quote", {}).get("last"))
        price = price if price is not None else _number(row.get("price"))
        if symbol and price is not None and price > 0:
            prices[symbol] = {
                "symbol": symbol,
                "price": price,
                "currency": row.get("currency"),
                "date": row.get("price_date") or complete_universe.get("acquired_at") or result.get("as_of"),
            }
    for stock in result.get("stocks", []):
        symbol = str(stock.get("ticker") or "").upper()
        price = _number(stock.get("price"))
        if symbol and price is not None and price > 0:
            prices[symbol] = {
                "symbol": symbol,
                "price": price,
                "currency": stock.get("currency"),
                "date": stock.get("price_date") or result.get("as_of"),
            }
    benchmarks = [
        {
            "symbol": str(item.get("symbol", "")).upper(),
            "sector": item.get("sector"),
            "price": item.get("price"),
            "currency": item.get("currency"),
            "date": item.get("price_date") or result.get("as_of"),
        }
        for item in result.get("etfs", [])
        if item.get("symbol") and _number(item.get("price")) not in {None, 0}
    ]
    return AnalysisSnapshot(
        analysis_run_id=run.id,
        created_at=run.created_at,
        as_of=str(result.get("as_of") or run.created_at.isoformat()),
        mode=run.mode,
        algorithm_version=run.algorithm_version,
        universe=complete_universe,
        sector_scores=result.get("sectors", []),
        stock_scores=result.get("stocks", []),
        price_observations=list(prices.values()),
        benchmarks=benchmarks,
    )
