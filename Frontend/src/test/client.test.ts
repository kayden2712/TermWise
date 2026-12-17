// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  createApiClient,
  toApiClientError,
  type XhrLike,
} from "../api/client";
import type {
  EvalScoreResponse,
  ExperimentResultsPayload,
  StatusResponse,
} from "../api/types";
import {
  buildRunPayload,
  initialWizardState,
  wizardReducer,
} from "../hooks/useWizardState";
import { useStatusPolling } from "../hooks/useStatusPolling";
import {
  buildEvalCsv,
  buildExperimentsCsv,
  parseUploadedExperimentJson,
  triggerTextDownload,
} from "../utils/evalExport";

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
  it("sends exact URLs, methods, and NFC-normalized topic", async () => {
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
      if (url.endsWith("/run")) {
        return jsonResponse({ status: "queued", session_id: "s1" }, 202);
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

    const controller = new AbortController();
    await client.getDomains(controller.signal);
    await client.createSession();
    await client.uploadUserTerms("s1", new File(["a"], "terms.txt"));
    await client.startRun("s1", {
      topic: nfdTopic,
      keep_original: true,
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
      "POST /api/sessions/s1/run",
      "GET /api/sessions/s1/status",
      "GET /api/sessions/s1/result",
      "PUT /api/sessions/s1/edits",
      "DELETE /api/sessions/s1",
    ]);

    // Check multipart FormData field "file" for terms upload
    expect(calls[2].init?.body).toBeInstanceOf(FormData);
    expect((calls[2].init?.body as FormData).get("file")).toBeInstanceOf(File);

    // Check NFC normalization on run and edits JSON payloads
    const runBody = JSON.parse(String(calls[3].init?.body));
    expect(runBody.topic).toBe(nfdTopic.normalize("NFC"));
    expect(runBody.topic).not.toBe(nfdTopic);

    const editsBody = JSON.parse(String(calls[6].init?.body));
    expect(editsBody.segments[0].text).toBe(nfdTopic.normalize("NFC"));
    expect(editsBody.paragraphs[0].text).toBe(nfdDomain.normalize("NFC"));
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

    await expect(client1.getResult("missing")).rejects.toSatisfy(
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
        job_type: "run",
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

describe("createApiClient — evaluation & experiment endpoints", () => {
  it("calls scoreEvaluation, listExperiments, and getExperimentRun with encoded runId and NFC normalization", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const sampleScoreResponse: EvalScoreResponse = {
      wer: 0.05,
      terms: {
        mode: "count",
        overall: {
          wrong: 1,
          precision: 0.9,
          recall: 0.95,
          f1: 0.924,
          tp: 19,
          fp: 1,
          fn: 0,
        },
        system: {
          wrong: 0,
          precision: 1,
          recall: 1,
          f1: 1,
          tp: 10,
          fp: 0,
          fn: 0,
        },
        hidden: {
          wrong: 1,
          precision: 0.9,
          recall: 1,
          f1: 0.947,
          tp: 9,
          fp: 1,
          fn: 0,
        },
        missing_terms: [],
        extra_terms: [],
      },
      timing: {
        avg_error_s: 0.12,
        max_error_s: 0.35,
        within_0_2s_ratio: 0.85,
        within_0_5s_ratio: 1,
        num_segments: 10,
        status: "good",
        segments: [],
      },
      summary: {
        overall_rouge: { rouge1: 0.72, rougeL: 0.65 },
        toc: {
          ref_count: 2,
          hyp_count: 2,
          avg_time_error_s: 1.5,
          title_rouge1: 0.8,
          title_rougeL: 0.75,
          matches: [],
        },
      },
      label_warnings: [],
      meta: {
        source: "manual",
        session_id: null,
        evaluated_at: "2026-12-16T14:00:00+00:00",
      },
    };

    const samplePayload: ExperimentResultsPayload = {
      metadata: {
        split: "test",
        num_items: 4,
        configs: ["C0", "C5"],
        created_at: "2026-12-16T12:00:00+00:00",
      },
      summary_rows: [
        {
          config: "C0",
          num_items: 4,
          wer: 0.2,
          term_wrong: 8,
          term_precision: 0.7,
          term_recall: 0.65,
          term_f1: 0.674,
          timing_error_s: 0.4,
          rouge1: 0.5,
          rougeL: 0.45,
          rtf_total: 0.3,
          rtf_asr_raw: 0.2,
          estimated_cost_usd: 0.01,
        },
      ],
      items: {},
    };

    const fetchImpl: typeof fetch = vi.fn(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      calls.push({ url, init });

      if (url === "/api/eval/score" && init?.method === "POST") {
        return jsonResponse(sampleScoreResponse);
      }
      if (url === "/api/eval/experiments" && init?.method === "GET") {
        return jsonResponse({
          runs: [
            {
              run_id: "run 1/v2",
              created_at: "2026-12-16T12:00:00+00:00",
              split: "test",
              num_items: 4,
              configs: ["C0", "C5"],
            },
          ],
        });
      }
      if (
        url === "/api/eval/experiments/run%201%2Fv2" &&
        init?.method === "GET"
      ) {
        return jsonResponse(samplePayload);
      }
      return jsonResponse({}, 404);
    });

    const client = createApiClient({ fetchImpl });
    const controller = new AbortController();
    const nfdText = "Tiếng Việt".normalize("NFD");

    const scoreRes = await client.scoreEvaluation?.({
      hyp_text: nfdText,
      ref_text: nfdText,
      hyp_toc: [{ start: 0, title: nfdText }],
    });
    const listRes = await client.listExperiments?.(controller.signal);
    const runRes = await client.getExperimentRun?.("run 1/v2", controller.signal);

    expect(scoreRes).toEqual(sampleScoreResponse);
    expect(listRes?.runs).toHaveLength(1);
    expect(runRes).toEqual(samplePayload);

    expect(calls.map((c) => `${c.init?.method ?? "GET"} ${c.url}`)).toEqual([
      "POST /api/eval/score",
      "GET /api/eval/experiments",
      "GET /api/eval/experiments/run%201%2Fv2",
    ]);
    expect(calls[1].init?.signal).toBe(controller.signal);
    expect(calls[2].init?.signal).toBe(controller.signal);

    const scoreBody = JSON.parse(String(calls[0].init?.body));
    expect(scoreBody.hyp_text).toBe("Tiếng Việt");
    expect(scoreBody.ref_text).toBe("Tiếng Việt");
    expect(scoreBody.hyp_toc[0].title).toBe("Tiếng Việt");
  });
});

describe("evalExport utilities", () => {
  it("buildEvalCsv starts with UTF-8 BOM and serializes WER, term F1, timing, ROUGE, and escaped cells", () => {
    const report: EvalScoreResponse = {
      wer: 0.125,
      terms: {
        mode: "count",
        overall: {
          wrong: 3,
          precision: 0.85,
          recall: 0.9,
          f1: 0.874,
          tp: 17,
          fp: 2,
          fn: 1,
        },
        system: {
          wrong: 1,
          precision: 0.9,
          recall: 1,
          f1: 0.947,
          tp: 9,
          fp: 1,
          fn: 0,
        },
        hidden: {
          wrong: 2,
          precision: 0.8,
          recall: 0.8,
          f1: 0.8,
          tp: 8,
          fp: 1,
          fn: 1,
        },
        missing_terms: [],
        extra_terms: [],
      },
      timing: {
        avg_error_s: 0.18,
        max_error_s: 0.42,
        within_0_2s_ratio: 0.75,
        within_0_5s_ratio: 1,
        num_segments: 40,
        status: "good",
        segments: [],
      },
      summary: {
        overall_rouge: { rouge1: 0.68, rougeL: 0.61 },
        toc: {
          ref_count: 5,
          hyp_count: 5,
          avg_time_error_s: 1.25,
          title_rouge1: 0.82,
          title_rougeL: 0.77,
          matches: [],
        },
      },
      label_warnings: ['Cảnh báo "nhãn", dòng 1\nchi tiết'],
      meta: {
        source: "manual",
        session_id: null,
        evaluated_at: "2026-12-16T14:00:00Z",
      },
    };

    const csv = buildEvalCsv(report);
    expect(csv.startsWith("\uFEFF")).toBe(true);
    expect(csv).toContain("L2,wer,0.125");
    expect(csv).toContain("L4,term_overall_f1,0.874");
    expect(csv).toContain("L4,term_system_f1,0.947");
    expect(csv).toContain("L4,term_hidden_f1,0.8");
    expect(csv).toContain("L3,timing_avg_error_s,0.18");
    expect(csv).toContain("L3,timing_max_error_s,0.42");
    expect(csv).toContain("L3,timing_within_0_2s_ratio,0.75");
    expect(csv).toContain("L3,timing_within_0_5s_ratio,1");
    expect(csv).toContain("L3,timing_status,good");
    expect(csv).toContain("L5,summary_rouge1,0.68");
    expect(csv).toContain("L5,summary_rougeL,0.61");
    expect(csv).toContain("L5,toc_title_rouge1,0.82");
    expect(csv).toContain("L5,toc_title_rougeL,0.77");
    expect(csv).toContain("L5,toc_avg_time_error_s,1.25");
    expect(csv).toContain('"Cảnh báo ""nhãn"", dòng 1\nchi tiết"');
  });

  it("buildExperimentsCsv starts with UTF-8 BOM and uses SUMMARY_CSV_COLUMNS", () => {
    const payload: ExperimentResultsPayload = {
      metadata: { split: "test" },
      summary_rows: [
        {
          config: 'C0, "raw"',
          num_items: 5,
          wer: 0.25,
          term_wrong: 12,
          term_precision: 0.6,
          term_recall: 0.55,
          term_f1: 0.574,
          timing_error_s: 0.31,
          rouge1: 0.48,
          rougeL: 0.42,
          rtf_total: 0.4,
          rtf_asr_raw: 0.25,
          estimated_cost_usd: 0.0123,
        },
      ],
    };

    const csv = buildExperimentsCsv(payload);
    expect(csv.startsWith("\uFEFF")).toBe(true);
    const lines = csv.slice(1).split("\n");
    expect(lines[0]).toBe(
      "config,num_items,wer,term_wrong,term_precision,term_recall,term_f1,timing_error_s,rouge1,rougeL,rtf_total,rtf_asr_raw,estimated_cost_usd"
    );
    expect(lines[1]).toBe(
      '"C0, ""raw""",5,0.25,12,0.6,0.55,0.574,0.31,0.48,0.42,0.4,0.25,0.0123'
    );
  });

  it("parseUploadedExperimentJson validates {metadata, summary_rows} and throws Vietnamese errors", () => {
    const validRow = {
      config: "C5",
      num_items: 2,
      wer: 0.1,
      term_wrong: 1,
      term_precision: 0.95,
      term_recall: 0.9,
      term_f1: 0.924,
      timing_error_s: 0.15,
      rouge1: 0.7,
      rougeL: 0.65,
      rtf_total: 0.5,
      rtf_asr_raw: 0.2,
      estimated_cost_usd: 0.02,
    };
    const valid = JSON.stringify({
      metadata: { split: "dev", num_items: 2 },
      summary_rows: [validRow],
      items: { C5: [] },
    });
    const parsed = parseUploadedExperimentJson(valid);
    expect(parsed.metadata.split).toBe("dev");
    expect(parsed.summary_rows[0].config).toBe("C5");
    expect(parsed.items?.C5).toEqual([]);

    expect(() => parseUploadedExperimentJson("{bad json")).toThrow(
      /không hợp lệ/i
    );
    expect(() => parseUploadedExperimentJson("[]")).toThrow(/đối tượng/i);
    expect(() =>
      parseUploadedExperimentJson(JSON.stringify({ summary_rows: [validRow] }))
    ).toThrow(/metadata/i);
    expect(() =>
      parseUploadedExperimentJson(JSON.stringify({ metadata: {}, summary_rows: [] }))
    ).toThrow(/summary_rows/i);
    expect(() =>
      parseUploadedExperimentJson(
        JSON.stringify({ metadata: {}, summary_rows: [{ wer: 0.1 }] })
      )
    ).toThrow(/config/i);
    expect(() =>
      parseUploadedExperimentJson(
        JSON.stringify({ metadata: {}, summary_rows: [{ config: "C0" }] })
      )
    ).toThrow(/num_items/i);
    expect(() =>
      parseUploadedExperimentJson(
        JSON.stringify({
          metadata: {},
          summary_rows: [{ ...validRow, wer: "0.1" }],
        })
      )
    ).toThrow(/wer/i);
    expect(() =>
      parseUploadedExperimentJson(
        JSON.stringify({
          metadata: {},
          summary_rows: [validRow],
          items: "bad",
        })
      )
    ).toThrow(/items/i);
    expect(() =>
      parseUploadedExperimentJson(
        JSON.stringify({
          metadata: {},
          summary_rows: [validRow],
          items: { C5: { id: "item1" } },
        })
      )
    ).toThrow(/items\.C5/i);
  });

  it("triggerTextDownload creates a Blob URL, clicks anchor, and revokes object URL", () => {
    const createObjectURL = vi.fn(
      (_obj: Blob | MediaSource) => "blob:mock-url"
    );
    const revokeObjectURL = vi.fn();
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createObjectURL;
    URL.revokeObjectURL = revokeObjectURL;

    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    try {
      triggerTextDownload("eval.csv", "\uFEFFa,b\n1,2", "text/csv;charset=utf-8");
      expect(createObjectURL).toHaveBeenCalledTimes(1);
      expect(createObjectURL.mock.calls[0][0]).toBeInstanceOf(Blob);
      expect(clickSpy).toHaveBeenCalledTimes(1);
      expect(revokeObjectURL).toHaveBeenCalledWith("blob:mock-url");
    } finally {
      clickSpy.mockRestore();
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });
});

describe("createApiClient & useWizardState — metadata, context-doc, and glossary learning", () => {
  it("normalizes RunRequest metadata and calls context-doc / glossary endpoints", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchImpl: typeof fetch = vi.fn(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      calls.push({ url, init });

      if (url === "/api/sessions/s1/context-doc" && init?.method === "POST") {
        return jsonResponse({ filename: "slides.pdf", char_count: 1420 });
      }
      if (url === "/api/sessions/s1/context-doc" && init?.method === "DELETE") {
        return jsonResponse({ deleted: true });
      }
      if (url === "/api/glossaries/ai/terms" && init?.method === "POST") {
        return jsonResponse({ domain: "ai", saved_count: 2, total_terms: 15 });
      }
      if (url === "/api/sessions/s1/run" && init?.method === "POST") {
        return jsonResponse({ status: "queued", session_id: "s1" }, 202);
      }
      return jsonResponse({}, 404);
    });

    const client = createApiClient({ fetchImpl });

    const slideFile = new File(["slide text"], "slides.pdf", {
      type: "application/pdf",
    });
    const uploadRes = await client.uploadContextDoc?.("s1", slideFile);
    expect(uploadRes).toEqual({ filename: "slides.pdf", char_count: 1420 });

    const deleteRes = await client.deleteContextDoc?.("s1");
    expect(deleteRes).toEqual({ deleted: true });

    const nfdOriginal = "gỉa lập".normalize("NFD");
    const nfdTerm = "Mạng nơ-ron".normalize("NFD");
    const saveRes = await client.saveGlossaryTerms?.("ai", {
      terms: [
        { original: nfdOriginal, term: "Veo 3", keep_english: true },
        { term: nfdTerm },
      ],
    });
    expect(saveRes).toEqual({ domain: "ai", saved_count: 2, total_terms: 15 });

    const nfdTitle = "Bài giảng Tuần 1".normalize("NFD");
    const nfdDesc = "Giới thiệu mô hình".normalize("NFD");
    const nfdSpeaker = "Nguyễn Văn A".normalize("NFD");
    const nfdCompany = "Đại học Bách Khoa".normalize("NFD");

    await client.startRun("s1", {
      topic: null,
      title: nfdTitle,
      description: nfdDesc,
      speaker: nfdSpeaker,
      company: nfdCompany,
      keep_original: true,
      read_mode: "smooth",
    });

    expect(calls.map((c) => `${c.init?.method ?? "GET"} ${c.url}`)).toEqual([
      "POST /api/sessions/s1/context-doc",
      "DELETE /api/sessions/s1/context-doc",
      "POST /api/glossaries/ai/terms",
      "POST /api/sessions/s1/run",
    ]);

    expect(calls[0].init?.body).toBeInstanceOf(FormData);
    expect((calls[0].init?.body as FormData).get("file")).toBe(slideFile);

    const glossaryBody = JSON.parse(String(calls[2].init?.body));
    expect(glossaryBody.terms[0].original).toBe(nfdOriginal.normalize("NFC"));
    expect(glossaryBody.terms[1].term).toBe(nfdTerm.normalize("NFC"));

    const runBody = JSON.parse(String(calls[3].init?.body));
    expect(runBody.title).toBe(nfdTitle.normalize("NFC"));
    expect(runBody.title).not.toBe(nfdTitle);
    expect(runBody.description).toBe(nfdDesc.normalize("NFC"));
    expect(runBody.speaker).toBe(nfdSpeaker.normalize("NFC"));
    expect(runBody.company).toBe(nfdCompany.normalize("NFC"));

    // Verify wizardReducer metadata & contextDocInfo actions and buildRunPayload blank -> null
    let state = wizardReducer(initialWizardState, {
      type: "SET_TITLE",
      value: `  ${nfdTitle}  `,
    });
    state = wizardReducer(state, { type: "SET_DESCRIPTION", value: "   " });
    state = wizardReducer(state, { type: "SET_SPEAKER", value: nfdSpeaker });
    state = wizardReducer(state, { type: "SET_COMPANY", value: "" });
    state = wizardReducer(state, {
      type: "SET_CONTEXT_DOC_INFO",
      info: { filename: "slides.pdf", char_count: 1420 },
    });

    expect(state.contextDocInfo).toEqual({
      filename: "slides.pdf",
      char_count: 1420,
    });

    expect(buildRunPayload(state)).toEqual({
      topic: null,
      title: nfdTitle.normalize("NFC"),
      description: null,
      speaker: nfdSpeaker.normalize("NFC"),
      company: null,
      keep_original: true,
      read_mode: "smooth",
    });

    const reset = wizardReducer(state, { type: "RESET_SESSION" });
    expect(reset).toEqual(initialWizardState);
  });
});
