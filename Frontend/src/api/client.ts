import type {
  ApiClient,
  CandidatesResponse,
  DeleteSessionResponse,
  DocUploadResponse,
  DomainsResponse,
  DownloadFormat,
  ErrorResponse,
  FileUploadResponse,
  JobQueuedResponse,
  PrepareRequest,
  ResultResponse,
  RunRequest,
  SaveGlossaryRequest,
  SaveGlossaryResponse,
  SessionCreateResponse,
  StatusResponse,
  TermDTO,
  TermsUploadResponse,
  UploadProgressInfo,
} from "./types";

const DEFAULT_FALLBACK_ERROR: ErrorResponse = {
  message_vi: "Không thể kết nối tới máy chủ xử lý.",
  hint_vi: "Kiểm tra lại dịch vụ backend và thử lại.",
};

export class ApiClientError extends Error {
  readonly message_vi: string;
  readonly hint_vi: string;
  readonly status: number;

  constructor(message_vi: string, hint_vi = "", status = 0) {
    super(message_vi);
    this.name = "ApiClientError";
    this.message_vi = message_vi;
    this.hint_vi = hint_vi;
    this.status = status;
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

export function normalizeNfc(value: string): string {
  return value.normalize("NFC");
}

export function toUserError(err: unknown): ErrorResponse {
  if (err instanceof ApiClientError) {
    return {
      message_vi: err.message_vi,
      hint_vi: err.hint_vi,
    };
  }
  return { ...DEFAULT_FALLBACK_ERROR };
}

export interface CreateApiClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  xhrFactory?: () => XMLHttpRequest;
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

function normalizeOptionalNfc(value: string | null): string | null {
  return value !== null ? normalizeNfc(value) : null;
}

function normalizeTermDto(term: TermDTO): TermDTO {
  return {
    ...term,
    term: normalizeNfc(term.term),
    variants: term.variants.map((variant) => normalizeNfc(variant)),
    vi_equivalent: normalizeOptionalNfc(term.vi_equivalent),
    source: normalizeNfc(term.source),
    source_title: normalizeOptionalNfc(term.source_title),
    source_page: normalizeOptionalNfc(term.source_page),
    retrieved_at: normalizeOptionalNfc(term.retrieved_at),
  };
}

function fallbackHttpError(status: number): ErrorResponse {
  if (status === 413) {
    return {
      message_vi: "Tệp tải lên vượt quá dung lượng cho phép.",
      hint_vi: "Hãy chọn tệp có dung lượng nhỏ hơn rồi thử lại.",
    };
  }
  if (status === 404) {
    return {
      message_vi: "Không tìm thấy phiên làm việc hoặc tài nguyên yêu cầu.",
      hint_vi: "Hãy tạo phiên làm việc mới và thử lại.",
    };
  }
  if (status === 409) {
    return {
      message_vi: "Phiên làm việc đang bận xử lý tác vụ khác.",
      hint_vi: "Vui lòng đợi tác vụ hiện tại kết thúc rồi thử lại.",
    };
  }
  if (status === 400 || status === 422) {
    return {
      message_vi: "Dữ liệu gửi lên chưa hợp lệ.",
      hint_vi: "Kiểm tra lại thông tin đã nhập và thử lại.",
    };
  }
  return {
    message_vi: "Máy chủ xử lý gặp sự cố tạm thời.",
    hint_vi: "Vui lòng thử lại sau ít phút hoặc kiểm tra dịch vụ backend.",
  };
}

function extractBackendError(payload: unknown, status: number): ApiClientError {
  if (typeof payload === "object" && payload !== null) {
    const record = payload as Record<string, unknown>;
    const messageVi =
      typeof record.message_vi === "string" ? record.message_vi.trim() : "";
    const hintVi =
      typeof record.hint_vi === "string" ? record.hint_vi.trim() : "";
    if (messageVi.length > 0) {
      return new ApiClientError(messageVi, hintVi, status);
    }
  }
  const fallback = fallbackHttpError(status);
  return new ApiClientError(fallback.message_vi, fallback.hint_vi, status);
}

function safeParseJson(rawText: string): unknown {
  if (!rawText) {
    return null;
  }
  try {
    return JSON.parse(rawText) as unknown;
  } catch {
    return null;
  }
}

export function createApiClient(options?: CreateApiClientOptions): ApiClient {
  const base = (options?.baseUrl ?? "/api").replace(/\/+$/, "");
  const doFetch: typeof fetch =
    options?.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  const createXhr: () => XMLHttpRequest =
    options?.xhrFactory ?? (() => new XMLHttpRequest());

  const sessionPath = (sessionId: string, suffix = ""): string =>
    `${base}/sessions/${encodeURIComponent(sessionId)}${suffix}`;

  async function requestJson<T>(url: string, init: RequestInit): Promise<T> {
    let response: Response;
    try {
      response = await doFetch(url, init);
    } catch (err) {
      if (isAbortError(err)) {
        throw err;
      }
      throw new ApiClientError(
        DEFAULT_FALLBACK_ERROR.message_vi,
        DEFAULT_FALLBACK_ERROR.hint_vi,
        0
      );
    }

    let rawText = "";
    try {
      rawText = await response.text();
    } catch (err) {
      if (isAbortError(err)) {
        throw err;
      }
      throw new ApiClientError(
        "Không thể đọc phản hồi từ máy chủ xử lý.",
        "Vui lòng thử lại sau.",
        response.status
      );
    }

    const parsed = safeParseJson(rawText);

    if (!response.ok) {
      throw extractBackendError(parsed, response.status);
    }

    if (parsed === null) {
      throw new ApiClientError(
        "Phản hồi từ máy chủ không hợp lệ.",
        "Kiểm tra lại dịch vụ backend và thử lại.",
        response.status
      );
    }

    return parsed as T;
  }

  return {
    getDomains(signal?: AbortSignal): Promise<DomainsResponse> {
      const init: RequestInit =
        signal !== undefined ? { method: "GET", signal } : { method: "GET" };
      return requestJson<DomainsResponse>(`${base}/domains`, init);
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
      return new Promise<FileUploadResponse>((resolve, reject) => {
        const xhr = createXhr();
        const formData = new FormData();
        formData.append("file", file);

        if (xhr.upload && onProgress) {
          xhr.upload.onprogress = (event: ProgressEvent) => {
            if (event.lengthComputable && event.total > 0) {
              const percent = Math.max(
                0,
                Math.min(100, Math.round((event.loaded / event.total) * 100))
              );
              onProgress({
                loaded: event.loaded,
                total: event.total,
                percent,
              });
            }
          };
        }

        xhr.onload = () => {
          const parsed = safeParseJson(xhr.responseText);
          if (xhr.status >= 200 && xhr.status < 300) {
            if (parsed !== null && typeof parsed === "object") {
              resolve(parsed as FileUploadResponse);
              return;
            }
            reject(
              new ApiClientError(
                "Phản hồi từ máy chủ không hợp lệ.",
                "Vui lòng thử tải tệp lên lại.",
                xhr.status
              )
            );
            return;
          }
          reject(extractBackendError(parsed, xhr.status));
        };

        xhr.onerror = () => {
          reject(
            new ApiClientError(
              "Không thể tải tệp lên máy chủ.",
              "Kiểm tra lại kết nối và dịch vụ backend rồi thử lại.",
              0
            )
          );
        };

        xhr.onabort = () => {
          reject(
            new ApiClientError(
              "Quá trình tải tệp đã bị hủy.",
              "Hãy chọn lại tệp nếu bạn muốn tiếp tục.",
              0
            )
          );
        };

        xhr.ontimeout = () => {
          reject(
            new ApiClientError(
              "Quá thời gian chờ khi tải tệp lên máy chủ.",
              "Kiểm tra dung lượng tệp và thử lại.",
              0
            )
          );
        };

        xhr.open("POST", sessionPath(sessionId, "/file"), true);
        xhr.send(formData);
      });
    },

    uploadUserTerms(sessionId: string, file: File): Promise<TermsUploadResponse> {
      const formData = new FormData();
      formData.append("file", file);
      return requestJson<TermsUploadResponse>(sessionPath(sessionId, "/terms"), {
        method: "POST",
        body: formData,
      });
    },

    uploadReferenceDoc(sessionId: string, file: File): Promise<DocUploadResponse> {
      const formData = new FormData();
      formData.append("file", file);
      return requestJson<DocUploadResponse>(sessionPath(sessionId, "/doc"), {
        method: "POST",
        body: formData,
      });
    },

    startPrepare(sessionId: string, body: PrepareRequest): Promise<JobQueuedResponse> {
      const normalizedBody: PrepareRequest = {
        topic: normalizeOptionalNfc(body.topic),
        use_wiki: body.use_wiki,
        use_transcript: body.use_transcript,
      };
      return requestJson<JobQueuedResponse>(sessionPath(sessionId, "/prepare"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(normalizedBody),
      });
    },

    getCandidates(sessionId: string, signal?: AbortSignal): Promise<CandidatesResponse> {
      const init: RequestInit =
        signal !== undefined ? { method: "GET", signal } : { method: "GET" };
      return requestJson<CandidatesResponse>(sessionPath(sessionId, "/candidates"), init);
    },

    saveGlossary(
      sessionId: string,
      body: SaveGlossaryRequest
    ): Promise<SaveGlossaryResponse> {
      const normalizedBody: SaveGlossaryRequest = {
        domain: normalizeNfc(body.domain),
        approved_terms: body.approved_terms.map(normalizeTermDto),
      };
      return requestJson<SaveGlossaryResponse>(sessionPath(sessionId, "/glossary"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(normalizedBody),
      });
    },

    startRun(sessionId: string, body: RunRequest): Promise<JobQueuedResponse> {
      const normalizedBody: RunRequest = {
        domain: normalizeOptionalNfc(body.domain),
        skip: body.skip,
        keep_original: body.keep_original,
        approved_terms: body.approved_terms.map(normalizeTermDto),
        read_mode: body.read_mode,
      };
      return requestJson<JobQueuedResponse>(sessionPath(sessionId, "/run"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(normalizedBody),
      });
    },

    getStatus(sessionId: string, signal?: AbortSignal): Promise<StatusResponse> {
      const init: RequestInit =
        signal !== undefined ? { method: "GET", signal } : { method: "GET" };
      return requestJson<StatusResponse>(sessionPath(sessionId, "/status"), init);
    },

    getResult(sessionId: string, signal?: AbortSignal): Promise<ResultResponse> {
      const init: RequestInit =
        signal !== undefined ? { method: "GET", signal } : { method: "GET" };
      return requestJson<ResultResponse>(sessionPath(sessionId, "/result"), init);
    },

    deleteSession(sessionId: string): Promise<DeleteSessionResponse> {
      return requestJson<DeleteSessionResponse>(sessionPath(sessionId), {
        method: "DELETE",
      });
    },

    getDownloadUrl(sessionId: string, format: DownloadFormat): string {
      return `${sessionPath(sessionId, "/files/")}${encodeURIComponent(format)}`;
    },
  };
}

export const apiClient: ApiClient = createApiClient({ baseUrl: "/api" });
