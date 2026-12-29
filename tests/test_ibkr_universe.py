import asyncio
import sys
from types import ModuleType, SimpleNamespace

from app.config import Settings
from app.providers import ibkr_universe
from app.providers.ibkr_universe import (
    ANALYST_SCAN_CODES,
    CORE_SCAN_CODES,
    IBKRUniverseProvider,
    REGIONS,
    SCAN_CODES,
    candidate_priority,
    canonical_sector,
    parse_fundamental_ratios,
)


def test_parse_fundamental_ratios_preserves_text_and_missing_sentinel():
    values = parse_fundamental_ratios(
        "MKTCAP=3125.4;TTMROEPCT=18.2;PEEXCLXOR=-99999.99;CURRENCY=EUR;"
    )
    assert values["MKTCAP"] == 3125.4
    assert values["TTMROEPCT"] == 18.2
    assert values["PEEXCLXOR"] is None
    assert values["CURRENCY"] == "EUR"


def test_ibkr_industries_are_mapped_to_canonical_sectors():
    assert canonical_sector("Technology") == "Tecnologia"
    assert canonical_sector("Consumer, Non-cyclical") == "Consumi difensivi"
    assert canonical_sector("Basic Materials") == "Materiali"


def test_universe_scope_has_core_and_consensus_scanners_for_all_three_regions():
    assert set(REGIONS) == {"US", "EU", "CN"}
    assert REGIONS["CN"] == ("STOCK.HK", "STK.HK.SEHK")
    assert len(SCAN_CODES) == 5
    assert SCAN_CODES is CORE_SCAN_CODES
    assert set(ANALYST_SCAN_CODES) == {"analyst_upside", "analyst_rating", "analyst_coverage"}
    assert all(set(codes) == {"US", "EU", "CN"} for codes in (*CORE_SCAN_CODES.values(), *ANALYST_SCAN_CODES.values()))
    assert ANALYST_SCAN_CODES["analyst_upside"]["US"] == "SCAN_avgAnalystTarget2PriceRatio_DESC"


def test_candidate_priority_preserves_single_top_fundamental_result():
    single_excellent = {
        "scan_hits": [
            {"component": "quality", "rank": 0, "scan_limit": 50},
        ]
    }
    repeated_but_average = {
        "scan_hits": [
            {"component": "quality", "rank": 20, "scan_limit": 50},
            {"component": "growth", "rank": 20, "scan_limit": 50},
            {"component": "margins", "rank": 20, "scan_limit": 50},
        ]
    }
    analyst_only = {
        "scan_hits": [
            {"component": "analyst_rating", "rank": 0, "scan_limit": 30},
        ]
    }

    assert candidate_priority(single_excellent) < candidate_priority(repeated_but_average)
    assert candidate_priority(repeated_but_average) < candidate_priority(analyst_only)


