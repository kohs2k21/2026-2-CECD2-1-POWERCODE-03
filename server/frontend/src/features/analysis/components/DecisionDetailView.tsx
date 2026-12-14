import { useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { paths } from "@/app/routes";
import { IconArrowLeft } from "@tabler/icons-react";
import { DescriptionList } from "@/components/layout/DescriptionList";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { DetectionReturnState } from "@/features/detection/DetectionLayout";
import { detectionSections, sectionPath } from "@/features/detection/detectionToc";
import { ProtocolExplanationCard } from "@/features/detection/rules/protocols/ProtocolExplanationCard";
import { EXPLAIN_ALERT_BUTTON, alertRequest, hasProtocolReview } from "@/features/detection/rules/protocols/protocolExplanation";
import { ProtocolStageReviewCard } from "@/features/detection/rules/protocols/ProtocolStageReviewCard";
import { readProtocolReviewV2 } from "@/features/detection/rules/protocols/protocolReview";
import { useAuthSession } from "@/services/auth/AuthSessionProvider";
import { analysisErrorTitle, type DecisionDetail, type DecisionFlow, type EvidenceSummary, type InterimHistory } from "../data/analysisApi";
import { evidenceGroupOf, evidenceGroups, readEvidence, readEvidenceV4, type EvidenceV3, type EvidenceV4 } from "../data/evidence";
import { useDecisionFeedback, useEvidencePolish, useMarkRead } from "../data/useAnalysis";
import {
  DASH,
  RELATION_HELD,
  UNAVAILABLE,
  adminLinkLabels,
  completenessText,
  evidenceGroupLabels,
  legacyRuleLabel,
  methodLabels,
  resultCodeLabel,
  resultText,
  resultVariant,
  riskLevelLabels,
  riskLevelVariant,
  ruleResultLabels,
  runLabels,
  stageLabels,
  stampText,
  workflowLabels,
} from "../labels";
import { riskLevelIconTone, riskLevelIcons } from "../icons";
import { DecisionDiagnostics } from "./DecisionDiagnostics";
import { DecisionTimeline, mergeTimeline, recordEntries, timelineEntries } from "./DecisionTimeline";
import { EvidenceSummaryCard } from "./EvidenceSummaryCard";
import { useEvidenceSummaryOpen } from "../hooks/useTextStream";
import { FeedbackEditDialog, WorkflowActions } from "./DecisionWorkflow";
import { labelOfModelKey, type ModelLabel } from "@/features/detection/models/modelFrames";
import { MethodResults } from "./MethodResults";
import { ProcessFlowCard } from "./ProcessFlowCard";
import { DecisionTrendCard } from "@/features/trend/DecisionTrendCard";

const severityLabels: Record<string, string> = { critical: "위험", warning: "주의", info: "참고" };
const run = (status: string | null) => (status ? (runLabels[status] ?? status) : DASH);

const inputText = (evidence: EvidenceV3) => {
  if (evidence.demo) return `과거 데이터 재생 데모${evidence.demo.runKey ? ` · ${evidence.demo.runKey}` : ""}`;
  if (!evidence.input) return UNAVAILABLE;
  const mode = evidence.input.mode === "csv" ? "CSV 재생" : evidence.input.mode === "api" ? "API 수집" : UNAVAILABLE;
  return `${mode} · ${evidence.input.configurationScope === "input-validation" ? "선택한 후보 구성으로 검증" : "운영 구성"}`;
};
/** 방법 ID 목록 → 표시 이름(ID는 툴팁). */
const methodsNode = (ids: string[], models: readonly ModelLabel[]): ReactNode => {
  const names = methodLabels(ids, models);
  return names.length ? <span title={ids.join(", ")}>{names.join(", ")}</span> : null;
};
/**
 * 위험도(와이어프레임 dFields 위험도): 서버가 저장된 v4 composite.risk로 정한 단계만 보인다(재계산 없음).
 * 이상이 아니면 `— · 이상일 때만 표시`, 단계 없음 = 위험도 미정(v3 이상 포함, U6). 결정 근거·단계 없는 근거는 방법 표시 이름(ID는 툴팁).
 */
const riskNode = (detail: DecisionDetail, v4: EvidenceV4 | null): ReactNode => {
  if (detail.riskStatus !== "rated" && detail.riskStatus !== "unrated") return `${DASH} · 이상일 때만 표시`;
  const head = detail.riskStatus === "rated" && detail.riskLevel ? riskLevelLabels[detail.riskLevel] : "위험도 미정";
  const by = detail.riskStatus === "rated" ? methodsNode(v4?.risk?.determinedBy ?? [], detail.mlModels) : null;
  const unrated = methodsNode(v4?.risk?.unratedMethods ?? [], detail.mlModels);
  return (
    <>
      {head}
      {by && <> · 결정 근거 {by}</>}
      {unrated && <> · 단계 없는 근거 {unrated}</>}
    </>
  );
};
/** 판정 코드: 결과 코드 이름표(`상태 F 실패`), 원래 코드는 툴팁. 이름표가 없는 코드는 원래 코드 그대로. */
const decisionCodeNode = (code: string): ReactNode => {
  const name = resultCodeLabel(code);
  return name === code ? code : <span title={code}>{name}</span>;
};
/**
 * 판정 결과 + 근거 구분(와이어프레임 `이상 · 근거 이상 규칙`): v4 basisMethods의 근거 구분 이름(내장 이상 규칙·관계 규칙·정상 프로토콜·이상 징후 규칙·머신러닝 모델).
 * relationNotes 수집 미완료 보류가 있으면 결과와 관계없이 ` · 관계 확인 보류`를 붙인다(relation-rules.md 5절 — 종합 정상과 함께 보이게).
 */
const resultNode = (detail: DecisionDetail, v4: EvidenceV4 | null) => {
  const basis = new Set((v4?.basisMethods ?? []).flatMap((id) => evidenceGroupOf(id) ?? []));
  const groups = evidenceGroups.filter((group) => basis.has(group));
  const head = detail.signal === "yes" && groups.length ? `${resultText(detail)} · 근거 ${groups.map((g) => evidenceGroupLabels[g]).join(", ")}` : resultText(detail);
  return v4?.relationNotes.some((note) => note.result === "held") ? `${head} · ${RELATION_HELD}` : head;
};

/**
 * 관리자 링크(와이어프레임 dAdminLinks, 판정 요약 아래): 룰 설정의 변경 기록 영역 + v4 ML 방법에 기록된 모델 버전마다 그 버전 상세.
 * 모델 버전 상세는 판정 상세 주소를 returnTo로 넘겨 탐지 설정 뒤로가기가 이 판정으로 돌아온다(룰 설정은 메뉴 첫 화면이라 뒤로가기 줄이 없다).
 * 관련 평가는 판정 데이터에 평가 ID가 없어 링크를 두지 않는다(추정 금지).
 */
const AdminLinks = ({ v4, models }: { v4: EvidenceV4 | null; models: readonly ModelLabel[] }) => {
  const location = useLocation();
  const state: DetectionReturnState = { returnTo: location.pathname + location.search };
  const versionIds = [...new Set((v4?.methodResults ?? []).flatMap((m) => (m.category === "ml" && m.modelVersionId ? [m.modelVersionId] : [])))];
  // 버전의 모델 이름표: 그 버전을 쓴 ML 방법의 키 → 응답 mlModels(없으면 근거 구분 이름 그대로).
  const labelOf = (id: string) => {
    const methodId = v4?.methodResults.find((m) => m.category === "ml" && m.modelVersionId === id)?.methodId;
    return methodId ? labelOfModelKey(models, methodId.slice(3)) : null;
  };
  return (
    <div className="flex flex-wrap gap-2" data-admin-links="true">
      <Button asChild variant="outline" size="sm">
        <Link to={sectionPath(paths.detectionRules, detectionSections.rulesHistory)}>{adminLinkLabels.ruleHistory}</Link>
      </Button>
      {versionIds.map((id) => (
        <Button key={id} asChild variant="outline" size="sm">
          <Link to={paths.detectionModel(id)} state={state} title={id}>
            {adminLinkLabels.model(id, labelOf(id))}
          </Link>
        </Button>
      ))}
    </div>
  );
};

/**
 * 판정 요약: 와이어프레임 판정 상세 항목(판정 ID·판정 시각·당시 룰 버전·당시 운영 머신러닝 모델·판정 단계·판정 결과·검사 완료·위험도·
 * 입력 출처·업무 분류·거래 ID·프로세스·인터페이스 · 채널·로그 상태 · 응답 코드) 중 저장값이 있는 것만 + 최종 판정의 판정 코드·이상 점수·수행 상태.
 * 처리 시간은 PROCESS 원천 속성이 없어 생략. 판정 기한·정책 k는 보이지 않는다(사용자 9.8·C23).
 */
const SummaryCard = ({ detail, isAdmin }: { detail: DecisionDetail; isAdmin: boolean }) => {
  const evidence = readEvidence(detail.evidence);
  const v4 = readEvidenceV4(detail.evidence);
  const ruleSetRevision = v4?.ruleSetRevision ?? null;
  const config = detail.configuration;
  const final = detail.kind === "final";
  // #100 이전 이벤트 요약 제목의 심각도 아이콘 = 저장된 위험도 단계(단계가 있는 이상만).
  const RiskIcon = detail.riskStatus === "rated" && detail.riskLevel ? riskLevelIcons[detail.riskLevel] : null;
  const items: { label: string; value: ReactNode }[] = [
    { label: "판정 ID", value: detail.decisionId ?? DASH },
    { label: "판정 시각", value: detail.decidedAt ? stampText(detail.decidedAt) : DASH },
  ];
  if (ruleSetRevision !== null) items.push({ label: "당시 룰 버전", value: String(ruleSetRevision) });
  if (config)
    items.push({
      label: "당시 운영 머신러닝 모델",
      // 모델 이름표(mlModels)가 있으면 `행 단위 모델 · Isolation Forest`, 없으면 지금 표시 `<키>(<어댑터>)`.
      value: config.models.length
        ? config.models.map((m) => labelOfModelKey(detail.mlModels, m.modelKey) ?? (m.adapterName ? `${m.modelKey}(${m.adapterName})` : m.modelKey)).join(", ")
        : "없음",
    });
  items.push(
    { label: "판정 단계", value: stageLabels[detail.stage] },
    { label: "판정 결과", value: resultNode(detail, v4) },
    { label: "검사 완료", value: completenessText(detail) },
    { label: "위험도", value: riskNode(detail, v4) },
    { label: "입력 출처", value: final ? inputText(evidence) : UNAVAILABLE },
    { label: "업무 분류", value: workflowLabels[detail.workflow.state] },
    { label: "거래 ID", value: detail.transactionId ?? UNAVAILABLE },
    { label: "프로세스", value: detail.processId ?? UNAVAILABLE },
    { label: "인터페이스 · 채널", value: `${detail.interfaceId ?? DASH} · ${detail.channelId ?? DASH}` },
    {
      label: "로그 상태 · 응답 코드",
      value: `${detail.processStatus ?? DASH} · ${detail.responseCode ?? DASH}${detail.responseCode && detail.responseCodeMessage ? ` (${detail.responseCodeMessage})` : ""}`,
    },
  );
  if (final)
    items.push(
      { label: "판정 코드", value: detail.decisionCode ? decisionCodeNode(detail.decisionCode) : DASH },
      { label: "이상 점수", value: detail.anomalyScore ?? DASH },
      { label: "수행 상태", value: `Rule ${run(detail.ruleStatus)} · ML ${run(detail.mlStatus)}` },
    );
  return (
    <SectionCard
      title="판정 요약"
      icon={RiskIcon && detail.riskLevel ? <RiskIcon className={riskLevelIconTone[detail.riskLevel]} /> : undefined}
      headingLevel={2}
      action={
        <>
          <Badge variant={resultVariant(detail)}>{resultText(detail)}</Badge>
          <Badge variant={detail.stage === "failed" ? "critical" : detail.stage === "final" ? "secondary" : "info"}>
            {stageLabels[detail.stage]}
          </Badge>
          {detail.riskStatus === "rated" && detail.riskLevel && (
            <Badge variant={riskLevelVariant[detail.riskLevel]}>{riskLevelLabels[detail.riskLevel]}</Badge>
          )}
        </>
      }
    >
      <DescriptionList items={items.map((item) => ({ ...item, key: item.label }))} />
      {/* 와이어프레임 dRiskTable: 판정마다 기록된 위험도 단계표 버전(v4 composite.risk.levelTable이 있을 때만) */}
      {v4?.risk?.levelTable && <p className="text-xs text-muted-foreground">위험도 기준 표 {v4.risk.levelTable}</p>}
      {isAdmin && <AdminLinks v4={v4} models={detail.mlModels} />}
    </SectionCard>
  );
};

/**
 * 판정 근거: evidence v4가 있으면 종합 근거·세부 방법별 결과(중간 판정 스냅샷 포함), 없으면 v3 Rule·ML 항목 그대로(최종 판정만).
 * 최종 판정은 미판정 사유(DecisionDiagnostics)를 함께 보인다.
 */
const EvidenceCard = ({ detail }: { detail: DecisionDetail }) => {
  const evidence = readEvidence(detail.evidence);
  const v4 = readEvidenceV4(detail.evidence);
  const rules = evidence.rules.filter((rule) => rule.ruleKey);
  const models = evidence.models.filter((model) => model.modelKey);
  const observedStatus = rules.find((rule) => rule.ruleKey === "process-status")?.observedStatus ?? null;
  return (
    <SectionCard title="판정 근거" headingLevel={2}>
      {detail.kind === "final" && <DecisionDiagnostics decision={detail} />}
      {v4 ? (
        <MethodResults evidence={v4} observedStatus={observedStatus} models={detail.mlModels} />
      ) : (
        <LegacyEvidence rules={rules} models={models} labels={detail.mlModels} />
      )}
    </SectionCard>
  );
};

/** v3 판정 근거(과거 판정): 방법은 표시 이름(상태 규칙 = 이상 규칙, 그 밖의 등록 Rule = 이상 징후 규칙(과거 등록 Rule), U6), Rule 키는 툴팁. */
const LegacyEvidence = ({ rules, models, labels }: { rules: EvidenceV3["rules"]; models: EvidenceV3["models"]; labels: readonly ModelLabel[] }) => (
    <>
      <div className="grid gap-2">
        <h3 className="text-sm font-medium">Rule 판정 근거</h3>
        {rules.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>방법</TableHead>
                <TableHead>버전</TableHead>
                <TableHead>결과</TableHead>
                <TableHead>측정값</TableHead>
                <TableHead>위험도 단계</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rules.map((rule, index) => (
                <TableRow key={`${rule.ruleKey}-${index}`}>
                  <TableHead scope="row" className="h-auto font-normal" title={rule.ruleKey ?? undefined}>
                    {legacyRuleLabel(rule.ruleKey as string)}
                  </TableHead>
                  <TableCell>{rule.version ?? DASH}</TableCell>
                  <TableCell>{rule.result ? ruleResultLabels[rule.result] : DASH}</TableCell>
                  <TableCell>{rule.observedStatus ? `상태 ${rule.observedStatus}` : DASH}</TableCell>
                  <TableCell>{rule.severity ? (severityLabels[rule.severity] ?? rule.severity) : DASH}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <p className="text-sm text-muted-foreground">Rule 판정 근거: {UNAVAILABLE}</p>
        )}
      </div>
      <div className="grid gap-2">
        <h3 className="text-sm font-medium">ML 판정 근거</h3>
        {models.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>모델</TableHead>
                <TableHead>결과</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {models.map((model, index) => (
                <TableRow key={`${model.modelKey}-${index}`}>
                  <TableHead scope="row" className="h-auto font-normal" title={model.modelKey ?? undefined}>
                    {labelOfModelKey(labels, model.modelKey) ?? model.modelKey}
                  </TableHead>
                  <TableCell>{model.anomalous === true ? "이상" : model.anomalous === false ? "정상 확인" : "미판정"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <p className="text-sm text-muted-foreground">ML 판정 근거: {UNAVAILABLE}</p>
        )}
      </div>
    </>
);

type Query<T> = { data: T | undefined; isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown };

/**
 * 근거 요약 카드 + 블록 2 다듬기. 처음에는 [AI 근거 생성 요청] 버튼만, 누르면 다섯 블록이 흘러나오고 다듬기를 요청한다.
 * 이미 본 판정(이 세션에서 눌렀음, 서버 다듬기 상태 pending·done)은 버튼 없이 바로(효과 없음). 다듬은 문단(source=llm)이 오면 문단만 바꿔 보인다.
 */
const EvidenceSummarySection = ({ detail, summary }: { detail: DecisionDetail; summary: EvidenceSummary }) => {
  const { opened, pressed, open } = useEvidenceSummaryOpen(detail.id, detail.polishState);
  const paragraph = useEvidencePolish(detail, pressed);
  return (
    <EvidenceSummaryCard
      detail={detail} summary={summary} paragraph={paragraph} opened={opened} onOpen={open} reveal={pressed} focusOnMount={pressed}
      fill
    />
  );
};

/**
 * 판정 상세 위 묶음(analysis-ui.md 판정 상세 배치). DOM·Tab 순서 = 한 열 순서: 근거 요약 → Process Flow → 프로토콜 설명.
 * 본문 영역 폭(컨테이너 쿼리) ≥ 1200px이면 격자 배치로 Process Flow는 왼쪽 열(3), 근거 요약·프로토콜 설명은 오른쪽 열(2)에 위아래로.
 * 두 열은 같은 높이 — 짧은 쪽이 늘어난다(칸 안 카드가 칸을 채움: Process Flow는 그래프 상자, 근거 요약은 본문, 둘 다 있을 때 늘어나는 오른쪽 칸은 근거 요약).
 * 한 열일 때 열 폭은 본문 폭(minmax(0,1fr)) — 넓은 트리가 열을 넓히지 않는다.
 */
export const detailPairClass = (summaryAndProtocol: boolean) =>
  summaryAndProtocol
    ? "grid grid-cols-[minmax(0,1fr)] gap-4 @min-[1200px]:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] @min-[1200px]:grid-rows-[1fr_auto]"
    : "grid grid-cols-[minmax(0,1fr)] gap-4 @min-[1200px]:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]";
const CELL = "flex min-w-0 flex-col [&>*]:flex-1";
export const detailCellClass = {
  summary: `${CELL} @min-[1200px]:col-start-2 @min-[1200px]:row-start-1`,
  flow: `${CELL} @min-[1200px]:col-start-1 @min-[1200px]:row-start-1`,
  flowTall: `${CELL} @min-[1200px]:col-start-1 @min-[1200px]:row-start-1 @min-[1200px]:row-span-2`,
  protocol: `${CELL} @min-[1200px]:col-start-2 @min-[1200px]:row-start-1`,
  protocolBelow: `${CELL} @min-[1200px]:col-start-2 @min-[1200px]:row-start-2`,
} as const;

export const DecisionDetailView = ({
  id,
  query,
  interims,
  flow,
  backHref,
  backLabel = "목록",
}: {
  id: string;
  query: Query<DecisionDetail>;
  interims: Query<InterimHistory>;
  flow: Query<DecisionFlow>;
  backHref: string;
  /** 돌아가기 이름표: 판정 목록 = "목록", 사건 화면에서 온 경우 = "사건으로", 알림 페이지에서 온 경우 = "알림으로". */
  backLabel?: string;
}) => {
  const detail = query.data;
  const { user } = useAuthSession();
  const isAdmin = user?.userType === "admin";
  // 상세를 열면 요청자 기준 확인 처리(목록의 미확인 표시가 사라짐).
  useMarkRead(detail);
  // 관리자: 저장된 조사·조치 기록을 판정 기록에 읽기 전용으로 합친다(사용자 11/13). 일반 사용자는 읽기 권한이 없어 읽지 않는다.
  const feedback = useDecisionFeedback(detail?.id ?? "", isAdmin);
  // 기록 수정(사용자 11/15, 032): 관리자이면서 최초 작성자인 기록 줄에만 [수정]. 누르면 같은 업무 분류 대화상자를 저장된 값으로 연다.
  const records = feedback.data?.items ?? [];
  const extra = detail && isAdmin ? recordEntries(records, (record) => Boolean(user?.id) && record.actorId === user?.id) : [];
  const [editingId, setEditingId] = useState<string | null>(null);
  // 판정이 바뀌면 수정 대화상자를 닫는다(다른 판정에 갔다가 돌아와도 닫은 대화상자가 다시 열리지 않게). 렌더 중 이전 값 비교로 초기화.
  const [editingFor, setEditingFor] = useState(detail?.id);
  if (editingFor !== detail?.id) {
    setEditingFor(detail?.id);
    setEditingId(null);
  }
  const editing = detail && isAdmin && editingId ? records.find((record) => record.originId === editingId) : undefined;
  return (
    <div className="@container grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <div className="flex min-w-0 items-center gap-2">
          <Button asChild variant="ghost" size="sm">
            <Link to={backHref}>
              <IconArrowLeft aria-hidden="true" />
              {backLabel}
            </Link>
          </Button>
          {/* 휴대폰 폭에서 "판정 상세"가 두 줄로 꺾이지 않게(거래 ID가 말줄임으로 줄어든다). PC 배치는 그대로. */}
          <span className="text-muted-foreground max-md:shrink-0">판정 상세</span>
          <span className="text-muted-foreground" aria-hidden="true">
            /
          </span>
          <strong className="min-w-0 truncate">{detail?.transactionId ?? id}</strong>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {/* 판정이 바뀔 때만 초기화한다(409 뒤 재조회로 상태가 바뀌어도 실패 표시는 남는다, 다음 요청 때 지워짐). */}
          {detail && <WorkflowActions key={detail.id} detail={detail} canRecord={isAdmin} />}
        </div>
      </div>
      {query.isPending && !detail ? (
        <LoadingState />
      ) : !detail ? (
        <ErrorState title={analysisErrorTitle(query.error, "판정 상세")} onRetry={() => void query.refetch()} />
      ) : (
        <>
          {query.isError && (
            <ErrorState title={`${analysisErrorTitle(query.error, "판정 상세")} · 이전 관측값 표시`} onRetry={() => void query.refetch()} />
          )}
          {(() => {
            // AI 판정 근거 요약(서버 evidenceSummary 다섯 블록): 요약이 없는 판정(v3·판정 전)은 카드 없음. 처음에는 제목 줄 [AI 근거 생성 요청] + 빈 상태, 누르면 블록이 흘러나오고 이상 판정은 블록 2 다듬기를 요청한다.
            const summary = detail.evidenceSummary ? <EvidenceSummarySection key={`summary-${detail.id}`} detail={detail} summary={detail.evidenceSummary} /> : null;
            // 프로토콜 알림의 판정(evidence.protocolReview, 알림 목록과 같은 판별) · 관리자 · 최종 판정만(protocol-explanation-job.md 1절 알림 대상): 오른쪽 열 근거 요약 아래.
            const protocol = isAdmin && detail.kind === "final" && detail.decisionId && detail.sourceId && hasProtocolReview(detail.evidence)
              ? <ProtocolExplanationCard key={`protocol-${detail.id}`} request={alertRequest(detail.sourceId, detail.decisionId)} itemLabel="설명" buttonLabel={EXPLAIN_ALERT_BUTTON} />
              : null;
            const flowCard = <ProcessFlowCard key={`flow-${detail.id}`} query={flow} decisionId={detail.id} fill={Boolean(summary || protocol)} />;
            if (!summary && !protocol) return flowCard;
            const both = Boolean(summary && protocol);
            return (
              <div className={detailPairClass(both)} data-detail-pair="">
                {summary && <div className={detailCellClass.summary} data-detail-cell="summary">{summary}</div>}
                <div className={both ? detailCellClass.flowTall : detailCellClass.flow} data-detail-cell="flow">{flowCard}</div>
                {protocol && <div className={both ? detailCellClass.protocolBelow : detailCellClass.protocol} data-detail-cell="protocol">{protocol}</div>}
              </div>
            );
          })()}
          {/* 같은 시간 구간의 시계열 결과(사용자 11/30 안A): Process Flow 묶음 바로 아래 별도 카드. 최종 판정만(그 행의 분이 정해진 뒤). */}
          {detail.kind === "final" && <DecisionTrendCard key={`trend-${detail.id}`} decisionId={detail.id} />}
          <SectionCard title="판정 기록" headingLevel={2}>
            {isAdmin && feedback.isError && (
              <ErrorState title={analysisErrorTitle(feedback.error, "조사·조치 기록")} onRetry={() => void feedback.refetch()} />
            )}
            {interims.isPending && !interims.data ? (
              <LoadingState />
            ) : interims.isError && !interims.data ? (
              <>
                <ErrorState title={analysisErrorTitle(interims.error, "판정 기록")} onRetry={() => void interims.refetch()} />
                <DecisionTimeline entries={mergeTimeline(timelineEntries(detail, undefined), extra)} onEdit={setEditingId} />
              </>
            ) : (
              <DecisionTimeline entries={mergeTimeline(timelineEntries(detail, interims.data), extra)} onEdit={setEditingId} />
            )}
            {editing && detail && (
              <FeedbackEditDialog key={editing.originId} decisionId={detail.id} record={editing} onClose={() => setEditingId(null)} />
            )}
          </SectionCard>
          <SummaryCard detail={detail} isAdmin={isAdmin} />
          {(() => {
            // 프로토콜 구성 확인(analysis-ui.md 12/14): 최종 판정의 protocolReview version 2(알림 목록과 같은 판별) — 판정 요약 아래, user·admin 모두.
            const review = detail.kind === "final" ? readProtocolReviewV2(detail.evidence?.protocolReview) : null;
            return review ? <ProtocolStageReviewCard key={`stage-review-${detail.id}`} review={review} decisionId={detail.decisionId} isAdmin={isAdmin} /> : null;
          })()}
          {(detail.kind === "final" || readEvidenceV4(detail.evidence)) && <EvidenceCard detail={detail} />}
        </>
      )}
    </div>
  );
};
