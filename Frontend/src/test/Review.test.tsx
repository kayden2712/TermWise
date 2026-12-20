import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Review } from "../pages/Review";
import { ApiClientError } from "../api/client";
import type { DownloadFormat, ResultResponse } from "../api/types";

function makeResult(overrides: Partial<ResultResponse> = {}): ResultResponse {
  return {
    raw: [
      { id: 1, start: 0, end: 8.5, text: "Xin chao cac ban hoc bách pro.", words: null },
      { id: 2, start: 8.5, end: 18.0, text: "Hôm nay ta tìm hiểu ô vờ phít tinh.", words: null },
      { id: 3, start: 18.0, end: 30.0, text: "Kết thúc phần giới thiệu.", words: null },
    ],
    processed: [
      { id: 1, start: 0, end: 8.5, text: "Xin chào các bạn học Backpropagation.", words: null },
      { id: 2, start: 8.5, end: 18.0, text: "Hôm nay ta tìm hiểu Overfitting.", words: null },
      { id: 3, start: 18.0, end: 30.0, text: "Kết thúc phần giới thiệu.", words: null },
    ],
    paragraphs: [
      {
        start: 0,
        end: 18.0,
        text: "Xin chào các bạn học Backpropagation. Hôm nay ta tìm hiểu Overfitting.",
      },
      {
        start: 18.0,
        end: 30.0,
        text: "Kết thúc phần giới thiệu.",
      },
    ],
    replacements: [
      {
        segment_id: 1,
        original: "bách pro",
        replaced: "Backpropagation",
        score: 0.95,
      },
      {
        segment_id: 2,
        original: "ô vờ phít tinh",
        replaced: "Overfitting",
        score: 0.91,
      },
    ],
    summary: {
      overall: "Bài giảng giới thiệu về thuật toán lan truyền ngược và hiện tượng quá khớp.",
      sections: [
        {
          start: 0,
          title: "Giới thiệu Backpropagation",
          note: "Khái niệm đạo hàm ngược",
          detail: "Giải thích cách cập nhật trọng số trong mạng nơ-ron.",
        },
        {
          start: 18.0,
          title: "Hiện tượng Overfitting",
          note: "Cách nhận biết và khắc phục",
          detail: "Phân biệt lỗi huấn luyện và lỗi kiểm thử.",
        },
      ],
      keywords: ["Backpropagation", "Overfitting"],
      questions: [
        "Backpropagation dùng để làm gì trong huấn luyện mạng nơ-ron?",
        "Làm sao nhận biết mô hình đang bị Overfitting?",
      ],
      warnings: [],
    },
    warnings: ["Đoạn 00:12 có tạp âm nhẹ."],
    duration: 30,
    files: ["srt", "vtt", "txt", "docx"],
    rtf: { total: 0.3 },
    ...overrides,
  };
}

function createMockReviewApi(
  overrides: Partial<{
    updateEdits: ReturnType<typeof vi.fn>;
    getAudioUrl: ReturnType<typeof vi.fn>;
    getDownloadUrl: ReturnType<typeof vi.fn>;
    deleteSession: ReturnType<typeof vi.fn>;
    saveGlossaryTerms: ReturnType<typeof vi.fn>;
  }> = {}
) {
  return {
    updateEdits:
      overrides.updateEdits ??
      vi.fn().mockImplementation(async (_sid, body) => ({
        segments: body.segments,
        paragraphs: body.paragraphs,
        updated: true,
      })),
    getAudioUrl:
      overrides.getAudioUrl ??
      vi.fn((sid: string) => `/api/sessions/${sid}/audio`),
    getDownloadUrl:
      overrides.getDownloadUrl ??
      vi.fn((sid: string, fmt: DownloadFormat) => `/api/sessions/${sid}/files/${fmt}`),
    deleteSession:
      overrides.deleteSession ??
      vi.fn().mockResolvedValue({ deleted: true, session_id: "sess-review-1" }),
    ...(overrides.saveGlossaryTerms
      ? { saveGlossaryTerms: overrides.saveGlossaryTerms }
      : {}),
  };
}

