import type {
  ApiClient,
  ContextDocUploadResponse,
  DeleteContextDocResponse,
  DeleteSessionResponse,
  DomainsResponse,
  DownloadFormat,
  EditsRequest,
  EditsResponse,
  EvalScoreRequest,
  EvalScoreResponse,
  EvalTocItemDTO,
  ExperimentResultsPayload,
  ExperimentsListResponse,
  FileUploadResponse,
  JobQueuedResponse,
  ResultResponse,
  RunRequest,
  SaveGlossaryTermsRequest,
  SaveGlossaryTermsResponse,
  SessionCreateResponse,
  StatusResponse,
  TermsUploadResponse,
  UploadProgressInfo,
} from "./types";

export class ApiClientError extends Error {
  readonly message_vi: string;
  readonly hint_vi: string;
  readonly status: number;

  constructor(message_vi: string, hint_vi: string, status: number) {
    super(message_vi);
    this.name = "ApiClientError";
    this.message_vi = message_vi;
    this.hint_vi = hint_vi;
    this.status = status;
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

export function toApiClientError(err: unknown): ApiClientError {
  if (err instanceof ApiClientError) {
    return err;
  }
  return new ApiClientError(
    "Không thể kết nối tới máy chủ xử lý.",
    "Hãy kiểm tra máy chủ backend đang chạy tại 127.0.0.1 và thử lại.",
    0
  );
}

export interface XhrLike {
  open(method: string, url: string): void;
  send(body?: FormData | null): void;
  abort(): void;
  readonly status: number;
  readonly responseText: string;
  readonly upload: {
    onprogress: ((ev: ProgressEvent) => void) | null;
  };
  onload: ((ev: ProgressEvent) => void) | null;
  onerror: ((ev: ProgressEvent) => void) | null;
  onabort: ((ev: ProgressEvent) => void) | null;
}

export interface CreateApiClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  xhrFactory?: () => XhrLike;
}

function normalizeNfc(value: string): string {
  return value.normalize("NFC");
}

function normalizeOptionalNfc(value: string | null): string | null {
  return value === null ? null : value.normalize("NFC");
}

function normalizeUndefinedOrNullNfc(
  value: string | null | undefined
): string | null | undefined {
  if (value === undefined || value === null) {
    return value;
  }
  return value.normalize("NFC");
}

function normalizeTocItems(
  items: EvalTocItemDTO[] | null | undefined
): EvalTocItemDTO[] | null | undefined {
  if (!items) {
    return items;
  }
  return items.map((item) => ({
    ...item,
    title: normalizeNfc(item.title),
  }));
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function parseHttpError(status: number, bodyText: string): ApiClientError {
  try {
    const data: unknown = JSON.parse(bodyText);
    if (
      data !== null &&
      typeof data === "object" &&
      "message_vi" in data &&
      typeof (data as { message_vi: unknown }).message_vi === "string" &&
      (data as { message_vi: string }).message_vi.trim().length > 0
    ) {
      const payload = data as { message_vi: string; hint_vi?: unknown };
      return new ApiClientError(
        payload.message_vi,
        typeof payload.hint_vi === "string" ? payload.hint_vi : "",
        status
      );
    }
  } catch {
    // Non-JSON error body falls through to safe Vietnamese fallback.
  }

  return new ApiClientError(
    `Yêu cầu không thành công (mã HTTP ${status}).`,
    "Vui lòng thử lại hoặc kiểm tra trạng thái máy chủ.",
    status
  );
}

function parseJsonBody<T>(bodyText: string, status: number): T {
  try {
    return JSON.parse(bodyText) as T;
  } catch {
    throw new ApiClientError(
      "Phản hồi từ máy chủ không đúng định dạng dữ liệu.",
      "Vui lòng thử lại hoặc kiểm tra trạng thái máy chủ.",
      status
    );
  }
}

export function createApiClient(options?: CreateApiClientOptions): ApiClient {
  const base = (options?.baseUrl ?? "/api").replace(/\/+$/, "");
  const fetchFn: typeof fetch =
    options?.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  const xhrFactory: () => XhrLike =
    options?.xhrFactory ?? (() => new XMLHttpRequest());

  async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
    let response: Response;
    try {
      response = await fetchFn(url, init);
    } catch (err) {
      if (isAbortError(err) || init?.signal?.aborted) {
        throw err;
      }
      throw toApiClientError(err);
    }

    const bodyText = await response.text().catch(() => "");
    if (!response.ok) {
      throw parseHttpError(response.status, bodyText);
    }
    return parseJsonBody<T>(bodyText, response.status);
  }

  function postMultipart<T>(url: string, file: File): Promise<T> {
    const formData = new FormData();
    formData.append("file", file);
    return requestJson<T>(url, {
      method: "POST",
      body: formData,
    });
  }

  function sessionPath(sessionId: string, suffix = ""): string {
    return `${base}/sessions/${encodeURIComponent(sessionId)}${suffix}`;
  }

  return {
    getDomains(signal?: AbortSignal): Promise<DomainsResponse> {
      return requestJson<DomainsResponse>(`${base}/domains`, {
        method: "GET",
        signal,
      });
    },

    createSession(): Promise<SessionCreateResponse> {
      return requestJson<SessionCreateResponse>(`${base}/sessions`, {
        method: "POST",
      });
    },

    uploadAudioFile(
      sessionId: string,
      file: File,
      onProgress?: (info: UploadProgressInfo) => void
    ): Promise<FileUploadResponse> {
      const url = sessionPath(sessionId, "/file");
      const formData = new FormData();
      formData.append("file", file);

      return new Promise<FileUploadResponse>((resolve, reject) => {
        const xhr = xhrFactory();
        xhr.open("POST", url);

        xhr.upload.onprogress = (ev: ProgressEvent) => {
          if (!onProgress) {
            return;
          }
          const loaded = Math.max(0, ev.loaded);
          const total = ev.total > 0 ? ev.total : file.size;
          const rawPercent = total > 0 ? Math.round((loaded / total) * 100) : 0;
          const percent = Math.min(100, Math.max(0, rawPercent));
          onProgress({ loaded, total, percent });
        };

        xhr.onload = () => {
          if (xhr.status >= 200 && xhr.status < 300) {
            try {
              resolve(parseJsonBody<FileUploadResponse>(xhr.responseText, xhr.status));
            } catch (err) {
              reject(err);
            }
            return;
          }

          if (xhr.status === 0) {
            reject(toApiClientError(new Error("XHR status 0")));
            return;
          }

          reject(parseHttpError(xhr.status, xhr.responseText));
        };

        xhr.onerror = () => {
          reject(toApiClientError(new Error("XHR network error")));
        };

        xhr.onabort = () => {
          reject(
            new ApiClientError(
              "Quá trình tải tệp lên đã bị hủy.",
              "Hãy thử tải tệp lên lại nếu bạn muốn tiếp tục.",
              0
            )
          );
        };

        xhr.send(formData);
      });
    },

    uploadUserTerms(sessionId: string, file: File): Promise<TermsUploadResponse> {
      return postMultipart<TermsUploadResponse>(
        sessionPath(sessionId, "/terms"),
        file
      );
    },

    uploadContextDoc(
      sessionId: string,
      file: File
    ): Promise<ContextDocUploadResponse> {
      return postMultipart<ContextDocUploadResponse>(
        sessionPath(sessionId, "/context-doc"),
        file
      );
    },

    deleteContextDoc(sessionId: string): Promise<DeleteContextDocResponse> {
      return requestJson<DeleteContextDocResponse>(
        sessionPath(sessionId, "/context-doc"),
        {
          method: "DELETE",
        }
      );
    },

    startRun(sessionId: string, body: RunRequest): Promise<JobQueuedResponse> {
      const normalized: RunRequest = {
        ...body,
        topic: normalizeOptionalNfc(body.topic),
        title: normalizeUndefinedOrNullNfc(body.title),
        description: normalizeUndefinedOrNullNfc(body.description),
        speaker: normalizeUndefinedOrNullNfc(body.speaker),
        company: normalizeUndefinedOrNullNfc(body.company),
      };
      return requestJson<JobQueuedResponse>(sessionPath(sessionId, "/run"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(normalized),
      });
    },

    getStatus(sessionId: string, signal?: AbortSignal): Promise<StatusResponse> {
      return requestJson<StatusResponse>(sessionPath(sessionId, "/status"), {
        method: "GET",
        signal,
      });
    },

    getResult(sessionId: string, signal?: AbortSignal): Promise<ResultResponse> {
      return requestJson<ResultResponse>(sessionPath(sessionId, "/result"), {
        method: "GET",
        signal,
      });
    },

    updateEdits(
      sessionId: string,
      body: EditsRequest
    ): Promise<EditsResponse> {
      const normalized: EditsRequest = {
        segments: body.segments.map((s) => ({
          ...s,
          text: normalizeNfc(s.text),
        })),
        paragraphs: body.paragraphs.map((p) => ({
          ...p,
          text: normalizeNfc(p.text),
        })),
      };
      return requestJson<EditsResponse>(sessionPath(sessionId, "/edits"), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(normalized),
      });
    },

    saveGlossaryTerms(
      domain: string,
      body: SaveGlossaryTermsRequest
    ): Promise<SaveGlossaryTermsResponse> {
      const normalized: SaveGlossaryTermsRequest = {
        terms: body.terms.map((item) => ({
          ...item,
          original: normalizeUndefinedOrNullNfc(item.original),
          term: normalizeNfc(item.term),
        })),
      };
      return requestJson<SaveGlossaryTermsResponse>(
        `${base}/glossaries/${encodeURIComponent(normalizeNfc(domain))}/terms`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(normalized),
        }
      );
    },

