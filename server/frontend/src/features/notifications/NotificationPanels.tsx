import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { IconArrowRight, IconCheck } from "@tabler/icons-react";
import { useAuthSession } from "@/services/auth/AuthSessionProvider";
import { paths } from "@/app/routes";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { riskLevelVariant, stampText } from "@/features/analysis/labels";
import { emptyLabels, notificationRisk, notificationTag, notificationText, protocolResolutionLabels, riskText, showsRisk, viewLabels } from "./notificationLabels";
import { notificationViews, readAllRequest, type NotificationItem, type NotificationView, type ProtocolNotification, type ProtocolStageNotification } from "./notificationsApi";
import { useKeepProtocolAlert, useMarkNotificationsRead, useNotificationPage, useUnreadCount } from "./useNotifications";
import { ConfirmDialog } from "@/features/detection/rules/RuleDialogs";
import { useRuleSet } from "@/features/detection/rules/useRuleSet";
import { ConfirmAnomalyDialog, type ConfirmTarget } from "@/features/detection/rules/protocols/ConfirmAnomalyDialog";
import { KEY_TOO_LONG } from "@/features/detection/rules/protocols/protocolLabels";
import {
  ADD_TO_PROTOCOL, CONFIRM_ANOMALY, canConfirm, keyTooLong, reviewLevelLabels, reviewStatusLabels, rowsMissing, type ProtocolStageAlertState, type ReviewStage,
} from "@/features/detection/rules/protocols/protocolReview";
import { NotificationConnectionStatus } from "./NotificationLiveFeedback";

/** 항목 상세 주소: 판정 → 이상 분석 판정 상세(판정 ID 또는 최종 전 작업 ID), 사건 → 사건 상세(흐름 첫 사건 ID), 프로토콜 → 최근 판정 상세, 작업 → 작업 상세, 시계열 → 구간 상세. */
export const notificationHref = (item: NotificationItem) =>
  item.type === "trend" ? paths.analysisTrend(item.trend.episodeId) :
  item.type === "decision" ? paths.analysisDecision(item.decision.detailId)
    : item.type === "incident" ? paths.analysisIncident(item.incident.id)
      : item.type === "job" ? paths.detectionJob(item.job.id) : paths.analysisDecision(item.protocol.decisionId);
/** 프로토콜 상세로 넘기는 값: 알림의 경로를 허용 경로 초안에 더해 연다(저장은 상세의 확인창 → 룰 세트 새 버전). */
export type ProtocolAlertState = { returnTo?: string; alertPath?: { channels: string[]; decisionId: string } };

/** [이상 유지] 확인 문구(되돌릴 수 없음·모든 관리자에게 적용). */
export const keepConfirmMessage = ({ protocol }: ProtocolNotification) =>
  `${protocol.interfaceId}${protocol.channels ? ` · ${protocol.channels.join(" → ")}` : ""} 알림을 이상으로 유지합니다. 같은 경로는 다시 알리지 않으며 되돌릴 수 없습니다(모든 관리자에게 적용).`;

/** [이상 유지] 확인창(되돌릴 수 없는 전역 기록). 알림 패널(작은 창) 밖에서 열 수 있게 따로 둔다. 실패는 확인창 안에 그대로 보인다. */
export const KeepConfirmDialog = ({ item, onClose }: { item: ProtocolNotification; onClose: () => void }) => {
  const keep = useKeepProtocolAlert();
  return (
    <ConfirmDialog
      title="이상 유지" actionText="이상 유지"
      message={
        <>
          {keepConfirmMessage(item)}
          {keep.isError && <span role="alert" className="mt-2 block text-destructive-text">이상 유지를 저장하지 못했습니다. {errorText(keep.error)}</span>}
        </>
      }
      onCancel={onClose}
      onConfirm={() => { if (!keep.isPending) keep.mutate({ interfaceId: item.protocol.interfaceId, pathKey: item.protocol.pathKey }, { onSuccess: onClose }); }}
    />
  );
};

