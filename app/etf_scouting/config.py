from __future__ import annotations

import hashlib
import importlib.metadata
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from app.config import ROOT_DIR
from app.etf_scouting import __version__ as SCOUTING_VERSION
from app.etf_scouting.models import ETFMetadata

DEFAULT_CONFIG_PATH = ROOT_DIR / "config" / "etf_scouting.yaml"
DEFAULT_UNIVERSE_PATH = ROOT_DIR / "config" / "etf_universe.yaml"


class ReproducibilityConfig(BaseModel):
    config_version: str = "1.0.0"
    seed: int = 42
    as_of_date: str | None = None


class DataConfig(BaseModel):
    primary_source: str = "ibkr"
    fallback_sources: list[str] = Field(default_factory=lambda: ["yahoo_finance"])
    include_xetra_catalog: bool = True
    enrich_fund_metadata: bool = True
    max_price_fetches_per_run: int = Field(default=80, ge=10, le=500)
    history_years: int = Field(default=10, ge=1, le=30)
    cache_ttl_seconds: int = Field(default=86400, ge=0)
    ibkr_timeout_seconds: float = Field(default=45.0, gt=1.0, le=300.0)
    allow_stale_cache_on_error: bool = True


class Gate1Config(BaseModel):
    asset_class: str = "equity"
    strategy: str | None = "dividend"
    exposure_tier: str | None = None
    areas: list[str] = Field(default_factory=lambda: ["Europa", "USA", "Mondo"])
    require_eur_hedged_for_non_eurozone: bool = True
    income_policy: Literal["acc", "dist", "both"] = "both"
    preferred_domicile: str = "Ireland"
    domicile_mode: Literal["preference", "required"] = "preference"
    min_aum_eur_m: float = Field(default=100.0, ge=0.0)
    max_ter_pct: float = Field(default=0.40, ge=0.0, le=5.0)
    require_verified_aum_ter: bool = False
    preferred_replication: str = "physical"
    replication_mode: Literal["preference", "required"] = "preference"
    allowed_exchanges: list[str] = Field(default_factory=lambda: ["Borsa Italiana", "Xetra"])
    min_history_years: float = Field(default=5.0, ge=0.5, le=30.0)
    exclude_leveraged_and_inverse: bool = True
    exclude_option_income: bool = True
    allow_active_etfs: bool = True


class Gate2Config(BaseModel):
    risk_free_rate_annual: float = 0.0
    use_ecb_risk_free_rate: bool = False
    trading_days_per_year: int = Field(default=252, ge=12, le=365)
    evaluation_window_years: int | None = Field(default=None, ge=1, le=30)
    rolling_windows_years: list[int] = Field(default_factory=lambda: [3, 5])
    rolling_step_months: int = Field(default=3, ge=1, le=12)
    stability_penalty_weight: float = Field(default=0.15, ge=0.0, le=1.0)
    drawdown_penalty_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    domicile_preference_tiebreak: float = Field(default=0.0001, ge=0.0, le=0.05)
    rank_by_net_tax: bool = False


