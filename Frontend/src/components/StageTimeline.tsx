import { CheckCircle2, Circle, Cpu, FileAudio, Info } from "lucide-react";

export interface StageTimelineProps {
  title: string;
  stage: string;
  progress: number;
  milestones: string[];
  subtitle?: string;
  fileMeta?: {
    filename: string;
    duration: number;
  };
  badgeLabel?: string;
}

function formatDuration(seconds: number): string {
  const totalSeconds = Math.max(0, Math.round(seconds));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");

  if (hours > 0) {
    const hh = String(hours).padStart(2, "0");
    return `${hh}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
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
  fileMeta,
  badgeLabel = "Offline",
}: StageTimelineProps) {
  const clampedProgress = Math.max(0, Math.min(100, Math.round(progress)));
  const activeIdx = resolveActiveMilestoneIndex(
    milestones,
    stage,
    clampedProgress
  );

  return (
    <section className="flex flex-col gap-6 rounded-xl border border-card-border bg-card-surface p-6">
      {/* Header: optional file summary or stage title + offline badge */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-card-border pb-4">
        {fileMeta ? (
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-on-amber-tint">
              <FileAudio className="h-4 w-4" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="text-[13px] font-medium text-on-surface wrap-anywhere">
                {fileMeta.filename}{" "}
                <span className="text-on-surface-variant" aria-hidden="true">
                  ·
                </span>{" "}
                <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                  {formatDuration(fileMeta.duration)}
                </span>
              </p>
              <h2 className="text-xs font-medium text-on-surface-variant">
                {title}
              </h2>
            </div>
          </div>
        ) : (
          <div className="min-w-0 space-y-0.5">
            <h2 className="text-[18px] font-semibold tracking-tight text-on-surface">
              {title}
            </h2>
            {subtitle && (
              <p className="text-xs text-on-surface-variant">{subtitle}</p>
            )}
          </div>
        )}

        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-amber-border bg-amber-tint px-2.5 py-1 text-xs font-medium text-on-amber-tint">
          <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{badgeLabel}</span>
        </span>
      </header>

      {/* Large Amber Percentage Readout + Smooth scaleX Progress Bar */}
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <span className="font-mono text-[36px] leading-[40px] font-bold text-primary tabular-nums">
            {clampedProgress}%
          </span>
          <p
            role="status"
            aria-live="polite"
            className="text-[15px] font-semibold text-on-surface"
          >
            Giai đoạn hiện tại: {stage}
          </p>
        </div>

        <div
          role="progressbar"
          aria-label={title}
          aria-valuenow={clampedProgress}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-2.5 w-full overflow-hidden rounded-full bg-surface-elevated"
        >
          <div
            className="h-full w-full origin-left rounded-full bg-primary transition-transform duration-300 ease-out"
            style={{ transform: `scaleX(${clampedProgress / 100})` }}
          />
        </div>
      </div>

      {/* Vertical Milestone Checklist Cards */}
      {milestones.length > 0 && (
        <ol
          aria-label="Các bước xử lý chi tiết"
          className="flex flex-col gap-2"
        >
          {milestones.map((milestone, idx) => {
            const isCompleted = idx < activeIdx;
            const isActive = idx === activeIdx;

            return (
              <li
                key={`${milestone}-${idx}`}
                className={
                  isActive
                    ? "flex items-center justify-between gap-3 rounded-lg border border-amber-border bg-amber-tint px-3.5 py-3"
                    : isCompleted
                      ? "flex items-center justify-between gap-3 rounded-lg border border-card-border bg-surface px-3.5 py-2.5"
                      : "flex items-center justify-between gap-3 rounded-lg border border-card-border bg-card-surface px-3.5 py-2.5"
                }
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  {isCompleted ? (
                    <CheckCircle2
                      className="h-4 w-4 shrink-0 text-secondary-blue"
                      aria-hidden="true"
                    />
                  ) : isActive ? (
                    <span
                      aria-hidden="true"
                      className="h-4 w-4 shrink-0 rounded-full border-2 border-primary border-t-transparent motion-safe:animate-spin"
                    />
                  ) : (
                    <Circle
                      className="h-4 w-4 shrink-0 text-outline"
                      aria-hidden="true"
                    />
                  )}

                  <span
                    className={
                      isActive
                        ? "text-[13px] font-semibold text-on-amber-tint"
                        : isCompleted
                          ? "text-[13px] font-medium text-on-surface"
                          : "text-[13px] font-medium text-on-surface-variant"
                    }
                  >
                    {milestone}
                  </span>
                </div>

                <span
                  className={
                    isActive
                      ? "shrink-0 text-xs font-medium text-on-amber-tint"
                      : isCompleted
                        ? "shrink-0 font-mono text-xs text-secondary-blue"
                        : "shrink-0 text-xs text-on-surface-variant"
                  }
                >
                  {isActive ? "Đang xử lý" : isCompleted ? "Xong" : "Chờ"}
                </span>
              </li>
            );
          })}
        </ol>
      )}

      {/* Footer Info Note */}
      <footer className="flex items-center gap-2 border-t border-card-border pt-3.5 text-on-surface-variant">
        <Info className="h-4 w-4 shrink-0" aria-hidden="true" />
        <p className="text-xs leading-relaxed text-on-surface-variant text-pretty">
          {fileMeta && subtitle
            ? subtitle
            : "Vui lòng giữ tab này mở. Hệ thống sẽ tự động chuyển bước ngay khi hoàn tất."}
        </p>
      </footer>
    </section>
  );
}
