"""나라장터 입찰공고 API 점검: 공고에 담긴 모든 항목 이름과, 참가가능지역·면허(업종)제한 기능의 응답을 기록한다.

GitHub Actions 에서 G2B_SERVICE_KEY 로 실행. 인증키와 담당자 개인정보(이름·전화·메일)는 기록하지 않는다.
"""
from __future__ import annotations

import os
import re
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
    """누리장터 민간입찰공고: 하루 단위로 기능별 건수, 최근 2주 용역 중 '영상' 공고 목록."""
    key = unquote(os.environ.get("G2B_SERVICE_KEY", "").strip())
    base = "https://apis.data.go.kr/1230000/ao/PrvtBidNtceService"
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    def call(op, t1, t2, page=1, rows=100):
        r = session().get(f"{base}/{op}", params={"serviceKey": key, "type": "json", "pageNo": page, "numOfRows": rows,
                                                  "inqryDiv": 1, "inqryBgnDt": t1.strftime("%Y%m%d%H%M"),
                                                  "inqryEndDt": t2.strftime("%Y%m%d%H%M")}, timeout=40)
        return _items(r.json())

    for span in (1, 2, 3, 5):                   # 한 번에 조회 가능한 기간 찾기
        try:
            _, total = call("getPrvtBidPblancListInfoServc", today - timedelta(days=span), today - timedelta(minutes=1))
            print(f"- 기간 {span}일: 정상 ({total}건)")
        except Exception as e:  # noqa: BLE001
            print(f"- 기간 {span}일: {str(e)[:60]}")
    for op in ("getPrvtBidPblancListInfoServc", "getPrvtBidPblancListInfoThng", "getPrvtBidPblancListInfoCnstwk",
               "getPrvtBidPblancListInfoEtc"):
        counts = []
        for d in range(1, 8):
            t1 = today - timedelta(days=d)
            try:
                _, total = call(op, t1, t1 + timedelta(hours=23, minutes=59))
                counts.append(f"{t1:%m/%d} {total}")
            except Exception as e:  # noqa: BLE001
                counts.append(f"{t1:%m/%d} 오류({str(e)[:30]})")
        print(f"- {op}: " + ", ".join(counts))
    found, fields = [], ""
    for d in range(1, 15):
        t1 = today - timedelta(days=d)
        for page in range(1, 6):
            try:
                items, total = call("getPrvtBidPblancListInfoServc", t1, t1 + timedelta(hours=23, minutes=59), page)
            except Exception:  # noqa: BLE001
                break
            if items and not fields:
                fields = ", ".join(sorted(items[0].keys()))
                print(f"- 항목(뒷부분): {fields[850:]}")
            for it in items:
                title = it.get("bidNtceNm") or it.get("ntceNm") or ""
                if re.search("영상제작", title) and not found:
                    print("- 예시: " + ", ".join(f"{k}={v}" for k, v in sorted(it.items())
                                                 if v and not k.startswith(("ofcl", "apt")))[:1500])
                if re.search("영상|홍보|촬영|유튜브|콘텐츠", title):
                    found.append(f"{t1:%m/%d} {title} | {it.get('ntceInsttNm') or it.get('dminsttNm') or ''}")
            if page * 100 >= total or not items:
                break
    print(f"## 최근 2주 누리장터 용역 중 영상·홍보 관련 {len(found)}건")
    for f in found[:30]:
        print(f"- {f[:160]}")


def kwater() -> None:
    """수자원공사 용역 공고: 날짜 형식과 영상·홍보 관련 제목 확인."""
    key = unquote(os.environ.get("G2B_SERVICE_KEY", "").strip())
    r = session().get("https://apis.data.go.kr/B500001/ebid/tndr3/servcList",
                      params={"serviceKey": key, "type": "json", "_type": "json", "pageNo": 1, "numOfRows": 200,
                              "searchDt": datetime.now().strftime("%Y%m")}, timeout=60)
    items, total = _items(r.json())
    print(f"- 수자원공사 이번 달 {total}건, 날짜 예: {[it.get('tndrPblancDe') for it in items[:3]]}")
    hits = [it.get("tndrPblancNm", "") for it in items if re.search("영상|홍보|촬영|콘텐츠|유튜브|미디어", it.get("tndrPblancNm", ""))]
    print(f"- 영상·홍보 관련 {len(hits)}건: {hits[:10]}")
    print(f"- 제목 예: {[it.get('tndrPblancNm') for it in items[:8]]}")


def main() -> None:
    if not os.environ.get("G2B_SERVICE_KEY"):
        print("G2B_SERVICE_KEY 없음"); return
    if "kwater" in sys.argv:
        kwater(); return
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
