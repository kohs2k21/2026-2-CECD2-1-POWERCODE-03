Created: 2026-12-01T22:30:00+09:00
Updated: 2026-12-01T22:30:00+09:00
Author: Claude Code
Status: current — API·DB(migration 037)·서비스 워커·설정 화면(설정 › 알림 설정 푸시 알림 카드) 구현. 실제 기기 수신은 미확인(11절)

# 푸시 알림 계약

- 범위: 새 사건·위험도 상승을 **켠 기기의 OS 알림(웹 푸시)** 으로도 보낸다(사용자 12/01). 브라우저를 닫아도 받는다. 이 문서는 구독·서명 키·감지·발송·재시도·제한·API·알림 내용·서비스 워커·설정 화면을 정한다
- 사용자 결정(12/01): 받는 사람 = 계정별 기기(각자 로그인한 기기에서 켠 계정, 그 계정의 알림 설정 위험도 하한을 따름) / 보내는 때 = 새 사건 + 위험도 상승만(묶이지 않은 판정 없음) / 계정마다 새 알림 시간당 10건, 넘으면 생략하고 다음 알림에 생략 수 / 문구 = 메일 제목 형식 재사용
- 전제: 웹 푸시는 https에서만 된다. 기업 주소 `https://aihub.inzent.com/dongguk/`(앱 경로 `/dongguk/`, [navigation.md](navigation.md) "앱 경로")에서 쓴다. 이 주소는 쿠키를 쓸 수 없어 구독을 로그인 토큰(Bearer)의 계정에 묶는다
- 구현: `backend/src/services/pushAlerts/`(`vapid.ts` 서명 키, `subscriptions.ts` 구독 값 검사·저장, `scan.ts` 감지, `outbox.ts` 발송·시험 발송·정리, `sender.ts` 전송·실패 분류, `message.ts` 문구, `runner.ts` 주기 작업), 경로 `backend/src/routes/pushAlertRoutes.ts`, 저장 migration `037_push_alerts.sql`(`infra/database/README.md` 037 절), 화면 `frontend/public/sw.js`·`frontend/src/services/push/pushClient.ts`·`frontend/src/features/settings/push/`
- 메일 알림([email-alerts.md](email-alerts.md))과 따로 돈다: 메일이 꺼져 있어도 푸시는 보낸다. 감지 읽기·사건 흐름 판단·사건 묶음 경계 대기는 메일과 같은 코드(`emailAlerts/scan.ts`의 `BATCH_SQL`·`incidentAlert`·`payloadOf`)를 자기 표로 쓴다
- 화면 안 알림(패널·배너, [notifications.md](notifications.md))과 별개다: 패널의 읽음과 무관하고, 푸시는 판정 기준(중간 판정부터 등)을 따르지 않는다 — 사건 소속이 정해진 최종 판정만 본다

## 1. 주기 작업

- API 프로세스 안에서 10초마다: 감지(3절) → 발송(5절). 하루 한 번 정리(30일 지난 발송 행, 30일 갱신 없는 알림 대상). 회차는 겹치지 않는다
- API 프로세스가 여럿이어도 감지는 `pg_try_advisory_xact_lock(81743, 2)`를 잡은 한 곳만, 발송은 행마다 `FOR UPDATE SKIP LOCKED`
- 실패는 `[push-alerts] tick failed: <코드>` 한 줄(같은 코드가 이어지면 다시 남기지 않음). 서명 키·연락처가 없으면 `push_not_configured`
- `DATABASE_URL` 없이 띄운 API에서는 돌리지 않는다

## 2. 구독(기기)

