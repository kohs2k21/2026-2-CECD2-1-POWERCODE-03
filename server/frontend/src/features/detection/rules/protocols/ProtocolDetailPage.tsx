import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { IconPlus } from "@tabler/icons-react";
import { DescriptionList } from "@/components/layout/DescriptionList";
import { ScreenTitle } from "@/components/layout/PageHeader";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { DialogFooter } from "@/components/ui/dialog";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Modal } from "@/components/ui/Modal";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { paths } from "@/app/routes";
import { stampText } from "@/features/operations/format";
import { cn } from "@/lib/utils";
import { DelayedLoadingState } from "@/components/ui/pending";
import { FlowViewBox } from "@/features/analysis/components/ProcessFlowCard";
import { ConfirmDialog } from "../RuleDialogs";
import { PROTOCOL_ITEM_TERM, PROTOCOL_TERM, errorCode, requestFromState, severities, severityLabels } from "../ruleDraft";
import {
  isStageRule, type DraftInterface, type ProtocolDrafts, type ProtocolPath, type ProtocolRuleRequest, type ProtocolStage, type RuleSetRequest, type RuleSetState, type Severity,
} from "../ruleSetApi";
import { useRuleSet } from "../useRuleSet";
import { useRuleSetSave } from "../useRuleSetSave";
import { ChannelChain } from "./ChannelChain";
import {
  ALERT_APPLIED, APPLIES_FROM, CHANNEL_INPUT_HELP, COMPOSITIONS_EMPTY_ISSUE, COMPOSITIONS_LIMIT, COMPOSITIONS_MAX, CONFIRMED_LIMIT, CONFIRMED_MAX, CONFIRM_ONLY,
  CONVERT_BUTTON, CONVERT_HELP, CONVERT_INSUFFICIENT, CONVERT_NO_DRAFT, FIRST_ENTRY_UNREGISTERED, FIRST_ENTRY_UNREGISTERED_V5, FROM_ALERT, NEW_FORMAT, OLD_FORMAT,
  PATHS_EMPTY_ISSUE, PATHS_MAX, STAGES_EMPTY_ISSUE, STAGES_LIMIT, STAGES_MAX, STAGE_APPLIES_FROM, STAGE_DRAFT_BUTTON, STAGE_DRAFT_LEAD, STEPS_MAX,
  UNREGISTERED_RULE_ID, VARIANTS_HELP, codePointLength, compareCodePoints, compositionSortKey, count, draftUnavailableText, parseChannelLines,
  parseCompositionKey, pathIndex, pathReasonText, protocolEntry, ratioText, ruleSetV5, sameDefinition, sortedIds, unregisteredRule,
} from "./protocolLabels";
import { COMPOSITIONS_NEEDED, ROWS_MISSING_APPLIED, rowsMissing, type AlertStages } from "./protocolReview";
import { useProtocolDrafts } from "./useProtocolDrafts";

/** 단계 칸 표시: 시작 단계(앞 단계 없음). */
const START = "시작";
/** 값 칸: 원래 문자열 그대로, 공백이 보이게(protocol-settings-ui.md 3.1절 "공백이 보이게 표시"). */
const Raw = ({ value, className }: { value: string; className?: string }) => <span className={cn("font-mono whitespace-pre", className)}>{value}</span>;
const copyStage = ({ processId, dependsOn, adapterType, channelId }: ProtocolStage): ProtocolStage => ({ processId, dependsOn, adapterType, channelId });
/** 빈 값·`\N`(앞뒤 공백 포함)은 없음 값(rule-set.md v3.6 문자열 공통 규칙). */
const absent = (value: string) => /^[ \t\r\n]*(\\N)?[ \t\r\n]*$/.test(value);
const VALUE_MAX = 512;

/**
 * 편집 초안. format = 저장할 형식(이전 형식 항목을 [관측 구성으로 바꾸기]·알림 미리 반영으로 바꾸면 "stages").
 * 경로 source는 새로 더한 경로에만(기존 경로는 서버가 저장값 유지). 새 항목 source는 알림({kind: "alert"}) 또는 관측 초안 작업.
 */
type Edit = {
  revision: number;
  format: "paths" | "stages";
  paths: ProtocolPath[];
  stages: ProtocolStage[];
  compositions: string[][];
  confirmed: string[];
  enabled: boolean;
  severity: Severity;
  turnOnUnregistered: boolean;
  /** 알림 미리 반영으로 더하거나 정의를 바꾼 단계. */
  fromAlert: string[];
  /** 알림 미리 반영으로 더한 조합(조합 정렬 키). */
  alertComposition: string | null;
  source: unknown;
};
const editOf = (state: RuleSetState, interfaceId: string): Edit => {
  const entry = protocolEntry(state, interfaceId);
  const first = !(state.protocolRules ?? []).length;
  const stageRule = entry && isStageRule(entry) ? entry : null;
  return {
    revision: state.revision,
    // 새 항목은 새 형식으로만 만든다(protocol-settings-ui.md 3.1절, rule-set.md v5.2).
    format: entry && !isStageRule(entry) ? "paths" : "stages",
    paths: entry && !isStageRule(entry) ? entry.paths.map(({ channels }) => ({ channels: [...channels] })) : [],
    stages: stageRule ? stageRule.stages.map(copyStage) : [],
    compositions: stageRule ? stageRule.compositions.map((composition) => [...composition]) : [],
    confirmed: stageRule ? [...stageRule.confirmedAnomalies] : [],
    enabled: entry?.enabled ?? true,
    // 항목 기본 위험도 = 위험(protocol-rules.md 4절 severity 기본 critical).
    severity: entry?.severity ?? "critical",
    // 첫 프로토콜 항목 저장 때 미등록 인터페이스 규칙을 켬으로 미리 선택(rule-set.md v3.5, 사용자가 끌 수 있음).
    turnOnUnregistered: first && !unregisteredRule(state)?.enabled,
    fromAlert: [],
    alertComposition: null,
    source: undefined,
  };
};
/** 비교용 내용(순서 무관 — 서버가 저장 때 정렬한다). */
const contentOf = (edit: Edit) => JSON.stringify(edit.format === "paths"
  ? { format: edit.format, paths: edit.paths.map((path) => JSON.stringify(path.channels)).sort(), enabled: edit.enabled, severity: edit.severity }
  : {
    format: edit.format,
    stages: [...edit.stages].sort((a, b) => compareCodePoints(a.processId, b.processId)).map((stage) => [stage.processId, stage.dependsOn, stage.adapterType, stage.channelId]),
    compositions: edit.compositions.map(compositionSortKey).sort(compareCodePoints),
    confirmed: [...edit.confirmed].sort(compareCodePoints),
    enabled: edit.enabled, severity: edit.severity,
  });
