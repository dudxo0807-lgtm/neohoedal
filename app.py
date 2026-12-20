import hashlib
import importlib.util
import json
import math
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from urllib.parse import quote, urlparse
from xml.sax.saxutils import escape as xml_escape

from flask import Flask, Response, jsonify, request, send_from_directory

app = Flask(__name__)
# UTF-8 JSON keeps the 50 public postings' payload well under the 192 KB answer limit.
try:
    app.json.ensure_ascii = False
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(os.environ.get("DATA_DIR", "."), "reviews.db")
KST = timezone(timedelta(hours=9))

REVIEW_COOLDOWN_SEC = 20
JOB_COOLDOWN_SEC = 20
COMMENT_COOLDOWN_SEC = 5
DUPLICATE_WINDOW_SEC = 60 * 60 * 24  # 24 hours

POST_TYPES = ("취업·직장 후기", "내부·관리자 건의", "원청·본청 개선")
COMMENT_ROLES = ("익명 현직자", "익명 퇴사자", "익명 취준생", "익명 협력사", "익명 기타")
CATEGORIES = ("생산·물류", "사무·IT", "서비스·영업", "공기업·기타")
EMPLOYMENT_TYPES = ("정규직", "계약직", "교대·야간", "아르바이트", "인턴")
JOB_STATUSES = ("채용 중", "마감")
SUGGESTION_POST_TYPES = ("내부·관리자 건의", "원청·본청 개선")
SITE_FALLBACK_URL = "https://neohoedal.onrender.com"

# Public-sector job postings: 공공데이터포털 재정경제부_공공기관 채용정보 조회서비스.
# The API key is never stored here: live sync reads DATA_GO_KR_API_KEY from the
# environment, and the bundled seed JSON (no secrets) fills the board otherwise.
PUBLIC_SOURCE = "public_data"
PUBLIC_SOURCE_LABEL = "공공데이터포털 · 재정경제부 공공기관 채용정보"
PUBLIC_API_URL = "https://apis.data.go.kr/1051000/recruitment/list"
PUBLIC_SEED_PATH = os.path.join(BASE_DIR, "public_jobs_seed.json")
PUBLIC_SYNC_TTL_SEC = 6 * 60 * 60
# /api/load (window.initialData) must stay under 64 KB, so the seed carries 30
# active postings with short previews; full text is on each original posting link.
PUBLIC_JOB_LIMIT = 30
PUBLIC_REGION_ALIASES = {"전남광주": "전남"}

# (company, industry, sido, sigungu, title, employment_type, salary_info,
#  work_conditions, description, apply_info, status, helpful, reports,
#  created_at, author_hash, created_ts)
SEED_JOBS = [
    (
        "대한정밀공업",
        "생산·물류",
        "경남",
        "창원시",
        "CNC 가공·설비 정비원 모집 (신입~경력)",
        "정규직",
        "월 350~450만원 (상여금 별도, 경력에 따라 협의) (예시)",
        "주간·야간 2교대 · 주 5일 · 기숙사 제공 · 통근버스 운행 (예시)",
        "창원 공장에서 CNC 선반·머시닝센터 가공과 설비 일상 정비를 담당할 분을 찾습니다. 신입은 3개월 현장 교육 후 배치되며, 자격증이 있으면 우대합니다. 원청 납품 일정에 따라 잔업이 있는 주도 있습니다. (예시)",
        "https://example.com/daehan-precision/jobs",
        "채용 중",
        0,
        0,
        "2026-12-17 09:10",
        "job_seed_1",
        0,
    ),
    (
        "넥스트웨이브랩",
        "사무·IT",
        "서울",
        "강남구",
        "프론트엔드 개발자 (경력 3년 이상)",
        "정규직",
        "연봉 5,500~7,500만원 (경력·역량에 따라 협의) (예시)",
        "자율 출퇴근 · 주 5일 · 재택 2일 가능 · 점심 식대 15,000원 별도 지원 (예시)",
        "웹 서비스 화면을 함께 만들 프론트엔드 개발자를 모십니다. HTML·CSS·JavaScript 기본기가 탄탄하고 React 기반 협업 경험이 있으면 좋습니다. 코드 리뷰와 짧은 주간 회의 중심으로 일합니다. (예시)",
        "https://example.com/nextwavelab/careers",
        "채용 중",
        0,
        0,
        "2026-12-18 14:00",
        "job_seed_2",
        0,
    ),
    (
        "한빛물류센터",
        "생산·물류",
        "부산",
        "기장군",
        "야간 물류 상하차·분류 담당자 모집",
        "교대·야간",
        "시급 12,500원 + 야간수당 별도 (월 310~340만원 수준) (예시)",
        "주 5일 야간조 22:00~07:00 · 통근버스 운행 · 4대보험·주휴수당 지급 · 휴게시간 1시간 포함 (예시)",
        "기장 물류센터에서 야간 시간대 상하차와 분류 업무를 함께할 분을 찾습니다. 초보자도 현장 교육 후 바로 투입되며, 무거운 화물은 지게차·컨베이어 장비를 함께 사용합니다. 체력에 자신 있고 꾸준히 출근 가능한 분이면 경력은 크게 중요하지 않습니다. (예시)",
        "https://example.com/hanbit-logistics/apply",
        "채용 중",
        0,
        0,
        "2026-12-19 08:30",
        "job_seed_3",
        0,
    ),
]

