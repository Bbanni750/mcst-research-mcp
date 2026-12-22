"""가중치 변수 찾기 — 실제 MDSS 서식(2026-12-12 공연예술조사 2017~2025)을 흉내 낸 변수 목록."""

from __future__ import annotations

import pytest

from mcst_stat_mcp.local.codebook import Variable
from mcst_stat_mcp.local.store import detect_weight


def _cols(variables):
    return {v.name.casefold() for v in variables}


@pytest.mark.parametrize(
    ("variables", "expected"),
    [
        # 변수명이 WT·WT2·wt1 (2018~2025 대부분)
        ([Variable("ID", "응답자ID"), Variable("WT", "")], "WT"),
        ([Variable("ID", "응답자ID"), Variable("WT2", "가중치2")], "WT2"),
        ([Variable("ID", "응답자ID"), Variable("wt1", "")], "wt1"),
        # 변수명은 번호, 항목명이 '가중치' (2017 조사 등)
        ([Variable("P1", "응답자ID"), Variable("P337", "가중치")], "P337"),
        # 변수명은 번호, 항목명이 'WT'·'WT2' (2019 기준 공연단체·공연시설) ← 전에는 못 찾음
        ([Variable("P1", "응답자ID"), Variable("P8", "WT")], "P8"),
        ([Variable("P1", "응답자ID"), Variable("P357", "WT2")], "P357"),
        # 항목명에 '가중치'가 들어간 긴 이름
        ([Variable("P1", "응답자ID"), Variable("P9", "최종 가중치(모집단 추정)")], "P9"),
        # 가중치처럼 보이지 않는 변수는 고르지 않는다
        ([Variable("P1", "응답자ID"), Variable("P2", "WTO 가입 여부"), Variable("P3", "wtp 지불의사")], None),
    ],
)
def test_detect_weight(variables, expected):
    assert detect_weight(variables, _cols(variables)) == expected


def test_weight_must_exist_in_data():
    variables = [Variable("P1", "응답자ID"), Variable("P8", "WT")]
    assert detect_weight(variables, {"p1"}) is None