/**
 * 프로토콜 알림 명령(관리자, 처리 전만): [정상 프로토콜에 추가] = 그 인터페이스 프로토콜 상세를 경로를 더한 초안으로 연다(경로 없는 미등록 알림은 상세만 —
 * protocol-rules.md 5.3 "routes: [] 알림은 상세로 이동"), [이상 유지] = 확인창 뒤 기록만(판정은 이상 그대로, 같은 묶음 다시 알리지 않음).
 */
const ProtocolActions = ({ item, onDone, onKeep, size }: { item: ProtocolNotification; onDone: () => void; onKeep: (item: ProtocolNotification) => void; size: ButtonSize }) => {
  const navigate = useNavigate();
  const { protocol } = item;
  if (protocol.resolution) return <Badge variant="secondary" data-protocol-resolution={protocol.resolution}>{protocolResolutionLabels[protocol.resolution]}</Badge>;
  const add = () => {
    const state: ProtocolAlertState = { returnTo: paths.detectionRuleProtocols,
      ...(protocol.channels ? { alertPath: { channels: protocol.channels, decisionId: protocol.decisionId } } : {}) };
    onDone();
    navigate(paths.detectionRuleProtocol(protocol.interfaceId), { state });
  };
  return (
    <>
      <Button variant="outline" size={size} onClick={add}>정상 프로토콜에 추가</Button>
      <Button variant="outline" size={size} onClick={() => onKeep(item)}>이상 유지</Button>
    </>
  );
};

/** 바뀐 단계 비교 한 줄(4.1절 비교표 열 이름·상태 이름): `<단계> 바뀜 · 어댑터 A → B`, `<단계> 새 단계 · 앞 단계 … · 어댑터 … · 채널 …`. */
const startText = (value: string | null) => value ?? "시작";
export const stageDiffText = (stage: ReviewStage) => {
  if (stage.status === "changed" && stage.registered) {
    const parts = [
      stage.registered.dependsOn !== stage.dependsOn ? `앞 단계 ${startText(stage.registered.dependsOn)} → ${startText(stage.dependsOn)}` : null,
      stage.registered.adapterType !== stage.adapterType ? `어댑터 ${stage.registered.adapterType} → ${stage.adapterType}` : null,
      stage.registered.channelId !== stage.channelId ? `채널 ${stage.registered.channelId} → ${stage.channelId}` : null,
    ].filter(Boolean);
    return `${stage.processId} ${reviewStatusLabels.changed} · ${parts.join(" · ")}`;
  }
  return `${stage.processId} ${reviewStatusLabels.new} · 앞 단계 ${startText(stage.dependsOn)} · 어댑터 ${stage.adapterType} · 채널 ${stage.channelId}`;
};
/** 단계 구성 알림의 바뀐 단계·새 단계(같은 단계는 빼고, 값은 원래 문자열). */
const StageDiffList = ({ item }: { item: ProtocolStageNotification }) => {
  const shown = item.protocol.stages.filter((stage) => stage.status !== "known");
  if (!shown.length) return null;
  return (
    <ul data-protocol-stage-diff="" className="grid gap-0.5 text-xs whitespace-pre-wrap break-all text-muted-foreground">
      {shown.map((stage) => <li key={stage.processId} data-stage-status={stage.status}>{stageDiffText(stage)}</li>)}
    </ul>
  );
};

/**
 * 단계 구성 알림 명령(관리자, 처리 전만 — protocol-settings-ui.md 5.1절): [정상 프로토콜에 추가] = 상세를 알림 구성을 미리 반영한 편집 상태로 연다
 * (`stages: []`면 미리 반영 없이 상세만), [이상으로 확정] = 확인창(작은 창 밖) 뒤 룰 세트 저장. [이상으로 확정]은 구성 키가 있고 지금 항목이 이전 형식이
 * 아닐 때만(현재 룰 세트를 읽어 정함), 키가 너무 길면 버튼 대신 4.1절 문장.
 */