describe("Review Studio (Task 16)", () => {
  it("renders metadata, metrics, warnings, audio element, and 4 exact download links", () => {
    const api = createMockReviewApi();
    const result = makeResult();

    const { container } = render(
      <Review
        api={api}
        sessionId="sess-review-1"
        filename="Bai_giang_ML_Tuan_03.mp4"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );

    expect(
      screen.getByRole("heading", { name: "Bai_giang_ML_Tuan_03.mp4" })
    ).toBeInTheDocument();
    expect(screen.getByText("Offline")).toBeInTheDocument();

    // Audio element wired to api.getAudioUrl
    const audio = container.querySelector("audio") as HTMLAudioElement;
    expect(audio).not.toBeNull();
    expect(audio.getAttribute("src")).toBe("/api/sessions/sess-review-1/audio");

    // 4 metric summary cards
    expect(screen.getByText("Thời lượng")).toBeInTheDocument();
    expect(screen.getByText("Số câu")).toBeInTheDocument();
    expect(screen.getByText("Đoạn văn")).toBeInTheDocument();
    expect(screen.getByText("Thuật ngữ chuẩn hóa")).toBeInTheDocument();

    // Warning callout is hidden
    expect(
      screen.queryByText("Đoạn 00:12 có tạp âm nhẹ.")
    ).not.toBeInTheDocument();

    // 4 exact download links
    const formats: Array<{ fmt: DownloadFormat; label: string }> = [
      { fmt: "srt", label: ".SRT" },
      { fmt: "vtt", label: ".VTT" },
      { fmt: "txt", label: ".TXT" },
      { fmt: "docx", label: ".DOCX" },
    ];
    for (const { fmt, label } of formats) {
      const link = screen.getByRole("link", {
        name: new RegExp(label.replace(".", "\\."), "i"),
      });
      expect(link).toHaveAttribute(
        "href",
        `/api/sessions/sess-review-1/files/${fmt}`
      );
      expect(link).toHaveAttribute("download");
    }
  });

  it("seeks audio.currentTime when clicking a subtitle row or TOC section, and highlights the active segment on timeupdate", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();
    const result = makeResult();

    const { container } = render(
      <Review
        api={api}
        sessionId="sess-review-1"
        filename="lecture.mp3"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );

    const audio = container.querySelector("audio") as HTMLAudioElement;
    expect(audio).not.toBeNull();

    // Click second subtitle row (raw text area) -> seeks to 8.5s
    await user.click(screen.getByText("Hôm nay ta tìm hiểu ô vờ phít tinh."));
    expect(audio.currentTime).toBeCloseTo(8.5, 2);

    // Fire timeupdate at 10.0s -> segment 2 (8.5..18.0) highlighted as active
    audio.currentTime = 10.0;
    fireEvent.timeUpdate(audio);

    const seg2Row = screen
      .getByLabelText("Chỉnh sửa phụ đề câu 2")
      .closest("[data-segment-row]") as HTMLElement;
    const seg1Row = screen
      .getByLabelText("Chỉnh sửa phụ đề câu 1")
      .closest("[data-segment-row]") as HTMLElement;

    expect(seg2Row).toHaveAttribute("data-active", "true");
    expect(seg1Row).toHaveAttribute("data-active", "false");

    // Advance timeupdate to 20.0s -> segment 3 active
    audio.currentTime = 20.0;
    fireEvent.timeUpdate(audio);
    const seg3Row = screen
      .getByLabelText("Chỉnh sửa phụ đề câu 3")
      .closest("[data-segment-row]") as HTMLElement;
    expect(seg3Row).toHaveAttribute("data-active", "true");
    expect(seg2Row).toHaveAttribute("data-active", "false");

    // Switch to Tab 4: Tóm tắt & Mục lục and click second section (start: 18.0)
    await user.click(
      screen.getByRole("tab", { name: /Tóm tắt & Mục lục/i })
    );
    expect(
      screen.getByText(
        "Bài giảng giới thiệu về thuật toán lan truyền ngược và hiện tượng quá khớp."
      )
    ).toBeInTheDocument();
    expect(screen.getByText("Backpropagation")).toBeInTheDocument();
    expect(
      screen.getByText("Backpropagation dùng để làm gì trong huấn luyện mạng nơ-ron?")
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: /Hiện tượng Overfitting/i })
    );
    expect(audio.currentTime).toBeCloseTo(18.0, 2);
  });

  it("tracks dirty state across subtitle & paragraph edits, calls api.updateEdits with unchanged timestamps, and clears dirty badge on save", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();
    const result = makeResult();

    render(
      <Review
        api={api}
        sessionId="sess-review-1"
        filename="lecture.mp3"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );

    // Initially clean ("Đã lưu")
    expect(screen.getByRole("status")).toHaveTextContent("Đã lưu");

    // Edit subtitle segment 1
    const seg1Input = screen.getByLabelText("Chỉnh sửa phụ đề câu 1");
    await user.clear(seg1Input);
    await user.type(seg1Input, "Xin chào các bạn học thuật toán Backpropagation.");

    expect(screen.getByRole("status")).toHaveTextContent("Chưa lưu thay đổi");

    // Switch to Tab 2 (Bản đọc) and edit paragraph 2
    await user.click(screen.getByRole("tab", { name: /Bản đọc/i }));
    const para2Input = screen.getByLabelText("Chỉnh sửa đoạn bản đọc 2");
    await user.clear(para2Input);
    await user.type(para2Input, "Kết thúc phần giới thiệu tổng quan.");

    // Save edits
    await user.click(screen.getByRole("button", { name: /Lưu chỉnh sửa/i }));

    await waitFor(() => {
      expect(api.updateEdits).toHaveBeenCalledTimes(1);
    });

    const [calledSessionId, payload] = api.updateEdits.mock.calls[0];
    expect(calledSessionId).toBe("sess-review-1");
    expect(payload.segments[0]).toMatchObject({
      id: 1,
      start: 0,
      end: 8.5,
      text: "Xin chào các bạn học thuật toán Backpropagation.",
    });
    expect(payload.segments[1]).toMatchObject({
      id: 2,
      start: 8.5,
      end: 18.0,
    });
    expect(payload.paragraphs[1]).toMatchObject({
      start: 18.0,
      end: 30.0,
      text: "Kết thúc phần giới thiệu tổng quan.",
    });

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Đã lưu");
    });
  });

  it("shows ErrorAlert and keeps dirty state when api.updateEdits rejects", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi({
      updateEdits: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(
            "Không thể lưu chỉnh sửa.",
            "Kiểm tra kết nối máy chủ và thử lại.",
            500
          )
        ),
    });

    render(
      <Review
        api={api}
        sessionId="sess-review-1"
        initialResult={makeResult()}
        onEndSession={vi.fn()}
      />
    );

    const seg1Input = screen.getByLabelText("Chỉnh sửa phụ đề câu 1");
    await user.type(seg1Input, " Thêm chữ");
    await user.click(screen.getByRole("button", { name: /Lưu chỉnh sửa/i }));

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Không thể lưu chỉnh sửa.")).toBeInTheDocument();
    expect(
      within(alert).getByText("Kiểm tra kết nối máy chủ và thử lại.")
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Chưa lưu thay đổi");
  });

  it("filters replaced terms, seeks audio on timestamp click, and reverts/restores text in processed segment", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();
    const result = makeResult();

    const { container } = render(
      <Review
        api={api}
        sessionId="sess-review-1"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );
    const audio = container.querySelector("audio") as HTMLAudioElement;

    // Open Tab 3: Thuật ngữ đã thay (2)
    await user.click(
      screen.getByRole("tab", { name: /Thuật ngữ đã thay \(2\)/i })
    );

    expect(screen.getByText("bách pro")).toBeInTheDocument();
    expect(screen.getByText("ô vờ phít tinh")).toBeInTheDocument();

    // Filter rows
    const filterInput = screen.getByPlaceholderText("Lọc thuật ngữ đã thay...");
    await user.type(filterInput, "Overfitting");
    expect(screen.getByText("ô vờ phít tinh")).toBeInTheDocument();
    expect(screen.queryByText("bách pro")).not.toBeInTheDocument();

    // Click timestamp jump button on Overfitting row (segment 2 starts at 8.5s -> 00:09 or 00:08)
    const overfittingRow = screen.getByText("ô vờ phít tinh").closest("tr") as HTMLElement;
    const jumpBtn = within(overfittingRow).getByRole("button", {
      name: /Nhảy tới mốc/i,
    });
    await user.click(jumpBtn);
    expect(audio.currentTime).toBeCloseTo(8.5, 2);

    // Click Hoàn tác -> reverts Overfitting back to "ô vờ phít tinh" in segment 2 & marks dirty
    const revertBtn = within(overfittingRow).getByRole("button", {
      name: /Hoàn tác/i,
    });
    await user.click(revertBtn);

    expect(screen.getByRole("status")).toHaveTextContent("Chưa lưu thay đổi");
    expect(
      within(overfittingRow).getByRole("button", { name: /Khôi phục/i })
    ).toBeInTheDocument();

    // Verify processed segment 2 text was actually reverted in Tab 1
    await user.click(screen.getByRole("tab", { name: /^Phụ đề$/i }));
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 2")).toHaveValue(
      "Hôm nay ta tìm hiểu ô vờ phít tinh."
    );

    // Toggle Khôi phục back in Tab 3 and verify restored text
    await user.click(
      screen.getByRole("tab", { name: /Thuật ngữ đã thay \(2\)/i })
    );
    const restoreBtn = screen.getByRole("button", { name: /Khôi phục/i });
    await user.click(restoreBtn);
    await user.click(screen.getByRole("tab", { name: /^Phụ đề$/i }));
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 2")).toHaveValue(
      "Hôm nay ta tìm hiểu Overfitting."
    );
  });

  it("seeks audio via clickable SVG waveform and paragraph timestamp button", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();

    const { container } = render(
      <Review
        api={api}
        sessionId="sess-review-1"
        initialResult={makeResult()}
        onEndSession={vi.fn()}
      />
    );
    const audio = container.querySelector("audio") as HTMLAudioElement;

    // Click waveform at 50% width -> seeks to 15s of 30s duration
    const slider = screen.getByRole("slider", {
      name: /Thanh tua sóng âm thanh/i,
    });
    vi.spyOn(slider, "getBoundingClientRect").mockReturnValue({
      left: 0,
      top: 0,
      width: 200,
      height: 96,
      right: 200,
      bottom: 96,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    fireEvent.click(slider, { clientX: 100 });
    expect(audio.currentTime).toBeCloseTo(15, 1);

    // Click paragraph 2 timestamp button (18s -> 00:18) in Tab 2
    await user.click(screen.getByRole("tab", { name: /Bản đọc/i }));
    await user.click(screen.getByRole("button", { name: "00:18" }));
    expect(audio.currentTime).toBeCloseTo(18, 1);
  });

  it("supports player controls (-10s, +10s, playback speed cycle) and beforeunload unsaved guard + end-session confirmation", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();
    const onEndSession = vi.fn();

    const { container } = render(
      <Review
        api={api}
        sessionId="sess-review-1"
        initialResult={makeResult()}
        onEndSession={onEndSession}
      />
    );
    const audio = container.querySelector("audio") as HTMLAudioElement;

    // Speed cycle: 1.0x -> 1.25x -> 1.5x -> 0.75x -> 1.0x
    const speedBtn = screen.getByRole("button", { name: /Tốc độ phát/i });
    expect(speedBtn).toHaveTextContent("1.0x");
    await user.click(speedBtn);
    expect(speedBtn).toHaveTextContent("1.25x");
    expect(audio.playbackRate).toBe(1.25);

    // +10s and -10s controls
    await user.click(screen.getByRole("button", { name: /Tua tới 10 giây/i }));
    expect(audio.currentTime).toBeCloseTo(10, 1);
    await user.click(screen.getByRole("button", { name: /Tua lùi 10 giây/i }));
    expect(audio.currentTime).toBeCloseTo(0, 1);

    // Clean state: beforeunload is NOT prevented
    const cleanEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(cleanEvent);
    expect(cleanEvent.defaultPrevented).toBe(false);

    // Make an edit -> dirty -> beforeunload IS prevented
    await user.type(screen.getByLabelText("Chỉnh sửa phụ đề câu 1"), "!");
    const dirtyEvent = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirtyEvent);
    expect(dirtyEvent.defaultPrevented).toBe(true);

    // End session requires confirmation and warns about unsaved changes
    await user.click(screen.getByRole("button", { name: /Kết thúc phiên/i }));
    expect(api.deleteSession).not.toHaveBeenCalled();
    expect(onEndSession).not.toHaveBeenCalled();
    expect(screen.getByText(/thay đổi chưa lưu/i)).toBeInTheDocument();

    // Confirm calls deleteSession and onEndSession
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );
    await waitFor(() => {
      expect(api.deleteSession).toHaveBeenCalledWith("sess-review-1");
      expect(onEndSession).toHaveBeenCalledTimes(1);
    });
  });

  it("still ends session when deleteSession fails (e.g. expired or 404)", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi({
      deleteSession: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError("Không tìm thấy phiên", "", 404)
        ),
    });
    const onEndSession = vi.fn();

    render(
      <Review
        api={api}
        sessionId="sess-expired"
        initialResult={makeResult()}
        onEndSession={onEndSession}
      />
    );

    await user.click(screen.getByRole("button", { name: /Thoát phiên/i }));
    await user.click(
      screen.getByRole("button", { name: /Xác nhận kết thúc/i })
    );

    await waitFor(() => {
      expect(api.deleteSession).toHaveBeenCalledWith("sess-expired");
      expect(onEndSession).toHaveBeenCalledTimes(1);
    });
  });

  it("renders empty-state fallback texts when summary fields are empty", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();
    const result = makeResult({
      summary: {
        overall: "",
        sections: [],
        keywords: [],
        questions: [],
        warnings: [],
      },
    });

    render(
      <Review
        api={api}
        sessionId="sess-empty-summary"
        filename="lecture.mp3"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );

    await user.click(
      screen.getByRole("tab", { name: /Tóm tắt & Mục lục/i })
    );

    expect(
      screen.getByText("Chưa có tóm tắt tổng quan cho bài giảng này.")
    ).toBeInTheDocument();
    expect(screen.getByText("Chưa có mục lục chi tiết.")).toBeInTheDocument();
    expect(
      screen.getByText("Không có từ khóa được trích xuất.")
    ).toBeInTheDocument();
    expect(screen.getByText("Chưa có câu hỏi ôn tập.")).toBeInTheDocument();
  });

  it("renders 'Đánh giá phiên này' button when onEvaluateSession is provided and calls it with sessionId and filename", async () => {
    const user = userEvent.setup();
    const api = createMockReviewApi();
    const onEvaluateSession = vi.fn();

    const { rerender } = render(
      <Review
        api={api}
        sessionId="sess-review-1"
        filename="Bai_giang_ML_Tuan_03.mp4"
        initialResult={makeResult()}
        onEndSession={vi.fn()}
      />
    );

    expect(
      screen.queryByRole("button", { name: /Đánh giá phiên này/i })
    ).not.toBeInTheDocument();

    rerender(
      <Review
        api={api}
        sessionId="sess-review-1"
        filename="Bai_giang_ML_Tuan_03.mp4"
        initialResult={makeResult()}
        onEndSession={vi.fn()}
        onEvaluateSession={onEvaluateSession}
      />
    );

    const evalBtn = screen.getByRole("button", { name: /Đánh giá phiên này/i });
    expect(evalBtn).toBeInTheDocument();

    await user.click(evalBtn);
    expect(onEvaluateSession).toHaveBeenCalledTimes(1);
    expect(onEvaluateSession).toHaveBeenCalledWith(
      "sess-review-1",
      "Bai_giang_ML_Tuan_03.mp4"
    );
  });

  it("renders detected topic badge, filters/jumps suspicious items, and saves suggested corrections on confirm", async () => {
    const user = userEvent.setup();
    const saveGlossaryTerms = vi.fn().mockResolvedValue({
      domain: "ai",
      saved_count: 1,
      total_terms: 12,
    });
    const updateEdits = vi.fn().mockImplementation(async (_sid, body) => ({
      segments: body.segments,
      paragraphs: body.paragraphs,
      updated: true,
      suggested_terms: [
        {
          original: "VL3",
          replacement: "Veo 3",
          keep_english: true,
          occurrences: 1,
        },
      ],
      suggested_domain: "ai",
    }));
    const api = createMockReviewApi({ updateEdits, saveGlossaryTerms });

    const result = makeResult({
      detected_topic: {
        domain_slug: "ai",
        domain_label: "Trí tuệ nhân tạo",
        topic_summary: "Video AI",
        subtopics: ["Veo 3"],
      },
      suspicious: [
        {
          segment_id: 1,
          text: "VL3",
          start: 3.2,
          end: 4.1,
          reason: "low_asr_prob",
          confidence: 0.42,
        },
        {
          segment_id: 3,
          text: "kờ lát",
          start: 22.5,
          end: 23.4,
          reason: "unresolved_signal",
          confidence: null,
        },
      ],
    });

    const { container } = render(
      <Review
        api={api}
        sessionId="sess-topic-1"
        filename="ai_lecture.mp4"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );
    const audio = container.querySelector("audio") as HTMLAudioElement;

    // 1. Topic badge & suspicious metric card (valid HTML <dl> > <div> > <dt>/<dd>)
    expect(screen.getByText("Chủ đề: Trí tuệ nhân tạo")).toBeInTheDocument();
    const statsRegion = screen.getByRole("region", { name: /Thống kê bản ghi/i });
    const dl = statsRegion.querySelector("dl");
    expect(dl).not.toBeNull();
    for (const child of Array.from(dl!.children)) {
      expect(child.tagName).toBe("DIV");
    }
    for (const btn of Array.from(dl!.querySelectorAll("button"))) {
      expect(btn.querySelector("dt, dd")).toBeNull();
    }
    const suspiciousCard = within(statsRegion).getByRole("button", {
      name: /Chỗ nghi ngờ/i,
    });
    expect(within(suspiciousCard).getByText("2")).toBeInTheDocument();

    // All 3 segments initially visible
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 1")).toBeInTheDocument();
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 2")).toBeInTheDocument();
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 3")).toBeInTheDocument();

    // Reason labels rendered on suspicious chips
    expect(screen.getByText(/Độ tin cậy ASR thấp/i)).toBeInTheDocument();
    expect(screen.getByText(/Từ lạ chưa rõ/i)).toBeInTheDocument();

    // 2. Filter toggle "Chỉ xem chỗ nghi ngờ (2)"
    const filterToggle = screen.getByRole("button", {
      name: /Chỉ xem chỗ nghi ngờ \(2\)/i,
    });
    expect(filterToggle).toHaveAttribute("aria-pressed", "false");
    await user.click(filterToggle);
    expect(filterToggle).toHaveAttribute("aria-pressed", "true");

    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 1")).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Chỉnh sửa phụ đề câu 2")
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 3")).toBeInTheDocument();

    // Jump button cycles through suspicious items
    const nextSuspiciousBtn = screen.getByRole("button", {
      name: /Chỗ nghi ngờ tiếp theo/i,
    });
    await user.click(nextSuspiciousBtn);
    expect(audio.currentTime).toBeCloseTo(3.2, 2);
    await user.click(nextSuspiciousBtn);
    expect(audio.currentTime).toBeCloseTo(22.5, 2);

    // Clicking suspicious chip directly seeks audio to item.start
    const vl3Chip = screen.getByRole("button", { name: /VL3/i });
    await user.click(vl3Chip);
    expect(audio.currentTime).toBeCloseTo(3.2, 2);

    // 3. Edit segment 1 & save
    const seg1Input = screen.getByLabelText("Chỉnh sửa phụ đề câu 1");
    await user.clear(seg1Input);
    await user.type(seg1Input, "Xin chào các bạn học Veo 3.");
    await user.click(screen.getByRole("button", { name: /Lưu chỉnh sửa/i }));

    // 4. Confirmation panel renders & saves to glossary memory
    const confirmSection = await screen.findByRole("region", {
      name: /Gợi ý lưu vào bộ nhớ lĩnh vực/i,
    });
    expect(within(confirmSection).getByLabelText(/Gói lĩnh vực/i)).toHaveValue(
      "ai"
    );
    expect(within(confirmSection).getByText("VL3")).toBeInTheDocument();
    expect(within(confirmSection).getByText("Veo 3")).toBeInTheDocument();

    await user.click(
      within(confirmSection).getByRole("button", {
        name: /Lưu vào bộ nhớ lĩnh vực/i,
      })
    );

    await waitFor(() => {
      expect(saveGlossaryTerms).toHaveBeenCalledWith("ai", {
        terms: [{ original: "VL3", term: "Veo 3", keep_english: true }],
      });
    });
    expect(
      await screen.findByText(/Đã lưu 1 thuật ngữ vào gói ai/i)
    ).toBeInTheDocument();
  });

  it("supports suspicious stat card jump, llm_fallback label, dismissing suggestions, and saveGlossaryTerms error alert", async () => {
    const user = userEvent.setup();
    const saveGlossaryTerms = vi
      .fn()
      .mockRejectedValue(
        new ApiClientError("Không lưu được từ điển.", "Thử lại sau.", 500)
      );
    const updateEdits = vi.fn().mockImplementation(async (_sid, body) => ({
      segments: body.segments,
      paragraphs: body.paragraphs,
      updated: true,
      suggested_terms: [
        {
          original: "phờ rêm",
          replacement: "Framework",
          keep_english: true,
          occurrences: 2,
        },
        {
          original: "đít lơn",
          replacement: "Deep Learning",
          keep_english: true,
          occurrences: 1,
        },
      ],
      suggested_domain: "",
    }));
    const api = createMockReviewApi({ updateEdits, saveGlossaryTerms });

    const result = makeResult({
      detected_topic: {
        domain_slug: "cs",
        domain_label: "Khoa học máy tính",
        topic_summary: "",
        subtopics: [],
      },
      suspicious: [
        {
          segment_id: 2,
          text: "ô vờ phít",
          start: 10.5,
          end: 11.2,
          reason: "llm_fallback",
          confidence: null,
        },
      ],
    });

    render(
      <Review
        api={api}
        sessionId="sess-topic-2"
        filename="cs.mp4"
        initialResult={result}
        onEndSession={vi.fn()}
      />
    );

    expect(screen.getByText(/Fallback trước LLM/i)).toBeInTheDocument();

    // Switch to another tab, then click Chỗ nghi ngờ stat card -> switches back to subtitles & activates filter
    await user.click(screen.getByRole("tab", { name: /Bản đọc/i }));
    await user.click(screen.getByRole("button", { name: /Chỗ nghi ngờ/i }));
    expect(
      screen.getByRole("button", { name: /Chỉ xem chỗ nghi ngờ \(1\)/i })
    ).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Chỉnh sửa phụ đề câu 2")).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Chỉnh sửa phụ đề câu 1")
    ).not.toBeInTheDocument();

    // Save edits -> panel defaults domain to detected_topic.domain_slug ("cs")
    await user.type(screen.getByLabelText("Chỉnh sửa phụ đề câu 2"), "!");
    await user.click(screen.getByRole("button", { name: /Lưu chỉnh sửa/i }));

    const domainInput = await screen.findByLabelText(/Gói lĩnh vực/i);
    expect(domainInput).toHaveValue("cs");
    expect(screen.getByText(/2 lần/i)).toBeInTheDocument();

    // Uncheck second item, edit domain, attempt save -> ErrorAlert
    const checkboxes = screen.getAllByRole("checkbox");
    expect(checkboxes).toHaveLength(2);
    await user.click(checkboxes[1]);
    await user.clear(domainInput);
    await user.type(domainInput, "ai-custom");

    await user.click(
      screen.getByRole("button", { name: /Lưu vào bộ nhớ lĩnh vực/i })
    );

    await waitFor(() => {
      expect(saveGlossaryTerms).toHaveBeenCalledWith("ai-custom", {
        terms: [
          { original: "phờ rêm", term: "Framework", keep_english: true },
        ],
      });
    });

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Không lưu được từ điển.")).toBeInTheDocument();

    // Click Bỏ qua -> closes panel cleanly
    await user.click(screen.getByRole("button", { name: /Bỏ qua/i }));
    expect(
      screen.queryByRole("button", { name: /Lưu vào bộ nhớ lĩnh vực/i })
    ).not.toBeInTheDocument();
  });
});
