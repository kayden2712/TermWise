import { describe, it, expect, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { StepPrepare } from "../components/StepPrepare";
import { StepConvert } from "../components/StepConvert";
import { ApiClientError } from "../api/client";
import type {
  CandidatesResponse,
  DownloadFormat,
  ResultResponse,
  StatusResponse,
} from "../api/types";

function makeStatus(overrides: Partial<StatusResponse> = {}): StatusResponse {
  return {
    stage: "đang chờ",
    progress: 0,
    error: null,
    state: "running",
    job_type: "prepare",
    ...overrides,
  };
}

function makeCandidatesResponse(): CandidatesResponse {
  return {
    candidates: [
      {
        term: {
          term: "Transformer",
          variants: ["chan phom mo"],
          keep_english: true,
          vi_equivalent: null,
          source: "wiki",
          source_title: "Transformer (deep learning)",
          source_page: "https://en.wikipedia.org/wiki/Transformer",
          retrieved_at: "2026-12-12T00:00:00Z",
          score: 0.92,
        },
        evidence: [],
        status: "pending",
        flags: [],
      },
    ],
    warnings: [],
  };
}

function makeResultResponse(
  overrides: Partial<ResultResponse> = {}
): ResultResponse {
  return {
    raw: [
      { id: 1, start: 0, end: 5, text: "xin chao", words: null },
      { id: 2, start: 5, end: 12, text: "chan phom mo", words: null },
    ],
    processed: [
      { id: 1, start: 0, end: 5, text: "Xin chào", words: null },
      { id: 2, start: 5, end: 12, text: "Transformer", words: null },
      { id: 3, start: 12, end: 20, text: "Attention", words: null },
    ],
    paragraphs: [
      { start: 0, end: 12, text: "Xin chào Transformer." },
      { start: 12, end: 20, text: "Attention rất quan trọng." },
    ],
    replacements: [
      {
        segment_id: 2,
        original: "chan phom mo",
        replaced: "Transformer",
        score: 0.94,
      },
    ],
    summary: {
      overall: "Tóm tắt bài giảng",
      sections: [],
      keywords: ["Transformer"],
      questions: [],
      warnings: [],
    },
    warnings: [
      "Đoạn 01:20 có tiếng ồn nền nhẹ.",
      "Không tìm thấy trang Wikipedia cho 1 thuật ngữ.",
    ],
    duration: 125,
    files: ["srt", "vtt", "txt", "docx"],
    rtf: { asr: 0.25 },
    ...overrides,
  };
}

describe("StepPrepare", () => {
  it("displays Vietnamese stage, converted 0..100% progress, dynamic milestones, and calls onPrepared when done", async () => {
    const candidatesData = makeCandidatesResponse();
    let pollCount = 0;
    const getStatus = vi.fn(async () => {
      pollCount += 1;
      if (pollCount === 1) {
        return makeStatus({
          stage: "ASR thô",
          progress: 0.45,
          state: "running",
          job_type: "prepare",
        });
      }
      return makeStatus({
        stage: "hoàn tất",
        progress: 1,
        state: "done",
        job_type: "prepare",
      });
    });
    const getCandidates = vi.fn(async () => candidatesData);
    const onPrepared = vi.fn();
    const headingRef = createRef<HTMLHeadingElement>();

    render(
      <StepPrepare
        api={{ getStatus, getCandidates }}
        sessionId="sess-123"
        useWiki={true}
        useTranscript={true}
        pollIntervalMs={20}
        onPrepared={onPrepared}
        onRetryPrepare={vi.fn()}
        onBack={vi.fn()}
        headingRef={headingRef}
      />
    );

    const heading = screen.getByRole("heading", {
      level: 1,
      name: "Đang chuẩn bị thuật ngữ",
    });
    expect(heading).toBeInTheDocument();
    expect(headingRef.current).toBe(heading);

    // Check first poll renders stage & 45% progress
    await waitFor(() => {
      expect(screen.getByText(/Giai đoạn hiện tại: ASR thô/)).toBeInTheDocument();
    });
    expect(screen.getByText("45%")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "45"
    );

    // Check dynamic milestones include wiki + transcript stages
    expect(screen.getByText("đang chờ")).toBeInTheDocument();
    expect(screen.getByText("tra cứu Wikipedia")).toBeInTheDocument();
    expect(screen.getByText("ASR thô")).toBeInTheDocument();
    expect(screen.getByText("trích thuật ngữ")).toBeInTheDocument();
    expect(screen.getByText("hoàn tất")).toBeInTheDocument();

    // Wait for done -> getCandidates -> onPrepared
    await waitFor(() => {
      expect(onPrepared).toHaveBeenCalledTimes(1);
    });
    expect(getCandidates).toHaveBeenCalledTimes(1);
    expect(getCandidates).toHaveBeenCalledWith(
      "sess-123",
      expect.any(AbortSignal)
    );
    expect(onPrepared).toHaveBeenCalledWith(candidatesData);
  });

  it("builds minimal milestones when useWiki and useTranscript are false", async () => {
    const getStatus = vi.fn(async () =>
      makeStatus({ stage: "đang chờ", progress: 0.1, state: "running" })
    );

    render(
      <StepPrepare
        api={{ getStatus, getCandidates: vi.fn() }}
        sessionId="sess-min"
        useWiki={false}
        useTranscript={false}
        pollIntervalMs={5000}
        onPrepared={vi.fn()}
        onRetryPrepare={vi.fn()}
        onBack={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(getStatus).toHaveBeenCalledTimes(1);
    });

    expect(screen.getByText("đang chờ")).toBeInTheDocument();
    expect(screen.getByText("hoàn tất")).toBeInTheDocument();
    expect(screen.queryByText("tra cứu Wikipedia")).not.toBeInTheDocument();
    expect(screen.queryByText("ASR thô")).not.toBeInTheDocument();
    expect(screen.queryByText("trích thuật ngữ")).not.toBeInTheDocument();
  });

  it("displays message_vi and hint_vi on error with working retry and back buttons", async () => {
    const user = userEvent.setup();
    let shouldFail = true;
    const candidatesData = makeCandidatesResponse();

    const getStatus = vi.fn(async () => {
      if (shouldFail) {
        return makeStatus({
          stage: "tra cứu Wikipedia",
          progress: 0.2,
          state: "error",
          error: {
            message_vi: "Không thể tra cứu thuật ngữ trên Wikipedia.",
            hint_vi: "Kiểm tra kết nối mạng hoặc thử lại sau vài giây.",
          },
        });
      }
      return makeStatus({
        stage: "hoàn tất",
        progress: 1,
        state: "done",
      });
    });
    const getCandidates = vi.fn(async () => candidatesData);
    const onPrepared = vi.fn();
    const onRetryPrepare = vi.fn(async () => {
      shouldFail = false;
    });
    const onBack = vi.fn();

    render(
      <StepPrepare
        api={{ getStatus, getCandidates }}
        sessionId="sess-err"
        useWiki={true}
        useTranscript={false}
        pollIntervalMs={20}
        onPrepared={onPrepared}
        onRetryPrepare={onRetryPrepare}
        onBack={onBack}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByText("Không thể tra cứu thuật ngữ trên Wikipedia.")
    ).toBeInTheDocument();
    expect(
      within(alert).getByText("Kiểm tra kết nối mạng hoặc thử lại sau vài giây.")
    ).toBeInTheDocument();

    // Back button works
    const backBtn = screen.getByRole("button", { name: /Quay lại bước Chủ đề/ });
    await user.click(backBtn);
    expect(onBack).toHaveBeenCalledTimes(1);

    // Retry button triggers onRetryPrepare and resumes polling to completion
    const retryBtn = screen.getByRole("button", {
      name: /Thử lại bước chuẩn bị/,
    });
    await user.click(retryBtn);

    await waitFor(() => {
      expect(onRetryPrepare).toHaveBeenCalledTimes(1);
      expect(onPrepared).toHaveBeenCalledWith(candidatesData);
    });
  });

  it("shows ErrorAlert if getCandidates fails after status is done", async () => {
    const getStatus = vi.fn(async () =>
      makeStatus({ stage: "hoàn tất", progress: 1, state: "done" })
    );
    const getCandidates = vi.fn(async () => {
      throw new ApiClientError(
        "Không tải được danh sách ứng viên.",
        "Hãy thử lại bước chuẩn bị.",
        500
      );
    });

    render(
      <StepPrepare
        api={{ getStatus, getCandidates }}
        sessionId="sess-cand-err"
        useWiki={true}
        useTranscript={true}
        pollIntervalMs={20}
        onPrepared={vi.fn()}
        onRetryPrepare={vi.fn()}
        onBack={vi.fn()}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByText("Không tải được danh sách ứng viên.")
    ).toBeInTheDocument();
    expect(
      within(alert).getByText("Hãy thử lại bước chuẩn bị.")
    ).toBeInTheDocument();
  });
});

describe("StepConvert", () => {
  const getDownloadUrl = (sessionId: string, fmt: DownloadFormat) =>
    `/api/sessions/${sessionId}/files/${fmt}`;

  it("displays Vietnamese stage, 0..100% progress, 7 milestones while converting, and loads result on done", async () => {
    const resultData = makeResultResponse();
    let pollCount = 0;
    const getStatus = vi.fn(async () => {
      pollCount += 1;
      if (pollCount === 1) {
        return makeStatus({
          stage: "khớp luật",
          progress: 0.6,
          state: "running",
          job_type: "run",
        });
      }
      return makeStatus({
        stage: "hoàn tất",
        progress: 1,
        state: "done",
        job_type: "run",
      });
    });
    const getResult = vi.fn(async () => resultData);
    const onResultLoaded = vi.fn();
    const onComplete = vi.fn();

    render(
      <StepConvert
        api={{ getStatus, getResult, getDownloadUrl }}
        sessionId="sess-run-1"
        result={null}
        usedPrepare={true}
        pollIntervalMs={20}
        onResultLoaded={onResultLoaded}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onComplete={onComplete}
        onEndSession={vi.fn()}
      />
    );

    expect(
      screen.getByRole("heading", { level: 1, name: "Đang chuyển đổi bài giảng" })
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(
        screen.getByText(/Giai đoạn hiện tại: khớp luật/)
      ).toBeInTheDocument();
    });
    expect(screen.getByText("60%")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "60"
    );

    for (const milestone of [
      "đang chờ",
      "tiền xử lý",
      "ASR",
      "khớp luật",
      "LLM",
      "xuất tệp",
      "hoàn tất",
    ]) {
      expect(screen.getByText(milestone)).toBeInTheDocument();
    }

    await waitFor(() => {
      expect(onResultLoaded).toHaveBeenCalledTimes(1);
    });
    expect(getResult).toHaveBeenCalledWith("sess-run-1", expect.any(AbortSignal));
    expect(onResultLoaded).toHaveBeenCalledWith(resultData);
    expect(onComplete).not.toHaveBeenCalled();
  });

  it("renders completion metrics, warnings, 4 download links, explicit onComplete CTA, and inline end-session confirmation", async () => {
    const user = userEvent.setup();
    const resultData = makeResultResponse({ duration: 3665 });
    const onComplete = vi.fn();
    const onEndSession = vi.fn();
    const getStatus = vi.fn();
    const getResult = vi.fn();
    const headingRef = createRef<HTMLHeadingElement>();

    render(
      <StepConvert
        api={{ getStatus, getResult, getDownloadUrl }}
        sessionId="sess-done-99"
        result={resultData}
        usedPrepare={true}
        onResultLoaded={vi.fn()}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onComplete={onComplete}
        onEndSession={onEndSession}
        headingRef={headingRef}
      />
    );

    // Should not poll when result is already loaded
    expect(getStatus).not.toHaveBeenCalled();
    expect(getResult).not.toHaveBeenCalled();

    // Completion heading
    const heading = screen.getByRole("heading", {
      level: 1,
      name: /Chuyển đổi hoàn tất/,
    });
    expect(heading).toBeInTheDocument();
    expect(headingRef.current).toBe(heading);

    // 4 compact metric tiles
    expect(screen.getByText("Thời lượng")).toBeInTheDocument();
    expect(screen.getByText("01:01:05")).toBeInTheDocument();

    expect(screen.getByText("Đoạn phụ đề")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();

    expect(screen.getByText("Đoạn bản đọc")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();

    expect(screen.getByText("Thuật ngữ đã chuẩn hóa")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();

    // Warnings
    expect(
      screen.getByText("Đoạn 01:20 có tiếng ồn nền nhẹ.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Không tìm thấy trang Wikipedia cho 1 thuật ngữ.")
    ).toBeInTheDocument();

    // 2x2 Download cards
    const expectedFormats: Array<{
      fmt: DownloadFormat;
      label: string;
      desc: string;
    }> = [
      { fmt: "srt", label: ".SRT", desc: "Phụ đề phổ biến (VLC, YouTube)" },
      { fmt: "vtt", label: ".VTT", desc: "Phụ đề web (HTML5)" },
      { fmt: "txt", label: ".TXT", desc: "Bản đọc văn bản thuần (UTF-8)" },
      { fmt: "docx", label: ".DOCX", desc: "Tài liệu Word để chỉnh sửa" },
    ];

    for (const item of expectedFormats) {
      const link = screen.getByRole("link", {
        name: new RegExp(item.label.replace(".", "\\."), "i"),
      });
      expect(link).toHaveAttribute(
        "href",
        `/api/sessions/sess-done-99/files/${item.fmt}`
      );
      expect(link).toHaveAttribute("download");
      expect(within(link).getByText(item.desc)).toBeInTheDocument();
    }

    // NEVER auto-calls onComplete on mount
    expect(onComplete).not.toHaveBeenCalled();

    // Calls onComplete ONLY when clicking the primary CTA
    const reviewBtn = screen.getByRole("button", {
      name: /Xem lại & chỉnh sửa chi tiết/,
    });
    await user.click(reviewBtn);
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete).toHaveBeenCalledWith({
      sessionId: "sess-done-99",
      result: resultData,
    });

    // End session requires inline confirmation
    const endBtn = screen.getByRole("button", {
      name: /Kết thúc phiên & chuyển tệp mới/,
    });
    await user.click(endBtn);
    expect(onEndSession).not.toHaveBeenCalled();
    expect(
      screen.getByText("Xóa tệp tạm của phiên này và bắt đầu mới?")
    ).toBeInTheDocument();

    // Cancel closes inline confirmation without calling onEndSession
    await user.click(screen.getByRole("button", { name: "Hủy" }));
    expect(onEndSession).not.toHaveBeenCalled();
    expect(
      screen.queryByText("Xóa tệp tạm của phiên này và bắt đầu mới?")
    ).not.toBeInTheDocument();

    // Confirm calls onEndSession
    await user.click(
      screen.getByRole("button", { name: /Kết thúc phiên & chuyển tệp mới/ })
    );
    await user.click(screen.getByRole("button", { name: "Xác nhận kết thúc" }));
    await waitFor(() => {
      expect(onEndSession).toHaveBeenCalledTimes(1);
    });
  });

  it("formats sub-hour duration as mm:ss and hides onComplete button when onComplete is omitted", () => {
    const resultData = makeResultResponse({ duration: 125, warnings: [] });

    render(
      <StepConvert
        api={{
          getStatus: vi.fn(),
          getResult: vi.fn(),
          getDownloadUrl,
        }}
        sessionId="sess-no-cb"
        result={resultData}
        usedPrepare={false}
        onResultLoaded={vi.fn()}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onEndSession={vi.fn()}
      />
    );

    expect(screen.getByText("02:05")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Xem lại & chỉnh sửa chi tiết/ })
    ).not.toBeInTheDocument();
  });

  it("displays ErrorAlert on conversion error with retry and context-aware back button", async () => {
    const user = userEvent.setup();
    let shouldFail = true;
    const resultData = makeResultResponse();

    const getStatus = vi.fn(async () => {
      if (shouldFail) {
        return makeStatus({
          stage: "LLM",
          progress: 0.75,
          state: "error",
          job_type: "run",
          error: {
            message_vi: "Quá trình xử lý LLM bị gián đoạn.",
            hint_vi: "Kiểm tra khóa API hoặc thử chuyển đổi lại.",
          },
        });
      }
      return makeStatus({
        stage: "hoàn tất",
        progress: 1,
        state: "done",
        job_type: "run",
      });
    });
    const getResult = vi.fn(async () => resultData);
    const onRetryRun = vi.fn(async () => {
      shouldFail = false;
    });
    const onBack = vi.fn();
    const onResultLoaded = vi.fn();

    const { rerender } = render(
      <StepConvert
        api={{ getStatus, getResult, getDownloadUrl }}
        sessionId="sess-run-err"
        result={null}
        usedPrepare={true}
        pollIntervalMs={20}
        onResultLoaded={onResultLoaded}
        onRetryRun={onRetryRun}
        onBack={onBack}
        onEndSession={vi.fn()}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(
      within(alert).getByText("Quá trình xử lý LLM bị gián đoạn.")
    ).toBeInTheDocument();
    expect(
      within(alert).getByText("Kiểm tra khóa API hoặc thử chuyển đổi lại.")
    ).toBeInTheDocument();

    // usedPrepare=true shows "Quay lại duyệt thuật ngữ"
    const backPrepareBtn = screen.getByRole("button", {
      name: /Quay lại duyệt thuật ngữ/,
    });
    await user.click(backPrepareBtn);
    expect(onBack).toHaveBeenCalledTimes(1);

    // usedPrepare=false shows "Quay lại chọn chủ đề"
    rerender(
      <StepConvert
        api={{ getStatus, getResult, getDownloadUrl }}
        sessionId="sess-run-err"
        result={null}
        usedPrepare={false}
        pollIntervalMs={20}
        onResultLoaded={onResultLoaded}
        onRetryRun={onRetryRun}
        onBack={onBack}
        onEndSession={vi.fn()}
      />
    );
    expect(
      screen.getByRole("button", { name: /Quay lại chọn chủ đề/ })
    ).toBeInTheDocument();

    // Retry restarts conversion and loads result
    await user.click(
      screen.getByRole("button", { name: /Thử lại chuyển đổi/ })
    );
    await waitFor(() => {
      expect(onRetryRun).toHaveBeenCalledTimes(1);
      expect(onResultLoaded).toHaveBeenCalledWith(resultData);
    });
  });
});
