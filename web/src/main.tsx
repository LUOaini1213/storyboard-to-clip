import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Live } from "./Live.tsx";
import { Replay } from "./Replay.tsx";
import "./style.css";

const live = document.documentElement.dataset.mode === "live";
createRoot(document.getElementById("root")!).render(<StrictMode>{live ? <Live /> : <Replay />}</StrictMode>);
