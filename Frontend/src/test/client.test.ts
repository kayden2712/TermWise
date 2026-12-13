// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  createApiClient,
  toApiClientError,
  type XhrLike,
} from "../api/client";
import type { StatusResponse, TermDTO } from "../api/types";
import { useStatusPolling } from "../hooks/useStatusPolling";

class MockXhr implements XhrLike {
  method = "";
  url = "";
  sentBody: FormData | null = null;
  aborted = false;
  status = 200;
  responseText = "";
  upload: { onprogress: ((ev: ProgressEvent) => void) | null } = {
    onprogress: null,
  };
  onload: ((ev: ProgressEvent) => void) | null = null;
  onerror: ((ev: ProgressEvent) => void) | null = null;
  onabort: ((ev: ProgressEvent) => void) | null = null;

  open(method: string, url: string): void {
    this.method = method;
    this.url = url;
  }

  send(body?: FormData | null): void {
    this.sentBody = body ?? null;
  }

  abort(): void {
    this.aborted = true;
    this.onabort?.(new ProgressEvent("abort"));
  }

  emitProgress(loaded: number, total: number, lengthComputable = true): void {
    this.upload.onprogress?.(
      new ProgressEvent("progress", { loaded, total, lengthComputable })
    );
  }

  emitLoad(status: number, responseText: string): void {
    this.status = status;
    this.responseText = responseText;
    this.onload?.(new ProgressEvent("load"));
  }

  emitError(): void {
    this.status = 0;
    this.onerror?.(new ProgressEvent("error"));
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function textResponse(body: string, status: number): Response {
  return new Response(body, {
    status,
    headers: { "Content-Type": "text/plain" },
  });
}

describe("ApiClientError & toApiClientError", () => {
  it("preserves ApiClientError instance and falls back to Vietnamese message for unknown errors", () => {
    const existing = new ApiClientError("Lỗi cụ thể", "Gợi ý cụ thể", 400);
    expect(toApiClientError(existing)).toBe(existing);
    expect(existing.name).toBe("ApiClientError");
    expect(existing.message).toBe("Lỗi cụ thể");
    expect(existing.message_vi).toBe("Lỗi cụ thể");
    expect(existing.hint_vi).toBe("Gợi ý cụ thể");
    expect(existing.status).toBe(400);

    const fallback = toApiClientError(new TypeError("Failed to fetch"));
    expect(fallback).toBeInstanceOf(ApiClientError);
    expect(fallback.status).toBe(0);
    expect(fallback.message_vi).toBe("Không thể kết nối tới máy chủ xử lý.");
    expect(fallback.hint_vi).toBe(
      "Hãy kiểm tra máy chủ backend đang chạy tại 127.0.0.1 và thử lại."
    );
  });
});

describe("createApiClient — XHR uploadAudioFile", () => {
  it("fires onProgress clamped to 0..100 and resolves FileUploadResponse", async () => {
    const mockXhr = new MockXhr();
    const client = createApiClient({ xhrFactory: () => mockXhr });
    const file = new File(["audio-bytes"], "bai-giang.mp3", {
      type: "audio/mpeg",
    });

    const progressEvents: Array<{ loaded: number; total: number; percent: number }> =
      [];
    const promise = client.uploadAudioFile("sess1", file, (info) => {
      progressEvents.push(info);
    });

    expect(mockXhr.method).toBe("POST");
    expect(mockXhr.url).toBe("/api/sessions/sess1/file");
    expect(mockXhr.sentBody).toBeInstanceOf(FormData);
    expect(mockXhr.sentBody?.get("file")).toBe(file);

    mockXhr.emitProgress(25, 100);
    mockXhr.emitProgress(120, 100); // overflow clamped to 100
    mockXhr.emitLoad(
      200,
      JSON.stringify({ duration: 123.45, filename: "bai-giang.mp3" })
    );

    const result = await promise;
    expect(result).toEqual({ duration: 123.45, filename: "bai-giang.mp3" });
    expect(progressEvents).toEqual([
      { loaded: 25, total: 100, percent: 25 },
      { loaded: 120, total: 100, percent: 100 },
    ]);
  });

  it("parses { message_vi, hint_vi } into ApiClientError on non-2xx XHR response", async () => {
    const mockXhr = new MockXhr();
    const client = createApiClient({ xhrFactory: () => mockXhr });
    const file = new File(["big"], "big.mp3", { type: "audio/mpeg" });

    const promise = client.uploadAudioFile("sess1", file);
    mockXhr.emitLoad(
      413,
      JSON.stringify({
        message_vi: "Tệp vượt quá giới hạn dung lượng.",
        hint_vi: "Hãy chọn tệp nhỏ hơn 500 MB.",
      })
    );

    await expect(promise).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiClientError);
      const apiErr = err as ApiClientError;
      expect(apiErr.status).toBe(413);
      expect(apiErr.message_vi).toBe("Tệp vượt quá giới hạn dung lượng.");
      expect(apiErr.hint_vi).toBe("Hãy chọn tệp nhỏ hơn 500 MB.");
      return true;
    });
  });