class BasketConfig(BaseModel):
    min_etfs: int = Field(default=4, ge=1, le=20)
    max_etfs: int = Field(default=5, ge=1, le=20)
    max_pairwise_correlation: float = Field(default=0.85, ge=-1.0, le=1.0)
    max_downside_correlation: float | None = Field(default=None, ge=-1.0, le=1.0)
    max_holdings_overlap: float = Field(default=0.25, ge=0.0, le=1.0)
    max_sector_overlap: float = Field(default=0.65, ge=0.0, le=1.0)
    max_etfs_per_area: int | None = Field(default=None, ge=1, le=10)
    construction_mode: Literal["free", "core_satellite"] = "free"
    correlation_penalty_weight: float = Field(default=0.0, ge=0.0, le=0.5)
    downside_correlation_penalty_weight: float = Field(default=0.0, ge=0.0, le=0.5)
    rebalance_hysteresis_pct: float = Field(default=0.005, ge=0.0, le=0.25)
    holdings_overlap_mode: Literal["observed", "upper_bound"] = "upper_bound"
    missing_overlap_policy: Literal["strict", "proxy_fallback"] = "strict"
    allow_relaxed_fallback: bool = False
    include_insufficient_history: bool = False
    rebalance_frequency: Literal["annual"] = "annual"
    initial_capital_eur: float = Field(default=100000.0, gt=0.0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> BasketConfig:
        if self.min_etfs > self.max_etfs:
            raise ValueError(f"min_etfs ({self.min_etfs}) non può superare max_etfs ({self.max_etfs})")
        return self


class TaxItalyConfig(BaseModel):
    enabled: bool = True
    capital_gains_tax_rate: float = Field(default=0.26, ge=0.0, le=1.0)
    distribution_tax_rate: float = Field(default=0.26, ge=0.0, le=1.0)
    white_list_tax_rate: float = Field(default=0.125, ge=0.0, le=1.0)
    stamp_duty_rate: float = Field(default=0.002, ge=0.0, le=0.05)
    allow_etf_loss_offset: bool = False
    reinvest_net_distributions: bool = True


class ScoutingConfig(BaseModel):
    reproducibility: ReproducibilityConfig = Field(default_factory=ReproducibilityConfig)
    data: DataConfig = Field(default_factory=DataConfig)
    gate1: Gate1Config = Field(default_factory=Gate1Config)
    gate2: Gate2Config = Field(default_factory=Gate2Config)
    basket: BasketConfig = Field(default_factory=BasketConfig)
    tax_italy: TaxItalyConfig = Field(default_factory=TaxItalyConfig)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_scouting_config(path: Path | None = None) -> tuple[ScoutingConfig, str]:
    cfg_path = path or DEFAULT_CONFIG_PATH
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return ScoutingConfig.model_validate(raw), _file_sha256(cfg_path)


def load_etf_universe(path: Path | None = None) -> tuple[list[ETFMetadata], str]:
    uni_path = path or DEFAULT_UNIVERSE_PATH
    raw = yaml.safe_load(uni_path.read_text(encoding="utf-8")) or {}
    defaults = raw.get("metadata_defaults") or {}
    default_source = defaults.get("source", "Catalogo YAML")
    default_as_of = defaults.get("as_of")
    items: list[ETFMetadata] = []
    for entry in raw.get("etfs") or []:
        items.append(
            ETFMetadata(
                isin=str(entry["isin"]).strip().upper(),
                name=str(entry["name"]).strip(),
                issuer=str(entry.get("issuer", "n.d.")).strip(),
                asset_class=str(entry.get("asset_class", "equity")).strip().lower(),
                strategy=str(entry.get("strategy", "broad_market")).strip().lower(),
                area=str(entry.get("area", "Mondo")).strip(),
                currency_hedged_eur=bool(entry.get("currency_hedged_eur", False)),
                eurozone_eur=bool(entry.get("eurozone_eur", False)),
                listing_currency=str(entry.get("listing_currency", "EUR")).strip().upper(),
                income_policy=str(entry.get("income_policy", "unknown")).strip().lower(),  # type: ignore[arg-type]
                domicile=str(entry.get("domicile", "n.d.")).strip(),
                aum_eur_m=float(entry["aum_eur_m"]) if entry.get("aum_eur_m") is not None else None,
                ter_pct=float(entry["ter_pct"]) if entry.get("ter_pct") is not None else None,
                replication=str(entry.get("replication", "unknown")).strip().lower(),
                exchanges=[str(x).strip() for x in (entry.get("exchanges") or [])],
                yahoo_tickers=[str(x).strip() for x in (entry.get("yahoo_tickers") or [])],
                inception_date=entry.get("inception_date"),
                benchmark_name=entry.get("benchmark_name"),
                tracking_difference_pct=(
                    float(entry["tracking_difference_pct"])
                    if entry.get("tracking_difference_pct") is not None
                    else None
                ),
                source_url=entry.get("source_url"),
                source=str(entry.get("source") or default_source),
                as_of=str(entry.get("as_of") or default_as_of) if (entry.get("as_of") or default_as_of) else None,
                confidence=entry.get("confidence", "media"),
                sector_weights={str(k): float(v) for k, v in (entry.get("sector_weights") or {}).items()},
                top_holdings={str(k): float(v) for k, v in (entry.get("top_holdings") or {}).items()},
                issuer_verified=bool(entry.get("source_url")),
                pac_group=entry.get("pac_group"),
                is_leveraged=bool(entry.get("is_leveraged", False)),
                is_inverse=bool(entry.get("is_inverse", False)),
                exposure_tier=entry.get("exposure_tier"),
                white_list_pct=(
                    float(entry["white_list_pct"])
                    if entry.get("white_list_pct") is not None
                    else None
                ),
            )
        )
    return items, _file_sha256(uni_path)


def build_reproducibility_manifest(
    config: ScoutingConfig,
    config_sha256: str,
    universe_sha256: str,
    config_path: Path | None = None,
    universe_path: Path | None = None,
) -> dict[str, Any]:
    tracked_libs = ["PyYAML", "pydantic", "fastapi", "SQLAlchemy", "httpx", "ibapi", "pytest"]
    versions: dict[str, str] = {}
    for lib in tracked_libs:
        try:
            versions[lib] = importlib.metadata.version(lib)
        except importlib.metadata.PackageNotFoundError:
            versions[lib] = "not-installed"
    return {
        "engine_version": SCOUTING_VERSION,
        "config_version": config.reproducibility.config_version,
        "seed": config.reproducibility.seed,
        "as_of_date_override": config.reproducibility.as_of_date,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "libraries": versions,
        "config_path": str(config_path or DEFAULT_CONFIG_PATH),
        "config_sha256": config_sha256,
        "effective_config_sha256": hashlib.sha256(config.model_dump_json().encode()).hexdigest(),
        "universe_path": str(universe_path or DEFAULT_UNIVERSE_PATH),
        "universe_sha256": universe_sha256,
        "hub_modules_used": [
            "modules.http.urlopen",
            *(["modules.macro.ecb_macro_client.EcbMacroClient"] if config.gate2.use_ecb_risk_free_rate else []),
        ],
    }
