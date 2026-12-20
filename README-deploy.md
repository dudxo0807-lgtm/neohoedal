# 느그 회사 다닐만 하나(느회달) — 외부 공개 배포 가이드

> 2026-12-19 기준 공개 요금표·WHOIS 조회로 정리했습니다. 실제 가입·결제·도메인 구매는 하지 않았으며, 가격은 바뀔 수 있습니다.

## 1. 이 폴더 구성

| 파일 | 역할 |
| --- | --- |
| `index.html` | 화면(프론트). Pickle 미니앱과 외부 웹사이트에서 그대로 사용 |
| `app.py` | Flask 백엔드 + SQLite. 외부 배포용으로 `/`(index.html)와 `/healthz` 라우트 포함 |
| `requirements.txt` | 외부 호스팅에 설치할 파이썬 패키지 (Flask, gunicorn) |
| `Procfile` | Railway 등에서 쓰는 시작 명령 (`gunicorn app:app`) |
| `render.yaml` | Render Blueprint 예시 (콘솔에서 직접 설정해도 됨) |
| `public_jobs_seed.json` | 공공데이터포털 · 재정경제부 공공기관 채용정보에서 받은 채용 중 공고 시드(50건, **비밀값 없음**). API 키가 없는 환경(픽클 미니앱 등)에서도 이 파일로 공공기관 공고를 바로 보여 줌 |
| `sync_public_jobs.py` | 공공데이터포털 API에서 `ongoingYn=Y` 공고를 받아 `public_jobs_seed.json`을 갱신하는 스크립트. 환경변수 `DATA_GO_KR_API_KEY`가 있을 때만 동작 |
| 데이터 | `DATA_DIR`(기본값: 현재 폴더) 아래의 `reviews.db` SQLite 파일 |

익명 게시판 사용자 식별은 Pickle 밖(외부 웹)에서는 `X-User` 헤더가 없으므로 `IP + User-Agent` 해시로 대신합니다. 도배 쿨타임·중복 차단은 이 해시 기준으로 동작합니다.

## 2. 로컬에서 먼저 확인

```bash
cd mini-apps/is-your-company-worth-it
pip install -r requirements.txt
python app.py                 # http://localhost:5000
# 데이터 폴더를 따로 두려면:
# DATA_DIR=./data PORT=5000 python app.py
```

- `GET /` → 화면
- `GET /healthz` → `{"ok": true}`
- `GET /api/load`, `GET /api/reviews`, `POST /api/reviews`, `GET /api/comments`, `POST /api/comment` 등
- `GET /api/jobs`(필터: `q`, `industry`, `sido`, `sigungu`, `employment_type`, `status`, `source`=`public_data`|`user`, `company`), `POST /api/jobs`, `POST /api/jobs/<id>/report` — 채용 공고와 회사 후기 통계(`review_count`, `avg_rating`, `suggestion_count`)를 함께 반환. `job_stats`에는 `public_jobs`/`user_jobs`도 포함
- 공공기관 채용공고는 `source="public_data"`, `src_name="공공데이터포털 · 재정경제부 공공기관 채용정보"`, `src_url`(원문 공고), `deadline`(YYYY-MM-DD), `region_text` 필드를 가집니다. 공고 시드는 `python3 sync_public_jobs.py`로 갱신
- `GET /robots.txt`, `GET /sitemap.xml` — 검색 노출용 (사이트 주소는 `SITE_URL` 환경변수 또는 요청 주소 기준)

## 3. 환경변수

| 이름 | 설명 | 기본값 |
| --- | --- | --- |
| `PORT` | 서버 포트 (호스팅 업체가 자동 지정) | `5000` |
| `DATA_DIR` | `reviews.db`를 저장할 폴더. **영구 디스크 마운트 경로**로 지정 | 현재 폴더 `.` |
| `DATA_GO_KR_API_KEY` | (선택) 공공데이터포털 인증키. 설정하면 서버가 6시간마다 `재정경제부_공공기관 채용정보`에서 채용 중 공고를 자동 갱신. 없으면 저장소의 `public_jobs_seed.json`을 사용. **저장소·코드에 절대 적지 말 것** | 없음 |

## 4. 호스팅 선택지 비교 (2026-12-19 공개 요금 기준, 환율 1달러 ≈ 1,450원 가정)

