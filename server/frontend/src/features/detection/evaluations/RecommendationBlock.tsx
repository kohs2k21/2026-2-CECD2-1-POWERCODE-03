import type { ReactNode } from "react";
import { IconBulb } from "@tabler/icons-react";
import { Link, useLocation } from "react-router-dom";
import { paths } from "@/app/routes";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { msText, stampText } from "@/features/operations/format";
import type { CompareVersion, Recommendation } from "./evaluationsApi";
import { decisionLabel, isReplaceRecommended, labelOf } from "./evaluationFormat";

/**
 * 추천 한 건의 겉모양. 기본(평가 상세) = 지금까지의 안내 상자(제목 → 본문 → 명령).
 * panel(운영 설정 맨 위, 사용자 11/30) = 알림 패널처럼: 아이콘 + 첫 줄 제목, 명령은 제목 줄 오른쪽(좁으면 아래로 꺾임), 근거 줄은 그 아래 작게.
 * 누를 수 있는 추천(current)만 info 바탕, 지난·적용·미연결은 회색(muted) 바탕. 글자는 두 모양이 같다.
 */
const Shell = ({ panel, active = false, title, actions, children, ...attrs }: {
  panel: boolean;
  active?: boolean;
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  role: string;
  "aria-label"?: string;
  "data-rec-state": string;
  "data-decision"?: string;
}) => {
  if (!panel)
    return (
      <Alert {...attrs}>
        {title && <AlertTitle>{title}</AlertTitle>}
        <AlertDescription>
          {children}
          {actions && <div className="mt-2 flex gap-2">{actions}</div>}
        </AlertDescription>
      </Alert>
    );
  return (
    <Alert variant={active ? "info" : "muted"} data-rec-panel="" {...attrs}>
      <IconBulb aria-hidden="true" />
      <div className="col-start-2 flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        {title && <AlertTitle className="min-w-0 flex-1 basis-64 font-semibold text-foreground">{title}</AlertTitle>}
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children && <AlertDescription className="text-xs">{children}</AlertDescription>}
    </Alert>
  );
};

/** 교체 추천을 만들지 않는 비교(v1 `not_implemented_v1`): 빈 추천을 성공처럼 보이지 않고 미연결과 사유 코드를 그대로 보인다. */
export const RecommendationUnconnected = ({ reason, panel = false, onRetry }: { reason: string; panel?: boolean; onRetry?: () => void }) =>
  panel ? (
    <Shell
      // 패널 모양은 다른 추천 패널과 같은 이름 붙은 영역(region): 안에 [다시 조회] 버튼이 있어 짧은 알림용 status보다 맞다.
      panel role="region" aria-label="모델 교체 추천" data-rec-state="unconnected" title={`모델 교체 추천 미연결 · ${reason}`}
      actions={onRetry && <Button size="sm" variant="outline" onClick={onRetry}>다시 조회</Button>}
    >{null}</Shell>
  ) : (
    <Alert role="status" data-rec-state="unconnected">
      <AlertDescription><p>모델 교체 추천 미연결 · {reason}</p></AlertDescription>
    </Alert>
  );

/**
 * 비교 모델별 결과(`candidates[]`, 11/15~): 제외 후보는 서버 사유 코드(`excludedReason`), 그 밖은 `outcome` 코드 그대로. 계약에 사유 표시 이름이 없어 코드를 옮긴다.
 * 예전 결과(키 없음)·후보 없음은 그리지 않는다.
 */
const Candidates = ({ rec, versions }: { rec: Recommendation; versions: CompareVersion[] | undefined }) =>
  rec.candidates?.length ? (
    <ul className="mt-1 grid gap-0.5 text-muted-foreground" data-rec-candidates>
      {rec.candidates.map((candidate) => (
        <li key={candidate.configVersionId} data-outcome={candidate.outcome}>비교 모델 {labelOf(versions, candidate.configVersionId)} · {candidate.excludedReason ?? candidate.outcome}</li>
      ))}
    </ul>
  ) : null;

