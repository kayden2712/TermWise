import { createRef, useReducer } from "react";
import { describe, it, expect, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StepCandidates } from "../components/StepCandidates";
import { ApiClientError } from "../api/client";
import {
  initialWizardState,
  toEditableCandidates,
  wizardReducer,
} from "../hooks/useWizardState";
import type {
  CandidateDTO,
  VariantEvidenceDTO,
  WizardState,
} from "../api/types";

function makeEvidence(
  overrides: Partial<VariantEvidenceDTO> = {}
): VariantEvidenceDTO {
  return {
    variant: "bách pro",
    segment_id: 1,
    sentence: "Thuật toán bách pro giúp huấn luyện mạng nơ-ron.",
    replaced: "Thuật toán Backpropagation giúp huấn luyện mạng nơ-ron.",
    match_count: 3,
    ...overrides,
  };
}

function makeCandidate(
  overrides: {
    term?: string;
    source?: CandidateDTO["term"]["source"];
    variants?: string[];
    keep_english?: boolean;
    vi_equivalent?: string | null;
    source_title?: string | null;
    evidence?: VariantEvidenceDTO[];
    status?: string;
    flags?: string[];
  } = {}
): CandidateDTO {
  return {
    term: {
      term: overrides.term ?? "Transformer",
      variants: overrides.variants ?? ["chan phom mo"],
      keep_english: overrides.keep_english ?? true,
      vi_equivalent: overrides.vi_equivalent ?? null,
      source: overrides.source ?? "wiki",
      source_title: overrides.source_title ?? null,
      source_page: null,
      retrieved_at: null,
      score: 0.9,
    },
    evidence: overrides.evidence ?? [],
    status: overrides.status ?? "verified",
    flags: overrides.flags ?? [],
  };
}

const SAMPLE_CANDIDATES: CandidateDTO[] = [
  makeCandidate({
    term: "Transformer",
    source: "wiki",
    variants: ["chan phom mo", "trans pho mo"],
    keep_english: true,
    vi_equivalent: "Kiến trúc biến đổi",
    source_title: "Transformer (deep learning)",
    evidence: [
      makeEvidence({
        variant: "chan phom mo",
        segment_id: 2,
        sentence: "Mô hình chan phom mo xử lý song song tốt hơn.",
        replaced: "Mô hình Transformer xử lý song song tốt hơn.",
        match_count: 2,
      }),
    ],
    status: "verified",
    flags: [],
  }),
  makeCandidate({
    term: "Attention",
    source: "wiki",
    variants: ["ờ ten sần"],
    keep_english: true,
    vi_equivalent: "Cơ chế chú ý",
    source_title: "Attention (machine learning)",
    evidence: [],
    status: "verified",
    flags: [],
  }),
  makeCandidate({
    term: "Backpropagation",
    source: "asr_raw",
    variants: ["bách pro", "bắc pro"],
    keep_english: true,
    evidence: [
      makeEvidence({
        variant: "bách pro",
        segment_id: 4,
        sentence: "Chúng ta tính đạo hàm ngược bằng bách pro.",
        replaced: "Chúng ta tính đạo hàm ngược bằng Backpropagation.",
        match_count: 5,
      }),
      makeEvidence({
        variant: "bắc pro",
        segment_id: 9,
        sentence: "Bước bắc pro cập nhật trọng số từng lớp.",
        replaced: "Bước Backpropagation cập nhật trọng số từng lớp.",
        match_count: 2,
      }),
    ],
    status: "unverified",
    flags: ["khớp nhiều đoạn"],
  }),
  makeCandidate({
    term: "Gradient Descent",
    source: "doc",
    variants: ["gra di en"],
    keep_english: false,
    vi_equivalent: "Hạ bậc độ dốc",
    source_title: "slide-tuan-3.pdf",
    evidence: [],
    status: "verified",
    flags: [],
  }),
];

function makeInitialState(overrides: Partial<WizardState> = {}): WizardState {
  return {
    ...initialWizardState,
    step: 4,
    topicMode: "new_topic",
    usedPrepare: true,
    candidates: toEditableCandidates(SAMPLE_CANDIDATES),
    candidateWarnings: [],
    saveGlossaryEnabled: false,
    glossaryDomainName: "",
    ...overrides,
  };
}

interface HarnessProps {
  initialState?: WizardState;
  onBack?: () => void;
  onStartConvert?: () => void | Promise<void>;
  isSubmitting?: boolean;
  submitError?: ApiClientError | null;
  headingRef?: React.RefObject<HTMLHeadingElement | null>;
  onStateChange?: (state: WizardState) => void;
}

