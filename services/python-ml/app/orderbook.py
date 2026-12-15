import random
from collections import deque
from typing import Any

from .schemas import OrderBookImpactRequest, OrderBookSimulateRequest


class LimitOrderBook:
    """Price-Time Priority (FIFO) Limit Order Book."""

    def __init__(self) -> None:
        self.bids: dict[float, deque[dict[str, Any]]] = {}
        self.asks: dict[float, deque[dict[str, Any]]] = {}
        self._next_id = 1

    def seed_from_depth(self, bids: list[list[float]], asks: list[list[float]], mid_price: float = 50000.0) -> None:
        self.bids.clear()
        self.asks.clear()
        if not bids and not asks:
            # Generate synthetic symmetric depth around mid_price
            tick = max(round(mid_price * 0.0002, 4), 0.01)
            for i in range(1, 16):
                b_price = round(mid_price - i * tick, 4)
                a_price = round(mid_price + i * tick, 4)
                qty = round(0.5 + i * 0.25, 4)
                self.add_limit_order("buy", b_price, qty)
                self.add_limit_order("sell", a_price, qty)
            return

        for level in bids:
            price, qty = float(level[0]), float(level[1])
            if qty > 0:
                self.add_limit_order("buy", price, qty)
        for level in asks:
            price, qty = float(level[0]), float(level[1])
            if qty > 0:
                self.add_limit_order("sell", price, qty)

    def add_limit_order(self, side: str, price: float, qty: float) -> int:
        order_id = self._next_id
        self._next_id += 1
        book = self.bids if side == "buy" else self.asks
        if price not in book:
            book[price] = deque()
        book[price].append({"id": order_id, "price": price, "qty": qty})
        return order_id

    def best_bid(self) -> float | None:
        return max(self.bids.keys()) if self.bids else None

    def best_ask(self) -> float | None:
        return min(self.asks.keys()) if self.asks else None

    def mid_price(self) -> float:
        bb = self.best_bid()
        ba = self.best_ask()
        if bb is not None and ba is not None:
            return (bb + ba) / 2.0
        return bb or ba or 0.0

    def spread(self) -> float:
        bb = self.best_bid()
        ba = self.best_ask()
        if bb is not None and ba is not None:
            return max(0.0, ba - bb)
        return 0.0

    def order_book_imbalance(self, depth_levels: int = 10) -> float:
        bid_prices = sorted(self.bids.keys(), reverse=True)[:depth_levels]
        ask_prices = sorted(self.asks.keys())[:depth_levels]
        v_bid = sum(o["qty"] for p in bid_prices for o in self.bids[p])
        v_ask = sum(o["qty"] for p in ask_prices for o in self.asks[p])
        total = v_bid + v_ask
        if total <= 0:
            return 0.0
        return (v_bid - v_ask) / total

    def snapshot(self, levels: int = 15) -> dict[str, Any]:
        bid_prices = sorted(self.bids.keys(), reverse=True)[:levels]
        ask_prices = sorted(self.asks.keys())[:levels]
        bids_out = []
        cum_b = 0.0
        for p in bid_prices:
            q = sum(o["qty"] for o in self.bids[p])
            cum_b += q
            bids_out.append({"price": round(p, 4), "qty": round(q, 5), "cumulative": round(cum_b, 5)})

        asks_out = []
        cum_a = 0.0
        for p in ask_prices:
            q = sum(o["qty"] for o in self.asks[p])
            cum_a += q
            asks_out.append({"price": round(p, 4), "qty": round(q, 5), "cumulative": round(cum_a, 5)})

        return {
            "best_bid": self.best_bid(),
            "best_ask": self.best_ask(),
            "mid_price": round(self.mid_price(), 4),
            "spread": round(self.spread(), 4),
            "obi": round(self.order_book_imbalance(), 4),
            "bids": bids_out,
            "asks": asks_out,
        }

    def execute_market_order(self, side: str, qty: float) -> dict[str, Any]:
        ref_mid = self.mid_price()
        opposite = self.asks if side == "buy" else self.bids
        sorted_prices = sorted(opposite.keys()) if side == "buy" else sorted(opposite.keys(), reverse=True)

        remaining = float(qty)
        filled_qty = 0.0
        notional = 0.0
        fills = []

        for price in sorted_prices:
            if remaining <= 1e-12:
                break
            queue = opposite[price]
            while queue and remaining > 1e-12:
                resting = queue[0]
                take = min(remaining, resting["qty"])
                resting["qty"] -= take
                remaining -= take
                filled_qty += take
                notional += take * price
                fills.append({"price": round(price, 4), "qty": round(take, 5)})
                if resting["qty"] <= 1e-12:
                    queue.popleft()
            if not queue:
                del opposite[price]

        avg_price = (notional / filled_qty) if filled_qty > 0 else 0.0
        if ref_mid > 0 and avg_price > 0:
            diff = (avg_price - ref_mid) if side == "buy" else (ref_mid - avg_price)
            slippage_bps = (diff / ref_mid) * 10000.0
        else:
            slippage_bps = 0.0

        return {
            "side": side,
            "requested_qty": round(qty, 5),
            "filled_qty": round(filled_qty, 5),
            "unfilled_qty": round(max(0.0, remaining), 5),
            "fill_ratio_pct": round((filled_qty / qty) * 100.0, 2) if qty > 0 else 0.0,
            "avg_fill_price": round(avg_price, 4),
            "reference_mid": round(ref_mid, 4),
            "slippage_bps": round(slippage_bps, 2),
            "fills": fills[:20],
        }


