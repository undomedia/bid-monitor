import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from monitor import __main__ as cli
from monitor import filters
from monitor.collectors import board, g2b, search
from monitor.db import Store
from monitor.notify import build_messages

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))


def _future(days):
    return (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def api(items, total=None):
    return {"response": {"header": {"resultCode": "00", "resultMsg": "정상"},
                         "body": {"items": items, "totalCount": total if total is not None else len(items)}}}


BID_ITEMS = [
    {"bidNtceNo": "R26BK0001", "bidNtceOrd": "000", "bidNtceNm": "2026 시정 홍보영상 제작 용역",
     "ntceInsttNm": "서울특별시", "dminsttNm": "서울특별시 홍보기획관", "bidNtceDt": "2026-11-10 10:00:00",
     "bidClseDt": _future(5), "presmptPrce": "45000000", "ntceKindNm": "등록공고",
     "bidNtceDtlUrl": "https://www.g2b.go.kr/x?1", "cntrctCnclsMthdNm": "제한경쟁",
     "sucsfbidMthdNm": "협상에의한계약", "opengDt": "2026-11-20 11:00:00", "bfSpecRgstNo": "1234567",
     "stdNtceDocUrl": "https://g2b.example/std.pdf",
     "ntceSpecDocUrl1": "https://g2b.example/f1", "ntceSpecFileNm1": "제안요청서.hwp",
     "ntceSpecDocUrl2": "https://g2b.example/f2", "ntceSpecFileNm2": "과업지시서.pdf",
     "ntceSpecDocUrl3": "", "ntceSpecFileNm3": "", "ntceInsttOfclTelNo": "02-120"},
    {"bidNtceNo": "R26BK0002", "bidNtceOrd": "000", "bidNtceNm": "청사 CCTV 영상감시 시스템 유지보수",
     "ntceInsttNm": "OO구청", "bidNtceDt": "2026-11-10 11:00:00", "bidClseDt": _future(3)},
    {"bidNtceNo": "R26BK0003", "bidNtceOrd": "000", "bidNtceNm": "강당 영상장비 구매 설치",
     "ntceInsttNm": "OO대학교", "bidNtceDt": "2026-11-10 12:00:00", "bidClseDt": _future(3)},
    {"bidNtceNo": "R26BK0004", "bidNtceOrd": "000", "bidNtceNm": "청사 청소 용역",
     "ntceInsttNm": "OO공단", "bidNtceDt": "2026-11-10 12:00:00", "bidClseDt": _future(3)},
    {"bidNtceNo": "R26BK0005", "bidNtceOrd": "001", "bidNtceNm": "관광 유튜브 숏폼 콘텐츠 제작",
     "ntceInsttNm": "한국관광공사", "bidNtceDt": "2026-11-09 09:00:00", "bidClseDt": "2026-11-01 10:00:00",
     "asignBdgtAmt": "120000000", "ntceKindNm": "변경공고"},
]
PRESPEC_ITEMS = [
    {"bfSpecRgstNo": "1234567", "prdctClsfcNoNm": "2027 기관 홍보 동영상 제작", "orderInsttNm": "국민연금공단",
     "rlDminsttNm": "국민연금공단", "rcptDt": "2026-11-10 09:00:00", "opninRgstClseDt": _future(4),
     "asignBdgtAmt": "80000000",
     "specDocFileUrl1": "https://g2b.example/s1", "specDocFileNm1": "사전규격 제안요청서(안).hwpx"},
]
PLAN_ITEMS = [
    {"orderPlanUntyNo": "P2026-77", "bizNm": "다큐멘터리 촬영 및 제작", "orderInsttNm": "국립중앙박물관",
     "orderYm": "202612", "sumOrderAmt": "300000000", "nticeDt": "2026-11-08"},
]


def test_parse_stages():
    src = {"id": "t", "name": "n", "category": "입찰공고"}
    n = g2b.parse_bid(BID_ITEMS[0], src)
    assert n.uid == "R26BK0001-000" and n.amount == 45_000_000
    assert n.org == "서울특별시 (수요: 서울특별시 홍보기획관)" and n.posted == "2026-11-10"
    assert g2b.parse_bid(BID_ITEMS[4], src).kind == "변경공고"
    assert [f["name"] for f in n.files] == ["입찰공고서(표준)", "제안요청서.hwp", "과업지시서.pdf"]
    assert n.info["추정가격"] == "45,000,000원" and n.info["낙찰방법"] == "협상에의한계약"
    assert n.info["개찰일시"] == "2026-11-20 11:00" and n.info["사전규격번호"] == "1234567"
    p = g2b.parse_prespec(PRESPEC_ITEMS[0], {"id": "p", "name": "n", "category": "사전규격"})
    assert p.title == "2027 기관 홍보 동영상 제작" and p.deadline
    assert p.files == [{"name": "사전규격 제안요청서(안).hwpx", "url": "https://g2b.example/s1"}]
    pl = g2b.parse_plan(PLAN_ITEMS[0], {"id": "pl", "name": "n", "category": "발주계획"})
    assert pl.kind == "발주예정 2026-12" and pl.amount == 300_000_000
    assert pl.info["발주금액"] == "300,000,000원"


def test_items_shapes():
    assert g2b._items(api({"item": PLAN_ITEMS[0]}))[0] == [PLAN_ITEMS[0]]
    assert g2b._items(api({"item": PLAN_ITEMS}))[0] == PLAN_ITEMS
    with pytest.raises(RuntimeError):
        g2b._items({"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE KEY IS NOT REGISTERED"}}})


