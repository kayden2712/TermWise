import { useReducer } from "react";
import type {
  ReadMode,
  ResultResponse,
  RunRequest,
  WizardState,
  WizardStep,
} from "../api/types";

export const initialWizardState: WizardState = {
  step: 1,
  sessionId: null,
  uploadedFile: null,
  topic: "",
  title: "",
  description: "",
  speaker: "",
  company: "",
  keepOriginal: true,
  readMode: "smooth",
  userTermsInfo: null,
  contextDocInfo: null,
  lastRunRequest: null,
  result: null,
};

function normalizeBlankToNull(value: string | undefined): string | null {
  if (value === undefined) {
    return null;
  }
  const trimmed = value.normalize("NFC").trim();
  return trimmed.length > 0 ? trimmed : null;
}

export function buildRunPayload(
  state: Pick<WizardState, "topic" | "keepOriginal" | "readMode"> &
    Partial<Pick<WizardState, "title" | "description" | "speaker" | "company">>
): RunRequest {
  return {
    topic: normalizeBlankToNull(state.topic),
    title: normalizeBlankToNull(state.title),
    description: normalizeBlankToNull(state.description),
    speaker: normalizeBlankToNull(state.speaker),
    company: normalizeBlankToNull(state.company),
    keep_original: state.keepOriginal,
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
  | { type: "SET_TOPIC"; value: string }
  | { type: "SET_TITLE"; value: string }
  | { type: "SET_DESCRIPTION"; value: string }
  | { type: "SET_SPEAKER"; value: string }
  | { type: "SET_COMPANY"; value: string }
  | { type: "SET_KEEP_ORIGINAL"; value: boolean }
  | { type: "SET_READ_MODE"; value: ReadMode }
  | {
      type: "SET_USER_TERMS_INFO";
      info: { filename: string; count: number } | null;
    }
  | {
      type: "SET_CONTEXT_DOC_INFO";
      info: { filename: string; char_count: number } | null;
    }
  | { type: "START_RUN_FLOW"; runRequest: RunRequest }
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
        lastRunRequest: null,
        result: null,
      };

    case "GO_TO_STEP":
      return {
        ...state,
        step: action.step,
      };

    case "SET_TOPIC":
      return {
        ...state,
        topic: action.value,
      };

    case "SET_TITLE":
      return {
        ...state,
        title: action.value,
      };

    case "SET_DESCRIPTION":
      return {
        ...state,
        description: action.value,
      };

    case "SET_SPEAKER":
      return {
        ...state,
        speaker: action.value,
      };

    case "SET_COMPANY":
      return {
        ...state,
        company: action.value,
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

    case "SET_CONTEXT_DOC_INFO":
      return {
        ...state,
        contextDocInfo: action.info,
      };

    case "START_RUN_FLOW":
      return {
        ...state,
        lastRunRequest: action.runRequest,
        step: 3,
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
