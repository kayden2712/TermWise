import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient, ApiClientError, toApiClientError } from "../api/client";
import type { ApiClient, StatusResponse } from "../api/types";

export interface UseStatusPollingOptions {
  sessionId: string | null;
  enabled: boolean;
  api?: Pick<ApiClient, "getStatus">;
  intervalMs?: number;
  onDone?: (status: StatusResponse) => void;
  onError?: (error: ApiClientError, status?: StatusResponse) => void;
}

export interface UseStatusPollingResult {
  status: StatusResponse | null;
  error: ApiClientError | null;
  isPolling: boolean;
  restart: () => void;
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

export function useStatusPolling(
  options: UseStatusPollingOptions
): UseStatusPollingResult {
  const { sessionId, enabled, api, intervalMs = 1000, onDone, onError } = options;

  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [isPolling, setIsPolling] = useState(false);
  const [runToken, setRunToken] = useState(0);

  const apiRef = useRef<Pick<ApiClient, "getStatus">>(api ?? apiClient);
  const onDoneRef = useRef(onDone);
  const onErrorRef = useRef(onError);

  apiRef.current = api ?? apiClient;
  onDoneRef.current = onDone;
  onErrorRef.current = onError;

  const restart = useCallback(() => {
    setStatus(null);
    setError(null);
    setRunToken((prev) => prev + 1);
  }, []);

  useEffect(() => {
    if (!enabled || !sessionId) {
      setIsPolling(false);
      return;
    }

    let cancelled = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let controller: AbortController | null = null;

    setError(null);
    setIsPolling(true);

    const pollOnce = async () => {
      if (cancelled) {
        return;
      }

      controller = new AbortController();
      const signal = controller.signal;

      try {
        const nextStatus = await apiRef.current.getStatus(sessionId, signal);
        if (cancelled || signal.aborted) {
          return;
        }

        setStatus(nextStatus);

        if (nextStatus.state === "done") {
          setIsPolling(false);
          onDoneRef.current?.(nextStatus);
          return;
        }

        if (nextStatus.state === "error") {
          const apiErr = new ApiClientError(
            nextStatus.error?.message_vi || "Quá trình xử lý gặp sự cố.",
            nextStatus.error?.hint_vi ?? "",
            500
          );
          setError(apiErr);
          setIsPolling(false);
          onErrorRef.current?.(apiErr, nextStatus);
          return;
        }

        timerId = setTimeout(() => {
          void pollOnce();
        }, intervalMs);
      } catch (err) {
        if (cancelled || signal.aborted || isAbortError(err)) {
          return;
        }
        const apiErr = toApiClientError(err);
        setError(apiErr);
        setIsPolling(false);
        onErrorRef.current?.(apiErr);
      }
    };

    void pollOnce();

    return () => {
      cancelled = true;
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
      if (controller !== null) {
        controller.abort();
        controller = null;
      }
    };
  }, [enabled, sessionId, intervalMs, runToken]);

  return { status, error, isPolling, restart };
}
