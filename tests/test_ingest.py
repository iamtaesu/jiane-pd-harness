"""주차·D+N·나이 계산."""

import datetime as dt

import pytest
from jianepd.ingest import d_plus, week_number

BIRTH = dt.date(2025, 3, 2)  # 표본 출생일(conftest의 SAMPLE_BIRTH와 같은 가상 값)


def test_d_plus():
    assert d_plus(BIRTH, BIRTH) == 1
    assert d_plus(dt.date(2026, 11, 20), BIRTH) == 629
    assert d_plus(dt.date(2026, 11, 26), BIRTH) == 635
    assert d_plus(dt.date(2026, 12, 4), BIRTH) == 643
    assert d_plus(dt.datetime(2026, 11, 20, 23, 59), BIRTH) == 629


def test_week_number():
    assert week_number(dt.date(2026, 11, 20), BIRTH) == 89
    assert week_number(dt.date(2026, 11, 27), BIRTH) == 90
    assert week_number(dt.date(2026, 12, 25), BIRTH) == 94
    assert week_number(dt.date(2027, 1, 8), BIRTH) == 96


def test_age_text_birthday_and_day_before():
    from jianepd.ingest import age_text

    assert age_text(BIRTH, dt.date(2026, 11, 2)) == "만 20개월"  # 생일 날짜 당일: 0일 대신 만 N개월
    assert age_text(BIRTH, dt.date(2026, 11, 1)) == "19개월 30일"  # 전날(10.2부터 30일)
    assert age_text(BIRTH, dt.date(2026, 11, 20)) == "20개월 18일"
    assert age_text(BIRTH, BIRTH) == "만 0개월"
    assert age_text(BIRTH, dt.datetime(2025, 4, 2, 9, 0)) == "만 1개월"
    assert age_text(BIRTH, dt.date(2026, 11, 3)) == "20개월 1일"
    with pytest.raises(ValueError):
        age_text(BIRTH, dt.date(2025, 3, 1))