SEED_REVIEWS = [
    (
        "한빛물류센터",
        "부산",
        "기장군",
        "취업·직장 후기",
        "",
        "생산·물류",
        "현직자",
        3,
        "야간 수당이 정확히 계산돼서 나오고 통근버스 노선이 꽤 잘 되어 있음. 눈치 안 보고 정시 퇴근 가능.",
        "겨울에는 현장 난방이 약해서 춥고, 물량 몰리는 날엔 허리랑 무릎이 꽤 아픔. 휴게실이 좀 좁은 편.",
        "시급 + 야간수당 포함 월 310~340 정도. 면접 볼 때 경력보다 성실함·출근 가능 시간 위주로 물어봄. (예시)",
        14,
        0,
        "2026-12-15 09:30",
        "seed_1",
    ),
    (
        "넥스트웨이브랩",
        "서울",
        "강남구",
        "내부·관리자 건의",
        "",
        "사무·IT",
        "현직자",
        4,
        "자율 출퇴근이라 병원 가거나 개인 볼일 볼 때 편함. 점심 식대 15,000원 별도 지원되고 간식이 풍족함.",
        "팀장님 앞에서는 다들 괜찮다고 하지만, 실제로는 주간 회의가 너무 잦아 실무 집중 시간이 부족하다는 의견이 많음.",
        "관리자분들이 회의 시간을 절반만 줄여 주셔도 야근이 확 줄어들 것 같음. (예시)",
        21,
        0,
        "2026-12-14 18:10",
        "seed_2",
    ),
    (
        "대한정밀공업",
        "경남",
        "창원시",
        "원청·본청 개선",
        "OO중공업 본청",
        "생산·물류",
        "현직자",
        2,
        "협력사 자체 분위기는 좋고 작업 반장님들이 현장 사정을 잘 챙겨 주는 편. 4대보험·상여금 체계 명확함.",
        "본청에서 금요일 오후에 긴급 설계 변경을 내려보내면 주말 특근이 불가피한데, 협력사 입장에서는 거절하기가 어려움.",
        "최소 2~3일 전에만 발주 변경을 확정해 주시면 현장 안전사고도 줄고 품질도 훨씬 올라갈 듯. (예시)",
        17,
        0,
        "2026-12-13 14:20",
        "seed_3",
    ),
]

# ---------------------------------------------------------------------------
# Moderation (personal info / profanity / real-name defamation patterns)
# ---------------------------------------------------------------------------

PHONE_RE = re.compile(
    r"(?<!\d)(?:"
    r"01[016789][\s.\-]?\d{3,4}[\s.\-]?\d{4}"
    r"|(?:02|0[3-6]\d)[\s.\-]?\d{3,4}[\s.\-]?\d{4}"
    r"|1[5-9]\d{2}[\s.\-]?\d{4}"
    r")(?!\d)"
)
RRN_RE = re.compile(r"(?<!\d)\d{6}[\s.\-]?[1-8]\d{6}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

PROFANITY_TERMS = (
    "시발", "씨발", "씨팔", "시팔", "씨빨", "시빨", "씨부랄", "씨불랄",
    "씹새끼", "씹년", "씹놈", "씹할", "좆", "좃", "병신", "븅신", "빙신",
    "지랄", "염병", "닥쳐", "꺼져라", "개새끼", "개색끼", "개쉐이", "개쓰레기",
    "개년", "개놈", "미친놈", "미친년", "썅년", "썅놈", "느금마", "니애미",
    "니애비", "창녀", "걸레년", "호로새끼", "후레자식", "호로자식", "엿먹어",
    "처먹", "쳐먹", "뒈져", "뒤져라", "죽어라",
    "ㅅㅂ", "ㅆㅂ", "ㅄ", "ㅈㄹ", "ㄱㅅㄲ", "ㅆㅅㄲ",
)
_PUNCT_RE = re.compile(r"[\s.,!?~^*_\-+·…\"'()\[\]{}<>/\\|:;]+")

# Common Korean surnames (top ~45) used only as a heuristic for "name + title".
_SURNAME_CHARS = "김이박최정강조윤장임한오서신권황안송류홍전고문양손배백허유남심노하곽성차주우구"
_TITLES = (
    r"(?:사장|대표|부장|팀장|과장|차장|실장|본부장|소장|원장|반장|조장|감독|매니저|"
    r"상무|전무|이사|주임|대리|선임|책임|국장|처장|교수)"
)
NAME_TITLE_RE = re.compile(r"(?<![가-힣])([" + _SURNAME_CHARS + r"][가-힣]{2})\s*" + _TITLES)
TITLE_NAME_RE = re.compile(
    _TITLES
    + r"\s*(["
    + _SURNAME_CHARS
    + r"][가-힣]{2})(?=$|[^가-힣]|(?:은|는|이|가|을|를|의|도|와|과|에게|한테|부터|까지|만|야|아|라고|라는))"
)
NAME_HONORIFIC_RE = re.compile(
    r"(?<![가-힣])([" + _SURNAME_CHARS + r"][가-힣]{2})\s*(?:님|씨)"
)

NAME_STOPWORDS = {
    "하나", "고객", "회원", "손님", "사장", "대표", "부장", "팀장", "과장", "차장",
    "실장", "원장", "소장", "반장", "조장", "감독", "상무", "전무", "이사", "주임",
    "대리", "선임", "책임", "국장", "처장", "교수", "박사", "선생", "주인", "가족",
    "부모", "형제", "자매", "친구", "동료", "상사", "후배", "선배", "신입", "경력",
    "면접", "회사", "당사", "현장", "관리", "안전", "품질", "생산", "영업", "인사",
    "총무", "회계", "지원", "기획", "개발", "연구", "공장", "본사", "본청", "원청",
    "협력", "하청", "사업", "부서", "팀원", "직원", "근로", "알바", "우리", "저희",
    "여러", "모든", "각종", "기타", "전체", "일부", "대부분", "관련", "담당", "소속",
    "해당", "본인", "타인", "개인", "익명", "홍보", "마케팅",
}
_ADJ_ENDINGS = ("한", "된", "는", "은", "들", "및", "의")


def _looks_like_real_name(word):
    if word in NAME_STOPWORDS:
        return False
    if word.endswith(_ADJ_ENDINGS):
        return False
    return True


def _has_real_name_pattern(text):
    for rx in (NAME_TITLE_RE, TITLE_NAME_RE, NAME_HONORIFIC_RE):
        for m in rx.finditer(text):
            if _looks_like_real_name(m.group(1)):
                return True
    return False


def moderation_errors(texts, allow_email=False):
    """Return a list of user-facing messages for blocked expressions.

    allow_email is used only for a job posting's official application channel,
    where a recruitment email (or URL) is meant to be published.
    """
    issues = []
    rrn = phone = email = profane = name = False

    for t in texts:
        if not t:
            continue
        if RRN_RE.search(t):
            rrn = True
        if PHONE_RE.search(t):
            phone = True
        if not allow_email and EMAIL_RE.search(t):
            email = True
        if not profane:
            compact = _PUNCT_RE.sub("", t.lower())
            if any(term in compact for term in PROFANITY_TERMS):
                profane = True
        if not name and _has_real_name_pattern(t):
            name = True

    if rrn:
        issues.append("주민등록번호로 보이는 숫자가 포함되어 있어요. 개인정보는 지우고 다시 작성해 주세요.")
    if phone:
        issues.append("전화번호로 보이는 숫자가 포함되어 있어요. 개인 연락처는 지우고 다시 작성해 주세요.")
    if email:
        issues.append("이메일 주소로 보이는 내용이 포함되어 있어요. 개인 연락처는 지우고 다시 작성해 주세요.")
    if profane:
        issues.append("욕설·비속어로 보이는 표현이 포함되어 있어요. 순화해서 다시 작성해 주세요.")
    if name:
        issues.append("특정 개인의 실명·직책으로 보일 수 있는 표현이 포함되어 있어요. 실명은 지우고 회사·직책만 적어 주세요.")
    return issues


def validate_apply_info(value):
    """Official job application link or recruitment email (kept as written)."""
    v = (value or "").strip()
    if not v:
        return ""
    tokens = [t for t in re.split(r"[\s,]+", v) if t]
    if not tokens:
        return ""
    for tok in tokens:
        if EMAIL_RE.fullmatch(tok):
            continue
        if re.match(r"^https?://", tok, re.I):
            parsed = urlparse(tok)
            host = parsed.netloc or ""
            if parsed.scheme in ("http", "https") and "." in host and " " not in tok:
                continue
        return "지원 정보는 http(s):// 로 시작하는 공식 채용 링크 또는 채용 이메일만 입력해 주세요."
    return ""


def mask_sensitive_text(text):
    """Mask anything that slipped in before this version (display-time safety)."""
    if not text:
        return text
    t = EMAIL_RE.sub("[이메일 숨김]", text)
    t = RRN_RE.sub("[주민번호 숨김]", t)
    t = PHONE_RE.sub("[전화번호 숨김]", t)
    return t


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=8.0)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------------------
# Public-sector job postings (공공데이터포털 · 재정경제부 공공기관 채용정보)
# ---------------------------------------------------------------------------


