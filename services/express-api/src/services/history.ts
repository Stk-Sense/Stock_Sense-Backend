import fs from "fs";
import path from "path";

export interface ExperimentRecord {
  id: string;
  type: "backtest" | "orderbook" | "regression";
  createdAt: string;
  symbol: string;
  summary: Record<string, unknown>;
}

const DATA_DIR = path.resolve(__dirname, "../../data");
const HISTORY_FILE = path.join(DATA_DIR, "experiments.json");

function ensureFile() {
  if (!fs.existsSync(DATA_DIR)) {
    fs.mkdirSync(DATA_DIR, { recursive: true });
  }
  if (!fs.existsSync(HISTORY_FILE)) {
    fs.writeFileSync(HISTORY_FILE, "[]", "utf-8");
  }
}

export function listExperiments(): ExperimentRecord[] {
  ensureFile();
  try {
    const raw = fs.readFileSync(HISTORY_FILE, "utf-8");
    return JSON.parse(raw) as ExperimentRecord[];
  } catch {
    return [];
  }
}

export function saveExperiment(record: Omit<ExperimentRecord, "id" | "createdAt">): ExperimentRecord {
  const all = listExperiments();
  const full: ExperimentRecord = {
    id: `exp_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    createdAt: new Date().toISOString(),
    ...record,
  };
  const updated = [full, ...all].slice(0, 50);
  fs.writeFileSync(HISTORY_FILE, JSON.stringify(updated, null, 2), "utf-8");
  return full;
}