| 서비스 · 플랜 | 월 비용 | 항상 켜짐? | 데이터 영구 저장 | 커스텀 도메인 | 메모 |
| --- | --- | --- | --- | --- | --- |
| **Render — Free** | $0 | ❌ 15분 유휴 후 슬립, 첫 요청 시 약 1분 대기 | ❌ 영구 디스크 불가 → 재시작·재배포 시 SQLite 데이터 소실 | 가능 | 무료 테스트·데모용. 실제 운영 데이터에는 부적합 |
| **Render — Starter** ⭐ | $7 + 디스크 1GB $0.25 = **약 $7.25/월 (약 1.05만 원)** | ✅ | ✅ Persistent Disk (유료, $0.25/GB/월) | 가능 (무료 TLS) | GitHub 연동 자동 배포, 설정 가장 쉬움. **추천** |
| **Railway — Free** | $0 (매월 $5 사용 크레딧, 카드 불필요) | ❌ 요청 없으면 5~10분 후 슬립 | △ 0.5GB 볼륨 (크레딧 소진 시 정지) | ❌ 컨테이너 서비스 무료 플랜은 미지원 | 가볍게 시작할 때 |
| **Railway — Hobby** | **$5/월** (포함 사용량 $5, 초과 시 종량) | ✅ | ✅ 최대 5GB | 가능 | 설정이 간단하고 월 비용 예측이 쉬움 |
| **Fly.io — 종량제** | 카드 등록 시 매월 $5 크레딧. 최소 머신 `shared-cpu-1x` 256MB **$2.19/월**, 512MB **$3.69/월** + 볼륨 소액 | ✅ | ✅ 볼륨 | 가능 | 가장 저렴할 수 있지만 CLI·설정 필요. 리전 `nrt`(도쿄) 또는 `sin`(싱가포르) 권장. 머신 가격은 최저가 리전 기준이라 아시아 리전은 조금 다를 수 있음 |

> 참고: PythonAnywhere 무료 플랜은 커스텀 도메인 연결이 유료라 이번 비교에서 제외했습니다.

**추천 요약**
- **가장 간단·안정적:** Render Starter + 1GB 디스크 → 월 약 1.05만 원 + 도메인 값
- **가장 저렴:** Fly.io 256~512MB 머신 + 볼륨 → 월 3천~5천 원대(+도메인 값)
- **무료로 먼저 맛보기:** Render Free (단, SQLite 데이터가 사라지므로 테스트 전용)

## 5. 도메인 후보 (2026-12-19 WHOIS 조회 — 4개 모두 미등록 확인)

| 후보 | 성격 | 예상 비용(연, VAT 포함) | 메모 |
| --- | --- | --- | --- |
| **`neohoedal.com`** ⭐ | 가장 표준적인 주소 | Cloudflare Registrar 원가 판매 **약 $11.17 (약 1.6만 원), 첫해=갱신 동일** / 가비아 첫해 20,900원, 갱신 27,500원 | 갱신가 인상이 없는 Cloudflare·Porkbun($11.81) 추천. 가비아 행사가는 2026-12-31까지 |
| **`neohoedal.kr`** | 한국 도메인 | 가비아 신규 **17,600원**, 갱신 24,200원 (행사가 12/31까지) | 한국 주소 보유자만 등록 가능(영태님 해당). 원화 결제·한국어 안내가 편함 |
| **`neohoedal.co.kr`** | 법인·단체 느낌 | 가비아 신규 17,600원, 갱신 24,200원 | `.kr`과 동일 가격대 |
| **`neohoedal.net`** | `.com` 대안 | 연 1.6만 원 안팎 (.com과 비슷) | `.com`이 막힐 때 백업 |

- 보너스: 한글 도메인 `느회달.kr`도 가비아에서 등록 가능(주소창에 한글로 입력 가능).
- **추천:** `neohoedal.com`(해외 등록처 이용 시 첫해·갱신 모두 약 1.6만 원, WHOIS 개인정보 가림 무료) 또는 `neohoedal.kr`(국내 결제가 편하면).
- 도메인 연결 순서: 호스팅 콘솔에서 **Custom Domain 추가** → 표시되는 DNS 레코드(A/CNAME 또는 네임서버)를 도메인 등록처 DNS에 입력 → HTTPS 인증서 자동 발급 확인(보통 몇 분~몇십 분).

