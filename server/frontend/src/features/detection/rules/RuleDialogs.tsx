import { useEffect, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Modal } from "@/components/ui/Modal";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { ErrorState } from "@/components/ui/feedback";
import { useAccountQuery } from "@/lib/query";
import { cn } from "@/lib/utils";
import { DASH, stampText } from "@/features/operations/format";
import { labelOf } from "@/features/detection/evaluations/evaluationFormat";
import { useCompareVersions, useSnapshots } from "@/features/detection/evaluations/useEvaluations";
import { jobInProgress, jobStatusBadge } from "@/features/detection/jobs/jobFormat";
import { readJob } from "@/features/detection/jobs/jobsApi";
import {
  HARD_TERM, SOFT_TERM, TREND_EPISODES_TERM, TREND_RUN_TERM, TREND_TERM, changeLine, errorCode, numberLabel, operatorLabels, severityLabels, severities,
  trendConditionText, trendFeatureText, trendThresholdValid, type DraftSoftRule, type DraftTrendRule,
} from "./ruleDraft";
import {
  startTrendReference, type RuleSetChange, type RuleSetWarning, type Severity, type SoftRuleField, type SoftRuleOperator, type TrendRecommendation,
  type TrendRuleCatalog,
} from "./ruleSetApi";

export const ConfirmDialog = ({
  title, message, actionText, destructive = false, onCancel, onConfirm,
}: {
  title: string; message: ReactNode; actionText: string; destructive?: boolean; onCancel: () => void; onConfirm: () => void;
}) => (
  <Dialog open onOpenChange={(open) => { if (!open) onCancel(); }}>
    <DialogContent showCloseButton={false} className="sm:max-w-sm">
      <DialogTitle>{title}</DialogTitle>
      <DialogDescription>{message}</DialogDescription>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button variant={destructive ? "destructive" : "default"} onClick={onConfirm}>{actionText}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
);

export type PendingSave = {
  title: string;
  lead: string;
  actionText: string;
  changes: RuleSetChange[];
  /** 저장은 허용하는 서버 경고(rule-set.md v3.6 `warnings[]`). 문장은 서버 값 그대로. */
  warnings?: RuleSetWarning[];
  /** 이번 저장으로 꺼진 채 남는 이상 규칙 이름(새로 끄지 않아도 강조, rule-set.md). */
  alreadyOff: string[];
  run: (confirmHardRuleDisable: boolean) => void;
};

/** 확인창 본문: 변경 목록(꺼지는 이상 규칙 강조)·확인 체크·적용 시점·명령. */
export const RuleSaveBody = ({ pending, onCancel }: { pending: PendingSave; onCancel: () => void }) => {
  const [checked, setChecked] = useState(false);
  const hardOff = pending.changes.filter((change) => change.type === "hard_disabled").length;
  return (
    <>
      <ul className="grid gap-1 text-sm" data-rule-change-list>
        {pending.changes.map((change, index) => {
          const off = change.type === "hard_disabled";
          return (
            <li key={`${change.type}:${change.id ?? index}`} data-kind={change.type} className={cn(off && "font-medium text-destructive-text")}>
              {changeLine(change)}{off ? " · 명백한 이상을 놓칠 수 있습니다" : ""}
            </li>
          );
        })}
        {pending.alreadyOff.map((name) => (
          <li key={name} data-kind="hard_off" className="font-medium text-destructive-text">
            {HARD_TERM} 꺼짐 · {name} · 명백한 이상을 놓칠 수 있습니다
          </li>
        ))}
      </ul>
      {(pending.warnings ?? []).length > 0 && (
        <ul className="grid gap-1 text-sm text-warning-text" data-rule-warnings>
          {pending.warnings!.map((warning, index) => (
            <li key={`${warning.code}:${warning.ruleId ?? warning.clientRef ?? index}`} data-warning={warning.code}>경고 · {warning.message}</li>
          ))}
        </ul>
      )}
      {hardOff > 0 && (
        <div className="flex items-start gap-2">
          <Checkbox id="rule-save-confirm" checked={checked} onCheckedChange={(value) => setChecked(value === true)} />
          <Label htmlFor="rule-save-confirm">꺼지는 {HARD_TERM} {hardOff}개를 확인했고 이대로 적용합니다</Label>
        </div>
      )}
      <p className="text-sm">저장 이후 새 판정부터 적용됩니다.</p>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button disabled={hardOff > 0 && !checked} onClick={() => pending.run(hardOff > 0)}>{pending.actionText}</Button>
      </DialogFooter>
    </>
  );
};

