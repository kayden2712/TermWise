import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  AlignLeft,
  ArrowLeft,
  ArrowRight,
  Captions,
  CheckCircle2,
  Clock,
  Download,
  FileText,
  RotateCcw,
  Sparkles,
} from "lucide-react";
import { ApiClientError, toApiClientError } from "../api/client";
import type {
  ApiClient,
  DownloadFormat,
  ResultResponse,
  WizardCompletePayload,
} from "../api/types";
import { useStatusPolling } from "../hooks/useStatusPolling";
import { ErrorAlert } from "./ErrorAlert";
import { StageTimeline } from "./StageTimeline";

export interface StepConvertProps {
  api: Pick<ApiClient, "getStatus" | "getResult" | "getDownloadUrl">;
  sessionId: string;
  result: ResultResponse | null;
  usedPrepare: boolean;
  pollIntervalMs?: number;
  onResultLoaded: (result: ResultResponse) => void;
  onRetryRun: () => void | Promise<void>;
  onBack: () => void;
  onComplete?: (payload: WizardCompletePayload) => void;
  onEndSession: () => void | Promise<void>;
  headingRef?: React.RefObject<HTMLHeadingElement | null>;
}

const CONVERT_MILESTONES: string[] = [
  "đang chờ",
  "tiền xử lý",
  "ASR",
  "khớp luật",
  "LLM",
  "xuất tệp",
  "hoàn tất",
];

const DOWNLOAD_FORMAT_META: Record<
  DownloadFormat,
  { badge: string; description: string }
> = {
  srt: {
    badge: ".SRT",
    description: "Phụ đề phổ biến (VLC, YouTube)",
  },
  vtt: {
    badge: ".VTT",
    description: "Phụ đề web (HTML5)",
  },
  txt: {
    badge: ".TXT",
    description: "Bản đọc văn bản thuần (UTF-8)",
  },
  docx: {
    badge: ".DOCX",
    description: "Tài liệu Word để chỉnh sửa",
  },
};

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function toPercent(progress: number | undefined): number {
  if (typeof progress !== "number" || Number.isNaN(progress)) {
    return 0;
  }
  return Math.round(progress <= 1 ? progress * 100 : progress);
}

