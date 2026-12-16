// @vitest-environment jsdom
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  StepCandidates,
  type StepCandidatesProps,
} from "../components/StepCandidates";
import type {
  EditableCandidate,
  ErrorResponse,
  WizardState,
} from "../api/types";
import { wizardReducer, initialWizardState } from "../hooks/useWizardState";

function makeCandidates(): EditableCandidate[] {
  return [
    {
      id: "cand-0-Transformer",
      selected: false,
      variants: ["tran pho mơ", "chan pho mo"],
      removedVariants: [],
      keepEnglish: true,
      candidate: {
        term: {
          term: "Transformer",
          variants: ["tran pho mơ", "chan pho mo"],
          keep_english: true,
          vi_equivalent: "mô hình biến áp",
          source: "wiki",
          source_title: "Transformer (deep learning)",
          source_page: "https://en.wikipedia.org/wiki/Transformer",
          retrieved_at: "2026-12-12T00:00:00Z",
          score: 0.95,
        },
        evidence: [],
        status: "verified",
        flags: [],
      },
    },
    {
      id: "cand-1-Backpropagation",
      selected: false,
      variants: ["bách pro pa gây sần"],
      removedVariants: [],
      keepEnglish: true,
      candidate: {
        term: {
          term: "Backpropagation",
          variants: ["bách pro pa gây sần"],
          keep_english: true,
          vi_equivalent: "lan truyền ngược",
          source: "wiki",
          source_title: "Backpropagation",
          source_page: null,
          retrieved_at: null,
          score: 0.91,
        },
        evidence: [],
        status: "verified",
        flags: [],
      },
    },
    {
      id: "cand-2-Gradient Descent",
      selected: false,
      variants: ["gra đi ần đi sen", "ra đi ần"],
      removedVariants: [],
      keepEnglish: false,
      candidate: {
        term: {
          term: "Gradient Descent",
          variants: ["gra đi ần đi sen", "ra đi ần"],
          keep_english: false,
          vi_equivalent: "hạ gradient",
          source: "asr_raw",
          source_title: null,
          source_page: null,
          retrieved_at: null,
          score: 0.78,
        },
        evidence: [
          {
            variant: "gra đi ần đi sen",
            segment_id: 4,
            sentence: "Hôm nay ta học thuật toán gra đi ần đi sen trong tối ưu hóa.",
            replaced: "Hôm nay ta học thuật toán Gradient Descent trong tối ưu hóa.",
            match_count: 5,
          },
          {
            variant: "ra đi ần",
            segment_id: 9,
            sentence: "Bước cập nhật trọng số của ra đi ần rất quan trọng.",
            replaced: "Bước cập nhật trọng số của Gradient Descent rất quan trọng.",
            match_count: 2,
          },
        ],
        status: "unverified",
        flags: ["khớp nhiều đoạn"],
      },
    },
    {
      id: "cand-3-Overfitting",
      selected: false,
      variants: ["ô vơ phít tinh"],
      removedVariants: [],
      keepEnglish: true,
      candidate: {
        term: {
          term: "Overfitting",
          variants: ["ô vơ phít tinh"],
          keep_english: true,
          vi_equivalent: "quá khớp",
          source: "doc",
          source_title: "slide-tuan-3.pdf",
          source_page: null,
          retrieved_at: null,
          score: 0.88,
        },
        evidence: [
          {
            variant: "ô vơ phít tinh",
            segment_id: 12,
            sentence: "Mô hình bị ô vơ phít tinh khi dữ liệu quá ít.",
            replaced: "Mô hình bị Overfitting khi dữ liệu quá ít.",
            match_count: 1,
          },
        ],
        status: "unverified",
        flags: [],
      },
    },
  ];
}

function buildProps(
  overrides: Partial<StepCandidatesProps> = {}
): StepCandidatesProps {
  return {
    candidates: makeCandidates(),
    warnings: [],
    topicMode: "new_topic",
    selectedDomain: null,
    saveGlossaryEnabled: false,
    glossaryDomainName: "",
    isSubmitting: false,
    submitError: null,
    onToggleCandidate: vi.fn(),
    onSelectBySource: vi.fn(),
    onDeselectBySource: vi.fn(),
    onRemoveVariant: vi.fn(),
    onUndoRemoveVariant: vi.fn(),
    onToggleKeepEnglish: vi.fn(),
    onSaveGlossaryEnabledChange: vi.fn(),
    onGlossaryDomainNameChange: vi.fn(),
    onBack: vi.fn(),
    onSubmit: vi.fn(),
    onRetry: vi.fn(),
    ...overrides,
  };
}

