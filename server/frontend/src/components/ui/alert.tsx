import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

const alertVariants = cva(
  "relative grid w-full grid-cols-[0_1fr] items-start gap-y-0.5 rounded-lg border px-4 py-3 text-sm has-[>svg]:grid-cols-[calc(var(--spacing)*4)_1fr] has-[>svg]:gap-x-3 [&>svg]:size-4 [&>svg]:translate-y-0.5 [&>svg]:text-current",
  {
    variants: {
      variant: {
        default: "bg-card text-card-foreground",
        destructive:
          "border-destructive-soft bg-card text-destructive-text *:data-[slot=alert-description]:text-destructive-text",
        warning: "border-warning-soft bg-card text-warning-text *:data-[slot=alert-description]:text-warning-text",
        // 제안 패널(사용자 11/30, 운영 설정 모델 교체 추천): 경고가 아닌 안내·제안 — 기존 info 토큰(배지 info와 같은 색)을 옅게 깐 바탕.
        info: "border-info-soft bg-info-soft/40 text-card-foreground [&>svg]:text-info-text",
        // 같은 패널의 지난·적용된·미연결 상태: 누를 것이 없는 안내라 색 없이 회색 바탕.
        muted: "bg-muted text-card-foreground [&>svg]:text-muted-foreground",
      },
    },
    defaultVariants: { variant: "default" },
  },
);

export const Alert = ({ className, variant, ...props }: ComponentProps<"div"> & VariantProps<typeof alertVariants>) => (
  <div data-slot="alert" role="alert" className={cn(alertVariants({ variant }), className)} {...props} />
);
export const AlertTitle = ({ className, ...props }: ComponentProps<"div">) => (
  <div data-slot="alert-title" className={cn("col-start-2 min-h-4 font-medium tracking-tight", className)} {...props} />
);
export const AlertDescription = ({ className, ...props }: ComponentProps<"div">) => (
  <div
    data-slot="alert-description"
    className={cn("col-start-2 grid justify-items-start gap-1 text-sm text-muted-foreground [&_p]:leading-relaxed", className)}
    {...props}
  />
);
