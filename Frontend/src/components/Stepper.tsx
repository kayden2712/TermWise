import { Check, Minus } from "lucide-react";
import type { WizardStep } from "../api/types";

export interface StepperProps {
  currentStep: WizardStep;
  skipPrepareSteps: boolean;
}

const STEPS: readonly { step: WizardStep; label: string }[] = [
  { step: 1, label: "Tải tệp" },
  { step: 2, label: "Chủ đề" },
  { step: 3, label: "Chuẩn bị" },
  { step: 4, label: "Duyệt thuật ngữ" },
  { step: 5, label: "Chuyển đổi" },
];

type StepStatus = "completed" | "active" | "skipped" | "upcoming";

function getStepStatus(
  step: WizardStep,
  currentStep: WizardStep,
  skipPrepareSteps: boolean
): StepStatus {
  if (skipPrepareSteps && (step === 3 || step === 4)) {
    return "skipped";
  }
  if (step === currentStep) {
    return "active";
  }
  if (step < currentStep) {
    return "completed";
  }
  return "upcoming";
}

export function Stepper({ currentStep, skipPrepareSteps }: StepperProps) {
  const activeStepMeta =
    STEPS.find((item) => item.step === currentStep) ?? STEPS[0];

  return (
    <nav
      aria-label="Tiến trình các bước"
      className="w-full rounded-xl border border-border bg-surface px-4 py-3 shadow-xs"
    >
      {/* Compact view on narrow screens (< 640px) */}
      <div className="flex items-center justify-between gap-3 sm:hidden">
        <p className="font-sans text-sm font-semibold text-ink tabular-nums">
          {`Bước ${currentStep}/5 · ${activeStepMeta.label}`}
        </p>
        <div className="flex items-center gap-1.5" aria-hidden="true">
          {STEPS.map(({ step }) => {
            const status = getStepStatus(step, currentStep, skipPrepareSteps);
            const dotClass =
              status === "active"
                ? "w-5 bg-primary"
                : status === "completed"
                  ? "w-2 bg-verified"
                  : status === "skipped"
                    ? "w-2 bg-border"
                    : "w-2 bg-surface-muted border border-border";
            return (
              <span
                key={step}
                className={`h-2 rounded-full transition-colors ${dotClass}`}
              />
            );
          })}
        </div>
      </div>

      {/* Full horizontal stepper on >= 640px */}
      <ol className="hidden items-center justify-between gap-2 sm:flex">
        {STEPS.map(({ step, label }, index) => {
          const status = getStepStatus(step, currentStep, skipPrepareSteps);
          const isLast = index === STEPS.length - 1;

          const circleClass =
            status === "completed"
              ? "bg-verified text-white border-verified"
              : status === "active"
                ? "bg-primary text-white border-primary ring-4 ring-primary-soft"
                : status === "skipped"
                  ? "bg-surface-muted text-ink-muted border-border"
                  : "bg-surface text-ink-muted border-border";

          const labelClass =
            status === "active"
              ? "font-semibold text-primary"
              : status === "completed"
                ? "font-medium text-ink"
                : status === "skipped"
                  ? "text-ink-muted line-through decoration-border"
                  : "text-ink-muted";

          const statusText =
            status === "completed"
              ? "Đã xong"
              : status === "active"
                ? "Đang làm"
                : status === "skipped"
                  ? "Bỏ qua"
                  : "Sắp tới";

          return (
            <li
              key={step}
              aria-current={status === "active" ? "step" : undefined}
              className={`flex min-w-0 items-center ${isLast ? "" : "flex-1"}`}
            >
              <div className="flex min-w-0 items-center gap-2.5">
                <span
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full border text-sm font-semibold tabular-nums transition-colors ${circleClass}`}
                >
                  {status === "completed" ? (
                    <Check
                      className="h-4 w-4"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  ) : status === "skipped" ? (
                    <Minus
                      className="h-4 w-4"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  ) : (
                    <span aria-hidden="true">{step}</span>
                  )}
                </span>
                <div className="min-w-0">
                  <span className={`block truncate text-sm ${labelClass}`}>
                    {label}
                  </span>
                  {status === "skipped" ? (
                    <span className="block text-xs font-medium text-ink-muted">
                      Bỏ qua
                    </span>
                  ) : (
                    <span className="sr-only">{statusText}</span>
                  )}
                </div>
              </div>

              {!isLast && (
                <div
                  aria-hidden="true"
                  className={`mx-3 h-px flex-1 ${
                    status === "completed" ? "bg-verified/50" : "bg-border"
                  }`}
                />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