export const RuleSaveDialog = ({ pending, onCancel }: { pending: PendingSave; onCancel: () => void }) => (
  <Dialog open onOpenChange={(open) => { if (!open) onCancel(); }}>
    <DialogContent className="sm:max-w-lg">
      <DialogHeader>
        <DialogTitle>{pending.title}</DialogTitle>
        <DialogDescription>{pending.lead}</DialogDescription>
      </DialogHeader>
      <RuleSaveBody pending={pending} onCancel={onCancel} />
    </DialogContent>
  </Dialog>
);

type NewRule = Pick<DraftSoftRule, "name" | "field" | "operator" | "threshold" | "severity">;
export type NewTrendRule = Pick<DraftTrendRule, "name" | "threshold" | "severity" | "referenceId" | "lookbackMinutes">;
/** 대상 필드 선택지 중 창 변화 규칙(등록 필드 id와 겹치지 않는 값). */
const TREND_OPTION = "__trend_robust_z__";

const episodesText = (value: number | null | undefined) => (value === null || value === undefined ? DASH : numberLabel(Math.round(value * 10) / 10));
const zText = (value: number) => Math.round(value * 100) / 100;
/** 판정선 입력칸 초기값: 소수 둘째 자리 올림(반올림으로 판정선이 낮아져 경보가 예산보다 많아지지 않게). 부동소수 오차(3.71 × 100 = 371.00000000000006)는 빼고 올린다. */
const zCeil = (value: number) => Math.ceil(value * 100 - 1e-9) / 100;

/** 기준 학습 결과의 판정선 추천: 추천 판정선(없으면 "추천값 없음")과 p95·p99를 나란히, 각각 하루 경보 묶음(튜닝 / 검증). */
export const TrendRecommendationView = ({ recommendation }: { recommendation: TrendRecommendation }) => (
  <ul className="grid gap-1 text-sm" data-trend-recommendation>
    <li data-trend-recommended>
      {recommendation.threshold === null
        ? "추천값 없음"
        : <>{trendConditionText(zText(recommendation.threshold))} · {TREND_EPISODES_TERM} {episodesText(recommendation.tuning.episodesPerDay)} / {episodesText(recommendation.heldOut.episodesPerDay)}</>}
    </li>
    {recommendation.percentiles.map((item) => (
      <li key={item.name} data-trend-percentile={item.name} className="text-muted-foreground">
        {item.name} · {item.value === null ? DASH : trendConditionText(zText(item.value))} · {TREND_EPISODES_TERM} {episodesText(item.tuningEpisodesPerDay)} / {episodesText(item.heldOutEpisodesPerDay)}
      </li>
    ))}
    {typeof recommendation.saturation?.ticksAtClip === "number" && (
      <li data-trend-saturation>z 상한(10) 닿은 창 {numberLabel(recommendation.saturation.ticksAtClip)}개</li>
    )}
  </ul>
);

type TrendJobResult = { referenceId?: unknown; lookbackMinutes?: unknown; recommendation?: TrendRecommendation };

