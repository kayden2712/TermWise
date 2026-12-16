import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { CandidateDTO, ErrorResponse, VariantEvidenceDTO } from "../api/types";
import {
  buildApprovedTerms,
  buildPreparePayload,
  buildRunPayload,
  canProceedFromTopic,
  computeNeedsPrepare,
  formatDuration,
  initialWizardState,
  wizardReducer,
} from "../hooks/useWizardState";
import { Stepper } from "../components/Stepper";
import { PrivacyBanner } from "../components/PrivacyBanner";
import { ErrorAlert } from "../components/ErrorAlert";
import { StageTimeline } from "../components/StageTimeline";
import { EvidenceDiff } from "../components/EvidenceDiff";

function makeCandidate(
  term: string,
  source: CandidateDTO["term"]["source"],
  variants: string[] = [],
  keepEnglish = true
): CandidateDTO {
  return {
    term: {
      term,
      variants,
      keep_english: keepEnglish,
      vi_equivalent: null,
      source,
      source_title: source === "wiki" ? `${term} (Wikipedia)` : null,
      source_page: null,
      retrieved_at: null,
      score: 0.9,
    },
    evidence: [],
    status: source === "asr_raw" ? "unverified" : "verified",
    flags: [],
  };
}

describe("useWizardState reducer & selectors", () => {
  it("auto-enables useTranscript and useWiki for new_topic and disables them for existing/skip", () => {
    const newTopicState = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    expect(newTopicState.topicMode).toBe("new_topic");
    expect(newTopicState.useTranscript).toBe(true);
    expect(newTopicState.useWiki).toBe(true);

    const existingState = wizardReducer(newTopicState, {
      type: "SET_TOPIC_MODE",
      mode: "existing",
    });
    expect(existingState.topicMode).toBe("existing");
    expect(existingState.useTranscript).toBe(false);
    expect(existingState.useWiki).toBe(false);

    const existingWithDomain = wizardReducer(
      wizardReducer(initialWizardState, {
        type: "SET_TOPIC_MODE",
        mode: "existing",
      }),
      { type: "SET_SELECTED_DOMAIN", domain: "cntt" }
    );
    expect(existingWithDomain.selectedDomain).toBe("cntt");

    const switchedToNewTopic = wizardReducer(existingWithDomain, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    expect(switchedToNewTopic.topicMode).toBe("new_topic");
    expect(switchedToNewTopic.selectedDomain).toBeNull();
    expect(switchedToNewTopic.useTranscript).toBe(true);
    expect(switchedToNewTopic.useWiki).toBe(true);

    const switchedToSkip = wizardReducer(existingWithDomain, {
      type: "SET_TOPIC_MODE",
      mode: "skip",
    });
    expect(switchedToSkip.topicMode).toBe("skip");
    expect(switchedToSkip.selectedDomain).toBeNull();
    expect(switchedToSkip.useTranscript).toBe(false);
    expect(switchedToSkip.useWiki).toBe(false);
  });

  it("resets downstream steps 3-5 when uploading a new file", () => {
    let state = wizardReducer(initialWizardState, {
      type: "SET_CANDIDATES",
      candidates: [makeCandidate("Backpropagation", "wiki", ["bách pro"])],
      warnings: ["Cảnh báo thử"],
    });
    state = wizardReducer(state, { type: "SET_USED_PREPARE", value: true });
    state = wizardReducer(state, {
      type: "SET_LAST_RUN_REQUEST",
      request: {
        domain: null,
        skip: true,
        keep_original: true,
        approved_terms: [],
        read_mode: "smooth",
      },
    });

    const updated = wizardReducer(state, {
      type: "SET_UPLOADED_FILE",
      file: { filename: "lecture.mp3", duration: 330, sizeBytes: 1024 },
    });
    expect(updated.uploadedFile).toEqual({
      filename: "lecture.mp3",
      duration: 330,
      sizeBytes: 1024,
    });
    expect(updated.usedPrepare).toBe(false);
    expect(updated.candidates).toEqual([]);
    expect(updated.candidateWarnings).toEqual([]);
    expect(updated.lastRunRequest).toBeNull();
    expect(updated.result).toBeNull();
  });

  it("keeps ALL candidates (asr_raw, wiki, doc) unchecked initially and prefills glossaryDomainName for new_topic", () => {
    let state = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    state = wizardReducer(state, {
      type: "SET_NEW_TOPIC",
      topic: "  Kinh tế vĩ mô  ",
    });

    const candidates = [
      makeCandidate("GDP", "wiki", ["gi đi pi"]),
      makeCandidate("Lạm phát cầu kéo", "asr_raw", ["lạm phát cầu keo"]),
      makeCandidate("CPI", "doc", ["xi pi ai"]),
    ];

    state = wizardReducer(state, {
      type: "SET_CANDIDATES",
      candidates,
      warnings: ["Wiki chậm"],
    });

    expect(state.candidates).toHaveLength(3);
    expect(state.candidates.every((c) => c.selected === false)).toBe(true);
    expect(state.candidates.map((c) => c.id)).toEqual([
      "cand-0-GDP",
      "cand-1-Lạm phát cầu kéo",
      "cand-2-CPI",
    ]);
    expect(state.candidateWarnings).toEqual(["Wiki chậm"]);
    expect(state.glossaryDomainName).toBe("Kinh tế vĩ mô");

    // Going back to Step 2, changing newTopic, and re-preparing updates glossaryDomainName
    state = wizardReducer(state, {
      type: "SET_NEW_TOPIC",
      topic: "  Tài chính công  ",
    });
    state = wizardReducer(state, {
      type: "SET_CANDIDATES",
      candidates,
      warnings: [],
    });
    expect(state.glossaryDomainName).toBe("Tài chính công");
  });

  it("SELECT_BY_SOURCE for wiki ONLY selects wiki candidates and NEVER selects asr_raw or doc", () => {
    const candidates = [
      makeCandidate("Neural Network", "wiki", ["nơ rờ net"]),
      makeCandidate("Gradient Descent", "wiki", ["gra đi en"]),
      makeCandidate("Overfitting", "asr_raw", ["ô vơ phít"]),
      makeCandidate("Tensor", "doc", ["ten sơ"]),
    ];

    let state = wizardReducer(initialWizardState, {
      type: "SET_CANDIDATES",
      candidates,
      warnings: [],
    });

    state = wizardReducer(state, {
      type: "SELECT_BY_SOURCE",
      source: "wiki",
    });

    const byTerm = Object.fromEntries(
      state.candidates.map((c) => [c.candidate.term.term, c.selected])
    );
    expect(byTerm["Neural Network"]).toBe(true);
    expect(byTerm["Gradient Descent"]).toBe(true);
    expect(byTerm["Overfitting"]).toBe(false);
    expect(byTerm["Tensor"]).toBe(false);

    // Selecting with matchingIds restricts selection further
    state = wizardReducer(state, { type: "DESELECT_BY_SOURCE", source: "all" });
    expect(state.candidates.every((c) => !c.selected)).toBe(true);

    state = wizardReducer(state, {
      type: "SELECT_BY_SOURCE",
      source: "wiki",
      matchingIds: ["cand-0-Neural Network", "cand-2-Overfitting"],
    });
    expect(state.candidates[0].selected).toBe(true);
    expect(state.candidates[1].selected).toBe(false);
    expect(state.candidates[2].selected).toBe(false);
  });

  it("reflects REMOVE_VARIANT, UNDO_REMOVE_VARIANT, and TOGGLE_CANDIDATE_KEEP_ENGLISH in buildApprovedTerms", () => {
    const candidates = [
      makeCandidate("Transformer", "wiki", ["tran pho mơ", "chan fo mơ"], true),
      makeCandidate("Attention", "asr_raw", ["ơ ten sần"], true),
    ];

    let state = wizardReducer(initialWizardState, {
      type: "SET_CANDIDATES",
      candidates,
      warnings: [],
    });

    const id0 = state.candidates[0].id;
    state = wizardReducer(state, { type: "TOGGLE_CANDIDATE", id: id0 });
    state = wizardReducer(state, {
      type: "REMOVE_VARIANT",
      id: id0,
      variant: "chan fo mơ",
    });
    state = wizardReducer(state, {
      type: "TOGGLE_CANDIDATE_KEEP_ENGLISH",
      id: id0,
    });

    let approved = buildApprovedTerms(state.candidates);
    expect(approved).toHaveLength(1);
    expect(approved[0].term).toBe("Transformer");
    expect(approved[0].variants).toEqual(["tran pho mơ"]);
    expect(approved[0].keep_english).toBe(false);

    // Undo restores the removed variant
    state = wizardReducer(state, { type: "UNDO_REMOVE_VARIANT", id: id0 });
    approved = buildApprovedTerms(state.candidates);
    expect(approved[0].variants).toEqual(["tran pho mơ", "chan fo mơ"]);
  });

  it("buildRunPayload sends skip: true when new_topic has 0 approved terms, preserves domain for existing, and skip: true for skip", () => {
    // 1. new_topic with 0 selected -> skip: true
    let state = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    state = wizardReducer(state, {
      type: "SET_CANDIDATES",
      candidates: [makeCandidate("Softmax", "asr_raw", ["sốp mác"])],
      warnings: [],
    });
    expect(buildRunPayload(state)).toEqual({
      domain: null,
      skip: true,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });

    // 2. new_topic with 1 selected -> skip: false
    state = wizardReducer(state, {
      type: "TOGGLE_CANDIDATE",
      id: state.candidates[0].id,
    });
    const runNewSelected = buildRunPayload(state);
    expect(runNewSelected.domain).toBeNull();
    expect(runNewSelected.skip).toBe(false);
    expect(runNewSelected.approved_terms).toHaveLength(1);

    // 3. existing keeps domain (NFC normalized) + approved_terms
    let existing = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "existing",
    });
    existing = wizardReducer(existing, {
      type: "SET_SELECTED_DOMAIN",
      domain: "  cntt  ",
    });
    existing = wizardReducer(existing, {
      type: "SET_CANDIDATES",
      candidates: [makeCandidate("Docker", "asr_raw", ["đóc cơ"])],
      warnings: [],
    });
    existing = wizardReducer(existing, {
      type: "TOGGLE_CANDIDATE",
      id: existing.candidates[0].id,
    });
    existing = wizardReducer(existing, { type: "SET_READ_MODE", mode: "verbatim" });
    existing = wizardReducer(existing, { type: "SET_KEEP_ORIGINAL", value: false });

    const runExisting = buildRunPayload(existing);
    expect(runExisting.domain).toBe("cntt");
    expect(runExisting.skip).toBe(false);
    expect(runExisting.keep_original).toBe(false);
    expect(runExisting.read_mode).toBe("verbatim");
    expect(runExisting.approved_terms).toHaveLength(1);

    // 4. skip mode always sends skip: true and empty approved_terms
    const skipped = wizardReducer(existing, { type: "SET_TOPIC_MODE", mode: "skip" });
    expect(buildRunPayload(skipped)).toEqual({
      domain: null,
      skip: true,
      keep_original: false,
      approved_terms: [],
      read_mode: "verbatim",
    });
  });

  it("handles computeNeedsPrepare, canProceedFromTopic, buildPreparePayload, formatDuration, and RESET_SESSION", () => {
    // computeNeedsPrepare
    expect(
      computeNeedsPrepare({
        topicMode: null,
        newTopic: "",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      computeNeedsPrepare({
        topicMode: "skip",
        newTopic: "AI",
        useWiki: true,
        useTranscript: true,
      })
    ).toBe(false);
    expect(
      computeNeedsPrepare({
        topicMode: "existing",
        newTopic: "",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      computeNeedsPrepare({
        topicMode: "existing",
        newTopic: "",
        useWiki: false,
        useTranscript: true,
      })
    ).toBe(true);
    expect(
      computeNeedsPrepare({
        topicMode: "new_topic",
        newTopic: "   ",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      computeNeedsPrepare({
        topicMode: "new_topic",
        newTopic: "Y học",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(true);
    expect(
      computeNeedsPrepare({
        topicMode: "new_topic",
        newTopic: "",
        useWiki: false,
        useTranscript: true,
      })
    ).toBe(true);

    // canProceedFromTopic
    expect(
      canProceedFromTopic({
        topicMode: null,
        selectedDomain: null,
        newTopic: "",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      canProceedFromTopic({
        topicMode: "existing",
        selectedDomain: "   ",
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      canProceedFromTopic({
        topicMode: "existing",
        selectedDomain: "cntt",
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(true);
    expect(
      canProceedFromTopic({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: "  ",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      canProceedFromTopic({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: "  ",
        useWiki: false,
        useTranscript: true,
      })
    ).toBe(true);
    expect(
      canProceedFromTopic({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: "Kinh tế vĩ mô",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      canProceedFromTopic({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: "Kinh tế vĩ mô",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(true);
    expect(
      canProceedFromTopic({
        topicMode: "skip",
        selectedDomain: null,
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(true);

    // buildPreparePayload NFC normalization
    const decomposed = "Kinh te\u0302\u0301"; // NFD
    expect(
      buildPreparePayload({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: `  ${decomposed}  `,
        useWiki: true,
        useTranscript: false,
      })
    ).toEqual({
      topic: decomposed.normalize("NFC"),
      use_wiki: true,
      use_transcript: false,
    });
    expect(
      buildPreparePayload({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: "   ",
        useWiki: true,
        useTranscript: true,
      })
    ).toEqual({
      topic: null,
      use_wiki: false,
      use_transcript: true,
    });
    expect(
      buildPreparePayload({
        topicMode: "existing",
        selectedDomain: " cntt ",
        newTopic: "",
        useWiki: true,
        useTranscript: true,
      })
    ).toEqual({
      topic: "cntt",
      use_wiki: false,
      use_transcript: true,
    });

    // formatDuration
    expect(formatDuration(-5)).toBe("00:00");
    expect(formatDuration(Number.NaN)).toBe("00:00");
    expect(formatDuration(0)).toBe("00:00");
    expect(formatDuration(330)).toBe("05:30");
    expect(formatDuration(3725)).toBe("01:02:05");

    // RESET_SESSION
    const dirty = wizardReducer(initialWizardState, {
      type: "SET_SESSION",
      sessionId: "sess-1",
    });
    expect(wizardReducer(dirty, { type: "RESET_SESSION" })).toEqual(initialWizardState);
  });
});

describe("EvidenceDiff", () => {
  const sampleEvidence: VariantEvidenceDTO[] = [
    {
      variant: "bách pro",
      segment_id: 1,
      sentence: "Thuật toán Bách Pro giúp cập nhật trọng số.",
      replaced: "Thuật toán Backpropagation giúp cập nhật trọng số.",
      match_count: 4,
    },
    {
      variant: "bách pro",
      segment_id: 2,
      sentence: "Ở bước sau ta tính bách pro qua từng lớp.",
      replaced: "Ở bước sau ta tính Backpropagation qua từng lớp.",
      match_count: 2,
    },
  ];

  it("returns null when evidence is empty", () => {
    const { container } = render(
      <EvidenceDiff evidence={[]} canonicalTerm="Backpropagation" />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders Trước/Sau with highlighted variant and canonical term, match count, and expands extra examples", async () => {
    const user = userEvent.setup();
    render(
      <EvidenceDiff evidence={sampleEvidence} canonicalTerm="Backpropagation" />
    );

    expect(screen.getByText("Trước")).toBeInTheDocument();
    expect(screen.getByText("Sau")).toBeInTheDocument();
    expect(screen.getByText("Khớp 4 đoạn")).toBeInTheDocument();

    // Variant highlighted (case-insensitive match "Bách Pro") with line-through
    const beforeHighlight = screen.getByText("Bách Pro");
    expect(beforeHighlight.className).toContain("line-through");

    // Canonical term highlighted in replaced text
    const afterHighlight = screen.getByText("Backpropagation");
    expect(afterHighlight.className).toContain("bg-teal-100");

    // Second example initially collapsed
    expect(screen.queryByText("Khớp 2 đoạn")).not.toBeInTheDocument();

    const toggleBtn = screen.getByRole("button", { name: /\+1 ví dụ khác/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");

    await user.click(toggleBtn);
    expect(screen.getByText("Khớp 2 đoạn")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Thu gọn ví dụ/i })
    ).toHaveAttribute("aria-expanded", "true");

    await user.click(screen.getByRole("button", { name: /Thu gọn ví dụ/i }));
    expect(screen.queryByText("Khớp 2 đoạn")).not.toBeInTheDocument();
  });
});

describe("ErrorAlert", () => {
  it("renders message_vi and hint_vi, auto-focuses alert container, and calls onRetry", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    const error: ErrorResponse = {
      message_vi: "Không thể tải tệp âm thanh lên máy chủ.",
      hint_vi: "Vui lòng kiểm tra dung lượng dưới 500 MB và thử lại.",
    };

    render(
      <ErrorAlert
        error={error}
        onRetry={onRetry}
        retryLabel="Thử tải lại"
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveFocus();
    expect(alert).toHaveTextContent(error.message_vi);
    expect(alert).toHaveTextContent(error.hint_vi);

    const retryBtn = screen.getByRole("button", { name: "Thử tải lại" });
    await user.click(retryBtn);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("Stepper", () => {
  it("marks active step with aria-current and marks steps 3 & 4 as skipped when skipPrepareSteps=true", () => {
    render(<Stepper currentStep={2} skipPrepareSteps={true} />);

    const activeStep = screen.getByText("Chủ đề").closest("[aria-current='step']");
    expect(activeStep).not.toBeNull();

    // Steps 3 and 4 show skipped text "Bỏ qua"
    const skippedBadges = screen.getAllByText("Bỏ qua");
    expect(skippedBadges).toHaveLength(2);
    expect(screen.getByText("Chuẩn bị")).toBeInTheDocument();
    expect(screen.getByText("Duyệt thuật ngữ")).toBeInTheDocument();
  });
});

describe("PrivacyBanner & StageTimeline", () => {
  it("renders privacy callout and expandable details", () => {
    render(<PrivacyBanner />);
    expect(screen.getByText(/Âm thanh được xử lý cục bộ/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Nội dung bản ghi và tài liệu tham khảo/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Xem chi tiết cách xử lý dữ liệu/i)
    ).toBeInTheDocument();
  });

  it("renders StageTimeline with progressbar, live status, and clamped percentage", () => {
    const { rerender } = render(
      <StageTimeline
        title="Đang chuẩn bị thuật ngữ"
        subtitle="Hệ thống đang phân tích bản ghi."
        stages={["đang chờ", "tra cứu Wikipedia", "ASR thô", "hoàn tất"]}
        currentStage="ASR thô"
        progress={0.62}
      />
    );

    const progressbar = screen.getByRole("progressbar");
    expect(progressbar).toHaveAttribute("aria-valuenow", "62");
    expect(screen.getByRole("status")).toHaveTextContent("ASR thô");

    rerender(
      <StageTimeline
        title="Đang chuẩn bị thuật ngữ"
        stages={["đang chờ", "hoàn tất"]}
        currentStage="hoàn tất"
        progress={1.5}
      />
    );
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "100"
    );

    rerender(
      <StageTimeline
        title="Đang chuẩn bị thuật ngữ"
        stages={["đang chờ", "hoàn tất"]}
        currentStage="đang chờ"
        progress={-0.3}
      />
    );
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "0"
    );
  });
});
