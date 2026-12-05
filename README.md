# 좌석 알리미 (대한항공)

지정한 대한항공 항공편에 좌석이 생기면 **텔레그램으로 알림**을 보내 주는 프로그램입니다.
GitHub 서버에서 자동으로 실행되므로 PC를 켜 둘 필요가 없습니다.

- 조회 간격: 5분 / 10분 / 15분 / 30분 / 1시간 (GitHub 서버 사정으로 몇 분씩 늦어질 수 있음)
- 알림: 좌석 발생, 좌석 유지 중 재알림(선택), 다시 매진, 하루 요약(선택), 연속 조회 실패
- 텔레그램 명령어: `/상태` `/중지` `/재개`
- 휴대폰 설정 화면: 날짜, 구간, 인원, 편명, 간격 변경 및 현황 확인

---

## 설치 순서 (아이폰 기준)

### 1. GitHub 저장소 만들기
1. github.com 로그인 → 오른쪽 위 **＋** → **New repository**
2. Repository name: `seat-alert`
3. **Public** 선택 (무료로 5분 간격 실행을 하려면 공개 저장소여야 함)
4. **Create repository**

> 공개 저장소라서 `config.json`의 감시 대상(날짜·편명)이 다른 사람에게 보일 수 있습니다.
> 텔레그램 봇 토큰은 아래 4단계의 'Secret'에 저장하므로 공개되지 않습니다.

### 2. 코드 올리기
- Claude에 GitHub을 연결하셨다면 Claude가 직접 올려 드립니다.
- 직접 올리실 때는 이 폴더의 파일을 같은 구조로 업로드합니다.

### 3. 텔레그램 알림 봇 만들기 (2분)
1. 텔레그램에서 **@BotFather** 검색 → 대화 시작
2. `/newbot` 입력
3. 봇 이름 입력 (예: `내 좌석 알리미`)
4. 봇 아이디 입력. 반드시 `bot`으로 끝나야 합니다 (예: `etrusco_seat_bot`)
5. BotFather가 보내 주는 **토큰**(`123456789:AA...` 형태)을 복사

### 4. 토큰을 GitHub에 저장
1. 저장소 → **Settings** → **Secrets and variables** → **Actions**
2. **New repository secret**
3. Name: `TELEGRAM_BOT_TOKEN` / Secret: 복사한 토큰 → **Add secret**

### 5. 봇과 대화 시작 + 첫 실행
1. 텔레그램에서 방금 만든 봇을 검색해 **`/start`** 전송
2. GitHub 저장소 → **Actions** 탭 → (처음이면 *I understand… enable* 버튼) → **seat-alert** → **Run workflow**
3. 2~3분 뒤 텔레그램으로 "✅ 좌석 알리미가 연결되었습니다" 메시지가 오면 완료

이후 5분마다 자동으로 깨어나 설정한 간격마다 조회합니다.

### 6. (선택) 휴대폰 설정 화면
1. 저장소 → **Settings** → **Pages** → Branch: `main` / 폴더: `/docs` → **Save**
2. 1~2분 뒤 `https://<GitHub아이디>.github.io/seat-alert/` 접속
3. Safari 공유 버튼 → **홈 화면에 추가** → 앱처럼 사용
4. 현황 확인은 바로 됩니다. **설정 저장**과 **지금 바로 조회**를 쓰려면 토큰이 한 번 필요합니다.
   - GitHub → 오른쪽 위 프로필 → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token
   - Repository access: **Only select repositories** → `seat-alert`
   - Permissions: **Contents: Read and write**, **Actions: Read and write**
   - 생성된 토큰(`github_pat_...`)을 설정 화면의 **연결 설정**에 입력

---

## 설정 항목 (`config.json`)

| 항목 | 설명 | 예 |
|---|---|---|
| `enabled` | 감시 켜기/끄기 | `true` |
| `trip_type` | 왕복 `RT` / 편도 `OW` | `"RT"` |
| `origin` / `destination` | 출발·도착 공항 코드 | `"ICN"` / `"NRT"` |
| `depart_date` / `return_date` | 가는 날 / 오는 날 | `"2026-12-25"` |
| `adults` | 성인 수 (이 인원 모두 예약 가능할 때만 '가능'으로 판단) | `2` |
| `out_flight` / `ret_flight` | 감시할 편명 (비우면 아무 편이나) | `"KE701"` / `"KE712"` |
| `alert_when` | `all`: 입력한 편이 모두 가능할 때 / `any`: 하나라도 가능할 때 | `"all"` |
| `interval_min` | 조회 간격(분): 5, 10, 15, 30, 60 | `10` |
| `repeat_alert_min` | 좌석이 계속 있을 때 재알림 간격(분), 0이면 안 함 | `30` |
| `daily_report_hour` | 하루 요약 알림 시각, `null`이면 안 함 | `9` |

지원 공항: ICN, GMP, PUS, CJU, TAE, CJJ, NRT, HND, KIX, FUK, NGO, CTS, OKA
(다른 공항은 `seat_alert.py`의 `AIRPORTS`에 추가)

---

## 알아둘 점
- **결제는 직접** 하셔야 합니다. 알림을 받으면 대한항공 앱/홈페이지에서 바로 예약하세요.
- 대한항공 홈페이지가 GitHub 서버의 접속을 막거나 화면 구조를 바꾸면 조회가 실패할 수 있습니다.
  3회 연속 실패하면 텔레그램으로 실패 화면과 함께 알려 드립니다.
- 출발일이 지나면 자동으로 조회를 멈춥니다. 다 쓰고 나면 설정 화면에서 **감시 켜기**를 끄거나 저장소를 삭제하세요.
