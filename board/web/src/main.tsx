import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@flatwork-ui/react/styles/flatwork-saas.css";
import "./board.css";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