def test_universe_handles_ibkr_rejections_without_waiting_or_losing_supported_data(monkeypatch):
    tick_types = SimpleNamespace(FUNDAMENTAL_RATIOS=47)

    class FakeClient:
        def __init__(self, _wrapper):
            self.scanner_ids = set()

        def connect(self, _host, _port, clientId):
            self.nextValidId(1)
            self.error(-1, 2129, "Avviso BNT1")

        def run(self):
            pass

        def disconnect(self):
            pass

        def reqScannerSubscription(self, req_id, scan, *_):
            if scan.scanCode not in {"MOST_ACTIVE", "MOST_ACTIVE_USD"}:
                self.error(req_id, 0, 10359, f"{scan.scanCode} non consentito", "")
                return
            self.scanner_ids.add(req_id)
            for conid, symbol in ((1, "GOOD"), (2, "DENIED")):
                contract = SimpleNamespace(
                    conId=conid, symbol=symbol, localSymbol=symbol, currency="USD",
                    exchange="SMART", primaryExchange="NASDAQ",
                )
                if scan.locationCode == REGIONS["US"][1]:
                    self.scannerData(req_id, conid - 1, SimpleNamespace(contract=contract), "", "", "", "")
            self.scannerDataEnd(req_id)

        def cancelScannerSubscription(self, req_id):
            assert req_id in self.scanner_ids
            self.error(req_id, 365, "Nessuna sottoscrizione scanner")

        def reqContractDetails(self, req_id, contract):
            self.contractDetails(req_id, SimpleNamespace(
                contract=contract, longName=contract.symbol, industry="Technology",
                category="", subcategory="", secIdList=[],
            ))
            self.contractDetailsEnd(req_id)

        def reqMarketDataType(self, _data_type):
            pass

        def reqMktData(self, req_id, contract, generic_ticks, *_):
            assert generic_ticks == "258"
            if contract.symbol == "GOOD":
                self.tickString(req_id, 47, "MKTCAP=3000;")
            else:
                self.error(req_id, 10358, "Dati fondamentali non consentiti")
                self.error(req_id, 10358, "Dati fondamentali non consentiti")

        def cancelMktData(self, _req_id):
            pass

    for module_name, attributes in {
        "ibapi": {},
        "ibapi.client": {"EClient": FakeClient},
        "ibapi.scanner": {"ScannerSubscription": SimpleNamespace},
        "ibapi.ticktype": {"TickTypeEnum": tick_types},
        "ibapi.wrapper": {"EWrapper": type("EWrapper", (), {})},
    }.items():
        module = ModuleType(module_name)
        vars(module).update(attributes)
        monkeypatch.setitem(sys.modules, module_name, module)

    def fake_sleep(seconds):
        assert seconds != 0.1, "Una richiesta già risolta non deve entrare nel ciclo di attesa"

    monkeypatch.setattr(ibkr_universe, "time", SimpleNamespace(
        sleep=fake_sleep, monotonic=lambda: 0.0,
    ))
    monkeypatch.setattr(ibkr_universe, "ibapi_installed", lambda: True)
    provider = IBKRUniverseProvider(
        Settings(ibkr_enabled=True, ibkr_universe_enabled=True), min_market_cap_m=500,
    )
    result = asyncio.run(provider.fetch())

    assert [row["symbol"] for row in result.data["instruments"]] == ["GOOD"]
    assert [warning["code"] for warning in result.data["warnings"]] == [2129]
    assert len(result.errors) == 2
    assert "10359" in result.errors[0]
    assert "HIGH_RETURN_ON_EQUITY (CN/EU/US)" in result.errors[0]
    assert "10358" in result.errors[1]
    assert "Richieste interessate: 1." in result.errors[1]

    def unexpected_connection(*_args, **_kwargs):
        raise AssertionError("Il provider deve riconoscere il tick rimosso prima di connettersi")

    monkeypatch.delattr(tick_types, "FUNDAMENTAL_RATIOS")
    monkeypatch.setattr(FakeClient, "connect", unexpected_connection)
    unavailable = asyncio.run(provider.fetch())
    assert not unavailable.data
    assert len(unavailable.errors) == 1
    assert "non supporta più i Fundamental Ratios" in unavailable.errors[0]


def test_ibkr_port_auto_detection_switches_between_live_and_paper(monkeypatch):
    from app.providers import ibkr_common

    assert ibkr_common.candidate_ibkr_ports(4001, auto_detect=True) == [4001, 4002, 7496, 7497]
    assert ibkr_common.candidate_ibkr_ports(7497, auto_detect=True) == [7497, 4001, 4002, 7496]
    assert ibkr_common.candidate_ibkr_ports(4001, auto_detect=False) == [4001]

    # Gateway Paper (4002) active even though .env configured 4001
    monkeypatch.setattr(ibkr_common, "is_tcp_port_open", lambda _host, port, timeout=0.35: port == 4002)
    probe = ibkr_common.probe_ibkr_connection("127.0.0.1", 4001, auto_detect=True)
    assert probe["connected"] is True
    assert probe["active_port"] == 4002
    assert probe["account_mode"] == "paper"
    assert probe["client_type"] == "IB Gateway"
    assert ibkr_common.resolve_ibkr_port("127.0.0.1", 4001, auto_detect=True) == 4002

    # TWS Live (7496) active
    monkeypatch.setattr(ibkr_common, "is_tcp_port_open", lambda _host, port, timeout=0.35: port == 7496)
    probe_tws = ibkr_common.probe_ibkr_connection("127.0.0.1", 4001, auto_detect=True)
    assert probe_tws["connected"] is True
    assert probe_tws["active_port"] == 7496
    assert probe_tws["account_mode"] == "live"
    assert probe_tws["client_type"] == "TWS"

    # Nothing reachable -> falls back to configured port
    monkeypatch.setattr(ibkr_common, "is_tcp_port_open", lambda _host, _port, timeout=0.35: False)
    assert ibkr_common.resolve_ibkr_port("127.0.0.1", 4001, auto_detect=True) == 4001
