import hashlib
import math
import os
import re
import sqlite3
import time
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(os.environ.get("DATA_DIR", "."), "reviews.db")
KST = timezone(timedelta(hours=9))

REVIEW_COOLDOWN_SEC = 20
COMMENT_COOLDOWN_SEC = 5
DUPLICATE_WINDOW_SEC = 60 * 60 * 24  # 24 hours

POST_TYPES = ("취업·직장 후기", "내부·관리자 건의", "원청·본청 개선")
COMMENT_ROLES = ("익명 현직자", "익명 퇴사자", "익명 취준생", "익명 협력사", "익명 기타")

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


def moderation_errors(texts):
    """Return a list of user-facing messages for blocked expressions."""
    issues = []
    rrn = phone = email = profane = name = False

    for t in texts:
        if not t:
            continue
        if RRN_RE.search(t):
            rrn = True
        if PHONE_RE.search(t):
            phone = True
        if EMAIL_RE.search(t):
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


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.get("/healthz")
def healthz():
    return jsonify({"ok": True})


@app.get("/api/load")
def load():
    return jsonify(fetch_public_reviews())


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
