import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ScreenTitle } from "@/components/layout/PageHeader";
import { SectionCard } from "@/components/layout/SectionCard";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { paths } from "@/app/routes";
import { RecommendationBlock, RecommendationUnconnected } from "@/features/detection/evaluations/RecommendationBlock";
import { comparisonKey, type ComparisonDetail, type Recommendation } from "@/features/detection/evaluations/evaluationsApi";
import { ruleConditionText } from "@/features/detection/evaluations/evaluationFormat";
import { useCompareVersions } from "@/features/detection/evaluations/useEvaluations";
import { VERSIONS_QUERY, useCapabilities } from "@/features/detection/models/useModels";
import { errorCode } from "@/features/detection/rules/ruleDraft";
import { useRuleSet, useSoftRuleFields } from "@/features/detection/rules/useRuleSet";
import { HttpError } from "@/services/api/client";
import type { DetectionReturnState } from "../DetectionLayout";
import { ActiveHistoryCard, RestoreDialog, RetireDialog, restoreCandidates } from "../operations/ActiveSetDialogs";
import { ActiveSetBannerView, changedBanner, failedBanner, type ActiveSetBanner } from "../operations/activeSetResult";
import { OperationsOverview } from "../operations/OperationsOverview";
import { requestRestore, requestRetire, type ActiveHistoryItem, type ActiveModel } from "../operations/operationsApi";
import { ACTIVE_HISTORY_QUERY, METHOD_STATUS_QUERY, OPERATIONAL_STATE_QUERY, useActiveHistory, useOperationalState, useRecentComparisons } from "../operations/useOperations";
import { detectionSections, sectionReturnTo } from "../detectionToc";

/** 운영 모델이 바뀐 뒤 다시 읽을 조회(운영 상태·작동 상태·이력·모델 버전 운영 표시). */
export const ACTIVE_SET_QUERIES = [OPERATIONAL_STATE_QUERY, METHOD_STATUS_QUERY, ACTIVE_HISTORY_QUERY, VERSIONS_QUERY, "model-version", "recent-comparisons"];
export type OperationsState = DetectionReturnState & { activeSetBanner?: ActiveSetBanner };

/**
 * 교체 추천 카드(와이어프레임 opsRec): modelKey마다 가장 최근 완료 비교 평가의 추천 원소 중 분류가 `recommend_replace`인 것만(사용자 11/15).
 * 현재 유지·근거 부족·해당 없음은 보이지 않는다(그때는 카드 없음). 비교 평가 조회가 연결되지 않았거나 최근 결과가 모두 추천 계산 전이면 미연결로 보인다.
 * 자리·모양(사용자 11/30): 화면 맨 위(첫 카드 위)의 알림 패널(RecommendationBlock panel). 늘 있는 영역이 아니라 보일 것이 있을 때만 생긴다 —
 * 조회 중에는 아무것도 그리지 않고(자리 없음), 조회 실패는 지금처럼 오류 표시(다시 조회)로 보인다.
 */