def test_filter_keeps_video_drops_equipment():
    src = {"id": "t", "name": "n", "category": "입찰공고"}
    kept = filters.apply([g2b.parse_bid(i, src) for i in BID_ITEMS], {}, SETTINGS)
    titles = [n.title for n in kept]
    assert titles == ["2026 시정 홍보영상 제작 용역", "관광 유튜브 숏폼 콘텐츠 제작"]


class FakeResp:
    def __init__(self, payload=None, content=b""):
        self._p, self.content, self.text = payload, content, json.dumps(payload or {})
        self.status_code = 200
    def raise_for_status(self): pass
    def json(self): return self._p


class FakeSession:
    def __init__(self): self.calls = []
    def get(self, url, params=None, **kw):
        self.calls.append((url, params))
        if "BidPublicInfoService" in url: return FakeResp(api(BID_ITEMS))
        if "HrcspSsstndrd" in url: return FakeResp(api(PRESPEC_ITEMS))
        if "OrderPlan" in url: return FakeResp(api(PLAN_ITEMS))
        if "news.google.com" in url: return FakeResp(content=RSS)
        raise AssertionError(url)


RSS = """<?xml version="1.0"?><rss><channel>
<item><title>OO시, 시민 참여 영상 공모전 개최 - 지역일보</title><link>https://news.example/1</link>
<pubDate>Mon, 10 Nov 2026 01:00:00 GMT</pubDate><source url="x">지역일보</source></item>
<item><title>OO기관 홍보영상 제작해드립니다 저렴 - 광고</title><link>https://news.example/2</link>
<pubDate>Mon, 10 Nov 2026 01:00:00 GMT</pubDate></item>
</channel></rss>""".encode()


def test_rss_parse():
    items = search.parse_rss(RSS, {"id": "g", "name": "뉴스"})
    assert items[0].title == "OO시, 시민 참여 영상 공모전 개최" and items[0].org == "지역일보"


def test_board_auto_detect():
    html = """<html><body><nav><a href="/a">공고 메뉴입니다</a></nav>
    <table><tr><td><table>
      <tr><th>번호</th><th>제목</th><th>등록일</th></tr>
      <tr><td>3</td><td><a href="view?id=3">2026 홍보영상 제작업체 견적 공고</a></td><td>2026.11.10</td></tr>
      <tr><td>2</td><td><a href="javascript:goView('2')">청사 청소 용역 공고</a></td><td>2026.11.09</td></tr>
      <tr><td>1</td><td><a href="view?id=1">영상 공모전 안내</a></td><td>2026-11-01 ~ 2026-11-30</td></tr>
    </table></td></tr></table></body></html>"""
    src = {"id": "b", "url": "https://org.example/board/list", "category": "제작 의뢰·공모",
           "link_regex": r"goView\('(\d+)'\)", "link_template": "https://org.example/board/view?id={0}"}
    items = board.extract(html, src)
    assert [n.title for n in items] == ["2026 홍보영상 제작업체 견적 공고", "청사 청소 용역 공고", "영상 공모전 안내"]
    assert items[0].url == "https://org.example/board/view?id=3"
    assert items[1].url == "https://org.example/board/view?id=2"
    assert items[2].posted == "2026-11-01" and items[2].deadline == "2026-11-30"


