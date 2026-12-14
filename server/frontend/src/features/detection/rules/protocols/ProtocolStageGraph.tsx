import { useMemo } from "react";
import { StepGraphView, type GraphLink, type GraphStep } from "../candidates/PatternGraphView";
import type { ProtocolStage } from "../ruleSetApi";
import { count } from "./protocolLabels";

/**
 * 단계 그래프(protocol-settings-ui.md 3.1절): 단계 = 노드(processId·어댑터·채널), 앞 단계 → 단계 = 간선. 앞 단계 값이 등록된 단계에 없으면 점선 칸·점선 간선
 * (저장은 막지 않음 — 판정은 사슬을 보지 않는다). 규칙 추천 화면 패턴 그래프와 같은 보기. React Flow 묶음은 이 파일을 열 때만 읽는다(lazy).
 */
const ProtocolStageGraph = ({ stages }: { stages: readonly ProtocolStage[] }) => {
  const { steps, links, broken } = useMemo(() => {
    const ids = new Set(stages.map((stage) => stage.processId));
    const ghosts = [...new Set(stages.map((stage) => stage.dependsOn).filter((value): value is string => value !== null && !ids.has(value)))];
    const steps: GraphStep[] = [
      ...stages.map((stage) => ({ id: `stage:${stage.processId}`, processId: stage.processId, adapterType: stage.adapterType, channelId: stage.channelId })),
      ...ghosts.map((id) => ({ id: `stage:${id}`, processId: id, adapterType: null, missing: true })),
    ];
    const links: GraphLink[] = stages.filter((stage) => stage.dependsOn !== null)
      .map((stage) => ({ id: `depends:${stage.processId}`, from: `stage:${stage.dependsOn}`, to: `stage:${stage.processId}`, broken: !ids.has(stage.dependsOn!) }));
    return { steps, links, broken: ghosts.length };
  }, [stages]);
  return (
    <div data-stage-graph="">
      <StepGraphView steps={steps} links={links} label="단계 그래프" legend={broken ? "점선 · 등록되지 않은 앞 단계" : null}
        counts={() => `단계 ${count(stages.length)} · 앞 단계 연결 ${count(links.length)}`} />
    </div>
  );
};

export default ProtocolStageGraph;
