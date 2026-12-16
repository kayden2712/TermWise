import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { apiClient, toUserError } from "../api/client";
import type { ApiClient, CandidatesResponse, ErrorResponse } from "../api/types";
import { useStatusPolling } from "../hooks/useStatusPolling";
import { ErrorAlert } from "./ErrorAlert";
import { StageTimeline } from "./StageTimeline";

export interface StepPrepareProps {
  sessionId: string;
  useWiki: boolean;
  useTranscript: boolean;
  pollIntervalMs?: number;
  client?: Pick<ApiClient, "getStatus" | "getCandidates">;
  onPrepared: (data: CandidatesResponse) => void;
  onRetryPrepare: () => Promise<void> | void;
  onBack: () => void;
}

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

export function StepPrepare({
  sessionId,
  useWiki,
  useTranscript,
  pollIntervalMs,
  client = apiClient,
  onPrepared,
  onRetryPrepare,
  onBack,
}: StepPrepareProps) {
  const [error, setError] = useState<ErrorResponse | null>(null);
  const [isFetchingCandidates, setIsFetchingCandidates] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);
  const [isCompleted, setIsCompleted] = useState(false);

  const mountedRef = useRef(true);
  const prevSessionIdRef = useRef(sessionId);
  const candidatesControllerRef = useRef<AbortController | null>(null);

  const clientRef = useRef(client);
  const onPreparedRef = useRef(onPrepared);
  const onRetryPrepareRef = useRef(onRetryPrepare);
  clientRef.current = client;
  onPreparedRef.current = onPrepared;
  onRetryPrepareRef.current = onRetryPrepare;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      candidatesControllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (prevSessionIdRef.current !== sessionId) {
      prevSessionIdRef.current = sessionId;
      candidatesControllerRef.current?.abort();
      setError(null);
      setIsFetchingCandidates(false);
      setIsRetrying(false);
      setIsCompleted(false);
    }
  }, [sessionId]);

  const stages = useMemo(
    () => [
      "đang chờ",
      ...(useWiki ? ["tra cứu Wikipedia"] : []),
      ...(useTranscript ? ["ASR thô", "trích thuật ngữ"] : []),
      "hoàn tất",
    ],
    [useWiki, useTranscript]
  );

  const handleDone = useCallback(() => {
    if (!mountedRef.current) {
      return;
    }
    setIsFetchingCandidates(true);
    candidatesControllerRef.current?.abort();
    const controller = new AbortController();
    candidatesControllerRef.current = controller;

    void (async () => {
      try {
        const data = await clientRef.current.getCandidates(
          sessionId,
          controller.signal
        );
        if (!mountedRef.current || controller.signal.aborted) {
          return;
        }
        setIsCompleted(true);
        setIsFetchingCandidates(false);
        onPreparedRef.current(data);
      } catch (err) {
        if (
          !mountedRef.current ||
          controller.signal.aborted ||
          isAbortError(err)
        ) {
          return;
        }
        setError(toUserError(err));
        setIsFetchingCandidates(false);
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
    candidatesControllerRef.current?.abort();
    setError(null);
    setIsCompleted(false);
    setIsFetchingCandidates(false);
    setIsRetrying(true);
    try {
      await onRetryPrepareRef.current();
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

  const { status } = useStatusPolling({
    sessionId,
    enabled: !error && !isFetchingCandidates && !isRetrying && !isCompleted,
    client,
    intervalMs: pollIntervalMs,
    onDone: handleDone,
    onError: handlePollingError,
  });

  if (error) {
    return (
      <section className="space-y-4">
        <div className="space-y-1">
          <h2 className="font-serif text-xl font-semibold text-ink sm:text-2xl">
            Chuẩn bị thuật ngữ chưa hoàn tất
          </h2>
          <p className="text-sm text-ink-muted">
            Bạn có thể thử chạy lại bước chuẩn bị hoặc quay về bước Chủ đề để điều
            chỉnh tùy chọn.
          </p>
        </div>

        <ErrorAlert
          error={error}
          onRetry={() => {
            void handleRetry();
          }}
          retryLabel="Thử lại bước chuẩn bị"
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
            <span>Quay lại bước Chủ đề</span>
          </button>
        </div>
      </section>
    );
  }

  const subtitle = isFetchingCandidates
    ? "Đã hoàn tất chuẩn bị — đang tải danh sách thuật ngữ ứng viên..."
    : isRetrying
      ? "Đang khởi động lại quá trình chuẩn bị thuật ngữ..."
      : "Hệ thống đang tổng hợp thuật ngữ ứng viên để bạn kiểm duyệt trước khi chuyển đổi.";

  return (
    <StageTimeline
      title="Đang chuẩn bị thuật ngữ"
      subtitle={subtitle}
      stages={stages}
      currentStage={isRetrying ? "đang chờ" : (status?.stage ?? "đang chờ")}
      progress={
        isRetrying
          ? 0
          : isFetchingCandidates || isCompleted
            ? 1
            : (status?.progress ?? 0)
      }
    />
  );
}
