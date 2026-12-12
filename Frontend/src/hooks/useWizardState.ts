import { useReducer } from "react";
import type {
  CandidateDTO,
  EditableCandidate,
  PrepareRequest,
  ReadMode,
  ResultResponse,
  RunRequest,
  TermDTO,
  TopicMode,
  WizardState,
  WizardStep,
} from "../api/types";

export const initialWizardState: WizardState = {
  step: 1,
  sessionId: null,
  uploadedFile: null,
  topicMode: null,
  selectedDomain: null,
  newTopic: "",
  useWiki: false,
  useTranscript: false,
  keepOriginal: true,
  readMode: "smooth",
  userTermsInfo: null,
  referenceDocInfo: null,
  usedPrepare: false,
  candidates: [],
  candidateWarnings: [],
  saveGlossaryEnabled: false,
  glossaryDomainName: "",
  lastRunRequest: null,
  result: null,
};

export function toEditableCandidates(
  candidates: CandidateDTO[]
): EditableCandidate[] {
  return candidates.map((candidate, idx) => ({
    id: `cand-${idx}`,
    candidate,
    selected: false,
    variants: [...candidate.term.variants],
    removedVariants: [],
    keepEnglish: Boolean(candidate.term.keep_english),
  }));
}

export function computeNeedsPrepare(
  state: Pick<WizardState, "topicMode" | "newTopic" | "useWiki" | "useTranscript">
): boolean {
  if (state.topicMode === "new_topic") {
    return (
      state.useTranscript || (state.useWiki && state.newTopic.trim().length > 0)
    );
  }
  if (state.topicMode === "existing") {
    return state.useTranscript;
  }
  return false;
}

export function canProceedFromTopic(
  state: Pick<
    WizardState,
    "topicMode" | "selectedDomain" | "newTopic" | "useWiki" | "useTranscript"
  >
): boolean {
  if (state.topicMode === "skip") {
    return true;
  }
  if (state.topicMode === "existing") {
    return Boolean(state.selectedDomain && state.selectedDomain.trim());
  }
  if (state.topicMode === "new_topic") {
    return (
      state.useTranscript || (state.useWiki && state.newTopic.trim().length > 0)
    );
  }
  return false;
}

export function buildPreparePayload(
  state: Pick<
    WizardState,
    "topicMode" | "selectedDomain" | "newTopic" | "useWiki" | "useTranscript"
  >
): PrepareRequest {
  if (state.topicMode === "existing") {
    return {
      topic: state.selectedDomain ? state.selectedDomain.normalize("NFC") : null,
      use_wiki: false,
      use_transcript: true,
    };
  }
  if (state.topicMode === "new_topic") {
    const trimmed = state.newTopic.normalize("NFC").trim();
    return {
      topic: trimmed || null,
      use_wiki: state.useWiki && trimmed.length > 0,
      use_transcript: state.useTranscript,
    };
  }
  return {
    topic: null,
    use_wiki: false,
    use_transcript: false,
  };
}

export function buildApprovedTerms(candidates: EditableCandidate[]): TermDTO[] {
  return candidates
    .filter((item) => item.selected)
    .map((item) => ({
      ...item.candidate.term,
      variants: [...item.variants],
      keep_english: item.keepEnglish,
    }));
}

export interface BuildRunPayloadOptions {
  includeCandidates?: boolean;
}

export function buildRunPayload(
  state: Pick<
    WizardState,
    "topicMode" | "selectedDomain" | "keepOriginal" | "readMode" | "candidates"
  > & { usedPrepare?: boolean },
  options?: BuildRunPayloadOptions
): RunRequest {
  const includeCandidates =
    options?.includeCandidates ??
    (state.usedPrepare !== undefined ? state.usedPrepare : true);
  const approvedTerms = includeCandidates
    ? buildApprovedTerms(state.candidates)
    : [];

  if (state.topicMode === "skip") {
    return {
      domain: null,
      skip: true,
      keep_original: state.keepOriginal,
      approved_terms: [],
      read_mode: state.readMode,
    };
  }
  if (state.topicMode === "existing") {
    return {
      domain: state.selectedDomain ? state.selectedDomain.normalize("NFC") : null,
      skip: false,
      keep_original: state.keepOriginal,
      approved_terms: approvedTerms,
      read_mode: state.readMode,
    };
  }
  if (state.topicMode === "new_topic") {
    return {
      domain: null,
      skip: approvedTerms.length === 0,
      keep_original: state.keepOriginal,
      approved_terms: approvedTerms,
      read_mode: state.readMode,
    };
  }
  return {
    domain: null,
    skip: true,
    keep_original: state.keepOriginal,
    approved_terms: [],
    read_mode: state.readMode,
  };
}

