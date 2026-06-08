# Naver Land Tracker

네이버페이 부동산 지역 매물을 SeleniumBase UC Chrome으로 확인하고, 신규 매물만
SQLite에 기록한 뒤 Discord Webhook으로 알리는 개인용 FastAPI 서비스입니다.

## 실행

```bash
cp .env.example .env
# .env의 DISCORD_WEBHOOK_URL과 GOOGLE_MAPS_API_KEY를 수정
uv sync
uv run python test_crawler.py
uv run uvicorn main:app --host 127.0.0.1 --port 8000
```

브라우저 대시보드:

```text
http://127.0.0.1:8000/
```

대시보드에서 매물을 찜하고 `찜한 매물만` 필터로 모아볼 수 있습니다.
삭제한 매물은 목록에서 사라지며 이후 크롤링에서도 다시 등록되거나 알림되지
않습니다.

크롤러만 직접 테스트하는 명령:

```bash
uv run python test_crawler.py
```

UC Chrome 창이 열리고 현재 조건의 최근 매물 5개가 터미널 표로 출력됩니다.

상태 확인:

```bash
curl http://127.0.0.1:8000/health
```

현재까지 저장된 매물 조회:

```bash
curl 'http://127.0.0.1:8000/properties'
```

페이지네이션:

```bash
curl 'http://127.0.0.1:8000/properties?limit=100&offset=0'
```

네이버 원본 응답까지 포함:

```bash
curl 'http://127.0.0.1:8000/properties?include_raw=true'
```

수동 실행 및 스케줄러 제어:

```bash
curl -X POST http://127.0.0.1:8000/scheduler/run
curl -X POST http://127.0.0.1:8000/scheduler/pause
curl -X POST http://127.0.0.1:8000/scheduler/resume
```

기본 설정은 12분마다 실행됩니다. 최초 실행 시에는 현재 매물을 기준선으로 DB에만
저장하며, 이후 처음 등장한 매물 ID부터 Discord 알림을 전송합니다.
매물 상세 API의 전체 사진 URL을 SQLite에 JSON 배열로 저장합니다. Discord에는
사진을 직접 내려받아 10장 단위의 여러 Embed 메시지로 나누어 전부 첨부합니다.
상세 매물 설명과 중개사 정보도 함께 갱신하며, 연락처는 `010`으로 시작하는
휴대전화 번호만 저장해 대시보드와 Discord 알림에 표시합니다.

검색 범위는 용산구 갈월동과 후암동입니다. Google Routes API가 설정된 경우
`서울특별시 용산구 한강대로 372`까지 평일 오전 9시 도착 기준 도어투도어
30분 이내인 매물만 저장하고 알립니다. 경로 결과는 좌표별로 7일간 캐시합니다.

가격 조건은 전세/월세, 최대 보증금 25,000만원, 최대 월세 100만원입니다.
최소 조건은 전용 7평, 전세 보증금 5,000만원, 월세 보증금 500만원,
월세액 30만원입니다. 지하·반지하·명시적인 1층 매물은 제외합니다.
가격은 네이버 API와 같은 만원 단위로 설정합니다.

## 주의

- Chrome 창이 실제로 열리는 headed UC 모드입니다.
- 개인적인 저빈도 모니터링 용도로만 사용하고 네이버 이용약관과 robots 정책을
  확인하세요.
- Google Cloud에서 Routes API를 활성화하고 서버용 API 키를 발급해야 통근
  필터와 스케줄러가 동작합니다.
