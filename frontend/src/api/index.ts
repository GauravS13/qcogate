import { liveSource } from "./live";
import { mockSource } from "./mock";
import type { DataSource } from "./source";

/** VITE_DATA_SOURCE=live uses the FastAPI backend; anything else (default) uses built-in mock data. */
export const api: DataSource = import.meta.env.VITE_DATA_SOURCE === "live" ? liveSource : mockSource;
export type { DataSource } from "./source";
export * from "./types";