export type WizardAction =
  | { type: "SET_SESSION_ID"; sessionId: string | null }
  | {
      type: "UPLOAD_SUCCESS";
      filename: string;
      duration: number;
      sizeBytes: number;
      sessionId?: string;
    }
  | { type: "GO_TO_STEP"; step: WizardStep }
  | { type: "SET_TOPIC_MODE"; mode: TopicMode }
  | { type: "SET_SELECTED_DOMAIN"; domain: string | null }
  | { type: "SET_NEW_TOPIC"; value: string }
  | { type: "SET_USE_WIKI"; value: boolean }
  | { type: "SET_USE_TRANSCRIPT"; value: boolean }
  | { type: "SET_KEEP_ORIGINAL"; value: boolean }
  | { type: "SET_READ_MODE"; value: ReadMode }
  | {
      type: "SET_USER_TERMS_INFO";
      info: { filename: string; count: number } | null;
    }
  | {
      type: "SET_REFERENCE_DOC_INFO";
      info: { filename: string; chars: number } | null;
    }
  | { type: "START_PREPARE_FLOW" }
  | {
      type: "PREPARE_LOADED";
      candidates: CandidateDTO[];
      warnings: string[];
    }
  | { type: "TOGGLE_CANDIDATE"; id: string }
  | {
      type: "SELECT_BY_SOURCE";
      source: "wiki" | "asr_raw" | "doc";
      selected: boolean;
    }
  | { type: "REMOVE_VARIANT"; id: string; variant: string }
  | { type: "UNDO_REMOVED_VARIANTS"; id: string }
  | { type: "TOGGLE_CANDIDATE_KEEP_ENGLISH"; id: string }
  | { type: "SET_SAVE_GLOSSARY_ENABLED"; value: boolean }
  | { type: "SET_GLOSSARY_DOMAIN_NAME"; value: string }
  | { type: "START_RUN_FLOW"; runRequest: RunRequest; usedPrepare: boolean }
  | { type: "SET_RESULT"; result: ResultResponse }
  | { type: "RESET_SESSION" };

