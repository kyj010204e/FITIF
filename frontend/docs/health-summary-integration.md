# FITIF 홈 건강 카드 연동

홈의 혈당, 스트레스, 컨디션이 API 연동 예시다. 혈압, 식이, 운동은 요약 컴포넌트가 등록될 때까지 `연동 전`으로 표시된다.

| 파일 | 팀원이 수정할 부분 |
| --- | --- |
| `src/pages/homeHealthCards.ts` | 해당 지표에 `Preview`를 등록한다. 상세 페이지를 만들었다면 카드의 `href`도 등록한다. |
| `src/stress/StressPreview.tsx` | 단일 API에서 기록을 가져오는 카드 예시다. |
| `src/components/RecentGlucosePreview.tsx` | 수동 기록과 CGM을 함께 사용하는 카드 예시다. |
| `src/health/useHealthSummary.ts` | 로그인 토큰, 기간 변경, 요청 취소, 재조회를 처리한다. |
| `src/health/HealthSummaryStatus.tsx` | 불러오는 중, 기록 없음, 조회 실패, 연동 전 상태를 표시한다. |
| `src/App.tsx` | 새 상세 페이지가 필요하면 라우트를 등록한다. |

## 새 모듈 연결 순서

1. 팀에서 API 경로, 인증, 날짜 범위, 응답 필드와 단위를 합의한다.
2. 카드 컴포넌트가 `period`를 받게 하고, 컴포넌트 바깥에 `(token, period, signal)`을 받는 조회 함수를 만든다. `fetch`에 Bearer 토큰과 `signal`을 넘기고, HTTP 오류는 예외로 전달한다.
3. 카드에서 `useHealthSummary(period, load)`를 호출한다. `result.status`가 `loading` 또는 `error`면 공통 상태 컴포넌트를 사용한다. 요청이 성공한 경우 결과가 비었으면 `empty`를, 값이 있으면 요약과 단위를 표시한다.
4. `homeHealthCards.ts`에서 지표에 컴포넌트를 등록한다. 혈당이나 스트레스 카드에서 쓰는 형태 그대로 `Preview: MyPreview`를 추가한다.
5. PC에서 `npm run build`를 실행하고 모바일 화면에서 정상 응답, 빈 응답, 503 후 재조회, 빠른 기간 전환을 확인한다.

## 기존 API 예시

| 지표 | 경로 | 기간 및 응답 |
| --- | --- | --- |
| 스트레스 | `GET /api/stress/readings` | 한국 날짜 `start`, `end`를 양끝 포함으로 전송한다. 응답 예시는 `[{"recorded_on":"2026-12-01","score":4}]`이다. 최신순이다. |
| 혈당 | `GET /api/glucose/readings`, `GET /api/cgm/readings` | `start_at`, `end_at`을 UTC ISO 문자열로 전송한다. 응답의 `measured_at`과 `glucose_mg_dl`을 사용한다. |

공통 `period.start`와 `period.end`는 밀리초 단위다. 시작은 포함하고 끝은 제외한다. 홈의 오늘, 일주일, 2주, 한달은 한국시간 자정을 기준으로 오늘을 포함한다. 날짜만 받는 API에는 `period.end - 1`을 사용해 마지막 포함 날짜를 구한다.
