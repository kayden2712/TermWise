import { describe, it, expect, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRef } from "react";
import { StepConvert } from "../components/StepConvert";
import type {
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
    job_type: "run",
    ...overrides,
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

describe("StepConvert", () => {
  const getDownloadUrl = (sessionId: string, fmt: DownloadFormat) =>
    `/api/sessions/${sessionId}/files/${fmt}`;

  it("displays Vietnamese stage, 0..100% progress, 8 two-pass milestones, and loads result on done", async () => {
    const resultData = makeResultResponse();
    let pollCount = 0;
    const getStatus = vi.fn(async () => {
      pollCount += 1;
      if (pollCount === 1) {
        return makeStatus({
          stage: "ASR lượt 2",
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
        hasTopic={true}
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
        screen.getByText(/Giai đoạn hiện tại: ASR lượt 2/)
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
      "ASR lượt 1 (thô)",
      "nhận diện chủ đề & glossary",
      "ASR lượt 2",
      "sửa lỗi & đánh dấu nghi ngờ",
      "xuất tệp",
      "hoàn tất",
    ]) {
      expect(screen.getByText(milestone)).toBeInTheDocument();
    }
    expect(screen.queryByText("tra cứu thuật ngữ")).not.toBeInTheDocument();

    await waitFor(() => {
      expect(onResultLoaded).toHaveBeenCalledTimes(1);
    });
    expect(getResult).toHaveBeenCalledWith("sess-run-1", expect.any(AbortSignal));
    expect(onResultLoaded).toHaveBeenCalledWith(resultData);
    expect(onComplete).not.toHaveBeenCalled();
  });

  it("renders all 8 two-pass milestones even when hasTopic is false", async () => {
    const getStatus = vi.fn(async () =>
      makeStatus({ stage: "ASR lượt 1 (thô)", progress: 0.35, state: "running" })
    );

    render(
      <StepConvert
        api={{ getStatus, getResult: vi.fn(), getDownloadUrl }}
        sessionId="sess-no-topic"
        result={null}
        hasTopic={false}
        pollIntervalMs={5000}
        onResultLoaded={vi.fn()}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onEndSession={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(getStatus).toHaveBeenCalledTimes(1);
    });

    for (const milestone of [
      "đang chờ",
      "tiền xử lý",
      "ASR lượt 1 (thô)",
      "nhận diện chủ đề & glossary",
      "ASR lượt 2",
      "sửa lỗi & đánh dấu nghi ngờ",
      "xuất tệp",
      "hoàn tất",
    ]) {
      expect(screen.getByText(milestone)).toBeInTheDocument();
    }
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
        hasTopic={true}
        onResultLoaded={vi.fn()}
        onRetryRun={vi.fn()}
        onBack={vi.fn()}
        onComplete={onComplete}
        onEndSession={onEndSession}
        headingRef={headingRef}
      />
    );

    expect(getStatus).not.toHaveBeenCalled();
    expect(getResult).not.toHaveBeenCalled();

    const heading = screen.getByRole("heading", {
      level: 1,
      name: /Chuyển đổi hoàn tất/,
    });
    expect(heading).toBeInTheDocument();
    expect(headingRef.current).toBe(heading);

    expect(screen.getByText("Thời lượng")).toBeInTheDocument();
    expect(screen.getByText("01:01:05")).toBeInTheDocument();
    expect(screen.getByText("Số câu")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Đoạn văn")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Thuật ngữ chuẩn hóa")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();

    expect(
      screen.queryByText("Đoạn 01:20 có tiếng ồn nền nhẹ.")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("Không tìm thấy trang Wikipedia cho 1 thuật ngữ.")
    ).not.toBeInTheDocument();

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

    expect(onComplete).not.toHaveBeenCalled();

    const reviewBtn = screen.getByRole("button", {
      name: /Xem lại & chỉnh sửa chi tiết/,
    });
    await user.click(reviewBtn);
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete).toHaveBeenCalledWith({
      sessionId: "sess-done-99",
      result: resultData,
    });

    const endBtn = screen.getByRole("button", {
      name: /Kết thúc phiên & chuyển tệp mới/,
    });
    await user.click(endBtn);
    expect(onEndSession).not.toHaveBeenCalled();
    expect(
      screen.getByText("Xóa tệp tạm của phiên này và bắt đầu mới?")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Hủy" }));
    expect(onEndSession).not.toHaveBeenCalled();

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
        hasTopic={false}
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

  it("displays ErrorAlert on conversion error with retry and back button", async () => {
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

    render(
      <StepConvert
        api={{ getStatus, getResult, getDownloadUrl }}
        sessionId="sess-run-err"
        result={null}
        hasTopic={true}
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

    const backBtn = screen.getByRole("button", {
      name: /Quay lại chọn chủ đề/,
    });
    await user.click(backBtn);
    expect(onBack).toHaveBeenCalledTimes(1);

    await user.click(
      screen.getByRole("button", { name: /Thử lại chuyển đổi/ })
    );
    await waitFor(() => {
      expect(onRetryRun).toHaveBeenCalledTimes(1);
      expect(onResultLoaded).toHaveBeenCalledWith(resultData);
    });
  });
});
