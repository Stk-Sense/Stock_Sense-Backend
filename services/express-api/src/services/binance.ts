export interface Candle {
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface DepthResult {
  symbol: string;
  source: "binance" | "synthetic_fallback";
  bids: [number, number][];
  asks: [number, number][];
}

const BINANCE_BASE_URL = process.env.BINANCE_BASE_URL || "https://api.binance.com";

function binanceHeaders(): Record<string, string> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (process.env.BINANCE_API_KEY) {
    headers["X-MBX-APIKEY"] = process.env.BINANCE_API_KEY;
  }
  return headers;
}

function generateSyntheticCandles(symbol: string, interval: string, limit: number): Candle[] {
  const stepMs =
    interval === "1m" ? 60_000 :
    interval === "5m" ? 300_000 :
    interval === "15m" ? 900_000 :
    interval === "4h" ? 14_400_000 :
    interval === "1d" ? 86_400_000 : 3_600_000;

  const basePrice = symbol.startsWith("ETH") ? 3200 : symbol.startsWith("SOL") ? 180 : 65000;
  const now = Date.now();
  const candles: Candle[] = [];
  let price = basePrice;

  for (let i = limit - 1; i >= 0; i--) {
    const idx = limit - i;
    const drift = Math.sin(idx / 9) * 0.005 + Math.cos(idx / 23) * 0.003;
    const open = price;
    const close = open * (1 + drift);
    const high = Math.max(open, close) * 1.003;
    const low = Math.min(open, close) * 0.997;
    candles.push({
      timestamp: now - i * stepMs,
      open: Number(open.toFixed(2)),
      high: Number(high.toFixed(2)),
      low: Number(low.toFixed(2)),
      close: Number(close.toFixed(2)),
      volume: Number((120 + (idx % 15) * 18.5).toFixed(2)),
    });
    price = close;
  }
  return candles;
}

export async function fetchKlines(
  symbol = "BTCUSDT",
  interval = "1h",
  limit = 300
): Promise<{ symbol: string; interval: string; source: "binance" | "synthetic_fallback"; candles: Candle[] }> {
  const cleanSymbol = symbol.toUpperCase().replace(/[^A-Z0-9]/g, "");
  const url = `${BINANCE_BASE_URL}/api/v3/klines?symbol=${cleanSymbol}&interval=${encodeURIComponent(interval)}&limit=${limit}`;

  try {
    const res = await fetch(url, { headers: binanceHeaders(), signal: AbortSignal.timeout(8000) });
    if (!res.ok) {
      throw new Error(`Binance HTTP ${res.status}`);
    }
    const raw = (await res.json()) as unknown[][];
    const candles: Candle[] = raw.map((row) => ({
      timestamp: Number(row[0]),
      open: Number(row[1]),
      high: Number(row[2]),
      low: Number(row[3]),
      close: Number(row[4]),
      volume: Number(row[5]),
    }));
    return { symbol: cleanSymbol, interval, source: "binance", candles };
  } catch {
    return {
      symbol: cleanSymbol,
      interval,
      source: "synthetic_fallback",
      candles: generateSyntheticCandles(cleanSymbol, interval, limit),
    };
  }
}

export async function fetchDepth(symbol = "BTCUSDT", limit = 20): Promise<DepthResult> {
  const cleanSymbol = symbol.toUpperCase().replace(/[^A-Z0-9]/g, "");
  const url = `${BINANCE_BASE_URL}/api/v3/depth?symbol=${cleanSymbol}&limit=${limit}`;

  try {
    const res = await fetch(url, { headers: binanceHeaders(), signal: AbortSignal.timeout(6000) });
    if (!res.ok) {
      throw new Error(`Binance HTTP ${res.status}`);
    }
    const raw = (await res.json()) as { bids: [string, string][]; asks: [string, string][] };
    return {
      symbol: cleanSymbol,
      source: "binance",
      bids: raw.bids.map(([p, q]) => [Number(p), Number(q)]),
      asks: raw.asks.map(([p, q]) => [Number(p), Number(q)]),
    };
  } catch {
    const mid = cleanSymbol.startsWith("ETH") ? 3200 : cleanSymbol.startsWith("SOL") ? 180 : 65000;
    const tick = mid * 0.0002;
    const bids: [number, number][] = [];
    const asks: [number, number][] = [];
    for (let i = 1; i <= limit; i++) {
      bids.push([Number((mid - i * tick).toFixed(2)), Number((0.4 + i * 0.25).toFixed(4))]);
      asks.push([Number((mid + i * tick).toFixed(2)), Number((0.4 + i * 0.25).toFixed(4))]);
    }
    return { symbol: cleanSymbol, source: "synthetic_fallback", bids, asks };
  }
}

export async function fetchTicker(symbol = "BTCUSDT") {
  const cleanSymbol = symbol.toUpperCase().replace(/[^A-Z0-9]/g, "");
  const url = `${BINANCE_BASE_URL}/api/v3/ticker/24hr?symbol=${cleanSymbol}`;
  try {
    const res = await fetch(url, { headers: binanceHeaders(), signal: AbortSignal.timeout(6000) });
    if (!res.ok) throw new Error(`Binance HTTP ${res.status}`);
    const data = (await res.json()) as Record<string, string>;
    return {
      symbol: cleanSymbol,
      source: "binance",
      lastPrice: Number(data.lastPrice),
      priceChangePercent: Number(data.priceChangePercent),
      highPrice: Number(data.highPrice),
      lowPrice: Number(data.lowPrice),
      volume: Number(data.volume),
    };
  } catch {
    const fallback = cleanSymbol.startsWith("ETH") ? 3200 : cleanSymbol.startsWith("SOL") ? 180 : 65000;
    return {
      symbol: cleanSymbol,
      source: "synthetic_fallback",
      lastPrice: fallback,
      priceChangePercent: 1.42,
      highPrice: Number((fallback * 1.025).toFixed(2)),
      lowPrice: Number((fallback * 0.981).toFixed(2)),
      volume: 18420.5,
    };
  }
}

