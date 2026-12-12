import { useEffect, useRef } from "react";
import { AlertCircle, RefreshCw } from "lucide-react";

export interface ErrorAlertProps {
  message_vi: string;
  hint_vi?: string;
  onRetry?: () => void;
  retryLabel?: string;
  autoFocus?: boolean;
}

export function ErrorAlert({
  message_vi,
  hint_vi,
  onRetry,
  retryLabel = "Thử lại",
  autoFocus = false,
}: ErrorAlertProps) {
  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (autoFocus && alertRef.current) {
      alertRef.current.focus();
    }
  }, [autoFocus, message_vi]);

  return (
    <div
      ref={alertRef}
      role="alert"
      tabIndex={-1}
      className="rounded-xl border border-rose-200 bg-[var(--color-danger-soft)] p-4 text-[var(--color-ink)] outline-none focus:ring-2 focus:ring-[var(--color-danger)]"
    >
      <div className="flex items-start gap-3">
        <AlertCircle
          className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-danger)]"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-1.5">
          <p className="text-sm font-semibold text-[var(--color-danger)] wrap-anywhere">
            {message_vi}
          </p>
          {hint_vi && (
            <p className="text-sm leading-relaxed text-[var(--color-ink)] wrap-anywhere">
              {hint_vi}
            </p>
          )}
          {onRetry && (
            <div className="pt-1">
              <button
                type="button"
                onClick={onRetry}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-rose-300 bg-[var(--color-surface)] px-4 py-2 text-sm font-semibold text-[var(--color-danger)] transition-colors hover:bg-rose-50"
              >
                <RefreshCw className="h-4 w-4" aria-hidden="true" />
                <span>{retryLabel}</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
