import { DescriptionList } from "@/components/layout/DescriptionList";
import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import type { CatalogMethod } from "@/features/detection/models/modelsApi";
import { parameterLabel } from "@/features/detection/models/trainDraft";
import { lookbackOf, type TrendWindowRequirement } from "./trendModel";
import { groupByText, trendText } from "./trendLabels";

/** 시계열 틀의 정해진 값(읽기 전용, 값은 방법 목록 `inputRequirements.window`·`fields`). 입력칸이 아니라 값 목록으로 보인다. */
export const TrendFixedValues = ({ window, fields }: { window: TrendWindowRequirement; fields?: string[] }) => (
  <div className="grid gap-2 rounded-md border border-dashed px-3 py-3" data-trend-fixed>
    <div className="flex flex-wrap items-center gap-2">
      <h4 className="text-sm font-medium">{trendText.fixedTitle}</h4>
      <span className="text-xs text-muted-foreground">{trendText.fixedNote}</span>
    </div>
    <DescriptionList
      items={[
        { label: trendText.fixedKey, value: groupByText(window.groupBy) },
        { label: trendText.fixedBin, value: trendText.lookbackOption(window.binMinutes) },
        { label: trendText.fixedLate, value: trendText.secondsValue(window.allowedLatenessSec) },
        ...(fields?.length ? [{ label: trendText.fixedValues, value: <span className="font-mono text-xs break-all">{fields.join(", ")}</span> }] : []),
      ]}
    />
  </div>
);

const fieldsOf = (method: CatalogMethod) => (Array.isArray(method.inputRequirements.fields) ? method.inputRequirements.fields.filter((item): item is string => typeof item === "string") : undefined);

/** 2단계 살펴볼 시간 길이: 방법 목록의 허용값 중 하나(기본값 표시) + 정해진 값. 행 단위의 "입력 변수" 단계 자리. */
export const LookbackStep = ({ method, window, value, onChange }: { method: CatalogMethod; window: TrendWindowRequirement; value: number | null; onChange: (minutes: number) => void }) => {
  const current = lookbackOf(window, value);
  return (
    <div className="grid gap-4" data-trend-step="lookback">
      <div className="grid gap-1">
        <h3 className="text-sm font-medium">{trendText.lookbackTitle}</h3>
        <p className="text-sm text-muted-foreground">{trendText.lookbackNote}</p>
      </div>
      <RadioGroup value={String(current)} onValueChange={(next) => onChange(Number(next))} aria-label={trendText.lookbackTitle} className="flex flex-wrap gap-2">
        {window.lookbackMinutes.map((minutes) => (
          <Label key={minutes} htmlFor={`lookback-${minutes}`}
            className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 has-[[data-state=checked]]:border-primary has-[[data-state=checked]]:bg-accent">
            <RadioGroupItem id={`lookback-${minutes}`} value={String(minutes)} />
            <span className="font-medium">{trendText.lookbackOption(minutes)}</span>
            {minutes === window.defaultLookbackMinutes && <Badge variant="outline">{trendText.lookbackDefault}</Badge>}
          </Label>
        ))}
      </RadioGroup>
      <p className="text-xs text-muted-foreground">{trendText.noFeatureStep}</p>
      <TrendFixedValues window={window} fields={fieldsOf(method)} />
    </div>
  );
};

/** 3단계 확인: 기간·살펴볼 시간 길이·모델·학습 파라미터(방법 목록 기본값, 읽기 전용). */
export const TrendConfirm = ({ method, window, lookback, periodText }: { method: CatalogMethod; window: TrendWindowRequirement; lookback: number; periodText: string }) => {
  const defaults = Object.entries(method.defaults ?? {});
  return (
    <div className="grid gap-3" data-trend-step="confirm">
      <DescriptionList
        items={[
          { label: trendText.confirmPeriod, value: periodText },
          { label: trendText.lookbackTitle, value: trendText.lookbackOption(lookback) },
          { label: trendText.confirmModel, value: `${method.displayName} · ${method.methodId}` },
          {
            label: trendText.confirmParams,
            value: defaults.length
              ? <span className="grid gap-0.5"><span>{trendText.confirmParamsValue}</span><span className="text-xs text-muted-foreground">{defaults.map(([key, v]) => `${parameterLabel(key)} ${String(v)}`).join(" · ")}</span></span>
              : trendText.confirmParamsValue,
          },
        ]}
      />
      <TrendFixedValues window={window} fields={fieldsOf(method)} />
    </div>
  );
};
