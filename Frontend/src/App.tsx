import type { JSX } from "react";
import { Wizard } from "./pages/Wizard";

export function App(): JSX.Element {
  // Task 16 sẽ kết nối màn hình Review.tsx qua prop onComplete của Wizard.
  return <Wizard />;
}