- 기기 1대 = `ops_push_subscriptions` 1행: 계정 id, endpoint(푸시 서비스 주소), `p256dh`(65바이트)·`auth`(16바이트) base64url
- **endpoint는 허용된 푸시 서비스만**: `fcm.googleapis.com`(Chrome·Edge·Android), `updates.push.services.mozilla.com`(Firefox), `*.push.apple.com`(Safari·iOS), `*.notify.windows.com`(Edge). https, 계정·포트 없음, 2,048자 이하. 그 밖은 400 `push_endpoint_not_allowed` — 서버가 그 주소로 요청을 보내므로 내부망 등으로 나가지 않게 한다. 보낼 때 한 번 더 확인한다
- 같은 endpoint를 다시 저장하면 같은 행(값 갱신). **다른 계정이 저장하면 그 행의 계정을 바꾼다**(기기는 하나, 마지막에 켠·로그인한 계정이 받는다). 앞 계정 앞으로 대기 중이던 발송은 지운다
- 계정당 10대. 넘으면 가장 오래 갱신이 없던 기기를 지운다
- 지워지는 때: 화면에서 끔·로그아웃(8절), 푸시 서비스가 없는 구독이라고 답함(404·410), 계정이 없어짐(감지 때 확인). 나이로는 지우지 않는다
- 세션이 만료만 된 기기(로그아웃하지 않음)는 구독이 남아 계속 받는다. 알림을 눌러 열면 로그인 화면이 먼저 나온다

## 3. 감지

- 처리 경계(`ops_push_alert_cursor`) 다음의 최종 판정 이벤트(`run_decision_events`)를 500건씩 읽는다. 경계가 없으면(처음) 그때의 최대 순번에서 시작한다(지난 판정은 보내지 않음)
- **켠 기기가 하나도 없으면 판단하지 않고 경계만 끝으로 옮긴다.** 나중에 켠 기기는 그 뒤에 처음 알림 조건을 만족한 사건부터 받는다
- 규칙: 이상(`status<>unavailable` ∧ `evidence.anomalous=true`) ∧ 위험도 있음(참고 이상) ∧ 사건 구성원. 사건 소속이 정해질 때까지(그 원본의 사건 묶음 경계가 그 이벤트를 지날 때까지) 기다린다 — 메일과 같다. 묶이지 않은 판정·위험도 미정·시계열 구간·작업은 보내지 않는다
- 알림 대상 = 사건 흐름(병합·이어짐으로 닿는 사건 전부, 키 `incident:<흐름 id>`). 보내는 때: 처음(opened) + 판단한 위험 단계보다 높아짐(risk_raised)만. 구성원이 늘기만 하면 보내지 않는다
- **받는 계정**: 기기를 켠 계정 중 알림 설정 위험도 하한(`ops_user_notification_settings.min_risk_level`, 행이 없으면 참고) 이상인 계정. 관리자·일반 사용자 구분 없음
- **계정별 사유**: 그 계정이 이 알림 대상의 발송 행을 가진 적이 없으면 새 사건, 있으면 위험도 상승. 예) 하한이 위험인 계정은 주의로 열린 사건을 받지 않다가 위험으로 오를 때 "새 사건"으로 받는다
- 대기 행 = 기기마다 1행. `UNIQUE (alert_id, risk_rank, subscription_id)` — 같은 알림 대상의 같은 위험 단계는 한 기기에 한 번만. 대기 행 INSERT와 경계 이동이 한 트랜잭션

## 4. 발송 제한

- 계정마다 새 알림(알림 대상·위험 단계 쌍, 시험 제외)이 최근 1시간에 10건이면 그 뒤 알림은 `suppressed`(발송 제한으로 생략)로 남기고 보내지 않는다
- 그 계정의 다음 알림 본문 끝에 `발송 제한으로 생략된 사건 N건이 있습니다.`(마지막으로 대기열에 들어간 알림 뒤의 생략 수)

## 5. 발송·재시도

