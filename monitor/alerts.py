"""맞춤 알림: 사람마다 조건(키워드·지역·금액·탭)에 맞는 새 공고만 골라 메일·카카오톡으로 보낸다.

받는 사람 목록은 공개 저장소에 두지 않고 GitHub 비밀값 ALERT_SUBSCRIBERS 에 넣는다. 한 줄에 한 사람:

    이메일=a@b.com; 이름=언두미디어; 키워드=홍보영상,유튜브; 제외=; 지역=서울,인천,경기; 최소=1000; 최대=; 탭=입찰공고,사전규격; 카톡=01012345678

- 비워 둔 조건은 '제한 없음'. 금액은 만원 단위. '#' 으로 시작하는 줄은 무시.
- 메일: SMTP_USER(보내는 Gmail 주소) + SMTP_PASSWORD(구글 앱 비밀번호). SMTP_HOST 를 비우면 Gmail 로 간주.
- 카카오톡(알림톡, 선택): 솔라피(SOLAPI_API_KEY, SOLAPI_API_SECRET) + 카카오 채널(KAKAO_PF_ID) + 승인된 템플릿(KAKAO_TEMPLATE_ID).
  SOLAPI_FROM(등록된 발신번호)을 넣으면 카톡 실패 시 문자로 대신 보냄.

알림톡 템플릿 (솔라피에서 이 글 그대로 검수 신청. 변수 이름이 아래 kakao_variables 와 같아야 함):

    [영상공고 모니터] 맞춤 공고 알림

    #{이름}님, 설정하신 조건에 맞는 새 공고가 #{건수}건 등록되었습니다.

    ■ 공고명: #{공고명}
    ■ 기관: #{기관}
    ■ 마감: #{마감}

    전체 목록은 아래 버튼에서 확인하세요.

    버튼: 웹링크 '공고 보기' → https://undomedia.github.io/bid-monitor/
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import smtplib
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.mime.text import MIMEText

from .collectors.base import session
from .models import Notice

FIELDS = {"이메일": "email", "메일": "email", "이름": "name", "키워드": "keywords", "제외": "excludes",
          "지역": "regions", "최소": "min_won", "최대": "max_won", "탭": "tabs", "카톡": "phone", "전화": "phone"}

# 탭 이름을 조금 다르게 적어도 알아듣도록
TAB_ALIAS = {"입찰": "입찰공고", "사전": "사전규격", "발주": "발주계획", "학교": "학교장터", "방송": "방송사 공모",
             "공모": "공모전", "낙찰": "낙찰결과", "의뢰": "제작 의뢰·공모"}

REGION_SHORT = [("서울", "서울"), ("부산", "부산"), ("대구", "대구"), ("인천", "인천"), ("광주", "광주"), ("대전", "대전"),
                ("울산", "울산"), ("세종", "세종"), ("경기", "경기"), ("강원", "강원"), ("충청북", "충북"), ("충북", "충북"),
                ("충청남", "충남"), ("충남", "충남"), ("전라북", "전북"), ("전북", "전북"), ("전라남", "전남"), ("전남", "전남"),
                ("경상북", "경북"), ("경북", "경북"), ("경상남", "경남"), ("경남", "경남"), ("제주", "제주")]


@dataclass
class Subscriber:
    email: str = ""
    name: str = ""
    phone: str = ""
    keywords: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)
    tabs: list[str] = field(default_factory=list)
    min_won: int = 0
    max_won: int = 0

    @property
    def label(self) -> str:
        return self.name or (self.email.split("@")[0] if self.email else self.phone[-4:])


def _split(v: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,/·]", v) if x.strip()]


def _tab(t: str) -> str:
    for k, v in TAB_ALIAS.items():
        if t.startswith(k):
            return v
    return t


def short_region(name: str) -> str:
    for key, short in REGION_SHORT:
        if key in name:
            return short
    return name


def parse_subscribers(text: str) -> list[Subscriber]:
    subs = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        s = Subscriber()
        for part in line.split(";"):
            if "=" not in part:
                continue
            k, v = (x.strip() for x in part.split("=", 1))
            attr = FIELDS.get(k)
            if not attr or not v:
                continue
            if attr in ("keywords", "excludes"):
                setattr(s, attr, _split(v))
            elif attr == "regions":
                s.regions = [short_region(r) for r in _split(v)]
            elif attr == "tabs":
                s.tabs = [_tab(t) for t in _split(v)]
            elif attr in ("min_won", "max_won"):
                digits = re.sub(r"[^\d]", "", v)
                setattr(s, attr, int(digits) * 10_000 if digits else 0)
            elif attr == "phone":
                s.phone = re.sub(r"[^\d]", "", v)
            else:
                setattr(s, attr, v)
        if s.email or s.phone:
            subs.append(s)
    return subs


def notice_regions(n: Notice) -> list[str]:
    """공고의 참가 가능 지역(짧은 이름). 비어 있으면 지역 제한 없음."""
    i = n.info or {}
    raw = i.get("참가지역제한") or i.get("참가가능지역") or ""
    if not raw:
        m = re.search(r"지역제한 \((.+)\)", i.get("견적제출", ""))
        raw = m.group(1) if m else ""
    return [short_region(r) for r in _split(raw)]


def matches(s: Subscriber, n: Notice) -> bool:
    if s.tabs and n.category not in s.tabs:
        return False
    text = f"{n.title} {n.org}"
    if s.keywords and not any(k in text for k in s.keywords):
        return False
    if any(k in n.title for k in s.excludes):
        return False
    rs = notice_regions(n)
    if rs and s.regions and not set(rs) & set(s.regions):
        return False
    if n.amount:
        if s.min_won and n.amount < s.min_won:
            return False
        if s.max_won and n.amount > s.max_won:
            return False
    return True


def _won(amount: int | None) -> str:
    if not amount:
        return ""
    if amount >= 100_000_000:
        return f"{amount / 100_000_000:.1f}".rstrip("0").rstrip(".") + "억원"
    return f"{amount // 10_000:,}만원"


def _conds(n: Notice) -> list[str]:
    i = n.info or {}
    out = []
    if i.get("낙찰업체"):
        out.append(f"낙찰 {i['낙찰업체']}" + (f" ({i['낙찰률']})" if i.get("낙찰률") else ""))
    rs = notice_regions(n)
    if rs:
        out.append("지역제한(" + "·".join(rs) + ")")
    if i.get("실적제한"):
        out.append("실적제한")
    if i.get("업종제한"):
        out.append("업종: " + i["업종제한"].split(",")[0])
    return out


ORDER = ["입찰공고", "사전규격", "발주계획", "학교장터", "방송사 공모", "공모전", "제작 의뢰·공모", "낙찰결과"]


def email_html(s: Subscriber, items: list[Notice], dashboard_url: str) -> str:
    groups: dict[str, list[Notice]] = defaultdict(list)
    for n in items:
        groups[n.category].append(n)
    parts = [f"<p style='font-size:15px'><b>{html.escape(s.label)}</b>님, 설정하신 조건에 맞는 새 공고가 "
             f"<b>{len(items)}건</b> 있습니다.</p>"]
    for cat in sorted(groups, key=lambda c: ORDER.index(c) if c in ORDER else 99):
        rows = sorted(groups[cat], key=lambda n: n.deadline or "9999")
        parts.append(f"<h3 style='margin:18px 0 6px;font-size:15px;color:#2d68fa'>{html.escape(cat)} {len(rows)}건</h3>")
        for n in rows:
            meta = [x for x in (n.org, _won(n.amount) and f"<b>{_won(n.amount)}</b>",
                                n.deadline and f"마감 {n.deadline}") if x]
            conds = "".join(f"<span style='display:inline-block;background:#f1f3f7;border-radius:5px;padding:0 6px;"
                            f"margin:2px 4px 0 0;font-size:12px'>{html.escape(c)}</span>" for c in _conds(n))
            parts.append(
                f"<div style='padding:8px 0;border-bottom:1px solid #eee'>"
                f"<a href='{html.escape(n.url, quote=True)}' style='color:#111;font-weight:600;text-decoration:none'>"
                f"{html.escape(n.title)}</a><div style='color:#666;font-size:13px'>"
                f"{' · '.join(x if x.startswith('<b>') else html.escape(x) for x in meta)}</div>{conds}</div>")
    if dashboard_url:
        parts.append(f"<p style='margin-top:18px'><a href='{html.escape(dashboard_url, quote=True)}' "
                     f"style='background:#2d68fa;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none'>"
                     f"전체 공고 보기</a></p>")
    parts.append("<p style='color:#999;font-size:12px;margin-top:20px'>영상제작 공고 모니터 맞춤 알림입니다. "
                 "조건 변경·수신 거부는 이 메일에 회신해 주세요.</p>")
    return "<div style='font-family:sans-serif;line-height:1.55;max-width:640px'>" + "".join(parts) + "</div>"


def smtp_config() -> dict | None:
    user, pw = os.environ.get("SMTP_USER", "").strip(), os.environ.get("SMTP_PASSWORD", "").strip()
    if not (user and pw):
        return None
    return {"host": os.environ.get("SMTP_HOST", "").strip() or "smtp.gmail.com",
            "port": int(os.environ.get("SMTP_PORT", "") or 465), "user": user, "password": pw.replace(" ", "")}


def send_email(cfg: dict, to: str, subject: str, body: str) -> None:
    msg = MIMEText(body, "html", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subject, f"영상공고 모니터 <{cfg['user']}>", to
    with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30) as smtp:
        smtp.login(cfg["user"], cfg["password"])
        smtp.sendmail(cfg["user"], [to], msg.as_string())


def kakao_config() -> dict | None:
    keys = ("SOLAPI_API_KEY", "SOLAPI_API_SECRET", "KAKAO_PF_ID", "KAKAO_TEMPLATE_ID")
    vals = {k: os.environ.get(k, "").strip() for k in keys}
    if not all(vals.values()):
        return None
    vals["SOLAPI_FROM"] = re.sub(r"[^\d]", "", os.environ.get("SOLAPI_FROM", ""))
    return vals


def kakao_variables(s: Subscriber, items: list[Notice]) -> dict:
    """알림톡 템플릿(docs 의 템플릿 예시)과 같은 변수 이름이어야 한다."""
    top = sorted(items, key=lambda n: (n.category != "입찰공고", -(n.amount or 0)))[0]
    return {"#{이름}": s.label[:20], "#{건수}": str(len(items)),
            "#{공고명}": top.title[:60], "#{기관}": (top.org or "-")[:30],
            "#{마감}": (top.deadline or "-")[:16]}


def send_kakao(cfg: dict, items: list[tuple[Subscriber, list[Notice]]]) -> None:
    """솔라피 알림톡 발송 (https://solapi.com/developers/api/messages-ata)."""
    messages = []
    for s, ns in items:
        m = {"to": s.phone, "kakaoOptions": {"pfId": cfg["KAKAO_PF_ID"], "templateId": cfg["KAKAO_TEMPLATE_ID"],
                                              "variables": kakao_variables(s, ns),
                                              "disableSms": not cfg["SOLAPI_FROM"]}}
        if cfg["SOLAPI_FROM"]:
            m["from"] = cfg["SOLAPI_FROM"]
        messages.append(m)
    if not messages:
        return
    date = datetime.now(timezone.utc).isoformat()
    salt = uuid.uuid4().hex
    sig = hmac.new(cfg["SOLAPI_API_SECRET"].encode(), (date + salt).encode(), hashlib.sha256).hexdigest()
    r = session().post("https://api.solapi.com/messages/v4/send-many/detail",
                       headers={"Authorization": f"HMAC-SHA256 ApiKey={cfg['SOLAPI_API_KEY']}, Date={date}, "
                                                 f"salt={salt}, signature={sig}",
                                "Content-Type": "application/json"},
                       data=json.dumps({"messages": messages}, ensure_ascii=False).encode("utf-8"), timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"알림톡 발송 실패 {r.status_code}: {r.text[:200]}")


def send_alerts(new: list[Notice], dashboard_url: str = "") -> list[str]:
    """새 공고를 구독자별로 골라 보낸다. 실패 메시지 목록을 돌려준다 (주소·번호는 기록하지 않음)."""
    subs = parse_subscribers(os.environ.get("ALERT_SUBSCRIBERS", ""))
    if not subs:
        return []
    smtp, kakao = smtp_config(), kakao_config()
    errors, kakao_batch, sent_mail = [], [], 0
    today = datetime.now().strftime("%m/%d")
    for idx, s in enumerate(subs, 1):
        items = [n for n in new if matches(s, n)]
        if not items:
            continue
        if s.email and smtp:
            try:
                send_email(smtp, s.email, f"[영상공고] 맞춤 공고 {len(items)}건 ({today})",
                           email_html(s, items, dashboard_url))
                sent_mail += 1
            except Exception as e:  # noqa: BLE001
                errors.append(f"메일 {idx}번째 구독자: {type(e).__name__} {str(e)[:120]}")
        if s.phone and kakao:
            kakao_batch.append((s, items))
    if kakao_batch:
        try:
            send_kakao(kakao, kakao_batch)
        except Exception as e:  # noqa: BLE001
            errors.append(f"카카오톡: {str(e)[:160]}")
    print(f"맞춤 알림: 구독 {len(subs)}명 · 메일 {sent_mail}통{'' if smtp else ' (메일 발송 설정 없음)'}"
          f" · 카톡 {len(kakao_batch)}건{'' if kakao else ' (카카오톡 설정 없음)'}")
    return errors