def test_end_to_end(tmp_path, monkeypatch):
    fake = FakeSession()
    monkeypatch.setattr("monitor.collectors.base._session", fake)
    monkeypatch.setenv("G2B_SERVICE_KEY", "abc%2Bdef")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text((ROOT / "web" / "index.html").read_text(encoding="utf-8"))
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "settings.yaml").write_text((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    sources = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    sources["sources"] = [dict(s, enabled=True) for s in sources["sources"]
                          if s["id"] in ("g2b_plan", "g2b_prespec", "g2b_bid", "gnews_requests")]
    (cfg / "sources.yaml").write_text(yaml.safe_dump(sources, allow_unicode=True))

    sent = []
    monkeypatch.setattr(cli.notify, "notify", lambda new, s: sent.append(new) or [])

    assert cli.main(["--config", str(cfg), "run", "--no-analyze"]) == 0
    assert sent == []                                   # 첫 수집은 알림 없음
    data = json.loads((tmp_path / "docs" / "data.json").read_text(encoding="utf-8"))
    cats = sorted({n["category"] for n in data["notices"]})
    assert cats == ["발주계획", "사전규격", "입찰공고", "제작 의뢰·공모"]
    assert all(s["ok"] for s in data["sources"])
    assert fake.calls[0][1]["serviceKey"] == "abc+def"   # Encoding 키 → Decoding
    # 광고성 뉴스 제목은 걸러짐(‘해드립니다’는 네이버 소스에만 적용되므로 키워드 기준만 확인)
    assert any("영상 공모전" in n["title"] for n in data["notices"])

    # 두 번째 실행: 새 공고 하나 추가 → 그것만 알림
    BID_ITEMS.append({"bidNtceNo": "R26BK0009", "bidNtceOrd": "000", "bidNtceNm": "축제 스케치 영상 촬영",
                      "ntceInsttNm": "OO문화재단", "bidNtceDt": "2026-11-11 09:00:00", "bidClseDt": _future(9)})
    try:
        assert cli.main(["--config", str(cfg), "run", "--no-analyze"]) == 0
    finally:
        BID_ITEMS.pop()
    assert [n.title for n in sent[0]] == ["축제 스케치 영상 촬영"]


def test_failure_isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("G2B_SERVICE_KEY", raising=False)
    store = Store(tmp_path / "x.db")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("x")
    args = type("A", (), {"only": None, "days": None, "no_notify": True, "no_analyze": True, "verbose": False})()
    cli.cmd_run(args, {"db_path": "x.db"}, [{"id": "g2b_bid", "type": "g2b", "stage": "bid"}])
    st = Store(tmp_path / "x.db").statuses()["g2b_bid"]
    assert st["ok"] is True and st["skipped"] is True      # 키 없음 = 실패가 아니라 '설정 전'


def test_message_split():
    src = {"id": "t", "name": "n", "category": "입찰공고"}
    many = [g2b.parse_bid({**BID_ITEMS[0], "bidNtceNo": str(i)}, src) for i in range(80)]
    msgs = build_messages(many, "https://dash.example")
    assert len(msgs) > 1 and all(len(m) <= 4000 for m in msgs)
    assert "새 공고 80건" in msgs[0]


def test_key_error_is_reported():
    with pytest.raises(RuntimeError, match="활용신청"):
        g2b._items({"OpenAPI_ServiceResponse": {"cmmMsgHeader": {
            "errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnAuthMsg": "등록되지 않은 서비스키",
            "returnReasonCode": "30"}}})


def test_s2b_parse_real_page():
    from monitor.collectors import s2b
    html = (ROOT / "tests" / "fixtures" / "s2b_list.html").read_text(encoding="utf-8")
    items = s2b.parse(html, {"id": "s2b"})
    assert len(items) == 10
    n = next(i for i in items if "주례여고" in i.title)
    assert n.org == "주례여자고등학교" and n.posted == "2026-11-11" and n.deadline == "2026-11-13 11:00"
    assert "estimateCode=202611111655416" in n.url and n.category == "학교장터"
    kept = filters.apply(items, {}, SETTINGS)
    titles = " ".join(k.title for k in kept)
    assert "냉난방기" not in titles and "영상조명 임대" not in titles and "주례여고" in titles


def test_redact_hides_keys(monkeypatch):
    monkeypatch.setenv("G2B_SERVICE_KEY", "abcdef1234567890")
    msg = "HTTPError: 403 for url: https://x/y?serviceKey=abcdef1234567890&pageNo=1 (abcdef1234567890)"
    out = cli.redact(msg)
    assert "abcdef1234567890" not in out and "serviceKey=***" in out


def test_board_url_contains_and_title_strip():
    html = """<ul><li><a href="/kor/pr/release?postId=1">EBS 보도자료 제목입니다</a><span>2026.11.11</span></li>
    <li><a href="/kor/notice/announce?postId=2">콘텐츠 제작사 공모 2026-10-28 조회 1,234</a><span>2026.10.28</span></li></ul>"""
    src = {"id": "e", "url": "https://about.ebs.co.kr/kor/main/index", "url_contains": "/notice/announce",
           "title_strip": r"\s*20\d\d-\d\d-\d\d\s*조회\s*[\d,]+\s*$"}
    items = board.extract(html, src)
    assert [n.title for n in items] == ["콘텐츠 제작사 공모"]


def test_s2b_detail_files_and_info():
    from monitor.collectors import s2b
    html = """<script>var contractDay = '20261113~20261120';</script>
    <table><tr><td class="td_dark_blue">분류</td><td><select><option>행사</option><option selected>기타 일반용역</option></select></td></tr>
    <tr><td class="td_dark_blue">주요 요청사항</td><td><textarea>1. 영상 편집 제작: 5분
 - 컷편집, 색보정</textarea></td></tr>
    <tr><td class="td_dark_blue">관련서류첨부</td><td>
      <a href="javascript:fileDownload('행사 영상 자막.pptx','20261111165541606813.pptx');">[행사 영상 자막.pptx]</a></td></tr></table>"""
    files, info = s2b.parse_detail(html)
    assert files[0]["name"] == "행사 영상 자막.pptx"
    assert "UNIQUEFILENAME=20261111165541606813.pptx" in files[0]["url"]
    assert info["계약기간"] == "2026-11-13 ~ 2026-11-20" and info["분류"] == "기타 일반용역"
    assert info["요청사항"].startswith("1. 영상 편집 제작")


def test_store_updates_files_for_existing(tmp_path):
    from monitor.models import Notice
    st = Store(tmp_path / "d.db")
    n = Notice(source_id="s2b", source_name="학교장터", category="학교장터", title="홍보영상 제작", url="u", uid="1")
    assert len(st.add([n], "2026-11-11 10:00")) == 1
    n2 = Notice(source_id="s2b", source_name="학교장터", category="학교장터", title="홍보영상 제작", url="u", uid="1",
                files=[{"name": "a.hwp", "url": "x"}], info={"계약기간": "2026-11-13 ~ 2026-11-20"})
    assert st.add([n2], "2026-11-12 07:00") == []          # 새 공고 아님 → 알림 없음
    row = st.recent(36500)[0]
    assert row["files"][0]["name"] == "a.hwp" and row["first_seen"] == "2026-11-11 10:00"


def test_board_link_mode_and_detail_deadline():
    src = {"id": "c", "url": "https://www.contestkorea.com/sub/list.php?x=1", "link_mode": True,
           "url_contains": "Txt_bcode=031210001&str_no=", "title_strip": r"^(?:\d+\.\s*)?(?:\S+•\S+\s+)*"}
    html = """<a href="/sub/view.php?int_gbn=1&Txt_bcode=031210001&str_no=1">사진•영상•영화제 광명역 AI 영상 공모전</a>
              <a href="/sub/view.php?int_gbn=1&Txt_bcode=030110001&str_no=3">문학 공모</a>
              <a href="/faq?x=1">자주 묻는 질문 2024.10.06</a>"""
    items = board.extract(html, src)
    assert [n.title for n in items] == ["광명역 AI 영상 공모전"]
    assert board.detail_deadline("<p>접수기간 : 2026.11.01 ~ 2026.12.15</p>") == "2026-12-15"


def test_datagokr_generic_collector(monkeypatch):
    from monitor.collectors import datagokr
    payload = api([{"bidNo": "K-1", "bidNm": "물관리 홍보영상 제작 용역", "insttNm": "한국수자원공사",
                    "regDt": "2026-11-12 10:00:00", "bidEndDt": "2026-11-20 18:00:00", "presmptPrce": "30000000"}])
    calls = []

    class S:
        def get(self, url, params=None, timeout=None):
            calls.append(params)
            return FakeResp(payload)
    monkeypatch.setattr("monitor.collectors.datagokr.session", lambda: S())
    monkeypatch.setenv("G2B_SERVICE_KEY", "k")
    src = {"id": "kwater_bid", "type": "datagokr", "name": "수자원공사", "url": "https://x/getBid",
           "date_params": {"start": "bgnDt", "end": "endDt"}}
    n = datagokr.collect(src, 3650)[0]
    assert (n.title, n.org, n.uid, n.amount, n.category) == ("물관리 홍보영상 제작 용역", "한국수자원공사", "K-1", 30_000_000, "입찰공고")
    assert n.deadline == "2026-11-20 18:00" and "bgnDt" in calls[0]


def test_datagokr_xml_response(monkeypatch):
    from monitor.collectors import datagokr
    xml = """<?xml version="1.0" encoding="UTF-8"?><response><header><resultCode>00</resultCode></header>
    <body><items><item><bidNm>경마 홍보영상 제작</bidNm><bidNo>KRA-7</bidNo><regDt>20261112</regDt></item></items>
    <totalCount>1</totalCount></body></response>"""
    err = """<?xml version="1.0"?><OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</errMsg>
    <returnAuthMsg>등록되지 않은 서비스키</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"""
    resp = {"t": xml}

    class R:
        status_code = 200
        @property
        def text(self): return resp["t"]
    monkeypatch.setattr("monitor.collectors.datagokr.session", lambda: type("S", (), {"get": lambda *a, **k: R()})())
    monkeypatch.setenv("G2B_SERVICE_KEY", "k")
    n = datagokr.collect({"id": "kra_bid", "name": "한국마사회", "url": "https://x"}, 3650)[0]
    assert n.title == "경마 홍보영상 제작" and n.uid == "KRA-7" and n.posted == "2026-11-12"
    resp["t"] = err
    with pytest.raises(RuntimeError, match="활용신청"):
        datagokr.collect({"id": "kra_bid", "name": "한국마사회", "url": "https://x"}, 30)


def test_fmt_dt_digit_dates():
    assert g2b._fmt_dt("20261112") == "2026-11-12"
    assert g2b._fmt_dt("202611121030") == "2026-11-12 10:30"
    assert g2b._fmt_dt("2026-11-12 10:30:00") == "2026-11-12 10:30"


def test_kepco_collector(monkeypatch):
    from monitor.collectors import kepco
    payload = {"data": [{"no": "K-2026-1", "name": "발전소 홍보영상 제작 용역", "companyId": "COM04",
                         "placeName": "한국남부발전(주)", "noticeDate": "20261112",
                         "bidAttendReqCloseDatetime": "202611201000", "presumedPrice": "50000000",
                         "competitionType": "Limited", "bidType": "Nego", "itemType": "Service",
                         "filenlink1": "https://srm.kepco.net/f/1", "filename1": "제안요청서.hwp"}]}
    seen = {}

    class S:
        def get(self, url, params=None, timeout=None):
            seen.update(params)
            return FakeResp(payload)
    monkeypatch.setattr("monitor.collectors.kepco.session", lambda: S())
    monkeypatch.setenv("KEPCO_API_KEY", "k")
    n = kepco.collect({"id": "kepco_bid"}, 14)[0]
    assert (n.title, n.org, n.posted, n.deadline) == ("발전소 홍보영상 제작 용역", "한국남부발전(주)", "2026-11-12", "2026-11-20 10:00")
    assert seen["noticeBeginDate"] and seen["noticeEndDate"] and seen["apiKey"] == "k"
    assert n.source_name == "한국남부발전" and n.amount == 50_000_000 and n.kind == "용역"
    assert n.info["계약방법"] == "제한경쟁" and n.info["낙찰방법"] == "협상에 의한 계약"
    assert n.files == [{"name": "제안요청서.hwp", "url": "https://srm.kepco.net/f/1"}]


def test_missing_key_is_skipped_not_failed(tmp_path, monkeypatch):
    monkeypatch.delenv("NAVER_CLIENT_ID", raising=False)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("x")
    args = type("A", (), {"only": None, "days": None, "no_notify": True, "no_analyze": True, "verbose": False})()
    cli.cmd_run(args, {"db_path": "x.db"}, [{"id": "naver_requests", "type": "naver", "queries": ["a"]}])
    st = Store(tmp_path / "x.db").statuses()["naver_requests"]
    assert st["ok"] is True and st["skipped"] is True


def test_g2b_response_error_is_reported():
    with pytest.raises(RuntimeError, match="범위"):
        g2b._items({"nkoneps.com.response.ResponseError": {"header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}})


def test_datagokr_month_param_and_key_name(monkeypatch):
    from monitor.collectors import datagokr
    calls = []

    class S:
        def get(self, url, params=None, timeout=None):
            calls.append(dict(params))
            return FakeResp(api([]))
    monkeypatch.setattr("monitor.collectors.datagokr.session", lambda: S())
    monkeypatch.setenv("G2B_SERVICE_KEY", "k")
    datagokr.collect({"id": "kra_bid", "name": "마사회", "url": "https://x", "key_param": "ServiceKey",
                      "month_param": "notice_month"}, 40)
    months = [c["notice_month"] for c in calls]
    assert len(months) >= 2 and months == sorted(months) and all(len(m) == 6 for m in months)
    assert calls[0]["ServiceKey"] == "k" and "serviceKey" not in calls[0]


def test_fetch_attachments_02(monkeypatch):
    from monitor.models import Notice
    seen = {}
    payload = api([{"bidNtceNo": "R26BK1", "bidNtceOrd": "000", "eorderDocDivNm": "제안요청서",
                    "eorderAtchFileNm": "제안요청서.hwp", "eorderAtchFileUrl": "https://g2b.example/f1"},
                   {"bidNtceNo": "R26BK1", "bidNtceOrd": "000", "atchFileNm": "공고문.pdf",
                    "atchFileUrl": "https://g2b.example/f2"}])

    class S:
        def get(self, url, params=None, timeout=None):
            seen.update(params); seen["url"] = url
            return FakeResp(payload)
    monkeypatch.setattr("monitor.collectors.g2b.session", lambda: S())
    monkeypatch.setenv("G2B_SERVICE_KEY", "k")
    n = Notice(source_id="g2b_bid", source_name="", category="입찰공고", title="t", url="", uid="R26BK1-000")
    files = g2b.fetch_attachments(n, {"id": "g2b_bid"})
    assert seen["inqryDiv"] == 2 and seen["bidNtceNo"] == "R26BK1" and seen["bidNtceOrd"] == "000"
    assert seen["url"].endswith("getBidPblancListInfoAtchFileInfo02")
    assert [f["name"] for f in files] == ["[제안요청서] 제안요청서.hwp", "공고문.pdf"]


def test_s2b_supplier_mode_filter():
    from monitor.collectors import s2b
    def page(mode, region=""):
        sel = f"<select name='limit_region_l1'><option>선택</option><option selected>{region}</option></select>" if region else ""
        return f"<script>var estimateCompany = '{mode}';</script>{sel}"
    src = {"allowed_regions": ["서울", "인천", "경기"]}
    for html, want in [(page("1"), ""), (page("2"), "공급업체 지정"),
                       (page("3", "경기"), ""), (page("3", "경북"), "참가가능지역 제한: 경북")]:
        _, info = s2b.parse_detail(html)
        assert s2b._exclude_reason(info, src) == want
    # 기본(allowed_regions 없음): 공급업체 지정만 빼고, 지역 제한 공고는 남겨 화면에서 고르게 함
    for html, want in [(page("2"), "공급업체 지정"), (page("3", "경북"), "")]:
        _, info = s2b.parse_detail(html)
        assert s2b._exclude_reason(info, {}) == want
    _, info = s2b.parse_detail(page("3", "인천"))
    assert info["견적제출"] == "지역제한 (인천)" and info["참가가능지역"] == "인천"


def test_plan_order_month_has_year():
    from monitor.collectors import g2b
    n = g2b.parse_plan({"bizNm": "홍보영상 제작", "orderYear": "2027", "orderMnth": "1", "orderPlanUntyNo": "P1"},
                       {"id": "g2b_plan", "name": "나라장터 발주계획", "category": "발주계획"})
    assert n.info["발주예정"] == "2027-01" and n.kind == "발주예정 2027-01"


def test_bid_limits_and_flags(monkeypatch):
    from monitor.collectors import g2b
    from monitor.models import Notice

    class R:
        status_code = 200
        def __init__(self, items): self._p = {"response": {"body": {"items": items, "totalCount": len(items)}}}
        def json(self): return self._p

    class S:
        def get(self, url, params=None, timeout=None):
            if url.endswith("PrtcptPsblRgn02"):
                return R([{"prtcptPsblRgnNm": "인천광역시"}, {"prtcptPsblRgnNm": "경기도"}])
            return R([{"lcnsLmtNm": "소프트웨어사업자(컴퓨터관련서비스사업)/1468"}])

    monkeypatch.setattr(g2b, "session", lambda: S())
    monkeypatch.setenv("G2B_SERVICE_KEY", "k")
    n = Notice(source_id="g", source_name="g", category="입찰공고", title="t", url="u", uid="R26BK1-000")
    got = g2b.fetch_limits(n, {})
    assert got["참가지역제한"] == "인천광역시, 경기도"
    assert got["업종제한"] == "소프트웨어사업자(컴퓨터관련서비스사업)"
    assert got["_조건확인"] == "1"
    flags = g2b._bid_flags({"arsltCmptYn": "Y", "pqEvalYn": "N"})
    assert "실적제한" in flags and "PQ심사" not in flags


def test_alert_subscribers_and_matching(monkeypatch):
    from monitor import alerts
    from monitor.models import Notice
    subs = alerts.parse_subscribers(
        "# 주석\n이메일=a@b.com; 이름=언두; 키워드=홍보영상,유튜브; 제외=교육; 지역=서울,인천,경기; 최소=1000; 탭=입찰,학교장터\n"
        "카톡=010-1234-5678; 탭=낙찰결과\n잘못된 줄\n")
    assert len(subs) == 2
    s = subs[0]
    assert s.tabs == ["입찰공고", "학교장터"] and s.min_won == 10_000_000 and s.regions == ["서울", "인천", "경기"]
    mk = lambda **kw: Notice(**{"source_id": "x", "source_name": "x", "category": "입찰공고", "title": "시청 홍보영상 제작",
                                "url": "u", "amount": 30_000_000, **kw})
    assert alerts.matches(s, mk())
    assert not alerts.matches(s, mk(title="홍보영상 교육 제작"))                     # 제외어
    assert not alerts.matches(s, mk(amount=5_000_000))                              # 최소 금액 미만
    assert alerts.matches(s, mk(amount=None))                                       # 금액 모르면 통과
    assert not alerts.matches(s, mk(info={"참가지역제한": "대구광역시"}))             # 지역 불일치
    assert alerts.matches(s, mk(info={"참가지역제한": "경기도, 강원특별자치도"}))
    assert not alerts.matches(s, mk(category="사전규격"))                           # 탭
    assert subs[1].phone == "01012345678" and alerts.matches(subs[1], mk(category="낙찰결과"))
    html_ = alerts.email_html(s, [mk(info={"참가지역제한": "경기도", "실적제한": "예"})], "https://x")
    assert "지역제한(경기)" in html_ and "실적제한" in html_ and "3,000만원" in html_

    # 발송 설정이 없으면 아무것도 보내지 않고 오류도 없음
    monkeypatch.setenv("ALERT_SUBSCRIBERS", "이메일=a@b.com")
    for k in ("SMTP_USER", "SMTP_PASSWORD", "SOLAPI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert alerts.send_alerts([mk()], "") == []


def test_parse_award_result():
    from monitor.collectors import g2b
    n = g2b.parse_result({"bidNtceNo": "R26BK1", "bidNtceOrd": "000", "bidNtceNm": "홍보영상 제작", "dminsttNm": "OO시",
                          "bidwinnrNm": "(주)언두", "sucsfbidAmt": "45000000", "sucsfbidRate": "87.745",
                          "prtcptCnum": "12", "rlOpengDt": "2026-12-01 11:00:00", "fnlSucsfDate": "2026-12-03"},
                         {"id": "g2b_result", "name": "나라장터 낙찰결과", "category": "낙찰결과"})
    assert n.info["낙찰업체"] == "(주)언두" and n.info["낙찰률"] == "87.745%" and n.info["참가업체수"] == "12곳"
    assert n.info["입찰공고번호"] == "R26BK1-000" and n.amount == 45_000_000 and n.posted == "2026-12-03"


def test_kwater_fields_from_config(monkeypatch):
    import yaml
    from monitor.collectors import datagokr
    src = next(s for s in yaml.safe_load(open("config/sources.yaml"))["sources"] if s["id"] == "kwater_bid")

    class R:
        status_code = 200
        text = "{}"
        def json(self):
            return {"response": {"header": {"resultCode": "00"}, "body": {"totalCount": 1, "items": [{
                "tndrPblancNm": "2027년 물관리 홍보영상 제작 용역", "tndrPbanno": "K-1", "cntrctDeptNm": "본사 계약팀",
                "tndrPblancDe": datetime.now().strftime("%Y%m%d"), "tndrPblancEnddt": "202701051000", "tndrPlnprc": "50000000"}]}}}

    from datetime import datetime
    monkeypatch.setattr(datagokr, "session", lambda: type("S", (), {"get": lambda self, *a, **k: R()})())
    monkeypatch.setenv("G2B_SERVICE_KEY", "k")
    got = datagokr.collect(src, 3)
    assert got and got[0].title.startswith("2027년 물관리 홍보영상") and got[0].amount == 50_000_000
    assert got[0].url == "https://ebid.kwater.or.kr" and got[0].org == "한국수자원공사"


def test_parse_nuri_bid_fields():
    from monitor.collectors.g2b import parse_bid
    src = {"id": "nuri_bid", "name": "누리장터", "category": "입찰공고", "home": "https://nuri.g2b.go.kr"}
    n = parse_bid({"bidNtceNo": "R26BK0001", "bidNtceOrd": "000", "ntceNm": "2027시즌 축구단 영상제작 대행 업체선정",
                   "ntceInsttNm": "재단법인 축구단", "nticeDt": "2026-12-10 10:00:00", "bidClseDt": "2026-12-24 17:00:00",
                   "refAmt": "80000000", "cntrctMthdNm": "제한경쟁", "ntceDivNm": "등록공고",
                   "ntceSpecDocUrl1": "https://example.com/a.hwp", "ntceSpecDocNm1": "제안요청서.hwp"}, src)
    assert n.title.startswith("2027시즌 축구단 영상제작") and n.posted == "2026-12-10"
    assert n.amount == 80_000_000 and n.url == "https://nuri.g2b.go.kr" and n.kind == ""
    assert n.files == [{"name": "제안요청서.hwp", "url": "https://example.com/a.hwp"}]
    assert n.info["계약방법"] == "제한경쟁" and n.org == "재단법인 축구단"
