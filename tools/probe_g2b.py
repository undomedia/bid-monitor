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


def award() -> None:
    """낙찰정보서비스: 주소·기능 이름 후보를 차례로 시험해 응답 항목을 기록."""
    end = datetime.now(); start = end - timedelta(days=2)
    rng = {"inqryDiv": 1, "inqryBgnDt": start.strftime("%Y%m%d%H%M"), "inqryEndDt": end.strftime("%Y%m%d%H%M")}
    first_no = None
    for base in ("https://apis.data.go.kr/1230000/as/ScsbidInfoService", "https://apis.data.go.kr/1230000/ScsbidInfoService"):
        for op, extra in (("getScsbidListSttusServc", rng), ("getOpengResultListInfoServc", rng),
                          ("getScsbidListSttusServcPPSSrch", {**rng, "bidNtceNm": "영상"}),
                          ("getOpengResultListInfoServcPPSSrch", {**rng, "bidNtceNm": "영상"})):
            key = unquote(os.environ.get("G2B_SERVICE_KEY", "").strip())
            try:
                r = session().get(f"{base}/{op}", params={"serviceKey": key, "type": "json", "pageNo": 1, "numOfRows": 5, **extra}, timeout=60)
                txt = r.text
                try:
                    items, total = _items(r.json())
                    print(f"\n## {base.split('/')[-1]} {op}: HTTP {r.status_code}, 전체 {total}건")
                    if items:
                        print("- 항목: " + ", ".join(sorted(items[0].keys())))
                        for it in items[:3]:
                            print("    · " + show(it)[:900])
                        first_no = first_no or (items[0].get("bidNtceNo"), items[0].get("bidNtceOrd"))
                except Exception as e:  # noqa: BLE001
                    print(f"\n## {base.split('/')[-1]} {op}: HTTP {r.status_code} {type(e).__name__} {str(e)[:150]} | {txt[:200]!r}")
            except Exception as e:  # noqa: BLE001
                print(f"\n## {base} {op}: 연결 실패 {type(e).__name__}")
        if first_no:
            for op in ("getOpengResultListInfoOpengCompt", "getOpengResultListInfoServcOpengCompt"):
                key = unquote(os.environ.get("G2B_SERVICE_KEY", "").strip())
                r = session().get(f"{base}/{op}", params={"serviceKey": key, "type": "json", "pageNo": 1, "numOfRows": 10,
                                                          "bidNtceNo": first_no[0], "bidNtceOrd": first_no[1] or "000"}, timeout=60)
                try:
                    items, total = _items(r.json())
                    print(f"\n## {op} ({first_no}): 전체 {total}건")
                    if items:
                        print("- 항목: " + ", ".join(sorted(items[0].keys())))
                        for it in items[:5]:
                            print("    · " + show(it)[:600])
                except Exception as e:  # noqa: BLE001
                    print(f"\n## {op}: HTTP {r.status_code} {type(e).__name__} {str(e)[:150]} | {r.text[:200]!r}")
            break


def nuri() -> None:
    """누리장터 민간입찰공고: 기능 이름·조회 기준별로 건수를 비교."""
    end = datetime.now()
    key = unquote(os.environ.get("G2B_SERVICE_KEY", "").strip())
    for base in ("https://apis.data.go.kr/1230000/ao/PrvtBidNtceService", "https://apis.data.go.kr/1230000/ao/PrvtBidNtceService02",
                 "https://apis.data.go.kr/1230000/PrvtBidNtceService"):
        for op in ("getPrvtBidPblancListInfoServc", "getPrvtBidPblancListInfoThng", "getPrvtBidPblancListInfoEtc",
                   "getPrvtBidPblancListInfoServc02", "getPrvtBidPblancListInfoCnstwk"):
            for div, days in ((1, 7), (2, 7), (1, 60)):
                start = end - timedelta(days=days)
                try:
                    r = session().get(f"{base}/{op}", params={"serviceKey": key, "type": "json", "pageNo": 1, "numOfRows": 3,
                                                              "inqryDiv": div, "inqryBgnDt": start.strftime("%Y%m%d%H%M"),
                                                              "inqryEndDt": end.strftime("%Y%m%d%H%M")}, timeout=40)
                    items, total = _items(r.json())
                    print(f"- {base.split('/')[-1]} {op} 기준{div} {days}일: {total}건"
                          + (f" | 항목: {', '.join(sorted(items[0].keys()))[:700]}" if items and div == 1 and days == 7 else "")
                          + (f" | 예: {items[0].get('bidNtceNm') or items[0].get('ntceNm')}" if items else ""))
                except Exception as e:  # noqa: BLE001
                    print(f"- {base.split('/')[-1]} {op} 기준{div}: {type(e).__name__} {str(e)[:90]}")
                    if "Timeout" in type(e).__name__ or "Connection" in type(e).__name__:
                        print("  → 공공데이터포털에 연결되지 않아 점검 중단"); return
                    break


def main() -> None:
    if not os.environ.get("G2B_SERVICE_KEY"):
        print("G2B_SERVICE_KEY 없음"); return
    if "nuri" in sys.argv:
        nuri()
    if "award" in sys.argv:
        award()
    if "nuri" in sys.argv or "award" in sys.argv:
        return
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
