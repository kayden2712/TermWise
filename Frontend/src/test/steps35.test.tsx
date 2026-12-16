// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiClientError } from "../api/client";
import type {
  ApiClient,
  CandidatesResponse,
  ResultResponse,
  StatusResponse,
} from "../api/types";
import { StepPrepare } from "../components/StepPrepare";
import { StepConvert } from "../components/StepConvert";

function makeCandidatesResponse(): CandidatesResponse {
  return {
    candidates: [
      {
        term: {
          term: "Transformer",
          variants: ["chan pho mo"],
          keep_english: true,
          vi_equivalent: null,
          source: "wiki",
          source_title: "Transformer (deep learning)",
          source_page: null,
          retrieved_at: null,
          score: 0.92,
        },
        evidence: [],
        status: "unverified",
        flags: [],
      },
    ],
    warnings: [],
  };
}

function makeResultResponse(overrides?: Partial<ResultResponse>): ResultResponse {
  return {
    raw: [
      { id: 1, start: 0, end: 5, text: "xin chao", words: null },
      { id: 2, start: 5, end: 10, text: "bai giang", words: null },
    ],
    processed: [
      { id: 1, start: 0, end: 5, text: "Xin chào.", words: null },
      { id: 2, start: 5, end: 10, text: "Bài giảng hôm nay.", words: null },
      { id: 3, start: 10, end: 15, text: "Kiến trúc Transformer.", words: null },
    ],
    paragraphs: [
      { start: 0, end: 10, text: "Xin chào. Bài giảng hôm nay." },
      { start: 10, end: 15, text: "Kiến trúc Transformer." },
    ],
    replacements: [
      {
        segment_id: 3,
        original: "chan pho mo",
        replaced: "Transformer",
        score: 0.91,
      },
    ],
    summary: {
      overall: "Tóm tắt bài giảng.",
      sections: [],
      keywords: ["Transformer"],
      questions: [],
      warnings: [],
    },
    warnings: ["LLM phản hồi chậm ở đoạn 3, đã dùng kết quả khớp luật."],
    duration: 3725,
    files: ["srt", "vtt", "txt", "docx"],
    rtf: { asr: 0.35 },
    ...overrides,
  };
}

