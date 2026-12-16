import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Download,
  FileText,
  Subtitles,
  Trash2,
} from "lucide-react";
import { apiClient, toUserError } from "../api/client";
import type {
  ApiClient,
  DownloadFormat,
  ErrorResponse,
  ResultResponse,
  WizardCompletePayload,
} from "../api/types";
import { useStatusPolling } from "../hooks/useStatusPolling";
import { formatDuration } from "../hooks/useWizardState";
import { ErrorAlert } from "./ErrorAlert";
import { StageTimeline } from "./StageTimeline";

export interface StepConvertProps {
  sessionId: string;
  result: ResultResponse | null;
  usedPrepare: boolean;
  pollIntervalMs?: number;
  client?: Pick<
    ApiClient,
    "getStatus" | "getResult" | "deleteSession" | "getDownloadUrl"
  >;
  onResultLoaded: (result: ResultResponse) => void;
  onRetryRun: () => Promise<void> | void;
  onBack: () => void;
  onComplete?: (payload: WizardCompletePayload) => void;
  onSessionEnded: () => void;
}

const CONVERT_STAGES = [
  "đang chờ",
  "tiền xử lý",
  "ASR",
  "khớp luật",
  "LLM",
  "xuất tệp",
  "hoàn tất",
] as const;

interface DownloadFormatSpec {
  format: DownloadFormat;
  label: string;
  description: string;
  kind: "subtitle" | "document";
}

const DOWNLOAD_FORMATS: readonly DownloadFormatSpec[] = [
  {
    format: "srt",
    label: ".SRT",
    description: "Phụ đề phổ biến (VLC, YouTube)",
    kind: "subtitle",
  },
  {
    format: "vtt",
    label: ".VTT",
    description: "Phụ đề web (HTML5)",
    kind: "subtitle",
  },
  {
    format: "txt",
    label: ".TXT",
    description: "Bản đọc văn bản thuần (UTF-8)",
    kind: "document",
  },
  {
    format: "docx",
    label: ".DOCX",
    description: "Tài liệu Word để chỉnh sửa",
    kind: "document",
  },
];

function isAbortError(err: unknown): boolean {
  if (err instanceof DOMException && err.name === "AbortError") {
    return true;
  }
  return (
    typeof err === "object" &&
    err !== null &&
    "name" in err &&
    (err as { name?: unknown }).name === "AbortError"
  );
}

