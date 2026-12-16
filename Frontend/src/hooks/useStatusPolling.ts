import { useEffect, useRef, useState } from "react";
import { apiClient, toUserError } from "../api/client";
import type { ApiClient, ErrorResponse, StatusResponse } from "../api/types";

export interface UseStatusPollingOptions {
  sessionId: string | null;
  enabled: boolean;
  client?: Pick<ApiClient, "getStatus">;
  intervalMs?: number;
  onDone?: (status: StatusResponse) => void;
  onError?: (error: ErrorResponse, status: StatusResponse | null) => void;
}

export interface UseStatusPollingResult {
  status: StatusResponse | null;
  pollingError: ErrorResponse | null;
  isPolling: boolean;
}

const FALLBACK_JOB_ERROR: ErrorResponse = {
  message_vi: "Quá trình xử lý gặp lỗi không xác định.",
  hint_vi: "Hãy thử chạy lại hoặc kiểm tra tệp đầu vào.",
};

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

export function useStatusPolling(
  options: UseStatusPollingOptions
): UseStatusPollingResult {
  const {
    sessionId,
    enabled,
    client = apiClient,
    intervalMs = 1000,
    onDone,
    onError,
  } = options;

  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [pollingError, setPollingError] = useState<ErrorResponse | null>(null);
  const [isPolling, setIsPolling] = useState<boolean>(false);

  const clientRef = useRef(client);
  const onDoneRef = useRef(onDone);
  const onErrorRef = useRef(onError);
  clientRef.current = client;
  onDoneRef.current = onDone;
  onErrorRef.current = onError;

  useEffect(() => {
    if (!enabled || !sessionId) {
      setIsPolling(false);
      return;
    }

    let cancelled = false;
    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    let controller: AbortController | null = null;

    const scheduleNext = () => {
      if (cancelled) {
        return;
      }
      timeoutId = setTimeout(() => {
        timeoutId = null;
        void pollOnce();
      }, intervalMs);
    };

    const pollOnce = async () => {
      if (cancelled) {
        return;
      }
      controller = new AbortController();
      try {
        const res = await clientRef.current.getStatus(sessionId, controller.signal);
        if (cancelled) {
          return;
        }

        setStatus(res);

        if (res.state === "done") {
          cancelled = true;
          setIsPolling(false);
          onDoneRef.current?.(res);
          return;
        }

        if (res.state === "error") {
          cancelled = true;
          const err: ErrorResponse = res.error ?? { ...FALLBACK_JOB_ERROR };
          setPollingError(err);
          setIsPolling(false);
          onErrorRef.current?.(err, res);
          return;
        }

        scheduleNext();
      } catch (err) {
        if (cancelled || isAbortError(err)) {
          return;
        }
        cancelled = true;
        const userErr = toUserError(err);
        setPollingError(userErr);
        setIsPolling(false);
        onErrorRef.current?.(userErr, null);
      }
    };

    setPollingError(null);
    setStatus(null);
    setIsPolling(true);
    void pollOnce();

    return () => {
      cancelled = true;
      if (timeoutId !== null) {
        clearTimeout(timeoutId);
        timeoutId = null;
      }
      controller?.abort();
    };
  }, [sessionId, enabled, intervalMs]);

  return { status, pollingError, isPolling };
}
