"""나라장터 입찰공고 API 점검: 공고에 담긴 모든 항목 이름과, 참가가능지역·면허(업종)제한 기능의 응답을 기록한다.

GitHub Actions 에서 G2B_SERVICE_KEY 로 실행. 인증키와 담당자 개인정보(이름·전화·메일)는 기록하지 않는다.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.collectors.base import session  # noqa: E402
from monitor.collectors.g2b import STAGES, _items  # noqa: E402

BASE = STAGES["bid"]["base_url"]
SKIP = ("ofcl", "tel", "email", "fax")


def call(op: str, **params):
    key = unquote(os.environ.get("G2B_SERVICE_KEY", "").strip())
    p = {"serviceKey": key, "type": "json", "pageNo": 1, "numOfRows": 100, **params}
    r = session().get(f"{BASE}/{op}", params=p, timeout=60)
    try:
        return _items(r.json())
    except Exception as e:  # noqa: BLE001
        return [], f"{r.status_code} {type(e).__name__} {r.text[:200]}"


def show(it: dict) -> str:
    return ", ".join(f"{k}={str(v)[:60]}" for k, v in sorted(it.items()) if v not in ("", None) and not any(s in k.lower() for s in SKIP))


def main() -> None:
    if not os.environ.get("G2B_SERVICE_KEY"):
        print("G2B_SERVICE_KEY 없음"); return
    end = datetime.now(); start = end - timedelta(days=1)
    items, total = call(STAGES["bid"]["operation"], inqryDiv=1,
                        inqryBgnDt=start.strftime("%Y%m%d%H%M"), inqryEndDt=end.strftime("%Y%m%d%H%M"))
    print(f"# 입찰공고 원본 {total}건")
    if not items:
        return
    print("## 전체 항목 이름 (" + str(len(items[0])) + "개)")
    print(", ".join(sorted(items[0].keys())))
    picks = [it for it in items if any(w in str(it.get("bidNtceNm", "")) for w in ("영상", "홍보", "촬영", "콘텐츠", "유튜브"))][:4] or items[:3]
    for it in picks:
        no, ord_ = it.get("bidNtceNo"), it.get("bidNtceOrd")
        print(f"\n## {it.get('bidNtceNm')} ({no}-{ord_})")
        print("- 값: " + show(it))
        for op in ("getBidPblancListInfoPrtcptPsblRgn02", "getBidPblancListInfoLicenseLimit02"):
            rows, _ = call(op, inqryDiv=2, bidNtceNo=no, bidNtceOrd=ord_)
            print(f"- {op}: {len(rows) if isinstance(rows, list) else rows}건")
            for r in (rows if isinstance(rows, list) else [])[:5]:
                print("    · " + show(r))


if __name__ == "__main__":
    main()