- 상태: `queued` 대기 → `sending` 보내는 중(lease 5분) → `sent` 보냄 | `retrying` 다시 시도 대기 | `failed` 실패 | `suppressed` 생략
- 한 회차에 20건, 한 건씩. 요청마다 10초 제한. 내용은 RFC 8291로 암호화(`aes128gcm`), 요청은 서명 키로 서명(RFC 8292) — `web-push` 4.0.0
- 푸시 서비스에 넘기는 값: TTL 1시간, 긴급도(위험 = `high`, 그 밖 `normal`), topic = 알림 대상 id(기기가 꺼져 있는 동안 같은 사건의 새 알림이 앞 것을 바꿈)
- 결과 분류(`error_code`, 응답 번호 `http_status`만 남김 — 응답 본문·endpoint는 기록·로그에 없음):

| 응답 | 코드 | 처리 |
|---|---|---|
| 2xx | — | `sent`, 구독 `last_sent_at` 갱신 |
| 404·410 | `push_subscription_gone` | 그 구독 삭제(발송 행도 함께) |
| 429·5xx | `push_service_unavailable` | 1·5·15분 뒤 다시, 4번째 실패는 `failed` |
| 응답 없음·연결 오류 | `push_timeout`·`push_network_error` | 위와 같음 |
| 401·403 | `push_vapid_rejected` | `failed`(서명 키가 구독과 다름 — 화면이 다음에 열릴 때 새 키로 다시 구독) |
| 413 | `push_payload_too_large` | `failed` |
| 그 밖 4xx | `push_request_rejected` | `failed` |

- **보내는 중 멈춘 행**(lease 지남)은 다시 보낸다(`send_interrupted`, 시도 수가 남았을 때). 메일과 다르다 — 같은 알림이 두 번 가도 tag·topic이 같아 기기에서 앞 알림을 바꾼다
- **만료**: 만든 지 1시간이 지난 대기 행은 보내지 않는다(`push_expired`). 늦은 알림은 화면 알림으로 본다
- 기기가 다른 계정으로 넘어간 뒤 남은 행은 `push_subscription_reassigned`로 실패

## 6. 서명 키(VAPID)

- P-256 키 한 쌍. 공개 키는 화면이 구독할 때 쓰고(`GET /api/push/public-key`), 비밀 키는 API만 가진다(응답·오류·로그·DB에 없음)
- 출처(앞이 이김): 환경 변수 `PUSH_VAPID_PUBLIC_KEY` + `PUSH_VAPID_PRIVATE_KEY`(둘 다, base64url — 하나만 있거나 짝이 아니면 `push_vapid_key_invalid`, 파일로 넘어가지 않음) → 키 파일 `PUSH_VAPID_KEY_FILE`, 기본 = API 데이터 폴더(`USER_DATA_PATH`와 같은 폴더, compose `AUTH_DATA_DIR` → `/app/data/push-vapid.json`)
- 키 파일이 없으면 **처음 필요할 때 한 번 만든다**(공개 키 요청·발송): 임시 파일(0600)에 쓰고 fsync한 뒤 `link`로 건다 — 메일 비밀번호 키 파일과 같은 방식. 깨진 파일은 덮어쓰지 않는다(`push_vapid_key_invalid`)
- **키가 바뀌면 그 전 구독은 모두 못 쓴다.** 화면이 열릴 때 서버 키와 구독의 키를 비교해 다르면 다시 구독한다. 그 전까지 그 기기 발송은 `push_vapid_rejected`. 키 파일은 `users.json`과 함께 백업한다
- 연락처(서명에 넣는 값, 푸시 서비스 운영자가 문제를 알릴 곳): 환경 변수 `PUSH_VAPID_SUBJECT`(https 주소 또는 `mailto:` 주소) → 없으면 가장 먼저 만든 관리자 계정의 메일 주소(`mailto:<주소>`). 둘 다 없으면 `push_not_configured`
- **서버가 바깥으로 나가야 한다**: API 컨테이너에서 위 2절의 푸시 서비스 호스트 443으로. 막혀 있으면 발송이 `push_network_error`·`push_timeout`으로 다시 시도 뒤 실패한다

## 7. API(인증 필수, 계정 누구나 자기 기기만 — 오류 `{code}`)

