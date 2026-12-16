// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  createApiClient,
  normalizeNfc,
  toUserError,
} from "../api/client";
import type {
  ApiClient,
  ErrorResponse,
  StatusResponse,
  TermDTO,
} from "../api/types";
import { useStatusPolling } from "../hooks/useStatusPolling";

class MockXMLHttpRequest {
  method = "";
  url = "";
  async = true;
  status = 0;
  responseText = "";
  sentBody: Document | XMLHttpRequestBodyInit | null = null;
  upload: { onprogress: ((ev: ProgressEvent) => void) | null } = {
    onprogress: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  ontimeout: (() => void) | null = null;

  open(method: string, url: string, async = true): void {
    this.method = method;
    this.url = url;
    this.async = async;
  }

  send(body?: Document | XMLHttpRequestBodyInit | null): void {
    this.sentBody = body ?? null;
  }

  emitProgress(loaded: number, total: number, lengthComputable = true): void {
    this.upload.onprogress?.({
      loaded,
      total,
      lengthComputable,
    } as ProgressEvent);
  }

  emitLoad(status: number, body: string): void {
    this.status = status;
    this.responseText = body;
    this.onload?.();
  }

  emitError(): void {
    this.onerror?.();
  }

  emitAbort(): void {
    this.onabort?.();
  }

  emitTimeout(): void {
    this.ontimeout?.();
  }
}

function makeJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeSampleTerm(overrides: Partial<TermDTO> = {}): TermDTO {
  return {
    term: "Gradient Descent",
    variants: ["gra đi en"],
    keep_english: true,
    vi_equivalent: null,
    source: "user",
    source_title: null,
    source_page: null,
    retrieved_at: null,
    score: null,
    ...overrides,
  };
}

describe("normalizeNfc and toUserError", () => {
  it("normalizes Vietnamese NFD text to NFC", () => {
    const nfd = "Kinh te\u0302\u0301";
    const expected = "Kinh tế";
    expect(nfd).not.toBe(expected);
    expect(normalizeNfc(nfd)).toBe(expected);
  });

  it("preserves Vietnamese message_vi and hint_vi for ApiClientError", () => {
    const err = new ApiClientError(
      "Tệp âm thanh vượt giới hạn dung lượng.",
      "Hãy chọn tệp nhỏ hơn 500 MB.",
      413
    );
    expect(err.status).toBe(413);
    expect(toUserError(err)).toEqual({
      message_vi: "Tệp âm thanh vượt giới hạn dung lượng.",
      hint_vi: "Hãy chọn tệp nhỏ hơn 500 MB.",
    });
  });

  it("never leaks raw English Error messages or unknown thrown values", () => {
    const rawErrors: unknown[] = [
      new Error("ECONNREFUSED 127.0.0.1:8000"),
      new TypeError("Failed to fetch"),
      "Internal Server Stack Trace",
      null,
      { detail: "Unhandled Python traceback" },
    ];

    for (const raw of rawErrors) {
      const userErr = toUserError(raw);
      expect(userErr.message_vi).toBe("Không thể kết nối tới máy chủ xử lý.");
      expect(userErr.hint_vi).toBe("Kiểm tra lại dịch vụ backend và thử lại.");
      expect(userErr.message_vi).not.toMatch(/ECONNREFUSED|Failed to fetch|traceback|Stack/i);
    }
  });
});

describe("createApiClient", () => {
  it("uploadAudioFile reports XHR upload progress (0 -> 50 -> 100%) and parses duration and filename", async () => {
    const mockXhr = new MockXMLHttpRequest();
    const client = createApiClient({
      baseUrl: "/api",
      xhrFactory: () => mockXhr as unknown as XMLHttpRequest,
    });

    const file = new File(["audio-bytes"], "bai-giang.mp3", { type: "audio/mpeg" });
    const progressEvents: Array<{ loaded: number; total: number; percent: number }> = [];

    const promise = client.uploadAudioFile("sess-123", file, (info) => {
      progressEvents.push(info);
    });

    expect(mockXhr.method).toBe("POST");
    expect(mockXhr.url).toBe("/api/sessions/sess-123/file");
    expect(mockXhr.sentBody).toBeInstanceOf(FormData);
    expect((mockXhr.sentBody as FormData).get("file")).toBe(file);

    mockXhr.emitProgress(0, 1000, true);
    mockXhr.emitProgress(500, 1000, true);
    mockXhr.emitProgress(500, 0, false); // ignored when not computable
    mockXhr.emitProgress(1000, 1000, true);
    mockXhr.emitLoad(200, JSON.stringify({ duration: 125.5, filename: "bai-giang.mp3" }));

    const result = await promise;
    expect(result).toEqual({ duration: 125.5, filename: "bai-giang.mp3" });
    expect(progressEvents).toEqual([
      { loaded: 0, total: 1000, percent: 0 },
      { loaded: 500, total: 1000, percent: 50 },
      { loaded: 1000, total: 1000, percent: 100 },
    ]);
  });

  it("uploadAudioFile rejects with ApiClientError preserving backend message_vi and hint_vi on HTTP 413 and 400", async () => {
    for (const status of [413, 400]) {
      const mockXhr = new MockXMLHttpRequest();
      const client = createApiClient({
        xhrFactory: () => mockXhr as unknown as XMLHttpRequest,
      });

      const file = new File(["bytes"], "lecture.mp4", { type: "video/mp4" });
      const promise = client.uploadAudioFile("sess-err", file);

      mockXhr.emitLoad(
        status,
        JSON.stringify({
          message_vi: `Lỗi tải tệp mã ${status}.`,
          hint_vi: "Kiểm tra lại định dạng hoặc dung lượng tệp.",
        })
      );

      await expect(promise).rejects.toBeInstanceOf(ApiClientError);
      try {
        await promise;
      } catch (err) {
        const apiErr = err as ApiClientError;
        expect(apiErr.status).toBe(status);
        expect(apiErr.message_vi).toBe(`Lỗi tải tệp mã ${status}.`);
        expect(apiErr.hint_vi).toBe("Kiểm tra lại định dạng hoặc dung lượng tệp.");
      }
    }
  });

  it("uploadAudioFile rejects with friendly Vietnamese ApiClientError on XHR error, abort, and timeout", async () => {
    const triggers: Array<(xhr: MockXMLHttpRequest) => void> = [
      (x) => x.emitError(),
      (x) => x.emitAbort(),
      (x) => x.emitTimeout(),
    ];

    for (const trigger of triggers) {
      const mockXhr = new MockXMLHttpRequest();
      const client = createApiClient({
        xhrFactory: () => mockXhr as unknown as XMLHttpRequest,
      });
      const file = new File(["bytes"], "lecture.mp3", { type: "audio/mpeg" });
      const promise = client.uploadAudioFile("sess-net", file);
      trigger(mockXhr);

      await expect(promise).rejects.toBeInstanceOf(ApiClientError);
      try {
        await promise;
      } catch (err) {
        const apiErr = err as ApiClientError;
        expect(apiErr.message_vi.length).toBeGreaterThan(0);
        expect(apiErr.hint_vi.length).toBeGreaterThan(0);
        expect(apiErr.status).toBe(0);
      }
    }
  });

  it("handles JSON & multipart endpoints and applies NFC normalization to Vietnamese NFD inputs", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    const client = createApiClient({
      baseUrl: "/api/",
      fetchImpl: fetchMock,
    });

    // 1. getDomains
    fetchMock.mockResolvedValueOnce(
      makeJsonResponse({
        domains: [{ id: "ai_ml", name: "ai_ml", term_count: 42 }],
      })
    );
    const ac = new AbortController();
    const domains = await client.getDomains(ac.signal);
    expect(domains.domains).toHaveLength(1);
    expect(fetchMock).toHaveBeenLastCalledWith("/api/domains", {
      method: "GET",
      signal: ac.signal,
    });

    // 2. createSession
    fetchMock.mockResolvedValueOnce(makeJsonResponse({ session_id: "abc123" }));
    const created = await client.createSession();
    expect(created).toEqual({ session_id: "abc123" });
    expect(fetchMock).toHaveBeenLastCalledWith("/api/sessions", {
      method: "POST",
    });

    // 3. uploadUserTerms
    fetchMock.mockResolvedValueOnce(makeJsonResponse({ count: 5 }));
    const termsFile = new File(["a,b"], "terms.csv", { type: "text/csv" });
    const termsRes = await client.uploadUserTerms("abc123", termsFile);
    expect(termsRes).toEqual({ count: 5 });
    const termsCall = fetchMock.mock.calls.at(-1)!;
    expect(termsCall[0]).toBe("/api/sessions/abc123/terms");
    expect(termsCall[1]?.method).toBe("POST");
    expect(termsCall[1]?.body).toBeInstanceOf(FormData);
    expect((termsCall[1]?.body as FormData).get("file")).toBe(termsFile);

    // 4. uploadReferenceDoc
    fetchMock.mockResolvedValueOnce(makeJsonResponse({ chars: 1200 }));
    const docFile = new File(["slide text"], "slides.txt", { type: "text/plain" });
    const docRes = await client.uploadReferenceDoc("abc123", docFile);
    expect(docRes).toEqual({ chars: 1200 });
    const docCall = fetchMock.mock.calls.at(-1)!;
    expect(docCall[0]).toBe("/api/sessions/abc123/doc");
    expect((docCall[1]?.body as FormData).get("file")).toBe(docFile);

    // 5. startPrepare with NFD Vietnamese topic
    const nfdTopic = "Kinh te\u0302\u0301 vi\u0303 mo\u0302";
    const nfcTopic = "Kinh tế vĩ mô";
    fetchMock.mockResolvedValueOnce(
      makeJsonResponse({ status: "queued", session_id: "abc123" }, 202)
    );
    const prepRes = await client.startPrepare("abc123", {
      topic: nfdTopic,
      use_wiki: true,
      use_transcript: true,
    });
    expect(prepRes).toEqual({ status: "queued", session_id: "abc123" });
    const prepCall = fetchMock.mock.calls.at(-1)!;
    expect(prepCall[0]).toBe("/api/sessions/abc123/prepare");
    expect(JSON.parse(prepCall[1]?.body as string)).toEqual({
      topic: nfcTopic,
      use_wiki: true,
      use_transcript: true,
    });

    // 6. getCandidates
    fetchMock.mockResolvedValueOnce(makeJsonResponse({ candidates: [], warnings: [] }));
    const cands = await client.getCandidates("abc123");
    expect(cands).toEqual({ candidates: [], warnings: [] });
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe("/api/sessions/abc123/candidates");

    // 7. saveGlossary with NFD domain, term, variants
    fetchMock.mockResolvedValueOnce(
      makeJsonResponse({ domain: nfcTopic, saved_count: 1, filename: "kinh_te.json" })
    );
    const nfdTerm = makeSampleTerm({
      term: "La\u0323m pha\u0301t",
      variants: ["la\u0323m pha\u0301t ke\u0301o da\u0300i"],
      vi_equivalent: "La\u0323m pha\u0301t",
    });
    const saveRes = await client.saveGlossary("abc123", {
      domain: nfdTopic,
      approved_terms: [nfdTerm],
    });
    expect(saveRes.saved_count).toBe(1);
    const saveBody = JSON.parse(fetchMock.mock.calls.at(-1)?.[1]?.body as string);
    expect(saveBody.domain).toBe(nfcTopic);
    expect(saveBody.approved_terms[0].term).toBe("Lạm phát");
    expect(saveBody.approved_terms[0].variants).toEqual(["lạm phát kéo dài"]);

    // 8. startRun with NFD domain & approved_terms
    fetchMock.mockResolvedValueOnce(
      makeJsonResponse({ status: "queued", session_id: "abc123" }, 202)
    );
    await client.startRun("abc123", {
      domain: nfdTopic,
      skip: false,
      keep_original: true,
      approved_terms: [nfdTerm],
      read_mode: "smooth",
    });
    const runCall = fetchMock.mock.calls.at(-1)!;
    expect(runCall[0]).toBe("/api/sessions/abc123/run");
    const runBody = JSON.parse(runCall[1]?.body as string);
    expect(runBody.domain).toBe(nfcTopic);
    expect(runBody.approved_terms[0].term).toBe("Lạm phát");
    expect(runBody.approved_terms[0].variants).toEqual(["lạm phát kéo dài"]);

    // 9. getStatus & getResult
    fetchMock.mockResolvedValueOnce(
      makeJsonResponse({
        stage: "asr",
        progress: 0.4,
        error: null,
        state: "running",
        job_type: "run",
      })
    );
    const status = await client.getStatus("abc123");
    expect(status.stage).toBe("asr");

    fetchMock.mockResolvedValueOnce(
      makeJsonResponse({
        raw: [],
        processed: [],
        paragraphs: [],
        replacements: [],
        summary: { overall: "", sections: [], keywords: [], questions: [], warnings: [] },
        warnings: [],
        duration: 10,
        files: ["srt", "vtt", "txt", "docx"],
        rtf: {},
      })
    );
    const result = await client.getResult("abc123");
    expect(result.files).toEqual(["srt", "vtt", "txt", "docx"]);

    // 10. deleteSession
    fetchMock.mockResolvedValueOnce(makeJsonResponse({ deleted: true, session_id: "abc123" }));
    const deleted = await client.deleteSession("abc123");
    expect(deleted).toEqual({ deleted: true, session_id: "abc123" });
    expect(fetchMock.mock.calls.at(-1)?.[1]?.method).toBe("DELETE");

    // 11. getDownloadUrl
    expect(client.getDownloadUrl("sess/1", "docx")).toBe("/api/sessions/sess%2F1/files/docx");
  });

  it("parses backend Vietnamese error payload on non-2xx fetch responses", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      makeJsonResponse(
        {
          message_vi: "Phiên làm việc không tồn tại.",
          hint_vi: "Hãy tải lại trang để tạo phiên mới.",
        },
        404
      )
    );
    const client = createApiClient({ fetchImpl: fetchMock });

    await expect(client.getStatus("missing")).rejects.toMatchObject({
      name: "ApiClientError",
      status: 404,
      message_vi: "Phiên làm việc không tồn tại.",
      hint_vi: "Hãy tải lại trang để tạo phiên mới.",
    });
  });
});