  it("rejects with Vietnamese ApiClientError on XHR network failure and non-JSON error", async () => {
    const mockXhr = new MockXhr();
    const client = createApiClient({ xhrFactory: () => mockXhr });
    const file = new File(["data"], "a.wav", { type: "audio/wav" });

    const promise = client.uploadAudioFile("sess1", file);
    mockXhr.emitError();

    await expect(promise).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiClientError);
      const apiErr = err as ApiClientError;
      expect(apiErr.status).toBe(0);
      expect(apiErr.message_vi).toContain("Không thể kết nối");
      return true;
    });

    const mockXhr2 = new MockXhr();
    const client2 = createApiClient({ xhrFactory: () => mockXhr2 });
    const promise2 = client2.uploadAudioFile("sess1", file);
    mockXhr2.emitLoad(500, "Internal Server Error Traceback");

    await expect(promise2).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiClientError);
      const apiErr = err as ApiClientError;
      expect(apiErr.status).toBe(500);
      expect(apiErr.message_vi).toBe("Yêu cầu không thành công (mã HTTP 500).");
      expect(apiErr.message_vi).not.toContain("Traceback");
      return true;
    });
  });
});

describe("createApiClient — fetch endpoints & download URL", () => {
  it("sends exact URLs, methods, and NFC-normalized topic/domain/terms", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchImpl: typeof fetch = vi.fn(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      calls.push({ url, init });

      if (url.endsWith("/domains")) {
        return jsonResponse({ domains: [{ id: "ai", name: "ai", term_count: 10 }] });
      }
      if (url === "/api/sessions" && init?.method === "POST") {
        return jsonResponse({ session_id: "s1" });
      }
      if (url.endsWith("/terms")) {
        return jsonResponse({ count: 5 });
      }
      if (url.endsWith("/doc")) {
        return jsonResponse({ chars: 420 });
      }
      if (url.endsWith("/prepare") || url.endsWith("/run")) {
        return jsonResponse({ status: "queued", session_id: "s1" }, 202);
      }
      if (url.endsWith("/candidates")) {
        return jsonResponse({ candidates: [], warnings: [] });
      }
      if (url.endsWith("/glossary")) {
        return jsonResponse({ domain: "y_hoc", saved_count: 1, filename: "y_hoc.json" });
      }
      if (url.endsWith("/status")) {
        return jsonResponse({
          stage: "asr",
          progress: 50,
          error: null,
          state: "running",
          job_type: "run",
        });
      }
      if (url.endsWith("/result")) {
        return jsonResponse({
          raw: [],
          processed: [],
          paragraphs: [],
          replacements: [],
          summary: { overall: "", sections: [], keywords: [], questions: [], warnings: [] },
          warnings: [],
          duration: 12,
          files: ["srt"],
          rtf: {},
        });
      }
      if (url.endsWith("/edits") && init?.method === "PUT") {
        return jsonResponse({ segments: [], paragraphs: [], updated: true });
      }
      if (init?.method === "DELETE") {
        return jsonResponse({ deleted: true, session_id: "s1" });
      }
      return jsonResponse({}, 404);
    });

    const client = createApiClient({ fetchImpl });

    const nfdTopic = "Trí tuệ nhân tạo".normalize("NFD");
    const nfdDomain = "Y học".normalize("NFD");
    const nfdTerm = "Học sâu".normalize("NFD");
    const nfdVariant = "học sâu".normalize("NFD");
    const sampleTerm: TermDTO = {
      term: nfdTerm,
      variants: [nfdVariant],
      keep_english: false,
      vi_equivalent: "Học sâu".normalize("NFD"),
      source: "user",
      source_title: null,
      source_page: null,
      retrieved_at: null,
      score: null,
    };

    const controller = new AbortController();
    await client.getDomains(controller.signal);
    await client.createSession();
    await client.uploadUserTerms("s1", new File(["a"], "terms.txt"));
    await client.uploadReferenceDoc("s1", new File(["b"], "doc.txt"));
    await client.startPrepare("s1", {
      topic: nfdTopic,
      use_wiki: true,
      use_transcript: false,
    });
    await client.getCandidates("s1", controller.signal);
    await client.saveGlossary("s1", {
      domain: nfdDomain,
      approved_terms: [sampleTerm],
    });
    await client.startRun("s1", {
      domain: nfdDomain,
      skip: false,
      keep_original: true,
      approved_terms: [sampleTerm],
      read_mode: "smooth",
    });
    await client.getStatus("s1", controller.signal);
    await client.getResult("s1", controller.signal);
    await client.updateEdits("s1", {
      segments: [{ id: 0, start: 0, end: 2, text: nfdTopic, words: null }],
      paragraphs: [{ start: 0, end: 2, text: nfdDomain }],
    });
    await client.deleteSession("s1");
    expect(client.getAudioUrl("s1")).toBe("/api/sessions/s1/audio");

    expect(calls.map((c) => `${c.init?.method ?? "GET"} ${c.url}`)).toEqual([
      "GET /api/domains",
      "POST /api/sessions",
      "POST /api/sessions/s1/terms",
      "POST /api/sessions/s1/doc",
      "POST /api/sessions/s1/prepare",
      "GET /api/sessions/s1/candidates",
      "POST /api/sessions/s1/glossary",
      "POST /api/sessions/s1/run",
      "GET /api/sessions/s1/status",
      "GET /api/sessions/s1/result",
      "PUT /api/sessions/s1/edits",
      "DELETE /api/sessions/s1",
    ]);

    const editsBody = JSON.parse(String(calls[10].init?.body));
    expect(editsBody.segments[0].text).toBe(nfdTopic.normalize("NFC"));
    expect(editsBody.paragraphs[0].text).toBe(nfdDomain.normalize("NFC"));

    // Check multipart FormData field "file" for terms and doc uploads
    expect(calls[2].init?.body).toBeInstanceOf(FormData);
    expect((calls[2].init?.body as FormData).get("file")).toBeInstanceOf(File);
    expect(calls[3].init?.body).toBeInstanceOf(FormData);
    expect((calls[3].init?.body as FormData).get("file")).toBeInstanceOf(File);

    // Check NFC normalization on prepare, glossary, and run JSON payloads
    const prepareBody = JSON.parse(String(calls[4].init?.body));
    expect(prepareBody.topic).toBe(nfdTopic.normalize("NFC"));
    expect(prepareBody.topic).not.toBe(nfdTopic);

    const glossaryBody = JSON.parse(String(calls[6].init?.body));
    expect(glossaryBody.domain).toBe(nfdDomain.normalize("NFC"));
    expect(glossaryBody.approved_terms[0].term).toBe(nfdTerm.normalize("NFC"));
    expect(glossaryBody.approved_terms[0].variants[0]).toBe(
      nfdVariant.normalize("NFC")
    );
    expect(glossaryBody.approved_terms[0].vi_equivalent).toBe(
      "Học sâu".normalize("NFC")
    );

    const runBody = JSON.parse(String(calls[7].init?.body));
    expect(runBody.domain).toBe(nfdDomain.normalize("NFC"));
    expect(runBody.approved_terms[0].term).toBe(nfdTerm.normalize("NFC"));
  });

  it("parses { message_vi, hint_vi } on JSON error and falls back to Vietnamese on non-JSON error", async () => {
    const fetchJsonErr: typeof fetch = vi.fn(async () =>
      jsonResponse(
        {
          message_vi: "Phiên làm việc không tồn tại.",
          hint_vi: "Vui lòng tạo phiên mới.",
        },
        404
      )
    );
    const client1 = createApiClient({ fetchImpl: fetchJsonErr });

    await expect(client1.getCandidates("missing")).rejects.toSatisfy(
      (err: unknown) => {
        expect(err).toBeInstanceOf(ApiClientError);
        const apiErr = err as ApiClientError;
        expect(apiErr.status).toBe(404);
        expect(apiErr.message_vi).toBe("Phiên làm việc không tồn tại.");
        expect(apiErr.hint_vi).toBe("Vui lòng tạo phiên mới.");
        return true;
      }
    );

    const fetchNonJsonErr: typeof fetch = vi.fn(async () =>
      textResponse("<html><body>502 Bad Gateway Traceback</body></html>", 502)
    );
    const client2 = createApiClient({ fetchImpl: fetchNonJsonErr });

    await expect(client2.getDomains()).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiClientError);
      const apiErr = err as ApiClientError;
      expect(apiErr.status).toBe(502);
      expect(apiErr.message_vi).toBe("Yêu cầu không thành công (mã HTTP 502).");
      expect(apiErr.hint_vi).toBe(
        "Vui lòng thử lại hoặc kiểm tra trạng thái máy chủ."
      );
      expect(apiErr.message_vi).not.toContain("Traceback");
      return true;
    });
  });

  it("builds download URLs via getDownloadUrl", () => {
    const client = createApiClient();
    expect(client.getDownloadUrl("abc", "srt")).toBe(
      "/api/sessions/abc/files/srt"
    );

    const custom = createApiClient({ baseUrl: "/custom-api/" });
    expect(custom.getDownloadUrl("abc", "docx")).toBe(
      "/custom-api/sessions/abc/files/docx"
    );
  });
});