    deleteSession(sessionId: string): Promise<DeleteSessionResponse> {
      return requestJson<DeleteSessionResponse>(sessionPath(sessionId), {
        method: "DELETE",
      });
    },

    getAudioUrl(sessionId: string): string {
      return sessionPath(sessionId, "/audio");
    },

    getDownloadUrl(sessionId: string, format: DownloadFormat): string {
      return `${sessionPath(sessionId, "/files")}/${encodeURIComponent(format)}`;
    },

    scoreEvaluation(body: EvalScoreRequest): Promise<EvalScoreResponse> {
      const normalized: EvalScoreRequest = {
        ...body,
        session_id: normalizeUndefinedOrNullNfc(body.session_id),
        hyp_text: normalizeUndefinedOrNullNfc(body.hyp_text),
        hyp_subtitle: normalizeUndefinedOrNullNfc(body.hyp_subtitle),
        hyp_summary: normalizeUndefinedOrNullNfc(body.hyp_summary),
        hyp_toc: normalizeTocItems(body.hyp_toc),
        ref_text: normalizeUndefinedOrNullNfc(body.ref_text),
        ref_subtitle: normalizeUndefinedOrNullNfc(body.ref_subtitle),
        ref_terms_csv: normalizeUndefinedOrNullNfc(body.ref_terms_csv),
        ref_summary: normalizeUndefinedOrNullNfc(body.ref_summary),
        ref_toc: normalizeTocItems(body.ref_toc),
      };
      return requestJson<EvalScoreResponse>(`${base}/eval/score`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(normalized),
      });
    },

    listExperiments(signal?: AbortSignal): Promise<ExperimentsListResponse> {
      return requestJson<ExperimentsListResponse>(`${base}/eval/experiments`, {
        method: "GET",
        signal,
      });
    },

    getExperimentRun(
      runId: string,
      signal?: AbortSignal
    ): Promise<ExperimentResultsPayload> {
      return requestJson<ExperimentResultsPayload>(
        `${base}/eval/experiments/${encodeURIComponent(runId)}`,
        {
          method: "GET",
          signal,
        }
      );
    },
  };
}

export const apiClient: ApiClient = createApiClient();