export function StepConvert({
  sessionId,
  result,
  usedPrepare,
  pollIntervalMs,
  client = apiClient,
  onResultLoaded,
  onRetryRun,
  onBack,
  onComplete,
  onSessionEnded,
}: StepConvertProps) {
  const [error, setError] = useState<ErrorResponse | null>(null);
  const [isFetchingResult, setIsFetchingResult] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);
  const [hasLoadedResult, setHasLoadedResult] = useState(false);
  const [confirmingEnd, setConfirmingEnd] = useState(false);
  const [isEndingSession, setIsEndingSession] = useState(false);

  const mountedRef = useRef(true);
  const prevSessionIdRef = useRef(sessionId);
  const prevResultRef = useRef(result);
  const resultControllerRef = useRef<AbortController | null>(null);

  const clientRef = useRef(client);
  const onResultLoadedRef = useRef(onResultLoaded);
  const onRetryRunRef = useRef(onRetryRun);
  const onSessionEndedRef = useRef(onSessionEnded);
  clientRef.current = client;
  onResultLoadedRef.current = onResultLoaded;
  onRetryRunRef.current = onRetryRun;
  onSessionEndedRef.current = onSessionEnded;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      resultControllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (prevSessionIdRef.current !== sessionId) {
      prevSessionIdRef.current = sessionId;
      resultControllerRef.current?.abort();
      setError(null);
      setIsFetchingResult(false);
      setIsRetrying(false);
      setHasLoadedResult(false);
      setConfirmingEnd(false);
      setIsEndingSession(false);
    }
  }, [sessionId]);

  useEffect(() => {
    if (prevResultRef.current !== null && result === null) {
      setHasLoadedResult(false);
      setError(null);
    }
    prevResultRef.current = result;
  }, [result]);

  const handleDone = useCallback(() => {
    if (!mountedRef.current) {
      return;
    }
    setIsFetchingResult(true);
    resultControllerRef.current?.abort();
    const controller = new AbortController();
    resultControllerRef.current = controller;

    void (async () => {
      try {
        const res = await clientRef.current.getResult(
          sessionId,
          controller.signal
        );
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setHasLoadedResult(true);
        setIsFetchingResult(false);
        onResultLoadedRef.current(res);
      } catch (err) {
        if (
          !mountedRef.current ||
          controller.signal.aborted ||
          isAbortError(err)
        ) {
          return;
        }
        setError(toUserError(err));
        setIsFetchingResult(false);
      }
    })();
  }, [sessionId]);

  const handlePollingError = useCallback((err: ErrorResponse) => {
    if (!mountedRef.current) {
      return;
    }
    setError(err);
  }, []);

  const handleRetry = useCallback(async () => {
    resultControllerRef.current?.abort();
    setError(null);
    setHasLoadedResult(false);
    setIsFetchingResult(false);
    setIsRetrying(true);
    try {
      await onRetryRunRef.current();
      if (!mountedRef.current) {
        return;
      }
      setIsRetrying(false);
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(toUserError(err));
      setIsRetrying(false);
    }
  }, []);

  const handleConfirmEndSession = useCallback(async () => {
    if (isEndingSession) {
      return;
    }
    setIsEndingSession(true);
    try {
      await clientRef.current.deleteSession(sessionId);
    } catch {
      // Best-effort cleanup: proceed to reset client state even if session was already deleted (e.g. 404).
    } finally {
      if (mountedRef.current) {
        setIsEndingSession(false);
        setConfirmingEnd(false);
      }
      onSessionEndedRef.current();
    }
  }, [isEndingSession, sessionId]);

  const { status } = useStatusPolling({
    sessionId,
    enabled:
      result === null &&
      !error &&
      !isFetchingResult &&
      !isRetrying &&
      !hasLoadedResult,
    client,
    intervalMs: pollIntervalMs,
    onDone: handleDone,
    onError: handlePollingError,
  });

  if (result !== null) {
    const availableDownloads = DOWNLOAD_FORMATS.filter((item) =>
      result.files.includes(item.format)
    );

    const metrics = [
      { label: "Thời lượng", value: formatDuration(result.duration) },
      { label: "Đoạn phụ đề", value: String(result.processed.length) },
      { label: "Đoạn bản đọc", value: String(result.paragraphs.length) },
      {
        label: "Thuật ngữ đã chuẩn hóa",
        value: String(result.replacements.length),
      },
    ];

    return (
      <section className="rounded-xl border border-border bg-surface p-5 shadow-xs sm:p-6">
        {/* Calm celebratory header */}
        <div className="flex items-start gap-3.5">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-verified-soft text-verified">
            <CheckCircle2
              className="h-6 w-6"
              strokeWidth={1.75}
              aria-hidden="true"
            />
          </div>
          <div className="min-w-0 space-y-1">
            <h2 className="font-serif text-xl font-semibold text-ink sm:text-2xl">
              Chuyển đổi hoàn tất
            </h2>
            <p className="text-sm text-ink-muted">
              Bản phụ đề và bản đọc đã sẵn sàng để tải xuống hoặc xem lại chi
              tiết.
            </p>
          </div>
        </div>

        {/* 4 compact metric tiles */}
        <dl className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
          {metrics.map((metric) => (
            <div
              key={metric.label}
              className="rounded-xl border border-border bg-surface-muted/70 p-3.5"
            >
              <dt className="text-xs font-medium text-ink-muted">
                {metric.label}
              </dt>
              <dd className="mt-1 text-lg font-semibold text-ink tabular-nums sm:text-xl">
                {metric.value}
              </dd>
            </div>
          ))}
        </dl>

        {/* Warnings alert box */}
        {result.warnings.length > 0 && (
          <div
            role="status"
            className="mt-5 rounded-xl border border-warning/30 bg-warning-soft p-4"
          >
            <div className="flex items-start gap-3">
              <AlertTriangle
                className="mt-0.5 h-5 w-5 shrink-0 text-warning"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-warning">
                  Lưu ý trong quá trình xử lý
                </p>
                <ul className="mt-1.5 list-disc space-y-1 pl-5 text-sm text-ink">
                  {result.warnings.map((warning, index) => (
                    <li key={`${index}-${warning}`} className="wrap-anywhere">
                      {warning}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        )}

        {/* 2x2 Download Card Grid */}
        {availableDownloads.length > 0 && (
          <div className="mt-6 space-y-3">
            <h3 className="text-sm font-semibold text-ink">Tải xuống nhanh</h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {availableDownloads.map((item) => {
                const FormatIcon =
                  item.kind === "subtitle" ? Subtitles : FileText;
                return (
                  <a
                    key={item.format}
                    href={client.getDownloadUrl(sessionId, item.format)}
                    download
                    className="group flex min-h-[44px] items-center justify-between gap-3 rounded-xl border border-border bg-surface p-4 transition-colors hover:border-primary hover:bg-primary-soft/50"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-surface-muted text-primary transition-colors group-hover:bg-primary-soft">
                        <FormatIcon
                          className="h-5 w-5"
                          strokeWidth={1.75}
                          aria-hidden="true"
                        />
                      </span>
                      <div className="min-w-0">
                        <p className="text-sm font-bold text-ink">
                          {item.label}
                        </p>
                        <p className="text-xs text-ink-muted">
                          {item.description}
                        </p>
                      </div>
                    </div>
                    <Download
                      className="h-4 w-4 shrink-0 text-ink-muted transition-colors group-hover:text-primary"
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                  </a>
                );
              })}
            </div>
          </div>
        )}

        {/* Primary CTA (only when onComplete is provided) */}
        {onComplete && (
          <div className="mt-6">
            <button
              type="button"
              onClick={() => onComplete({ sessionId, result })}
              className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-xl bg-primary px-5 py-3 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover sm:w-auto"
            >
              <span>Xem lại &amp; chỉnh sửa chi tiết</span>
              <ArrowRight
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </button>
          </div>
        )}

        {/* Spatially separated destructive/reset section */}
        <div className="mt-6 border-t border-border pt-5">
          {!confirmingEnd ? (
            <button
              type="button"
              onClick={() => setConfirmingEnd(true)}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-border bg-surface px-4 py-2 text-sm font-medium text-ink-muted transition-colors hover:border-danger/40 hover:bg-danger-soft hover:text-danger"
            >
              <Trash2
                className="h-4 w-4 shrink-0"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span>Kết thúc phiên &amp; chuyển tệp mới</span>
            </button>
          ) : (
            <div
              role="group"
              aria-label="Xác nhận kết thúc phiên"
              className="rounded-xl border border-danger/30 bg-danger-soft/70 p-4"
            >
              <p className="text-sm font-medium text-ink">
                Xóa tệp tạm của phiên này và bắt đầu phiên mới?
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={isEndingSession}
                  onClick={() => {
                    void handleConfirmEndSession();
                  }}
                  className="inline-flex min-h-[44px] items-center justify-center rounded-lg bg-danger px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-danger/90 disabled:opacity-60"
                >
                  {isEndingSession ? "Đang dọn phiên..." : "Xác nhận kết thúc"}
                </button>
                <button
                  type="button"
                  disabled={isEndingSession}
                  onClick={() => setConfirmingEnd(false)}
                  className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-border bg-surface px-4 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-muted disabled:opacity-60"
                >
                  Hủy
                </button>
              </div>
            </div>
          )}
        </div>
      </section>
    );
  }

  if (error) {
    const backLabel = usedPrepare
      ? "Quay lại duyệt thuật ngữ"
      : "Quay lại bước Chủ đề";

    return (
      <section className="space-y-4">
        <div className="space-y-1">
          <h2 className="font-serif text-xl font-semibold text-ink sm:text-2xl">
            Chuyển đổi chưa hoàn tất
          </h2>
          <p className="text-sm text-ink-muted">
            Bạn có thể thử chạy lại bước chuyển đổi hoặc quay lại bước trước để
            điều chỉnh cấu hình.
          </p>
        </div>

        <ErrorAlert
          error={error}
          onRetry={() => {
            void handleRetry();
          }}
          retryLabel="Thử lại chuyển đổi"
        />

        <div className="flex flex-wrap items-center gap-3 pt-1">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-border bg-surface px-4 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-muted"
          >
            <ArrowLeft
              className="h-4 w-4 shrink-0"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>{backLabel}</span>
          </button>
        </div>
      </section>
    );
  }

  const subtitle = isFetchingResult
    ? "Đã xử lý xong — đang tải kết quả chuyển đổi..."
    : isRetrying
      ? "Đang khởi động lại quá trình chuyển đổi bài giảng..."
      : "Hệ thống đang chuyển đổi bản ghi thành phụ đề và bản đọc chuẩn thuật ngữ.";

  return (
    <StageTimeline
      title="Đang chuyển đổi bài giảng"
      subtitle={subtitle}
      stages={CONVERT_STAGES}
      currentStage={isRetrying ? "đang chờ" : (status?.stage ?? "đang chờ")}
      progress={
        isRetrying
          ? 0
          : isFetchingResult || hasLoadedResult
            ? 1
            : (status?.progress ?? 0)
      }
    />
  );
}
