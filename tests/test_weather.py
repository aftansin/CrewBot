from datetime import UTC, datetime

from app.weather.service import render_taf, to_icao
from app.weather.taf import mark_active, parse_taf

TAF = (
    "TAF ULLI 061100Z 0612/0718 21005MPS 9999 BKN030 TEMPO 0612/0618 4000 -SHRA "
    "BECMG 0620/0622 VRB02MPS CAVOK FM070600 24006MPS 6000 OVC010 PROB30 TEMPO 0709/0714 1500 -SN"
)
NOW = datetime(2026, 12, 6, 11, 30, tzinfo=UTC)


def _active(moment):
    periods = parse_taf(TAF, now=NOW)
    assert mark_active(periods, moment)
    return [p.text.split()[0] for p in periods if p.active]


def test_evening_arrival_uses_base_tempo_and_established_becmg():
    assert _active(datetime(2026, 12, 6, 15, tzinfo=UTC)) == ["21005MPS", "TEMPO"]
    assert _active(datetime(2026, 12, 6, 21, tzinfo=UTC)) == ["21005MPS", "BECMG"]


def test_fm_replaces_everything_before_it():
    assert _active(datetime(2026, 12, 7, 8, tzinfo=UTC)) == ["FM070600"]
    assert _active(datetime(2026, 12, 7, 10, tzinfo=UTC)) == ["FM070600", "PROB30"]


def test_outside_validity_is_reported():
    periods = parse_taf(TAF, now=NOW)
    assert not mark_active(periods, datetime(2026, 12, 9, tzinfo=UTC))
    text = render_taf(TAF, datetime(2026, 12, 9, tzinfo=UTC))
    assert "не покрывает" in text


def test_rendering_marks_active_part_bold_underlined():
    text = render_taf(TAF, datetime(2026, 12, 7, 8, tzinfo=UTC))
    assert "<b><u>FM070600 24006MPS 6000 OVC010</u></b>" in text
    assert "<b><u>21005MPS" not in text


def test_garbage_is_returned_escaped():
    assert render_taf("<script>", datetime(2026, 12, 7, tzinfo=UTC)) == "&lt;script&gt;"


def test_icao_lookup():
    assert to_icao("SVO") == "UUEE" and to_icao("uuee") == "UUEE" and to_icao("XXX") is None