const StageProtocolActions = ({ item, onDone, onConfirm, size }: {
  item: ProtocolStageNotification; onDone: () => void; onConfirm: (target: ConfirmTarget) => void; size: ButtonSize;
}) => {
  if (item.protocol.resolution) return <Badge variant="secondary" data-protocol-resolution={item.protocol.resolution}>{protocolResolutionLabels[item.protocol.resolution]}</Badge>;
  return <StageProtocolCommands item={item} onDone={onDone} onConfirm={onConfirm} size={size} />;
};
/** 처리 전 묶음의 명령. 현재 룰 세트(관리자 조회)로 [이상으로 확정]을 둘지 정한다 — 처리한 묶음은 읽지 않는다. */
const StageProtocolCommands = ({ item, onDone, onConfirm, size }: {
  item: ProtocolStageNotification; onDone: () => void; onConfirm: (target: ConfirmTarget) => void; size: ButtonSize;
}) => {
  const navigate = useNavigate();
  const { protocol } = item;
  const rules = useRuleSet();
  const add = () => {
    const state: ProtocolStageAlertState = { returnTo: paths.detectionRuleProtocols,
      ...(protocol.stages.length ? { alertStages: { decisionId: protocol.decisionId, compositionKey: protocol.compositionKey, stages: protocol.stages, processCount: protocol.processCount } } : {}) };
    onDone();
    navigate(paths.detectionRuleProtocol(protocol.interfaceId), { state });
  };
  const confirmable = canConfirm(rules.data, protocol);
  return (
    <>
      <Button variant="outline" size={size} onClick={add}>{ADD_TO_PROTOCOL}</Button>
      {confirmable && !keyTooLong(protocol.compositionKey) && (
        <Button variant="outline" size={size}
          onClick={() => onConfirm({ interfaceId: protocol.interfaceId, compositionKey: protocol.compositionKey!, decisionId: protocol.decisionId, rowsMissing: rowsMissing(protocol) })}>{CONFIRM_ANOMALY}</Button>
      )}
      {confirmable && keyTooLong(protocol.compositionKey) && <span data-key-too-long="" className="self-center text-xs text-muted-foreground">{KEY_TOO_LONG}</span>}
    </>
  );
};

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

/**
 * 패널(상단 알림 버튼의 작은 창) / 페이지(`/notifications`, 휴대폰 첫 화면). 페이지는 항목 버튼을 기본 크기로 키워 누르기 쉽게 하고,
 * 바로가기에 `state.returnTo`(알림 페이지)를 넘겨 판정·사건 상세의 돌아가기가 `알림으로`가 된다.
 */
export type NotificationPanelsVariant = "panel" | "page";
type ButtonSize = "sm" | "default";
/** 상세로 넘기는 값: 알림 페이지에서 연 상세의 돌아가기 주소(analysis-ui.md·incidents-ui.md 돌아가기). */
export type NotificationReturnState = { returnTo: string };