/** 형식 바꾸기(이전 형식 → 새 형식). 단계·조합은 비우고 호출한 쪽이 채운다. 경로는 저장하면 없어진다. */
const toStageFormat = (edit: Edit): Edit => (edit.format === "stages" ? edit : { ...edit, format: "stages", stages: [], compositions: [], confirmed: [] });
const definitionOf = (stage: Pick<ProtocolStage, "dependsOn" | "adapterType" | "channelId">) =>
  ({ dependsOn: stage.dependsOn, adapterType: stage.adapterType, channelId: stage.channelId });

/** 고른 단계 정의를 넣거나 바꾼다(같은 processId는 하나). */
const putStages = (stages: readonly ProtocolStage[], picked: readonly ProtocolStage[]) => {
  const next = stages.map(copyStage);
  for (const stage of picked) {
    const index = next.findIndex((item) => item.processId === stage.processId);
    if (index < 0) next.push(copyStage(stage));
    else next[index] = copyStage(stage);
  }
  return next;
};
const addCompositions = (compositions: readonly string[][], picked: readonly string[][]) => {
  const keys = new Set(compositions.map(compositionSortKey));
  const next = compositions.map((composition) => [...composition]);
  for (const composition of picked) {
    const key = compositionSortKey(composition);
    if (keys.has(key)) continue;
    keys.add(key);
    next.push([...composition]);
  }
  return next;
};
/**
 * 알림 [정상 프로토콜에 추가] 미리 반영(protocol-settings-ui.md 5.1절): `changed` 단계는 관측 정의로 교체, `new` 단계 추가, 알림 단계의 processId 집합을 조합에 추가
 * (이미 있으면 그대로). 이전 형식 항목이면 형식 변경 편집 상태. 행이 빠진 거래에서 나온 알림(단계 수 < PROCESS_COUNT)은 조합을 더하지 않는다
 * (5.1절 — 완결 거래 구성이 아님). `stages: []` 알림은 미리 반영하지 않는다.
 */
const withAlertStages = (edit: Edit, alert: AlertStages | undefined): Edit => {
  if (!alert || !Array.isArray(alert.stages) || !alert.stages.length) return edit;
  const base = toStageFormat(edit);
  const changed = alert.stages.filter((stage) => !base.stages.some((item) => item.processId === stage.processId && sameDefinition(item, stage)));
  const ids = alert.stages.map((stage) => stage.processId);
  const key = compositionSortKey(ids);
  const addComposition = !rowsMissing(alert) && !base.compositions.some((composition) => compositionSortKey(composition) === key);
  return {
    ...base,
    stages: putStages(base.stages, changed),
    compositions: addComposition ? [...base.compositions, [...ids]] : base.compositions,
    fromAlert: changed.map((stage) => stage.processId),
    alertComposition: addComposition ? key : null,
    source: { kind: "alert", decisionId: alert.decisionId },
  };
};
/** 이전 형식(v1) 알림이 넘긴 경로(protocol-settings-ui.md 5절). 이전 형식 항목에만 더한다 — 새 형식 항목·새 항목이면 미리 반영 없이 연다. */
type AlertPath = { channels: string[]; decisionId: string };
const withAlertPath = (edit: Edit, alertPath: AlertPath | undefined): Edit => {
  if (edit.format !== "paths" || !alertPath || !Array.isArray(alertPath.channels) || !alertPath.channels.length) return edit;
  if (pathIndex(edit.paths.map((path) => path.channels), alertPath.channels) >= 0) return edit;
  return { ...edit, paths: [...edit.paths, { channels: [...alertPath.channels], source: { kind: "alert", decisionId: alertPath.decisionId } }] };
};
/** [관측 구성으로 바꾸기] 기본 선택(3.1절): 드묾이 아닌 조합 전부와 그 조합 단계의 가장 흔한 정의. 단계가 초안에 없는 조합(표시 상한 밖)은 고르지 않는다. */
const convertFromDraft = (edit: Edit, item: DraftInterface): Edit => {
  const known = new Map(item.stages.map((stage) => [stage.processId, stage]));
  const compositions = item.compositions.filter((composition) => !composition.rare && composition.processIds.every((id) => known.has(id))).map((composition) => [...composition.processIds]);
  const ids = new Set(compositions.flat());
  const stages = item.stages.filter((stage) => ids.has(stage.processId)).map((stage) => ({ processId: stage.processId, ...definitionOf(stage) }));
  return { ...toStageFormat(edit), stages, compositions, confirmed: [] };
};

/** 경로 추가: 채널 한 줄에 하나(값 그대로). 없음 값 채널·중복 경로·상한은 여기서 먼저 막고, 그 밖은 서버 검증(422)이 정한다. */
export const AddPathBody = ({ existing, onAdd, onCancel }: { existing: string[][]; onAdd: (channels: string[]) => void; onCancel: () => void }) => {
  const [text, setText] = useState("");
  const channels = parseChannelLines(text);
  const hasAbsent = channels.some(absent);
  const duplicate = channels.length > 0 && pathIndex(existing, channels) >= 0;
  const tooLong = channels.length > STEPS_MAX;
  const problem = hasAbsent ? "빈 값·\\N인 채널은 저장할 수 없습니다." : duplicate ? "이미 있는 허용 경로입니다." : tooLong ? `경로 하나는 ${STEPS_MAX}단계까지입니다.` : null;
  return (
    <>
      <div className="grid gap-2">
        <Label htmlFor="protocol-path-channels">채널 ID(한 줄에 하나)</Label>
        <Textarea id="protocol-path-channels" rows={6} className="font-mono" value={text} onChange={(event) => setText(event.target.value)} />
        <p className="text-sm text-muted-foreground">{CHANNEL_INPUT_HELP}</p>
        {channels.length > 0 && <ChannelChain channels={channels} />}
        {problem && <p role="alert" className="text-sm text-destructive-text">{problem}</p>}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button disabled={!channels.length || problem !== null} onClick={() => onAdd(channels)}>추가</Button>
      </DialogFooter>
    </>
  );
};
const AddPathDialog = (props: Parameters<typeof AddPathBody>[0]) => (
  <Modal isOpen onOpenChange={(open) => { if (!open) props.onCancel(); }} title="허용 경로 추가">
    <AddPathBody {...props} />
  </Modal>
);

/** [4.1절 밖] 단계 입력 확인 문장. */
export const STAGE_VALUE_ABSENT = "빈 값·\\N은 저장할 수 없습니다.";
export const STAGE_START_HINT = "앞 단계가 없으면 \"시작 단계\"를 고르세요.";
export const STAGE_DUPLICATE = "이미 있는 단계입니다.";
export const STAGE_VALUE_TOO_LONG = `값은 ${VALUE_MAX}자까지입니다.`;
/**
 * 단계 추가: 네 값(단계·앞 단계·어댑터·채널)을 그대로 저장(줄 끝 CR만 뗌). 앞 단계는 "시작 단계" 선택 또는 값 — 시작 단계를 "NONE" 같은 글자로 넣지 않는다
 * (앞뒤 공백을 뺀 값이 정확히 `NONE`이면 저장 거절 `protocol_stage_invalid`, rule-set.md v5.2). 빈 값·`\N`·같은 processId·길이는 여기서 먼저 막고, 그 밖은 서버 검증(422)이 정한다.
 */