describe("StepCandidates", () => {
  it("renders all candidates unchecked initially, including asr_raw", () => {
    render(<StepCandidates {...buildProps()} />);

    const asrCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Gradient Descent",
    });
    const wikiCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Transformer",
    });
    const docCheckbox = screen.getByRole("checkbox", {
      name: "Chọn thuật ngữ Overfitting",
    });

    expect(asrCheckbox).not.toBeChecked();
    expect(wikiCheckbox).not.toBeChecked();
    expect(docCheckbox).not.toBeChecked();
  });

  it("renders preparation warnings banner when warnings are present", () => {
    render(
      <StepCandidates
        {...buildProps({
          warnings: [
            "Tra cứu Wikipedia bị quá thời gian, chỉ giữ lại thuật ngữ từ bản ghi.",
          ],
        })}
      />
    );

    expect(
      screen.getByText(
        "Tra cứu Wikipedia bị quá thời gian, chỉ giữ lại thuật ngữ từ bản ghi."
      )
    ).toBeInTheDocument();
  });

  it("isolates 'Chọn tất cả Wikipedia' so ONLY wiki candidates are selected and never asr_raw or doc", async () => {
    const user = userEvent.setup();
    const onSelectBySource = vi.fn();
    const onDeselectBySource = vi.fn();

    render(
      <StepCandidates
        {...buildProps({
          onSelectBySource,
          onDeselectBySource,
        })}
      />
    );

    // Filter to Wikipedia tab
    const wikiFilterBtn = screen.getByRole("button", { name: /^Wikipedia\b/i });
    await user.click(wikiFilterBtn);

    // Only wiki candidates are visible
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", {
        name: "Chọn thuật ngữ Gradient Descent",
      })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", { name: "Chọn thuật ngữ Overfitting" })
    ).not.toBeInTheDocument();

    // Click bulk select for Wikipedia
    const selectAllWikiBtn = screen.getByRole("button", {
      name: /Chọn tất cả Wikipedia/i,
    });
    await user.click(selectAllWikiBtn);

    expect(onSelectBySource).toHaveBeenCalledTimes(1);
    expect(onSelectBySource).toHaveBeenCalledWith("wiki", [
      "cand-0-Transformer",
      "cand-1-Backpropagation",
    ]);
  });

  it("actually selects only wiki checkboxes and leaves asr_raw and doc unchecked when wired to wizardReducer", async () => {
    const user = userEvent.setup();

    function Harness() {
      const [state, setState] = useState<WizardState>(() => ({
        ...initialWizardState,
        topicMode: "new_topic",
        candidates: makeCandidates(),
      }));

      return (
        <StepCandidates
          candidates={state.candidates}
          warnings={[]}
          topicMode={state.topicMode}
          selectedDomain={null}
          saveGlossaryEnabled={state.saveGlossaryEnabled}
          glossaryDomainName={state.glossaryDomainName}
          onToggleCandidate={(id) =>
            setState((s) => wizardReducer(s, { type: "TOGGLE_CANDIDATE", id }))
          }
          onSelectBySource={(source, matchingIds) =>
            setState((s) =>
              wizardReducer(s, {
                type: "SELECT_BY_SOURCE",
                source,
                matchingIds,
              })
            )
          }
          onDeselectBySource={(source, matchingIds) =>
            setState((s) =>
              wizardReducer(s, {
                type: "DESELECT_BY_SOURCE",
                source,
                matchingIds,
              })
            )
          }
          onRemoveVariant={(id, variant) =>
            setState((s) =>
              wizardReducer(s, { type: "REMOVE_VARIANT", id, variant })
            )
          }
          onUndoRemoveVariant={(id) =>
            setState((s) =>
              wizardReducer(s, { type: "UNDO_REMOVE_VARIANT", id })
            )
          }
          onToggleKeepEnglish={(id) =>
            setState((s) =>
              wizardReducer(s, { type: "TOGGLE_CANDIDATE_KEEP_ENGLISH", id })
            )
          }
          onSaveGlossaryEnabledChange={(value) =>
            setState((s) =>
              wizardReducer(s, { type: "SET_SAVE_GLOSSARY_ENABLED", value })
            )
          }
          onGlossaryDomainNameChange={(name) =>
            setState((s) =>
              wizardReducer(s, { type: "SET_GLOSSARY_DOMAIN_NAME", name })
            )
          }
          onBack={vi.fn()}
          onSubmit={vi.fn()}
        />
      );
    }

    render(<Harness />);

    // Even on "Tất cả" tab, quick select only selects Wikipedia
    await user.click(
      screen.getByRole("button", { name: /Chọn tất cả Wikipedia \(2\)/i })
    );

    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Gradient Descent" })
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Overfitting" })
    ).not.toBeChecked();

    expect(screen.getByRole("status")).toHaveTextContent(
      "Đã chọn 2 trên 4 thuật ngữ"
    );
  });

  it("renders evidence Inline Diff (sentence, replaced, match_count), flags ('khớp nhiều đoạn'), and '+N ví dụ khác' toggle", async () => {
    const user = userEvent.setup();
    render(<StepCandidates {...buildProps()} />);

    // Flag badge
    expect(screen.getByText("khớp nhiều đoạn")).toBeInTheDocument();

    // First evidence example open by default (both Before and After paragraphs)
    expect(screen.getByText("Khớp 5 đoạn")).toBeInTheDocument();
    const diffParagraphs = screen.getAllByText(/Hôm nay ta học thuật toán/i, {
      selector: "p",
    });
    expect(diffParagraphs).toHaveLength(2);
    expect(diffParagraphs[0]).toHaveTextContent(
      "Hôm nay ta học thuật toán gra đi ần đi sen trong tối ưu hóa."
    );
    expect(diffParagraphs[1]).toHaveTextContent(
      "Hôm nay ta học thuật toán Gradient Descent trong tối ưu hóa."
    );

    // Inline diff highlights variant in Before and canonical term in After
    const beforeHighlight = within(diffParagraphs[0]).getByText(
      "gra đi ần đi sen"
    );
    expect(beforeHighlight.className).toContain("line-through");
    const afterHighlight = within(diffParagraphs[1]).getByText(
      "Gradient Descent"
    );
    expect(afterHighlight.className).toContain("bg-teal-100");

    // Second evidence hidden until toggle clicked
    expect(screen.queryByText("Khớp 2 đoạn")).not.toBeInTheDocument();

    const expandBtn = screen.getByRole("button", { name: /\+1 ví dụ khác/i });
    await user.click(expandBtn);

    expect(screen.getByText("Khớp 2 đoạn")).toBeInTheDocument();
    const secondDiffParagraphs = screen.getAllByText(
      /Bước cập nhật trọng số của/i,
      { selector: "p" }
    );
    expect(secondDiffParagraphs).toHaveLength(2);
    expect(secondDiffParagraphs[0]).toHaveTextContent(
      "Bước cập nhật trọng số của ra đi ần rất quan trọng."
    );
    expect(secondDiffParagraphs[1]).toHaveTextContent(
      "Bước cập nhật trọng số của Gradient Descent rất quan trọng."
    );
  });

  it("calls onRemoveVariant when dismissing a variant chip and onUndoRemoveVariant when clicking 'Hoàn tác'", async () => {
    const user = userEvent.setup();
    const onRemoveVariant = vi.fn();
    const onUndoRemoveVariant = vi.fn();

    const candidates = makeCandidates();
    candidates[0] = {
      ...candidates[0],
      variants: ["tran pho mơ"],
      removedVariants: ["chan pho mo"],
    };

    render(
      <StepCandidates
        {...buildProps({
          candidates,
          onRemoveVariant,
          onUndoRemoveVariant,
        })}
      />
    );

    const removeBtn = screen.getByRole("button", {
      name: "Gỡ biến thể tran pho mơ",
    });
    await user.click(removeBtn);
    expect(onRemoveVariant).toHaveBeenCalledWith(
      "cand-0-Transformer",
      "tran pho mơ"
    );

    const undoBtn = screen.getByRole("button", { name: /Hoàn tác/i });
    await user.click(undoBtn);
    expect(onUndoRemoveVariant).toHaveBeenCalledWith("cand-0-Transformer");
  });

  it("shows 'Không có biến thể' when a candidate has zero variants", () => {
    const candidates = makeCandidates();
    candidates[0] = {
      ...candidates[0],
      variants: [],
      removedVariants: ["tran pho mơ"],
    };

    render(<StepCandidates {...buildProps({ candidates })} />);
    expect(screen.getByText("Không có biến thể")).toBeInTheDocument();
  });

  it("toggles 'Giữ tiếng Anh' via onToggleKeepEnglish", async () => {
    const user = userEvent.setup();
    const onToggleKeepEnglish = vi.fn();

    render(<StepCandidates {...buildProps({ onToggleKeepEnglish })} />);

    const keepEnglishButtons = screen.getAllByRole("button", {
      name: /Giữ tiếng Anh/i,
    });
    expect(keepEnglishButtons[0]).toHaveAttribute("aria-pressed", "true");
    expect(keepEnglishButtons[2]).toHaveAttribute("aria-pressed", "false");

    await user.click(keepEnglishButtons[2]);
    expect(onToggleKeepEnglish).toHaveBeenCalledWith("cand-2-Gradient Descent");
  });

  it("announces live selection count in sticky footer status region", () => {
    const candidates = makeCandidates();
    candidates[0].selected = true;
    candidates[3].selected = true;

    render(<StepCandidates {...buildProps({ candidates })} />);

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-atomic", "true");
    expect(status).toHaveTextContent("Đã chọn 2 trên 4 thuật ngữ");
  });

  it("reveals domain name input when 'Lưu thành gói để dùng lại' is checked and disables submit when empty", async () => {
    const user = userEvent.setup();
    const onSaveGlossaryEnabledChange = vi.fn();
    const onGlossaryDomainNameChange = vi.fn();

    const candidates = makeCandidates();
    candidates[0].selected = true;

    const { rerender } = render(
      <StepCandidates
        {...buildProps({
          candidates,
          saveGlossaryEnabled: false,
          glossaryDomainName: "",
          onSaveGlossaryEnabledChange,
          onGlossaryDomainNameChange,
        })}
      />
    );

    const saveCheckbox = screen.getByRole("checkbox", {
      name: /Lưu thành gói để dùng lại/i,
    });
    expect(saveCheckbox).not.toBeDisabled();
    expect(
      screen.queryByLabelText(/Tên gói lĩnh vực/i)
    ).not.toBeInTheDocument();

    await user.click(saveCheckbox);
    expect(onSaveGlossaryEnabledChange).toHaveBeenCalledWith(true);

    // Rerender with saveGlossaryEnabled = true and empty domain name
    rerender(
      <StepCandidates
        {...buildProps({
          candidates,
          saveGlossaryEnabled: true,
          glossaryDomainName: "   ",
          onSaveGlossaryEnabledChange,
          onGlossaryDomainNameChange,
        })}
      />
    );

    const domainInput = screen.getByLabelText(/Tên gói lĩnh vực/i);
    expect(domainInput).toBeInTheDocument();

    const submitBtn = screen.getByRole("button", {
      name: "Bắt đầu chuyển đổi",
    });
    expect(submitBtn).toBeDisabled();

    await user.type(domainInput, "AI");
    expect(onGlossaryDomainNameChange).toHaveBeenCalled();

    // Rerender with valid domain name
    rerender(
      <StepCandidates
        {...buildProps({
          candidates,
          saveGlossaryEnabled: true,
          glossaryDomainName: "Trí tuệ nhân tạo",
          onSaveGlossaryEnabledChange,
          onGlossaryDomainNameChange,
        })}
      />
    );
    expect(
      screen.getByRole("button", { name: "Bắt đầu chuyển đổi" })
    ).not.toBeDisabled();
  });

  it("shows fallback notice and 'Tiếp tục chuyển đổi (không dùng gói)' CTA when 0 candidates selected on new_topic", () => {
    render(
      <StepCandidates
        {...buildProps({
          topicMode: "new_topic",
          selectedDomain: null,
        })}
      />
    );

    expect(
      screen.getByText(
        /Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không dùng gói thuật ngữ/i
      )
    ).toBeInTheDocument();

    const primaryBtn = screen.getByRole("button", {
      name: "Tiếp tục chuyển đổi (không dùng gói)",
    });
    expect(primaryBtn).not.toBeDisabled();

    // Save glossary checkbox should be disabled when 0 selected
    expect(
      screen.getByRole("checkbox", { name: /Lưu thành gói để dùng lại/i })
    ).toBeDisabled();
  });

  it("still shows 0-selected fallback notice and CTA on new_topic even if a stale selectedDomain prop is passed", () => {
    render(
      <StepCandidates
        {...buildProps({
          topicMode: "new_topic",
          selectedDomain: "cntt",
        })}
      />
    );

    expect(
      screen.getByText(
        /Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không dùng gói thuật ngữ/i
      )
    ).toBeInTheDocument();

    expect(
      screen.getByRole("button", {
        name: "Tiếp tục chuyển đổi (không dùng gói)",
      })
    ).toBeEnabled();

    // Candidate list container keeps focus clear of sticky footer
    const list = screen.getByRole("list");
    expect(list.className).toContain("[&_input]:scroll-mb-32");
    expect(list.className).toContain("[&_button]:scroll-mb-32");
  });

  it("displays submitError with message_vi and hint_vi and invokes onRetry", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    const error: ErrorResponse = {
      message_vi: "Tên gói lĩnh vực không hợp lệ.",
      hint_vi: "Không dùng ký tự '/' hoặc '..' trong tên gói.",
    };

    const candidates = makeCandidates();
    candidates[0].selected = true;

    render(
      <StepCandidates
        {...buildProps({
          candidates,
          submitError: error,
          onRetry,
        })}
      />
    );

    const alert = screen.getByRole("alert");
    expect(within(alert).getByText(error.message_vi)).toBeInTheDocument();
    expect(within(alert).getByText(error.hint_vi)).toBeInTheDocument();

    // Checked state preserved
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeChecked();

    await user.click(within(alert).getByRole("button", { name: "Thử lại" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("filters by search query across term, variants, and vi_equivalent and resets via 'Xóa bộ lọc'", async () => {
    const user = userEvent.setup();
    render(<StepCandidates {...buildProps()} />);

    const searchInput = screen.getByLabelText("Tìm thuật ngữ hoặc biến thể");
    await user.type(searchInput, "lan truyền ngược");

    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Backpropagation" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).not.toBeInTheDocument();

    // Search for non-existent term
    await user.clear(searchInput);
    await user.type(searchInput, "khong-ton-tai-xyz");

    expect(
      screen.getByText(/Không có thuật ngữ nào khớp với bộ lọc/i)
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Xóa bộ lọc/i }));
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Transformer" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Chọn thuật ngữ Gradient Descent" })
    ).toBeInTheDocument();
  });

  it("handles back, submit, deselect by source, and isSubmitting disabled state", async () => {
    const user = userEvent.setup();
    const onBack = vi.fn();
    const onSubmit = vi.fn();
    const onDeselectBySource = vi.fn();

    const candidates = makeCandidates();
    candidates[0].selected = true;

    const { rerender } = render(
      <StepCandidates
        {...buildProps({
          candidates,
          onBack,
          onSubmit,
          onDeselectBySource,
        })}
      />
    );

    await user.click(screen.getByRole("button", { name: /^Wikipedia\b/i }));
    await user.click(
      screen.getByRole("button", { name: "Bỏ chọn Wikipedia" })
    );
    expect(onDeselectBySource).toHaveBeenCalledWith("wiki", [
      "cand-0-Transformer",
      "cand-1-Backpropagation",
    ]);

    await user.click(screen.getByRole("button", { name: "Quay lại Chủ đề" }));
    expect(onBack).toHaveBeenCalledTimes(1);

    await user.click(
      screen.getByRole("button", { name: "Bắt đầu chuyển đổi" })
    );
    expect(onSubmit).toHaveBeenCalledTimes(1);

    rerender(
      <StepCandidates
        {...buildProps({
          candidates,
          isSubmitting: true,
          onBack,
          onSubmit,
        })}
      />
    );
    expect(
      screen.getByRole("button", { name: "Bắt đầu chuyển đổi" })
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Quay lại Chủ đề" })
    ).toBeDisabled();
  });

  it("shows empty state when candidates list is empty", () => {
    render(
      <StepCandidates
        {...buildProps({
          candidates: [],
          topicMode: "new_topic",
          selectedDomain: null,
        })}
      />
    );

    expect(
      screen.getByText(/Không tìm thấy thuật ngữ ứng viên nào/i)
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Tiếp tục chuyển đổi (không dùng gói)",
      })
    ).toBeInTheDocument();
  });
});
