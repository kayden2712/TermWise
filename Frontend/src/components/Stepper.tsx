import { Check, ChevronRight, Lock } from "lucide-react";
import type { WizardStep } from "../api/types";

export interface StepperProps {
  currentStep: WizardStep;
  skipPrepareSteps: boolean;
  locked?: boolean;
  variant?: "header" | "standalone";
}

interface StepDefinition {
  step: WizardStep;
  label: string;
  shortLabel: string;
}

const STEPS: readonly StepDefinition[] = [
  { step: 1, label: "Tải tệp", shortLabel: "Tải tệp" },
  { step: 2, label: "Chủ đề & Tùy chọn", shortLabel: "Chủ đề" },
  { step: 3, label: "Chuẩn bị", shortLabel: "Chuẩn bị" },
  { step: 4, label: "Duyệt thuật ngữ", shortLabel: "Duyệt thuật ngữ" },
  { step: 5, label: "Chuyển đổi", shortLabel: "Chuyển đổi" },
];

export function Stepper({
  currentStep,
  skipPrepareSteps,
  locked = false,
  variant = "standalone",
}: StepperProps) {
  const activeDefinition =
    STEPS.find((item) => item.step === currentStep) ?? STEPS[0];

  const navClassName =
    variant === "header"
      ? "flex items-center overflow-x-auto"
      : "w-full rounded-xl border border-card-border bg-surface px-4 py-2.5";

  return (
    <nav aria-label="Tiến trình các bước" className={navClassName}>
      {/* Compact summary on small screens */}
      <div className="flex w-full items-center justify-between gap-3 sm:hidden">
        <p className="text-sm font-semibold text-on-surface tabular-nums">
          <span className="font-mono text-primary">
            Bước {currentStep}/5
          </span>
          <span className="mx-1.5 text-outline" aria-hidden="true">
            ·
          </span>
          <span>{activeDefinition.shortLabel}</span>
        </p>
        <div className="flex items-center gap-1.5" aria-hidden="true">
          {STEPS.map((item) => {
            const isSkipped =
              skipPrepareSteps && (item.step === 3 || item.step === 4);
            const isActive = !isSkipped && item.step === currentStep;
            const isDone = !isSkipped && item.step < currentStep;

            return (
              <span
                key={item.step}
                className={
                  isActive
                    ? "h-2 w-5 rounded-full bg-primary"
                    : isDone
                      ? "h-2 w-2 rounded-full bg-on-amber-tint"
                      : isSkipped
                        ? "h-1.5 w-2 rounded-full bg-outline opacity-40"
                        : "h-2 w-2 rounded-full bg-outline"
                }
              />
            );
          })}
        </div>
      </div>

      {/* Horizontal Stitch pill stepper on sm+ */}
      <ol className="hidden w-full items-center justify-between gap-1.5 overflow-x-auto sm:flex">
        {STEPS.map((item, idx) => {
          const isSkipped =
            skipPrepareSteps && (item.step === 3 || item.step === 4);
          const isActive = !isSkipped && item.step === currentStep;
          const isDone = !isSkipped && item.step < currentStep;
          const showLock = locked && !isActive && !isSkipped;

          return (
            <li
              key={item.step}
              aria-current={isActive ? "step" : undefined}
              className="flex min-w-0 shrink-0 items-center gap-1.5"
            >
              <div
                title={
                  showLock
                    ? isDone
                      ? "Đã khóa trong khi đang xử lý"
                      : "Chưa mở khóa"
                    : undefined
                }
                className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 transition-colors duration-150 ${
                  isActive
                    ? "border border-amber-border bg-amber-tint"
                    : showLock
                      ? "cursor-not-allowed border border-transparent"
                      : "border border-transparent"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={
                    isDone
                      ? "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-amber-border bg-amber-tint text-on-amber-tint"
                      : isActive
                        ? "flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary font-mono text-xs font-semibold text-on-primary tabular-nums"
                        : isSkipped
                          ? "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-dashed border-outline bg-surface-elevated font-mono text-xs font-medium text-on-surface-variant/60 tabular-nums"
                          : "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-card-border bg-surface-elevated font-mono text-xs font-medium text-on-surface-variant tabular-nums"
                  }
                >
                  {isDone ? (
                    <Check className="h-3 w-3" strokeWidth={2.5} aria-hidden="true" />
                  ) : (
                    item.step
                  )}
                </span>

                <span
                  className={
                    isActive
                      ? "whitespace-nowrap text-xs font-medium text-on-amber-tint"
                      : isDone
                        ? "whitespace-nowrap text-xs font-medium text-on-amber-tint"
                        : isSkipped
                          ? "whitespace-nowrap text-xs font-medium text-on-surface-variant/60 line-through"
                          : "whitespace-nowrap text-xs font-medium text-on-surface-variant"
                  }
                >
                  {item.label}
                </span>

                {isDone && (
                  <span className="sr-only"> (Đã hoàn thành)</span>
                )}

                {isSkipped && (
                  <span className="inline-flex items-center rounded-sm border border-card-border bg-surface-elevated px-1.5 py-0.5 text-[10px] font-medium text-on-surface-variant">
                    Bỏ qua
                  </span>
                )}

                {showLock && (
                  <Lock
                    className="h-3 w-3 shrink-0 text-on-surface-variant"
                    aria-hidden="true"
                  />
                )}
              </div>

              {idx < STEPS.length - 1 && (
                <ChevronRight
                  className="h-3.5 w-3.5 shrink-0 text-outline"
                  aria-hidden="true"
                />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