/** 창 변화 규칙 입력: 기준 저장 데이터셋·창 길이·하루 경보 묶음 → 기준 학습 실행(Trainer 작업) → 추천을 보고 판정선·위험도를 정한다. */
const TrendRuleFields = ({ catalog, name, onAdd, onCancel }: { catalog: TrendRuleCatalog; name: string; onAdd: (rule: NewTrendRule) => void; onCancel: () => void }) => {
  const snapshots = useSnapshots();
  const versions = useCompareVersions();
  const budgetRange = catalog.parameterSchema.properties.alertBudgetPerDay;
  const [snapshotId, setSnapshotId] = useState("");
  const [lookback, setLookback] = useState(catalog.defaultLookbackMinutes);
  const [budget, setBudget] = useState(String(budgetRange.default));
  const [jobId, setJobId] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [threshold, setThreshold] = useState("");
  const [severity, setSeverity] = useState<Severity>("warning");
  const [invalid, setInvalid] = useState(false);
  const job = useAccountQuery({
    name: "trend-reference-job", params: [jobId], adminOnly: true, staleTime: 0, enabled: jobId !== null,
    read: (signal) => readJob(jobId!, signal), isRunning: (value) => jobInProgress(value?.status),
  });
  const selected = snapshotId || snapshots.data?.[0]?.id || "";
  const result = job.data?.status === "succeeded" ? (job.data.resultSummary as TrendJobResult | null) : null;
  const referenceId = typeof result?.referenceId === "string" ? result.referenceId : null;
  const recommendation = result?.recommendation ?? null;
  useEffect(() => {
    if (recommendation && recommendation.threshold !== null) setThreshold((current) => current || String(zCeil(recommendation.threshold!)));
  }, [recommendation]);
  const budgetValid = Number.isInteger(Number(budget)) && Number(budget) >= budgetRange.minimum && Number(budget) <= budgetRange.maximum;
  const run = async () => {
    setStarting(true);
    setStartError(null);
    try {
      const started = await startTrendReference({ snapshotId: selected, lookbackMinutes: lookback, alertBudgetPerDay: Number(budget) });
      setJobId(started.id);
    } catch (error) {
      setStartError(errorCode(error));
    } finally {
      setStarting(false);
    }
  };
  const add = () => {
    if (!name.trim() || !referenceId || !trendThresholdValid(threshold)) {
      setInvalid(true);
      return;
    }
    onAdd({ name: name.trim(), threshold: threshold.trim(), severity, referenceId, lookbackMinutes: typeof result?.lookbackMinutes === "number" ? result.lookbackMinutes : lookback });
  };
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="grid gap-2 sm:col-span-2">
          <Label htmlFor="trend-rule-snapshot">기준 저장 데이터셋</Label>
          <NativeSelect id="trend-rule-snapshot" value={selected} disabled={!snapshots.data?.length || jobId !== null} onChange={(event) => setSnapshotId(event.target.value)}>
            {snapshots.data?.map((item) => (
              <NativeSelectOption key={item.id} value={item.id}>
                {item.configVersionIds.map((id) => labelOf(versions.data, id)).join(", ")} 학습 데이터 ({stampText(item.from)} ~ {stampText(item.until)})
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        <div className="grid gap-2">
          <Label htmlFor="trend-rule-lookback">{trendFeatureText(lookback)}</Label>
          <NativeSelect id="trend-rule-lookback" value={lookback} disabled={jobId !== null} onChange={(event) => setLookback(Number(event.target.value))}>
            {catalog.lookbackMinutes.map((minutes) => <NativeSelectOption key={minutes} value={minutes}>{trendFeatureText(minutes)}</NativeSelectOption>)}
          </NativeSelect>
        </div>
        <div className="grid gap-2">
          <Label htmlFor="trend-rule-budget">하루 경보 묶음 수</Label>
          <Input id="trend-rule-budget" type="number" min={budgetRange.minimum} max={budgetRange.maximum} step={1} value={budget} disabled={jobId !== null}
            aria-invalid={!budgetValid} onChange={(event) => setBudget(event.target.value)} />
        </div>
      </div>
      {snapshots.isError && <ErrorState title={`저장 데이터셋 조회 실패 · ${errorCode(snapshots.error)}`} onRetry={() => void snapshots.refetch()} retryLabel="다시 조회" />}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={!selected || !budgetValid || starting || jobId !== null} onClick={() => void run()}>{TREND_RUN_TERM}</Button>
        {job.data && <Badge variant={jobStatusBadge(job.data).variant}>{jobStatusBadge(job.data).label}</Badge>}
      </div>
      {startError && <ErrorState title={`${TREND_RUN_TERM} 실패 · ${startError}`} />}
      {job.isError && <ErrorState title={`${TREND_RUN_TERM} 실패 · ${errorCode(job.error)}`} onRetry={() => void job.refetch()} retryLabel="다시 조회" />}
      {job.data?.status === "failed" && <ErrorState title={`${TREND_RUN_TERM} 실패 · ${job.data.errorCode ?? "job_failed"}`} />}
      {recommendation && <TrendRecommendationView recommendation={recommendation} />}
      {referenceId && (
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="grid gap-2">
            <Label htmlFor="trend-rule-threshold">임계값 <span className="text-muted-foreground">최대 |z|</span></Label>
            <Input id="trend-rule-threshold" type="number" step="any" min={0} max={10} value={threshold} onChange={(event) => setThreshold(event.target.value)} />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="trend-rule-severity">위험도</Label>
            <NativeSelect id="trend-rule-severity" value={severity} onChange={(event) => setSeverity(event.target.value as Severity)}>
              {severities.map((item) => <NativeSelectOption key={item} value={item}>{severityLabels[item]}</NativeSelectOption>)}
            </NativeSelect>
          </div>
        </div>
      )}
      {invalid && <p role="alert" className="text-sm text-destructive-text">규칙 이름과 임계값(0보다 크고 10 이하인 숫자)을 입력해 주세요.</p>}
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button disabled={!referenceId} onClick={add}>추가</Button>
      </DialogFooter>
    </>
  );
};

/** 이상 징후 규칙 추가 입력(와이어프레임 ruleAddDialog). 추가는 초안에만 들어가고 저장해야 운영에 반영된다. 대상 필드 선택지 끝에 창 변화 규칙이 있다. */
export const RuleAddBody = ({ fields, trendCatalog = null, onAdd, onAddTrend, onCancel }: {
  fields: SoftRuleField[]; trendCatalog?: TrendRuleCatalog | null; onAdd: (rule: NewRule) => void; onAddTrend?: (rule: NewTrendRule) => void; onCancel: () => void;
}) => {
  const [field, setField] = useState(fields[0]?.fieldId ?? (trendCatalog ? TREND_OPTION : ""));
  const [name, setName] = useState("");
  const [operator, setOperator] = useState<SoftRuleOperator>("gt");
  const [threshold, setThreshold] = useState("");
  const [severity, setSeverity] = useState<Severity>("warning");
  const [invalid, setInvalid] = useState(false);
  const selected = fields.find((item) => item.fieldId === field);
  const trend = field === TREND_OPTION && trendCatalog !== null && onAddTrend !== undefined;
  const add = () => {
    if (!name.trim() || threshold.trim() === "" || !Number.isFinite(Number(threshold))) {
      setInvalid(true);
      return;
    }
    onAdd({ name: name.trim(), field, operator, threshold: threshold.trim(), severity });
  };
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="grid gap-2">
          <Label htmlFor="rule-add-field">대상 필드</Label>
          <NativeSelect id="rule-add-field" value={field} onChange={(event) => setField(event.target.value)}>
            {fields.map((item) => (
              <NativeSelectOption key={item.fieldId} value={item.fieldId}>{item.displayName} · {item.fieldId}</NativeSelectOption>
            ))}
            {trendCatalog && onAddTrend && <NativeSelectOption value={TREND_OPTION}>{TREND_TERM}</NativeSelectOption>}
          </NativeSelect>
        </div>
        <div className="grid gap-2">
          <Label htmlFor="rule-add-name">규칙 이름</Label>
          <Input id="rule-add-name" maxLength={120} value={name} onChange={(event) => setName(event.target.value)} />
        </div>
      </div>
      {trend ? <TrendRuleFields key={field} catalog={trendCatalog!} name={name} onAdd={onAddTrend!} onCancel={onCancel} /> : (
      <>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="grid gap-2">
          <Label htmlFor="rule-add-operator">조건</Label>
          <NativeSelect id="rule-add-operator" value={operator} onChange={(event) => setOperator(event.target.value as SoftRuleOperator)}>
            {(selected?.operators ?? []).map((item) => <NativeSelectOption key={item} value={item}>{operatorLabels[item]}</NativeSelectOption>)}
          </NativeSelect>
        </div>
        <div className="grid gap-2">
          <Label htmlFor="rule-add-threshold">임계값 <span className="text-muted-foreground">{selected?.unit}</span></Label>
          <Input id="rule-add-threshold" type="number" step="any" value={threshold} onChange={(event) => setThreshold(event.target.value)} />
        </div>
        <div className="grid gap-2">
          <Label htmlFor="rule-add-severity">위험도</Label>
          <NativeSelect id="rule-add-severity" value={severity} onChange={(event) => setSeverity(event.target.value as Severity)}>
            {severities.map((item) => <NativeSelectOption key={item} value={item}>{severityLabels[item]}</NativeSelectOption>)}
          </NativeSelect>
        </div>
      </div>
      <p className="text-sm text-muted-foreground">대상 필드는 추가한 뒤 바꿀 수 없습니다.</p>
      {invalid && <p role="alert" className="text-sm text-destructive-text">규칙 이름과 임계값(숫자)을 입력해 주세요.</p>}
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>돌아가기</Button>
        <Button onClick={add}>추가</Button>
      </DialogFooter>
      </>
      )}
    </>
  );
};

export const RuleAddDialog = ({ fields, trendCatalog = null, onAdd, onAddTrend, onCancel }: {
  fields: SoftRuleField[]; trendCatalog?: TrendRuleCatalog | null; onAdd: (rule: NewRule) => void; onAddTrend?: (rule: NewTrendRule) => void; onCancel: () => void;
}) => (
  <Modal isOpen onOpenChange={(open) => { if (!open) onCancel(); }} title={`${SOFT_TERM} 추가`}>
    <RuleAddBody fields={fields} trendCatalog={trendCatalog} onAdd={onAdd} onAddTrend={onAddTrend} onCancel={onCancel} />
  </Modal>
);
