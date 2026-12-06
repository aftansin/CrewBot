"""Разбор TAF на периоды и выбор тех, что действуют на заданный момент.

Правила (упрощённо, как их читает пилот):
* базовый период действует с начала TAF; каждая группа FM полностью заменяет всё, что было до неё;
* BECMG после начала перехода считается установившимся до следующего FM;
* TEMPO / PROB / INTER действуют только внутри своего окна.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

GROUP_RE = re.compile(r"^(FM\d{6}|BECMG|TEMPO|INTER|PROB\d{2})$")
HEADER_RE = re.compile(
    r"^(?:TAF\s+)?(?:AMD\s+|COR\s+|RTD\s+)*(?P<icao>[A-Z]{4})\s+"
    r"(?P<issue>\d{6})Z\s+(?P<valid>\d{4}/\d{4})"
)


@dataclass(slots=True)
class Period:
    kind: str          # BASE | FM | BECMG | TEMPO | PROB | INTER
    start: datetime
    end: datetime
    text: str
    active: bool = False


def _resolve(ddhh: str, anchor: datetime) -> datetime:
    """DDHH -> datetime (UTC) рядом с моментом выпуска TAF. Час 24 — это полночь следующих суток."""
    day, hour = int(ddhh[:2]), int(ddhh[2:4])
    extra = timedelta(0)
    if hour == 24:
        hour, extra = 0, timedelta(days=1)
    best = None
    for shift in (-1, 0, 1):
        month = anchor.month + shift
        year = anchor.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        try:
            cand = datetime(year, month, day, hour, tzinfo=UTC) + extra
        except ValueError:
            continue
        if cand >= anchor - timedelta(days=2) and (best is None or cand < best):
            best = cand
    if best is None:
        raise ValueError(ddhh)
    return best


def parse_taf(raw: str, now: datetime | None = None) -> list[Period] | None:
    """Возвращает периоды или None, если текст не похож на TAF."""
    tokens = raw.split()
    head = HEADER_RE.match(" ".join(tokens[:6]))
    if not head:
        return None
    now = now or datetime.now(UTC)
    issue_ddhhmm = head["issue"]
    # Момент выпуска: ближайший к "сейчас" день с таким числом.
    day, hour, minute = int(issue_ddhhmm[:2]), int(issue_ddhhmm[2:4]), int(issue_ddhhmm[4:])
    cands = []
    for shift in (-1, 0, 1):
        month = now.month + shift
        year = now.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        try:
            cands.append(datetime(year, month, day, hour, minute, tzinfo=UTC))
        except ValueError:
            continue
    anchor = min(cands, key=lambda c: abs(c - now))
    v_start, v_end = head["valid"].split("/")
    valid_start, valid_end = _resolve(v_start, anchor), _resolve(v_end, anchor)

    # Пропускаем заголовок: TAF [AMD|COR] ICAO DDHHMMZ DDHH/DDHH
    i = 0
    while i < len(tokens) and not re.fullmatch(r"\d{4}/\d{4}", tokens[i]):
        i += 1
    i += 1

    chunks: list[tuple[str, list[str]]] = [("BASE", [])]
    while i < len(tokens):
        tok = tokens[i]
        if GROUP_RE.match(tok):
            kind = "FM" if tok.startswith("FM") else ("PROB" if tok.startswith("PROB") else tok)
            words = [tok]
            # PROB30 TEMPO ... — одна группа
            if kind == "PROB" and i + 1 < len(tokens) and tokens[i + 1] == "TEMPO":
                i += 1
                words.append(tokens[i])
            chunks.append((kind, words))
        else:
            chunks[-1][1].append(tok)
        i += 1

    periods: list[Period] = []
    for kind, words in chunks:
        text = " ".join(words)
        if kind == "BASE":
            periods.append(Period("BASE", valid_start, valid_end, text))
        elif kind == "FM":
            ts = words[0][2:]
            start = _resolve(ts[:4], anchor).replace(minute=int(ts[4:]))
            periods.append(Period("FM", start, valid_end, text))
        else:
            win = next((w for w in words if re.fullmatch(r"\d{4}/\d{4}", w)), None)
            if win is None:
                periods.append(Period(kind, valid_start, valid_end, text))
                continue
            a, b = win.split("/")
            periods.append(Period(kind, _resolve(a, anchor), _resolve(b, anchor), text))
    # Конец FM — начало следующего FM.
    fms = [p for p in periods if p.kind in ("BASE", "FM")]
    for cur, nxt in zip(fms, fms[1:], strict=False):
        cur.end = nxt.start
    return periods


def mark_active(periods: list[Period], moment: datetime) -> bool:
    """Помечает периоды, действующие в момент ``moment``. False — TAF момент не покрывает."""
    if not periods or not (periods[0].start <= moment < max(p.end for p in periods)):
        return False
    base_like = [p for p in periods if p.kind in ("BASE", "FM") and p.start <= moment]
    if not base_like:
        return False
    prevailing = base_like[-1]
    prevailing.active = True
    for p in periods:
        if p.kind == "BECMG":
            p.active = prevailing.start <= p.start <= moment
        elif p.kind in ("TEMPO", "PROB", "INTER"):
            p.active = p.start <= moment < p.end and p.end > prevailing.start
    return True