def _to_iso_date(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) != 8:
        return ""
    return digits[:4] + "-" + digits[4:6] + "-" + digits[6:8]


def _clean_multiline(value, limit=None):
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if limit and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def map_public_region(raw):
    """Return (sido, sigungu, region_text) normalized for the app's region filters."""
    original = _clean_multiline(raw)
    tokens = [t.strip() for t in re.split(r"[,/]", original) if t.strip()]
    norm = []
    for token in tokens:
        token = PUBLIC_REGION_ALIASES.get(token, token)
        if token and token not in norm:
            norm.append(token)
    if not norm:
        return "", "", original or "지역 미상"
    if len(norm) >= 8:
        return "", "", "전국"
    if len(norm) > 1:
        return norm[0], "", " / ".join(norm)
    return norm[0], "", norm[0]


def map_public_employment_type(raw):
    text = str(raw or "")
    if "인턴" in text:
        return "인턴"
    if "정규직" in text and "비정규" not in text and "무기계약" not in text:
        return "정규직"
    return "계약직"


def map_public_industry(ncs_name):
    text = str(ncs_name or "")
    if any(
        k in text
        for k in (
            "보건", "의료", "사회복지", "교육", "문화", "예술", "음식", "숙박",
            "여행", "경비", "청소", "미용", "영업", "고객",
        )
    ):
        return "서비스·영업"
    if any(
        k in text
        for k in ("경영", "회계", "사무", "정보통신", "연구", "사업관리", "법률", "IT")
    ):
        return "사무·IT"
    if any(
        k in text
        for k in (
            "기계", "전기", "전자", "건설", "환경", "에너지", "안전", "운전",
            "운송", "화학", "농림", "토목", "시설", "재료",
        )
    ):
        return "생산·물류"
    return "공기업·기타"


def build_public_job_record(item, today_iso=None):
    """Map one 공공데이터포털 채용정보 item to the jobs table record (no secrets)."""
    if not isinstance(item, dict):
        return None
    source_id = str(item.get("recrutPblntSn") or "").strip()
    company = _clean_multiline(item.get("instNm"), 60)
    title = _clean_multiline(item.get("recrutPbancTtl"), 120)
    if not source_id or not company or not title:
        return None

    today = today_iso or datetime.now(KST).strftime("%Y-%m-%d")
    start_iso = _to_iso_date(item.get("pbancBgngYmd"))
    end_iso = _to_iso_date(item.get("pbancEndYmd"))
    status = "마감" if (end_iso and end_iso < today) else "채용 중"

    region_raw = _clean_multiline(item.get("workRgnNmLst"))
    sido, sigungu, region_text = map_public_region(region_raw)
    hire_raw = _clean_multiline(item.get("hireTypeNmLst"))
    employment_type = map_public_employment_type(hire_raw)
    ncs_name = _clean_multiline(item.get("ncsCdNmLst"))
    industry = map_public_industry(ncs_name)
    recrut_se = _clean_multiline(item.get("recrutSeNm"))
    education = _clean_multiline(item.get("acbgCondNmLst"))
    nope = _clean_multiline(item.get("recrutNope"))

    cond_parts = [f"근무지역: {region_text}"]
    hire_line = f"고용형태: {hire_raw or '-'}"
    extra = []
    if recrut_se:
        extra.append(f"채용구분: {recrut_se}")
    if education:
        extra.append(f"학력: {education}")
    if nope:
        extra.append(f"채용인원: {nope}명")
    if extra:
        hire_line += " · " + " · ".join(extra)
    cond_parts.append(hire_line)
    if ncs_name:
        cond_parts.append(f"직무분야: {ncs_name}")
    work_conditions = "\n".join(cond_parts)[:300]

    desc_parts = []
    if start_iso or end_iso:
        desc_parts.append(f"공고기간: {start_iso or '?'} ~ {end_iso or '?'}")
    aply = _clean_multiline(item.get("aplyQlfcCn"))
    if aply:
        desc_parts.append("지원자격: " + aply)
    pref = _clean_multiline(item.get("prefCondCn"))
    if pref:
        desc_parts.append("우대조건: " + pref)
    disq = _clean_multiline(item.get("disqlfcRsn"))
    if disq:
        desc_parts.append("결격사유: " + disq)
    method = _clean_multiline(item.get("scrnprcdrMthdExpln"))
    if method:
        desc_parts.append("전형방법: " + method)
    if not desc_parts:
        desc_parts.append("상세 내용은 원문 공고를 확인해 주세요.")
    description = "\n\n".join(desc_parts)
    if len(description) > 220:
        description = description[:219].rstrip() + "…"
        description += "\n(전체 공고 내용은 원문 공고 링크에서 확인)"

    src_url = str(item.get("srcUrl") or "").strip()[:300]
    if src_url and not re.match(r"^https?://", src_url, re.I):
        src_url = ""

    return {
        "company": company,
        "industry": industry,
        "sido": sido,
        "sigungu": sigungu,
        "region_text": region_text[:60],
        "title": title,
        "employment_type": employment_type,
        "salary_info": "공고문 참고 (공공기관 채용)",
        "work_conditions": work_conditions,
        "description": description,
        "apply_info": src_url,
        "status": status,
        "created_at": (start_iso + " 00:00") if start_iso else (today + " 00:00"),
        "source": PUBLIC_SOURCE,
        "src_name": PUBLIC_SOURCE_LABEL,
        "src_url": src_url,
        "source_id": source_id,
        "deadline": end_iso,
    }


