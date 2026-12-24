"""Controllo prezzi e orari: funzioni pure (nessuna rete, nessun database)."""
from datetime import datetime, timezone

import price_watch as pw


def test_period_monthly_outside_summer():
    assert pw.period_key(datetime(2026, 12, 3, 10, tzinfo=timezone.utc)) == "2026-12"
    assert pw.period_key(datetime(2026, 12, 28, 10, tzinfo=timezone.utc)) == "2026-12"
    assert pw.next_check(datetime(2026, 12, 21, tzinfo=timezone.utc)) == "2027-01-01"


def test_period_twice_a_month_june_to_september():
    assert pw.period_key(datetime(2027, 6, 2, tzinfo=timezone.utc)) == "2027-06-a"
    assert pw.period_key(datetime(2027, 6, 16, tzinfo=timezone.utc)) == "2027-06-b"
    assert pw.next_check(datetime(2027, 6, 2, tzinfo=timezone.utc)) == "2027-06-15"
    assert pw.next_check(datetime(2027, 9, 20, tzinfo=timezone.utc)) == "2027-10-01"


def test_relevant_lines_keeps_prices_and_hours_only():
    page = """<html><head><title>x</title><script>var p='€99';</script></head><body>
      <h1>La nostra cantina</h1><p>Una storia di famiglia.</p>
      <ul><li>Degustazione Grecale: €45</li><li>Aperti lun–sab 9:00–18:00</li></ul>
      <p>Degustazione Grecale: €45</p></body></html>"""
    lines = pw.relevant_lines(page)
    assert lines == ["Degustazione Grecale: €45", "Aperti lun–sab 9:00–18:00"]


def test_hash_ignores_order_and_case():
    assert pw.lines_hash(["A €1", "b 9:00"]) == pw.lines_hash(["B 9:00", "a €1"])
    assert pw.lines_hash(["A €1"]) != pw.lines_hash(["A €2"])


def test_parse_claude_json():
    d = pw.parse_claude_json('Ecco:\n{"changed": true, "price": "**€50**", "hours": "", "note": "aumentato"}')
    assert d == {"changed": True, "price": "**€50**", "hours": "", "note": "aumentato"}


def test_seed_has_fifteen_wineries_with_links():
    assert len(pw.WINERIES) == 15
    assert all(w["url"].startswith("https://") for w in pw.WINERIES)
