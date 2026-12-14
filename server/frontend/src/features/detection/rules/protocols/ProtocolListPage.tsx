import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { IconPlus, IconX } from "@tabler/icons-react";
import { ScreenTitle } from "@/components/layout/PageHeader";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DialogFooter } from "@/components/ui/dialog";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Modal } from "@/components/ui/Modal";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { paths } from "@/app/routes";
import { stampText } from "@/features/operations/format";
import type { DetectionReturnState } from "../../DetectionLayout";
import { PROTOCOL_ITEM_TERM, PROTOCOL_TERM, SUFFIXES_TERM, errorCode, requestFromState, severities, severityBadge, severityLabels } from "../ruleDraft";
import { isStageRule, type DraftInterfaceSummary, type ProtocolRule, type RuleSetState, type Severity } from "../ruleSetApi";
import { useRuleSet } from "../useRuleSet";
import { useRuleSetSave } from "../useRuleSetSave";
import {
  NEW_FORMAT, OLD_FORMAT, PROTOCOL_LIST_LEAD, STAGE_LIST_LEAD, SUFFIXES_HELP, SUFFIXES_LIMIT, SUFFIXES_MAX, SUFFIX_LENGTH_MAX, UNREGISTERED_V5,
  UNREGISTERED_WITHOUT_ENTRIES, codePointLength, compareCodePoints, count, draftUnavailableText, protocolFeatureOn, reviewCountText, ruleSetV5, unregisteredRule,
} from "./protocolLabels";
import { LatestCandidateJob } from "../candidates/CandidateJobRequest";
import { RecommendLink, recommendSections, useRecommendationCounts } from "../candidates/recommendations";
import { useProtocolDrafts } from "./useProtocolDrafts";
import { useProtocolReviewSummary } from "./useProtocolReviewSummary";

type Row = {
  interfaceId: string;
  entry: ProtocolRule | null;
  draft: DraftInterfaceSummary | null;
  review: { review: number; info: number } | null;
};
const DASH = "—";

/**
 * 등록되지 않은 인터페이스 규칙(내장 하드룰). 켜기·위험도 변경은 바로 확인창 → 저장(룰 세트 새 버전).
 * v5에서는 이 규칙이 이상을 내지 않고 확인 요청만 보내므로 위험도 선택을 숨긴다(저장값은 그대로 실어 보냄 — protocol-settings-ui.md 3.1절).
 */
const UnregisteredCard = ({ state, save }: { state: RuleSetState; save: ReturnType<typeof useRuleSetSave> }) => {
  const rule = unregisteredRule(state);
  if (!rule) return null;
  const severity = rule.severity as Severity;
  const v5 = ruleSetV5(state);
  const change = (patch: { enabled?: boolean; severity?: Severity }) => void save.open((confirm) => {
    const request = requestFromState(state, confirm);
    return { ...request, hardRules: request.hardRules.map((item) => (item.id === rule.id ? { ...item, ...patch } : item)) };
  }, { title: rule.displayName, actionText: "저장하고 적용" });
  return (
    <SectionCard title={rule.displayName} aria-label={rule.displayName} headingLevel={3} description={v5 ? UNREGISTERED_V5 : rule.conditionText}>
      <div className="flex flex-wrap items-center gap-6 text-sm" data-unregistered-rule>
        <label className="flex items-center gap-2">
          <Switch checked={rule.enabled} disabled={save.busy} aria-label={`${rule.displayName} 켜기`} onCheckedChange={(enabled) => change({ enabled })} />
          {rule.enabled ? "켜짐" : "꺼짐"}
        </label>
        {!v5 && (
          <label className="flex items-center gap-2">
            위험도
            <span className="w-24">
              <NativeSelect size="sm" aria-label={`${rule.displayName} 위험도`} value={severity} disabled={save.busy} onChange={(event) => change({ severity: event.target.value as Severity })}>
                {severities.map((item) => <NativeSelectOption key={item} value={item}>{severityLabels[item]}</NativeSelectOption>)}
              </NativeSelect>
            </span>
          </label>
        )}
      </div>
      {rule.enabled && !protocolFeatureOn(state) && <p data-unregistered-idle className="text-sm text-warning-text">{UNREGISTERED_WITHOUT_ENTRIES}</p>}
    </SectionCard>
  );
};

