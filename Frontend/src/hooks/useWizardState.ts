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
  keepOriginal: true,
  readMode: "smooth",
  userTermsInfo: null,
  lastRunRequest: null,
  result: null,
};

export function buildRunPayload(
  state: Pick<WizardState, "topic" | "keepOriginal" | "readMode">
): RunRequest {
  const trimmed = state.topic.normalize("NFC").trim();
  return {
    topic: trimmed.length > 0 ? trimmed : null,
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
  | { type: "SET_KEEP_ORIGINAL"; value: boolean }
  | { type: "SET_READ_MODE"; value: ReadMode }
  | {
      type: "SET_USER_TERMS_INFO";
      info: { filename: string; count: number } | null;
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