describe("useStatusPolling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("polls until state === 'done', calls onDone once, and stops polling", async () => {
    const responses: StatusResponse[] = [
      { stage: "asr", progress: 25, error: null, state: "running", job_type: "run" },
      { stage: "summary", progress: 80, error: null, state: "running", job_type: "run" },
      { stage: "done", progress: 100, error: null, state: "done", job_type: "run" },
    ];
    let idx = 0;
    const getStatus = vi.fn(async () => responses[Math.min(idx++, responses.length - 1)]);
    const onDone = vi.fn();

    const { result } = renderHook(() =>
      useStatusPolling({
        sessionId: "s1",
        enabled: true,
        api: { getStatus },
        intervalMs: 1000,
        onDone,
      })
    );

    // First immediate poll resolves
    await act(async () => {
      await Promise.resolve();
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(result.current.status?.progress).toBe(25);
    expect(result.current.isPolling).toBe(true);
    expect(onDone).not.toHaveBeenCalled();

    // Advance 1000ms for second poll
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(getStatus).toHaveBeenCalledTimes(2);
    expect(result.current.status?.progress).toBe(80);
    expect(result.current.isPolling).toBe(true);

    // Advance 1000ms for third poll -> done
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(getStatus).toHaveBeenCalledTimes(3);
    expect(result.current.status?.state).toBe("done");
    expect(result.current.isPolling).toBe(false);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onDone).toHaveBeenCalledWith(responses[2]);

    // Advance more time — polling must remain stopped
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(getStatus).toHaveBeenCalledTimes(3);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("stops on state === 'error' and surfaces ApiClientError(message_vi, hint_vi)", async () => {
    const errorStatus: StatusResponse = {
      stage: "asr",
      progress: 40,
      error: {
        message_vi: "Không thể giải mã tệp âm thanh.",
        hint_vi: "Hãy kiểm tra định dạng tệp và thử lại.",
      },
      state: "error",
      job_type: "run",
    };
    const getStatus = vi.fn(async () => errorStatus);
    const onError = vi.fn();

    const { result } = renderHook(() =>
      useStatusPolling({
        sessionId: "s1",
        enabled: true,
        api: { getStatus },
        intervalMs: 1000,
        onError,
      })
    );

    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.isPolling).toBe(false);
    expect(result.current.error).toBeInstanceOf(ApiClientError);
    expect(result.current.error?.message_vi).toBe(
      "Không thể giải mã tệp âm thanh."
    );
    expect(result.current.error?.hint_vi).toBe(
      "Hãy kiểm tra định dạng tệp và thử lại."
    );
    expect(result.current.error?.status).toBe(500);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(result.current.error, errorStatus);

    // Must not poll again
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
  });

  it("aborts in-flight request and stops cleanly on unmount", async () => {
    const signals: AbortSignal[] = [];
    const getStatus = vi.fn((_sessionId: string, signal?: AbortSignal) => {
      if (signal) {
        signals.push(signal);
      }
      return new Promise<StatusResponse>(() => {
        // stays pending until aborted
      });
    });
    const onDone = vi.fn();
    const onError = vi.fn();

    const { unmount } = renderHook(() =>
      useStatusPolling({
        sessionId: "s1",
        enabled: true,
        api: { getStatus },
        intervalMs: 500,
        onDone,
        onError,
      })
    );

    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(signals).toHaveLength(1);
    expect(signals[0].aborted).toBe(false);

    unmount();

    expect(signals[0].aborted).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);
    expect(onDone).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  it("does not spuriously restart polling when callbacks change, and supports restart()", async () => {
    let callCount = 0;
    const getStatus = vi.fn(async (): Promise<StatusResponse> => {
      callCount += 1;
      return {
        stage: "asr",
        progress: callCount * 10,
        error: null,
        state: "running",
        job_type: "prepare",
      };
    });

    const { result, rerender } = renderHook(
      ({ cb }: { cb: (s: StatusResponse) => void }) =>
        useStatusPolling({
          sessionId: "s1",
          enabled: true,
          api: { getStatus },
          intervalMs: 1000,
          onDone: cb,
        }),
      { initialProps: { cb: vi.fn() } }
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(getStatus).toHaveBeenCalledTimes(1);

    // Rerender with brand new callback reference — must NOT trigger immediate re-poll
    rerender({ cb: vi.fn() });
    await act(async () => {
      await Promise.resolve();
    });
    expect(getStatus).toHaveBeenCalledTimes(1);

    // Calling restart() triggers an immediate fresh poll
    await act(async () => {
      result.current.restart();
      await Promise.resolve();
    });
    expect(getStatus).toHaveBeenCalledTimes(2);
  });

  it("prevents overlapping requests and stops on non-abort rejection", async () => {
    let resolveFirst: ((value: StatusResponse) => void) | null = null;
    let callNum = 0;
    const getStatus = vi.fn(() => {
      callNum += 1;
      if (callNum === 1) {
        return new Promise<StatusResponse>((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.reject(new TypeError("Failed to fetch"));
    });
    const onError = vi.fn();

    const { result } = renderHook(() =>
      useStatusPolling({
        sessionId: "s1",
        enabled: true,
        api: { getStatus },
        intervalMs: 1000,
        onError,
      })
    );

    expect(getStatus).toHaveBeenCalledTimes(1);

    // Even after 5 seconds while first request is still pending, no overlapping poll occurs
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(getStatus).toHaveBeenCalledTimes(1);

    // Resolve first request
    await act(async () => {
      resolveFirst?.({
        stage: "asr",
        progress: 30,
        error: null,
        state: "running",
        job_type: "run",
      });
      await Promise.resolve();
    });
    expect(result.current.status?.progress).toBe(30);

    // After intervalMs, second request runs and rejects with network error
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(getStatus).toHaveBeenCalledTimes(2);
    expect(result.current.isPolling).toBe(false);
    expect(result.current.error).toBeInstanceOf(ApiClientError);
    expect(result.current.error?.status).toBe(0);
    expect(onError).toHaveBeenCalledTimes(1);

    // Stops polling after network error
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(getStatus).toHaveBeenCalledTimes(2);
  });
});