/** [4.1절 밖] 끝말 입력 확인 문장. 개수·길이는 4.1절 문장(SUFFIXES_LIMIT). */
export const SUFFIX_NULL = "\\N은 값이 없음을 뜻해 쓸 수 없습니다.";
export const SUFFIX_DUPLICATE = "이미 있는 끝말입니다.";
const suffixIssue = (value: string, current: readonly string[]) => {
  if (value === "\\N") return SUFFIX_NULL;
  if (current.includes(value)) return SUFFIX_DUPLICATE;
  if (codePointLength(value) > SUFFIX_LENGTH_MAX || current.length >= SUFFIXES_MAX) return SUFFIXES_LIMIT;
  return null;
};

/**
 * 보조 단계 이름 끝(`protocolOptions.auxiliarySuffixes`, rule-set.md v5.2): 칩 목록 + 추가·삭제. 바꾸면 바로 확인창(서버 미리보기 변경 요약
 * `protocol_options_updated`) → 저장. 값은 입력한 그대로(앞뒤 공백도 값 — 칩에 공백이 보이게 표시). 서버가 정렬해 저장한다.
 */
const SuffixesCard = ({ state, save }: { state: RuleSetState; save: ReturnType<typeof useRuleSetSave> }) => {
  const [value, setValue] = useState("");
  const current = state.protocolOptions?.auxiliarySuffixes;
  if (!current) return null;
  const issue = value === "" ? null : suffixIssue(value, current);
  const change = (next: string[]) => void save.open((confirm) => ({ ...requestFromState(state, confirm), protocolOptions: { auxiliarySuffixes: next } }),
    { title: SUFFIXES_TERM, actionText: "저장하고 적용" });
  return (
    <SectionCard title={SUFFIXES_TERM} aria-label={SUFFIXES_TERM} headingLevel={3} description={`${SUFFIXES_HELP} ${SUFFIXES_LIMIT}`}>
      <div className="grid gap-3" data-auxiliary-suffixes>
        <div className="flex flex-wrap items-center gap-2">
          {current.length === 0 && <span className="text-sm text-muted-foreground">없음</span>}
          {current.map((suffix) => (
            <Badge key={suffix} variant="outline" data-suffix={suffix} className="gap-1 pr-1 font-mono">
              <span className="whitespace-pre">{suffix}</span>
              <Button size="icon-sm" variant="ghost" className="size-5" aria-label={`${suffix} 삭제`} disabled={save.busy} onClick={() => change(current.filter((item) => item !== suffix))}>
                <IconX aria-hidden="true" />
              </Button>
            </Badge>
          ))}
          <span className="text-xs text-muted-foreground">{current.length}/{SUFFIXES_MAX}</span>
        </div>
        <div className="flex max-w-sm items-start gap-2">
          <div className="grid flex-1 gap-1">
            <Input aria-label="끝말 추가" placeholder="_STUB" value={value} onChange={(event) => setValue(event.target.value.replace(/\r/g, ""))} />
            {issue && <p role="alert" className="text-sm text-warning-text">{issue}</p>}
          </div>
          <Button size="sm" variant="outline" disabled={value === "" || issue !== null || save.busy} onClick={() => { change([...current, value]); setValue(""); }}>추가</Button>
        </div>
      </div>
    </SectionCard>
  );
};

/** 인터페이스 추가: 학습 기간에 관측되지 않은 인터페이스도 ID를 직접 입력해 항목을 만든다(상세에서 단계 입력 후 저장). */
const AddInterfaceDialog = ({ taken, onAdd, onCancel }: { taken: Set<string>; onAdd: (interfaceId: string) => void; onCancel: () => void }) => {
  const [value, setValue] = useState("");
  const exists = taken.has(value);
  return (
    <Modal isOpen onOpenChange={(open) => { if (!open) onCancel(); }} title="인터페이스 추가">
      <div className="grid gap-2">
        <Label htmlFor="protocol-interface-id">인터페이스 ID</Label>
        <Input id="protocol-interface-id" maxLength={512} value={value} onChange={(event) => setValue(event.target.value)} />
        {exists && <p role="alert" className="text-sm text-warning-text">이미 등록된 인터페이스입니다.</p>}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button disabled={!value.trim() || exists} onClick={() => onAdd(value)}>다음</Button>
      </DialogFooter>
    </Modal>
  );
};

/** 단계 수·조합 수·확정 이상 수 칸(이전 형식 행은 "—"). */
const stageCounts = (entry: ProtocolRule | null) =>
  entry && isStageRule(entry) ? [`${count(entry.stages.length)}개`, `${count(entry.compositions.length)}개`, `${count(entry.confirmedAnomalies.length)}개`] : [DASH, DASH, DASH];

