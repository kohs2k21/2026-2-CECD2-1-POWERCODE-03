import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { versionLabel } from "@/features/detection/models/VersionList";
import { frameName, isModelFrame } from "@/features/detection/models/modelFrames";
import type { CatalogFrames } from "@/features/detection/models/modelsApi";
import { errorCode } from "@/features/detection/rules/ruleDraft";
import { modelsText } from "./ActiveSetDialogs";
import type { ActiveModel, ActiveSetChanged } from "./operationsApi";

/** 운영 모델 변경 결과 안내(와이어프레임 작업 상세의 결과 문구를 운영 설정 화면 안내로). 운영 설정·모델 교체가 함께 쓴다. */
export type ActiveSetBanner =
  | { kind: "changed"; lines: string[] }
  | { kind: "failed"; text: string; code: string };
export type ActiveSetOperation = "replace" | "retire" | "restore";

/** 응답의 변경 목록으로 문구를 만든다. 이름은 변경 전 운영 모델과 응답의 운영 모델에서 찾는다. */
export const changedBanner = (result: ActiveSetChanged, before: ActiveModel[]): ActiveSetBanner => {
  const known = [...before, ...result.models];
  const name = (id: string) => versionLabel({ id, displayName: known.find((model) => model.configVersionId === id)?.displayName ?? null });
  const lines = result.changes.map((change) => change.type === "retired"
    ? `운영 모델에서 ${name(change.configVersionId)} 제외됨 · 이후 판정부터 사용 안 함${result.models.length ? "" : " · 현재 룰만으로 판정"}`
    : `운영 모델 ${name(change.configVersionId)}로 전환됨 · 이후 판정부터 ${name(change.configVersionId)} 사용`);
  return { kind: "changed", lines };
};
/**
 * 두 틀 규칙 거절(model-version.md "두 틀 — 활성 집합 규칙" 절)은 코드 대신 문장으로 보인다. 그 밖의 코드는 지금처럼 코드 그대로.
 * 틀 이름은 카탈로그 `frames`(없으면 기본 이름). 코드의 틀 값을 모르면 '같은 틀의 모델'로 적는다.
 */
export const activeSetErrorText = (code: string, frames?: CatalogFrames | null) => {
  const split = code.indexOf(":");
  const head = split < 0 ? code : code.slice(0, split);
  const value = split < 0 ? "" : code.slice(split + 1);
  const name = isModelFrame(value) ? frameName(value, frames) : "같은 틀의 모델";
  if (head === "active_frame_occupied" && value) return `이 변경 뒤 ${name}이 2개 이상이 되어 저장하지 않았습니다 · 틀마다 1개만 운영할 수 있습니다`;
  if (head === "active_frame_empty" && value) return `운영 중인 ${name}이 없어 교체하지 않았습니다`;
  if (head === "frame_mismatch" && value) return "모델 버전에 기록된 틀이 방법 목록의 틀과 달라 운영에 넣지 않았습니다";
  return code;
};
export const failedBanner = (_operation: ActiveSetOperation, error: unknown, before: ActiveModel[], frames?: CatalogFrames | null): ActiveSetBanner => {
  // 와이어프레임 작업 실패 문구: <사유> · 운영 모델 <현재> 유지. 사유는 서버 코드 그대로(두 틀 규칙 거절만 문장, activeSetErrorText).
  const code = errorCode(error);
  return { kind: "failed", code, text: `${activeSetErrorText(code, frames)} · 운영 모델 ${before.length ? modelsText(before) : "없음"} 유지` };
};

export const ActiveSetBannerView = ({ banner }: { banner: ActiveSetBanner }) =>
  banner.kind === "changed" ? (
    <Alert role="status" data-banner="changed">
      <AlertDescription className="grid gap-1">
        {banner.lines.map((line) => <span key={line} className="flex flex-wrap items-center gap-2"><Badge variant="success">적용됨</Badge>{line}</span>)}
      </AlertDescription>
    </Alert>
  ) : (
    <Alert variant="destructive" role="alert" data-banner="failed" data-code={banner.code}>
      <AlertDescription>{banner.text}</AlertDescription>
    </Alert>
  );