function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return "00:00";
  }
  const totalSeconds = Math.round(seconds);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");
  if (hours > 0) {
    return `${String(hours).padStart(2, "0")}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

export function StepConvert({
  api,
  sessionId,
  result,
  usedPrepare,
  pollIntervalMs = 1000,
  onResultLoaded,
  onRetryRun,
  onBack,
  onComplete,
  onEndSession,
  headingRef,
}: StepConvertProps) {
  const [isFetchingResult, setIsFetchingResult] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [fetchError, setFetchError] = useState<ApiClientError | null>(null);
  const [isRetrying, setIsRetrying] = useState(false);

  const [confirmingEnd, setConfirmingEnd] = useState(false);
  const [isEndingSession, setIsEndingSession] = useState(false);
  const [endSessionError, setEndSessionError] = useState<ApiClientError | null>(
    null
  );

  const mountedRef = useRef(true);
  const fetchControllerRef = useRef<AbortController | null>(null);
  const apiRef = useRef(api);
  const onResultLoadedRef = useRef(onResultLoaded);
  const onRetryRunRef = useRef(onRetryRun);

  apiRef.current = api;
  onResultLoadedRef.current = onResultLoaded;
  onRetryRunRef.current = onRetryRun;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      fetchControllerRef.current?.abort();
      fetchControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    fetchControllerRef.current?.abort();
    fetchControllerRef.current = null;
    setIsFetchingResult(false);
    setHasLoaded(false);
    setFetchError(null);
    setIsRetrying(false);
    setConfirmingEnd(false);
    setIsEndingSession(false);
    setEndSessionError(null);
  }, [sessionId]);

  const handleDone = useCallback(() => {
    fetchControllerRef.current?.abort();
    const controller = new AbortController();
    fetchControllerRef.current = controller;

    setIsFetchingResult(true);
    setFetchError(null);

    void apiRef.current
      .getResult(sessionId, controller.signal)
      .then((res) => {
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setHasLoaded(true);
        setIsFetchingResult(false);
        onResultLoadedRef.current(res);
      })
      .catch((err: unknown) => {
        if (
          !mountedRef.current ||
          controller.signal.aborted ||
          isAbortError(err)
        ) {
          return;
        }
        setFetchError(toApiClientError(err));
        setIsFetchingResult(false);
      });
  }, [sessionId]);

  const {
    status,
    error: pollError,
    restart,
  } = useStatusPolling({
    sessionId,
    enabled:
      result === null &&
      !hasLoaded &&
      !isFetchingResult &&
      !fetchError &&
      !isRetrying,
    api,
    intervalMs: pollIntervalMs,
    onDone: handleDone,
  });

  const handleRetry = useCallback(async () => {
    if (isRetrying) {
      return;
    }
    fetchControllerRef.current?.abort();
    fetchControllerRef.current = null;
    setFetchError(null);
    setHasLoaded(false);
    setIsFetchingResult(false);
    setIsRetrying(true);

    try {
      await onRetryRunRef.current();
      if (!mountedRef.current) {
        return;
      }
      restart();
    } catch (err: unknown) {
      if (!mountedRef.current) {
        return;
      }
      setFetchError(toApiClientError(err));
    } finally {
      if (mountedRef.current) {
        setIsRetrying(false);
      }
    }
  }, [isRetrying, restart]);

  const handleConfirmEnd = useCallback(async () => {
    if (isEndingSession) {
      return;
    }
    setEndSessionError(null);
    setIsEndingSession(true);
    try {
      await onEndSession();
    } catch (err: unknown) {
      if (mountedRef.current) {
        setEndSessionError(toApiClientError(err));
      }
    } finally {
      if (mountedRef.current) {
        setIsEndingSession(false);
      }
    }
  }, [isEndingSession, onEndSession]);

  if (result === null) {
    const activeError = fetchError ?? pollError;
    const percent = toPercent(status?.progress);
    const backLabel = usedPrepare
      ? "Quay lại duyệt thuật ngữ"
      : "Quay lại chọn chủ đề";

    return (
      <div className="space-y-6 font-sans text-[var(--color-ink)]">
        <header className="space-y-2">
          <h1
            ref={headingRef}
            tabIndex={-1}
            className="font-serif text-2xl font-semibold tracking-tight text-[var(--color-ink)] outline-none sm:text-3xl"
          >
            Đang chuyển đổi bài giảng
          </h1>
          <p className="text-sm leading-relaxed text-[var(--color-ink-muted)]">
            Hệ thống đang nhận dạng giọng nói, chuẩn hóa thuật ngữ chuyên ngành
            và xuất các định dạng tệp cho bạn.
          </p>
        </header>

        {activeError ? (
          <div className="space-y-4">
            <ErrorAlert
              message_vi={activeError.message_vi}
              hint_vi={activeError.hint_vi}
              autoFocus
              onRetry={() => {
                void handleRetry();
              }}
              retryLabel="Thử lại chuyển đổi"
            />

            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={onBack}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2.5 text-sm font-medium text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)]"
              >
                <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{backLabel}</span>
              </button>
            </div>
          </div>
        ) : (
          <StageTimeline
            title="Tiến độ chuyển đổi"
            stage={status?.stage ?? "đang chờ"}
            progress={percent}
            milestones={CONVERT_MILESTONES}
            subtitle={
              isFetchingResult
                ? "Đang tải kết quả chuyển đổi..."
                : "Thời gian xử lý phụ thuộc vào độ dài tệp âm thanh."
            }
          />
        )}
      </div>
    );
  }

  const metrics = [
    {
      label: "Thời lượng",
      value: formatDuration(result.duration),
      icon: Clock,
    },
    {
      label: "Đoạn phụ đề",
      value: String(result.processed.length),
      icon: Captions,
    },
    {
      label: "Đoạn bản đọc",
      value: String(result.paragraphs.length),
      icon: AlignLeft,
    },
    {
      label: "Thuật ngữ đã chuẩn hóa",
      value: String(result.replacements.length),
      icon: Sparkles,
    },
  ];

  return (
    <div className="space-y-6 font-sans text-[var(--color-ink)]">
      <header className="space-y-2">
        <div className="flex items-center gap-2.5">
          <CheckCircle2
            className="h-7 w-7 shrink-0 text-[var(--color-verified)]"
            aria-hidden="true"
          />
          <h1
            ref={headingRef}
            tabIndex={-1}
            className="font-serif text-2xl font-semibold tracking-tight text-[var(--color-ink)] outline-none sm:text-3xl"
          >
            Chuyển đổi hoàn tất
          </h1>
        </div>
        <p className="text-sm leading-relaxed text-[var(--color-ink-muted)]">
          Bài giảng đã được chuyển đổi và chuẩn hóa thuật ngữ. Bạn có thể tải
          xuống các tệp kết quả hoặc tiếp tục xem lại chi tiết.
        </p>
      </header>

      <section aria-label="Thống kê kết quả">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {metrics.map((metric) => {
            const Icon = metric.icon;
            return (
              <div
                key={metric.label}
                className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 shadow-xs"
              >
                <dt className="flex items-center gap-1.5 text-xs font-medium text-[var(--color-ink-muted)]">
                  <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{metric.label}</span>
                </dt>
                <dd className="mt-1.5 text-xl font-semibold text-[var(--color-ink)] tabular-nums">
                  {metric.value}
                </dd>
              </div>
            );
          })}
        </dl>
      </section>

      {result.warnings.length > 0 && (
        <section
          aria-label="Lưu ý khi xử lý"
          className="rounded-xl border border-amber-200 bg-[var(--color-warning-soft)] p-4 text-[var(--color-ink)]"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle
              className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-warning)]"
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1 space-y-1.5">
              <h2 className="text-sm font-semibold text-[var(--color-warning)]">
                Lưu ý trong quá trình xử lý
              </h2>
              <ul className="list-disc space-y-1 pl-4 text-sm leading-relaxed text-[var(--color-ink)]">
                {result.warnings.map((warning, idx) => (
                  <li key={`${idx}-${warning}`} className="wrap-anywhere">
                    {warning}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>
      )}

      <section aria-label="Tải xuống tệp kết quả" className="space-y-3">
        <h2 className="font-serif text-lg font-semibold text-[var(--color-ink)]">
          Tải xuống tệp kết quả
        </h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {result.files.map((fmt) => {
            const meta = DOWNLOAD_FORMAT_META[fmt] ?? {
              badge: `.${fmt.toUpperCase()}`,
              description: "Tệp kết quả chuyển đổi",
            };
            const href = api.getDownloadUrl(sessionId, fmt);

            return (
              <a
                key={fmt}
                href={href}
                download
                className="group flex min-h-[44px] items-center justify-between gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 transition-colors hover:border-[var(--color-primary)] hover:bg-[var(--color-primary-soft)]"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span
                    aria-hidden="true"
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[var(--color-surface-muted)] text-[var(--color-primary)] transition-colors group-hover:bg-[var(--color-surface)]"
                  >
                    <FileText className="h-5 w-5" />
                  </span>
                  <div className="min-w-0">
                    <span className="block text-sm font-semibold text-[var(--color-ink)]">
                      {meta.badge}
                    </span>
                    <span className="block text-xs leading-relaxed text-[var(--color-ink-muted)]">
                      {meta.description}
                    </span>
                  </div>
                </div>
                <Download
                  className="h-4 w-4 shrink-0 text-[var(--color-ink-muted)] transition-colors group-hover:text-[var(--color-primary)]"
                  aria-hidden="true"
                />
              </a>
            );
          })}
        </div>
      </section>

      {onComplete && (
        <div className="pt-1">
          <button
            type="button"
            onClick={() => onComplete({ sessionId, result })}
            className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-xl bg-[var(--color-primary)] px-6 py-3 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-[var(--color-primary-hover)] sm:w-auto"
          >
            <span>Xem lại &amp; chỉnh sửa chi tiết</span>
            <ArrowRight className="h-4 w-4 shrink-0" aria-hidden="true" />
          </button>
        </div>
      )}

      <div className="border-t border-[var(--color-border)] pt-6">
        {endSessionError && (
          <div className="mb-4">
            <ErrorAlert
              message_vi={endSessionError.message_vi}
              hint_vi={endSessionError.hint_vi}
              autoFocus
            />
          </div>
        )}

        {confirmingEnd ? (
          <div className="flex flex-col gap-3 rounded-xl border border-rose-200 bg-[var(--color-danger-soft)] p-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm font-medium text-[var(--color-ink)]">
              Xóa tệp tạm của phiên này và bắt đầu mới?
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={isEndingSession}
                onClick={() => {
                  void handleConfirmEnd();
                }}
                className="inline-flex min-h-[44px] items-center justify-center rounded-lg bg-[var(--color-danger)] px-4 py-2 text-sm font-semibold text-white transition-colors hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isEndingSession ? "Đang kết thúc..." : "Xác nhận kết thúc"}
              </button>
              <button
                type="button"
                disabled={isEndingSession}
                onClick={() => {
                  setConfirmingEnd(false);
                  setEndSessionError(null);
                }}
                className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2 text-sm font-medium text-[var(--color-ink)] transition-colors hover:bg-[var(--color-surface-muted)] disabled:cursor-not-allowed disabled:opacity-60"
              >
                Hủy
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => {
              setConfirmingEnd(true);
              setEndSessionError(null);
            }}
            className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-2.5 text-sm font-medium text-[var(--color-ink-muted)] transition-colors hover:border-rose-300 hover:bg-[var(--color-danger-soft)] hover:text-[var(--color-danger)]"
          >
            <RotateCcw className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Kết thúc phiên &amp; chuyển tệp mới</span>
          </button>
        )}
      </div>
    </div>
  );
}