/**
 * 룰 설정 › 프로토콜 설정 목록(contracts/protocol-settings-ui.md 3·3.1절): 등록 항목 + 학습 기간에 관측된 미등록 인터페이스 + 확인 대기가 있는데
 * 항목이 없는 인터페이스, 검색, 행 → 상세. 확인 대기 수는 요약 API(5.2절). 기본 정렬: 확인 대기가 있는 행 먼저, 그다음 인터페이스 ID(코드 포인트 순).
 * 초안 상태 줄의 최근 후보 작업은 그대로 보이고(진행 중이면 5초 조회), 작업 요청은 규칙 추천 화면에서 한다.
 */
export const ProtocolListPage = () => {
  const rules = useRuleSet();
  const drafts = useProtocolDrafts(null);
  const summary = useProtocolReviewSummary();
  const recommend = useRecommendationCounts(rules.data?.revision);
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [adding, setAdding] = useState(false);
  const reload = async () => {
    const result = await rules.refetch();
    return result.isError ? undefined : result.data;
  };
  const save = useRuleSetSave({ state: rules.data, reload });
  const state = rules.data;
  const available = drafts.data?.state === "available" ? drafts.data : null;
  /** 초안 결과 작업과 다른 최근 후보 작업(대기·실행 중·실패). 초안 결과가 없으면 최근 작업 그대로. */
  const newerJob = drafts.data?.latestJob && drafts.data.latestJob.id !== drafts.data.job?.id ? drafts.data.latestJob : null;
  const reviews = summary.data;
  // 요약이 대조한 룰 세트 버전과 화면이 읽은 버전이 다르면 오래된 쪽을 다시 읽는다(5.2절).
  useEffect(() => {
    if (!state || !reviews || reviews.ruleSetRevision === state.revision) return;
    if (reviews.ruleSetRevision > state.revision) void rules.refetch();
    else void summary.refetch();
  }, [state?.revision, reviews?.ruleSetRevision]); // eslint-disable-line react-hooks/exhaustive-deps
  const rows = useMemo<Row[]>(() => {
    if (!state) return [];
    const entries = state.protocolRules ?? [];
    const draftOf = (interfaceId: string) => available?.interfaces.find((item) => item.interfaceId === interfaceId) ?? null;
    const reviewOf = (interfaceId: string) => reviews?.items.find((item) => item.interfaceId === interfaceId) ?? null;
    const listed = new Set(entries.map((entry) => entry.interfaceId));
    const all: Row[] = entries.map((entry) => ({ interfaceId: entry.interfaceId, entry, draft: draftOf(entry.interfaceId), review: reviewOf(entry.interfaceId) }));
    for (const draft of available?.interfaces ?? []) {
      if (listed.has(draft.interfaceId)) continue;
      listed.add(draft.interfaceId);
      all.push({ interfaceId: draft.interfaceId, entry: null, draft, review: reviewOf(draft.interfaceId) });
    }
    for (const item of reviews?.items ?? []) {
      if (listed.has(item.interfaceId)) continue;
      listed.add(item.interfaceId);
      all.push({ interfaceId: item.interfaceId, entry: null, draft: null, review: item });
    }
    const pending = (row: Row) => (row.review && row.review.review + row.review.info > 0 ? 0 : 1);
    return all.sort((left, right) => pending(left) - pending(right) || compareCodePoints(left.interfaceId, right.interfaceId));
  }, [state, available, reviews]);
  const needle = search.trim().toLowerCase();
  const shown = needle ? rows.filter((row) => row.interfaceId.toLowerCase().includes(needle)) : rows;
  const returnState: DetectionReturnState = { returnTo: paths.detectionRuleProtocols };

  return (
    <div className="grid min-w-0 gap-6">
      <ScreenTitle>{PROTOCOL_TERM}</ScreenTitle>
      <p className="text-sm text-muted-foreground">{state && !ruleSetV5(state) ? PROTOCOL_LIST_LEAD : STAGE_LIST_LEAD}</p>
      {reviews && reviews.totals.review + reviews.totals.info > 0 && (
        <p data-review-totals="" className="text-sm font-medium text-warning-text">{reviewCountText(reviews.totals.review, reviews.totals.info)}</p>
      )}
      {summary.isError && <p data-review-error="" className="text-sm text-warning-text">확인 대기 조회 실패 · {errorCode(summary.error)}</p>}
      {rules.isPending && <LoadingState>현재 운영 룰 조회 중…</LoadingState>}
      {rules.isError && <ErrorState title={`현재 운영 룰 조회 실패 · ${errorCode(rules.error)}`} onRetry={() => void rules.refetch()} retryLabel="다시 조회" />}
      {save.banner}
      {state && (
        <>
          <UnregisteredCard state={state} save={save} />
          <SuffixesCard state={state} save={save} />
          <SectionCard
            title={`${PROTOCOL_ITEM_TERM} 목록`}
            aria-label={`${PROTOCOL_ITEM_TERM} 목록`}
            description={
              <span className="flex flex-wrap gap-x-4 gap-y-1">
                <span>현재 운영 버전 {state.revision} · 등록 {count((state.protocolRules ?? []).length)}개 · 켜짐 {count((state.protocolRules ?? []).filter((rule) => rule.enabled).length)}개</span>
                {drafts.isPending && <span>관측 구성 초안 조회 중…</span>}
                {drafts.isError && <span data-drafts-error>관측 구성 초안 조회 실패 · {errorCode(drafts.error)}</span>}
                {drafts.data?.state === "protocol_drafts_unavailable" && <span data-drafts-unavailable>{draftUnavailableText(drafts.data)}</span>}
                {available && <span data-drafts-head>관측 구성 초안 · 후보 작업 완료 {stampText(available.job.finishedAt)} · 기준 기간 {stampText(available.period.from)} ~ {stampText(available.period.until)}</span>}
                {newerJob && <LatestCandidateJob job={newerJob} returnTo={paths.detectionRuleProtocols} />}
              </span>
            }
            action={
              <>
                {/* 후보 작업 요청은 규칙 추천 화면 한 곳에서 한다(사용자 11/15). 여기는 그 경로 구역으로 가는 링크. */}
                <RecommendLink count={recommend.protocol} tab="flow" section={recommendSections.paths} returnTo={paths.detectionRuleProtocols} />
                <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
                  <IconPlus aria-hidden="true" />
                  인터페이스 추가
                </Button>
              </>
            }
          >
            <div className="max-w-sm">
              <Input type="search" aria-label="인터페이스 검색" placeholder="인터페이스 ID 검색" value={search} onChange={(event) => setSearch(event.target.value)} />
            </div>
            {shown.length === 0 ? (
              <EmptyState>{rows.length ? "검색 결과가 없습니다." : `${PROTOCOL_ITEM_TERM}: 표시할 항목이 없습니다.`}</EmptyState>
            ) : (
              <Table aria-label={`${PROTOCOL_ITEM_TERM} 목록 표`}>
                <TableHeader>
                  <TableRow>
                    {["인터페이스", "형식", "단계 수", "조합 수", "확정 이상 수", "위험도", "상태", "확인 대기", "학습 기간 관측"].map((title) => <TableHead key={title}>{title}</TableHead>)}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((row) => (
                    <TableRow key={row.interfaceId} data-protocol-row={row.interfaceId} className="cursor-pointer" onClick={() => navigate(paths.detectionRuleProtocol(row.interfaceId), { state: returnState })}>
                      <TableCell className="font-mono text-sm whitespace-pre">
                        <Link to={paths.detectionRuleProtocol(row.interfaceId)} state={returnState} className="text-link hover:underline" onClick={(event) => event.stopPropagation()}>{row.interfaceId}</Link>
                      </TableCell>
                      <TableCell>
                        {row.entry ? (isStageRule(row.entry) ? NEW_FORMAT : <Badge variant="outline" data-old-format="">{OLD_FORMAT}</Badge>) : DASH}
                      </TableCell>
                      {stageCounts(row.entry).map((text, index) => <TableCell key={index}>{text}</TableCell>)}
                      <TableCell>{row.entry ? <Badge variant={severityBadge[row.entry.severity]}>{severityLabels[row.entry.severity]}</Badge> : DASH}</TableCell>
                      <TableCell>
                        {row.entry
                          ? <Badge variant={row.entry.enabled ? "success" : "outline"}>{row.entry.enabled ? "켜짐" : "꺼짐"}</Badge>
                          : <Badge variant="warning" data-unregistered>미등록</Badge>}
                      </TableCell>
                      <TableCell data-review-cell="">{row.review && row.review.review + row.review.info > 0 ? reviewCountText(row.review.review, row.review.info) : ""}</TableCell>
                      <TableCell>
                        {row.draft
                          ? `완결 거래 ${count(row.draft.completeTransactions)}건${row.draft.status === "insufficient_evidence" ? " · 근거 부족" : ""}`
                          : DASH}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </SectionCard>
        </>
      )}
      {adding && state && (
        <AddInterfaceDialog
          taken={new Set((state.protocolRules ?? []).map((rule) => rule.interfaceId))}
          onCancel={() => setAdding(false)}
          onAdd={(interfaceId) => navigate(paths.detectionRuleProtocol(interfaceId), { state: returnState })}
        />
      )}
      {save.dialog}
    </div>
  );
};