## 6. 배포 절차 — Render 예시

1. 이 폴더를 GitHub 저장소에 올립니다(비공개 저장소 가능).
2. Render 대시보드 → **New → Web Service** → 저장소 선택
   - Runtime: Python
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT`
   - Instance Type: **Starter ($7/월)**
3. **Disks → Add Disk**: Name `neohoedal-data`, Mount Path `/var/data`, Size 1GB ($0.25/월)
4. **Environment → Add Environment Variable**: `DATA_DIR` = `/var/data`
   - (선택) 공공기관 채용공고 자동 갱신을 켜려면 `DATA_GO_KR_API_KEY` = 공공데이터포털 인증키(디코딩 키)도 추가합니다. 없어도 `public_jobs_seed.json`의 공고 50건이 그대로 보입니다.
   - 또는 저장소에 있는 `render.yaml`(Blueprint)을 쓰면 위 2~4가 자동 설정됩니다. 콘솔에서 직접 해도 동일합니다.
5. 배포 후 `https://<서비스>.onrender.com/healthz` 가 `{"ok": true}` 인지, `https://<서비스>.onrender.com/` 화면이 뜨는지 확인
6. **Settings → Custom Domains → Add Custom Domain** → 산 도메인 입력 → 안내되는 DNS 레코드 등록

**Railway 요약:** New Project → GitHub 저장소 연결(시작 명령은 `Procfile` 자동 인식) → Volume 추가 후 `/data`에 마운트 → 변수 `DATA_DIR=/data` → Settings에서 Custom Domain 추가(무료 플랜은 불가, Hobby $5/월 필요).

**Fly.io 요약:**
```bash
fly launch                                  # Dockerfile 자동 감지/생성
fly volumes create neohoedal_data --size 1 --region sin
# fly.toml 에 추가: [mounts] source="neohoedal_data" destination="/data"
# 환경변수 DATA_DIR=/data, PORT=8080 (internal_port 맞춤)
fly deploy
fly certs add neohoedal.com
```

## 7. 공개 전 운영·법적 체크리스트

- [ ] **개인정보처리방침·이용약관** 페이지: 게시자는 익명이지만 접속 IP·User-Agent 해시·작성 식별 해시가 서버 로그와 SQLite에 저장됩니다. 수집 항목, 보관 기간, 삭제 요청 창구를 안내하세요.
- [ ] **삭제·정정 요청 창구**(이메일 또는 문의 폼): 신고 3회 누적 자동 숨김은 이미 구현되어 있지만, 당사자 요청에 응할 창구가 있어야 명예훼손 분쟁에 대응하기 쉽습니다.
- [ ] **게시물 관리 규칙**: 실명·연락처·주민번호·욕설·실명+직책 비방은 등록 차단, 도배 쿨타임(글 20초/댓글 5초), 24시간 내 동일 내용 중복 차단이 `app.py`와 `index.html`에 들어 있습니다. 문구·정책은 공개 전에 한 번 더 점검하세요.
- [ ] **시드 글 점검**: 지금 3개의 예시 글은 "(예시)"가 붙어 있습니다. 실제 서비스 전에는 삭제하거나 실제 후기로 교체하는 것이 좋습니다.
- [ ] **백업**: `reviews.db` 파일을 주기적으로 복사해 두세요. Render 영구 디스크는 자동 백업이 없습니다.
- [ ] **수익화(광고·쿠팡 파트너스 등)**: 붙이기 전에 사업자 등록, 표시광고·개인정보 고지 요건을 검토하세요.
- [ ] **장애 시**: SQLite 파일 손상에 대비해 `reviews.db`를 백업한 뒤 재배포하면 됩니다.

## 8. 이번에 하지 않은 것

- 유료 결제, 호스팅 계정 가입, 도메인 구매, 외부 서비스 약관 동의 — 모두 하지 않았습니다. 영태님이 위 선택지에서 고르시면 그대로 진행할 수 있도록 파일만 준비해 두었습니다.
- 공공데이터포털 API 키는 저장소·코드·시드 파일 어디에도 넣지 않았습니다. `DATA_GO_KR_API_KEY` 환경변수로만 읽습니다.
