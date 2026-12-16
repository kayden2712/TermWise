import { describe, expect, it } from "vitest";
import type { WizardState } from "../api/types";

describe("Frontend scaffold", () => {
  it("supports Vitest + TypeScript strict types", () => {
    const sample: Pick<WizardState, "step" | "keepOriginal"> = {
      step: 1,
      keepOriginal: true,
    };
    expect(sample.step).toBe(1);
    expect(sample.keepOriginal).toBe(true);
  });
});
