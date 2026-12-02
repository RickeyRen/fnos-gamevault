import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MotionConfig } from "motion/react";
import * as Tooltip from "@radix-ui/react-tooltip";
import "./index.css";
import App from "./App";
import { DataProvider } from "./lib/store";
import { ToastProvider } from "./ui/overlay";
import AuthGate from "./ui/AuthGate";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MotionConfig reducedMotion="user">
      <Tooltip.Provider delayDuration={200}>
        <AuthGate>
          <DataProvider>
            <ToastProvider>
              <App />
            </ToastProvider>
          </DataProvider>
        </AuthGate>
      </Tooltip.Provider>
    </MotionConfig>
  </StrictMode>,
);
