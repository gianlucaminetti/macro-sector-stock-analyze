from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.etf_scouting.config import TaxItalyConfig
from app.etf_scouting.gate1 import effective_italian_tax_rate, estimate_white_list_pct
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata

CENT = Decimal("0.01")
ZERO = Decimal("0")
ONE = Decimal("1")


def _d(value: float | int | str | Decimal) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _q(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class AnnualTaxRow:
    year: int
    end_date: str
    gross_value_eur: Decimal
    pre_liquidation_value_eur: Decimal
    cost_basis_eur: Decimal
    latent_gain_taxable_eur: Decimal
    latent_tax_eur: Decimal
    net_liquidable_eur: Decimal
    distribution_tax_paid_eur: Decimal
    rebalance_cg_tax_paid_eur: Decimal
    stamp_duty_paid_eur: Decimal
    cumulative_taxes_paid_eur: Decimal
    uncompensated_etf_losses_eur: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "year": self.year,
            "end_date": self.end_date,
            "gross_value_eur": float(_q(self.gross_value_eur)),
            "pre_liquidation_value_eur": float(_q(self.pre_liquidation_value_eur)),
            "cost_basis_eur": float(_q(self.cost_basis_eur)),
            "latent_gain_taxable_eur": float(_q(self.latent_gain_taxable_eur)),
            "latent_tax_eur": float(_q(self.latent_tax_eur)),
            "net_liquidable_eur": float(_q(self.net_liquidable_eur)),
            "distribution_tax_paid_eur": float(_q(self.distribution_tax_paid_eur)),
            "rebalance_cg_tax_paid_eur": float(_q(self.rebalance_cg_tax_paid_eur)),
            "stamp_duty_paid_eur": float(_q(self.stamp_duty_paid_eur)),
            "cumulative_taxes_paid_eur": float(_q(self.cumulative_taxes_paid_eur)),
            "uncompensated_etf_losses_eur": float(_q(self.uncompensated_etf_losses_eur)),
        }


@dataclass
class ItalianTaxSimulation:
    initial_capital_eur: Decimal
    final_gross_eur: Decimal
    final_net_liquidable_eur: Decimal
    net_total_return: float
    net_cagr: float | None
    total_distribution_tax_eur: Decimal
    total_rebalance_cg_tax_eur: Decimal
    total_stamp_duty_eur: Decimal
    final_latent_tax_eur: Decimal
    total_tax_drag_eur: Decimal
    uncompensated_etf_losses_eur: Decimal
    total_nominal_taxes_eur: Decimal = ZERO
    annual_summary: list[AnnualTaxRow] = field(default_factory=list)
    equity_curve_net: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_capital_eur": float(_q(self.initial_capital_eur)),
            "final_gross_eur": float(_q(self.final_gross_eur)),
            "final_net_liquidable_eur": float(_q(self.final_net_liquidable_eur)),
            "net_total_return": round(self.net_total_return, 6),
            "net_cagr": round(self.net_cagr, 6) if self.net_cagr is not None else None,
            "total_distribution_tax_eur": float(_q(self.total_distribution_tax_eur)),
            "total_rebalance_cg_tax_eur": float(_q(self.total_rebalance_cg_tax_eur)),
            "total_stamp_duty_eur": float(_q(self.total_stamp_duty_eur)),
            "final_latent_tax_eur": float(_q(self.final_latent_tax_eur)),
            "total_tax_drag_eur": float(_q(self.total_tax_drag_eur)),
            "total_nominal_taxes_eur": float(_q(self.total_nominal_taxes_eur)),
            "uncompensated_etf_losses_eur": float(_q(self.uncompensated_etf_losses_eur)),
            "annual_summary": [row.to_dict() for row in self.annual_summary],
            "equity_curve_net": self.equity_curve_net,
            "notes": self.notes,
        }