| 요청 | 동작 |
|---|---|
| `GET /api/push/public-key` | 200 `{publicKey}`(base64url 65바이트). 서명 키·연락처가 없으면 503 `push_not_configured` |
| `PUT /api/push/subscription` | 본문 `{endpoint, keys:{p256dh, auth}}`(키는 base64·base64url, 패딩 유무 모두 받음) → 저장·갱신, 200 `{id}`. 400 `push_endpoint_not_allowed`·`invalid_push_subscription` |
| `DELETE /api/push/subscription` | 본문 `{endpoint}` → 내 기기만 지움, 200 `{removed: 0\|1}`(없거나 남의 것이면 0) |
| `POST /api/push/test` | 본문 `{endpoint}` — **내 기기 1대에만** 시험 알림을 바로 보내고 결과를 그대로 돌려준다: 200 `{status:"sent"\|"failed", errorCode, httpStatus}`(실패도 200 + `failed`, 성공 대체 없음). 404 `push_subscription_not_found`, 계정마다 10초에 1번 429 `push_test_rate_limited`, 503 `push_not_configured` |

- 본문 JSON만, 16KB 상한(400 `invalid_json`·413 `request_too_large`), 쿼리 없음(400 `unknown_push_filter`). Bearer 인증만(쿠키 없음)이라 CSRF 토큰 없음
- 저장소 오류 503 `push_alert_storage_unavailable`(원문 비노출). 401은 공통 인증 오류

## 8. 화면(설정 › 알림 설정 › `푸시 알림` 카드, 문구는 사용자 승인 대상 — `pushLabels.ts` 한 곳)

- 스위치 `이 기기에서 푸시 알림 받기` + 설명 `새 사건과 위험도 상승을 이 기기의 알림으로 받습니다. 위 알림 대상의 위험도 하한을 따릅니다.` 계정 누구나. 상태는 브라우저(권한·구독)에서 읽는다
- 켤 수 없는 까닭이면 스위치를 잠그고 설명 자리에 문구:

| 상태 | 문구 |
|---|---|
| https 아님 | `푸시 알림은 https 주소에서만 쓸 수 있습니다.` |
| iPhone·iPad Safari 탭 | `iPhone·iPad는 공유 버튼의 '홈 화면에 추가'로 설치한 앱에서만 푸시 알림을 켤 수 있습니다.` |
| 지원 안 함 | `이 브라우저는 푸시 알림을 지원하지 않습니다.` |
| 권한 차단 | `브라우저에서 이 사이트의 알림이 차단되어 있습니다. 브라우저 설정에서 알림을 허용한 뒤 다시 켜 주세요.` |

- 켜기 순서: 알림 권한 요청(누른 동작 안에서 가장 먼저) → 서비스 워커 등록 → 공개 키 → 구독 → 서버 저장. 서버 저장이 실패하면 브라우저 구독을 되돌린다. 결과 `이 기기에서 푸시 알림을 켰습니다.` / `푸시 알림을 켜지 못했습니다 · <코드>`(서버 코드, `push_permission_denied`·`push_permission_dismissed`, `network_error`, `http_<상태>`)
- 끄기: 서버 기록을 지운 뒤 브라우저 구독을 끈다. `이 기기에서 푸시 알림을 껐습니다.` / `푸시 알림을 끄지 못했습니다 · <코드>`(실패하면 켜진 상태 그대로)
- 켜진 동안 [시험 알림 보내기]: `시험 알림을 보냈습니다.` / `시험 알림 실패 · <코드>`
- 앱을 열 때(로그인한 화면 마운트, 계정이 바뀌면 다시): 이미 켠 기기면 서버 기록을 지금 계정·지금 서버 키에 맞춘다. 켜지 않은 기기는 건드리지 않는다(권한도 묻지 않음)
- 로그아웃: 그 계정 토큰으로 서버 기록을 지우고 브라우저 구독을 끈다. 기다리지 않고, 실패해도 로그아웃은 진행한다

