import { CheckCircle2 } from "lucide-react";

export interface StageTimelineProps {
  title: string;
  subtitle?: string;
  stages: readonly string[];
  currentStage: string;
  progress: number;
}

type MilestoneStatus = "completed" | "active" | "upcoming";

function resolveMilestoneStatus(
  index: number,
  currentIndex: number,
  stageName: string,
  currentStage: string,
  percent: number
): MilestoneStatus {
  if (currentStage === "hoàn tất" || percent >= 100) {
    if (currentIndex === -1 || index <= currentIndex) {
      return "completed";
    }
  }
  if (currentIndex === -1) {
    return "upcoming";
  }
  if (index < currentIndex) {
    return "completed";
  }
  if (index === currentIndex) {
    return stageName === "hoàn tất" ? "completed" : "active";
  }
  return "upcoming";
}

export function StageTimeline({
  title,
  subtitle,
  stages,
  currentStage,
  progress,
}: StageTimelineProps) {
  const safeProgress = Number.isFinite(progress) ? progress : 0;
  const percent = Math.min(100, Math.max(0, Math.round(safeProgress * 100)));
  const currentIndex = stages.indexOf(currentStage);

  return (
    <section className="rounded-xl border border-border bg-surface p-5 shadow-xs sm:p-6">
      <div className="space-y-1">
        <h2 className="font-serif text-xl font-semibold text-ink sm:text-2xl">
          {title}
        </h2>
        {subtitle && <p className="text-sm text-ink-muted">{subtitle}</p>}
      </div>

      {/* Progress summary & bar */}
      <div className="mt-5 space-y-2">
        <div className="flex items-center justify-between gap-3 text-sm">
          <p
            role="status"
            aria-live="polite"
            aria-atomic="true"
            className="font-medium text-ink"
          >
            Giai đoạn hiện tại:{" "}
            <span className="text-primary">{currentStage}</span>
          </p>
          <span className="font-semibold text-ink tabular-nums">
            {percent}%
          </span>
        </div>

        <div
          role="progressbar"
          aria-label={title}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          className="h-2.5 w-full overflow-hidden rounded-full bg-surface-muted"
        >
          <div
            className="h-full w-full origin-left rounded-full bg-primary transition-transform duration-200"
            style={{ transform: `scaleX(${percent / 100})` }}
          />
        </div>
      </div>

      {/* Vertical milestone list */}
      <ol className="mt-6 space-y-3" aria-label="Danh sách các chặng xử lý">
        {stages.map((stage, index) => {
          const status = resolveMilestoneStatus(
            index,
            currentIndex,
            stage,
            currentStage,
            percent
          );

          return (
            <li
              key={`${stage}-${index}`}
              aria-current={status === "active" ? "step" : undefined}
              className="flex items-center justify-between gap-3 rounded-lg px-2 py-1.5"
            >
              <div className="flex min-w-0 items-center gap-3">
                {status === "completed" ? (
                  <CheckCircle2
                    className="h-5 w-5 shrink-0 text-verified"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                ) : status === "active" ? (
                  <span
                    aria-hidden="true"
                    className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary-soft ring-2 ring-primary/40"
                  >
                    <span className="h-2.5 w-2.5 rounded-full bg-primary motion-safe:animate-pulse" />
                  </span>
                ) : (
                  <span
                    aria-hidden="true"
                    className="flex h-5 w-5 shrink-0 items-center justify-center"
                  >
                    <span className="h-2.5 w-2.5 rounded-full border-2 border-border bg-surface-muted" />
                  </span>
                )}

                <span
                  className={`text-sm ${
                    status === "active"
                      ? "font-semibold text-primary"
                      : status === "completed"
                        ? "font-medium text-ink"
                        : "text-ink-muted"
                  }`}
                >
                  {stage}
                </span>
              </div>

              <span
                className={`shrink-0 text-xs font-medium ${
                  status === "completed"
                    ? "text-verified"
                    : status === "active"
                      ? "text-primary"
                      : "text-ink-muted"
                }`}
              >
                {status === "completed"
                  ? "Đã xong"
                  : status === "active"
                    ? "Đang chạy"
                    : "Sắp tới"}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