def simulate_italian_tax(
    selected_isins: list[str],
    etf_by_isin: dict[str, ETFMetadata],
    series_map: dict[str, ETFMarketSeries],
    initial_capital_eur: float,
    tax_config: TaxItalyConfig,
    *,
    rebalance_annual: bool = True,
    build_curve: bool = True,
) -> ItalianTaxSimulation:
    """Simula la fiscalità italiana (regime amministrato ETF armonizzati UCITS):
    - 26% (o 12,5% sulla quota White List titoli di Stato) su distribuzioni incassate (ETF dist)
    - 26% (o 12,5% sulla quota White List) su plusvalenze realizzate/latenti (nessuna compensazione con minusvalenze ETF)
    - 0,2% annuo imposta di bollo sul valore di fine anno (rendicontazione annuale)
    """
    init_cap = _d(initial_capital_eur)
    if not selected_isins:
        return ItalianTaxSimulation(
            initial_capital_eur=init_cap,
            final_gross_eur=init_cap,
            final_net_liquidable_eur=init_cap,
            net_total_return=0.0,
            net_cagr=None,
            total_distribution_tax_eur=ZERO,
            total_rebalance_cg_tax_eur=ZERO,
            total_stamp_duty_eur=ZERO,
            final_latent_tax_eur=ZERO,
            total_tax_drag_eur=ZERO,
            uncompensated_etf_losses_eur=ZERO,
            notes=["Nessun ETF selezionato per la simulazione fiscale."],
        )

    cg_rate = _d(tax_config.capital_gains_tax_rate)
    dist_rate = _d(tax_config.distribution_tax_rate)
    wl_rate = _d(tax_config.white_list_tax_rate)
    stamp_rate = _d(tax_config.stamp_duty_rate)

    cg_rate_by_isin: dict[str, Decimal] = {}
    dist_rate_by_isin: dict[str, Decimal] = {}
    wl_notes: list[str] = []
    for isin in selected_isins:
        meta = etf_by_isin.get(isin)
        if meta is not None:
            wl_pct, _ = estimate_white_list_pct(meta)
            eff_cg = _d(
                effective_italian_tax_rate(
                    meta,
                    standard_rate=tax_config.capital_gains_tax_rate,
                    white_list_rate=tax_config.white_list_tax_rate,
                )
            )
            eff_dist = _d(
                effective_italian_tax_rate(
                    meta,
                    standard_rate=tax_config.distribution_tax_rate,
                    white_list_rate=tax_config.white_list_tax_rate,
                )
            )
            cg_rate_by_isin[isin] = eff_cg
            dist_rate_by_isin[isin] = eff_dist
            if wl_pct > 0:
                wl_notes.append(f"{isin}: quota White List stimata {wl_pct:.0f}% (aliquota effettiva {eff_cg * 100:.2f}%)")
        else:
            cg_rate_by_isin[isin] = cg_rate
            dist_rate_by_isin[isin] = dist_rate

    adj_maps: dict[str, dict[date, Decimal]] = {}
    raw_maps: dict[str, dict[date, Decimal]] = {}
    div_yield_maps: dict[str, dict[date, Decimal]] = {}
    offset_note = "compensazione ETF simulata" if tax_config.allow_etf_loss_offset else "nessuna compensazione ETF"
    notes: list[str] = [
        f"Parametri della simulazione fiscale: {dist_rate * 100:g}% sui proventi, "
        f"{cg_rate * 100:g}% sulle plusvalenze ({wl_rate * 100:g}% quota White List) e {stamp_rate * 100:g}% annuo a fine anno. {offset_note}."
    ]
    if wl_notes:
        notes.append("Aliquota agevolata White List applicata: " + "; ".join(wl_notes) + ".")

    for isin in selected_isins:
        s = series_map.get(isin)
        if not s or len(s.points) < 2:
            return ItalianTaxSimulation(
                initial_capital_eur=init_cap,
                final_gross_eur=init_cap,
                final_net_liquidable_eur=init_cap,
                net_total_return=0.0,
                net_cagr=None,
                total_distribution_tax_eur=ZERO,
                total_rebalance_cg_tax_eur=ZERO,
                total_stamp_duty_eur=ZERO,
                final_latent_tax_eur=ZERO,
                total_tax_drag_eur=ZERO,
                uncompensated_etf_losses_eur=ZERO,
                notes=[f"Serie storica mancante per {isin}."],
            )
        adj_maps[isin] = {p.obs_date: _d(p.adj_close_eur) for p in s.points if p.adj_close_eur > 0}
        raw_maps[isin] = {p.obs_date: _d(p.raw_close_eur) for p in s.points if p.raw_close_eur > 0}

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in adj_maps.values())))
    if len(common_dates) < 2:
        return ItalianTaxSimulation(
            initial_capital_eur=init_cap,
            final_gross_eur=init_cap,
            final_net_liquidable_eur=init_cap,
            net_total_return=0.0,
            net_cagr=None,
            total_distribution_tax_eur=ZERO,
            total_rebalance_cg_tax_eur=ZERO,
            total_stamp_duty_eur=ZERO,
            final_latent_tax_eur=ZERO,
            total_tax_drag_eur=ZERO,
            uncompensated_etf_losses_eur=ZERO,
            notes=["Date comuni insufficienti per la simulazione fiscale."],
        )

    for isin in selected_isins:
        s = series_map[isin]
        meta = etf_by_isin.get(isin)
        div_map: dict[date, Decimal] = {}
        if meta and meta.income_policy == "dist":
            if not s.dividends:
                notes.append(
                    f"Attenzione ({isin}): ETF a distribuzione privo di eventi dividendo separati. "
                    "La simulazione applica la sola aliquota sul risultato di vendita."
                )
            else:
                sorted_raw_dates = sorted(raw_maps[isin])
                for dv in s.dividends:
                    if dv.ex_date <= common_dates[0]:
                        continue
                    # Allinea lo stacco alla prima seduta comune >= ex_date per non perdere dividendi su borse con festività diverse
                    pos = bisect_left(common_dates, dv.ex_date)
                    if pos >= len(common_dates):
                        continue
                    common_d = common_dates[pos]
                    if common_d in raw_maps[isin]:
                        raw_p = raw_maps[isin][common_d]
                    else:
                        raw_pos = bisect_left(sorted_raw_dates, dv.ex_date)
                        if raw_pos >= len(sorted_raw_dates):
                            continue
                        raw_p = raw_maps[isin][sorted_raw_dates[raw_pos]]
                    amt = _d(dv.amount_eur)
                    if raw_p > ZERO and amt > ZERO:
                        # Quota dividendo lordo rispetto al valore pre-stacco (raw_p + amt)
                        yld = amt / (raw_p + amt)
                        div_map[common_d] = div_map.get(common_d, ZERO) + yld
        div_yield_maps[isin] = div_map

    n = len(selected_isins)
    n_dec = _d(n)
    first_d = common_dates[0]

    # Posizioni nette (in unità virtuali sulla serie TR adj_close) e PMC per ciascun ETF
    units = {isin: (init_cap / n_dec) / adj_maps[isin][first_d] for isin in selected_isins}
    cost_basis = {isin: init_cap / n_dec for isin in selected_isins}
    cash = ZERO
    distributed_cash = ZERO  # Proventi netti incassati fuori dal portafoglio quando reinvest_net_distributions=False

    # Tracker parallelo lordo (senza tasse né bollo) per confronto diretto
    gross_units = {isin: (init_cap / n_dec) / adj_maps[isin][first_d] for isin in selected_isins}

    tot_dist_tax = ZERO
    tot_reb_tax = ZERO
    tot_stamp = ZERO
    uncomp_losses = ZERO
    loss_carryforward = ZERO

    yr_dist_tax = ZERO
    yr_reb_tax = ZERO
    yr_stamp = ZERO
    year_start_date = first_d

    annual_rows: list[AnnualTaxRow] = []
    curve_net: list[dict[str, Any]] = []

    for idx, d in enumerate(common_dates):
        # 1. Dividendi spettanti alle posizioni aperte prima del ribilanciamento
        for i in selected_isins:
            dy = div_yield_maps[i].get(d, ZERO)
            if dy > ZERO:
                pos_val = units[i] * adj_maps[i][d]
                gross_div = pos_val * dy
                tax_div = gross_div * dist_rate_by_isin[i]
                net_div = gross_div - tax_div
                tot_dist_tax += tax_div
                yr_dist_tax += tax_div
                if tax_config.reinvest_net_distributions:
                    # La serie TR ha già reinvestito il 100% lordo: sottraiamo la ritenuta del 26%
                    # e alziamo il PMC della quota netta reinvestita (già tassata alla fonte)
                    units[i] = max(ZERO, units[i] - (tax_div / adj_maps[i][d]))
                    cost_basis[i] += net_div
                else:
                    # Estraiamo l'intero dividendo dalla posizione TR e accreditiamo il netto in cassa separata
                    units[i] = max(ZERO, units[i] - (gross_div / adj_maps[i][d]))
                    distributed_cash += net_div

        # 2. Ribilanciamento annuale alla prima seduta del nuovo anno
        if idx > 0 and d.year > common_dates[idx - 1].year and rebalance_annual:
            # Ribilanciamento lordo
            gross_tot = sum((gross_units[i] * adj_maps[i][d] for i in selected_isins), ZERO)
            for i in selected_isins:
                gross_units[i] = (gross_tot / n_dec) / adj_maps[i][d]

            # Ribilanciamento netto con 26% sulle sole plusvalenze realizzate (zero compensazione minus)
            vals = {i: units[i] * adj_maps[i][d] for i in selected_isins}
            total_pre_reb = sum(vals.values(), ZERO) + cash
            target_each = total_pre_reb / n_dec

            # Fase A: vendi posizioni sovrappesate
            for i in selected_isins:
                if vals[i] > target_each and vals[i] > ZERO:
                    sell_amt = vals[i] - target_each
                    frac = sell_amt / vals[i]
                    sold_basis = cost_basis[i] * frac
                    realized = sell_amt - sold_basis
                    if realized > ZERO:
                        taxable_gain = realized
                        if tax_config.allow_etf_loss_offset and loss_carryforward > ZERO:
                            offset = min(taxable_gain, loss_carryforward)
                            taxable_gain -= offset
                            loss_carryforward -= offset
                        tax = taxable_gain * cg_rate_by_isin[i]
                        tot_reb_tax += tax
                        yr_reb_tax += tax
                    elif realized < ZERO:
                        if tax_config.allow_etf_loss_offset:
                            loss_carryforward += abs(realized)
                        else:
                            uncomp_losses += abs(realized)
                        tax = ZERO
                    else:
                        tax = ZERO
                    units[i] -= sell_amt / adj_maps[i][d]
                    cost_basis[i] -= sold_basis
                    cash += sell_amt - tax

            # Fase B: reinvesti la liquidità disponibile sulle posizioni sottopeso
            vals_after_sell = {i: units[i] * adj_maps[i][d] for i in selected_isins}
            deficits = {i: max(ZERO, target_each - vals_after_sell[i]) for i in selected_isins}
            tot_deficit = sum(deficits.values(), ZERO)
            if cash > ZERO and tot_deficit > ZERO:
                deploy = min(cash, tot_deficit)
                for i in selected_isins:
                    if deficits[i] > ZERO:
                        buy_amt = deploy * (deficits[i] / tot_deficit)
                        units[i] += buy_amt / adj_maps[i][d]
                        cost_basis[i] += buy_amt
                cash -= deploy

        # 3. Fine anno solare: imposta di bollo 0,2% annuo (pro-rata su anni parziali)
        is_year_end = (idx == len(common_dates) - 1) or (common_dates[idx + 1].year > d.year)
        if is_year_end:
            mkt_val = sum((units[i] * adj_maps[i][d] for i in selected_isins), ZERO)
            year_end_ref = d if idx == len(common_dates) - 1 else date(d.year, 12, 31)
            days_held = max(1, (year_end_ref - year_start_date).days + 1)
            year_len = 366 if (d.year % 4 == 0 and (d.year % 100 != 0 or d.year % 400 == 0)) else 365
            pro_rata = min(ONE, _d(days_held) / _d(year_len))
            stamp = mkt_val * stamp_rate * pro_rata
            if stamp > ZERO:
                tot_stamp += stamp
                yr_stamp += stamp
                if cash >= stamp:
                    cash -= stamp
                else:
                    rem = stamp - cash
                    cash = ZERO
                    if distributed_cash >= rem:
                        distributed_cash -= rem
                        rem = ZERO
                    elif distributed_cash > ZERO:
                        rem -= distributed_cash
                        distributed_cash = ZERO
                    if rem > ZERO and mkt_val > ZERO:
                        # Prelievo proporzionale (senza vendita speculativa) per coprire il bollo
                        ratio = max(ZERO, (mkt_val - rem) / mkt_val)
                        for i in selected_isins:
                            units[i] *= ratio
                            cost_basis[i] *= ratio

        # 4. Calcolo valore netto liquidabile giornaliero (o solo fine anno se build_curve=False)
        if build_curve or is_year_end:
            pos_vals = {i: units[i] * adj_maps[i][d] for i in selected_isins}
            pre_liq_val = sum(pos_vals.values(), ZERO) + cash + distributed_cash
            if tax_config.allow_etf_loss_offset:
                net_latent = sum((pos_vals[i] - cost_basis[i] for i in selected_isins), ZERO) - loss_carryforward
                latent_taxable = max(ZERO, net_latent)
                # Aliquota media ponderata sulle plusvalenze latenti
                avg_cg_rate = (
                    sum((cg_rate_by_isin[i] for i in selected_isins), ZERO) / n_dec
                    if n > 0
                    else cg_rate
                )
                latent_tax = latent_taxable * avg_cg_rate
            else:
                latent_taxable = sum((max(ZERO, pos_vals[i] - cost_basis[i]) for i in selected_isins), ZERO)
                latent_tax = sum((max(ZERO, pos_vals[i] - cost_basis[i]) * cg_rate_by_isin[i] for i in selected_isins), ZERO)
            net_liq = pre_liq_val - latent_tax
            gross_val = sum((gross_units[i] * adj_maps[i][d] for i in selected_isins), ZERO)

            if build_curve:
                curve_net.append(
                    {
                        "date": d.isoformat(),
                        "gross_value_eur": float(_q(gross_val)),
                        "net_liquidable_eur": float(_q(net_liq)),
                    }
                )

            if is_year_end:
                annual_rows.append(
                    AnnualTaxRow(
                        year=d.year,
                        end_date=d.isoformat(),
                        gross_value_eur=gross_val,
                        pre_liquidation_value_eur=pre_liq_val,
                        cost_basis_eur=sum(cost_basis.values(), ZERO),
                        latent_gain_taxable_eur=latent_taxable,
                        latent_tax_eur=latent_tax,
                        net_liquidable_eur=net_liq,
                        distribution_tax_paid_eur=yr_dist_tax,
                        rebalance_cg_tax_paid_eur=yr_reb_tax,
                        stamp_duty_paid_eur=yr_stamp,
                        cumulative_taxes_paid_eur=tot_dist_tax + tot_reb_tax + tot_stamp,
                        uncompensated_etf_losses_eur=uncomp_losses,
                    )
                )
                yr_dist_tax = ZERO
                yr_reb_tax = ZERO
                yr_stamp = ZERO
                if idx + 1 < len(common_dates):
                    year_start_date = date(common_dates[idx + 1].year, 1, 1)

    last_row = annual_rows[-1]
    elapsed_years = (common_dates[-1] - common_dates[0]).days / 365.25
    net_total_ret = float((last_row.net_liquidable_eur / init_cap) - ONE)
    net_cagr = (1.0 + net_total_ret) ** (1.0 / elapsed_years) - 1.0 if elapsed_years > 0 and net_total_ret > -1.0 else None
    total_nominal_taxes = tot_dist_tax + tot_reb_tax + tot_stamp + last_row.latent_tax_eur
    total_tax_drag = max(ZERO, last_row.gross_value_eur - last_row.net_liquidable_eur)

    return ItalianTaxSimulation(
        initial_capital_eur=init_cap,
        final_gross_eur=last_row.gross_value_eur,
        final_net_liquidable_eur=last_row.net_liquidable_eur,
        net_total_return=net_total_ret,
        net_cagr=net_cagr,
        total_distribution_tax_eur=tot_dist_tax,
        total_rebalance_cg_tax_eur=tot_reb_tax,
        total_stamp_duty_eur=tot_stamp,
        final_latent_tax_eur=last_row.latent_tax_eur,
        total_tax_drag_eur=total_tax_drag,
        total_nominal_taxes_eur=total_nominal_taxes,
        uncompensated_etf_losses_eur=uncomp_losses,
        annual_summary=annual_rows,
        equity_curve_net=curve_net,
        notes=notes,
    )