def fetch_public_jobs_from_api(api_key, limit=PUBLIC_JOB_LIMIT, pages=2, timeout=5.0, today_iso=None):
    """Fetch active (ongoingYn=Y) postings from data.go.kr and return normalized records.

    Errors carry only an exception type / result code, never the request URL
    (which contains serviceKey).
    """
    if not api_key:
        raise RuntimeError("missing_api_key")
    today = today_iso or datetime.now(KST).strftime("%Y-%m-%d")
    collected = []
    seen = set()
    for page in range(1, max(1, pages) + 1):
        query = urllib.parse.urlencode(
            {
                "serviceKey": api_key,
                "pageNo": page,
                "numOfRows": 50,
                "returnType": "json",
                "ongoingYn": "Y",
            }
        )
        req = urllib.request.Request(
            PUBLIC_API_URL + "?" + query,
            headers={"User-Agent": "neohoedal-public-jobs-sync/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw)
        except Exception as exc:
            raise RuntimeError("public_api_request_failed:" + type(exc).__name__) from None
        code = str(data.get("resultCode") or "")
        if code not in ("200", "00", ""):
            raise RuntimeError("public_api_error:" + code)
        items = data.get("result") or []
        if isinstance(items, dict):
            items = [items]
        for item in items:
            sn = str(item.get("recrutPblntSn") or "")
            if sn and sn not in seen:
                seen.add(sn)
                collected.append(item)
        total = int(data.get("totalCount") or 0)
        if not items or len(collected) >= total:
            break
    collected.sort(key=lambda it: int(it.get("recrutPblntSn") or 0), reverse=True)
    records = []
    for item in collected:
        rec = build_public_job_record(item, today)
        if rec is None:
            continue
        records.append(rec)
        if len(records) >= limit:
            break
    return records


def load_public_seed():
    data = None
    try:
        with open(PUBLIC_SEED_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    if data is None:
        # The mini-app backend upload carries only .py files, so public_jobs_seed.py
        # is the same seed data written by sync_public_jobs.py for that runtime.
        seed_py = os.path.join(BASE_DIR, "public_jobs_seed.py")
        try:
            spec = importlib.util.spec_from_file_location("neohoedal_public_jobs_seed", seed_py)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            data = getattr(mod, "SEED_DATA", None)
        except Exception:
            data = None
    if isinstance(data, list):
        return {"generated_at": "", "jobs": data}
    if not isinstance(data, dict):
        return {"generated_at": "", "jobs": []}
    return {"generated_at": str(data.get("generated_at") or ""), "jobs": data.get("jobs") or []}


def _get_meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _set_meta(conn, key, value):
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def replace_public_jobs(conn, records):
    """Replace public_data rows (inserted ascending by sn so id DESC = newest first)."""
    conn.execute("DELETE FROM jobs WHERE source = ?", (PUBLIC_SOURCE,))
    ordered = sorted(
        (r for r in records if isinstance(r, dict)),
        key=lambda r: int(str(r.get("source_id") or 0) or 0),
    )
    conn.executemany(
        """
        INSERT INTO jobs (
            company, industry, sido, sigungu, title, employment_type,
            salary_info, work_conditions, description, apply_info, status,
            helpful, reports, created_at, author_hash, created_ts,
            source, src_name, src_url, source_id, deadline, region_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, 0, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                str(r.get("company") or "")[:60],
                str(r.get("industry") or "공기업·기타")[:30],
                str(r.get("sido") or "")[:20],
                str(r.get("sigungu") or "")[:20],
                str(r.get("title") or "")[:120],
                str(r.get("employment_type") or "계약직")[:20],
                str(r.get("salary_info") or "공고문 참고 (공공기관 채용)")[:120],
                str(r.get("work_conditions") or "")[:300],
                str(r.get("description") or "")[:300],
                str(r.get("apply_info") or "")[:300],
                str(r.get("status") or "채용 중")[:10],
                str(r.get("created_at") or "")[:20],
                "public_api",
                PUBLIC_SOURCE,
                str(r.get("src_name") or PUBLIC_SOURCE_LABEL)[:80],
                str(r.get("src_url") or "")[:300],
                str(r.get("source_id") or "")[:30],
                str(r.get("deadline") or "")[:10],
                str(r.get("region_text") or "")[:60],
            )
            for r in ordered
        ],
    )


def seed_public_jobs_if_needed(conn):
    seed = load_public_seed()
    jobs = seed.get("jobs") or []
    if not jobs:
        return
    gen = str(seed.get("generated_at") or "")
    count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM jobs WHERE source = ?", (PUBLIC_SOURCE,)
    ).fetchone()["cnt"]
    if count > 0 and _get_meta(conn, "public_seed_generated_at") == gen:
        return
    replace_public_jobs(conn, jobs)
    _set_meta(conn, "public_seed_generated_at", gen)


def maybe_refresh_public_jobs():
    """When DATA_GO_KR_API_KEY is set (e.g. Render), refresh active jobs every 6 hours."""
    api_key = (os.environ.get("DATA_GO_KR_API_KEY") or "").strip()
    if not api_key:
        return False
    try:
        init_db()
    except Exception:
        return False
    conn = get_conn()
    try:
        last = _get_meta(conn, "public_jobs_synced_at")
        if last:
            try:
                if time.time() - float(last) < PUBLIC_SYNC_TTL_SEC:
                    return False
            except ValueError:
                pass
    finally:
        conn.close()
    try:
        records = fetch_public_jobs_from_api(api_key, limit=PUBLIC_JOB_LIMIT, pages=1, timeout=4.0)
    except Exception:
        return False
    if not records:
        return False
    conn = get_conn()
    try:
        replace_public_jobs(conn, records)
        _set_meta(conn, "public_jobs_synced_at", str(time.time()))
        conn.commit()
    finally:
        conn.close()
    return True


def init_db():
    conn = get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company TEXT NOT NULL,
                region_sido TEXT NOT NULL DEFAULT '',
                region_sigungu TEXT NOT NULL DEFAULT '',
                post_type TEXT NOT NULL DEFAULT '취업·직장 후기',
                target_hq TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL,
                work_status TEXT NOT NULL,
                rating INTEGER NOT NULL,
                pros TEXT NOT NULL,
                cons TEXT NOT NULL,
                job_tip TEXT NOT NULL,
                helpful INTEGER NOT NULL DEFAULT 0,
                reports INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                author_hash TEXT NOT NULL,
                created_ts REAL NOT NULL DEFAULT 0
            )
            """
        )

        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(reviews)").fetchall()
        }
        migrations = [
            ("region_sido", "TEXT NOT NULL DEFAULT ''"),
            ("region_sigungu", "TEXT NOT NULL DEFAULT ''"),
            ("post_type", "TEXT NOT NULL DEFAULT '취업·직장 후기'"),
            ("target_hq", "TEXT NOT NULL DEFAULT ''"),
            ("created_ts", "REAL NOT NULL DEFAULT 0"),
        ]
        for col_name, col_def in migrations:
            if col_name not in cols:
                conn.execute(f"ALTER TABLE reviews ADD COLUMN {col_name} {col_def}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                company TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT '익명 기타',
                body TEXT NOT NULL,
                helpful INTEGER NOT NULL DEFAULT 0,
                reports INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                created_ts REAL NOT NULL DEFAULT 0,
                author_hash TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comments_review ON comments(review_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comments_company ON comments(company)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comments_author ON comments(author_hash)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company TEXT NOT NULL,
                industry TEXT NOT NULL DEFAULT '',
                sido TEXT NOT NULL DEFAULT '',
                sigungu TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                employment_type TEXT NOT NULL,
                salary_info TEXT NOT NULL DEFAULT '',
                work_conditions TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                apply_info TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '채용 중',
                helpful INTEGER NOT NULL DEFAULT 0,
                reports INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                author_hash TEXT NOT NULL,
                created_ts REAL NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'user',
                src_name TEXT NOT NULL DEFAULT '',
                src_url TEXT NOT NULL DEFAULT '',
                source_id TEXT NOT NULL DEFAULT '',
                deadline TEXT NOT NULL DEFAULT '',
                region_text TEXT NOT NULL DEFAULT ''
            )
            """
        )
        job_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(jobs)").fetchall()
        }
        job_migrations = [
            ("source", "TEXT NOT NULL DEFAULT 'user'"),
            ("src_name", "TEXT NOT NULL DEFAULT ''"),
            ("src_url", "TEXT NOT NULL DEFAULT ''"),
            ("source_id", "TEXT NOT NULL DEFAULT ''"),
            ("deadline", "TEXT NOT NULL DEFAULT ''"),
            ("region_text", "TEXT NOT NULL DEFAULT ''"),
        ]
        for col_name, col_def in job_migrations:
            if col_name not in job_cols:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col_name} {col_def}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_author ON jobs(author_hash)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )

        # Backfill seed rows from v1 if they had empty region_sido
        conn.execute(
            "UPDATE reviews SET region_sido='부산', region_sigungu='기장군' WHERE author_hash='seed_1' AND region_sido=''"
        )
        conn.execute(
            "UPDATE reviews SET region_sido='서울', region_sigungu='강남구', post_type='내부·관리자 건의' WHERE author_hash='seed_2' AND region_sido=''"
        )
        conn.execute(
            "UPDATE reviews SET region_sido='경남', region_sigungu='창원시', post_type='원청·본청 개선', target_hq='OO중공업 본청' WHERE author_hash='seed_3' AND region_sido=''"
        )

        cur = conn.execute("SELECT COUNT(*) AS cnt FROM reviews")
        if cur.fetchone()["cnt"] == 0:
            conn.executemany(
                """
                INSERT INTO reviews (
                    company, region_sido, region_sigungu, post_type, target_hq,
                    category, work_status, rating,
                    pros, cons, job_tip, helpful, reports, created_at, author_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                SEED_REVIEWS,
            )
        cur = conn.execute("SELECT COUNT(*) AS cnt FROM jobs")
        if cur.fetchone()["cnt"] == 0:
            conn.executemany(
                """
                INSERT INTO jobs (
                    company, industry, sido, sigungu, title, employment_type,
                    salary_info, work_conditions, description, apply_info, status,
                    helpful, reports, created_at, author_hash, created_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                SEED_JOBS,
            )
        seed_public_jobs_if_needed(conn)
        conn.commit()
    finally:
        conn.close()


def client_author_hash():
    """Anonymous identity: Pickle's X-User, or a hash of IP+UA when deployed publicly."""
    raw_user = request.headers.get("X-User")
    if not raw_user:
        fwd = request.headers.get("X-Forwarded-For", "")
        ip = fwd.split(",")[0].strip() if fwd else (request.remote_addr or "")
        ua = request.headers.get("User-Agent", "")
        raw_user = f"ext:{ip}:{ua[:120]}"
    return hashlib.sha256(raw_user.encode("utf-8")).hexdigest()[:16]


def fetch_public_reviews():
    init_db()
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT id, company, region_sido, region_sigungu, post_type, target_hq,
                   category, work_status, rating,
                   pros, cons, job_tip, helpful, reports, created_at
            FROM reviews
            WHERE reports < 3
            ORDER BY id DESC
            """
        ).fetchall()
        reviews = []
        for row in rows:
            d = dict(row)
            for key in ("company", "target_hq", "pros", "cons", "job_tip"):
                d[key] = mask_sensitive_text(d[key])
            reviews.append(d)

        crows = conn.execute(
            """
            SELECT id, review_id, company, role, body, helpful, reports, created_at
            FROM comments
            WHERE reports < 3
            ORDER BY id ASC
            """
        ).fetchall()
        visible_ids = {r["id"] for r in reviews}
        comments = []
        for row in crows:
            d = dict(row)
            if d["review_id"] not in visible_ids:
                continue
            d["body"] = mask_sensitive_text(d["body"])
            comments.append(d)

        counts = {}
        for c in comments:
            counts[c["review_id"]] = counts.get(c["review_id"], 0) + 1
        for r in reviews:
            r["comment_count"] = counts.get(r["id"], 0)

        companies = len({r["company"] for r in reviews})
        avg = round(sum(r["rating"] for r in reviews) / len(reviews), 1) if reviews else 0.0
        return {
            "reviews": reviews,
            "comments": comments,
            "stats": {
                "total_reviews": len(reviews),
                "total_companies": companies,
                "total_comments": len(comments),
                "avg_rating": avg,
            },
        }
    finally:
        conn.close()


def fetch_public_jobs(company="", q="", industry="", sido="", sigungu="", employment_type="", status="", source=""):
    """Visible job postings with each company's review stats joined in."""
    init_db()
    maybe_refresh_public_jobs()
    conn = get_conn()
    try:
        today = datetime.now(KST).strftime("%Y-%m-%d")
        where = ["j.reports < 3"]
        params = []
        if company:
            where.append("j.company = ?")
            params.append(company)
        if industry and industry != "전체":
            where.append("j.industry = ?")
            params.append(industry)
        if sido and sido != "전체":
            where.append("j.sido = ?")
            params.append(sido)
        if sigungu and sigungu != "전체":
            where.append("j.sigungu = ?")
            params.append(sigungu)
        if employment_type and employment_type != "전체":
            where.append("j.employment_type = ?")
            params.append(employment_type)
        if status and status != "전체":
            where.append("j.status = ?")
            params.append(status)
        if source and source != "전체":
            if source == PUBLIC_SOURCE:
                where.append("j.source = ?")
                params.append(PUBLIC_SOURCE)
            elif source == "user":
                where.append("j.source != ?")
                params.append(PUBLIC_SOURCE)
        if q:
            like = "%" + q.strip().lower() + "%"
            where.append(
                "(LOWER(j.company) LIKE ? OR LOWER(j.title) LIKE ? OR LOWER(j.description) LIKE ?"
                " OR LOWER(j.work_conditions) LIKE ? OR LOWER(j.salary_info) LIKE ?"
                " OR LOWER(j.industry) LIKE ? OR LOWER(j.sido) LIKE ? OR LOWER(j.sigungu) LIKE ?"
                " OR LOWER(j.region_text) LIKE ? OR LOWER(j.src_name) LIKE ?)"
            )
            params.extend([like] * 10)

        rows = conn.execute(
            """
            SELECT j.id, j.company, j.industry, j.sido, j.sigungu, j.title,
                   j.employment_type, j.salary_info, j.work_conditions,
                   j.description, j.apply_info,
                   CASE WHEN j.status = '마감' OR (j.deadline != '' AND j.deadline < ?)
                        THEN '마감' ELSE '채용 중' END AS status,
                   j.helpful, j.reports, j.created_at,
                   j.source, j.src_name, j.src_url, j.source_id, j.deadline, j.region_text,
                   COALESCE(s.review_count, 0) AS review_count,
                   COALESCE(s.avg_rating, 0) AS avg_rating,
                   COALESCE(s.suggestion_count, 0) AS suggestion_count
            FROM jobs j
            LEFT JOIN (
                SELECT company,
                       COUNT(*) AS review_count,
                       ROUND(AVG(rating), 1) AS avg_rating,
                       SUM(CASE WHEN post_type IN ('내부·관리자 건의', '원청·본청 개선') THEN 1 ELSE 0 END) AS suggestion_count
                FROM reviews
                WHERE reports < 3
                GROUP BY company
            ) s ON s.company = j.company
            WHERE """
            + " AND ".join(where)
            + " ORDER BY CASE WHEN j.status = '마감' OR (j.deadline != '' AND j.deadline < ?) THEN 1 ELSE 0 END,"
            + " CASE WHEN j.created_at != '' THEN j.created_at ELSE '0000-00-00 00:00' END DESC, j.id DESC",
            [today] + params + [today],
        ).fetchall()

        jobs = []
        for row in rows:
            d = dict(row)
            d["avg_rating"] = round(float(d["avg_rating"] or 0), 1)
            d["review_count"] = int(d["review_count"] or 0)
            d["suggestion_count"] = int(d["suggestion_count"] or 0)
            d["source"] = d.get("source") or "user"
            for key in ("company", "title", "salary_info", "work_conditions", "description"):
                d[key] = mask_sensitive_text(d[key])
            # Official application channel: keep the recruitment email/URL as written.
            d["apply_info"] = PHONE_RE.sub(
                "[전화번호 숨김]", RRN_RE.sub("[주민번호 숨김]", d["apply_info"] or "")
            )
            # Public postings already carry src_url; avoid sending the same URL twice.
            if d.get("source") == PUBLIC_SOURCE and d.get("src_url") and d.get("apply_info") == d.get("src_url"):
                d["apply_info"] = ""
            jobs.append(d)

        stat_row = conn.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(CASE WHEN status = '채용 중' AND (deadline = '' OR deadline >= ?) THEN 1 ELSE 0 END), 0) AS open, "
            "COALESCE(SUM(CASE WHEN source = ? THEN 1 ELSE 0 END), 0) AS public_jobs, "
            "COALESCE(SUM(CASE WHEN source != ? THEN 1 ELSE 0 END), 0) AS user_jobs "
            "FROM jobs WHERE reports < 3",
            (today, PUBLIC_SOURCE, PUBLIC_SOURCE),
        ).fetchone()
        total_jobs = int(stat_row["total"] or 0)
        open_jobs = int(stat_row["open"] or 0)
        return {
            "jobs": jobs,
            "job_stats": {
                "total_jobs": total_jobs,
                "open_jobs": open_jobs,
                "public_jobs": int(stat_row["public_jobs"] or 0),
                "user_jobs": int(stat_row["user_jobs"] or 0),
            },
        }
    finally:
        conn.close()


def site_base_url():
    env = (os.environ.get("SITE_URL") or "").strip().rstrip("/")
    if env:
        return env
    root = (request.url_root or "").rstrip("/")
    if root.startswith("http://") and "localhost" not in root and "127.0.0.1" not in root:
        root = "https://" + root[len("http://"):]
    return root or SITE_FALLBACK_URL


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.get("/healthz")
def healthz():
    return jsonify({"ok": True})


@app.get("/robots.txt")
def robots_txt():
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "\n"
        f"Sitemap: {site_base_url()}/sitemap.xml\n"
    )
    return Response(body, mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap_xml():
    init_db()
    conn = get_conn()
    try:
        names = set()
        for table in ("reviews", "jobs"):
            for row in conn.execute(
                f"SELECT DISTINCT company FROM {table} WHERE reports < 3 ORDER BY company"
            ).fetchall():
                if row["company"]:
                    names.add(row["company"])
    finally:
        conn.close()

    base = site_base_url()
    today = datetime.now(KST).strftime("%Y-%m-%d")
    entries = [
        (base + "/", "1.0", "daily", today),
        (base + "/?tab=jobs", "0.9", "daily", today),
    ]
    for name in sorted(names):
        entries.append((base + "/?company=" + quote(name), "0.7", "weekly", today))

    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, priority, freq, lastmod in entries:
        lines.append(
            "  <url><loc>"
            + xml_escape(loc)
            + "</loc><lastmod>"
            + lastmod
            + "</lastmod><changefreq>"
            + freq
            + "</changefreq><priority>"
            + priority
            + "</priority></url>"
        )
    lines.append("</urlset>")
    return Response("\n".join(lines) + "\n", mimetype="application/xml")


@app.get("/api/load")
def load():
    payload = fetch_public_reviews()
    payload.update(fetch_public_jobs())
    return jsonify(payload)


@app.get("/api/jobs")
def list_jobs():
    return jsonify(
        fetch_public_jobs(
            company=(request.args.get("company") or "").strip(),
            q=(request.args.get("q") or request.args.get("keyword") or "").strip(),
            industry=(request.args.get("industry") or "").strip(),
            sido=(request.args.get("sido") or "").strip(),
            sigungu=(request.args.get("sigungu") or "").strip(),
            employment_type=(request.args.get("employment_type") or "").strip(),
            status=(request.args.get("status") or "").strip(),
            source=(request.args.get("source") or "").strip(),
        )
    )


@app.post("/api/jobs")
def create_job():
    init_db()
    data = request.get_json(silent=True) or {}
    company = (data.get("company") or "").strip()[:60]
    industry = (data.get("industry") or "").strip()[:30] or "공기업·기타"
    sido = (data.get("sido") or "").strip()[:20]
    sigungu = (data.get("sigungu") or "").strip()[:20]
    title = (data.get("title") or "").strip()[:80]
    employment_type = (data.get("employment_type") or "").strip()[:20]
    salary_info = (data.get("salary_info") or "").strip()[:120] or "급여 협의"
    work_conditions = (data.get("work_conditions") or "").strip()[:300] or "근무 조건은 공고 설명 참고"
    description = (data.get("description") or "").strip()[:1000]
    apply_info = (data.get("apply_info") or "").strip()[:200]
    status = (data.get("status") or "채용 중").strip()[:10]

    if employment_type not in EMPLOYMENT_TYPES:
        return jsonify({"error": "고용형태를 선택해 주세요."}), 400
    if status not in JOB_STATUSES:
        status = "채용 중"

    if not company or not sido or not sigungu or not title or not description:
        return jsonify({"error": "회사명, 지역(시/도·시/군/구), 공고 제목, 상세 설명은 꼭 입력해 주세요."}), 400

    issues = moderation_errors([company, title, salary_info, work_conditions, description])
    if issues:
        return jsonify({"error": " ".join(issues)}), 400

    apply_issue = validate_apply_info(apply_info)
    if apply_issue:
        return jsonify({"error": apply_issue}), 400
    if apply_info:
        apply_mod = moderation_errors([apply_info], allow_email=True)
        if apply_mod:
            return jsonify({"error": " ".join(apply_mod)}), 400

    now_ts = time.time()
    author_hash = client_author_hash()
    created_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    conn = get_conn()
    try:
        last = conn.execute(
            "SELECT created_ts FROM jobs WHERE author_hash = ? ORDER BY id DESC LIMIT 1",
            (author_hash,),
        ).fetchone()
        if last and last["created_ts"] and now_ts - last["created_ts"] < JOB_COOLDOWN_SEC:
            remain = max(1, int(math.ceil(JOB_COOLDOWN_SEC - (now_ts - last["created_ts"]))))
            return jsonify({"error": f"공고가 너무 빨리 연속으로 등록되고 있어요. {remain}초 후에 다시 시도해 주세요."}), 429

        dupe = conn.execute(
            """
            SELECT id FROM jobs
            WHERE company = ? AND title = ? AND description = ? AND created_ts > ?
            LIMIT 1
            """,
            (company, title, description, now_ts - DUPLICATE_WINDOW_SEC),
        ).fetchone()
        if dupe:
            return jsonify({"error": "같은 내용의 채용 공고가 이미 등록되어 있어요."}), 409

        conn.execute(
            """
            INSERT INTO jobs (
                company, industry, sido, sigungu, title, employment_type,
                salary_info, work_conditions, description, apply_info, status,
                helpful, reports, created_at, author_hash, created_ts
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
            """,
            (
                company, industry, sido, sigungu, title, employment_type,
                salary_info, work_conditions, description, apply_info, status,
                created_at, author_hash, now_ts,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify(fetch_public_jobs()), 201


@app.post("/api/jobs/<int:job_id>/report")
def report_job(job_id):
    init_db()
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE jobs SET reports = reports + 1 WHERE id = ? AND source != ?",
            (job_id, PUBLIC_SOURCE),
        )
        conn.commit()
    finally:
        conn.close()
    return jsonify(fetch_public_jobs())


@app.get("/api/reviews")
def list_reviews():
    return jsonify(fetch_public_reviews())


@app.post("/api/reviews")
def create_review():
    init_db()
    data = request.get_json(silent=True) or {}
    company = (data.get("company") or "").strip()[:60]
    region_sido = (data.get("region_sido") or "").strip()[:20]
    region_sigungu = (data.get("region_sigungu") or "").strip()[:20]
    post_type = (data.get("post_type") or "취업·직장 후기").strip()[:30]
    target_hq = (data.get("target_hq") or "").strip()[:60]
    category = (data.get("category") or "기타").strip()[:30]
    work_status = (data.get("work_status") or "현직자").strip()[:20]
    pros = (data.get("pros") or "").strip()[:500]
    cons = (data.get("cons") or "").strip()[:500]
    job_tip = (data.get("job_tip") or "").strip()[:500]

    if post_type not in POST_TYPES:
        post_type = "취업·직장 후기"

    try:
        rating = int(data.get("rating", 3))
    except (TypeError, ValueError):
        rating = 3
    rating = max(1, min(5, rating))

    if not company or not region_sido or not region_sigungu or not pros or not cons:
        return jsonify({"error": "회사명, 지역(시/도·시/군/구), 좋은 점, 나쁜 점은 꼭 입력해 주세요."}), 400

    if not job_tip:
        job_tip = "별도 추가 의견 없음"

    issues = moderation_errors([company, target_hq, pros, cons, job_tip])
    if issues:
        return jsonify({"error": " ".join(issues)}), 400

    now_ts = time.time()
    author_hash = client_author_hash()
    created_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    conn = get_conn()
    try:
        last = conn.execute(
            "SELECT created_ts FROM reviews WHERE author_hash = ? ORDER BY id DESC LIMIT 1",
            (author_hash,),
        ).fetchone()
        if last and last["created_ts"] and now_ts - last["created_ts"] < REVIEW_COOLDOWN_SEC:
            remain = max(1, int(math.ceil(REVIEW_COOLDOWN_SEC - (now_ts - last["created_ts"]))))
            return jsonify({"error": f"글이 너무 빨리 연속으로 등록되고 있어요. {remain}초 후에 다시 시도해 주세요."}), 429

        dupe = conn.execute(
            """
            SELECT id FROM reviews
            WHERE company = ? AND pros = ? AND cons = ? AND job_tip = ?
              AND created_ts > ?
            LIMIT 1
            """,
            (company, pros, cons, job_tip, now_ts - DUPLICATE_WINDOW_SEC),
        ).fetchone()
        if dupe:
            return jsonify({"error": "같은 내용의 글이 이미 등록되어 있어요."}), 409

        conn.execute(
            """
            INSERT INTO reviews (
                company, region_sido, region_sigungu, post_type, target_hq,
                category, work_status, rating,
                pros, cons, job_tip, helpful, reports, created_at, author_hash, created_ts
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
            """,
            (
                company, region_sido, region_sigungu, post_type, target_hq,
                category, work_status, rating, pros, cons, job_tip,
                created_at, author_hash, now_ts,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify(fetch_public_reviews()), 201


@app.post("/api/reviews/<int:review_id>/helpful")
def mark_helpful(review_id):
    init_db()
    conn = get_conn()
    try:
        conn.execute("UPDATE reviews SET helpful = helpful + 1 WHERE id = ?", (review_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify(fetch_public_reviews())


@app.post("/api/reviews/<int:review_id>/report")
def report_review(review_id):
    init_db()
    conn = get_conn()
    try:
        conn.execute("UPDATE reviews SET reports = reports + 1 WHERE id = ?", (review_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify(fetch_public_reviews())


@app.get("/api/comments")
def list_comments():
    init_db()
    conn = get_conn()
    try:
        review_id = request.args.get("review_id", type=int)
        company = (request.args.get("company") or "").strip()
        sql = """
            SELECT id, review_id, company, role, body, helpful, reports, created_at
            FROM comments
            WHERE reports < 3
        """
        params = []
        if review_id is not None:
            sql += " AND review_id = ?"
            params.append(review_id)
        if company:
            sql += " AND company = ?"
            params.append(company)
        sql += " ORDER BY id ASC"
        rows = conn.execute(sql, params).fetchall()
        comments = []
        for row in rows:
            d = dict(row)
            d["body"] = mask_sensitive_text(d["body"])
            comments.append(d)
        return jsonify({"comments": comments, "count": len(comments)})
    finally:
        conn.close()


@app.post("/api/comment")
def create_comment():
    init_db()
    data = request.get_json(silent=True) or {}
    try:
        review_id = int(data.get("review_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "댓글을 달 글을 찾을 수 없어요."}), 400

    role = (data.get("role") or "").strip()[:20]
    if role not in COMMENT_ROLES:
        return jsonify({"error": "작성자 구분을 선택해 주세요."}), 400

    body = (data.get("body") or "").strip()[:300]
    if not body:
        return jsonify({"error": "댓글 내용을 입력해 주세요."}), 400

    issues = moderation_errors([body])
    if issues:
        return jsonify({"error": " ".join(issues)}), 400

    now_ts = time.time()
    author_hash = client_author_hash()
    conn = get_conn()
    try:
        parent = conn.execute(
            "SELECT id, company FROM reviews WHERE id = ? AND reports < 3",
            (review_id,),
        ).fetchone()
        if not parent:
            return jsonify({"error": "댓글을 달 글을 찾을 수 없어요."}), 404

        last = conn.execute(
            "SELECT created_ts FROM comments WHERE author_hash = ? ORDER BY id DESC LIMIT 1",
            (author_hash,),
        ).fetchone()
        if last and last["created_ts"] and now_ts - last["created_ts"] < COMMENT_COOLDOWN_SEC:
            remain = max(1, int(math.ceil(COMMENT_COOLDOWN_SEC - (now_ts - last["created_ts"]))))
            return jsonify({"error": f"댓글을 너무 빨리 연속으로 등록하고 있어요. {remain}초 후에 다시 시도해 주세요."}), 429

        dupe = conn.execute(
            """
            SELECT id FROM comments
            WHERE author_hash = ? AND review_id = ? AND body = ? AND created_ts > ?
            LIMIT 1
            """,
            (author_hash, review_id, body, now_ts - DUPLICATE_WINDOW_SEC),
        ).fetchone()
        if dupe:
            return jsonify({"error": "같은 내용의 댓글이 이미 등록되어 있어요."}), 409

        created_at = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
        conn.execute(
            """
            INSERT INTO comments (
                review_id, company, role, body, helpful, reports, created_at, created_ts, author_hash
            ) VALUES (?, ?, ?, ?, 0, 0, ?, ?, ?)
            """,
            (review_id, parent["company"], role, body, created_at, now_ts, author_hash),
        )
        conn.commit()
    finally:
        conn.close()

    return jsonify(fetch_public_reviews()), 201


@app.post("/api/comments/<int:comment_id>/report")
def report_comment(comment_id):
    init_db()
    conn = get_conn()
    try:
        conn.execute("UPDATE comments SET reports = reports + 1 WHERE id = ?", (comment_id,))
        conn.commit()
    finally:
        conn.close()
    return jsonify(fetch_public_reviews())


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
