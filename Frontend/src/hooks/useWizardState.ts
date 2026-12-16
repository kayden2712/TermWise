import { useReducer } from "react";
import type {
  CandidateDTO,
  EditableCandidate,
  PrepareRequest,
  ReadMode,
  ResultResponse,
  RunRequest,
  SourceFilter,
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
  useWiki: true,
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

export type WizardAction =
  | { type: "SET_SESSION"; sessionId: string }
  | {
      type: "SET_UPLOADED_FILE";
      file: { filename: string; duration: number; sizeBytes: number };
    }
  | { type: "SET_STEP"; step: WizardStep }
  | { type: "SET_TOPIC_MODE"; mode: TopicMode }
  | { type: "SET_SELECTED_DOMAIN"; domain: string | null }
  | { type: "SET_NEW_TOPIC"; topic: string }
  | { type: "SET_USE_WIKI"; value: boolean }
  | { type: "SET_USE_TRANSCRIPT"; value: boolean }
  | { type: "SET_KEEP_ORIGINAL"; value: boolean }
  | { type: "SET_READ_MODE"; mode: ReadMode }
  | {
      type: "SET_USER_TERMS_INFO";
      info: { filename: string; count: number } | null;
    }
  | {
      type: "SET_REFERENCE_DOC_INFO";
      info: { filename: string; chars: number } | null;
    }
  | { type: "SET_USED_PREPARE"; value: boolean }
  | {
      type: "SET_CANDIDATES";
      candidates: CandidateDTO[];
      warnings: string[];
    }
  | { type: "TOGGLE_CANDIDATE"; id: string }
  | {
      type: "SELECT_BY_SOURCE";
      source: Exclude<SourceFilter, "all">;
      matchingIds?: string[];
    }
  | {
      type: "DESELECT_BY_SOURCE";
      source: SourceFilter;
      matchingIds?: string[];
    }
  | { type: "REMOVE_VARIANT"; id: string; variant: string }
  | { type: "UNDO_REMOVE_VARIANT"; id: string }
  | { type: "TOGGLE_CANDIDATE_KEEP_ENGLISH"; id: string }
  | { type: "SET_SAVE_GLOSSARY_ENABLED"; value: boolean }
  | { type: "SET_GLOSSARY_DOMAIN_NAME"; name: string }
  | { type: "SET_LAST_RUN_REQUEST"; request: RunRequest | null }
  | { type: "SET_RESULT"; result: ResultResponse | null }
  | { type: "RESET_SESSION" };

export function wizardReducer(
  state: WizardState,
  action: WizardAction
): WizardState {
  switch (action.type) {
    case "SET_SESSION":
      return { ...state, sessionId: action.sessionId };

    case "SET_UPLOADED_FILE":
      return {
        ...state,
        uploadedFile: action.file,
        usedPrepare: false,
        candidates: [],
        candidateWarnings: [],
        lastRunRequest: null,
        result: null,
      };

    case "SET_STEP":
      return { ...state, step: action.step };

    case "SET_TOPIC_MODE": {
      if (action.mode === "new_topic") {
        return {
          ...state,
          topicMode: "new_topic",
          selectedDomain: null,
          useTranscript: true,
          useWiki: true,
        };
      }
      if (action.mode === "existing") {
        return {
          ...state,
          topicMode: "existing",
          useTranscript: false,
          useWiki: false,
        };
      }
      if (action.mode === "skip") {
        return {
          ...state,
          topicMode: "skip",
          selectedDomain: null,
          useTranscript: false,
          useWiki: false,
        };
      }
      return {
        ...state,
        topicMode: null,
      };
    }

    case "SET_SELECTED_DOMAIN":
      return { ...state, selectedDomain: action.domain };

    case "SET_NEW_TOPIC":
      return { ...state, newTopic: action.topic };

    case "SET_USE_WIKI":
      return { ...state, useWiki: action.value };

    case "SET_USE_TRANSCRIPT":
      return { ...state, useTranscript: action.value };

    case "SET_KEEP_ORIGINAL":
      return { ...state, keepOriginal: action.value };

    case "SET_READ_MODE":
      return { ...state, readMode: action.mode };

    case "SET_USER_TERMS_INFO":
      return { ...state, userTermsInfo: action.info };

    case "SET_REFERENCE_DOC_INFO":
      return { ...state, referenceDocInfo: action.info };

    case "SET_USED_PREPARE":
      return { ...state, usedPrepare: action.value };

    case "SET_CANDIDATES": {
      const mapped: EditableCandidate[] = action.candidates.map((c, idx) => ({
        id: `cand-${idx}-${c.term.term}`,
        candidate: c,
        selected: false,
        variants: [...c.term.variants],
        removedVariants: [],
        keepEnglish: c.term.keep_english,
      }));

      const trimmedNewTopic = state.newTopic.trim();
      const shouldPrefill =
        state.topicMode === "new_topic" && trimmedNewTopic.length > 0;

      return {
        ...state,
        candidates: mapped,
        candidateWarnings: [...action.warnings],
        glossaryDomainName: shouldPrefill
          ? trimmedNewTopic
          : state.glossaryDomainName,
      };
    }

    case "TOGGLE_CANDIDATE":
      return {
        ...state,
        candidates: state.candidates.map((c) =>
          c.id === action.id ? { ...c, selected: !c.selected } : c
        ),
      };

    case "SELECT_BY_SOURCE": {
      const allowedIds = action.matchingIds
        ? new Set(action.matchingIds)
        : null;
      return {
        ...state,
        candidates: state.candidates.map((c) => {
          if (c.candidate.term.source !== action.source) {
            return c;
          }
          if (allowedIds && !allowedIds.has(c.id)) {
            return c;
          }
          return { ...c, selected: true };
        }),
      };
    }

    case "DESELECT_BY_SOURCE": {
      const allowedIds = action.matchingIds
        ? new Set(action.matchingIds)
        : null;
      return {
        ...state,
        candidates: state.candidates.map((c) => {
          if (
            action.source !== "all" &&
            c.candidate.term.source !== action.source
          ) {
            return c;
          }
          if (allowedIds && !allowedIds.has(c.id)) {
            return c;
          }
          return { ...c, selected: false };
        }),
      };
    }

    case "REMOVE_VARIANT":
      return {
        ...state,
        candidates: state.candidates.map((c) => {
          if (c.id !== action.id || !c.variants.includes(action.variant)) {
            return c;
          }
          return {
            ...c,
            variants: c.variants.filter((v) => v !== action.variant),
            removedVariants: [...c.removedVariants, action.variant],
          };
        }),
      };

    case "UNDO_REMOVE_VARIANT":
      return {
        ...state,
        candidates: state.candidates.map((c) => {
          if (c.id !== action.id || c.removedVariants.length === 0) {
            return c;
          }
          const lastRemoved = c.removedVariants[c.removedVariants.length - 1];
          const nextRemoved = c.removedVariants.slice(0, -1);
          const nextVariants = c.variants.includes(lastRemoved)
            ? c.variants
            : [...c.variants, lastRemoved];
          return {
            ...c,
            variants: nextVariants,
            removedVariants: nextRemoved,
          };
        }),
      };

    case "TOGGLE_CANDIDATE_KEEP_ENGLISH":
      return {
        ...state,
        candidates: state.candidates.map((c) =>
          c.id === action.id ? { ...c, keepEnglish: !c.keepEnglish } : c
        ),
      };

    case "SET_SAVE_GLOSSARY_ENABLED":
      return { ...state, saveGlossaryEnabled: action.value };

    case "SET_GLOSSARY_DOMAIN_NAME":
      return { ...state, glossaryDomainName: action.name };

    case "SET_LAST_RUN_REQUEST":
      return { ...state, lastRunRequest: action.request };

    case "SET_RESULT":
      return { ...state, result: action.result };

    case "RESET_SESSION":
      return initialWizardState;
  }
}

export function useWizardState() {
  const [state, dispatch] = useReducer(wizardReducer, initialWizardState);
  return { state, dispatch };
}

export function computeNeedsPrepare(
  state: Pick<WizardState, "topicMode" | "newTopic" | "useWiki" | "useTranscript">
): boolean {
  if (state.topicMode === "existing") {
    return state.useTranscript;
  }
  if (state.topicMode === "new_topic") {
    return (
      state.useTranscript || (state.useWiki && state.newTopic.trim().length > 0)
    );
  }
  return false;
}

export function canProceedFromTopic(
  state: Pick<
    WizardState,
    "topicMode" | "selectedDomain" | "newTopic" | "useWiki" | "useTranscript"
  >
): boolean {
  if (state.topicMode === "existing") {
    return Boolean(state.selectedDomain && state.selectedDomain.trim());
  }
  if (state.topicMode === "new_topic") {
    return (
      state.useTranscript ||
      (state.useWiki && state.newTopic.trim().length > 0)
    );
  }
  if (state.topicMode === "skip") {
    return true;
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
    const trimmed = state.selectedDomain
      ? state.selectedDomain.trim().normalize("NFC")
      : null;
    return {
      topic: trimmed || null,
      use_wiki: false,
      use_transcript: true,
    };
  }
  if (state.topicMode === "new_topic") {
    const t = state.newTopic.trim().normalize("NFC");
    return {
      topic: t || null,
      use_wiki: state.useWiki && t.length > 0,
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
    .filter((c) => c.selected)
    .map((c) => ({
      ...c.candidate.term,
      variants: [...c.variants],
      keep_english: c.keepEnglish,
    }));
}

export function buildRunPayload(
  state: Pick<
    WizardState,
    "topicMode" | "selectedDomain" | "keepOriginal" | "readMode" | "candidates"
  >
): RunRequest {
  const approved = buildApprovedTerms(state.candidates);
  if (state.topicMode === "existing") {
    const domain = state.selectedDomain
      ? state.selectedDomain.trim().normalize("NFC")
      : null;
    return {
      domain: domain || null,
      skip: false,
      keep_original: state.keepOriginal,
      approved_terms: approved,
      read_mode: state.readMode,
    };
  }
  if (state.topicMode === "new_topic") {
    return {
      domain: null,
      skip: approved.length === 0,
      keep_original: state.keepOriginal,
      approved_terms: approved,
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

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return "00:00";
  }
  const totalSeconds = Math.floor(seconds);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;
  const pad = (value: number) => String(value).padStart(2, "0");

  if (hours > 0) {
    return `${pad(hours)}:${pad(minutes)}:${pad(secs)}`;
  }
  return `${pad(minutes)}:${pad(secs)}`;
}
