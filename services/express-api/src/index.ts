import "dotenv/config";
import cors from "cors";
import express from "express";
import { fetchDepth, fetchKlines, fetchTicker } from "./services/binance";
import { listExperiments, saveExperiment } from "./services/history";
import { analyzeResults, parseStrategyPrompt } from "./services/nemotron";

const app = express();
const PORT = Number(process.env.PORT || 4000);
const PYTHON_URL = process.env.PYTHON_SERVICE_URL || "http://127.0.0.1:8000";

app.use(cors());
app.use(express.json({ limit: "5mb" }));

async function forwardToPython<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${PYTHON_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`Python service error (${res.status}): ${detail}`);
  }
  return (await res.json()) as T;
}

app.get("/api/health", async (_req, res) => {
  let pythonOk = false;
  try {
    const pyRes = await fetch(`${PYTHON_URL}/health`, { signal: AbortSignal.timeout(2000) });
    pythonOk = pyRes.ok;
  } catch {
    pythonOk = false;
  }
  res.json({
    status: "ok",
    service: "stocksense-express",
    pythonService: pythonOk ? "connected" : "unreachable",
    nvidiaConfigured: Boolean(process.env.NVIDIA_API_KEY),
    binanceKeyConfigured: Boolean(process.env.BINANCE_API_KEY),
  });
});

app.get("/api/market/klines", async (req, res) => {
  const symbol = String(req.query.symbol || "BTCUSDT");
  const interval = String(req.query.interval || "1h");
  const limit = Math.min(Number(req.query.limit || 300), 1000);
  const data = await fetchKlines(symbol, interval, limit);
  res.json(data);
});

app.get("/api/market/depth", async (req, res) => {
  const symbol = String(req.query.symbol || "BTCUSDT");
  const limit = Math.min(Number(req.query.limit || 20), 100);
  const data = await fetchDepth(symbol, limit);
  res.json(data);
});

app.get("/api/market/ticker", async (req, res) => {
  const symbol = String(req.query.symbol || "BTCUSDT");
  const data = await fetchTicker(symbol);
  res.json(data);
});

app.post("/api/backtest", async (req, res) => {
  try {
    const {
      symbol = "BTCUSDT",
      interval = "1h",
      limit = 300,
      strategy = "sma_crossover",
      initial_capital = 10000,
      fee_bps = 10,
      slippage_bps = 0,
      use_order_book_impact = false,
      params = {},
    } = req.body;

    const klines = await fetchKlines(symbol, interval, limit);
    let orderBookDepth = null;
    if (use_order_book_impact) {
      const depth = await fetchDepth(symbol, 20);
      orderBookDepth = { bids: depth.bids, asks: depth.asks };
    }

    const result = await forwardToPython<Record<string, unknown>>("/api/backtest", {
      symbol: klines.symbol,
      interval,
      strategy,
      initial_capital,
      fee_bps,
      slippage_bps,
      use_order_book_impact,
      order_book_depth: orderBookDepth,
      params,
      candles: klines.candles,
    });

    saveExperiment({
      type: "backtest",
      symbol: klines.symbol,
      summary: {
        strategy,
        interval,
        use_order_book_impact,
        metrics: result.metrics,
      },
    });

    res.json({ ...result, dataSource: klines.source });
  } catch (err) {
    res.status(400).json({ error: (err as Error).message });
  }
});

app.post("/api/orderbook/simulate", async (req, res) => {
  try {
    const {
      symbol = "BTCUSDT",
      useLiveDepth = true,
      steps = 40,
      market_order_prob = 0.35,
      cancel_prob = 0.2,
      test_order_side = "buy",
      test_order_qty = 1.0,
      seed = 42,
    } = req.body;

    let bids: [number, number][] = [];
    let asks: [number, number][] = [];
    let source = "synthetic";
    let mid_price = 65000;

    if (useLiveDepth) {
      const depth = await fetchDepth(symbol, 20);
      bids = depth.bids;
      asks = depth.asks;
      source = depth.source;
      if (bids.length && asks.length) {
        mid_price = (bids[0][0] + asks[0][0]) / 2;
      }
    }

    const result = await forwardToPython<Record<string, unknown>>("/api/orderbook/simulate", {
      bids,
      asks,
      mid_price,
      steps,
      market_order_prob,
      cancel_prob,
      test_order_side,
      test_order_qty,
      seed,
    });

    saveExperiment({
      type: "orderbook",
      symbol: symbol.toUpperCase(),
      summary: {
        steps,
        test_order_side,
        test_order_qty,
        execution: result.test_order_execution,
      },
    });

    res.json({ ...result, symbol: symbol.toUpperCase(), dataSource: source });
  } catch (err) {
    res.status(400).json({ error: (err as Error).message });
  }
});

app.post("/api/orderbook/impact", async (req, res) => {
  try {
    const { symbol = "BTCUSDT", side = "buy", sizes = [0.1, 0.5, 1, 2.5, 5, 10, 25] } = req.body;
    const depth = await fetchDepth(symbol, 50);
    const result = await forwardToPython<Record<string, unknown>>("/api/orderbook/impact", {
      bids: depth.bids,
      asks: depth.asks,
      side,
      sizes,
    });
    res.json({ ...result, symbol: depth.symbol, dataSource: depth.source });
  } catch (err) {
    res.status(400).json({ error: (err as Error).message });
  }
});

app.post("/api/regression/run", async (req, res) => {
  try {
    const { symbol = "BTCUSDT", interval = "1h", limit = 400, test_ratio = 0.2 } = req.body;
    const klines = await fetchKlines(symbol, interval, limit);
    const result = await forwardToPython<Record<string, unknown>>("/api/regression/train-predict", {
      symbol: klines.symbol,
      interval,
      test_ratio,
      candles: klines.candles,
    });

    saveExperiment({
      type: "regression",
      symbol: klines.symbol,
      summary: {
        interval,
        train_samples: result.train_samples,
        test_samples: result.test_samples,
        metrics: result.metrics,
      },
    });

    res.json({ ...result, dataSource: klines.source });
  } catch (err) {
    res.status(400).json({ error: (err as Error).message });
  }
});

app.post("/api/ai/parse-strategy", async (req, res) => {
  try {
    const { prompt } = req.body;
    if (!prompt) {
      res.status(400).json({ error: "prompt is required" });
      return;
    }
    const result = await parseStrategyPrompt(String(prompt));
    res.json(result);
  } catch (err) {
    res.status(500).json({ error: (err as Error).message });
  }
});

app.post("/api/ai/analyze", async (req, res) => {
  try {
    const { kind = "custom", payload = {}, question } = req.body;
    const result = await analyzeResults(kind, payload, question);
    res.json(result);
  } catch (err) {
    res.status(500).json({ error: (err as Error).message });
  }
});

app.get("/api/experiments", (_req, res) => {
  res.json({ experiments: listExperiments() });
});

app.listen(PORT, () => {
  console.log(`StockSense Express API listening on http://localhost:${PORT}`);
});