def simulate_order_book(req: OrderBookSimulateRequest) -> dict[str, Any]:
    rng = random.Random(req.seed)
    lob = LimitOrderBook()
    lob.seed_from_depth(req.bids, req.asks, req.mid_price)

    initial_snapshot = lob.snapshot()
    timeline = []

    for step in range(1, req.steps + 1):
        mid = lob.mid_price() or req.mid_price
        tick = max(mid * 0.00015, 0.01)
        r = rng.random()

        if r < req.market_order_prob:
            side = rng.choice(["buy", "sell"])
            qty = round(rng.uniform(0.05, 0.6), 4)
            lob.execute_market_order(side, qty)
            event_type = f"market_{side}"
        elif r < req.market_order_prob + req.cancel_prob:
            # Cancel a random order on a random side
            book = lob.bids if rng.random() < 0.5 else lob.asks
            if book:
                p = rng.choice(list(book.keys()))
                if book[p]:
                    book[p].pop()
                    if not book[p]:
                        del book[p]
            event_type = "cancel"
        else:
            side = rng.choice(["buy", "sell"])
            offset = rng.randint(1, 6) * tick
            price = round(mid - offset, 4) if side == "buy" else round(mid + offset, 4)
            qty = round(rng.uniform(0.1, 1.5), 4)
            lob.add_limit_order(side, price, qty)
            event_type = f"limit_{side}"

        timeline.append({
            "step": step,
            "event": event_type,
            "mid_price": round(lob.mid_price(), 4),
            "spread": round(lob.spread(), 4),
            "obi": round(lob.order_book_imbalance(), 4),
        })

    post_sim_snapshot = lob.snapshot()
    test_execution = lob.execute_market_order(req.test_order_side, req.test_order_qty)
    post_order_snapshot = lob.snapshot()

    return {
        "initial_snapshot": initial_snapshot,
        "post_simulation_snapshot": post_sim_snapshot,
        "post_test_order_snapshot": post_order_snapshot,
        "test_order_execution": test_execution,
        "timeline": timeline,
    }


def compute_impact_curve(req: OrderBookImpactRequest) -> dict[str, Any]:
    results = []
    for size in req.sizes:
        lob = LimitOrderBook()
        lob.seed_from_depth(req.bids, req.asks)
        exec_res = lob.execute_market_order(req.side, size)
        results.append({
            "order_size": size,
            "avg_fill_price": exec_res["avg_fill_price"],
            "slippage_bps": exec_res["slippage_bps"],
            "fill_ratio_pct": exec_res["fill_ratio_pct"],
        })
    return {
        "side": req.side,
        "impact_curve": results,
    }