describe("useStatusPolling", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("polls until state === 'done', invokes onDone once, and stops polling", async () => {
    vi.useFakeTimers();

    const statuses: StatusResponse[] = [
      { stage: "queued", progress: 0, error: null, state: "queued", job_type: "prepare" },
      { stage: "wiki", progress: 0.5, error: null, state: "running", job_type: "prepare" },
      { stage: "done", progress: 1, error: null, state: "done", job_type: "prepare" },
    ];
    let callIdx = 0;
    const getStatus = vi.fn<ApiClient["getStatus"]>().mockImplementation(async () => {
      return statuses[Math.min(callIdx++, statuses.length - 1)];
    });
    const onDone = vi.fn();
    const onError = vi.fn();

    const { result, rerender } = renderHook(
      ({ cb }: { cb: (s: StatusResponse) => void }) =>
        useStatusPolling({
          sessionId: "s-1",
          enabled: true,
          client: { getStatus },
          intervalMs: 1000,
          onDone: cb,
          onError,
        }),
      { initialProps: { cb: (s: StatusResponse) => onDone(s) } }
    );

    // Poll 1 resolves immediately
    await act(async () => {
      await Promise.resolve();
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(result.current.status?.state).toBe("queued");
    expect(result.current.isPolling).toBe(true);

    // Changing onDone reference must NOT restart polling
    rerender({ cb: (s) => onDone(s) });
    expect(getStatus).toHaveBeenCalledTimes(1);

    // Poll 2 after 1000ms
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(getStatus).toHaveBeenCalledTimes(2);
    expect(result.current.status?.state).toBe("running");
    expect(result.current.isPolling).toBe(true);

    // Poll 3 after another 1000ms -> done
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(getStatus).toHaveBeenCalledTimes(3);
    expect(result.current.status?.state).toBe("done");
    expect(result.current.isPolling).toBe(false);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onDone).toHaveBeenCalledWith(statuses[2]);
    expect(onError).not.toHaveBeenCalled();

    // Advancing timers further should NOT trigger more polls
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(getStatus).toHaveBeenCalledTimes(3);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("stops and reports message_vi/hint_vi when status returns state === 'error'", async () => {
    vi.useFakeTimers();

    const backendErr: ErrorResponse = {
      message_vi: "Không thể nhận dạng âm thanh do tệp bị hỏng.",
      hint_vi: "Hãy thử xuất lại tệp sang định dạng MP3 hoặc WAV.",
    };
    const errorStatus: StatusResponse = {
      stage: "asr",
      progress: 0.2,
      error: backendErr,
      state: "error",
      job_type: "run",
    };

    const getStatus = vi.fn<ApiClient["getStatus"]>().mockResolvedValue(errorStatus);
    const onError = vi.fn();

    const { result } = renderHook(() =>
      useStatusPolling({
        sessionId: "s-err",
        enabled: true,
        client: { getStatus },
        intervalMs: 1000,
        onError,
      })
    );

    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.isPolling).toBe(false);
    expect(result.current.status).toEqual(errorStatus);
    expect(result.current.pollingError).toEqual(backendErr);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(backendErr, errorStatus);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
  });

  it("stops and reports friendly Vietnamese error on network rejection", async () => {
    vi.useFakeTimers();

    const getStatus = vi
      .fn<ApiClient["getStatus"]>()
      .mockRejectedValue(new Error("connect ECONNREFUSED 127.0.0.1:8000"));
    const onError = vi.fn();

    const { result } = renderHook(() =>
      useStatusPolling({
        sessionId: "s-net",
        enabled: true,
        client: { getStatus },
        intervalMs: 1000,
        onError,
      })
    );

    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.isPolling).toBe(false);
    expect(result.current.pollingError).toEqual({
      message_vi: "Không thể kết nối tới máy chủ xử lý.",
      hint_vi: "Kiểm tra lại dịch vụ backend và thử lại.",
    });
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(result.current.pollingError, null);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
  });

  it("aborts in-flight request cleanly on unmount with zero React warnings", async () => {
    vi.useFakeTimers();
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    let capturedSignal: AbortSignal | undefined;
    let rejectInFlight: ((reason?: unknown) => void) | undefined;

    const getStatus = vi.fn<ApiClient["getStatus"]>().mockImplementation(
      (_sessionId, signal) =>
        new Promise<StatusResponse>((_resolve, reject) => {
          capturedSignal = signal;
          rejectInFlight = reject;
          signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        })
    );
    const onDone = vi.fn();
    const onError = vi.fn();

    const { unmount } = renderHook(() =>
      useStatusPolling({
        sessionId: "s-unmount",
        enabled: true,
        client: { getStatus },
        intervalMs: 1000,
        onDone,
        onError,
      })
    );

    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(capturedSignal?.aborted).toBe(false);

    unmount();
    expect(capturedSignal?.aborted).toBe(true);

    // Ensure promise rejection settles cleanly with zero callbacks or console errors
    await act(async () => {
      rejectInFlight?.(new DOMException("Aborted", "AbortError"));
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(onDone).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(consoleErrorSpy).not.toHaveBeenCalled();
  });

  it("chains setTimeout after slow responses so polling requests never overlap", async () => {
    vi.useFakeTimers();

    let resolveFirst!: (val: StatusResponse) => void;
    const getStatus = vi
      .fn<ApiClient["getStatus"]>()
      .mockImplementationOnce(
        () =>
          new Promise<StatusResponse>((resolve) => {
            resolveFirst = resolve;
          })
      )
      .mockResolvedValueOnce({
        stage: "done",
        progress: 1,
        error: null,
        state: "done",
        job_type: "run",
      });

    const onDone = vi.fn();
    renderHook(() =>
      useStatusPolling({
        sessionId: "s-slow",
        enabled: true,
        client: { getStatus },
        intervalMs: 500,
        onDone,
      })
    );

    expect(getStatus).toHaveBeenCalledTimes(1);

    // Even after 3000ms (> 6x intervalMs), no overlapping poll fires while request 1 is in-flight
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);

    // Resolve request 1 -> second request should only fire after intervalMs (500ms)
    await act(async () => {
      resolveFirst({
        stage: "asr",
        progress: 0.5,
        error: null,
        state: "running",
        job_type: "run",
      });
      await Promise.resolve();
    });
    expect(getStatus).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(getStatus).toHaveBeenCalledTimes(2);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("falls back to Vietnamese error when state === 'error' has null error payload", async () => {
    vi.useFakeTimers();

    const errorStatus: StatusResponse = {
      stage: "error",
      progress: 0,
      error: null,
      state: "error",
      job_type: "prepare",
    };
    const getStatus = vi.fn<ApiClient["getStatus"]>().mockResolvedValue(errorStatus);
    const onError = vi.fn();

    const { result } = renderHook(() =>
      useStatusPolling({
        sessionId: "s-null-err",
        enabled: true,
        client: { getStatus },
        intervalMs: 1000,
        onError,
      })
    );

    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.isPolling).toBe(false);
    expect(result.current.pollingError).not.toBeNull();
    expect(result.current.pollingError?.message_vi.length).toBeGreaterThan(0);
    expect(result.current.pollingError?.hint_vi.length).toBeGreaterThan(0);
    expect(onError).toHaveBeenCalledWith(result.current.pollingError, errorStatus);
  });
});
