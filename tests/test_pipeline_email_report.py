from data.pipelines import pipeline


def test_weekly_report_defaults_to_owner_email(monkeypatch):
    monkeypatch.delenv("REPORT_EMAIL_TO", raising=False)
    monkeypatch.delenv("WEEKLY_REPORT_EMAIL_TO", raising=False)
    assert pipeline.get_report_recipients() == ["roldansilvi@gmail.com"]


def test_empty_week_explains_missing_data_without_internal_metrics():
    payload = pipeline.build_weekly_report_email(
        week_start="2026-11-30", status="completed", rows_loaded=0, rows_rejected=0,
        source_metrics={"rows_extracted": 0, "expected_location_count": 7, "locations_without_events": ["internal-id"]},
    )

    assert "30 Nov 2026 to 06 Dec 2026" in payload["subject"]
    for body in (payload["html"], payload["text"]):
        assert "No inventory activity was received" in body
        assert "0 of 7 locations have published results." in body
        assert "therefore unknown" in body
        assert "internal-id" not in body
        assert "rows_extracted" not in body


def test_partial_week_displays_only_published_results(monkeypatch):
    monkeypatch.setenv("REPORT_EMAIL_TO", "roldansilvi@gmail.com")
    payload = pipeline.build_weekly_report_email(
        week_start="2026-11-02", status="partial", rows_loaded=1, rows_rejected=2,
        source_metrics={"expected_location_count": 7},
        report_rows=[{"location_id": "CO-MDE-01", "country": "CO", "currency": "COP",
                      "total_purchase_cost": "20000", "total_waste_cost": 0,
                      "stockout_events_count": 0, "price_alert_events_count": 1}],
    )

    assert payload["to"] == ["roldansilvi@gmail.com"]
    for body in (payload["html"], payload["text"]):
        assert "Partial cost and waste results" in body
        assert "1 of 7 locations" in body
        assert "COP 20,000.00" in body
        assert "COP 0.00" in body
        assert "Unavailable" in body
        assert "Records excluded because they could not be processed: 2." in body
    assert "Purchases and waste by restaurant" in payload["html"]
    assert 'width="100.0%"' in payload["html"]
    assert "Purchases and waste by restaurant" not in pipeline.build_weekly_report_email(
        week_start="2026-11-02", status="completed", rows_loaded=0, rows_rejected=0,
        source_metrics={"rows_extracted": 0},
    )["html"]
