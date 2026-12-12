import { Check } from "lucide-react";
import type { WizardStep } from "../api/types";

export interface StepperProps {
  currentStep: WizardStep;
  skipPrepareSteps: boolean;
}

interface StepDefinition {
  step: WizardStep;
  label: string;
  shortLabel: string;
}

const STEPS: readonly StepDefinition[] = [
  { step: 1, label: "1. Tải tệp", shortLabel: "Tải tệp" },
  { step: 2, label: "2. Chủ đề", shortLabel: "Chủ đề" },
  { step: 3, label: "3. Chuẩn bị", shortLabel: "Chuẩn bị" },
  { step: 4, label: "4. Duyệt thuật ngữ", shortLabel: "Duyệt thuật ngữ" },
  { step: 5, label: "5. Chuyển đổi", shortLabel: "Chuyển đổi" },
];

export function Stepper({ currentStep, skipPrepareSteps }: StepperProps) {
  const activeDefinition =
    STEPS.find((item) => item.step === currentStep) ?? STEPS[0];

  return (
    <nav
      aria-label="Tiến trình các bước"
      className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-3 shadow-xs"
    >
      {/* Compact summary on small screens */}
      <div className="flex items-center justify-between gap-3 sm:hidden">
        <p className="text-sm font-semibold text-[var(--color-ink)] tabular-nums">
          Bước {currentStep}/5 · {activeDefinition.shortLabel}
        </p>
        <div className="flex items-center gap-1" aria-hidden="true">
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
                    ? "h-2 w-5 rounded-full bg-[var(--color-primary)]"
                    : isDone
                      ? "h-2 w-2 rounded-full bg-[var(--color-verified)]"
                      : isSkipped
                        ? "h-1.5 w-2 rounded-full bg-[var(--color-border)] opacity-50"
                        : "h-2 w-2 rounded-full bg-[var(--color-border)]"
                }
              />
            );
          })}
        </div>
      </div>

      {/* Full horizontal stepper on sm+ */}
      <ol className="hidden items-center justify-between gap-2 sm:flex">
        {STEPS.map((item, idx) => {
          const isSkipped =
            skipPrepareSteps && (item.step === 3 || item.step === 4);
          const isActive = !isSkipped && item.step === currentStep;
          const isDone = !isSkipped && item.step < currentStep;

          return (
            <li
              key={item.step}
              aria-current={isActive ? "step" : undefined}
              className="flex min-w-0 flex-1 items-center gap-2 last:flex-none"
            >
              <div className="flex min-w-0 items-center gap-2">
                <span
                  aria-hidden="true"
                  className={
                    isDone
                      ? "flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[var(--color-verified)] text-white"
                      : isActive
                        ? "flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[var(--color-primary)] text-xs font-semibold text-white tabular-nums ring-4 ring-[var(--color-primary-soft)]"
                        : isSkipped
                          ? "flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-dashed border-[var(--color-border)] bg-[var(--color-surface-muted)] text-xs font-medium text-[var(--color-ink-muted)] tabular-nums"
                          : "flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] text-xs font-medium text-[var(--color-ink-muted)] tabular-nums"
                  }
                >
                  {isDone ? (
                    <Check className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    item.step
                  )}
                </span>

                <div className="flex min-w-0 flex-col">
                  <span
                    className={
                      isActive
                        ? "truncate text-sm font-semibold text-[var(--color-primary)]"
                        : isDone
                          ? "truncate text-sm font-medium text-[var(--color-ink)]"
                          : isSkipped
                            ? "truncate text-sm text-[var(--color-ink-muted)] line-through"
                            : "truncate text-sm text-[var(--color-ink-muted)]"
                    }
                  >
                    {item.label}
                  </span>
                  {isDone && (
                    <span className="sr-only"> (Đã hoàn thành)</span>
                  )}
                  {isSkipped && (
                    <span className="mt-0.5 inline-flex w-fit items-center rounded bg-[var(--color-surface-muted)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--color-ink-muted)]">
                      Bỏ qua
                    </span>
                  )}
                </div>
              </div>

              {idx < STEPS.length - 1 && (
                <div
                  aria-hidden="true"
                  className={
                    isDone
                      ? "h-px min-w-3 flex-1 bg-[var(--color-verified)]"
                      : "h-px min-w-3 flex-1 bg-[var(--color-border)]"
                  }
                />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