const NotificationRow = ({ item, onRead, onNavigate, onKeep, onConfirm, busy, size, linkState }: {
  item: NotificationItem; onRead: (item: NotificationItem) => void; onNavigate: (item: NotificationItem) => void; onKeep: (item: ProtocolNotification) => void;
  onConfirm: (target: ConfirmTarget) => void; busy: boolean; size: ButtonSize; linkState?: NotificationReturnState;
}) => {
  const { headline, subject } = notificationText(item);
  const risk = notificationRisk(item);
  const { user } = useAuthSession();
  return (
    <li data-notification={item.key} className="grid gap-1.5 rounded-md border bg-card px-3 py-2 text-sm">
      <span className="font-medium">{headline}</span>
      {subject && <span className="break-all text-muted-foreground">{subject}</span>}
      {item.type === "protocol" && item.reviewVersion === 2 && <StageDiffList item={item} />}
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Badge variant="outline">{notificationTag(item)}</Badge>
        {item.type === "protocol" && item.reviewVersion === 2 && (
          <Badge variant={item.protocol.level === "review" ? "warning" : "secondary"} data-review-level={item.protocol.level}>{reviewLevelLabels[item.protocol.level]}</Badge>
        )}
        {showsRisk(item) && (
          <Badge variant={risk.riskStatus === "rated" && risk.riskLevel ? riskLevelVariant[risk.riskLevel] : "outline"}>{riskText(risk)}</Badge>
        )}
        <span>{stampText(item.notifiedAt)}</span>
        {item.unread && <span className="font-medium text-foreground">읽지 않음</span>}
      </div>
      <div className="flex flex-wrap justify-end gap-2">
        {item.type === "protocol" && user?.userType === "admin" && (item.reviewVersion === 2
          ? <StageProtocolActions item={item} onDone={() => onNavigate(item)} onConfirm={onConfirm} size={size} />
          : <ProtocolActions item={item} onDone={() => onNavigate(item)} onKeep={onKeep} size={size} />)}
        {item.unread && (
          <Button variant="ghost" size={size} disabled={busy} onClick={() => onRead(item)}>
            <IconCheck aria-hidden="true" />
            읽음 처리
          </Button>
        )}
        <Button asChild variant="outline" size={size}>
          <Link to={notificationHref(item)} state={linkState} onClick={() => onNavigate(item)}>
            이동
            <IconArrowRight aria-hidden="true" />
          </Link>
        </Button>
      </div>
    </li>
  );
};

/** 패널 한 쪽. 마지막 쪽이면 더 보기(다음 커서)를 단다. */
const NotificationPage = ({ view, cursor, last, onMore, onRead, onNavigate, onKeep, onConfirm, busy, size, linkState }: {
  view: NotificationView; cursor: string | null; last: boolean; onMore: (cursor: string) => void;
  onRead: (item: NotificationItem) => void; onNavigate: (item: NotificationItem) => void; onKeep: (item: ProtocolNotification) => void;
  onConfirm: (target: ConfirmTarget) => void; busy: boolean; size: ButtonSize; linkState?: NotificationReturnState;
}) => {
  const page = useNotificationPage(view, cursor, true);
  if (page.isPending) return <LoadingState className="py-3">알림을 불러오는 중...</LoadingState>;
  if (page.isError) return <ErrorState title="알림을 불러오지 못했습니다" onRetry={() => void page.refetch()}>{errorText(page.error)}</ErrorState>;
  const data = page.data;
  return (
    <>
      {cursor === null && !data.items.length && <EmptyState className="py-4">{emptyLabels[view]}</EmptyState>}
      {data.items.length > 0 && (
        <ul className="grid gap-1.5">
          {data.items.map((item) => (
            <NotificationRow key={item.key} item={item} onRead={onRead} onNavigate={onNavigate} onKeep={onKeep} onConfirm={onConfirm} busy={busy} size={size} linkState={linkState} />
          ))}
        </ul>
      )}
      {last && data.nextCursor && (
        <Button variant="ghost" size={size} className="justify-self-center" onClick={() => onMore(data.nextCursor!)}>
          더 보기
        </Button>
      )}
      {last && data.window.truncated && data.window.truncatedBy === "events" && (
        <p className="text-xs text-muted-foreground">최근 판정 이벤트 {data.window.events.toLocaleString("ko-KR")}건 안의 알림만 보입니다.</p>
      )}
      {last && data.window.truncated && data.window.truncatedBy === "days" && (
        <p className="text-xs text-muted-foreground">최근 {data.window.days.toLocaleString("ko-KR")}일 안의 알림만 보입니다.</p>
      )}
    </>
  );
};

/**
 * 알림 패널 본문(contracts/notifications.md): 서버가 만든 알림(사건 단위 + 묶이지 않은 판정)을 사용자 알림 설정으로 거른 목록.
 * 읽지 않음/전체 보기, 모두 읽음, 항목 읽음 처리, 이동(이동하면 그 항목 읽음). 미확인 수·읽음 상태는 서버 저장값만 쓴다.
 */
