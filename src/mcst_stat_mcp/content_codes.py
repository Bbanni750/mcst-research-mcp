"""콘텐츠 분야 품목별 코드북(한국문화관광연구원 「콘텐츠산업 동향 인덱스」 부록): 7개 분류, 관세청 10자리 품목번호 54개.

- 품목번호는 2012년과 2022년에 바뀌었다. 같은 물건의 옛 번호와 새 번호가 겹쳐 쓰이지 않으므로 모두 더해도 두 번 세지 않는다.
- 관세청 API는 6자리로 물으면 10자리 품목으로 나뉘어 온다. 그래서 6자리로 묶어 부르고 코드북에 있는 10자리만 남긴다.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any


@cache
def book() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "data" / "content_codes.json").read_text("utf-8"))


def norm(s: str) -> str:
    return "".join(ch for ch in str(s).lower() if ch.isalnum())


ALIASES = {"음반": "음반물", "앨범": "음반물", "cd": "음반물", "응원도구": "콘서트 응원도구", "응원봉": "콘서트 응원도구", "굿즈": "콘서트 응원도구", "포카": "포토카드", "영상": "영상물",
           "영화": "영상물", "dvd": "영상물", "책": "서적", "도서": "서적", "잡지": "잡지 및 정기간행물", "정기간행물": "잡지 및 정기간행물", "신문": "잡지 및 정기간행물", "게임": "게임용품", "게임기": "게임용품"}


def find_category(value: str) -> dict[str, Any]:
    v = norm(value)
    v = norm(ALIASES.get(v, v))
    for c in book()["categories"]:
        if v in (norm(c["name"]), c["id"]):
            return c
    raise ValueError(f"'{value}' 분류를 찾지 못했습니다. 다음 가운데 하나를 쓰세요: " + ", ".join(c["name"] for c in book()["categories"]))


def period(code: dict[str, Any]) -> str:
    a, z = code["from"], code["to"]
    return "모든 시기" if not a and not z else f"{a}년부터" if not z else f"{z}년까지" if not a else f"{a}~{z}년"


def prefixes(categories: list[dict[str, Any]], first_year: int, last_year: int) -> list[str]:
    """부를 6자리 번호. 그 기간에 쓰이지 않은 번호는 뺀다(바뀐 해는 앞뒤 번호를 모두 부른다)."""
    return sorted({k["hs"][:6] for c in categories for k in c["codes"]
                   if (not k["from"] or int(k["from"]) <= last_year) and (not k["to"] or int(k["to"]) >= first_year)})
