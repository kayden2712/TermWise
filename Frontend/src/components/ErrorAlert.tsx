import { useEffect, useRef } from "react";
import { AlertCircle, RotateCcw } from "lucide-react";
import type { ErrorResponse } from "../api/types";

export interface ErrorAlertProps {
  error: ErrorResponse;
  onRetry?: () => void;
  retryLabel?: string;
  autoFocus?: boolean;
}

export function ErrorAlert({
  error,
  onRetry,
  retryLabel = "Thử lại",
  autoFocus = true,
}: ErrorAlertProps) {
  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (autoFocus && alertRef.current) {
      alertRef.current.focus();
    }
  }, [error, autoFocus]);

  const hint = error.hint_vi?.trim() ?? "";

  return (
    <div
      ref={alertRef}
      role="alert"
      tabIndex={-1}
      className="rounded-xl border border-danger/30 bg-danger-soft p-4 text-ink shadow-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger"
    >
      <div className="flex items-start gap-3">
        <AlertCircle
          className="mt-0.5 h-5 w-5 shrink-0 text-danger"
          strokeWidth={1.75}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-danger wrap-anywhere">
            {error.message_vi}
          </p>
          {hint.length > 0 && (
            <p className="mt-1 text-sm text-ink-muted wrap-anywhere">{hint}</p>
          )}
          {onRetry && (
            <div className="mt-3">
              <button
                type="button"
                onClick={onRetry}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-danger/30 bg-surface px-4 py-2 text-sm font-medium text-danger transition-colors hover:bg-danger hover:text-white"
              >
                <RotateCcw
                  className="h-4 w-4 shrink-0"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <span>{retryLabel}</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
