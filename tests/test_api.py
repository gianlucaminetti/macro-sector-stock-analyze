def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "ibkr" in response.json()["providers"]


def test_dashboard_assets_are_local_and_include_new_analysis_views(client):
    html = client.get("/").text
    assert "cdn.plot.ly" not in html
    assert "/static/js/vendor/plotly-2.35.2.min.js" in html
    assert 'id="inflationChart"' in html
    assert 'id="goldChart"' in html
    assert 'id="businessCycle"' in html
    assert 'id="peerMatrix"' in html
    assert 'id="portfolioAllocation"' in html
    assert 'id="portfolioCapital"' in html
    assert 'id="portfolioLeverage"' in html
    assert 'id="portfolioDefaultMargin"' in html
    assert html.index('id="settings"') < html.index('id="macro"')
    assert html.index('href="#settings"') < html.index('href="#macro"')


def test_news_section_filters_items_strictly_above_seventy_percent(client):
    javascript = client.get("/static/js/app.js").text
    assert "const NEWS_DISPLAY_RELEVANCE_THRESHOLD = 0.70;" in javascript
    assert "Number(x.decayed_relevance || 0) > NEWS_DISPLAY_RELEVANCE_THRESHOLD" in javascript
    assert "Nessuna news con rilevanza superiore al 70%" in javascript


def test_dashboard_bootstraps_demo_analysis(client):
    response = client.get("/api/dashboard")
    assert response.status_code == 200
    data = response.json()
    assert data["demo"] is True
    assert data["data_label"] == "DATI DIMOSTRATIVI — NON REALI"
    assert data["sectors"]
    assert data["stocks"]
    assert "business_cycle" in data["macro"]
    assert all(source["demo"] is True for source in data["sources"])
    assert client.get("/api/backtest").json()["executed"] is False


def test_exports_and_stock_detail(client):
    dashboard = client.get("/api/dashboard").json()
    ticker = dashboard["stocks"][0]["ticker"]
    detail = client.get(f"/api/stocks/{ticker}")
    assert detail.status_code == 200
    assert detail.json()["mode"] == "demo"
    assert client.get("/api/export/csv").content.startswith(b"\xef\xbb\xbf")
    assert b"DATI DIMOSTRATIVI" in client.get("/api/export/json").content
    assert b"DATI DIMOSTRATIVI" in client.get("/api/export/html").content.upper()


def test_settings_validation_rejects_bad_weights(client):
    settings = client.get("/api/settings").json()
    settings["sector_weights"]["macro_fit"] = 0.9
    response = client.put("/api/settings", json=settings)
    assert response.status_code == 422


def test_what_if_recalculates_without_persisting(client):
    client.get("/api/dashboard")
    history_before = client.get("/api/history").json()
    response = client.post(
        "/api/simulate",
        json={"inflation_delta_pp": 1.0, "energy_geopolitical_risk": 90},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["persisted"] is False
    assert result["comparison"]
    assert result["audit"]["method"] == "ricalcolo deterministico in memoria"
    assert client.get("/api/history").json() == history_before


def test_what_if_validates_shock_bounds(client):
    assert client.post("/api/simulate", json={"inflation_delta_pp": 11}).status_code == 422


def test_portfolio_endpoint_returns_auditable_fully_allocated_hypothesis(client):
    response = client.get("/api/portfolio")
    assert response.status_code == 200
    portfolio = response.json()
    assert round(sum(item["weight_pct"] for item in portfolio["allocations"]), 2) == 100
    assert portfolio["audit"]["expected_returns_used"] is False
    assert portfolio["audit"]["llm_used"] is False
    assert portfolio["audit"]["orders_generated"] is False
    assert "non è consulenza finanziaria" in portfolio["disclaimer"]

    sizing = client.post(
        "/api/portfolio/size",
        json={"capital": 25_000, "leverage_multiplier": 2, "default_initial_margin_pct": 50},
    )
    assert sizing.status_code == 200
    assert sizing.json()["capital"] == 25_000
    assert sizing.json()["orders_generated"] is False
    assert sizing.json()["leverage_multiplier"] == 2
    assert sizing.json()["default_initial_margin_pct"] == 50
    assert client.post("/api/portfolio/size", json={"capital": 0}).status_code == 422
    assert client.post("/api/portfolio/size", json={"capital": 1000, "margin_requirements": {"TEST": 0}}).status_code == 422


def test_backtest_refuses_unreliable_fixture(client):
    data = client.get("/api/backtest").json()
    assert data["executed"] is False
    assert data["status"] == "evidenza insufficiente"


def test_legacy_watchlist_endpoint_has_been_removed(client):
    assert client.get("/api/market-data").status_code == 404


def test_refresh_runs_in_background_and_streams_progress(client):
    response = client.post("/api/refresh")
    assert response.status_code == 202
    job = response.json()
    assert job["status"] == "queued"
    stream = client.get(job["stream_url"])
    assert stream.status_code == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert "event: progress" in stream.text
    assert "event: complete" in stream.text
    assert '"percent": 100' in stream.text
    status = client.get(f"/api/refresh/status?job_id={job['job_id']}")
    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert status.json()["percent"] == 100


def test_refresh_status_rejects_unknown_job(client):
    assert client.get("/api/refresh/status?job_id=missing").status_code == 404


def test_ibkr_status_declares_read_only_and_valid_market_type(client):
    data = client.get("/api/providers/ibkr/status").json()
    assert data["requested_market_data_type"] in [1, 2, 3, 4]
    assert data["universe_enabled"] is True
    assert "watchlist_path" not in data
    assert data["read_only_implementation"] is True
    assert data["order_methods_present"] is False
    assert "connected" in data
    assert "candidate_ports" in data
    assert "status_label" in data
    assert "auto_detect_port" in data


def test_ui_pages_include_ibkr_status_indicator(client):
    assert 'id="ibkrStatusPill"' in client.get("/").text
    scouting_html = client.get("/etf-scouting").text
    assert 'id="ibkrStatusPill"' in scouting_html
    assert 'id="batchCompletionBar"' in scouting_html
    assert 'id="completeAllBatchesBtn"' in scouting_html
    assert 'id="stopBatchesBtn"' in scouting_html
