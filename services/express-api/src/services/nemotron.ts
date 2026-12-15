const NVIDIA_BASE_URL = process.env.NVIDIA_BASE_URL || "https://integrate.api.nvidia.com/v1";
const NVIDIA_MODEL = process.env.NVIDIA_NEMOTRON_MODEL || "nvidia/llama-3.1-nemotron-70b-instruct";

async function callNemotron(systemPrompt: string, userPrompt: string): Promise<{ content: string; model: string; live: boolean }> {
  const apiKey = process.env.NVIDIA_API_KEY;
  if (!apiKey) {
    return {
      live: false,
      model: "fallback-local",
      content:
        "NVIDIA_API_KEY is not configured in stocksense-express/.env yet. Add your NVIDIA NIM API key to enable live Nemotron responses.",
    };
  }

  const res = await fetch(`${NVIDIA_BASE_URL}/chat/completions`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify({
      model: NVIDIA_MODEL,
      messages: [
        { role: "system", content: systemPrompt },
        { role: "user", content: userPrompt },
      ],
      temperature: 0.2,
      max_tokens: 900,
    }),
    signal: AbortSignal.timeout(25000),
  });

  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`NVIDIA NIM API error (${res.status}): ${errText}`);
  }

  const data = (await res.json()) as {
    choices?: Array<{ message?: { content?: string } }>;
    model?: string;
  };
  return {
    live: true,
    model: data.model || NVIDIA_MODEL,
    content: data.choices?.[0]?.message?.content || "",
  };
}

export async function parseStrategyPrompt(prompt: string) {
  const systemPrompt = `You are a quantitative trading assistant. Convert the user's natural language request into a JSON object matching one of these strategies:
1. "sma_crossover" with params {"fast_window": number, "slow_window": number}
2. "rsi_reversion" with params {"rsi_period": number, "oversold": number, "overbought": number}
3. "bollinger_reversion" with params {"bb_period": number, "bb_std": number}
4. "buy_and_hold" with params {}
Return ONLY valid JSON with keys: symbol (e.g. "BTCUSDT"), interval (e.g. "1h"), strategy, params, explanation.`;

  const res = await callNemotron(systemPrompt, prompt);
  if (!res.live) {
    // Deterministic local parser fallback when NVIDIA_API_KEY isn't set
    const lower = prompt.toLowerCase();
    const strategy = lower.includes("rsi")
      ? "rsi_reversion"
      : lower.includes("bollinger") || lower.includes("bb")
      ? "bollinger_reversion"
      : lower.includes("hold")
      ? "buy_and_hold"
      : "sma_crossover";

    const params =
      strategy === "rsi_reversion"
        ? { rsi_period: 14, oversold: 30, overbought: 70 }
        : strategy === "bollinger_reversion"
        ? { bb_period: 20, bb_std: 2.0 }
        : strategy === "sma_crossover"
        ? { fast_window: 10, slow_window: 30 }
        : {};

    return {
      live: false,
      model: res.model,
      parsed: {
        symbol: lower.includes("eth") ? "ETHUSDT" : lower.includes("sol") ? "SOLUSDT" : "BTCUSDT",
        interval: lower.includes("1d") || lower.includes("daily") ? "1d" : lower.includes("15m") ? "15m" : "1h",
        strategy,
        params,
        explanation: "Parsed using local fallback. Set NVIDIA_API_KEY in stocksense-express/.env for live NVIDIA Nemotron parsing.",
      },
    };
  }

  try {
    const jsonMatch = res.content.match(/\{[\s\S]*\}/);
    const parsed = JSON.parse(jsonMatch ? jsonMatch[0] : res.content);
    return { live: true, model: res.model, parsed };
  } catch {
    return {
      live: true,
      model: res.model,
      parsed: {
        symbol: "BTCUSDT",
        interval: "1h",
        strategy: "sma_crossover",
        params: { fast_window: 10, slow_window: 30 },
        explanation: res.content,
      },
    };
  }
}

export async function analyzeResults(kind: "backtest" | "orderbook" | "regression" | "custom", payload: unknown, question?: string) {
  const systemPrompt = `You are a quantitative finance research advisor helping a computer science student write their Final Year Project (FYP) report.
Provide a concise, academically rigorous markdown analysis covering:
1. Key Performance / Model Findings
2. Risk, Bias, or Microstructure Observations
3. Concrete Next Experiment or Parameter Tuning Suggestion for the FYP report.`;

  const userPrompt = question
    ? `Context (${kind}):\n${JSON.stringify(payload, null, 2).slice(0, 3500)}\n\nStudent Question: ${question}`
    : `Analyze these ${kind} experiment results for my Final Year Project report:\n${JSON.stringify(payload, null, 2).slice(0, 4000)}`;

  return callNemotron(systemPrompt, userPrompt);
}

