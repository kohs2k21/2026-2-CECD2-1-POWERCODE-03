import { useEffect, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { paths, withSearchParam, workStepCount } from "@/app/routes";
import { DescriptionList } from "@/components/layout/DescriptionList";
import { ScreenTitle } from "@/components/layout/PageHeader";
import { SectionCard } from "@/components/layout/SectionCard";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { StepLinks } from "@/features/detection/components/StepLinks";
import { MatrixCard } from "@/features/detection/evaluations/EvaluationDetail";
import { comparisonKey, type ComparisonDetail, type ComparisonItem } from "@/features/detection/evaluations/evaluationsApi";
import { excludedText, policyText, rateText, ruleConditionText } from "@/features/detection/evaluations/evaluationFormat";
import { useCompareVersions, useEvaluationSet } from "@/features/detection/evaluations/useEvaluations";
import { methodName, parameterSummary, periodText, thresholdSummary, versionLabel } from "@/features/detection/models/VersionList";
import type { CatalogMethod, ModelVersion } from "@/features/detection/models/modelsApi";
import { activeSlotOf, frameName, frameOfModelKey, frameText } from "@/features/detection/models/modelFrames";
import { modelKeyOf } from "@/features/detection/models/trainDraft";
import { useCapabilities, useVersions } from "@/features/detection/models/useModels";
import { versionWindowOf } from "@/features/trend/trendModel";
import { trendText } from "@/features/trend/trendLabels";
import { errorCode } from "@/features/detection/rules/ruleDraft";
import { DASH, msText, numberText, stampText } from "@/features/operations/format";
import { useUrlStep } from "@/hooks/useUrlState";
import { cn } from "@/lib/utils";
import { HttpError } from "@/services/api/client";
import { useDraftStore } from "@/stores/draftStore";
import { ActiveSetBannerView, changedBanner, failedBanner, type ActiveSetBanner } from "../operations/activeSetResult";
import { requestReplace, type AcceptedRecommendation, type ActiveModel } from "../operations/operationsApi";
import { evidenceFor, useOperationalState, useRecentComparisons } from "../operations/useOperations";
import { ACTIVE_SET_QUERIES, type OperationsState } from "./OperationsSettingsPage";

const STEPS = ["버전 선택", "비교 확인", "승인·요청"];
const ML_TERM = "머신러닝 모델";
type ReplaceDraft = { target: string | null; accepted: AcceptedRecommendation | null };
type Incoming = { targetVersionId?: string; acceptedRecommendation?: AcceptedRecommendation; returnTo?: string };
const EMPTY: ReplaceDraft = { target: null, accepted: null };

/** 교체 가능: 실행 가능·지금 운영 중 아님·운영 적용 gate 평가 있음(model-version.md applicationEligibility). */
const eligible = (version: ModelVersion) => version.executable && !version.active && version.applicationEligibility?.eligible === true;
const measuredItem = (detail: ComparisonDetail, id: string): ComparisonItem | undefined =>
  detail.items?.find((item) => item.configVersionId === id && item.status === "succeeded" && item.categoryResults?.ml.measurementStatus === "measured");
const label = (id: string | null | undefined, versions: ModelVersion[], active: ActiveModel[] = []) => {
  if (!id) return DASH;
  const found = versions.find((version) => version.id === id) ?? active.map((model) => ({ id: model.configVersionId, displayName: model.displayName })).find((model) => model.id === id);
  return versionLabel(found ?? { id, displayName: null });
};

const Changed = ({ values }: { values: ReactNode[] }) => {
  const changed = values.length === 2 && String(values[0]) !== String(values[1]);
  return <>{values.map((value, index) => <TableCell key={index} className={cn("whitespace-normal", changed && "bg-warning-soft")} data-changed={changed || undefined}>{value}</TableCell>)}</>;
};

/** 2단계 비교 확인(와이어프레임 replaceCompare): 모델 정보·혼동행렬·지표. 같은 평가 세트 결과만 쓰고 바뀐 칸을 강조한다. */
const Evidence = ({ detail, ids, base, versions, methods }: { detail: ComparisonDetail; ids: string[]; base: string | null; versions: ModelVersion[]; methods: CatalogMethod[] | undefined }) => {
  const compareVersions = useCompareVersions();
  const set = useEvaluationSet(detail.evaluationSet?.id);
  const head = ids.map((id) => `${id === base ? "현재" : "선택"} ${label(id, versions)}`);
  const version = (id: string) => versions.find((item) => item.id === id);
  const method = (id: string) => methods?.find((item) => modelKeyOf(item) === version(id)?.modelKey);
  const info: [string, (id: string) => ReactNode][] = [
    ["모델", (id) => methodName(methods, version(id)?.modelKey ?? null)],
    ["버전 이름", (id) => version(id)?.displayName ?? DASH],
    ["생성", (id) => stampText(version(id)?.createdAt)],
    ["학습 기간", (id) => periodText(version(id)?.trainingSelection.trainingPeriod ?? null)],
    ["입력 변수", (id) => (version(id)?.modelSummary?.featureCount == null ? "없음" : `${numberText(version(id)!.modelSummary!.featureCount!)}개`)],
    ["학습 파라미터", (id) => parameterSummary(method(id), version(id)?.modelSummary?.parameters)],
    ["판정선", (id) => thresholdSummary(version(id)?.modelSummary?.thresholdValue)],
  ];
  const ml = (id: string) => measuredItem(detail, id)?.categoryResults?.ml;
  const cost = (id: string) => measuredItem(detail, id)?.evaluationEnvelope?.execution_cost.metrics?.itemP95Ms?.value;
  const metrics: [string, (id: string) => ReactNode][] = [
    ["평가 정책", (id) => policyText(measuredItem(detail, id)?.evaluationPolicy)],
    ["재현율(완료 기준)", (id) => rateText(ml(id)?.completeOnly.recall)],
    ["정밀도(완료 기준)", (id) => rateText(ml(id)?.completeOnly.precision)],
    ["오탐률(완료 기준)", (id) => rateText(ml(id)?.completeOnly.falsePositiveRate)],
    ["판정 실패 행(완료 기준)", (id) => (ml(id) ? `${numberText(ml(id)!.unavailableCount)}행` : DASH)],
    // 평가 전에 뺀 행(11/14~). 예전 결과처럼 어느 버전에도 없으면 행을 그리지 않는다.
    ...(ids.some((id) => excludedText(measuredItem(detail, id)?.counts) !== null)
      ? [["평가 제외 행", (id: string) => excludedText(measuredItem(detail, id)?.counts) ?? DASH] as [string, (id: string) => ReactNode]]
      : []),
    ["처리 시간 p95", (id) => (typeof cost(id) === "number" ? msText(cost(id) as number) : DASH)],
  ];
  const table = (rows: [string, (id: string) => ReactNode][], name: string) => (
    <div className="overflow-x-auto">
      <Table aria-label={name}>
        <TableHeader><TableRow><TableHead>항목</TableHead>{head.map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{rows.map(([rowLabel, read]) => <TableRow key={rowLabel}><TableCell>{rowLabel}</TableCell><Changed values={ids.map(read)} /></TableRow>)}</TableBody>
      </Table>
    </div>
  );
  return (
    <div className="grid gap-4">
      <p className="text-sm">
        평가 세트 {set.data?.displayName ?? DASH} · {comparisonKey(detail).slice(0, 8)} · {ruleConditionText(detail.ruleSet?.revision)}
        {base ? " · 바뀐 칸 강조" : " · 같은 틀의 운영 모델 없음(추가 운영)"}
      </p>
      <h3 className="text-sm font-semibold">{ML_TERM} 정보</h3>
      {table(info, `${ML_TERM} 정보`)}
      <h3 className="text-sm font-semibold">혼동행렬</h3>
      <div className="grid gap-4 lg:grid-cols-2">
        {ids.map((id) => { const item = measuredItem(detail, id); return item ? <MatrixCard key={id} item={item} context={{ versions: compareVersions.data, set: set.data }} showReplace={false} /> : null; })}
      </div>
      <h3 className="text-sm font-semibold">지표</h3>
      {table(metrics, "지표")}
    </div>
  );
};

/**
 * 학습 평가 수치(버전 응답 `latestEvaluation`의 key-tick 수). 요청에 쓰는 평가(`applicationEligibility.evaluationId`)와 같은 평가일 때만 보이고,
 * 다르면(더 뒤의 다른 평가가 있음) 그 평가의 수치를 응답에서 얻을 수 없어 —로 둔다.
 */
const gateEvaluation = (version: ModelVersion | undefined) =>
  version?.latestEvaluation && version.latestEvaluation.evaluationId === version.applicationEligibility?.evaluationId ? version.latestEvaluation : null;
const minutesOf = (value: number | null | undefined) => (typeof value === "number" ? trendText.minutesValue(value) : DASH);
/**
 * 모델 교체 2단계(시계열): 비교 평가 대신 학습 평가 확인. 같은 자리의 운영 모델이 있으면 나란히(바뀐 칸 강조), 비어 있으면 선택 버전만.
 * 비교 지표(재현율·혼동행렬)는 없다 — 비교 평가를 서버가 받지 않기 때문.
 */
const TrendReview = ({ ids, base, versions, methods }: { ids: string[]; base: string | null; versions: ModelVersion[]; methods: CatalogMethod[] | undefined }) => {
  const version = (id: string) => versions.find((item) => item.id === id);
  const head = ids.map((id) => `${id === base ? "현재" : "선택"} ${label(id, versions)}`);
  const rows: [string, (id: string) => ReactNode][] = [
    ["모델", (id) => methodName(methods, version(id)?.modelKey ?? null)],
    ["생성", (id) => stampText(version(id)?.createdAt)],
    ["학습 기간", (id) => periodText(version(id)?.trainingSelection.trainingPeriod ?? null)],
    [trendText.windowLookback, (id) => { const w = version(id) ? versionWindowOf(version(id)!) : null; return w?.lookbackMinutes == null ? DASH : trendText.lookbackOption(w.lookbackMinutes); }],
    [trendText.keyCountColumn, (id) => { const w = version(id) ? versionWindowOf(version(id)!) : null; return w?.keyCount == null ? DASH : trendText.keyCountValue(w.keyCount); }],
    ["판정선", (id) => thresholdSummary(version(id)?.modelSummary?.thresholdValue)],
    [trendText.evalScored, (id) => minutesOf(gateEvaluation(version(id))?.scoredCount)],
    [trendText.evalUnavailable, (id) => minutesOf(gateEvaluation(version(id))?.unavailableCount)],
  ];
  return (
    <div className="grid gap-4" data-trend-review>
      <p className="text-sm">{trendText.replaceTrendNote}{base ? "" : " · 같은 틀의 운영 모델 없음(추가 운영)"}</p>
      <div className="overflow-x-auto">
        <Table aria-label={trendText.replaceTrendReview}>
          <TableHeader><TableRow><TableHead>항목</TableHead>{head.map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow></TableHeader>
          <TableBody>
            {rows.map(([rowLabel, read]) => <TableRow key={rowLabel}><TableCell>{rowLabel}</TableCell><Changed values={ids.map(read)} /></TableRow>)}
          </TableBody>
        </Table>
      </div>
    </div>
  );
};

const Approve = ({ disabled, onRequest, back, approveText = "모델 차이와 평가 결과를 확인했고 교체를 승인합니다" }: { disabled: boolean; onRequest: () => void; back: ReactNode; approveText?: string }) => {
  const [checked, setChecked] = useState(false);
  return (
    <>
      <div className="flex items-start gap-2">
        <Checkbox id="replace-approve" checked={checked} onCheckedChange={(value) => setChecked(value === true)} />
        <Label htmlFor="replace-approve">{approveText}</Label>
      </div>
      <p className="text-sm">실패하면 기존 모델을 유지합니다.</p>
      <div className="flex justify-between gap-2" data-actions>
        {back}
        <Button disabled={disabled || !checked} onClick={onRequest}>모델 교체</Button>
      </div>
    </>
  );
};

/**
 * 모델 교체(전체 페이지 3단계, 와이어프레임 cmd-replace): 1 버전 선택 → 2 비교 확인 → 3 승인·요청. 같은 틀(자리)의 운영 모델을 교체하고
 * (알고리즘이 달라도) 그 틀이 비어 있으면 추가 운영한다(model-version.md "두 틀 — 활성 집합 규칙" 절). 룰은 바뀌지 않는다. 선택은 화면 초안(새로고침하면 1단계), 승인은 단계를 떠나면 다시 확인한다.
 */
export const ReplacePage = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { value: step, hrefFor } = useUrlStep(workStepCount.replace);
  const state = useOperationalState();
  const versions = useVersions("all");
  const capabilities = useCapabilities();
  const comparisons = useRecentComparisons();
  const stored = useDraftStore((store) => store.drafts[paths.detectionReplace]?.value as ReplaceDraft | undefined);
  // 넘겨받은 선택(추천 수락·'이 모델로 교체')은 초안에 들어가기 전 렌더에서도 그대로 쓴다. 그래야 데이터가 캐시에 있을 때
  // 첫 렌더의 단계 상한이 1로 계산돼 주소가 1단계로 되돌아가지 않는다.
  const incoming = location.state as Incoming | null;
  const incomingTarget = incoming?.acceptedRecommendation?.targetVersionId ?? incoming?.targetVersionId ?? null;
  const draft: ReplaceDraft = incomingTarget ? { target: incomingTarget, accepted: incoming?.acceptedRecommendation ?? null } : (stored ?? EMPTY);
  const [banner, setBanner] = useState<ActiveSetBanner | null>(null);
  const [stale, setStale] = useState(false);
  const [busy, setBusy] = useState(false);
  const methods = capabilities.data?.methodCatalog.methods;
  const frames = capabilities.data?.methodCatalog.frames;
  const setDraft = (next: ReplaceDraft) => useDraftStore.getState().edit(paths.detectionReplace, next, { leaveFree: true });

  // 넘겨받은 선택(추천 수락·평가 상세 '이 모델로 교체')은 진입 때 한 번 초안에 넣는다.
  useEffect(() => {
    if (!incomingTarget) return;
    setDraft({ target: incomingTarget, accepted: incoming?.acceptedRecommendation ?? null });
    navigate(location.pathname + location.search, { replace: true, state: incoming?.returnTo ? { returnTo: incoming.returnTo } : null });
  }, [incoming, incomingTarget, navigate, location.pathname, location.search]);
  // 떠날 때 선택을 지운다(재진입 시 다시 고른다).
  useEffect(() => () => useDraftStore.getState().discard(paths.detectionReplace), []);

  const active = state.data?.activeModelSet.models ?? [];
  const items = versions.items;
  const target = items.find((version) => version.id === draft.target) ?? null;
  // 같은 틀의 운영 모델 = 교체 대상(알고리즘이 달라도). 틀은 카탈로그로 정하므로 카탈로그를 읽기 전·틀을 모르는 버전은 고를 수 없다.
  const slotOf = (version: ModelVersion) => {
    const frame = frameOfModelKey(methods, version.modelKey);
    return frame ? (active.find((model) => activeSlotOf(model) === frame) ?? null) : null;
  };
  const targetUsable = target !== null && eligible(target) && frameOfModelKey(methods, target.modelKey) !== null;
  const base = target ? (slotOf(target)?.configVersionId ?? null) : null;
  // 시계열 버전은 비교 평가가 없다(서버가 접수에서 거절, model-version.md "시계열 모델" 절). 2단계 = 학습 평가 확인.
  const trendTarget = targetUsable && frameOfModelKey(methods, target!.modelKey) === "trend";
  const steps = trendTarget ? [STEPS[0], trendText.replaceTrendReview, STEPS[2]] : STEPS;
  const evidence = targetUsable && !trendTarget ? evidenceFor(comparisons.data, base, target!.id) : null;
  // 시계열 버전은 비교 추천이 없어 추천 수락을 싣지 않는다(apply·replace만).
  const accepted = !trendTarget && draft.accepted && draft.accepted.targetVersionId === draft.target ? draft.accepted : null;
  const acceptedRec = accepted ? comparisons.data?.flatMap((detail) => detail.replacementRecommendations ?? []).find((rec) => rec.comparisonJobId === accepted.comparisonJobId && rec.modelKey === accepted.modelKey) : undefined;
  const acceptedRun = accepted ? comparisons.data?.find((detail) => detail.jobId === accepted.comparisonJobId) : undefined;
  const evaluationId = accepted ? (acceptedRec?.targetEvaluationId ?? null) : (target?.applicationEligibility?.evaluationId ?? null);
  const maxStep = !targetUsable ? 1 : evidence || trendTarget ? 3 : 2;
  const ready = !state.isPending && !versions.first.isPending && !comparisons.isPending;

  // 앞 단계가 끝나지 않은 단계 주소는 가까운 유효 단계로(navigation.md). 조회가 끝난 뒤에만 판단한다.
  useEffect(() => {
    if (ready && !incomingTarget && step > maxStep) navigate({ pathname: location.pathname, search: withSearchParam(location.search, "step", String(maxStep)) }, { replace: true, state: location.state });
  }, [ready, incomingTarget, step, maxStep, navigate, location.pathname, location.search, location.state]);

  const submit = async () => {
    if (!target || !state.data || !evaluationId) return;
    setBusy(true);
    setStale(false);
    setBanner(null);
    try {
      const result = await requestReplace(target.id, { evaluationId, expectedRevision: state.data.activeModelSet.revision, baseline: base, acceptedRecommendation: accepted });
      // 먼저 떠난다(선택 초안은 화면을 떠날 때 지운다). 초안을 먼저 지우면 단계 정규화가 이 화면 주소로 되돌린다.
      navigate(paths.detectionOperations, { state: { activeSetBanner: changedBanner(result, active) } satisfies OperationsState });
      await Promise.all(ACTIVE_SET_QUERIES.map((name) => queryClient.invalidateQueries({ queryKey: [name] })));
    } catch (error) {
      if (error instanceof HttpError && error.code === "accepted_recommendation_stale") setStale(true);
      else setBanner(failedBanner("replace", error, active, frames));
      await Promise.all(ACTIVE_SET_QUERIES.map((name) => queryClient.invalidateQueries({ queryKey: [name] })));
    } finally {
      setBusy(false);
    }
  };

  // 자리(틀) 표시. 운영 변화: 같은 틀에 운영 모델이 있으면 교체, 없으면 추가 운영.
  const frameLabelOf = (modelKey: string | null) => {
    const frame = frameOfModelKey(methods, modelKey);
    return frame ? frameName(frame, frames) : methods ? frameText.unknownFrame : DASH;
  };
  const recall = (id: string) => {
    const detail = comparisons.data?.find((item) => measuredItem(item, id));
    const ml = detail && measuredItem(detail, id)?.categoryResults?.ml;
    return detail && ml ? <Badge>{comparisonKey(detail).slice(0, 8)} · {rateText(ml.completeOnly.recall)}</Badge> : DASH;
  };
  const targetExcluded = target && evidence ? excludedText(measuredItem(evidence, target.id)?.counts) : null;
  const activeText = active.length ? active.map((model) => `${label(model.configVersionId, items, active)} · ${methodName(methods, model.modelKey)}`).join(", ") : "없음";

  return (
    <div className="grid gap-6">
      <ScreenTitle>모델 교체</ScreenTitle>
      <StepLinks steps={steps} step={step} maxStep={maxStep} hrefFor={hrefFor} />
      {accepted && <Alert role="status"><AlertDescription>모델 교체 추천 수락 · {(acceptedRun?.comparisonId ?? accepted.comparisonJobId).slice(0, 8)} 추천 {label(accepted.targetVersionId, items)}</AlertDescription></Alert>}
      {stale && (
        <Alert variant="destructive" role="alert" data-banner="stale">
          <AlertDescription>교체 거절 · 400 accepted_recommendation_stale · 운영 모델이 바뀌어 더 이상 유효하지 않은 추천입니다. 새 비교 평가를 실행하세요.</AlertDescription>
        </Alert>
      )}
      {banner && <ActiveSetBannerView banner={banner} />}
      {state.isError && <ErrorState title={`운영 상태 조회 실패 · ${errorCode(state.error)}`} onRetry={() => void state.refetch()} retryLabel="다시 조회" />}

      {step === 1 && (
        <SectionCard title="교체할 모델 버전">
          <p className="text-sm">현재 운영: <strong className="font-semibold">{state.data ? activeText : DASH}</strong></p>
          {versions.first.isPending && <LoadingState>버전 조회 중…</LoadingState>}
          {versions.first.isError && <ErrorState title={`버전 조회 실패 · ${errorCode(versions.first.error)}`} onRetry={() => void versions.first.refetch()} retryLabel="다시 조회" />}
          {versions.first.data && items.length === 0 && <EmptyState>학습된 버전이 없습니다.</EmptyState>}
          {items.length > 0 && (
            <RadioGroup value={draft.target ?? ""} onValueChange={(value) => setDraft({ target: value, accepted: draft.accepted })} aria-label="교체할 모델 버전">
              <div className="max-h-96 overflow-auto" tabIndex={0}>
                <Table>
                  <TableHeader><TableRow>{["선택", "버전", frameText.slot, "모델", "운영 변화", "최근 평가", "재현율(완료 기준)"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow></TableHeader>
                  <TableBody>
                    {items.map((version) => {
                      const ok = eligible(version) && frameOfModelKey(methods, version.modelKey) !== null;
                      const slot = slotOf(version)?.configVersionId;
                      return (
                        <TableRow key={version.id} className={cn(!ok && "text-muted-foreground", version.id === draft.target && "bg-accent")} data-version={version.id}
                          title={ok ? undefined : (version.applicationEligibility?.reason ?? (version.active ? undefined : version.executable ? undefined : "not_executable"))}>
                          <TableCell><RadioGroupItem value={version.id} disabled={!ok} aria-label={`${versionLabel(version)} 선택`} /></TableCell>
                          <TableCell>{versionLabel(version)}</TableCell>
                          <TableCell data-frame={frameOfModelKey(methods, version.modelKey) ?? "unknown"}>{frameLabelOf(version.modelKey)}</TableCell>
                          <TableCell>{methodName(methods, version.modelKey)}</TableCell>
                          <TableCell>{version.active ? <Badge variant="success">운영 중</Badge> : slot ? `${label(slot, items, active)} → ${versionLabel(version)}` : "추가 운영"}</TableCell>
                          <TableCell>{version.latestEvaluation ? <Badge variant="success">평가 완료 · {stampText(version.latestEvaluation.completedAt)}</Badge> : <Badge>평가 전</Badge>}</TableCell>
                          <TableCell>{recall(version.id)}</TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            </RadioGroup>
          )}
          {versions.cursor && <div><Button size="sm" variant="outline" disabled={versions.loading} onClick={() => void versions.loadMore()}>더 보기</Button></div>}
          <div className="flex justify-end">
            {targetUsable ? <Button asChild><Link to={hrefFor(2)}>{trendTarget ? `다음 · ${trendText.replaceTrendReview}` : "다음 · 비교 확인"}</Link></Button> : <Button disabled>다음 · 비교 확인</Button>}
          </div>
        </SectionCard>
      )}

      {step === 2 && trendTarget && target && (
        <SectionCard title={trendText.replaceTrendReview}>
          <TrendReview ids={base ? [base, target.id] : [target.id]} base={base} versions={items} methods={methods} />
          <div className="flex justify-between">
            <Button asChild variant="outline"><Link to={hrefFor(1)}>이전</Link></Button>
            <Button asChild><Link to={hrefFor(3)}>다음 · 승인·요청</Link></Button>
          </div>
        </SectionCard>
      )}
      {step === 2 && !trendTarget && (
        <SectionCard title="비교 확인">
          {!targetUsable && <p className="text-sm">버전을 먼저 선택해 주세요. <Link className="text-link underline-offset-2 hover:underline" to={hrefFor(1)}>버전 선택</Link></p>}
          {targetUsable && comparisons.isPending && <LoadingState>비교 결과 조회 중…</LoadingState>}
          {targetUsable && comparisons.isError && (
            <ErrorState
              title={comparisons.error instanceof HttpError && (comparisons.error.status === 404 || comparisons.error.status === 503) ? `비교 결과 미연결 · ${errorCode(comparisons.error)}` : `비교 결과 조회 실패 · ${errorCode(comparisons.error)}`}
              onRetry={() => void comparisons.refetch()} retryLabel="다시 조회"
            />
          )}
          {targetUsable && comparisons.data && !evidence && (
            <Alert role="status">
              <AlertDescription>
                <p>현재 운영 모델과 같은 평가 세트로 비교한 결과가 없습니다. <Link className="text-link underline-offset-2 hover:underline" to={`${paths.detectionEvaluations}?step=1`} state={{ compareVersionId: target?.id }}>+ 새 비교 평가</Link></p>
              </AlertDescription>
            </Alert>
          )}
          {evidence && target && <Evidence detail={evidence} ids={base ? [base, target.id] : [target.id]} base={base} versions={items} methods={methods} />}
          <div className="flex justify-between">
            <Button asChild variant="outline"><Link to={hrefFor(1)}>이전</Link></Button>
            {evidence ? <Button asChild><Link to={hrefFor(3)}>다음 · 승인·요청</Link></Button> : <Button disabled>다음 · 승인·요청</Button>}
          </div>
        </SectionCard>
      )}

      {step === 3 && target && (evidence || trendTarget) && (
        <SectionCard title="승인·요청">
          <DescriptionList
            items={[
              { label: "현재 운영 모델", value: base ? label(base, items, active) : "없음 · 추가 운영" },
              { label: "교체할 버전", value: versionLabel(target) },
              { label: "평가 근거", value: evidence ? `${comparisonKey(evidence).slice(0, 8)} · ${ruleConditionText(evidence.ruleSet?.revision)}` : evaluationId ? trendText.replaceTrendEvidenceValue(evaluationId) : DASH },
              { label: "추천 수락", value: accepted ? `${(acceptedRun?.comparisonId ?? accepted.comparisonJobId).slice(0, 8)} 추천 ${label(accepted.targetVersionId, items)}` : "없음 · 직접 선택" },
              { label: "룰", value: state.data ? `바뀌지 않음 · 운영 룰 버전 ${state.data.ruleSet.revision}` : DASH },
              // 교체 버튼 근처에 평가 근거의 평가 제외 행을 보인다(예전 결과는 줄 없음).
              ...(targetExcluded === null ? [] : [{ label: "평가 제외 행", value: targetExcluded }]),
            ]}
          />
          {!evaluationId && <p className="text-sm text-destructive-text">운영 적용 평가 없음 · {target.applicationEligibility?.reason ?? DASH}</p>}
          <Approve key={`${target.id}:${accepted?.comparisonJobId ?? ""}`} disabled={busy || !evaluationId || !state.data} onRequest={() => void submit()}
            back={<Button asChild variant="outline"><Link to={hrefFor(2)}>이전</Link></Button>}
            approveText={trendTarget ? trendText.replaceTrendApprove : undefined} />
        </SectionCard>
      )}
    </div>
  );
};