const Recommendations = () => {
  const recent = useRecentComparisons();
  const versions = useCompareVersions();
  if (recent.isPending) return null;
  if (recent.isError) {
    const unconnected = recent.error instanceof HttpError && (recent.error.status === 404 || recent.error.status === 503);
    // 미연결(404·503)은 실패가 아니라 연결 전 상태라 추천 패널의 회색 모양(다시 조회 유지), 그 밖의 실패만 오류 표시.
    if (unconnected) return <RecommendationUnconnected panel reason={errorCode(recent.error)} onRetry={() => void recent.refetch()} />;
    return <ErrorState title={`모델 교체 추천 조회 실패 · ${errorCode(recent.error)}`} onRetry={() => void recent.refetch()} retryLabel="다시 조회" />;
  }
  // 최신순 비교에서 modelKey마다 처음 나온 원소(= 그 종류의 가장 최근 추천 계산 결과).
  const latest = new Map<string, { rec: Recommendation; detail: ComparisonDetail }>();
  for (const detail of recent.data ?? []) for (const rec of detail.replacementRecommendations ?? []) if (!latest.has(rec.modelKey)) latest.set(rec.modelKey, { rec, detail });
  if (!latest.size) {
    // 최근 완료 비교가 추천을 만들지 않았으면(추천 계산 전 결과 `not_implemented_v1`) 미연결로 보인다. 비교가 없으면 아무것도 없다.
    const reason = recent.data?.find((detail) => !detail.replacementRecommendations && detail.replacementRecommendationsReason)?.replacementRecommendationsReason;
    return reason ? <RecommendationUnconnected panel reason={reason} /> : null;
  }
  const shown = [...latest.values()].filter(({ rec }) => rec.decision === "recommend_replace");
  if (!shown.length) return null;
  return (
    <div className="grid gap-2" data-rec-panels="">
      {shown.map(({ rec, detail }) => <RecommendationBlock key={rec.modelKey} rec={rec} versions={versions.data} where={`${comparisonKey(detail).slice(0, 8)} · ${ruleConditionText(detail.ruleSet?.revision)}`} panel />)}
    </div>
  );
};

/**
 * 탐지 설정 › 운영 설정(사용자 9.6 운영 버전 overview): 지금 운영 중인 룰·모델과 방법별 작동 상태. 명령은 다루는 자리에(사용자 11/30):
 * 모델 교체·운영에서 제외 = 운영 버전 상태의 현재 운영 머신러닝 모델 구역, 복원 = 모델 교체 이력 카드 제목 줄.
 * 모델 변경은 활성 모델 집합 API(model-version.md)로 바로 적용된다. 룰은 룰 설정에서 바꾼다. 판정 정책은 보이지 않는다(Q-M10).
 */