/** 추천 대상의 실행 비용 값만(한도 비교 결과는 summary의 서버 문장에 있다). 값이 없으면 미측정. */
const Costs = ({ rec }: { rec: Recommendation }) =>
  rec.costs?.length ? (
    <>
      {rec.costs.map((cost) => (
        <p key={cost.metric} className="text-muted-foreground" data-rec-cost={cost.outcome}>
          행당 처리 시간 P95 {cost.target === null || cost.target === undefined ? "미측정" : msText(cost.target)}
        </p>
      ))}
    </>
  ) : null;

/**
 * 모델 교체 추천 한 건(modelKey별). 문구는 와이어프레임, 사유 문장은 서버 `summary`(화면에서 다시 만들지 않음). 분류(`decision`)가 있으면 그 표시 이름을 보인다.
 * 수락은 추천이 있을 때(`recommend_replace`, 예전 모양은 대상 있음)만이고, 자동 교체는 없으며 수락해도 교체 화면으로 갈 뿐이다.
 * panel: 운영 설정 맨 위 알림 패널 모양(Shell 설명).
 */
export const RecommendationBlock = ({ rec, versions, where, panel = false }: { rec: Recommendation; versions: CompareVersion[] | undefined; where: string; panel?: boolean }) => {
  const location = useLocation();
  const target = labelOf(versions, rec.targetVersionId);
  const generated = `${where} · 생성 ${stampText(rec.generatedAt)}`;
  const state = rec.recommendationState;
  const decision = rec.decision ?? undefined;
  if (state === "none" || !isReplaceRecommended(rec)) {
    return (
      <Shell panel={panel} role="status" data-rec-state="none" data-decision={decision}>
        <p><strong className="font-semibold text-foreground">{decision ? `모델 교체 추천 · ${decisionLabel(decision)} · ` : "모델 교체 추천 없음 · "}</strong><span className="text-foreground">{rec.summary}</span> · {generated}</p>
        <Candidates rec={rec} versions={versions} />
      </Shell>
    );
  }
  const returnTo = location.pathname + location.search;
  if (state === "current") {
    return (
      <Shell
        panel={panel} active role="region" aria-label="모델 교체 추천" data-rec-state="current" data-decision={decision}
        title={`모델 교체 추천 ${labelOf(versions, rec.baselineConfigVersionId)} → ${target} · 시스템 추천 · 자동 교체 안 함`}
        actions={<Button asChild size="sm" variant={panel ? "info" : "default"}><Link to={paths.detectionReplace} state={{ returnTo, acceptedRecommendation: { comparisonJobId: rec.comparisonJobId, modelKey: rec.modelKey, targetVersionId: rec.targetVersionId } }}>수락하고 교체</Link></Button>}
      >
        <p className="text-foreground">{rec.summary}</p>
        <Costs rec={rec} />
        <p className="text-muted-foreground">{generated}</p>
        <Candidates rec={rec} versions={versions} />
      </Shell>
    );
  }
  if (state === "applied") {
    return (
      <Shell panel={panel} role="region" aria-label="모델 교체 추천" data-rec-state="applied" data-decision={decision} title={`모델 교체 추천 ${target} · 이미 적용됨`}>
        <p className="text-foreground">이 추천은 적용되었습니다.</p>
        <p className="text-muted-foreground">{rec.summary} · {generated}</p>
        <Costs rec={rec} />
        <Candidates rec={rec} versions={versions} />
      </Shell>
    );
  }
  return (
    <Shell
      panel={panel} role="region" aria-label="모델 교체 추천" data-rec-state="stale" data-decision={decision} title={`모델 교체 추천 ${target} · 지난 추천`}
      actions={<>
        <Button size="sm" disabled>수락하고 교체</Button>
        <Button asChild size="sm" variant="outline"><Link to={`${paths.detectionEvaluations}?step=1`}>+ 새 비교 평가</Link></Button>
      </>}
    >
      <p className="text-foreground">운영 모델이 바뀌어 더 이상 유효하지 않은 추천입니다. 새 비교 평가를 실행하세요.</p>
      <p className="text-muted-foreground">{rec.summary} · {generated}</p>
      <Costs rec={rec} />
      <Candidates rec={rec} versions={versions} />
    </Shell>
  );
};