export const AddStageBody = ({ existing, onAdd, onCancel }: { existing: readonly ProtocolStage[]; onAdd: (stage: ProtocolStage) => void; onCancel: () => void }) => {
  const [values, setValues] = useState({ processId: "", dependsOn: "", adapterType: "", channelId: "" });
  const [start, setStart] = useState(existing.length === 0);
  const set = (key: keyof typeof values) => (event: { target: { value: string } }) => setValues((current) => ({ ...current, [key]: event.target.value.replace(/\r/g, "") }));
  const filled = [values.processId, values.adapterType, values.channelId, ...(start ? [] : [values.dependsOn])];
  const typed = filled.every((value) => value !== "");
  const problem = !typed ? null
    : filled.some(absent) ? STAGE_VALUE_ABSENT
      : !start && /^[ \t\r\n]*NONE[ \t\r\n]*$/.test(values.dependsOn) ? STAGE_START_HINT
        : existing.some((stage) => stage.processId === values.processId) ? STAGE_DUPLICATE
          : filled.some((value) => codePointLength(value) > VALUE_MAX) ? STAGE_VALUE_TOO_LONG : null;
  const field = (key: keyof typeof values, label: string, extra?: { disabled?: boolean; list?: string }) => (
    <div className="grid gap-1">
      <Label htmlFor={`protocol-stage-${key}`}>{label}</Label>
      <Input id={`protocol-stage-${key}`} className="font-mono" maxLength={VALUE_MAX * 2} value={values[key]} onChange={set(key)} {...extra} />
    </div>
  );
  return (
    <>
      <div className="grid gap-3" data-add-stage>
        {field("processId", "단계(PROCESS_ID)")}
        <div className="grid gap-1">
          <span className="flex items-center gap-2 text-sm">
            <Checkbox id="protocol-stage-start" checked={start} onCheckedChange={(value) => setStart(value === true)} />
            <Label htmlFor="protocol-stage-start">시작 단계(앞 단계 없음)</Label>
          </span>
          {!start && field("dependsOn", "앞 단계(DEPEND_PROCESS_ID)", { list: "protocol-stage-ids" })}
          <datalist id="protocol-stage-ids">{existing.map((stage) => <option key={stage.processId} value={stage.processId} />)}</datalist>
        </div>
        {field("adapterType", "어댑터(ADAPTER_TYPE)")}
        {field("channelId", "채널(CHANNEL_ID)")}
        {problem && <p role="alert" className="text-sm text-destructive-text">{problem}</p>}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button disabled={!typed || problem !== null}
          onClick={() => onAdd({ processId: values.processId, dependsOn: start ? null : values.dependsOn, adapterType: values.adapterType, channelId: values.channelId })}>추가</Button>
      </DialogFooter>
    </>
  );
};

/** [4.1절 밖] 조합 입력 확인 문장. */
export const COMPOSITION_DUPLICATE = "이미 있는 조합입니다.";
/** 조합 추가: 등록된 단계에서 1~64개를 고른다(3.1절). 같은 집합 조합은 먼저 막는다. */
export const AddCompositionBody = ({ stages, existing, onAdd, onCancel }: {
  stages: readonly ProtocolStage[]; existing: readonly string[][]; onAdd: (processIds: string[]) => void; onCancel: () => void;
}) => {
  const [picked, setPicked] = useState<string[]>([]);
  const duplicate = picked.length > 0 && existing.some((composition) => compositionSortKey(composition) === compositionSortKey(picked));
  const tooMany = picked.length > STAGES_MAX;
  return (
    <>
      <div className="grid gap-2" data-add-composition>
        <p className="text-sm text-muted-foreground">이 조합에 드는 단계를 고르세요.</p>
        <ul className="grid gap-1">
          {[...stages].sort((a, b) => compareCodePoints(a.processId, b.processId)).map((stage) => (
            <li key={stage.processId} className="flex items-center gap-2 text-sm">
              <Checkbox id={`protocol-composition-${stage.processId}`} aria-label={`${stage.processId} 선택`} checked={picked.includes(stage.processId)}
                onCheckedChange={(value) => setPicked((current) => (value === true ? [...current.filter((id) => id !== stage.processId), stage.processId] : current.filter((id) => id !== stage.processId)))} />
              <Label htmlFor={`protocol-composition-${stage.processId}`}><Raw value={stage.processId} /></Label>
            </li>
          ))}
        </ul>
        {duplicate && <p role="alert" className="text-sm text-destructive-text">{COMPOSITION_DUPLICATE}</p>}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button disabled={!picked.length || duplicate || tooMany} onClick={() => onAdd(picked)}>추가</Button>
      </DialogFooter>
    </>
  );
};

/** 조합 칩(processId 코드 포인트 순, 값 그대로). */
const CompositionChips = ({ processIds }: { processIds: readonly string[] }) => (
  <span className="flex flex-wrap gap-1">
    {sortedIds(processIds).map((id) => <Badge key={id} variant="outline" data-composition-stage={id} className="font-mono"><span className="whitespace-pre">{id}</span></Badge>)}
  </span>
);

/** 단계 그래프(3.1절) — React Flow 묶음은 단계가 있을 때만 읽는다(규칙 추천 패턴 그래프와 같은 방식). */
const ProtocolStageGraph = lazy(() => import("./ProtocolStageGraph"));
const StageGraph = ({ stages }: { stages: readonly ProtocolStage[] }) => (
  <Suspense fallback={<FlowViewBox><DelayedLoadingState /></FlowViewBox>}>
    <ProtocolStageGraph stages={stages} />
  </Suspense>
);