export const OperationsSettingsPage = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const state = useOperationalState();
  const rules = useRuleSet();
  const fields = useSoftRuleFields();
  const capabilities = useCapabilities();
  const history = useActiveHistory(state.data?.activeModelSet.revision);
  const passed = (location.state as OperationsState | null)?.activeSetBanner ?? null;
  // 결과 안내 자리(사용자 11/30): 모델 교체에서 넘겨받음·운영에서 제외 = 화면 맨 위, 복원 = 누른 자리인 모델 교체 이력 카드 바로 위.
  const [banner, setBanner] = useState<{ banner: ActiveSetBanner; at: "top" | "history" } | null>(passed ? { banner: passed, at: "top" } : null);
  const [retiring, setRetiring] = useState<ActiveModel | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [busy, setBusy] = useState(false);
  const methods = capabilities.data?.methodCatalog.methods;
  const frames = capabilities.data?.methodCatalog.frames;
  // 하위 화면 뒤로가기는 들어온 영역으로: 모델 교체(운영 버전 상태 카드의 현재 운영 머신러닝 모델 구역) → 운영 버전 상태, 작업 목록 → 작업
  const replaceState = { returnTo: sectionReturnTo(location, detectionSections.operationsStatus) } satisfies DetectionReturnState;
  const jobsState = { returnTo: sectionReturnTo(location, detectionSections.operationsJobs) } satisfies DetectionReturnState;

  // 넘겨받은 안내는 한 번만 보인다(새로고침·뒤로 가기에서 다시 뜨지 않게 주소 state를 비운다).
  useEffect(() => {
    if (passed) navigate(location.pathname + location.search, { replace: true, state: null });
  }, [passed, navigate, location.pathname, location.search]);

  const refresh = () => Promise.all(ACTIVE_SET_QUERIES.map((name) => queryClient.invalidateQueries({ queryKey: [name] })));
  const run = async (operation: "retire" | "restore", call: (revision: number) => ReturnType<typeof requestRetire>) => {
    const current = state.data!.activeModelSet;
    setBusy(true);
    try {
      setBanner({ banner: changedBanner(await call(current.revision), current.models), at: operation === "restore" ? "history" : "top" });
    } catch (error) {
      setBanner({ banner: failedBanner(operation, error, current.models, frames), at: operation === "restore" ? "history" : "top" });
    } finally {
      setBusy(false);
      setRetiring(null);
      setRestoring(false);
      await refresh();
    }
  };
  const retire = (model: ActiveModel) => run("retire", (revision) => requestRetire(model.configVersionId, revision));
  const restore = (item: ActiveHistoryItem) => run("restore", (revision) => requestRestore(item.revision, revision, true));

  const replaceButton = <Button asChild size="sm"><Link to={paths.detectionReplace} state={replaceState}>모델 교체</Link></Button>;
  const loading = state.isPending || rules.isPending;
  const failed = state.isError ? `운영 상태 조회 실패 · ${errorCode(state.error)}` : rules.isError ? `현재 운영 룰 조회 실패 · ${errorCode(rules.error)}` : null;
  // 조회 실패는 이전 값이 남아 있어도(제외·복원 뒤 다시 읽기 실패, 다시 들어왔을 때 실패) 늘 보인다 — 데이터가 있으면 운영 버전 상태 카드 안 맨 위.
  const failure = failed && <ErrorState title={failed} onRetry={() => { void state.refetch(); void rules.refetch(); }} retryLabel="다시 조회" />;
  return (
    <div className="grid gap-6">
      <ScreenTitle>운영 설정</ScreenTitle>
      {/* 맨 위 순서: 결과 안내(모델 교체에서 넘겨받음·운영에서 제외) → 모델 교체 추천 패널 → 첫 카드. 간격은 화면 공통(gap-6). */}
      {banner?.at === "top" && <ActiveSetBannerView banner={banner.banner} />}
      <Recommendations />
      {state.data && rules.data ? (
        <OperationsOverview
          state={state.data} rules={rules.data} fields={fields.data ?? []} methods={methods} frames={frames} onRetire={setRetiring}
          replaceAction={replaceButton}
          notice={failure}
        />
      ) : (
        // 운영 상태·룰을 아직 못 읽었거나 실패: 같은 카드 자리에 조회 중·실패를 보이고, 모델 교체는 카드 제목 줄에서 계속 누를 수 있다(이전처럼 늘 보임).
        <SectionCard id={detectionSections.operationsStatus.id} title={detectionSections.operationsStatus.label} action={replaceButton}>
          {loading && <LoadingState>운영 상태 조회 중…</LoadingState>}
          {failure}
        </SectionCard>
      )}
      {banner?.at === "history" && <ActiveSetBannerView banner={banner.banner} />}
      <ActiveHistoryCard
        history={history} methods={methods}
        action={<Button size="sm" variant="outline" disabled={!state.data || !history.first.data} onClick={() => setRestoring(true)}>복원</Button>}
      />
      <div role="separator" aria-label="운영과 별도로 실행" className="flex items-center gap-3 text-xs text-muted-foreground">
        <span aria-hidden="true" className="h-px flex-1 bg-border" />운영과 별도로 실행<span aria-hidden="true" className="h-px flex-1 bg-border" />
      </div>
      <SectionCard id={detectionSections.operationsJobs.id} title={detectionSections.operationsJobs.label} description="학습·평가·비교 평가·AI 규칙 추천·규칙 추천 작업의 진행과 실패 사유"
        action={<Button asChild size="sm" variant="outline"><Link to={paths.detectionJobs} state={jobsState}>작업 목록</Link></Button>} />
      {retiring && state.data && (
        <RetireDialog model={retiring} methods={methods} last={state.data.activeModelSet.models.length === 1} busy={busy}
          onCancel={() => setRetiring(null)} onConfirm={() => void retire(retiring)} />
      )}
      {restoring && state.data && (
        <RestoreDialog candidates={restoreCandidates(history.items, state.data.activeModelSet)} current={state.data.activeModelSet.models} methods={methods} busy={busy}
          onCancel={() => setRestoring(false)} onConfirm={(item) => void restore(item)} />
      )}
    </div>
  );
};
