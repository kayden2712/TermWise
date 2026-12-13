import type React from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Cpu, Film, Info } from "lucide-react";
import { ApiClientError, toApiClientError } from "../api/client";
import type { ApiClient, CandidatesResponse } from "../api/types";
import { useStatusPolling } from "../hooks/useStatusPolling";
import { formatAudioTime } from "./AudioWaveformPlayer";
import { ErrorAlert } from "./ErrorAlert";
import { StageTimeline } from "./StageTimeline";

export interface StepPrepareProps {
  api: Pick<ApiClient, "getStatus" | "getCandidates">;
  sessionId: string;
  useWiki: boolean;
  useTranscript: boolean;
  filename?: string;
  duration?: number;
  pollIntervalMs?: number;
  onPrepared: (data: CandidatesResponse) => void;
  onRetryPrepare: () => void | Promise<void>;
  onBack: () => void;
  headingRef?: React.RefObject<HTMLHeadingElement | null>;
}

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

export function StepPrepare({
  api,
  sessionId,
  useWiki,
  useTranscript,
  filename,
  duration,
  pollIntervalMs = 1000,
  onPrepared,
  onRetryPrepare,
  onBack,
  headingRef,
}: StepPrepareProps) {
  const [isFetchingCandidates, setIsFetchingCandidates] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [fetchError, setFetchError] = useState<ApiClientError | null>(null);
  const [isRetrying, setIsRetrying] = useState(false);

  const mountedRef = useRef(true);
  const fetchControllerRef = useRef<AbortController | null>(null);
  const apiRef = useRef(api);
  const onPreparedRef = useRef(onPrepared);
  const onRetryPrepareRef = useRef(onRetryPrepare);

  apiRef.current = api;
  onPreparedRef.current = onPrepared;
  onRetryPrepareRef.current = onRetryPrepare;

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
    setIsFetchingCandidates(false);
    setHasLoaded(false);
    setFetchError(null);
    setIsRetrying(false);
  }, [sessionId]);

  const milestones = useMemo(() => {
    const steps: string[] = ["đang chờ"];
    if (useWiki) {
      steps.push("tra cứu Wikipedia");
    }
    if (useTranscript) {
      steps.push("ASR thô", "trích thuật ngữ");
    }
    steps.push("hoàn tất");
    return steps;
  }, [useWiki, useTranscript]);

  const handleDone = useCallback(() => {
    fetchControllerRef.current?.abort();
    const controller = new AbortController();
    fetchControllerRef.current = controller;

    setIsFetchingCandidates(true);
    setFetchError(null);

    void apiRef.current
      .getCandidates(sessionId, controller.signal)
      .then((data) => {
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setHasLoaded(true);
        setIsFetchingCandidates(false);
        onPreparedRef.current(data);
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
        setIsFetchingCandidates(false);
      });
  }, [sessionId]);

  const {
    status,
    error: pollError,
    restart,
  } = useStatusPolling({
    sessionId,
    enabled: !hasLoaded && !isFetchingCandidates && !fetchError && !isRetrying,
    api,
    intervalMs: pollIntervalMs,
    onDone: handleDone,
  });

  const activeError = fetchError ?? pollError;
  const percent = toPercent(status?.progress);

  const handleRetry = useCallback(async () => {
    if (isRetrying) {
      return;
    }
    fetchControllerRef.current?.abort();
    fetchControllerRef.current = null;
    setFetchError(null);
    setHasLoaded(false);
    setIsFetchingCandidates(false);
    setIsRetrying(true);

    try {
      await onRetryPrepareRef.current();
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

  return (
    <div className="mx-auto w-full max-w-[680px] space-y-6 font-sans text-on-surface">
      <header className="space-y-2">
        <h1
          ref={headingRef}
          tabIndex={-1}
          className="text-2xl font-bold tracking-tight text-on-surface outline-none sm:text-3xl"
        >
          Đang chuẩn bị thuật ngữ
        </h1>
        <p className="text-sm leading-relaxed text-on-surface-variant">
          Hệ thống đang thu thập và lọc danh sách thuật ngữ ứng viên để bạn kiểm
          duyệt trước khi chuyển đổi toàn bộ bài giảng.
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
            retryLabel="Thử lại bước chuẩn bị"
          />

          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-card-border pt-4">
            <button
              type="button"
              onClick={onBack}
              className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-card-border bg-card-surface px-4 py-2 text-sm font-medium text-on-surface transition-colors hover:bg-surface-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            >
              <ArrowLeft className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Quay lại bước Chủ đề</span>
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
                {filename ?? "Chuẩn bị danh sách thuật ngữ"}
                {typeof duration === "number" && duration > 0 && (
                  <>
                    <span className="mx-1.5 text-on-surface-variant">·</span>
                    <span className="font-mono text-xs text-on-surface-variant tabular-nums">
                      {formatAudioTime(duration)}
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
            title="Tiến độ chuẩn bị"
            stage={status?.stage ?? "đang chờ"}
            progress={percent}
            milestones={milestones}
            subtitle={
              isFetchingCandidates
                ? "Đang tải danh sách thuật ngữ đề xuất..."
                : "Hệ thống đang tổng hợp các ứng viên thuật ngữ chuyên ngành."
            }
          />

          <footer className="flex items-center gap-2 border-t border-card-border pt-3 text-xs text-on-surface-variant">
            <Info className="h-4 w-4 shrink-0" aria-hidden="true" />
            <p>
              Vui lòng giữ tab này mở. Bảng duyệt thuật ngữ sẽ hiển thị ngay khi
              hoàn tất.
            </p>
          </footer>
        </div>
      )}
    </div>
  );
}
