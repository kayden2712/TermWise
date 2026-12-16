import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Cpu,
  Download,
  FileText,
  Film,
  Info,
  RotateCcw,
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
  hasTopic?: boolean;
  filename?: string;
  duration?: number;
  pollIntervalMs?: number;
  onResultLoaded: (result: ResultResponse) => void;
  onRetryRun: () => void | Promise<void>;
  onBack: () => void;
  onComplete?: (payload: WizardCompletePayload) => void;
  onEndSession: () => void | Promise<void>;
  headingRef?: React.RefObject<HTMLHeadingElement | null>;
}

const CONVERT_MILESTONES_BASE: string[] = [
  "đang chờ",
  "tiền xử lý",
  "ASR",
  "khớp luật",
  "LLM",
  "xuất tệp",
  "hoàn tất",
];

const CONVERT_MILESTONES_WITH_TOPIC: string[] = [
  "đang chờ",
  "tra cứu thuật ngữ",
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
  hasTopic = false,
  filename,
  duration,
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
    const backLabel = "Quay lại chọn chủ đề";
    const milestones = hasTopic
      ? CONVERT_MILESTONES_WITH_TOPIC
      : CONVERT_MILESTONES_BASE;

    return (
      <div className="mx-auto w-full max-w-[680px] space-y-6 font-sans text-on-surface">
        <header className="space-y-2">
          <h1
            ref={headingRef}
            tabIndex={-1}
            className="text-2xl font-bold tracking-tight text-on-surface outline-none sm:text-3xl"
          >
            Đang chuyển đổi bài giảng
          </h1>
          <p className="text-sm leading-relaxed text-on-surface-variant">
            Hệ thống đang nhận dạng giọng nói, chuẩn hóa thuật ngữ chuyên ngành
            và xuất các định dạng tệp cho bạn.
          </p>
        </header>

        {activeError ? (
          <div className="space-y-4 rounded-xl border border-card-border bg-card-surface p-5">
            <ErrorAlert
              message_vi={activeError.message_vi}
              hint_vi={activeError.hint_vi}
              autoFocus
              onRetry={() => {
                void handleRetry();
              }}
              retryLabel="Thử lại chuyển đổi"
            />

            <div className="flex flex-wrap items-center justify-end gap-3 border-t border-card-border pt-4">
              <button
                type="button"
                onClick={onBack}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-card-border bg-card-surface px-4 py-2 text-sm font-medium text-on-surface transition-colors hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{backLabel}</span>
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-5 rounded-xl border border-card-border bg-card-surface p-5 sm:p-6">
            {/* File Summary Header (Stitch Screen 3) */}
            <div className="flex items-center justify-between gap-4 border-b border-card-border pb-4">
              <div className="flex min-w-0 items-center gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-amber-border bg-amber-tint text-on-amber-tint">
                  <Film className="h-4 w-4" aria-hidden="true" />
                </span>
                <p className="truncate text-sm font-medium text-on-surface">
                  {filename ?? "Đang xử lý tệp bài giảng"}
                  {typeof duration === "number" && duration > 0 && (
                    <>
                      <span className="mx-1.5 text-on-surface-variant">·</span>
                      <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                        {formatDuration(duration)}
                      </span>
                    </>
                  )}
                </p>
              </div>

              <span className="inline-flex shrink-0 items-center gap-1 rounded-md border border-amber-border bg-amber-tint px-2 py-0.5 text-xs font-medium text-on-amber-tint">
                <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Offline</span>
              </span>
            </div>

            <StageTimeline
              title="Tiến độ chuyển đổi"
              stage={status?.stage ?? "đang chờ"}
              progress={percent}
              milestones={milestones}
              subtitle={
                isFetchingResult
                  ? "Đang tải kết quả chuyển đổi..."
                  : "Thời gian xử lý phụ thuộc vào độ dài tệp âm thanh."
              }
            />

            <footer className="flex items-center gap-2 border-t border-card-border pt-3 text-xs text-on-surface-variant">
              <Info className="h-4 w-4 shrink-0" aria-hidden="true" />
              <p>
                Vui lòng giữ tab này mở. Bạn có thể mở Review Studio ngay khi
                quá trình chuyển đổi hoàn tất.
              </p>
            </footer>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-6 font-sans text-on-surface">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <CheckCircle2
              className="h-7 w-7 shrink-0 text-secondary-blue"
              aria-hidden="true"
            />
            <h1
              ref={headingRef}
              tabIndex={-1}
              className="text-2xl font-bold tracking-tight text-on-surface outline-none sm:text-3xl"
            >
              Chuyển đổi hoàn tất
            </h1>
          </div>

          {filename && (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-card-border bg-surface-elevated px-2.5 py-1 font-mono text-xs text-on-surface-variant">
              <Film className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span className="max-w-[260px] truncate">{filename}</span>
            </span>
          )}
        </div>
        <p className="text-sm leading-relaxed text-on-surface-variant">
          Bài giảng đã được chuyển đổi và chuẩn hóa thuật ngữ. Bạn có thể tải
          xuống các tệp kết quả hoặc mở Review Studio để xem lại và chỉnh sửa
          chi tiết.
        </p>
      </header>

      {/* 4 Stitch Metric Summary Cards */}
      <section aria-label="Thống kê kết quả">
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="flex flex-col gap-1 rounded-xl border border-card-border bg-card-surface p-4">
            <dt className="text-xs font-medium text-on-surface-variant">
              Thời lượng
            </dt>
            <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
              {formatDuration(result.duration)}
            </dd>
          </div>

          <div className="flex flex-col gap-1 rounded-xl border border-card-border bg-card-surface p-4">
            <dt className="text-xs font-medium text-on-surface-variant">
              Số câu
            </dt>
            <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
              {result.processed.length}
            </dd>
          </div>

          <div className="flex flex-col gap-1 rounded-xl border border-card-border bg-card-surface p-4">
            <dt className="text-xs font-medium text-on-surface-variant">
              Đoạn văn
            </dt>
            <dd className="font-mono text-2xl font-bold text-on-surface tabular-nums">
              {result.paragraphs.length}
            </dd>
          </div>

          <div className="flex flex-col gap-1 rounded-xl border border-amber-border bg-card-surface p-4">
            <dt className="flex items-center gap-1.5 text-xs font-medium text-on-amber-tint">
              <span
                className="h-2 w-2 rounded-full bg-primary"
                aria-hidden="true"
              />
              <span>Thuật ngữ chuẩn hóa</span>
            </dt>
            <dd className="font-mono text-2xl font-bold text-primary tabular-nums">
              {result.replacements.length}
            </dd>
          </div>
        </dl>
      </section>

      {result.warnings.length > 0 && (
        <section
          aria-label="Lưu ý khi xử lý"
          className="rounded-xl border border-amber-border bg-amber-tint p-4 text-on-surface"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle
              className="mt-0.5 h-5 w-5 shrink-0 text-on-amber-tint"
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1 space-y-1.5">
              <h2 className="text-sm font-semibold text-on-amber-tint">
                Lưu ý trong quá trình xử lý
              </h2>
              <ul className="list-disc space-y-1 pl-4 text-sm leading-relaxed text-on-surface">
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

      {/* 4 Stitch Mono Export Links */}
      <section aria-label="Tải xuống tệp kết quả" className="space-y-3">
        <h2 className="text-lg font-semibold text-on-surface">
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
                className="group flex min-h-[44px] items-center justify-between gap-3 rounded-xl border border-card-border bg-card-surface p-4 transition-colors hover:border-primary hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span
                    aria-hidden="true"
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-card-border bg-surface text-primary transition-colors group-hover:border-amber-border group-hover:bg-amber-tint"
                  >
                    <FileText className="h-5 w-5" />
                  </span>
                  <div className="min-w-0">
                    <span className="block font-mono text-sm font-semibold text-on-surface">
                      {meta.badge}
                    </span>
                    <span className="block text-xs leading-relaxed text-on-surface-variant">
                      {meta.description}
                    </span>
                  </div>
                </div>
                <Download
                  className="h-4 w-4 shrink-0 text-on-surface-variant transition-colors group-hover:text-primary"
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
            className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-lg bg-primary px-6 py-3 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary sm:w-auto"
          >
            <span>Xem lại &amp; chỉnh sửa chi tiết</span>
            <ArrowRight className="h-4 w-4 shrink-0" aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Spatially separated End Session control */}
      <div className="border-t border-card-border pt-6">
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
          <div className="flex flex-col gap-3 rounded-xl border border-error bg-error-container p-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm font-medium text-on-error-container">
              Xóa tệp tạm của phiên này và bắt đầu mới?
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={isEndingSession}
                onClick={() => {
                  void handleConfirmEnd();
                }}
                className="inline-flex min-h-[44px] items-center justify-center rounded-lg bg-error px-4 py-2 text-sm font-semibold text-on-primary transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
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
                className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-card-border bg-card-surface px-4 py-2 text-sm font-medium text-on-surface transition-colors hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-60"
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
            className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-card-border bg-card-surface px-4 py-2.5 text-sm font-medium text-on-surface-variant transition-colors hover:border-error hover:bg-error-container hover:text-on-error-container"
          >
            <RotateCcw className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Kết thúc phiên &amp; chuyển tệp mới</span>
          </button>
        )}
      </div>
    </div>
  );
}
