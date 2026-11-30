import { useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { paths } from "@/app/routes";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { methodName, versionLabel } from "@/features/detection/models/VersionList";
import type { CatalogFrames, CatalogMethod } from "@/features/detection/models/modelsApi";
import { HARD_TERM, SOFT_TERM, errorCode, softCondition } from "@/features/detection/rules/ruleDraft";
import type { RuleSetState, SoftRuleField } from "@/features/detection/rules/ruleSetApi";
import { DASH, msText, numberText, percentText, stampText } from "@/features/operations/format";
import { frameName, frameOfModelKey, frameText, frameTrainable, methodsOfFrame, modelFrames, notTrainableReason, type ModelFrame } from "@/features/detection/models/modelFrames";
import { CAUSE_LABELS, hoursText, methodBadge, trendMethodBadge, undecided } from "./methodStatus";
import { trendText } from "@/features/trend/trendLabels";
import type { ActiveModel, MethodPeriod, MethodStatus, MethodStatusReport, OperationalState } from "./operationsApi";
import { useMethodStatus } from "./useOperations";
import { detectionSections, sectionReturnTo } from "../detectionToc";

const ML_TERM = "머신러닝 모델";
const PERIODS: { id: MethodPeriod; label: string }[] = [{ id: "1h", label: "최근 1시간" }, { id: "24h", label: "최근 24시간" }];
const STAT_HEAD = ["상태", "실행", "성공", "미판정", "이상 탐지", "미판정 사유 상위", "기한 초과", "마지막 실행", "완료 시각(시도 시작 기준) p95"];

const criteriaText = (waitMs: number) =>
  `상태 예시 기준: 미판정 2% 이상 주의, 10% 이상 점검 필요 · 실행 없음은 점검 필요(새로 적용한 규칙·모델은 적용 뒤 ${hoursText(waitMs)}까지 첫 실행 대기)`;
/**
 * 판정 없이 실패 내역(와이어프레임 '작업 실패 n · 룰 세트 읽기 실패 n'). 오류 코드 없음(job_failed)은 작업 실패, rule_set_* 코드는 룰 세트 읽기 실패로 묶고
 * 그 밖의 코드는 코드 그대로 뒤에 붙인다.
 */
const noVerdictText = (byCode: { code: string; count: number }[]) => {
  const sum = (match: (code: string) => boolean) => byCode.filter((item) => match(item.code)).reduce((total, item) => total + item.count, 0);
  const job = (code: string) => code === "job_failed";
  const ruleSet = (code: string) => code.startsWith("rule_set_");
  const rest = byCode.filter((item) => !job(item.code) && !ruleSet(item.code)).map((item) => ` · ${item.code} ${numberText(item.count)}`).join("");
  return `작업 실패 ${numberText(sum(job))} · 룰 세트 읽기 실패 ${numberText(sum(ruleSet))}${rest}`;
};
const ratio = (count: number, runs: number) => `${numberText(count)} (${percentText(runs ? count / runs : 0)})`;

/** 상태 배지 + 실행 수치 칸(와이어프레임 statCells). 실행 0이면 수치 칸은 비운다. */
const StatCells = ({ method, report, now }: { method: MethodStatus | undefined; report: MethodStatusReport; now: number }) => {
  if (!method) return <TableCell colSpan={STAT_HEAD.length}>{DASH}</TableCell>;
  // 시계열 모델 항목(서버 frame='trend')은 판정 실패 비율만 본다(사용자 11/30).
  const badge = (method.frame === "trend" ? trendMethodBadge : methodBadge)(method, report.firstRunWaitMs, now);
  const cells: ReactNode[] = method.runs === 0
    ? ["0", DASH, DASH, DASH, DASH, DASH, DASH, DASH]
    : [
      numberText(method.runs), ratio(method.succeeded, method.runs), ratio(undecided(method), method.runs), ratio(method.anomalous, method.runs),
      method.causes.length
        ? method.causes.slice(0, 3).map(({ cause, count }, index) => <span key={cause} title={cause} data-cause={cause}>{index ? " · " : ""}{CAUSE_LABELS[cause] ?? cause} {numberText(count)}</span>)
        : DASH,
      numberText(method.timeouts), stampText(method.lastRunAt, true), method.elapsedP95Ms === null ? DASH : msText(method.elapsedP95Ms),
    ];
  return (
    <>
      <TableCell>
        <span className="flex flex-wrap items-center gap-1.5" title={criteriaText(report.firstRunWaitMs)} data-status={badge.label}>
          <Badge variant={badge.tone}>{badge.label}</Badge>
          {badge.why && <span className="text-xs text-muted-foreground">{badge.why}</span>}
        </span>
      </TableCell>
      {cells.map((cell, index) => <TableCell key={STAT_HEAD[index + 1]} className="whitespace-normal">{cell}</TableCell>)}
    </>
  );
};

type RuleRow = { methodId: string; name: string; condition: string; category: string };
const ruleRows = (rules: RuleSetState, fields: SoftRuleField[]): RuleRow[] => [
  ...rules.hardRules.filter((rule) => rule.enabled).map((rule) => ({ methodId: rule.id, name: rule.displayName, condition: rule.conditionText, category: HARD_TERM })),
  ...rules.softRules.filter((rule) => rule.enabled).map((rule) => ({
    methodId: rule.id, name: rule.name, condition: softCondition(rule, fields.find((field) => field.fieldId === rule.field)), category: SOFT_TERM,
  })),
];

/** 빈 자리 한 줄: `운영 중인 <틀>이 없습니다` + 학습할 수 있는 알고리즘이 없으면 카탈로그 사유 코드 그대로(카탈로그를 읽은 뒤에만 자리를 나눈다). */
const EmptySlotRow = ({ frame, name, methods }: { frame: ModelFrame; name: string; methods: CatalogMethod[] }) => (
  <TableRow data-frame={frame} data-empty-slot={frame}>
    <TableHead scope="row" className="h-auto font-normal">
      <span className="grid gap-0.5"><strong className="font-semibold">{name}</strong><span className="text-muted-foreground">{frameText.none}</span></span>
    </TableHead>
    <TableCell colSpan={STAT_HEAD.length + 2} className="whitespace-normal text-muted-foreground">
      {frameText.emptySlot(name)}
      {!frameTrainable(methods) && ` · ${frameText.noTrainable}(${methods.length ? methods.map((method) => `${method.displayName} ${notTrainableReason(method)}`).join(", ") : frameText.noAlgorithm})`}
    </TableCell>
  </TableRow>
);

/**
 * 요약 상자 하나(사용자 11/30: 줄글 요약을 이름 + 값의 작은 둥근 상자로 나눔). 이름(작게·흐리게) 위, 값(섹션 제목 크기) 아래, 덧붙일 말은 그 아래 작게.
 * 새 색·글자 크기 없이 기존 테두리·토큰만 쓴다.
 */
const SummaryBox = ({ name, value, note, wide = false, ...data }: { name: ReactNode; value: ReactNode; note?: ReactNode; wide?: boolean } & { [key: `data-${string}`]: string | boolean }) => (
  <div className={cn("grid content-start gap-0.5 rounded-lg border px-3 py-2", wide && "col-span-2")} {...data}>
    <dt className="text-xs text-muted-foreground">{name}</dt>
    <dd className="text-section-title tabular-nums">{value}</dd>
    {note && <dd className="text-xs text-muted-foreground">{note}</dd>}
  </div>
);

/** 카드 안 구역(제목 줄 + 본문). 구역 사이는 구분선(Separator)으로 나눈다. */
const Part = ({ title, action, children }: { title: string; action?: ReactNode; children?: ReactNode }) => (
  <section className="grid gap-3" aria-label={title}>
    <div className="flex min-h-7 flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {action}
    </div>
    {children}
  </section>
);

const NameCell = ({ name, note }: { name: ReactNode; note: string }) => (
  <TableCell className="whitespace-normal"><span className="grid"><span>{name}</span><span className="text-xs text-muted-foreground">{note}</span></span></TableCell>
);

/** 운영 버전 상태(사용자 9.6 운영 버전 overview): 지금 운영 중인 룰·모델과 방법별 작동 상태. 판정 정책은 보이지 않는다. */
export const OperationsOverview = ({ state, rules, fields, methods, frames, onRetire, replaceAction, notice }: {
  state: OperationalState;
  rules: RuleSetState;
  fields: SoftRuleField[];
  methods: CatalogMethod[] | undefined;
  /** 카탈로그 틀 이름(`frames.<frame>.displayName`). */
  frames?: CatalogFrames;
  onRetire: (model: ActiveModel) => void;
  /** `현재 운영 머신러닝 모델` 구역 제목 줄 오른쪽 명령(모델 교체, 사용자 11/30). */
  replaceAction?: ReactNode;
  /** 카드 안 맨 위 안내(운영 상태·룰 다시 읽기 실패: 이전 값을 보이는 동안에도 실패와 [다시 조회]를 보인다). */
  notice?: ReactNode;
}) => {
  const location = useLocation();
  const [period, setPeriod] = useState<MethodPeriod>("1h");
  const status = useMethodStatus(period);
  const report = status.data;
  const now = Date.now();
  const label = PERIODS.find((item) => item.id === period)!.label;
  const statOf = (methodId: string, modelVersionId: string | null = null) =>
    report?.methods.find((item) => item.methodId === methodId && (item.modelVersionId ?? null) === modelVersionId);
  const rows = ruleRows(rules, fields);
  const models = state.activeModelSet.models;
  // 틀 2자리(행 단위 → 시계열) + 틀을 모르는 운영 모델(카탈로그에 없는 키)은 맨 아래 `틀 미확인`.
  const frameOf = (model: ActiveModel) => frameOfModelKey(methods, model.modelKey);
  // 카탈로그를 아직 못 읽었으면 자리를 나누지 않는다(빈 자리를 사실처럼 보이지 않게).
  const slots: { frame: ModelFrame | null; models: ActiveModel[] }[] = methods
    ? [...modelFrames.map((frame) => ({ frame, models: models.filter((model) => frameOf(model) === frame) })), { frame: null, models: models.filter((model) => !frameOf(model)) }]
    : [{ frame: null, models }];
  return (
    <SectionCard
      id={detectionSections.operationsStatus.id}
      title={detectionSections.operationsStatus.label}
      action={(
        <div role="group" aria-label="상태 기간" className="flex gap-1">
          {PERIODS.map((item) => (
            <Button key={item.id} size="sm" variant={period === item.id ? "default" : "outline"} aria-pressed={period === item.id} onClick={() => setPeriod(item.id)}>{item.label}</Button>
          ))}
        </div>
      )}
    >
      {/* 4칸(휴대폰 폭 2칸): 덧붙임이 긴 룰 버전·판정 없이 실패는 2칸 — 1줄 = 룰 버전·이상 규칙·이상 징후 규칙, 2줄 = 운영 모델·판정·판정 없이 실패 */}
      {notice}
      <dl className="grid grid-cols-2 gap-2 md:grid-cols-4" aria-label="운영 버전 요약">
        <SummaryBox
          wide
          data-summary="rule-version"
          name="룰 버전"
          value={rules.revision}
          note={<>마지막 변경 {stampText(rules.savedAt)} · {rules.savedBy.displayName} · <Link className="text-link underline-offset-2 hover:underline" to={paths.detectionRules}>룰 설정으로 이동</Link></>}
        />
        <SummaryBox data-summary="hard" name={HARD_TERM} value={`${rules.counts.hardEnabled}/${rules.counts.hardTotal} 켜짐`} />
        <SummaryBox data-summary="soft" name={SOFT_TERM} value={`${rules.counts.softEnabled}/${rules.counts.softTotal} 켜짐`} />
        <SummaryBox data-summary="models" name={`운영 ${ML_TERM}`} value={`${models.length}개`} />
        {report && (
          <SummaryBox
            data-summary="decisions"
            name={`${label} 판정`}
            value={`${numberText(report.decisionCount)}건`}
            note={report.legacyDecisionCount > 0 ? `옛 형식 판정 ${numberText(report.legacyDecisionCount)}건은 방법별 집계 밖` : undefined}
          />
        )}
        {report && (
          <SummaryBox
            wide
            data-no-verdict
            name="판정 없이 실패"
            value={`${numberText(report.failedWithoutDecision.count)}건`}
            note={`${label} · ${noVerdictText(report.failedWithoutDecision.byCode)} · 방법별 집계와 별도`}
          />
        )}
      </dl>
      {status.isPending && <LoadingState>작동 상태 조회 중…</LoadingState>}
      {status.isError && <ErrorState title={`작동 상태 조회 실패 · ${errorCode(status.error)}`} onRetry={() => void status.refetch()} retryLabel="다시 조회" />}
      {report && (
        <>
          <Separator />
          <Part title="현재 운영 룰">
            <div className="overflow-x-auto">
              <Table aria-label="룰 작동 상태">
                <TableCaption>켜진 규칙만 · {label}</TableCaption>
                <TableHeader><TableRow>{["규칙", "대분류", ...STAT_HEAD].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow key={row.methodId} data-method={row.methodId}>
                      <NameCell name={row.name} note={row.condition} />
                      <TableCell>{row.category}</TableCell>
                      <StatCells method={statOf(row.methodId)} report={report} now={now} />
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </Part>
        </>
      )}
      <Separator />
      {/* 모델 교체 명령은 작동 상태 조회와 상관없이 늘 이 구역 제목 줄에 있다(조회 중·실패여도 누를 수 있던 이전 동작 유지). */}
      <Part title={`현재 운영 ${ML_TERM}`} action={replaceAction}>
        {report && (
          <>
            <div className="overflow-x-auto">
              <Table aria-label="모델 작동 상태">
                <TableCaption>{frameText.slotCaption} · {label}</TableCaption>
                <TableHeader><TableRow>{[frameText.slotModel, "버전", ...STAT_HEAD, "운영"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow></TableHeader>
                <TableBody>
                  {slots.map(({ frame, models: inSlot }) => (inSlot.length ? inSlot.map((model) => {
                    const stat = statOf(`ml:${model.modelKey}`, model.configVersionId);
                    // 시계열 모델: 서버가 시계열 판정 표에서 센 항목(frame='trend')만 보인다. 그 값이 없는 예전 서버 응답(행 판정에서만 세어 늘 실행 0)은
                    // "점검 필요"를 잘못 보이지 않게 상태·집계 칸을 비운다(—).
                    const trendRow = frame === "trend" || model.frame === "trend";
                    const shownStat = trendRow && stat?.frame !== "trend" ? undefined : stat;
                    return (
                      <TableRow key={model.configVersionId} data-method={`ml:${model.modelKey}`} data-frame={frame ?? "unknown"}>
                        <TableHead scope="row" className="h-auto font-normal">
                          <span className="grid gap-0.5">
                            {frame ? <strong className="font-semibold">{frameName(frame, frames)}</strong> : <span className="text-muted-foreground">{methods ? frameText.unknownFrame : DASH}</span>}
                            <span>{methodName(methods, model.modelKey)}</span>
                          </span>
                        </TableHead>
                        <NameCell
                          name={<Link className="text-link underline-offset-2 hover:underline" to={paths.detectionModel(model.configVersionId)} state={{ returnTo: sectionReturnTo(location, detectionSections.operationsStatus) }}>{versionLabel({ id: model.configVersionId, displayName: model.displayName })}</Link>}
                          note={`적용 ${stampText(stat?.enabledSince)}`}
                        />
                        <StatCells method={shownStat} report={report} now={now} />
                        <TableCell><Button size="sm" variant="outline" onClick={() => onRetire(model)}>운영에서 제외</Button></TableCell>
                      </TableRow>
                    );
                  }) : frame ? [<EmptySlotRow key={frame} frame={frame} name={frameName(frame, frames)} methods={methodsOfFrame(methods, frame)} />] : []))}
                </TableBody>
              </Table>
            </div>
            {!models.length && <p className="text-sm text-muted-foreground" data-no-model>운영 중인 {ML_TERM}이 없습니다. 룰만으로 판정합니다.</p>}
            {/* 상태 기준 설명: 두 표의 상태 열에 공통이라 마지막 표 바로 아래에 작게. */}
            <p className="text-xs text-muted-foreground" data-status-criteria>{criteriaText(report.firstRunWaitMs)} · 판단하지 않은 경우(예: 종료 시각 없음)는 성공으로 셉니다
              {report.methods.some((method) => method.frame === "trend") && <span data-trend-criteria> · {trendText.statusCriteria}</span>}</p>
          </>
        )}
      </Part>
    </SectionCard>
  );
};