export function wizardReducer(
  state: WizardState,
  action: WizardAction
): WizardState {
  switch (action.type) {
    case "SET_SESSION_ID":
      return {
        ...state,
        sessionId: action.sessionId,
      };

    case "UPLOAD_SUCCESS":
      return {
        ...state,
        sessionId:
          action.sessionId !== undefined ? action.sessionId : state.sessionId,
        uploadedFile: {
          filename: action.filename,
          duration: action.duration,
          sizeBytes: action.sizeBytes,
        },
        usedPrepare: false,
        candidates: [],
        candidateWarnings: [],
        saveGlossaryEnabled: false,
        glossaryDomainName: "",
        lastRunRequest: null,
        result: null,
      };

    case "GO_TO_STEP":
      return {
        ...state,
        step: action.step,
      };

    case "SET_TOPIC_MODE": {
      if (action.mode === "new_topic") {
        const modeChanged = state.topicMode !== "new_topic";
        return {
          ...state,
          topicMode: "new_topic",
          useTranscript: true,
          useWiki: true,
          ...(modeChanged
            ? { usedPrepare: false, candidates: [], candidateWarnings: [] }
            : {}),
        };
      }
      if (action.mode === "existing") {
        return {
          ...state,
          topicMode: "existing",
          useTranscript: false,
          useWiki: false,
          usedPrepare: false,
          candidates: [],
          candidateWarnings: [],
        };
      }
      return {
        ...state,
        topicMode: action.mode,
        useTranscript: false,
        useWiki: false,
        usedPrepare: false,
        candidates: [],
        candidateWarnings: [],
      };
    }

    case "SET_SELECTED_DOMAIN":
      return {
        ...state,
        selectedDomain: action.domain,
      };

    case "SET_NEW_TOPIC":
      return {
        ...state,
        newTopic: action.value,
      };

    case "SET_USE_WIKI":
      return {
        ...state,
        useWiki: action.value,
      };

    case "SET_USE_TRANSCRIPT":
      if (!action.value && state.topicMode === "existing") {
        return {
          ...state,
          useTranscript: false,
          usedPrepare: false,
          candidates: [],
          candidateWarnings: [],
        };
      }
      return {
        ...state,
        useTranscript: action.value,
      };

    case "SET_KEEP_ORIGINAL":
      return {
        ...state,
        keepOriginal: action.value,
      };

    case "SET_READ_MODE":
      return {
        ...state,
        readMode: action.value,
      };

    case "SET_USER_TERMS_INFO":
      return {
        ...state,
        userTermsInfo: action.info,
      };

    case "SET_REFERENCE_DOC_INFO":
      return {
        ...state,
        referenceDocInfo: action.info,
      };

    case "START_PREPARE_FLOW":
      return {
        ...state,
        usedPrepare: true,
        step: 3,
        candidates: [],
        candidateWarnings: [],
        saveGlossaryEnabled: false,
        glossaryDomainName: "",
      };

    case "PREPARE_LOADED": {
      const existingName = state.glossaryDomainName.trim();
      const suggestedName =
        existingName ||
        (state.topicMode === "existing"
          ? state.selectedDomain?.trim() || ""
          : state.newTopic.trim() || state.selectedDomain?.trim() || "");

      return {
        ...state,
        candidates: toEditableCandidates(action.candidates),
        candidateWarnings: [...action.warnings],
        glossaryDomainName: suggestedName,
        step: 4,
      };
    }

    case "TOGGLE_CANDIDATE":
      return {
        ...state,
        candidates: state.candidates.map((item) =>
          item.id === action.id ? { ...item, selected: !item.selected } : item
        ),
      };

    case "SELECT_BY_SOURCE":
      return {
        ...state,
        candidates: state.candidates.map((item) =>
          item.candidate.term.source === action.source
            ? { ...item, selected: action.selected }
            : item
        ),
      };

    case "REMOVE_VARIANT":
      return {
        ...state,
        candidates: state.candidates.map((item) => {
          if (item.id !== action.id) {
            return item;
          }
          if (!item.variants.includes(action.variant)) {
            return item;
          }
          return {
            ...item,
            variants: item.variants.filter((v) => v !== action.variant),
            removedVariants: item.removedVariants.includes(action.variant)
              ? item.removedVariants
              : [...item.removedVariants, action.variant],
          };
        }),
      };

    case "UNDO_REMOVED_VARIANTS":
      return {
        ...state,
        candidates: state.candidates.map((item) => {
          if (item.id !== action.id || item.removedVariants.length === 0) {
            return item;
          }
          const restored = [...item.variants];
          for (const removed of item.removedVariants) {
            if (!restored.includes(removed)) {
              restored.push(removed);
            }
          }
          return {
            ...item,
            variants: restored,
            removedVariants: [],
          };
        }),
      };

    case "TOGGLE_CANDIDATE_KEEP_ENGLISH":
      return {
        ...state,
        candidates: state.candidates.map((item) =>
          item.id === action.id
            ? { ...item, keepEnglish: !item.keepEnglish }
            : item
        ),
      };

    case "SET_SAVE_GLOSSARY_ENABLED":
      return {
        ...state,
        saveGlossaryEnabled: action.value,
      };

    case "SET_GLOSSARY_DOMAIN_NAME":
      return {
        ...state,
        glossaryDomainName: action.value,
      };

    case "START_RUN_FLOW":
      return {
        ...state,
        lastRunRequest: action.runRequest,
        usedPrepare: action.usedPrepare,
        step: 5,
        result: null,
      };

    case "SET_RESULT":
      return {
        ...state,
        result: action.result,
      };

    case "RESET_SESSION":
      return { ...initialWizardState };

    default:
      return state;
  }
}

export function useWizardState() {
  const [state, dispatch] = useReducer(wizardReducer, initialWizardState);
  return { state, dispatch };
}
