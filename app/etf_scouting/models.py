from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

ConfidenceLevel = Literal["alta", "media", "bassa", "mancante"]
Gate1Status = Literal["eligible", "needs_review", "insufficient_history", "excluded"]


@dataclass(frozen=True)
class AuditRecord:
    field: str
    value: Any
    source: str
    as_of: str | None
    currency: str | None = None
    confidence: ConfidenceLevel = "alta"
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "value": self.value,
            "source": self.source,
            "as_of": self.as_of,
            "currency": self.currency,
            "confidence": self.confidence,
            "note": self.note,
        }


@dataclass(frozen=True)
class PricePoint:
    obs_date: date
    adj_close_eur: float
    raw_close_eur: float
    original_currency: str = "EUR"
    fx_rate_to_eur: float = 1.0


@dataclass(frozen=True)
class DividendEvent:
    ex_date: date
    amount_eur: float
    original_currency: str = "EUR"
    fx_rate_to_eur: float = 1.0


@dataclass
class ETFMetadata:
    isin: str
    name: str
    issuer: str
    asset_class: str
    strategy: str
    area: str
    currency_hedged_eur: bool
    listing_currency: str
    income_policy: Literal["acc", "dist", "unknown"]
    domicile: str
    aum_eur_m: float | None
    ter_pct: float | None
    replication: str
    exchanges: list[str]
    yahoo_tickers: list[str] = field(default_factory=list)
    eurozone_eur: bool = False
    inception_date: str | None = None
    benchmark_name: str | None = None
    tracking_difference_pct: float | None = None
    source_url: str | None = None
    source: str = "Catalogo YAML"
    as_of: str | None = None
    confidence: ConfidenceLevel = "media"
    sector_weights: dict[str, float] = field(default_factory=dict)
    top_holdings: dict[str, float] = field(default_factory=dict)
    issuer_verified: bool = True
    profile_verified: bool = False
    pac_group: str | None = None
    aum_scope: Literal["fund", "share_class"] | None = None
    financial_metadata: dict[str, dict[str, str]] = field(default_factory=dict)
    is_leveraged: bool = False
    is_inverse: bool = False
    exposure_tier: str | None = None
    white_list_pct: float | None = None


@dataclass
class ETFMarketSeries:
    isin: str
    source: str
    ticker_used: str | None
    exchange_used: str | None
    original_currency: str
    converted_to_eur: bool
    fx_source: str | None
    fetched_at: str
    points: list[PricePoint] = field(default_factory=list)
    dividends: list[DividendEvent] = field(default_factory=list)
    confidence: ConfidenceLevel = "mancante"
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    split_dates: list[date] = field(default_factory=list)
    has_incomplete_adj_close: bool = False
    avg_daily_turnover_eur: float | None = None

    @property
    def start_date(self) -> date | None:
        return self.points[0].obs_date if self.points else None

    @property
    def end_date(self) -> date | None:
        return self.points[-1].obs_date if self.points else None

    @property
    def history_years(self) -> float:
        if len(self.points) < 2:
            return 0.0
        return (self.points[-1].obs_date - self.points[0].obs_date).days / 365.25