## 9. 알림 내용(`message.ts`)

- 제목 `ESB 알림`. 본문 첫 줄 = 메일 제목에서 `[ESB 알림]`을 뺀 것: `<위험|주의|참고> · 사건 · <응답코드|채널> <값>[ · 위험도 상승]`. 둘째 줄 `새 사건|위험도 상승[ · 묶인 판정 N건][ · 거래 M건]`. 생략 줄(4절)
- 넣지 않는 것: 원문 로그·BODY, 거래 ID, 오류 원문. 값의 줄바꿈·제어 문자는 한 줄로, 80자에서 자른다
- `url` = 앱 경로 뒤 상대 주소(`analysis/incidents/<흐름 id>`, 시험은 `notifications`). 서버는 앱이 놓인 주소를 몰라도 된다
- `tag` = `esb-<알림 대상 id>`(시험 `esb-test`): 같은 사건의 위험도 상승이 새 사건 알림을 바꾼다(쌓이지 않음, 다시 울림)
- 시험: 본문 `푸시 알림 시험입니다.`

## 10. 서비스 워커(`public/sw.js`)

- 앱 경로 범위로 등록한다(`<앱 경로>/sw.js`, scope `<앱 경로>/` — 기업 주소는 `/dongguk/`). 캐시·오프라인 없음. nginx는 `/sw.js`에 `Cache-Control: no-cache`(새 빌드의 워커가 바로 바뀌게)
- push: 받은 JSON의 `title`·`body`·`tag`·`url`로 알림을 보인다. 읽지 못하면 `ESB 알림`·`새 알림이 있습니다`(iOS는 받으면 반드시 보여야 한다). 아이콘 = 앱 아이콘
- 알림을 누르면: 범위 안에 열린 창이 있으면 그 창을 앞으로 가져와 그 주소로 이동, 없으면 새 창. **범위 밖 주소는 열지 않고** 알림 화면(`notifications`)으로 간다
- 휴대폰: Android Chrome은 브라우저에서 바로, iPhone·iPad(iOS 16.4 이상)는 홈 화면에 추가한 앱에서만 된다([navigation.md](navigation.md) 웹 앱 정보)

## 11. 시험·검증 경계

- 단위(`backend/tests/push-alerts.test.mjs`, 가짜 값만): 서명 키 만들기·검사·키 파일·환경 변수, 연락처 형식, 허용 호스트·키 길이, 문구, 실패 분류·재시도
- 통합(`backend/tests/push-alerts.integration.mjs`, 로컬 PostgreSQL `qa_push_alerts*` + API 역할 + 가짜 전송): 인증, 키 파일, 구독 저장·계정 바뀜, 처음 회차·기기 없음, 묶음 경계 대기, 계정별 하한·사유, 내용, 410 삭제, 재시도, 시간당 제한, 없어진 계정, 만료, 멈춘 발송, 시험 발송, 끄기·정리, 다른 역할 42501. CI 단계 "Push alerts API and runner under runtime role"
- 화면(`frontend/tests/push-client.mjs`·`push-card.mjs`, 가짜 브라우저·가짜 fetch): 지원 판단, 켜기 순서·되돌리기, 서버 키 바뀜, 맞추기, 끄기, 로그아웃, 서비스 워커 표시·누름·범위 밖 주소, 카드 상태·문구
- 확인한 것(12/01 로컬): `/dongguk/` 빌드에서 카드 표시(권한 차단 상태), 공개 키·구독 저장·시험 발송 경로, 실제 `web-push` 전송이 가짜 FCM 주소에서 "없는 구독"으로 끝나 구독이 지워짐
- **확인하지 못한 것**: 실제 기기 수신(Android Chrome, iOS 홈 화면 앱, PC Chrome), 알림을 눌러 여는 동작, 기업 주소에서의 서비스 워커 등록, 기업 서버에서 푸시 서비스로 나가는 연결
