from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Source(BaseModel):
    name: str
    url: str
    published_at: datetime | None = None
    accessed_at: datetime
    source_type: Literal["official", "primary", "secondary", "demo"]
    demo: bool = False


class UserSettings(BaseModel):
    markets: list[str] = ["Stati Uniti", "Europa", "Cina"]
    reference_currency: str = "EUR"
    horizon_months: int = Field(12, ge=1, le=60)
    risk_profile: Literal["basso", "medio", "alto"] = "medio"
    min_market_cap_m: float = Field(1000, ge=0)
    min_daily_liquidity_m: float = Field(2, ge=0)
    max_sectors: int = Field(10, ge=1, le=20)
    max_stocks_per_sector: int = Field(5, ge=1, le=20)
    news_half_life_days: int = Field(30, ge=1, le=365)
    sector_weights: dict[str, float] = {
        "macro_fit": 0.25,
        "policy": 0.15,
        "geopolitics_commodities": 0.15,
        "earnings": 0.15,
        "valuation": 0.10,
        "momentum": 0.10,
        "news": 0.10,
    }
    stock_weights: dict[str, float] = {
        "quality": 0.20,
        "growth": 0.20,
        "valuation": 0.15,
        "catalysts": 0.15,
        "moat": 0.10,
        "momentum": 0.10,
        "sector_fit": 0.10,
    }

    @model_validator(mode="after")
    def validate_weights(self) -> "UserSettings":
        for label, values in (("sector_weights", self.sector_weights), ("stock_weights", self.stock_weights)):
            if abs(sum(values.values()) - 1.0) > 0.001:
                raise ValueError(f"{label}: i pesi devono sommare a 1")
            if any(value < 0 for value in values.values()):
                raise ValueError(f"{label}: i pesi non possono essere negativi")
        return self


class RefreshResponse(BaseModel):
    job_id: str
    status: str
    stream_url: str
    warnings: list[str] = []


class HealthResponse(BaseModel):
    status: str
    version: str
    mode: str
    database: str
    providers: dict[str, str]


class SimulationRequest(BaseModel):
    inflation_delta_pp: float = Field(0, ge=-10, le=10)
    energy_geopolitical_risk: float | None = Field(None, ge=0, le=100)


class PortfolioSizingRequest(BaseModel):
    capital: float = Field(gt=0, le=1_000_000_000)
    leverage_multiplier: float = Field(1.0, ge=1, le=10)
    default_initial_margin_pct: float = Field(100.0, gt=0, le=100)
    margin_requirements: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_margin_requirements(self) -> "PortfolioSizingRequest":
        invalid = [symbol for symbol, value in self.margin_requirements.items() if not 0 < value <= 100]
        if invalid:
            raise ValueError("margin_requirements: ogni percentuale deve essere compresa tra 0 e 100")
        return self


class LLMNewsAnalysis(BaseModel):
    category: str
    companies: list[str]
    sectors: list[str]
    summary: str
    sentiment: float = Field(ge=-1, le=1)
    relevance: float = Field(ge=0, le=1)
    facts: list[str]
    hypotheses: list[str]


class LocalLLMSecSummary(BaseModel):
    symbol: str
    summary: str
    factors: list[str]
    uncertainties: list[str]


class LocalLLMECBSummary(BaseModel):
    url: str
    summary: str
    factors: list[str]
    uncertainties: list[str]


class LocalLLMResponse(BaseModel):
    sec: list[LocalLLMSecSummary]
    ecb: list[LocalLLMECBSummary]
