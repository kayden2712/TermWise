import { useEffect, useRef } from "react";
import { AlertCircle, ArrowLeft, RefreshCw } from "lucide-react";

export interface ErrorAlertProps {
  message_vi: string;
  hint_vi?: string;
  onRetry?: () => void;
  retryLabel?: string;
  onBack?: () => void;
  backLabel?: string;
  autoFocus?: boolean;
}

export function ErrorAlert({
  message_vi,
  hint_vi,
  onRetry,
  retryLabel = "Thử lại",
  onBack,
  backLabel = "Quay lại",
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
      className="flex flex-col gap-4 rounded-xl border border-error bg-error-container p-4 text-on-error-container outline-none focus-visible:ring-2 focus-visible:ring-error"
    >
      <div className="flex items-start gap-3">
        <AlertCircle
          className="mt-0.5 h-5 w-5 shrink-0 text-error"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-2.5">
          <div className="space-y-0.5">
            <p className="text-[13px] font-semibold text-on-error-container">
              Nguyên nhân
            </p>
            <p className="text-sm leading-relaxed text-on-error-container wrap-anywhere text-pretty">
              {message_vi}
            </p>
          </div>

          {hint_vi && (
            <div className="space-y-0.5">
              <p className="text-[13px] font-semibold text-on-error-container">
                Hướng xử lý
              </p>
              <p className="text-sm leading-relaxed text-on-error-container/90 wrap-anywhere text-pretty">
                {hint_vi}
              </p>
            </div>
          )}
        </div>
      </div>

      {(onRetry || onBack) && (
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-error/40 pt-3">
          {onBack && (
            <button
              type="button"
              onClick={onBack}
              className="inline-flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border border-card-border bg-card-surface px-4 py-2 text-[13px] font-medium text-on-surface transition-colors duration-150 hover:bg-surface-elevated"
            >
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
              <span>{backLabel}</span>
            </button>
          )}
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-[13px] font-semibold text-on-primary transition-colors duration-150 hover:bg-primary-hover"
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              <span>{retryLabel}</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}
