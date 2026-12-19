"""extract._validate 사건명/당사자 정규화 회귀 테스트."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import csv_store as cs
from src.extract import _validate


def test_plaintiffless_caption_gets_unknown_plaintiff_prefix():
    # 회귀: 4:26-cv-16227 은 CourtListener 사건명이 "v. Oz" 로만 내려온다.
    out = _validate({
        cs.COL_TITLE: "v. Oz",
        cs.COL_DOCKET: "4:26-cv-16227",
        cs.COL_DEFENDANT: "Oz",
        cs.COL_COUNTRY: "미국",
    })
    assert out[cs.COL_TITLE] == "미확인 원고 v. Oz"
    assert out[cs.COL_PLAINTIFF] == ""
    assert out[cs.COL_DEFENDANT] == "Oz"
    assert out[cs.COL_DOCKET] == "4:26-cv-16227"


def test_leading_vs_variant_is_normalized():
    out = _validate({cs.COL_TITLE: "vs. Acme Corp.", cs.COL_COUNTRY: "미국"})
    assert out[cs.COL_TITLE] == "미확인 원고 v. Acme Corp."
    assert out[cs.COL_DEFENDANT] == "Acme Corp."
    assert out[cs.COL_PLAINTIFF] == ""


def test_plaintiff_is_filled_from_caption_when_missing():
    out = _validate({
        cs.COL_TITLE: "Trisal v. Airline Tariff Publishing Company",
        cs.COL_COUNTRY: "미국",
    })
    assert out[cs.COL_PLAINTIFF] == "Trisal"
    assert out[cs.COL_DEFENDANT] == "Airline Tariff Publishing Company"
    assert out[cs.COL_TITLE] == "Trisal v. Airline Tariff Publishing Company"


def test_placeholder_plaintiff_is_not_filled_from_caption():
    out = _validate({
        cs.COL_TITLE: "미확인 원고 v. Midjourney",
        cs.COL_COUNTRY: "미국",
    })
    assert out[cs.COL_PLAINTIFF] == ""
    assert out[cs.COL_DEFENDANT] == "Midjourney"


def test_title_is_built_from_parties_when_missing():
    out = _validate({
        cs.COL_PLAINTIFF: "Foo Authors",
        cs.COL_DEFENDANT: "Bar AI",
        cs.COL_COUNTRY: "미국",
    })
    assert out[cs.COL_TITLE] == "Foo Authors v. Bar AI"


def test_existing_plaintiff_is_preserved():
    out = _validate({
        cs.COL_TITLE: "Trisal v. Airline Tariff Publishing Company",
        cs.COL_PLAINTIFF: "Trisal (individual)",
        cs.COL_DEFENDANT: "Airline Tariff Publishing Company",
        cs.COL_COUNTRY: "미국",
    })
    assert out[cs.COL_PLAINTIFF] == "Trisal (individual)"
