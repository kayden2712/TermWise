import { CheckCircle2 } from "lucide-react";

export interface StageTimelineProps {
  title: string;
  stage: string;
  progress: number;
  milestones: string[];
  subtitle?: string;
}

function resolveActiveMilestoneIndex(
  milestones: string[],
  stage: string,
  clampedProgress: number
): number {
  if (milestones.length === 0) {
    return -1;
  }
  if (clampedProgress >= 100) {
    return milestones.length;
  }

  const normalizedStage = stage.trim().toLowerCase();
  if (normalizedStage.length > 0) {
    const exactIdx = milestones.findIndex(
      (m) => m.trim().toLowerCase() === normalizedStage
    );
    if (exactIdx !== -1) {
      return exactIdx;
    }
    const partialIdx = milestones.findIndex((m) => {
      const low = m.trim().toLowerCase();
      return normalizedStage.includes(low) || low.includes(normalizedStage);
    });
    if (partialIdx !== -1) {
      return partialIdx;
    }
  }

  return Math.min(
    milestones.length - 1,
    Math.floor((clampedProgress / 100) * milestones.length)
  );
}

export function StageTimeline({
  title,
  stage,
  progress,
  milestones,
  subtitle,
}: StageTimelineProps) {
  const clampedProgress = Math.max(0, Math.min(100, Math.round(progress)));
  const activeIdx = resolveActiveMilestoneIndex(
    milestones,
    stage,
    clampedProgress
  );

  return (
    <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-6 shadow-xs">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 space-y-1">
          <h2 className="font-serif text-xl font-semibold text-[var(--color-ink)]">
            {title}
          </h2>
          {subtitle && (
            <p className="text-sm text-[var(--color-ink-muted)]">{subtitle}</p>
          )}
        </div>
        <span className="shrink-0 text-lg font-semibold text-[var(--color-primary)] tabular-nums">
          {clampedProgress}%
        </span>
      </div>

      <div
        role="progressbar"
        aria-label={title}
        aria-valuenow={clampedProgress}
        aria-valuemin={0}
        aria-valuemax={100}
        className="mt-4 h-2.5 w-full overflow-hidden rounded-full bg-[var(--color-surface-muted)]"
      >
        <div
          className="h-full w-full origin-left rounded-full bg-[var(--color-primary)] transition-transform duration-300"
          style={{ transform: `scaleX(${clampedProgress / 100})` }}
        />
      </div>

      <p
        role="status"
        aria-live="polite"
        className="mt-3 text-sm font-medium text-[var(--color-ink)]"
      >
        Giai đoạn hiện tại: {stage}
      </p>

      {milestones.length > 0 && (
        <ol className="mt-5 space-y-3 border-l-2 border-[var(--color-border)] pl-4">
          {milestones.map((milestone, idx) => {
            const isCompleted = idx < activeIdx;
            const isActive = idx === activeIdx;

            return (
              <li
                key={`${milestone}-${idx}`}
                className="relative flex items-center gap-3 text-sm"
              >
                {isCompleted ? (
                  <CheckCircle2
                    className="h-4 w-4 shrink-0 text-[var(--color-verified)]"
                    aria-hidden="true"
                  />
                ) : isActive ? (
                  <span
                    aria-hidden="true"
                    className="flex h-4 w-4 shrink-0 items-center justify-center"
                  >
                    <span className="h-2.5 w-2.5 rounded-full bg-[var(--color-primary)] motion-safe:animate-pulse" />
                  </span>
                ) : (
                  <span
                    aria-hidden="true"
                    className="flex h-4 w-4 shrink-0 items-center justify-center"
                  >
                    <span className="h-2 w-2 rounded-full bg-[var(--color-border)]" />
                  </span>
                )}

                <span
                  className={
                    isActive
                      ? "font-semibold text-[var(--color-primary)]"
                      : isCompleted
                        ? "font-medium text-[var(--color-ink)]"
                        : "text-[var(--color-ink-muted)]"
                  }
                >
                  {milestone}
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