function StepCandidatesHarness({
  initialState = makeInitialState(),
  onBack = vi.fn(),
  onStartConvert = vi.fn(),
  isSubmitting = false,
  submitError = null,
  headingRef,
  onStateChange,
}: HarnessProps) {
  const [state, dispatch] = useReducer(wizardReducer, initialState);
  onStateChange?.(state);

  return (
    <StepCandidates
      state={state}
      dispatch={dispatch}
      onBack={onBack}
      onStartConvert={onStartConvert}
      isSubmitting={isSubmitting}
      submitError={submitError}
      headingRef={headingRef}
    />
  );
}

describe("StepCandidates", () => {
  it("renders heading, warnings, and leaves all candidates including asr_raw unchecked initially", () => {
    const headingRef = createRef<HTMLHeadingElement>();
    const initialState = makeInitialState({
      candidateWarnings: [
        "Không tìm thấy trang Wikipedia tiếng Việt cho một số từ.",
      ],
    });

    render(
      <StepCandidatesHarness
        initialState={initialState}
        headingRef={headingRef}
      />
    );

    const heading = screen.getByRole("heading", {
      level: 1,
      name: "Duyệt danh sách thuật ngữ",
    });
    expect(heading).toBeInTheDocument();
    expect(heading).toHaveAttribute("tabindex", "-1");
    expect(headingRef.current).toBe(heading);

    expect(
      screen.getByText(
        "Không tìm thấy trang Wikipedia tiếng Việt cho một số từ."
      )
    ).toBeInTheDocument();

    const transformerCb = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Transformer",
    });
    const attentionCb = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Attention",
    });
    const backpropCb = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Backpropagation",
    });
    const gradientCb = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Gradient Descent",
    });

    expect(transformerCb).not.toBeChecked();
    expect(attentionCb).not.toBeChecked();
    expect(backpropCb).not.toBeChecked();
    expect(gradientCb).not.toBeChecked();

    expect(screen.getByRole("status")).toHaveTextContent(
      "Đã chọn 0 trên 4 thuật ngữ"
    );
  });

  it("filters to Wikipedia and bulk-selects ONLY wiki items, leaving asr_raw and doc unchecked", async () => {
    const user = userEvent.setup();
    render(<StepCandidatesHarness />);

    // Filter to Wikipedia tab
    const wikiTab = screen.getByRole("button", { name: /^Wikipedia\s*\(2\)/ });
    await user.click(wikiTab);
    expect(wikiTab).toHaveAttribute("aria-pressed", "true");

    // Only wiki items should be visible
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Attention" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", {
        name: "Chọn thuật ngữ Gradient Descent",
      })
    ).not.toBeInTheDocument();

    // Click bulk select Wikipedia
    await user.click(
      screen.getByRole("button", { name: "Chọn tất cả Wikipedia" })
    );

    expect(screen.getByRole("status")).toHaveTextContent(
      "Đã chọn 2 trên 4 thuật ngữ"
    );

    // Switch back to Tất cả to verify asr_raw and doc remain unchecked
    await user.click(screen.getByRole("button", { name: /^Tất cả\s*\(4\)/ }));

    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Attention" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Gradient Descent" })
    ).not.toBeChecked();
  });

  it("on 'Tất cả' tab, safe bulk select only selects Wikipedia and 'Bỏ chọn tất cả' clears all selections", async () => {
    const user = userEvent.setup();
    render(<StepCandidatesHarness />);

    await user.click(
      screen.getByRole("button", { name: "Chọn tất cả Wikipedia (2)" })
    );

    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Attention" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Gradient Descent" })
    ).not.toBeChecked();

    // Also manually check asr_raw then deselect all
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Đã chọn 3 trên 4 thuật ngữ"
    );

    await user.click(screen.getByRole("button", { name: "Bỏ chọn tất cả" }));
    expect(screen.getByRole("status")).toHaveTextContent(
      "Đã chọn 0 trên 4 thuật ngữ"
    );
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).not.toBeChecked();
  });

  it("displays evidence (sentence, replaced, match_count) and warning flags for unverified/asr_raw items and expands +N ví dụ khác", async () => {
    const user = userEvent.setup();
    render(<StepCandidatesHarness />);

    // Warning flag is visible
    expect(screen.getByText("khớp nhiều đoạn")).toBeInTheDocument();
    expect(screen.getByText("Chưa xác thực")).toBeInTheDocument();

    // First evidence for asr_raw is immediately visible (defaultOpen=true): both Trước (sentence) and Sau (replaced)
    const firstEvidenceLines = screen.getAllByText(
      /Chúng ta tính đạo hàm ngược bằng/
    );
    expect(firstEvidenceLines).toHaveLength(2);
    expect(firstEvidenceLines[0]).toHaveTextContent(
      "Chúng ta tính đạo hàm ngược bằng bách pro."
    );
    expect(firstEvidenceLines[1]).toHaveTextContent(
      "Chúng ta tính đạo hàm ngược bằng Backpropagation."
    );
    expect(screen.getByText("Khớp 5 đoạn")).toBeInTheDocument();

    // Second evidence is hidden until "+1 ví dụ khác" is clicked
    expect(
      screen.queryByText(/cập nhật trọng số từng lớp/)
    ).not.toBeInTheDocument();

    const expandBtn = screen.getByRole("button", { name: "+1 ví dụ khác" });
    await user.click(expandBtn);

    const secondEvidenceLines = screen.getAllByText(/cập nhật trọng số từng lớp/);
    expect(secondEvidenceLines).toHaveLength(2);
    expect(secondEvidenceLines[0]).toHaveTextContent(
      "Bước bắc pro cập nhật trọng số từng lớp."
    );
    expect(secondEvidenceLines[1]).toHaveTextContent(
      "Bước Backpropagation cập nhật trọng số từng lớp."
    );
    expect(screen.getByText("Khớp 2 đoạn")).toBeInTheDocument();
  });

  it("removes a variant chip, reveals 'Hoàn tác', restores it on undo, and toggles 'Giữ tiếng Anh'", async () => {
    const user = userEvent.setup();
    let latestState = makeInitialState();

    render(
      <StepCandidatesHarness
        onStateChange={(s) => {
          latestState = s;
        }}
      />
    );

    // Remove a variant from Transformer
    const removeVariantBtn = screen.getByRole("button", {
      name: "Gỡ biến thể chan phom mo",
    });
    await user.click(removeVariantBtn);

    expect(
      screen.queryByRole("button", { name: "Gỡ biến thể chan phom mo" })
    ).not.toBeInTheDocument();
    expect(latestState.candidates[0].variants).toEqual(["trans pho mo"]);

    // Undo button appears and restores the variant
    const undoBtn = screen.getByRole("button", { name: "Hoàn tác" });
    expect(undoBtn).toBeInTheDocument();
    await user.click(undoBtn);

    expect(
      screen.getByRole("button", { name: "Gỡ biến thể chan phom mo" })
    ).toBeInTheDocument();
    expect(latestState.candidates[0].variants).toContain("chan phom mo");

    // Toggle "Giữ tiếng Anh" on Transformer (initially true -> false)
    const transformerRow = screen
      .getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
      .closest("li");
    expect(transformerRow).not.toBeNull();
    const keepEnglishBtn = within(transformerRow as HTMLElement).getByRole(
      "button",
      { name: "Giữ tiếng Anh" }
    );
    expect(keepEnglishBtn).toHaveAttribute("aria-pressed", "true");

    await user.click(keepEnglishBtn);
    expect(keepEnglishBtn).toHaveAttribute("aria-pressed", "false");
    expect(latestState.candidates[0].keepEnglish).toBe(false);
  });

  it("filters candidates by search across term, variants, and vi_equivalent and supports clearing", async () => {
    const user = userEvent.setup();
    render(<StepCandidatesHarness />);

    const searchInput = screen.getByLabelText("Tìm thuật ngữ hoặc biến thể");

    // Search by vi_equivalent
    await user.type(searchInput, "hạ bậc");
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Gradient Descent" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).not.toBeInTheDocument();

    // Clear search
    await user.click(screen.getByRole("button", { name: "Xóa tìm kiếm" }));
    expect(searchInput).toHaveValue("");
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeInTheDocument();
  });

  it("handles 0-selected fallback notice on new_topic, save-glossary input validation, live counter, and submitError", async () => {
    const user = userEvent.setup();
    const onBack = vi.fn();
    const onStartConvert = vi.fn();
    const submitError = new ApiClientError(
      "Tên gói thuật ngữ không hợp lệ.",
      "Chỉ sử dụng chữ cái, chữ số, dấu gạch dưới hoặc gạch ngang.",
      400
    );

    render(
      <StepCandidatesHarness
        onBack={onBack}
        onStartConvert={onStartConvert}
        submitError={submitError}
      />
    );

    // ErrorAlert renders message_vi and hint_vi
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Tên gói thuật ngữ không hợp lệ.");
    expect(alert).toHaveTextContent(
      "Chỉ sử dụng chữ cái, chữ số, dấu gạch dưới hoặc gạch ngang."
    );

    // 0-selected notice for new_topic
    expect(
      screen.getByText(
        "Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không dùng gói thuật ngữ."
      )
    ).toBeInTheDocument();

    const fallbackCta = screen.getByRole("button", {
      name: "Tiếp tục chuyển đổi (không dùng gói)",
    });
    expect(fallbackCta).toBeEnabled();

    // Save glossary checkbox is disabled when 0 selected
    const saveGlossaryCb = screen.getByRole("checkbox", {
      name: "Lưu thành gói để dùng lại",
    });
    expect(saveGlossaryCb).toBeDisabled();

    // Select one candidate
    await user.click(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    );

    // Live status updates and notice disappears
    expect(screen.getByRole("status")).toHaveTextContent(
      "Đã chọn 1 trên 4 thuật ngữ"
    );
    expect(
      screen.queryByText(
        "Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không dùng gói thuật ngữ."
      )
    ).not.toBeInTheDocument();

    const primaryCta = screen.getByRole("button", {
      name: "Bắt đầu chuyển đổi",
    });
    expect(primaryCta).toBeEnabled();

    // Enable save glossary -> reveals glossary name input and disables primary CTA until non-empty
    expect(saveGlossaryCb).toBeEnabled();
    await user.click(saveGlossaryCb);

    const nameInput = screen.getByPlaceholderText("Tên gói (vd: kinh_te)");
    expect(nameInput).toBeInTheDocument();
    expect(nameInput).toHaveAttribute("id", "glossary-name-input");
    expect(primaryCta).toBeDisabled();

    await user.type(nameInput, "deep_learning");
    expect(primaryCta).toBeEnabled();

    await user.click(primaryCta);
    expect(onStartConvert).toHaveBeenCalledTimes(1);

    // Back button works
    await user.click(screen.getByRole("button", { name: "Quay lại Chủ đề" }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it("shows helpful empty states for empty candidate list and zero search matches, and preserves selections on submitError", async () => {
    const user = userEvent.setup();
    const { unmount } = render(
      <StepCandidatesHarness initialState={makeInitialState({ candidates: [] })} />
    );

    expect(
      screen.getByText("Không tìm thấy thuật ngữ ứng viên nào")
    ).toBeInTheDocument();
    unmount();

    // Non-empty list with no search match -> reset filters works
    const onStartConvert = vi.fn();
    const submitError = new ApiClientError(
      "Không thể lưu gói thuật ngữ.",
      "Vui lòng thử lại.",
      500
    );
    const preselected = toEditableCandidates(SAMPLE_CANDIDATES);
    preselected[0] = { ...preselected[0], selected: true };

    render(
      <StepCandidatesHarness
        initialState={makeInitialState({ candidates: preselected })}
        submitError={submitError}
        onStartConvert={onStartConvert}
      />
    );

    // Selection preserved alongside submitError
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(onStartConvert).toHaveBeenCalledTimes(1);

    // Search with no results -> clear filter button restores list
    const searchInput = screen.getByLabelText("Tìm thuật ngữ hoặc biến thể");
    await user.type(searchInput, "khong-ton-tai-xyz");
    expect(
      screen.getByText("Không có thuật ngữ khớp bộ lọc")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xóa bộ lọc" }));
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeChecked();
  });

  it("sets documentElement scrollPaddingBottom to 11rem while mounted, restores on unmount, and keeps scroll-mb-40 on focusable row controls", () => {
    document.documentElement.style.scrollPaddingBottom = "2rem";

    const { unmount } = render(<StepCandidatesHarness />);
    try {
      expect(document.documentElement.style.scrollPaddingBottom).toBe("11rem");

      const checkbox = screen.getByRole("checkbox", {
        name: "Chọn thuật ngữ Transformer",
      });
      expect(checkbox).toHaveClass("scroll-mb-40");

      const transformerRow = checkbox.closest("li") as HTMLElement;
      const keepEnglishBtn = within(transformerRow).getByRole("button", {
        name: "Giữ tiếng Anh",
      });
      expect(keepEnglishBtn).toHaveClass("scroll-mb-40");

      const removeVariantBtn = within(transformerRow).getByRole("button", {
        name: "Gỡ biến thể chan phom mo",
      });
      expect(removeVariantBtn).toHaveClass("scroll-mb-40");
    } finally {
      unmount();
    }

    expect(document.documentElement.style.scrollPaddingBottom).toBe("2rem");
    document.documentElement.style.scrollPaddingBottom = "";
  });

  it("renders disabled save-glossary checkbox as visually unchecked when selectedCount drops to 0", () => {
    render(
      <StepCandidatesHarness
        initialState={makeInitialState({ saveGlossaryEnabled: true })}
      />
    );

    const saveGlossaryCb = screen.getByRole("checkbox", {
      name: "Lưu thành gói để dùng lại",
    });
    expect(saveGlossaryCb).toBeDisabled();
    expect(saveGlossaryCb).not.toBeChecked();
  });
});