export const NotificationPanels = ({ onNavigate, onKeepRequest, onConfirmRequest, variant = "panel", view: controlledView, onViewChange, linkState }: {
  onNavigate?: () => void;
  /** [이상 유지] 확인창을 패널 밖(알림 버튼)에서 열 때. 없으면 패널이 직접 연다. */
  onKeepRequest?: (item: ProtocolNotification) => void;
  /** [이상으로 확정] 확인창을 패널 밖(알림 버튼)에서 열 때. 없으면 패널이 직접 연다. */
  onConfirmRequest?: (target: ConfirmTarget) => void;
  variant?: NotificationPanelsVariant;
  /** 보기를 바깥(알림 페이지 주소 `view`)에서 정할 때. 없으면 패널 안 상태(기본 읽지 않음). */
  view?: NotificationView;
  onViewChange?: (view: NotificationView) => void;
  /** 바로가기 Link에 넘기는 state(알림 페이지 = 돌아가기 주소). */
  linkState?: NotificationReturnState;
}) => {
  const [localView, setLocalView] = useState<NotificationView>("unread");
  const view = controlledView ?? localView;
  const size: ButtonSize = variant === "page" ? "default" : "sm";
  const [keeping, setKeeping] = useState<ProtocolNotification | null>(null);
  const keep = onKeepRequest ?? setKeeping;
  const [confirming, setConfirming] = useState<ConfirmTarget | null>(null);
  const confirmAnomaly = onConfirmRequest ?? setConfirming;
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  // 보기가 바뀌면(버튼·주소 뒤로 가기) 첫 쪽부터. 렌더 중 이전 값 비교로 초기화.
  const [cursorsFor, setCursorsFor] = useState(view);
  if (cursorsFor !== view) {
    setCursorsFor(view);
    setCursors([null]);
  }
  const unread = useUnreadCount();
  const mark = useMarkNotificationsRead();
  const reset = () => setCursors([null]);
  const readOne = (item: NotificationItem) => mark.mutate({ items: [{ key: item.key, seq: item.seq }] }, { onSuccess: reset });
  const go = (item: NotificationItem) => {
    if (item.unread) mark.mutate({ items: [{ key: item.key, seq: item.seq }] });
    onNavigate?.();
  };
  const readAll = () => unread.data && mark.mutate(readAllRequest(unread.data), { onSuccess: reset });
  return (
    <section className="grid gap-3" aria-label="알림 목록">
      <NotificationConnectionStatus />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="group" aria-label="알림 보기" className="inline-flex rounded-md border p-0.5">
          {notificationViews.map((value) => (
            <Button
              key={value}
              variant={view === value ? "secondary" : "ghost"}
              size="sm"
              aria-pressed={view === value}
              className={variant === "page" ? undefined : "h-7"}
              onClick={() => {
                (onViewChange ?? setLocalView)(value);
                reset();
              }}
            >
              {viewLabels[value]}
            </Button>
          ))}
        </div>
        <Button variant="outline" size={size} onClick={readAll} disabled={!unread.data?.unreadCount || mark.isPending}>
          모두 읽음
        </Button>
      </div>
      {mark.isError && <p className="text-xs text-destructive-text" role="alert">읽음 상태를 저장하지 못했습니다. {errorText(mark.error)}</p>}
      <div className="grid gap-2">
        {cursors.map((cursor, index) => (
          <NotificationPage
            key={`${view}:${cursor ?? "first"}`}
            view={view}
            cursor={cursor}
            last={index === cursors.length - 1}
            onMore={(next) => setCursors((list) => [...list, next])}
            onRead={readOne}
            onNavigate={go}
            onKeep={keep}
            onConfirm={confirmAnomaly}
            busy={mark.isPending}
            size={size}
            linkState={linkState}
          />
        ))}
      </div>
      {keeping && <KeepConfirmDialog item={keeping} onClose={() => setKeeping(null)} />}
      {confirming && <ConfirmAnomalyDialog target={confirming} onClose={() => setConfirming(null)} />}
    </section>
  );
};