describe("StepPrepare", () => {
  it("polls status, displays Vietnamese stages, fetches candidates on done and calls onPrepared", async () => {
    const candidatesData = makeCandidatesResponse();
    const statuses: StatusResponse[] = [
      {
        stage: "tra cứu Wikipedia",
        progress: 0.3,
        error: null,
        state: "running",
        job_type: "prepare",
      },
      {
        stage: "ASR thô",
        progress: 0.65,
        error: null,
        state: "running",
        job_type: "prepare",
      },
      {
        stage: "hoàn tất",
        progress: 1,
        error: null,
        state: "done",
        job_type: "prepare",
      },
    ];
    let idx = 0;

    const client: Pick<ApiClient, "getStatus" | "getCandidates"> = {
      getStatus: vi.fn(async () => {
        const next = statuses[Math.min(idx, statuses.length - 1)];
        idx += 1;
        return next;
      }),
      getCandidates: vi.fn(async () => candidatesData),
    };

    const onPrepared = vi.fn();

    render(
      <StepPrepare
        sessionId="sess-prep-1"
        useWiki={true}
        useTranscript={true}
        pollIntervalMs={15}
        client={client}
        onPrepared={onPrepared}
        onRetryPrepare={vi.fn()}
        onBack={vi.fn()}
      />
    );

    expect(
      screen.getByRole("heading", { name: "Đang chuẩn bị thuật ngữ" })
    ).toBeInTheDocument();
    expect(screen.getByText("tra cứu Wikipedia")).toBeInTheDocument();
    expect(screen.getByText("ASR thô")).toBeInTheDocument();
    expect(screen.getByText("trích thuật ngữ")).toBeInTheDocument();

    await waitFor(() => {
      expect(client.getCandidates).toHaveBeenCalledWith(
        "sess-prep-1",
        expect.any(AbortSignal)
      );
      expect(onPrepared).toHaveBeenCalledWith(candidatesData);
    });
  });

  it("omits Wikipedia stage when useWiki is false", async () => {
    const client: Pick<ApiClient, "getStatus" | "getCandidates"> = {
      getStatus: vi.fn(async (): Promise<StatusResponse> => ({
        stage: "ASR thô",
        progress: 0.5,
        error: null,
        state: "running",
        job_type: "prepare",
      })),
      getCandidates: vi.fn(async () => makeCandidatesResponse()),
    };

    render(
      <StepPrepare
        sessionId="sess-prep-nowiki"
        useWiki={false}
        useTranscript={true}
        pollIntervalMs={50}
        client={client}
        onPrepared={vi.fn()}
        onRetryPrepare={vi.fn()}
        onBack={vi.fn()}
      />
    );

    await screen.findByText("50%");
    expect(screen.queryByText("tra cứu Wikipedia")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("ASR thô");
  });

  it("displays message_vi and hint_vi on error and retries or navigates back", async () => {
    const user = userEvent.setup();
    const candidatesData = makeCandidatesResponse();
    let attempt = 0;

    const client: Pick<ApiClient, "getStatus" | "getCandidates"> = {
      getStatus: vi.fn(async (): Promise<StatusResponse> => {
        attempt += 1;
        if (attempt === 1) {
          return {
            stage: "lỗi",
            progress: 0.25,
            error: {
              message_vi: "Không thể tra cứu Wikipedia do mất kết nối.",
              hint_vi: "Kiểm tra kết nối mạng hoặc thử lại bước chuẩn bị.",
            },
            state: "error",
            job_type: "prepare",
          };
        }
        return {
          stage: "hoàn tất",
          progress: 1,
          error: null,
          state: "done",
          job_type: "prepare",
        };
      }),
      getCandidates: vi.fn(async () => candidatesData),
    };

    const onPrepared = vi.fn();
    const onRetryPrepare = vi.fn(async () => {});
    const onBack = vi.fn();

    render(
      <StepPrepare
        sessionId="sess-prep-err"
        useWiki={true}
        useTranscript={false}
        pollIntervalMs={15}
        client={client}
        onPrepared={onPrepared}
        onRetryPrepare={onRetryPrepare}
        onBack={onBack}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Không thể tra cứu Wikipedia do mất kết nối.");
    expect(alert).toHaveTextContent(
      "Kiểm tra kết nối mạng hoặc thử lại bước chuẩn bị."
    );

    const backBtn = screen.getByRole("button", { name: /Quay lại bước Chủ đề/i });
    await user.click(backBtn);
    expect(onBack).toHaveBeenCalledTimes(1);

    const retryBtn = screen.getByRole("button", {
      name: /Thử lại bước chuẩn bị/i,
    });
    await user.click(retryBtn);

    await waitFor(() => {
      expect(onRetryPrepare).toHaveBeenCalledTimes(1);
      expect(onPrepared).toHaveBeenCalledWith(candidatesData);
    });
  });

  it("displays ErrorAlert when getCandidates rejects after done", async () => {
    const client: Pick<ApiClient, "getStatus" | "getCandidates"> = {
      getStatus: vi.fn(async (): Promise<StatusResponse> => ({
        stage: "hoàn tất",
        progress: 1,
        error: null,
        state: "done",
        job_type: "prepare",
      })),
      getCandidates: vi.fn(async () => {
        throw new ApiClientError(
          "Không tải được danh sách ứng viên.",
          "Thử chuẩn bị lại từ đầu.",
          500
        );
      }),
    };

    render(
      <StepPrepare
        sessionId="sess-prep-cand-err"
        useWiki={true}
        useTranscript={false}
        pollIntervalMs={15}
        client={client}
        onPrepared={vi.fn()}
        onRetryPrepare={vi.fn()}
        onBack={vi.fn()}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Không tải được danh sách ứng viên.");
    expect(alert).toHaveTextContent("Thử chuẩn bị lại từ đầu.");
  });
});

describe("StepConvert", () => {
  it("polls status, displays Vietnamese conversion stages, fetches result on done and calls onResultLoaded", async () => {
    const resultData = makeResultResponse();
    const statuses: StatusResponse[] = [
      {
        stage: "tiền xử lý",
        progress: 0.15,
        error: null,
        state: "running",
        job_type: "run",
      },
      {
        stage: "ASR",
        progress: 0.45,
        error: null,
        state: "running",
        job_type: "run",
      },
      {
        stage: "LLM",
        progress: 0.8,
        error: null,
        state: "running",
        job_type: "run",
      },
      {
        stage: "hoàn tất",
        progress: 1,
        error: null,
        state: "done",
        job_type: "run",
      },
    ];
    let idx = 0;

    const client: Pick<
      ApiClient,
      "getStatus" | "getResult" | "deleteSession" | "getDownloadUrl"
    > = {
      getStatus: vi.fn(async () => {
        const next = statuses[Math.min(idx, statuses.length - 1)];
        idx += 1;
        return next;
      }),
      getResult: vi.fn(async () => resultData),
      deleteSession: vi.fn(async () => ({
        deleted: true,
        session_id: "sess-run-1",
      })),
      getDownloadUrl: (id, fmt) => `/api/sessions/${id}/files/${fmt}`,
    };

    const onResultLoaded = vi.fn();

    render(
      <StepConvert
        sessionId="sess-run-1"
        result={null}
        usedPrepare={true}
        pollIntervalMs={15}
        client={client}
        onResultLoaded={onResultLoaded}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onSessionEnded={vi.fn()}
      />
    );

    expect(
      screen.getByRole("heading", { name: "Đang chuyển đổi bài giảng" })
    ).toBeInTheDocument();
    expect(screen.getByText("tiền xử lý")).toBeInTheDocument();
    expect(screen.getByText("ASR")).toBeInTheDocument();
    expect(screen.getByText("LLM")).toBeInTheDocument();

    await waitFor(() => {
      expect(client.getResult).toHaveBeenCalledWith(
        "sess-run-1",
        expect.any(AbortSignal)
      );
      expect(onResultLoaded).toHaveBeenCalledWith(resultData);
    });
  });

  it("renders error state with message_vi, hint_vi, Retry, and contextual Back label", async () => {
    const user = userEvent.setup();
    const resultData = makeResultResponse();
    let calls = 0;

    const client: Pick<
      ApiClient,
      "getStatus" | "getResult" | "deleteSession" | "getDownloadUrl"
    > = {
      getStatus: vi.fn(async (): Promise<StatusResponse> => {
        calls += 1;
        if (calls === 1) {
          return {
            stage: "lỗi",
            progress: 0.4,
            error: {
              message_vi: "Không thể chạy nhận dạng giọng nói.",
              hint_vi: "Kiểm tra tệp âm thanh rồi thử lại.",
            },
            state: "error",
            job_type: "run",
          };
        }
        return {
          stage: "hoàn tất",
          progress: 1,
          error: null,
          state: "done",
          job_type: "run",
        };
      }),
      getResult: vi.fn(async () => resultData),
      deleteSession: vi.fn(async () => ({
        deleted: true,
        session_id: "sess-run-err",
      })),
      getDownloadUrl: (id, fmt) => `/api/sessions/${id}/files/${fmt}`,
    };

    const onRetryRun = vi.fn(async () => {});
    const onBack = vi.fn();
    const onResultLoaded = vi.fn();

    const { rerender } = render(
      <StepConvert
        sessionId="sess-run-err"
        result={null}
        usedPrepare={true}
        pollIntervalMs={15}
        client={client}
        onResultLoaded={onResultLoaded}
        onRetryRun={onRetryRun}
        onBack={onBack}
        onSessionEnded={vi.fn()}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Không thể chạy nhận dạng giọng nói.");
    expect(alert).toHaveTextContent("Kiểm tra tệp âm thanh rồi thử lại.");

    const backPrepareBtn = screen.getByRole("button", {
      name: /Quay lại duyệt thuật ngữ/i,
    });
    await user.click(backPrepareBtn);
    expect(onBack).toHaveBeenCalledTimes(1);

    rerender(
      <StepConvert
        sessionId="sess-run-err"
        result={null}
        usedPrepare={false}
        pollIntervalMs={15}
        client={client}
        onResultLoaded={onResultLoaded}
        onRetryRun={onRetryRun}
        onBack={onBack}
        onSessionEnded={vi.fn()}
      />
    );

    expect(
      screen.getByRole("button", { name: /Quay lại bước Chủ đề/i })
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: /Thử lại chuyển đổi/i })
    );

    await waitFor(() => {
      expect(onRetryRun).toHaveBeenCalledTimes(1);
      expect(onResultLoaded).toHaveBeenCalledWith(resultData);
    });
  });

  it("renders summary metrics, warnings, 4 download links, and only invokes onComplete on explicit CTA click", async () => {
    const user = userEvent.setup();
    const resultData = makeResultResponse();
    const onComplete = vi.fn();

    const client: Pick<
      ApiClient,
      "getStatus" | "getResult" | "deleteSession" | "getDownloadUrl"
    > = {
      getStatus: vi.fn(),
      getResult: vi.fn(),
      deleteSession: vi.fn(async () => ({
        deleted: true,
        session_id: "sess-done-1",
      })),
      getDownloadUrl: (id, fmt) => `/api/sessions/${id}/files/${fmt}`,
    };

    render(
      <StepConvert
        sessionId="sess-done-1"
        result={resultData}
        usedPrepare={true}
        client={client}
        onResultLoaded={vi.fn()}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onComplete={onComplete}
        onSessionEnded={vi.fn()}
      />
    );

    // Must NOT auto-call onComplete on render
    expect(onComplete).not.toHaveBeenCalled();

    expect(
      screen.getByRole("heading", { name: "Chuyển đổi hoàn tất" })
    ).toBeInTheDocument();

    // 4 metric tiles
    expect(screen.getByText("Thời lượng")).toBeInTheDocument();
    expect(screen.getByText("01:02:05")).toBeInTheDocument();
    expect(screen.getByText("Đoạn phụ đề")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Đoạn bản đọc")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Thuật ngữ đã chuẩn hóa")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();

    // Warning alert
    expect(
      screen.getByText("LLM phản hồi chậm ở đoạn 3, đã dùng kết quả khớp luật.")
    ).toBeInTheDocument();

    // 4 download links with exact URLs & descriptions
    const srtLink = screen.getByRole("link", { name: /\.SRT/i });
    expect(srtLink).toHaveAttribute("href", "/api/sessions/sess-done-1/files/srt");
    expect(srtLink).toHaveAttribute("download");
    expect(srtLink).toHaveTextContent("Phụ đề phổ biến (VLC, YouTube)");

    const vttLink = screen.getByRole("link", { name: /\.VTT/i });
    expect(vttLink).toHaveAttribute("href", "/api/sessions/sess-done-1/files/vtt");
    expect(vttLink).toHaveAttribute("download");
    expect(vttLink).toHaveTextContent("Phụ đề web (HTML5)");

    const txtLink = screen.getByRole("link", { name: /\.TXT/i });
    expect(txtLink).toHaveAttribute("href", "/api/sessions/sess-done-1/files/txt");
    expect(txtLink).toHaveAttribute("download");
    expect(txtLink).toHaveTextContent("Bản đọc văn bản thuần (UTF-8)");

    const docxLink = screen.getByRole("link", { name: /\.DOCX/i });
    expect(docxLink).toHaveAttribute(
      "href",
      "/api/sessions/sess-done-1/files/docx"
    );
    expect(docxLink).toHaveAttribute("download");
    expect(docxLink).toHaveTextContent("Tài liệu Word để chỉnh sửa");

    // Primary CTA invokes onComplete ONLY on click
    const reviewBtn = screen.getByRole("button", {
      name: /Xem lại & chỉnh sửa chi tiết/i,
    });
    await user.click(reviewBtn);
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete).toHaveBeenCalledWith({
      sessionId: "sess-done-1",
      result: resultData,
    });
  });

  it("requires inline confirmation before calling deleteSession and onSessionEnded, and resets even on 404", async () => {
    const user = userEvent.setup();
    const resultData = makeResultResponse({ warnings: [] });
    const deleteSession = vi
      .fn<ApiClient["deleteSession"]>()
      .mockRejectedValueOnce(
        new ApiClientError("Không tìm thấy phiên.", "", 404)
      );
    const onSessionEnded = vi.fn();

    const client: Pick<
      ApiClient,
      "getStatus" | "getResult" | "deleteSession" | "getDownloadUrl"
    > = {
      getStatus: vi.fn(),
      getResult: vi.fn(),
      deleteSession,
      getDownloadUrl: (id, fmt) => `/api/sessions/${id}/files/${fmt}`,
    };

    render(
      <StepConvert
        sessionId="sess-end-404"
        result={resultData}
        usedPrepare={false}
        client={client}
        onResultLoaded={vi.fn()}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onSessionEnded={onSessionEnded}
      />
    );

    // Primary review CTA is not rendered when onComplete is undefined
    expect(
      screen.queryByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/i })
    ).not.toBeInTheDocument();

    const endBtn = screen.getByRole("button", {
      name: /Kết thúc phiên & chuyển tệp mới/i,
    });
    await user.click(endBtn);

    // Must not delete immediately — inline confirmation appears first
    expect(deleteSession).not.toHaveBeenCalled();
    expect(onSessionEnded).not.toHaveBeenCalled();
    expect(
      screen.getByText("Xóa tệp tạm của phiên này và bắt đầu phiên mới?")
    ).toBeInTheDocument();

    // Cancel closes confirmation without deleting
    await user.click(screen.getByRole("button", { name: /^Hủy$/i }));
    expect(deleteSession).not.toHaveBeenCalled();
    expect(
      screen.queryByText("Xóa tệp tạm của phiên này và bắt đầu phiên mới?")
    ).not.toBeInTheDocument();

    // Open again and confirm
    await user.click(
      screen.getByRole("button", { name: /Kết thúc phiên & chuyển tệp mới/i })
    );
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await waitFor(() => {
      expect(deleteSession).toHaveBeenCalledWith("sess-end-404");
      expect(onSessionEnded).toHaveBeenCalledTimes(1);
    });
  });
});
