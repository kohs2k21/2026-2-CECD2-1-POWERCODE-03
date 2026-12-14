# 알림·사용자별 설정 규약

- 관련 작업: #20 WebUI 레이아웃 구조 개편, #100 프론트 기반(알림 전체 페이지 폐지), #101 하위 8 알림·설정 + 사용자별 저장 API
- 진입: 우상단 알림 버튼(배지) → 알림 패널(PC). 휴대폰 폭은 알림 버튼 → 알림 페이지 `/notifications`(사용자 11/21 — #100에서 폐지했던 주소를 다시 씀, navigation.md 휴대폰 폭)
- 알림 = 신규 알림 목록 + 해당 화면 바로가기(와이어프레임 #93 bell). 메일 알림은 [email-alerts.md](email-alerts.md)(관리자 설정, 사건 흐름·위험도 판단은 아래 알림 단위와 같음, 패널의 사용자별 설정·읽음과 무관 — 사용자 11/21). 기기 OS 알림(웹 푸시)은 [push-alerts.md](push-alerts.md)(계정별 기기, 새 사건·위험도 상승만, 패널 읽음과 무관 — 사용자 12/01). 메신저 알림은 범위 밖. 작업 알림(학습·비교 평가 종료, 관리자)은 아래 "작업 알림" 절(사용자 11/14 승인)
- 저장: 마이그레이션 `022_user_settings_notifications.sql`(API 역할만, `infra/database/README.md` 022 절), 프로토콜 알림 처리 기록 `023_protocol_alert_actions.sql`(023 절), 알림 조회 기간 열 `026_notification_window_days.sql`(026 절), 작업 알림 읽음·설정 `028_job_notifications.sql`(028 절)

## 알림 단위(사용자 11/13 "사건 단위 + 묶이지 않은 판정")

- 알림 항목은 저장하지 않고 API가 읽을 때 만든다. 원천: `run_decision_events`(최종 판정·중간 판정 기록 이벤트, 006·012) + 판정·중간 기록 스냅샷 + 사건(019)
- 알림 순번 = `run_decision_events.id`(커밋 순서). 조회 범위 = 최근 5,000개 이벤트(`window.events`, 요청 비용 상한) 중 사용자 알림 조회 기간(`window.days` = 설정 `windowDays`일) 안의 이벤트. 범위 밖으로 밀려난 항목은 패널에서 사라지고 `window.truncated=true`
  - 기간은 순번 경계로 쓴다: 범위 = 순번 > max(최대 순번 − 5,000, 개수 범위 안에서 "지금 − `windowDays`일"보다 이른 마지막 이벤트 순번). 이벤트 시각(`created_at`)은 순번을 붙이는 같은 잠금 아래 기록돼 순번 순서와 같다
  - `window.fromSeq` = 범위 첫 순번, `window.truncatedBy` = 범위를 정한 쪽: `days`(기간보다 이른 이벤트가 있음) / `events`(기간 안 이벤트가 5,000개를 넘음) / `null`(잘림 없음)
  - 경계 사례: 기간 판단은 개수 범위(최근 5,000개) 안만 본다. 그 안의 이벤트가 모두 기간 안이면 개수 상한으로 잘려 나간 이벤트가 전부 기간 밖이어도 `events`
  - 미확인 수·읽음 요청(항목)·프로토콜 [이상 유지] 뒤 읽음 판단("범위 밖이면 읽음")도 같은 범위. 항목 읽음 행 정리는 개수 범위로만 한다(기간을 늘리면 다시 보이는 항목이 읽음을 잃지 않게). [이상 유지] 요청은 개수 범위에서 묶음을 찾는다(관리자 명령, 기간과 무관)
- 이벤트 판단(사용자 알림 설정, Detector 위험도 틀 Q-N1·Q-N1-1 ②): 이상 ∧ 판정 기준 충족 ∧ [위험도 ≥ 하한 ∨ (미정 포함 ∧ 단계 없는 근거 있음)]
  - 이상: 최종 판정 = `status<>unavailable` ∧ `evidence.anomalous=true`(analysis-ui 이상 신호, 이상 징후 포함). 중간 기록 `first_anomaly`·`evidence_added` = 이상
  - 판정 기준 `decisionBasis`: `interim` 중간 판정부터(중간 기록·최종) / `final_any` 최종(부분 포함) / `final_complete` 최종 완료만(`status=complete`)
  - 위험도: 저장된 v4 `composite.risk`만(재계산 없음, D7). v3·형식 오류 = 위험도 미정. 단계 없는 근거 = `status<>rated` 또는 `unratedMethods`가 비어 있지 않음
  - 정상·정상 여부 미확인은 알림 아님(D8)
- 묶이지 않은 판정 항목: 키 `job:<detect 작업 ID>`(작업 없는 이전 판정은 `decision:<판정 ID>`). 그 작업의 최종 판정이 사건 구성원이면 이 항목은 없고 사건 항목에 든다
  - 알림(순번 갱신) 사유 `reason`: `opened` 처음 통과, `risk_raised` 앞서 통과한 이벤트보다 위험도 상승, `withdrawn` 앞서 통과한 뒤 최종 없음(`no_final`) 또는 이상이 아닌 최종(재처리 대체 결과)
  - 근거 추가·최종 도착만으로는 순번이 바뀌지 않는다(D8: 같은 알림 내용만 갱신)
  - 항목 단계 `stage`: 최종 판정이 있으면 `final`(철회면 `cleared` = 이상이 아닌 최종). 재시도 대체 때 012 트리거가 새 시도 최종 뒤에 이전 시도 `superseded`를 기록하므로 마지막 이벤트 종류로 정하지 않는다. 최종이 없으면 철회는 `no_final`, 그 밖은 마지막 이벤트 `interim`·`updated`·`superseded`
- 사건 항목: 키 `incident:<흐름 id>`. 흐름 = 구성원 사건에서 병합(양방향)·이어짐(양방향)으로 닿는 사건 전부(사건 상세 `resolveFlow`와 같은 걸음). 흐름 id = 닿은 사건 중 (`opened_at`, 병합 뿌리 id)가 가장 작은 사건의 병합 뿌리 = 사건 보기 화면의 흐름 id(첫 구간). 병합 뿌리 = `merged_into`를 끝까지 따라간 사건. 어긋난 연결(incidents-ui flags)은 거르지 않아 그런 흐름은 화면 id와 다를 수 있음
  - 구성원 판정(최종)마다 판단: 첫 통과 구성원 `opened`, 위험도 상승 `risk_raised`, 그 밖 `grew`. 사건 위험도 = 통과한 구성원 위험도 최고값, `memberDecisions` = 조회 범위 안 통과 구성원 수
- 프로토콜 항목(contracts/protocol-settings-ui.md 5절): 키 `protocol:<sha256 64 hex>`, 묶음 (인터페이스, pathKey) — 최종 판정 `evidence.protocolReview`의 일치하지 않은 경로마다(경로 없는 미등록 인터페이스는 인터페이스 단위). **관리자 목록·배지에만**(일반 사용자 목록·배지·읽음 요청에서 빠짐). 범위 안에서 처음 나온 판정 1번만 알림(`first_seen`, 처리 전 묶음은 첫 판정이 범위 밖으로 밀리면 범위 안 가장 이른 판정으로 다시 알림), 사용자 알림 설정과 무관. [이상 유지] 뒤 순번은 유지 시점 순번을 넘지 않고 그 순번이 범위 밖이면 읽음(다시 알리지 않음). 항목 읽음은 023 `ops_user_protocol_alert_reads`
  - 12/14 개정(룰 세트 v5, protocol-settings-ui.md 5.1절): 새 형식 판정은 **정상 판정**에 `protocolReview` **version 2**를 붙인다 → 묶음 (인터페이스, 구성 키 또는 ""), 키 `protocol:` + sha256(`jsonb_build_array(2, interfaceId, coalesce(compositionKey, ''))::text`)(v1 키와 겹치지 않음). 알림 시점·범위 이동·관리자만·항목 읽음은 v1과 같다. [이상 유지] 없음, 상태 `protocol.resolution`은 읽을 때 현재 룰 세트와 대조(`added`·`confirmed`·null). v1 항목은 그대로
- 미확인: 항목 순번 > max(모두 읽음 순번, 그 항목 읽음 순번). 묶인 판정의 순번은 판정 이벤트 순번이므로 "모두 읽음" 뒤에 사건으로 묶여도 다시 미확인이 되지 않는다. 새 구성원이 추가되면(순번 증가) 다시 미확인. 작업 항목은 아래 절(종료 시각 기준)

## 작업 알림(028, 와이어프레임 badgeDetect·notifJobs·notifyJob)

- 대상: v03 `training` 큐의 `train`(학습)·`compare`(비교 평가) 작업 중 `succeeded`·`failed`로 끝난 것. 대기·실행 중·재시도 대기(대기 + 오류 코드)·`blocked`·그 밖 종류는 없음. 모델 교체는 작업 행이 없는 동기 적용(operations-ui.md 활성 집합)이라 작업 알림이 없다
- 관리자만 ∧ 설정 `includeJobs`(기본 true). 일반 사용자 목록·배지·읽음 요청에는 없다(작업 화면이 관리자 전용). 요청자와 무관하게 모든 관리자에게 같은 작업이 보인다(작업 목록과 같음)
- 항목 키 `work:<run_jobs id>`(`job:`은 판정 항목 키). 알림 시각 `notifiedAt` = 종료 시각(`finished_at`), 사유 `reason` = `finished`
- 조회 기간: 종료 시각이 지금 − `windowDays`일 이후(판정 이벤트 5,000개 상한과 무관, `window`는 판정 이벤트 범위만 설명)
- 정렬 순번 `seq` = 종료 시각 이전 마지막 판정 이벤트 순번(개수 범위 안, 없으면 `0` — 범위가 밀려도 같은 값이라 커서가 흔들리지 않음). 목록 정렬·커서에만 쓰고 읽음 판단에는 쓰지 않는다(작업 종료는 판정 이벤트 순번을 받지 않음). 판정 이벤트가 멈춘 뒤 끝난 작업들은 순번이 같으므로 목록은 순번 다음에 알림 시각으로 정렬한다(API 표 목록 정렬)
- 미확인 = 종료 시각 > max(작업 모두 읽음 경계, 그 작업 읽음 시각). 모두 읽음은 판정 순번(`through`)과 함께 응답 `latestJobAt`(작업 알림 대상 중 가장 늦은 종료 시각, 기간 무관)을 `jobsThrough`로 보낸다 — 화면이 본 응답까지만 읽음. 서버는 경계를 그때 가장 늦은 종료 시각 이하로 줄이고 되돌리지 않는다(GREATEST). 항목 읽음은 `{key:"work:…", seq}`(seq는 형식만 검사), 저장값 = 그 작업의 현재 종료 시각
- 한계: 종료 시각은 작업자 트랜잭션 안의 `clock_timestamp()`라 커밋 순서와 몇 ms 어긋날 수 있다. 화면이 `latestJobAt`을 받은 뒤 그보다 이른 종료 시각으로 늦게 커밋된 작업은 그 모두 읽음에 포함된다(드묾, 판정 알림은 순번이라 없음)
- 작업 읽음 행은 작업 모두 읽음 경계 이하이거나 최대 조회 기간(30일)보다 오래된 작업의 것을 지운다(읽음 요청 때)

## 시계열 알림(035, contracts/trend-decision.md 12절, 사용자 11/30)

- 창 변화 규칙 구간(trend-decision.md 17절, 12/13)도 같은 표·같은 알림이다(위험도로 거르지 않음 — 사용자 12/13 결정 4). 항목 모양은 그대로이고 바로가기 상세가 규칙 이름·위험도를 보인다
- 대상: 시계열 이상 구간(`run_trend_episodes`) 1개 = 알림 1건. 항목 키 `trend:<구간 id>`, 알림 시각 `notifiedAt` = 구간 `opened_at`, 사유 `reason` = `opened`(구간이 커지거나 닫혀도 다시 알리지 않음). 위험도 없음
- 모든 사용자(관리자 전용 아님) ∧ 설정 `includeTrend`(기본 true) ∧ `includeUnrated`(위험도 단계가 없는 항목이라 — `minRiskLevel`과 무관). 메일 알림 대상 아님
- 조회 기간: `opened_at`이 지금 − `windowDays`일 이후(판정 이벤트 5,000개 상한과 무관). 정렬 순번 `seq`는 작업 알림과 같은 규칙(그 시각 이전 마지막 판정 이벤트 순번, 정렬에만 씀)
- 미확인 = `opened_at` > max(시계열 모두 읽음 경계 `trend_read_through`, 그 구간 읽음 `read_through`). 모두 읽음은 응답 `latestTrendAt`(시계열 알림 대상 중 가장 늦은 `opened_at`, 기간 무관)을 `trendThrough`로 보낸다(작업 알림 `latestJobAt`·`jobsThrough`와 같은 규칙 — 지금 가장 늦은 `opened_at` 이하로 줄이고 되돌리지 않음). 항목 읽음 `{key:"trend:…", seq}`, 저장값 = 그 구간 `opened_at`(035 `ops_user_trend_notification_reads`). 시계열 읽음 행은 모두 읽음 경계 이하이거나 30일보다 오래된 것을 지운다
- 실시간: `GET /api/pipeline/events?include=trend`(또는 `interims,trend`)에서 새 구간마다 `event: trend` `data: {episodeId, sourceId, adapterType, processId, openedAt}`. `id:` 줄이 없어 연결 커서(Last-Event-ID = 판정 순번)는 그대로다. 서버는 연결 시점 최대 구간 id 다음부터 id 순으로 읽고(Detector가 advisory lock 아래 써서 id 순서 = 커밋 순서), 방어로 최근 60초 안에 열린 구간을 다시 읽되 이미 보낸 id는 SQL에서 뺀다(번호는 앞인데 늦게 보인 행만 새로 나온다. 보낸 id 기억은 겹쳐 읽기 범위 밖을 지워 한정). 구간 읽기는 1초에 한 번(판정 이벤트는 0.25초). 화면은 이 이벤트를 알림 목록을 곧 다시 읽는 신호로만 쓴다(놓친 이벤트는 재연결 뒤 다시 읽기로 메움). `include` 없이 연결한 예전 화면은 받지 않는다
- 화면: 알림 카드 `시계열 이상 · 새 구간` / `대상 <어댑터 유형> · <프로세스>`, 분류 `이상 분석`, 위험도 배지 없음, 바로가기 `/analysis/trends/<구간 id>`(알림 페이지에서 열면 돌아가기 `알림으로`). 상단 메뉴 이상 분석 배지 = decision + incident + trend. 설정 › 알림 대상 `시계열 이상 구간 알림`(모든 사용자, `위험도 미정 포함`이 꺼져 있으면 비활성)

## API(인증 필수, user·admin 모두 자기 계정만, 오류 `{code}`)

| 요청 | 응답·동작 |
|---|---|
| `GET /api/notifications?view=unread\|all&limit=1~50&cursor=` | 기본 `view=unread`·`limit=20`. `{observedAt, latestSeq, latestJobAt, latestTrendAt, readThrough, window:{events,days,fromSeq,truncated,truncatedBy}, settings, unreadCount, total, nextCursor, items[]}`(`settings` = 아래 알림 설정 6값, `latestJobAt` = 작업 알림 절·`latestTrendAt` = 시계열 알림 절, 없거나 꺼졌으면 null). 정렬 = 순번 내림차순 → 알림 시각 `notifiedAt` 내림차순 → 항목 키 내림차순(C 정렬) 키셋(순번이 같은 작업끼리·같은 순번 판정 뒤에 끝난 작업·한 판정의 프로토콜 묶음은 최신 먼저). 커서 = 응답 `nextCursor` 그대로(base64url JSON `[순번, 알림 시각(UTC 마이크로초 6자리), 항목 키]` = 정렬 키, 옛 `[순번, 항목 키]` 커서는 400 `invalid_cursor`) |
| `GET /api/notifications/unread-count` | `{latestSeq, latestJobAt, latestTrendAt, unreadCount, unreadByType:{decision, incident, protocol, job, trend}}`(배지). `unreadByType` = 종류별 미확인 항목 수, 합 = `unreadCount`(같은 조회 범위·설정). 일반 사용자는 `protocol`·`job` 0, 관리자도 `includeJobs=false`면 `job` 0, `includeTrend`·`includeUnrated` 중 하나라도 false면 `trend` 0. 예전 화면(`trend`를 모름)은 합이 맞지 않아 배지를 확인 불가로 보인다 — 화면과 API를 함께 배포한다 |
| `POST /api/notifications/protocol-alerts/keep`(관리자) | 본문 `{interfaceId, pathKey \| null}`. 화면은 확인창 뒤에만 요청. [이상 유지] 기록(protocol-settings-ui.md 5절). 응답 `{key, keptThroughSeq, keptAt, keptBy, alreadyKept, latestSeq, unreadCount, unreadByType}`. 400 `invalid_protocol_keep_request`, 403 `admin_required`, 404 `protocol_alert_not_found` |
| `POST /api/notifications/read` | 본문 `{"through":"<순번>"[, "jobsThrough":"<latestJobAt>"][, "trendThrough":"<latestTrendAt>"]}`(모두 읽음, 두 경계는 UTC 마이크로초 6자리 `YYYY-MM-DDTHH:MM:SS.ffffffZ`만) 또는 `{"items":[{"key","seq"}]}`(1~50개, 키 중복 금지). 모두 읽음 순번은 현재 최대 이벤트 id로, 작업 경계는 지금 가장 늦은 작업 종료 시각으로 줄임. 항목은 요청자 설정 기준 지금 조회 범위에 있는 키만 저장(없는 키는 무시)하고 순번은 그 항목의 현재 알림 순번으로 줄임. 저장값은 되돌리지 않음(GREATEST). 응답 `{readThrough, latestSeq, unreadCount, unreadByType}` |
| `GET /api/me/settings` | `{notifications:{decisionBasis,minRiskLevel,includeUnrated,windowDays,includeJobs,includeTrend,isDefault,updatedAt}, widgetLayout:{layout,updatedAt}}`. 저장값 없으면 기본값 `interim`·`info`·`true`·`7`·`true`·`true`(`isDefault=true`), 배치 `null` |
| `PUT /api/me/settings` | 본문 `notifications`·`widgetLayout` 중 하나 이상(보낸 항목만 바꿈, 마지막 저장이 이김). `notifications` = `{decisionBasis, minRiskLevel, includeUnrated, windowDays?, includeJobs?, includeTrend?}`: `windowDays` 알림 조회 기간(일) 1~30 정수, `includeJobs` 작업 알림 켜기(boolean, 관리자에게만 적용), `includeTrend` 시계열 알림 켜기(boolean, 모든 사용자), 생략하면 저장값 유지(저장값이 없으면 7·true·true — 026·028·035 이전 화면 호환), 그 밖 값은 400 `invalid_notification_settings`. 응답 = GET과 같은 전체 설정 |

- 항목 공통: `{key, type:"decision"|"incident"|"protocol"|"job"|"trend", seq, reason, notifiedAt, unread}`. 순번은 문자열(bigint). 읽음 요청 `items[].key`는 다섯 형식 모두. 종류별 값은 공통 키 옆, `type`과 같은 이름의 객체 안에 있다(예: `{…공통, type:"protocol", protocol:{…}}`) — 아래 목록은 그 객체의 키
- `trend`: `{episodeId(문자열), sourceId, adapterType, processId, openedAt, status:"open"|"closed", anomalousTicks}`. 바로가기 `/analysis/trends/<episodeId>`
- `decision`: `{detailId, decisionId, jobId, stage, completeness, finalSignal:"yes"|"no"|"unknown"|null, grade, riskStatus:"rated"|"unrated", riskLevel, hasUnratedEvidence, processId, transactionId}`. `finalSignal` = 마지막 최종 판정의 이상 신호(analysis-ui, 최종 없으면 null). 바로가기 `/analysis/d/<detailId>`(판정 ID, 최종 전이면 detect 작업 ID)
- `incident`: `{id, openedAt, criteria:{kind,value,longValue}, memberDecisions, riskStatus, riskLevel, hasUnratedEvidence}`. 바로가기 `/analysis/incidents/<id>`(상세가 어느 사건 ID든 흐름으로 풂)
- `protocol`(항목의 `protocol` 객체): `{kind:"path_unmatched"|"interface_unregistered", interfaceId, pathKey|null, channels|null, routesReason, protocolRuleId, decisionId(최근 판정), decisions(판정 수), resolution:"kept"|"added"|null, keptAt, keptBy, processId, transactionId}`. 바로가기 `/analysis/d/<decisionId>`, 명령(관리자, 처리 전) [정상 프로토콜에 추가](프로토콜 상세를 경로를 더한 초안으로)·[이상 유지]
  - v1 항목, 룰 세트 v5(12/14, protocol-settings-ui.md 5절·protocol-rules.md 20절): [정상 프로토콜에 추가]는 그 인터페이스 항목이 이전 형식일 때만 경로를 더한 초안으로 열고, 항목이 새 형식이거나 없으면 경로를 더하지 않고 새 형식 상세만 연다(화면은 새 항목을 새 형식으로만 만든다). `resolution: "added"`는 경로가 있는 항목이면 그 인터페이스 항목이 이전 형식이고 `paths`에 그 경로가 있음 또는 그 인터페이스 항목이 새 형식임, 경로 없는 항목(`pathKey: null`)이면 형식과 무관하게 그 인터페이스 항목이 있음. `kept`는 그대로
  - v2(12/14): 같은 `type: "protocol"` 항목의 **`protocol` 객체 안**에 `reviewVersion: 2`와 `{kind:"stage_changed"|"combination_new"|"interface_new", level:"review"|"info", interfaceId, compositionKey|null, stages, auxiliary, processCount|null, stagesReason|null, protocolRuleId|null, ruleSetRevision, decisionId(최근 판정), decisions(판정 수), resolution:"added"|"confirmed"|null, processId, transactionId}`가 있다(항목 최상위에는 두지 않음 — v1 키와 같은 자리). `stages`·`auxiliary`·`processCount`·`stagesReason`·`ruleSetRevision`은 묶음의 최근 판정 `protocolReview` v2 값 그대로(키 뜻은 protocol-rules.md 17절). v1 전용 키(`pathKey`·`channels`·`routesReason`·`keptAt`·`keptBy`)는 두지 않는다. v1 항목도 `protocol` 객체 안에 `reviewVersion: 1`을 더한다(화면이 두 모양을 `protocol.reviewVersion`으로 가른다, 키가 없는 예전 응답은 1). 명령(관리자, `resolution: null`) [정상 프로토콜에 추가](상세를 알림 구성을 미리 반영한 편집 상태로)·[이상으로 확정](확인창 뒤 저장 — `compositionKey`가 있고 항목이 이전 형식이 아닐 때만). 알림 목록의 v1·v2 판별은 LLM 경로 설명 접수의 v1 판별과 따로 둔다(protocol-settings-ui.md 5.1절)
- `job`: `{id, kind:"train"|"compare", status:"succeeded"|"failed", errorCode, finishedAt, configVersionId(학습 결과 버전, 학습만), failedCount(비교 평가 실패 항목 수, 비교 평가만·없으면 null), replacementRecommended(비교 평가 완료에 저장된 교체 추천 대상 `targetVersionId`가 있음)}`. 바로가기 작업 상세 `/detection/operations/jobs/<id>`
- 위젯 배치 `widgetLayout`: `{version:1~99, items:[{i,x,y,w,h}]}`, 0~32개, `i` 영문 소문자 시작 1~32자(중복 금지), x·y 0~999, w·h 1~99 정수. 위젯 이름·크기 제한은 화면이 읽을 때 다시 적용(`parseStoredLayout`). 운영 현황 개요는 12/01부터 v3(빈칸 없는 격자, v1·v2 읽기 호환 — [operations-ui.md](operations-ui.md) "개요 위젯·배치")
- 400 code: `invalid_view`·`invalid_limit`·`invalid_cursor`·`unknown_notification_filter`(알 수 없는 쿼리)·`invalid_read_request`·`invalid_settings_request`·`invalid_notification_settings`·`invalid_widget_layout`·`invalid_json`. 413 `request_too_large`(본문 16KB). 401 인증(auth.md). 저장소 오류 503 `notification_storage_unavailable`(성공·빈 목록 대체 없음)
- 비용: 요청마다 범위 안 이벤트(최대 5,000행)를 PK 범위로 읽는다. 최종 판정의 이상 여부·이상 신호는 038 부분 색인(이상 신호·미확인 판정)으로 정하고, evidence·payload는 이상인 행(이상 신호 최종 판정·중간 기록)만 한 번 푼다. 프로토콜 항목(관리자)은 038 부분 색인(protocolReview가 객체인 판정)으로 후보를 좁힌 뒤 형식을 본다 — v2는 정상 판정에 붙으므로 "이상인 행만 푼다"에 들지 않고 이 색인으로만 찾는다(12/14). 기간 경계는 개수 범위 안을 PK 역순으로 읽어 정한다(`created_at` 색인 없음, 최대 5,000행). 사건 머리는 범위 안 사건만 재귀로 따라간다. 작업 항목(관리자·includeJobs)은 training 큐 작업을 016 큐 색인으로 읽고, 작업마다 정렬 순번을 PK 역순으로 찾는다 — 범위 첫 이벤트 시각보다 먼저 끝난 작업은 `created_at`으로 미리 걸러 읽지 않고, 그 밖은 종료 시각 뒤 이벤트 수만큼(최대 5,000행) 읽는다. 별도 쓰기 작업자 없음

## 화면

- 배지: 서버 `unreadCount`(99 초과 `99+`), 버튼 이름 `알림 · 읽지 않음 N건`. 조회 실패는 `?` 배지·`알림 · 읽지 않은 수 확인 불가`(0으로 바꾸지 않음). `unreadByType`이 없거나 합이 맞지 않으면 조회 실패와 같다
- 상단 메뉴 배지(와이어프레임 `badgeAnalysis`·`badgeDetect`): 이상 분석 = `unreadByType.decision + incident`(프로토콜 제외, user·admin), 탐지 설정 = `unreadByType.job`(관리자 — 메뉴도 관리자만). 알림 버튼과 같은 조회·같은 다시 조회 흐름(새 연결 없음). 숫자만(99 초과 `99+`), 0·불러오기 전·조회 실패는 숨김(실패 표시는 알림 버튼 `?`). 메뉴 이름 `이상 분석 · 미확인 N건`·`탐지 설정 · 미확인 N건`(와이어프레임). 알림 버튼 합계 = `unreadCount`(작업 포함)
- 배지 다시 조회: 화면 이동(미확인 목록 첫 50개를 한 번 확인해 최신 순번·작업·시계열 경계·미확인 수가 다르거나 마지막 조회가 실패·무효화된 배지·목록만 다시 조회. 네 값이 그대로인 변화 — 사건 묶음으로 판정·사건 수만 바뀜, 다른 관리자의 이상 유지, 룰 세트 변경 — 는 다음 판정 이벤트·복귀·수동 확인 때 반영. 그 확인 조회가 실패하면 배지와 화면에 붙은 목록을 다시 조회), 패널 열기, 읽음 표시 응답(그 전에 시작한 배지 조회는 취소해 읽기 전 값이 덮지 않음), 새 판정 이벤트(SSE `/api/pipeline/events?include=interims`를 `latestSeq` 다음부터, 이벤트가 있으면 10초 묶음으로 조회), 화면이 이미 읽는 작업 조회(작업 목록·작업 상세·학습 진행·비교 평가 목록·상세, 진행 중이면 5초 주기)에서 대기·실행 중이던 작업이 완료·실패로 바뀔 때. 아래 복귀·연결 복구·수동 확인 때도 다시 조회한다. 알림 자체의 주기 조회 없음. 사건 묶음은 이벤트가 없어 다음 판정 이벤트·알림 화면으로 새로 들어가는 이동·패널 열기·복귀·수동 확인 때(알림 화면에 머문 채 하는 이동으로는 반영되지 않을 수 있음), 작업 화면을 보지 않는 동안 끝난 작업도 같은 경로로 반영
- 패널: `읽지 않음`(기본)/`전체` 보기, `모두 읽음`(배지 응답 `latestSeq`까지 + `latestJobAt`이 있으면 `jobsThrough`), 항목 `읽음 처리`·`이동`(이동하면 그 항목 읽음), `더 보기`(커서), 빈 목록 `읽지 않은 알림이 없습니다.`/`알림이 없습니다.`, 조회 실패는 오류 표시. 카드 분류 표시 `이상 분석`(판정·사건)·`프로토콜 설정`·`탐지 설정`(작업, 와이어프레임 tag)
- 작업 항목 문구(와이어프레임 notifyJob, 한 줄·위험도 없음, ID는 작업 상세 제목과 같이 앞 8자리): `학습 <ID> 실패 · <오류 코드>`, `학습 <ID> 완료 · 버전 <ID>`(버전 없으면 `학습 <ID> 완료`), `비교 평가 <ID> 완료[ · 일부 실패][ · 교체 추천 있음]`, `비교 평가 <ID> 실패 · <오류 코드>`. 와이어프레임의 `· 자동 비교 평가 <ID>`·`(자동 · <버전>)`은 자동 비교 평가가 아직 없어(config-comparison-evaluation.md 미구현) 넣지 않는다
- 항목 문구: 판정 `이상|이상 징후 · 중간 판정|근거 추가|최종|이전 시도 대체됨[ · 위험도 상승]`, 철회 `철회 · 판정 실패(최종 없음)`·`철회 · 최종 판정불가|이상 신호 없음|정상 여부 미확인`(이상 분석 결과 문구), 대상 `거래 <ID> · 프로세스 <ID>`. 사건 `사건 · <기준> · 새 사건|판정 추가|위험도 상승`, `묶인 판정 N건`. 위험도 배지 위험/주의/참고/위험도 미정(철회는 생략)
- 설정 › 알림 설정 › 알림 대상: 알릴 판정 기준(중간 판정부터·최종(부분 포함)·최종 완료만), 위험도 하한(위험·주의 이상·참고 이상), 위험도 미정 포함, `작업 알림(학습·비교 평가)`(관리자만. 와이어프레임 문구의 `·모델 교체`는 모델 교체 작업 행이 없어 알림이 생기지 않으므로 뺌, 사용자 11/14). 바꾸면 바로 저장해 목록·배지에 적용(`관리자|일반 사용자 계정 알림 설정 반영 · 알림 목록·배지에 바로 적용`), 저장 중 입력 잠금, 실패하면 저장값 유지·오류 표시
  - `알림 조회 기간` 숫자 입력 1개(단위 `일`, 1~30 정수, 기본 7) + `저장` 버튼. 범위 밖·정수 아님은 입력 `aria-invalid` 표시·저장 버튼 비활성, 저장값과 같으면 비활성. 저장하면 알림 설정 4값을 보내고 목록·배지 다시 조회. 설명 문장 없음
- 알림 페이지(`/notifications`, 휴대폰 첫 화면, 사용자 11/21): 제목 `알림` + 패널과 같은 본문(같은 조회·읽음·모두 읽음·더 보기·[이상 유지], 새 연결 없음). 보기는 주소 `view`(replace), 항목 버튼은 기본 크기, 바로가기는 이 주소를 `state.returnTo`로 넘겨 상세의 돌아가기가 `알림으로`. 네 종류 알림을 모두 보인다(종류 필터 API 없음). 작업·프로토콜 명령의 이동처는 PC 전용 화면 그대로
- 패널 범위 안내(목록 끝, 같은 자리·같은 스타일): `window.truncatedBy=events`이면 `최근 판정 이벤트 N건 안의 알림만 보입니다.`(N=`window.events`), `days`이면 `최근 N일 안의 알림만 보입니다.`(N=`window.days`, 사용자 11/14), `null`이면 표시 없음
- 설정 › 화면/위젯 › 운영 현황 위젯 배치: 저장 여부·위젯 수·저장 시각, 운영 현황에서 편집(링크), 기본 배치로 되돌리기(기본 배치 저장)
- 운영 현황 개요 위젯 배치: 계정별 서버 저장. 불러오기 전 위젯 미표시, 불러오기 실패는 기본 배치 + 안내·편집 막음, 저장 실패는 편집 중 배치 유지·다시 저장
- 옛 브라우저 저장 배치(`esb_operations_widgets_<계정 ID>`, 한 번만 옮김): 서버에 배치가 없고 옛 값이 유효하면 그 배치를 보이고 서버에 저장한 뒤 옛 키를 지움(저장 실패면 남겨 다음에 다시). 서버에 배치가 있으면 옛 키만 지움
- 로그아웃·계정 변경: 계정별 Query 캐시·SSE 정리(AppLayout 계정 키로 다시 마운트)

## 화면 내 새 알림·연결 복구(2026-11-25)

- 적용 범위: 로그인한 웹 화면 안의 배너·연결 상태·복귀 확인. HTTP 환경에서도 동작한다. 브라우저를 닫았을 때의 OS 알림은 이 절이 아니라 웹 푸시([push-alerts.md](push-alerts.md), https 주소에서만)가 맡는다. HTTPS·CA·인증서·VPN·서버 인프라 변경도 없다.
- AppLayout의 `NotificationLiveProvider` 하나가 알림 연결과 기준 경계를 소유한다. 종 버튼·알림 페이지는 같은 상태를 사용하며 기존 판정 SSE 허브를 분석 화면과 공유한다. 탭끼리는 공유하지 않는다. 패널에는 연결 상태·마지막 확인 시각·`새로 확인` 버튼이 있다.
- 최초 배지 조회의 `latestSeq`부터 구독하고 미확인 목록 첫 50개를 별도로 확인한다. 최초 성공 목록은 과거 이력으로 간주해 배너 없이 기준 경계만 저장한다. 최초 성공 이전 도착분도 이 기준에 포함된다. 초기 배지 조회 실패는 안내하고 수동 확인·화면/네트워크 복귀로 다시 시작할 수 있다.
- 이후 조회는 직전 성공 목록 경계와 비교한다. 서버의 권한·설정·기간 필터가 적용된 미확인 항목만 후보이며, 판정/사건 `opened`·`risk_raised`, 미처리 프로토콜, 새 종료 시각의 작업을 알린다. 사건 `grew`·판정 `withdrawn`·읽은 항목·처리 완료 프로토콜은 배너 대상이 아니다. 판정은 `latestSeq`, 작업은 별도 `latestJobAt` 경계로 재연결 재생·중복 조회를 걸러낸다. 서버 필터나 위험도를 클라이언트에서 다시 계산하지 않는다.
- 배너는 `새 알림이 있습니다` 한 개로 합친다(위험도 상승 포함 시 안내 1줄). `알림 보기`는 미확인 페이지로 이동하고 배너를 닫는다. 표시·닫기·배너 링크 자체는 읽음 API를 호출하지 않는다. 기존 항목 읽음·모두 읽음 동작은 별도다. 미확인 목록이 0이면 배너도 사라진다.
- 배너는 첫 50개 미리보기이므로 전체 신규 개수·모든 개별 알림의 배너 전달을 보장하지 않는다. 많은 작업이 한꺼번에 끝나거나 오랜 중단 뒤 복귀한 경우 일부 신규 항목이 첫 쪽 밖에 있을 수 있다. 전체 미확인 수·쪽별 조회는 기존 서버 API가 기준이다. 배너는 새로고침·재로그인 사이 보관하지 않는다. 알림 설정 저장 뒤 첫 성공 목록과 다른 탭 등에서 바뀐 설정을 발견한 목록은 새 기준으로만 저장해 과거 이력이 다시 뜨지 않게 한다.
- 화면 숨김·오프라인: 알림 구독·지연 조회·진행 중 목록 읽기를 취소하고 `화면 복귀 시 알림을 다시 확인합니다`/`네트워크 연결 끊김`으로 표시한다. 분석 등 다른 구독자가 남아 있으면 공유 SSE 자체는 유지될 수 있다. visible·focus·pageshow·online 복귀는 250ms로 묶어 다시 확인하며, 숨김·오프라인 상태면 조회하지 않는다. SSE 재연결 성공도 새 이벤트가 없어도 다시 확인한다(재연결 재시도는 기존 3초).
- 이벤트 후 조회는 10초로 묶고, 복귀·이동·수동 확인 등은 먼저 조회할 수 있다. 한 소유자의 목록 확인은 직렬화하며 요청 중 추가 확인은 한 번으로 합친다. 주기적인 알림 폴링을 추가하지 않는다. 목록 확인 성공 후 새 판정 이벤트·복귀·수동 확인·작업 완료면 기존 목록·배지 Query를 모두 다시 조회하고(서버 조회 추가), 첫 확인·설정 저장 뒤·화면 이동이면 그 목록과 경계·미확인 수가 다르거나 실패·무효화된 Query만 다시 조회한다(확인 중 설정 변경을 발견하면 모두). 별도 알림 변경 스트림·서버 캐시 최적화는 아직 없다.
- 마지막 확인 시각은 목록 GET이 성공해 채택된 클라이언트 시각이다. SSE 연결 성공·미확인 수만으로 갱신하지 않는다. 조회 실패 시 이전 시각을 유지하고 최신 상태가 아닐 수 있다고 안내한다. 연결 상태와 목록 확인 성공은 별개다. 외부 오류 원문·접속 주소는 이 상태 안내에 표시하지 않는다.
- 종료·계정/토큰 변경은 타이머·이벤트 리스너·구독·요청을 정리하며, 취소를 무시한 이전 응답도 채택하지 않는다. 계정이 바뀌는 렌더에서도 이전 배너와 확인 시각을 노출하지 않는다.
- 검증: `server/frontend`에서 `pnpm test`(기존 알림 화면 + `notification-live.mjs` 가짜 시계 경계/수명주기 + `notification-live-ui.mjs` 가짜 HTTP/SSE 컴포넌트 통합)와 `pnpm build`. 가짜 시간·계정·응답을 사용하며 실제 VPN·휴대폰·기업 서버·메일 수신 시험과 구분한다.

## 데이터·상태 책임

- 운영 알림의 옛 데모 이상 SSE(`/api/anomaly/realtime-stream`, RealtimeAnomalyProvider)는 패널에서 쓰지 않는다(앱에 연결하지 않음, 백엔드 경로·훅 파일은 유지)
- TanStack Query 계정별 key(`useAccountQuery`): `notifications-unread`·`notifications-list`·`me-settings`. 작업 종료 반영은 Query 캐시 구독(`jobs`·`job`·`train-job`·`comparisons`·`comparison` 성공 갱신)만 쓴다. 서버 변경은 Mutation, 실패를 성공으로 바꾸지 않음
- 바로가기 상세를 직접 열어도(패널 밖) 알림 읽음은 바뀌지 않는다(이상 분석 목록 미확인 점 `run_decision_reads`와 별개)

## 공통 표현

- 작은 창: 공통 Popover, Escape·바깥 클릭·이동 시 닫힘
- UI 흐름 검증과 실제 학습·평가·운영 판정 연결 완료 구분