/** 확정 이상 구성 하나: 구성 키를 표시할 때만 풀어 단계 표로(protocol-rules.md 13절). 문법이 맞지 않으면 키 원문. */
const ConfirmedKey = ({ value }: { value: string }) => {
  const stages = parseCompositionKey(value);
  if (!stages) return <Raw value={value} className="break-all whitespace-pre-wrap" />;
  return (
    <Table aria-label="이상으로 확정한 구성">
      <TableHeader>
        <TableRow>{["단계", "앞 단계", "어댑터", "채널"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
      </TableHeader>
      <TableBody>
        {stages.map((stage) => (
          <TableRow key={stage.processId}>
            <TableCell><Raw value={stage.processId} /></TableCell>
            <TableCell>{stage.dependsOn === null ? START : <Raw value={stage.dependsOn} />}</TableCell>
            <TableCell><Raw value={stage.adapterType} /></TableCell>
            <TableCell><Raw value={stage.channelId} /></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
};

const definitionText = (definition: { dependsOn: string | null; adapterType: string; channelId: string }) =>
  `앞 단계 ${definition.dependsOn ?? START} · 어댑터 ${definition.adapterType} · 채널 ${definition.channelId}`;

/**
 * 관측 구성 초안 패널(3.1절): 기준 기간·완결 거래·근거 부족·제외 사유·보조 단계·단계 표(정의가 둘 이상이면 `variants`에서 고름)·조합 표(선택 · 거래 · 비율 · 드묾,
 * 이미 등록된 조합은 "등록됨"). [선택한 구성 추가] = 고른 조합과 그 조합의 단계(고른 정의)를 편집 상태에 더한다(자동 채택 없음).
 */
const StageDraftPanel = ({ drafts, item, edit, onAdd }: {
  drafts: Extract<ProtocolDrafts, { state: "available" }>; item: DraftInterface; edit: Edit; onAdd: (stages: ProtocolStage[], compositions: string[][]) => void;
}) => {
  const [choice, setChoice] = useState<Record<string, number>>({});
  const [picked, setPicked] = useState<string[]>([]);
  const registered = new Set(edit.compositions.map(compositionSortKey));
  const known = new Map(item.stages.map((stage) => [stage.processId, stage]));
  const usable = item.compositions.filter((composition) => composition.processIds.every((id) => known.has(id)));
  const fresh = usable.filter((composition) => !registered.has(compositionSortKey(composition.processIds)));
  const chosen = fresh.filter((composition) => picked.includes(compositionSortKey(composition.processIds)));
  const definitionFor = (processId: string): ProtocolStage => {
    const stage = known.get(processId)!;
    const variant = stage.variants?.[choice[processId] ?? 0];
    return { processId, ...definitionOf(variant ?? stage) };
  };
  const pickedStages = [...new Set(chosen.flatMap((composition) => composition.processIds))].map(definitionFor);
  const nextStages = putStages(edit.stages, pickedStages).length;
  const nextCompositions = edit.compositions.length + chosen.length;
  const over = nextStages > STAGES_MAX ? STAGES_LIMIT : nextCompositions > COMPOSITIONS_MAX ? COMPOSITIONS_LIMIT : null;
  const reasons = Object.entries(item.excludedReasons);
  const hasVariants = item.stages.some((stage) => (stage.variants?.length ?? 0) > 1);
  const toggle = (key: string, on: boolean) => setPicked((keys) => (on ? [...keys.filter((value) => value !== key), key] : keys.filter((value) => value !== key)));
  return (
    <div className="grid gap-3" data-stage-draft-panel>
      <p className="text-sm text-muted-foreground">{STAGE_DRAFT_LEAD}</p>
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <span>후보 작업 완료 {stampText(drafts.job.finishedAt)}</span>
        <span>기준 기간 {stampText(drafts.period.from)} ~ {stampText(drafts.period.until)}</span>
        <span data-draft-complete>완결 거래 {count(item.completeTransactions)}건 / 이 인터페이스 거래 {count(item.transactions)}건</span>
        {item.status === "insufficient_evidence" && (
          <Badge variant="warning" data-draft-insufficient>근거 부족 · 완결 거래 {drafts.parameters.minTransactions}건 미만</Badge>
        )}
      </div>
      {reasons.length > 0 && (
        <p className="text-sm text-muted-foreground" data-draft-excluded>
          완결 거래가 아닌 거래 · {reasons.map(([code, value]) => `${pathReasonText(code)} ${count(value)}건`).join(" · ")}
        </p>
      )}
      {item.auxiliary.processIds.length > 0 && (
        <p className="text-sm text-muted-foreground" data-draft-auxiliary>
          보조 단계를 비교에서 뺀 거래 {count(item.auxiliary.transactions)}건 · <span className="font-mono whitespace-pre">{item.auxiliary.processIds.join(", ")}</span>
          {item.auxiliary.omittedProcessIds > 0 && ` 외 ${count(item.auxiliary.omittedProcessIds)}개`}
        </p>
      )}
      {hasVariants && <p className="text-sm" data-variants-help>{VARIANTS_HELP}</p>}
      <Table aria-label="관측 단계 정의 표">
        <TableHeader>
          <TableRow>{["단계", "정의", "거래", "등록된 정의"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
        </TableHeader>
        <TableBody>
          {item.stages.map((stage) => {
            const current = edit.stages.find((value) => value.processId === stage.processId);
            const selected = definitionFor(stage.processId);
            const variants = stage.variants ?? [];
            return (
              <TableRow key={stage.processId} data-draft-stage={stage.processId}>
                <TableCell><Raw value={stage.processId} /></TableCell>
                <TableCell className="whitespace-normal">
                  {variants.length > 1 ? (
                    <span className="grid gap-1">
                      <NativeSelect size="sm" aria-label={`${stage.processId} 정의 고르기`} value={String(choice[stage.processId] ?? 0)}
                        onChange={(event) => setChoice((values) => ({ ...values, [stage.processId]: Number(event.target.value) }))}>
                        {variants.map((variant, index) => (
                          <NativeSelectOption key={index} value={String(index)}>{definitionText(variant)} · 거래 {count(variant.transactions)}건</NativeSelectOption>
                        ))}
                      </NativeSelect>
                      <Badge variant="warning" data-stage-variants="">정의 {variants.length + (stage.omittedVariants ?? 0)}개</Badge>
                    </span>
                  ) : <span className="font-mono text-xs whitespace-pre-wrap">{definitionText(stage)}</span>}
                </TableCell>
                <TableCell>{count(stage.transactions)}건</TableCell>
                <TableCell>
                  {!current ? "—" : sameDefinition(current, selected) ? <Badge variant="secondary">같음</Badge> : <Badge variant="warning" data-draft-differs="">다름</Badge>}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {item.omittedStages > 0 && <p className="text-sm text-muted-foreground">표시하지 않은 단계 {count(item.omittedStages)}개</p>}
      <Table aria-label="관측 조합 표">
        <TableHeader>
          <TableRow>{["선택", "조합", "거래", "비율", "표시"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
        </TableHeader>
        <TableBody>
          {item.compositions.map((composition) => {
            const key = compositionSortKey(composition.processIds);
            const done = registered.has(key);
            const blocked = !composition.processIds.every((id) => known.has(id));
            return (
              <TableRow key={key} data-draft-composition={key} className={cn(done && "text-muted-foreground")}>
                <TableCell>
                  {done ? <Badge variant="secondary">등록됨</Badge>
                    : <Checkbox aria-label={`${sortedIds(composition.processIds).join(" + ")} 선택`} disabled={blocked} checked={picked.includes(key)} onCheckedChange={(value) => toggle(key, value === true)} />}
                </TableCell>
                <TableCell className="whitespace-normal"><CompositionChips processIds={composition.processIds} /></TableCell>
                <TableCell>{count(composition.transactions)}건</TableCell>
                <TableCell>{ratioText(composition.ratio)}</TableCell>
                <TableCell>{composition.rare && <Badge variant="warning" data-rare>드묾 · {drafts.parameters.rarePercent}% 미만</Badge>}</TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {item.omittedCompositions.compositions > 0 && (
        <p className="text-sm text-muted-foreground" data-draft-omitted>
          표시하지 않은 조합 {count(item.omittedCompositions.compositions)}개 · 거래 {count(item.omittedCompositions.transactions)}건(거래 수가 적은 조합부터 {drafts.parameters.maxOutputCompositions}개 밖)
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Button size="sm" variant="outline" disabled={!fresh.length} onClick={() => setPicked(fresh.map((composition) => compositionSortKey(composition.processIds)))}>모두 선택</Button>
        <Button size="sm" disabled={!chosen.length || over !== null} onClick={() => { onAdd(pickedStages, chosen.map((composition) => composition.processIds)); setPicked([]); }}>선택한 구성 추가</Button>
        {chosen.length > 0 && <span>고른 조합 {chosen.length}개</span>}
        {over && <span className="text-warning-text">{over}</span>}
      </div>
    </div>
  );
};

const ProtocolEditor = ({ state, interfaceId, reload }: { state: RuleSetState; interfaceId: string; reload: () => Promise<RuleSetState | undefined> }) => {
  const navigate = useNavigate();
  const location = useLocation();
  const navState = location.state as { alertPath?: AlertPath; alertStages?: AlertStages } | null;
  const alertStages = navState?.alertStages;
  const entry = protocolEntry(state, interfaceId);
  const pathEntry = entry && !isStageRule(entry) ? entry : null;
  const stageRule = entry && isStageRule(entry) ? entry : null;
  const unregistered = unregisteredRule(state);
  const first = !(state.protocolRules ?? []).length;
  const v5 = ruleSetV5(state);
  const [edit, setEdit] = useState<Edit>(() => withAlertStages(withAlertPath(editOf(state, interfaceId), navState?.alertPath), alertStages));
  const [dialog, setDialog] = useState<"path" | "stage" | "composition" | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removingStage, setRemovingStage] = useState<{ processId: string; used: number } | null>(null);
  const [draftsRequested, setDraftsRequested] = useState(false);
  const [converting, setConverting] = useState(false);
  const drafts = useProtocolDrafts(interfaceId, draftsRequested);
  // 이전 형식 항목: [관측 구성으로 바꾸기]를 켤지 정하려고 인터페이스 요약을 읽는다(그 인터페이스 초안이 없거나 근거 부족이면 끔).
  const summary = useProtocolDrafts(null, pathEntry !== null);
  const available = drafts.data?.state === "available" ? drafts.data : null;
  const draftItem = available?.interface ?? null;
  // 항목 삭제 저장이 끝나면 목록으로 돌아간다(확인창 명령이 연 시점의 콜백을 쓰므로 ref로 넘긴다).
  const leaveAfterSave = useRef(false);
  const save = useRuleSetSave({ state, reload, onSaved: () => { if (leaveAfterSave.current) navigate(paths.detectionRuleProtocols); } });
  const base = useMemo(() => editOf(state, interfaceId), [state, interfaceId]);
  const dirty = !entry || contentOf(edit) !== contentOf(base);
  const stagesFormat = edit.format === "stages";
  const issues = stagesFormat
    ? [
      ...(!edit.stages.length && !edit.confirmed.length ? [STAGES_EMPTY_ISSUE] : []),
      ...(edit.stages.length && !edit.compositions.length ? [COMPOSITIONS_EMPTY_ISSUE] : []),
      ...(edit.stages.length > STAGES_MAX ? [STAGES_LIMIT] : []),
      ...(edit.compositions.length > COMPOSITIONS_MAX ? [COMPOSITIONS_LIMIT] : []),
      ...(edit.confirmed.length > CONFIRMED_MAX ? [CONFIRMED_LIMIT] : []),
    ]
    : [...(edit.paths.length ? [] : [PATHS_EMPTY_ISSUE]), ...(edit.paths.length > PATHS_MAX ? [`허용 경로는 ${PATHS_MAX}개까지입니다`] : [])];
  const channelLists = edit.paths.map((path) => path.channels);
  const converted = pathEntry !== null && stagesFormat;
  const summaryRow = summary.data?.state === "available" ? summary.data.interfaces.find((row) => row.interfaceId === interfaceId) ?? null : null;
  const convertBlocked = !summary.data ? null : !summaryRow ? CONVERT_NO_DRAFT : summaryRow.status === "insufficient_evidence" ? CONVERT_INSUFFICIENT : null;

  // 저장·다른 화면 저장으로 운영 버전이 바뀌면 편집 중이 아닐 때만 새 상태로 맞춘다.
  useEffect(() => {
    if (state.revision === edit.revision) return;
    if (!dirty || contentOf(edit) === contentOf(base)) setEdit(editOf(state, interfaceId));
  }, [state.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  // [관측 구성으로 바꾸기]: 그 인터페이스 초안을 읽으면 형식 변경 편집 상태를 만든다.
  useEffect(() => {
    if (!converting || !available) return;
    setConverting(false);
    if (draftItem && draftItem.status !== "insufficient_evidence") setEdit((current) => convertFromDraft(current, draftItem));
  }, [converting, available, draftItem]);

  const itemRequest = (): ProtocolRuleRequest => {
    const common = {
      id: entry?.id ?? null,
      ...(entry ? {} : { clientRef: "protocol-new" }),
      interfaceId,
      severity: edit.severity,
      enabled: edit.enabled,
      // 새 항목 출처(protocol-rules.md 4절 source, hash 입력 아님): 알림 또는 관측 초안 작업.
      ...(!entry && edit.source !== undefined ? { source: edit.source } : {}),
    };
    return stagesFormat
      ? { ...common, stages: edit.stages.map(copyStage), compositions: edit.compositions.map((composition) => [...composition]), confirmedAnomalies: [...edit.confirmed] }
      : { ...common, paths: edit.paths.map(({ channels, source }) => ({ channels, ...(source === undefined ? {} : { source }) })) };
  };
  const build = (without: boolean) => (confirm: boolean): RuleSetRequest => {
    const request = requestFromState(state, confirm);
    const others = request.protocolRules.filter((rule) => rule.id !== entry?.id);
    return {
      ...request,
      hardRules: !without && first && edit.turnOnUnregistered ? request.hardRules.map((rule) => (rule.id === UNREGISTERED_RULE_ID ? { ...rule, enabled: true } : rule)) : request.hardRules,
      protocolRules: without ? others : entry ? request.protocolRules.map((rule) => (rule.id === entry.id ? itemRequest() : rule)) : [...others, itemRequest()],
    };
  };
  const openSave = () => { leaveAfterSave.current = false; void save.open(build(false), { title: `${PROTOCOL_ITEM_TERM} 저장 · ${interfaceId}`, actionText: "저장하고 적용" }); };
  const addFromDraft = (stages: ProtocolStage[], compositions: string[][]) => setEdit((current) => ({
    ...current, stages: putStages(current.stages, stages), compositions: addCompositions(current.compositions, compositions),
    source: current.source ?? (available ? { jobId: available.job.id, snapshotId: available.snapshotId, period: available.period } : undefined),
  }));
  const removeStage = (processId: string) => setEdit((current) => ({
    ...current,
    stages: current.stages.filter((stage) => stage.processId !== processId),
    compositions: current.compositions.filter((composition) => !composition.includes(processId)),
  }));
  const askRemoveStage = (processId: string) => {
    const used = edit.compositions.filter((composition) => composition.includes(processId)).length;
    if (used) setRemovingStage({ processId, used });
    else removeStage(processId);
  };
  const openDrafts = () => (draftsRequested ? void drafts.refetch() : setDraftsRequested(true));
  const convert = () => { setConverting(true); openDrafts(); };

  const baseStages = stageRule?.stages ?? [];
  const baseCompositions = new Set((stageRule?.compositions ?? []).map(compositionSortKey));
  const draftStage = (processId: string) => draftItem?.stages.find((stage) => stage.processId === processId) ?? null;
  const draftComposition = (key: string) => draftItem?.compositions.find((composition) => compositionSortKey(composition.processIds) === key) ?? null;
  const alertApplied = alertStages && alertStages.stages.length > 0 && (edit.fromAlert.length > 0 || edit.alertComposition !== null || rowsMissing(alertStages));
  const confirmOnly = stagesFormat && !edit.stages.length && edit.confirmed.length > 0;

  return (
    <>
      {save.banner}
      <Card aria-label="현재 운영 룰">
        <CardContent className="flex flex-wrap items-center gap-x-6 gap-y-1 text-sm">
          <span>현재 운영 <strong className="font-semibold">버전 {state.revision}</strong></span>
          <span>{entry ? "등록됨" : <Badge variant="warning">새 항목</Badge>}</span>
          <span data-protocol-format="">
            {converted
              ? <Badge variant="warning" data-format-change="">{OLD_FORMAT} → {NEW_FORMAT}</Badge>
              : stagesFormat ? <Badge variant="secondary">{NEW_FORMAT}</Badge> : <Badge variant="outline" data-old-format="">{OLD_FORMAT}</Badge>}
          </span>
          <span className="ml-auto flex gap-2">
            {entry && <Button size="sm" variant="outline" disabled={save.busy} onClick={() => setRemoving(true)}>항목 삭제</Button>}
            <Button size="sm" disabled={!dirty || issues.length > 0 || save.busy} onClick={openSave}>저장</Button>
          </span>
        </CardContent>
      </Card>
      {alertApplied && (
        <p data-alert-stages className="text-sm">
          {rowsMissing(alertStages) ? `${ROWS_MISSING_APPLIED}${edit.compositions.length ? "" : ` ${COMPOSITIONS_NEEDED}`}` : ALERT_APPLIED}
        </p>
      )}
      {navState?.alertPath && pathEntry && pathIndex(pathEntry.paths.map((path) => path.channels), navState.alertPath.channels) < 0 && pathIndex(channelLists, navState.alertPath.channels) >= 0 && (
        <p data-alert-path className="text-sm">알림에서 가져온 경로를 허용 경로에 더했습니다. 저장하면 정상 프로토콜에 추가됩니다(그 뒤 판정부터 적용).</p>
      )}
      {issues.length > 0 && (
        <ul className="grid gap-1 text-sm text-warning-text">{issues.map((issue) => <li key={issue}>확인 필요 · {issue}</li>)}</ul>
      )}
      <fieldset disabled={save.busy} className="grid min-w-0 gap-6">
        <SectionCard title={<span className="font-mono whitespace-pre">{interfaceId}</span>} description={stagesFormat ? STAGE_APPLIES_FROM : APPLIES_FROM}>
          <DescriptionList
            items={[
              { label: "인터페이스", value: <span className="font-mono whitespace-pre">{interfaceId}</span> },
              {
                label: "켜기",
                value: (
                  <label className="flex items-center gap-2 text-sm">
                    <Switch checked={edit.enabled} aria-label={`${interfaceId} ${PROTOCOL_ITEM_TERM} 켜기`} onCheckedChange={(enabled) => setEdit((current) => ({ ...current, enabled }))} />
                    {edit.enabled ? "켜짐" : "꺼짐 · 이 인터페이스는 검사하지 않음"}
                  </label>
                ),
              },
              {
                label: "위험도",
                value: (
                  <span className="grid gap-1">
                    <span className="block w-24">
                      <NativeSelect size="sm" aria-label={`${interfaceId} 위험도`} value={edit.severity} onChange={(event) => setEdit((current) => ({ ...current, severity: event.target.value as Severity }))}>
                        {severities.map((item) => <NativeSelectOption key={item} value={item}>{severityLabels[item]}</NativeSelectOption>)}
                      </NativeSelect>
                    </span>
                    {stagesFormat && <span className="text-xs text-muted-foreground">이상으로 확정한 구성을 판정할 때의 위험도</span>}
                  </span>
                ),
              },
              ...(first && unregistered && !unregistered.enabled ? [{
                label: unregistered.displayName,
                value: (
                  <span className="flex items-start gap-2 text-sm">
                    <Checkbox id="protocol-first-unregistered" checked={edit.turnOnUnregistered} onCheckedChange={(value) => setEdit((current) => ({ ...current, turnOnUnregistered: value === true }))} />
                    <Label htmlFor="protocol-first-unregistered">{v5 ? FIRST_ENTRY_UNREGISTERED_V5 : FIRST_ENTRY_UNREGISTERED}</Label>
                  </span>
                ),
              }] : []),
            ]}
          />
        </SectionCard>

        {pathEntry && !stagesFormat && (
          <SectionCard
            title={CONVERT_BUTTON}
            aria-label={CONVERT_BUTTON}
            description={CONVERT_HELP}
            action={<Button size="sm" variant="outline" disabled={!summary.data || convertBlocked !== null || drafts.isFetching} onClick={convert}>{CONVERT_BUTTON}</Button>}
          >
            {summary.isPending && <p className="text-sm text-muted-foreground">관측 구성 초안 조회 중…</p>}
            {summary.isError && <p className="text-sm text-warning-text">관측 구성 초안 조회 실패 · {errorCode(summary.error)}</p>}
            {convertBlocked && <p data-convert-blocked className="text-sm text-warning-text">{convertBlocked}</p>}
            {converting && drafts.isError && <p className="text-sm text-warning-text">관측 구성 초안 조회 실패 · {errorCode(drafts.error)}</p>}
          </SectionCard>
        )}

        {!stagesFormat && (
          <SectionCard
            title={`허용 경로 ${edit.paths.length}/${PATHS_MAX}`}
            aria-label="허용 경로"
            action={
              <Button size="sm" variant="outline" disabled={edit.paths.length >= PATHS_MAX} onClick={() => setDialog("path")}>
                <IconPlus aria-hidden="true" />
                경로 추가
              </Button>
            }
          >
            {edit.paths.length === 0 ? (
              <EmptyState>허용 경로: 표시할 항목이 없습니다.</EmptyState>
            ) : (
              <Table aria-label="허용 경로 표">
                <TableHeader>
                  <TableRow>{["경로", "단계", "삭제"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
                </TableHeader>
                <TableBody>
                  {edit.paths.map((path, index) => {
                    const added = pathIndex((pathEntry?.paths ?? []).map((item) => item.channels), path.channels) < 0;
                    return (
                      <TableRow key={JSON.stringify(path.channels)} data-allowed-path={path.channels.join("\u0001")} className={cn(added && "bg-warning-soft")}>
                        <TableCell className="whitespace-normal">
                          <span className="flex flex-wrap items-center gap-2">
                            <ChannelChain channels={path.channels} />
                            {added && <Badge variant="info">추가</Badge>}
                          </span>
                        </TableCell>
                        <TableCell>{path.channels.length}</TableCell>
                        <TableCell>
                          <Button size="sm" variant="outline" aria-label={`${path.channels.join(" → ")} 삭제`}
                            onClick={() => setEdit((current) => ({ ...current, paths: current.paths.filter((_, position) => position !== index) }))}>삭제</Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
            {pathEntry && pathEntry.paths.filter((path) => pathIndex(channelLists, path.channels) < 0).map((path) => (
              <p key={JSON.stringify(path.channels)} data-removed-path className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground line-through">
                <ChannelChain channels={path.channels} /> 저장하면 삭제
              </p>
            ))}
          </SectionCard>
        )}

        {converted && (
          <SectionCard title="저장하면 없어지는 허용 경로" aria-label="저장하면 없어지는 허용 경로" description={CONVERT_HELP}>
            {pathEntry.paths.map((path) => (
              <p key={JSON.stringify(path.channels)} data-removed-path className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground line-through">
                <ChannelChain channels={path.channels} /> 저장하면 삭제
              </p>
            ))}
          </SectionCard>
        )}

        {stagesFormat && confirmOnly && <p data-confirm-only className="text-sm">{CONFIRM_ONLY}</p>}

        {stagesFormat && (
          <SectionCard
            title={`단계 ${edit.stages.length}/${STAGES_MAX}`}
            aria-label="단계"
            action={
              <Button size="sm" variant="outline" disabled={edit.stages.length >= STAGES_MAX} onClick={() => setDialog("stage")}>
                <IconPlus aria-hidden="true" />
                단계 추가
              </Button>
            }
          >
            {edit.stages.length === 0 ? (
              <EmptyState>단계: 표시할 항목이 없습니다.</EmptyState>
            ) : (
              <>
                <Table aria-label="단계 표">
                  <TableHeader>
                    <TableRow>{["단계", "앞 단계", "어댑터", "채널", "표시", "삭제"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
                  </TableHeader>
                  <TableBody>
                    {[...edit.stages].sort((a, b) => compareCodePoints(a.processId, b.processId)).map((stage) => {
                      const before = baseStages.find((item) => item.processId === stage.processId);
                      const draft = draftStage(stage.processId);
                      const marks = [
                        !before ? <Badge key="added" variant="info">추가</Badge> : !sameDefinition(before, stage) ? <Badge key="changed" variant="warning">정의 바뀜</Badge> : null,
                        edit.fromAlert.includes(stage.processId) ? <Badge key="alert" variant="info" data-from-alert="">{FROM_ALERT}</Badge> : null,
                        draft && !sameDefinition(draft, stage) && !(draft.variants ?? []).some((variant) => sameDefinition(variant, stage))
                          ? <Badge key="differs" variant="warning" data-draft-differs="">초안과 정의가 다름</Badge> : null,
                        draft && (draft.variants?.length ?? 0) > 1 ? <Badge key="variants" variant="warning" data-draft-variants="">초안에 정의가 둘 이상</Badge> : null,
                      ].filter(Boolean);
                      return (
                        <TableRow key={stage.processId} data-stage={stage.processId} className={cn((!before || !sameDefinition(before, stage)) && "bg-warning-soft")}>
                          <TableCell><Raw value={stage.processId} /></TableCell>
                          <TableCell>{stage.dependsOn === null ? START : <Raw value={stage.dependsOn} />}</TableCell>
                          <TableCell><Raw value={stage.adapterType} /></TableCell>
                          <TableCell><Raw value={stage.channelId} /></TableCell>
                          <TableCell><span className="flex flex-wrap gap-1">{marks}</span></TableCell>
                          <TableCell>
                            <Button size="sm" variant="outline" aria-label={`${stage.processId} 단계 삭제`} onClick={() => askRemoveStage(stage.processId)}>삭제</Button>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                <StageGraph stages={edit.stages} />
              </>
            )}
            {baseStages.filter((stage) => !edit.stages.some((item) => item.processId === stage.processId)).map((stage) => (
              <p key={stage.processId} data-removed-stage className="text-sm text-muted-foreground line-through"><Raw value={stage.processId} /> 저장하면 삭제</p>
            ))}
          </SectionCard>
        )}

        {stagesFormat && (
          <SectionCard
            title={`조합 ${edit.compositions.length}/${COMPOSITIONS_MAX}`}
            aria-label="조합"
            action={
              <Button size="sm" variant="outline" disabled={!edit.stages.length || edit.compositions.length >= COMPOSITIONS_MAX} onClick={() => setDialog("composition")}>
                <IconPlus aria-hidden="true" />
                조합 추가
              </Button>
            }
          >
            {edit.compositions.length === 0 ? (
              <EmptyState>조합: 표시할 항목이 없습니다.</EmptyState>
            ) : (
              <Table aria-label="조합 표">
                <TableHeader>
                  <TableRow>{["조합", "초안 거래", "비율", "표시", "삭제"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
                </TableHeader>
                <TableBody>
                  {[...edit.compositions].sort((a, b) => compareCodePoints(compositionSortKey(a), compositionSortKey(b))).map((composition) => {
                    const key = compositionSortKey(composition);
                    const draft = draftComposition(key);
                    return (
                      <TableRow key={key} data-composition={key} className={cn(!baseCompositions.has(key) && "bg-warning-soft")}>
                        <TableCell className="whitespace-normal"><CompositionChips processIds={composition} /></TableCell>
                        <TableCell>{draft ? `${count(draft.transactions)}건` : "—"}</TableCell>
                        <TableCell>{draft ? ratioText(draft.ratio) : "—"}</TableCell>
                        <TableCell>
                          <span className="flex flex-wrap gap-1">
                            {!baseCompositions.has(key) && <Badge variant="info">추가</Badge>}
                            {edit.alertComposition === key && <Badge variant="info" data-from-alert="">{FROM_ALERT}</Badge>}
                            {draft?.rare && <Badge variant="warning" data-rare>드묾 · {available?.parameters.rarePercent}% 미만</Badge>}
                          </span>
                        </TableCell>
                        <TableCell>
                          <Button size="sm" variant="outline" aria-label={`${sortedIds(composition).join(" + ")} 조합 삭제`}
                            onClick={() => setEdit((current) => ({ ...current, compositions: current.compositions.filter((item) => compositionSortKey(item) !== key) }))}>삭제</Button>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
            {(stageRule?.compositions ?? []).filter((composition) => !edit.compositions.some((item) => compositionSortKey(item) === compositionSortKey(composition))).map((composition) => (
              <p key={compositionSortKey(composition)} data-removed-composition className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground line-through">
                <CompositionChips processIds={composition} /> 저장하면 삭제
              </p>
            ))}
          </SectionCard>
        )}

        {stagesFormat && (edit.confirmed.length > 0 || (stageRule?.confirmedAnomalies.length ?? 0) > 0) && (
          <SectionCard title={`이상으로 확정한 구성 ${edit.confirmed.length}/${CONFIRMED_MAX}`} aria-label="이상으로 확정한 구성">
            <ul className="grid gap-3">
              {edit.confirmed.map((key) => (
                <li key={key} data-confirmed={key} className="grid gap-2 rounded-md border p-3">
                  <ConfirmedKey value={key} />
                  <span>
                    <Button size="sm" variant="outline" aria-label="이상으로 확정한 구성 삭제"
                      onClick={() => setEdit((current) => ({ ...current, confirmed: current.confirmed.filter((item) => item !== key) }))}>삭제</Button>
                  </span>
                </li>
              ))}
            </ul>
            {(stageRule?.confirmedAnomalies ?? []).filter((key) => !edit.confirmed.includes(key)).map((key) => (
              <p key={key} data-removed-confirmed className="text-sm break-all text-muted-foreground line-through">{key} 저장하면 삭제</p>
            ))}
          </SectionCard>
        )}

        {stagesFormat && (
          <SectionCard
            title="관측 구성 초안"
            aria-label="관측 구성 초안"
            action={<Button size="sm" variant="outline" disabled={drafts.isFetching} onClick={openDrafts}>{STAGE_DRAFT_BUTTON}</Button>}
          >
            {!draftsRequested && <p className="text-sm text-muted-foreground">{STAGE_DRAFT_LEAD}</p>}
            {draftsRequested && drafts.isPending && <LoadingState>관측 구성 초안 조회 중…</LoadingState>}
            {drafts.isError && <ErrorState title={`관측 구성 초안 조회 실패 · ${errorCode(drafts.error)}`} onRetry={() => void drafts.refetch()} retryLabel="다시 조회" />}
            {drafts.data?.state === "protocol_drafts_unavailable" && <EmptyState>{draftUnavailableText(drafts.data)}</EmptyState>}
            {available && !draftItem && <EmptyState>학습 기간에 이 인터페이스의 단계 구성이 관측되지 않았습니다.</EmptyState>}
            {available && draftItem && <StageDraftPanel drafts={available} item={draftItem} edit={edit} onAdd={addFromDraft} />}
          </SectionCard>
        )}
      </fieldset>
      {dialog === "path" && (
        <AddPathDialog existing={channelLists} onCancel={() => setDialog(null)}
          onAdd={(channels) => { setEdit((current) => ({ ...current, paths: [...current.paths, { channels }] })); setDialog(null); }} />
      )}
      {dialog === "stage" && (
        <Modal isOpen onOpenChange={(open) => { if (!open) setDialog(null); }} title="단계 추가">
          <AddStageBody existing={edit.stages} onCancel={() => setDialog(null)}
            onAdd={(stage) => { setEdit((current) => ({ ...current, stages: [...current.stages, stage] })); setDialog(null); }} />
        </Modal>
      )}
      {dialog === "composition" && (
        <Modal isOpen onOpenChange={(open) => { if (!open) setDialog(null); }} title="조합 추가">
          <AddCompositionBody stages={edit.stages} existing={edit.compositions} onCancel={() => setDialog(null)}
            onAdd={(processIds) => { setEdit((current) => ({ ...current, compositions: [...current.compositions, processIds] })); setDialog(null); }} />
        </Modal>
      )}
      {removingStage && (
        <ConfirmDialog
          title="단계 삭제" destructive actionText="삭제"
          message={`${removingStage.processId} 단계를 쓰는 조합 ${removingStage.used}개도 함께 삭제합니다.`}
          onCancel={() => setRemovingStage(null)}
          onConfirm={() => { removeStage(removingStage.processId); setRemovingStage(null); }}
        />
      )}
      {removing && entry && (
        <ConfirmDialog
          title={`${PROTOCOL_ITEM_TERM} 삭제`} destructive actionText="다음"
          message={isStageRule(entry)
            ? `${interfaceId} 항목(단계 ${entry.stages.length}개 · 조합 ${entry.compositions.length}개 · 이상으로 확정한 구성 ${entry.confirmedAnomalies.length}개)을 삭제합니다. 다음 확인창에서 저장하면 운영에 반영됩니다.`
            : `${interfaceId} 항목(허용 경로 ${entry.paths.length}개)을 삭제합니다. 다음 확인창에서 저장하면 운영에 반영됩니다.`}
          onCancel={() => setRemoving(false)}
          onConfirm={() => {
            setRemoving(false);
            leaveAfterSave.current = true;
            void save.open(build(true), { title: `${PROTOCOL_ITEM_TERM} 삭제 · ${interfaceId}`, actionText: "삭제하고 적용" });
          }}
        />
      )}
      {save.dialog}
    </>
  );
};

/**
 * 룰 설정 › 프로토콜 설정 › 인터페이스 상세(contracts/protocol-settings-ui.md 3·3.1절). 상단 뒤로가기는 DetectionLayout(넘겨받은 목록 주소).
 * LLM 경로 설명 칸은 두지 않는다: 새 형식 항목은 계약상 후속이고, 이전 형식 항목의 관측 경로 설명은 경로 초안(protocolPathDrafts)이 더 만들어지지 않아 요청할 수 없다
 * (protocol-explanation-job.md 12/14 — 새 작업은 400).
 */
export const ProtocolDetailPage = () => {
  const { interfaceId = "" } = useParams();
  // 같은 상세에 있다가 알림에서 다시 열어도(주소 같음, 넘긴 구성 다름) 초안을 새로 만든다 — 이동마다 다른 location.key.
  const location = useLocation();
  const rules = useRuleSet();
  const reload = async () => {
    const result = await rules.refetch();
    return result.isError ? undefined : result.data;
  };
  return (
    <div className="grid min-w-0 gap-6">
      <ScreenTitle>{PROTOCOL_TERM} · {interfaceId}</ScreenTitle>
      {rules.isPending && <LoadingState>현재 운영 룰 조회 중…</LoadingState>}
      {rules.isError && <ErrorState title={`현재 운영 룰 조회 실패 · ${errorCode(rules.error)}`} onRetry={() => void rules.refetch()} retryLabel="다시 조회" />}
      {rules.data && <ProtocolEditor key={`${interfaceId}:${location.key}`} state={rules.data} interfaceId={interfaceId} reload={reload} />}
    </div>
  );
};
