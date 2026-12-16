from data.pipelines.pipeline import build_weekly_report_email


def test_no_source_events_are_reported_as_unknown_not_zero(monkeypatch):
    monkeypatch.setenv("REPORT_EMAIL_TO", "ops@example.com")

    report = build_weekly_report_email(
        week_start="2026-11-30",
        status="no_data",
        rows_loaded=0,
        rows_rejected=0,
        source_metrics={
            "business_data_state": "no_source_events",
            "rows_extracted": 0,
            "event_type_counts": {
                "inbound_order_created": 0,
                "outbound_order_created": 0,
                "stock_waste_registered": 0,
                "stock_threshold_triggered": 0,
                "ingredient_price_variance_detected": 0,
            },
            "expected_location_count": 7,
            "distinct_location_count": 0,
            "distinct_locations_seen": [],
            "locations_without_events": ["CO-MDE-01", "US-MIA-01"],
            "watermark_from": "2026-11-09T00:00:00+00:00",
            "watermark_to": "2026-12-07T00:00:00+00:00",
        },
        report_rows=[],
    )

    assert "NO SOURCE DATA" in report["subject"]
    assert "NO SOURCE ACTIVITY RECEIVED" in report["html"]
    assert "UNKNOWN, not zero" in report["html"]
    assert "0 of 7" in report["html"]
    assert "missing telemetry" in report["html"].lower()
    assert "Purchase cost" not in report["html"]


def test_visual_report_contains_kpi_cards_and_email_safe_charts(monkeypatch):
    monkeypatch.setenv("REPORT_EMAIL_TO", "ops@example.com")

    report = build_weekly_report_email(
        week_start="2026-11-30",
        status="completed",
        rows_loaded=2,
        rows_rejected=0,
        source_metrics={
            "business_data_state": "available",
            "rows_extracted": 20,
            "expected_location_count": 7,
            "distinct_location_count": 2,
            "distinct_locations_seen": ["CO-MDE-01", "US-MIA-01"],
            "locations_without_events": [],
            "event_type_counts": {
                "inbound_order_created": 8,
                "stock_waste_registered": 3,
                "stock_threshold_triggered": 4,
                "ingredient_price_variance_detected": 5,
            },
        },
        report_rows=[
            {
                "location_id": "CO-MDE-01",
                "country": "CO",
                "currency": "COP",
                "total_purchase_cost": 100000,
                "total_waste_cost": 10000,
                "waste_ratio": 0.1,
                "stockout_events_count": 2,
                "price_alert_events_count": 3,
            },
            {
                "location_id": "US-MIA-01",
                "country": "US",
                "currency": "USD",
                "total_purchase_cost": 250,
                "total_waste_cost": 25,
                "waste_ratio": 0.1,
                "stockout_events_count": 1,
                "price_alert_events_count": 2,
            },
        ],
    )

    html = report["html"]
    assert "Locations reporting" in html
    assert "Source events" in html
    assert "Rows published" in html
    assert "Purchase vs waste by location" in html
    assert "Waste ratio by location" in html
    assert "Operational alerts by location" in html
    assert "Financial summary by currency" in html
    assert "COP" in html and "USD" in html
    assert "CO-MDE-01" in html and "US-MIA-01" in html
    assert "role='presentation'" in html


def test_report_escapes_untrusted_location_text(monkeypatch):
    monkeypatch.setenv("REPORT_EMAIL_TO", "ops@example.com")

    report = build_weekly_report_email(
        week_start="2026-11-30",
        status="completed",
        rows_loaded=1,
        rows_rejected=0,
        source_metrics={
            "rows_extracted": 1,
            "expected_location_count": 1,
            "distinct_location_count": 1,
        },
        report_rows=[
            {
                "location_id": "<script>alert(1)</script>",
                "country": "CO",
                "currency": "COP",
                "total_purchase_cost": 10,
                "total_waste_cost": 1,
                "waste_ratio": 0.1,
                "stockout_events_count": 0,
                "price_alert_events_count": 0,
            }
        ],
    )

    assert "<script>" not in report["html"]
    assert "&lt;script&gt;" in report["html"]
