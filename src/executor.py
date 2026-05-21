"""
Trade executor. Paper mode by default — set LIVE_TRADING=true in .env to enable real trades.
Real trades use py-clob-client to place orders on Polygon via Polymarket CLOB.
"""

import json
import os
from dataclasses import dataclass, asdict
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

LIVE_TRADING    = os.getenv("LIVE_TRADING", "false").lower() == "true"
LOG_FILE        = "logs/trades.jsonl"
MAX_ENTRY_PRICE = float(os.getenv("MAX_ENTRY_PRICE", "0.70"))  # cancelar compra si token > 70¢ (configurable vía .env)

_clob_client = None

def _get_clob_client():
    """Singleton ClobClient v2."""
    global _clob_client
    if _clob_client is not None:
        return _clob_client
    try:
        from py_clob_client_v2 import ClobClient, ApiCreds
        api_key = os.getenv("POLYMARKET_API_KEY", "")
        creds = ApiCreds(
            api_key=api_key,
            api_secret=os.getenv("POLYMARKET_API_SECRET", ""),
            api_passphrase=os.getenv("POLYMARKET_API_PASSPHRASE", ""),
        ) if api_key else None
        funder = os.getenv("POLYMARKET_FUNDER") or None
        _clob_client = ClobClient(
            host="https://clob.polymarket.com",
            key=os.getenv("POLYMARKET_PRIVATE_KEY") or "0x0000000000000000000000000000000000000000000000000000000000000000",
            chain_id=137,
            creds=creds,
            funder=funder,
            signature_type=3,
        )
    except Exception as e:
        print(f"  [EXECUTOR] ClobClient v2 init failed: {e}")
        _clob_client = None
    return _clob_client


@dataclass
class TradeOrder:
    market_question: str
    condition_id: str
    token_id: str
    side: str           # "YES" | "NO"
    amount_usdc: float
    market_prob: float
    estimated_prob: float
    kelly_fraction: float
    mode: str           # "PAPER" | "LIVE"
    tag: str = ""       # strategy tag, e.g. "BTC5M-STRAT"
    secs_left: float = 0.0  # seconds remaining at signal time (for early-entry token range)


@dataclass
class TradeResult:
    success: bool
    order_id: str
    message: str
    order: TradeOrder
    tp_order_id: str = ""   # GTC sell placed at TP price after buy (Option C)


def _log_trade(result: TradeResult):
    os.makedirs("logs", exist_ok=True)
    with open(LOG_FILE, "a") as f:
        record = {
            "time": datetime.now().isoformat(),
            **asdict(result),
        }
        f.write(json.dumps(record) + "\n")


def _paper_trade(order: TradeOrder) -> TradeResult:
    result = TradeResult(
        success=True,
        order_id=f"PAPER-{datetime.now().strftime('%Y%m%d%H%M%S')}",
        message=(
            f"[PAPER] {order.side} ${order.amount_usdc:.2f} USDC | "
            f"market_prob={order.market_prob:.2%} | "
            f"est_prob={order.estimated_prob:.2%} | "
            f"kelly={order.kelly_fraction:.2%}"
        ),
        order=order,
    )
    _log_trade(result)
    return result


def _live_trade(order: TradeOrder) -> TradeResult:
    """
    Place real order via Polymarket CLOB.
    Uses a GTC limit order at best-ask + 1 tick to guarantee tick-size compliance.
    Market orders have a library bug where maker/taker integer math produces non-tick prices.
    Limit orders (maker = shares * price) always produce exact tick-aligned ratios.
    """
    import math as _math
    try:
        from py_clob_client_v2 import OrderArgsV2, OrderType, Side
        from py_clob_client_v2.clob_types import PartialCreateOrderOptions

        client = _get_clob_client()
        if client is None:
            raise RuntimeError("ClobClient v2 not available")

        # Fetch tick size for this token — falls back to 0.01 if unavailable
        try:
            tick_size = str(client.get_tick_size(order.token_id))
        except Exception:
            tick_size = "0.01"
        tick = float(tick_size)

        # Get best ask from order book, round UP to nearest tick.
        # This gives a limit price we're willing to pay; order fills at actual ask (≤ limit).
        limit_price = None
        try:
            ob = client.get_order_book(order.token_id)
            if hasattr(ob, "asks"):
                asks = sorted(ob.asks or [], key=lambda a: float(a.price))
                if asks:
                    best_ask = float(asks[0].price)
                    limit_price = round(_math.ceil(best_ask / tick) * tick, 2)
            else:
                asks_raw = ob.get("asks", []) if isinstance(ob, dict) else []
                asks_raw = sorted(asks_raw, key=lambda a: float(a.get("price", "1")))
                if asks_raw:
                    best_ask = float(asks_raw[0].get("price", str(tick)))
                    limit_price = round(_math.ceil(best_ask / tick) * tick, 2)
        except Exception:
            pass

        if limit_price is None:
            # Fallback: 30% relative slippage tolerance — absolute +0.15 was too large for cheap tokens
            raw_p = order.market_prob if order.side == "YES" else max(tick, 1.0 - order.market_prob)
            limit_price = round(min(raw_p * 1.30, 1.0 - tick), 2)

        # Clamp to valid price range
        limit_price = max(tick, min(limit_price, round(1.0 - tick, 2)))

        # Determine early-entry context once — used by both price checks below
        _normal_max_secs = int(os.getenv("5MIN_MAX_SECS", "250"))
        _early_max_secs  = int(os.getenv("5MIN_EARLY_MAX_SECS", "0"))
        _in_early = (_early_max_secs > 0
                     and order.secs_left > _normal_max_secs
                     and order.secs_left <= _early_max_secs)
        if _in_early:
            min_token = float(os.getenv("5MIN_EARLY_MIN_TOKEN", "0.30"))
            max_token = float(os.getenv("5MIN_EARLY_MAX_TOKEN", "0.85"))
        else:
            min_token = float(os.getenv("5MIN_MIN_TOKEN_PRICE", "0.40"))
            max_token = float(os.getenv("5MIN_MAX_TOKEN_PRICE", "0.75"))

        # ARB trades bypass price band checks — both legs are guaranteed-profit by design
        _is_arb = order.tag == "BTC5M-ARB"

        # ── Risk rule: max entry price ────────────────────────────────────────
        _eff_max_entry = max_token  # early entry uses wider ceiling already set above
        if not _is_arb and limit_price > _eff_max_entry:
            raise RuntimeError(
                f"Entry price {limit_price:.2f} > MAX_ENTRY_PRICE {_eff_max_entry:.2f} "
                f"— insufficient margin, trade cancelled."
            )

        # Token price band check
        if not _is_arb and limit_price < min_token:
            raise RuntimeError(
                f"Token OB price {limit_price:.2f} < min {min_token:.2f}"
            )
        if not _is_arb and limit_price > max_token:
            raise RuntimeError(
                f"Token OB price {limit_price:.2f} > max {max_token:.2f} — payout too small"
            )

        # Shares = floor(amount / price) to 2 decimal places.
        # maker = shares * price → exact integer in 1e6 space → tick-compliant ratio.
        amount = round(order.amount_usdc, 2)
        shares = _math.floor(amount / limit_price * 100) / 100
        if shares <= 0:
            raise RuntimeError(f"Computed shares={shares} for amount={amount} price={limit_price}")
        # Guard: floor-rounding can make actual fill (shares*price) slip below $1 min order size
        if shares * limit_price < 1.0:
            shares = _math.ceil(1.0 / limit_price * 100) / 100
        # CLOB minimum sell size = 5 shares — enforce on buy so TP sell can always be placed.
        # At 60¢ entry: 5 shares = $3.00 (within 4× cap of $4.00). Cap check below.
        MIN_CLOB_SHARES = 5.0
        if shares < MIN_CLOB_SHARES:
            if MIN_CLOB_SHARES * limit_price <= order.amount_usdc * 4:
                shares = MIN_CLOB_SHARES
            # else: over budget cap — leave shares as-is, TP sell will be skipped

        def _place_buy(sz, order_type=OrderType.FOK):
            return client.create_and_post_order(
                OrderArgsV2(token_id=order.token_id, price=limit_price, size=sz, side=Side.BUY),
                options=PartialCreateOrderOptions(tick_size=tick_size),
                order_type=order_type,
            )

        try:
            resp = _place_buy(shares)
        except Exception as _min_err:
            import re as _re
            _err_str = str(_min_err)
            # FOK couldn't fill all shares → retry with IOC (partial fill ok)
            if "fully filled" in _err_str or "FOK" in _err_str:
                print(f"  [EXECUTOR] FOK failed (thin liquidity) — retrying with IOC")
                resp = _place_buy(shares, order_type=OrderType.IOC)
            else:
                _m = _re.search(r'lower than the minimum[:\s]+(\d+\.?\d*)', _err_str)
                if _m:
                    min_shares = float(_m.group(1))
                    if shares < min_shares:
                        max_budget = order.amount_usdc * 4  # cap: 4× original bet
                        if min_shares * limit_price <= max_budget:
                            shares = min_shares
                        else:
                            raise RuntimeError(
                                f"Min shares {min_shares} @ {limit_price:.2f} = "
                                f"${min_shares * limit_price:.2f} exceeds cap ${max_budget:.2f}"
                            )
                        resp = _place_buy(shares)
                    else:
                        raise
                else:
                    raise

        order_id = resp.get("orderID", "") if isinstance(resp, dict) else str(resp)

        # Option C: place GTC sell at TP price immediately after buy (BTC5M only).
        # Only for BTC5M — other strategies use oracle/TP flow in position_manager.
        # Guard: only place TP if buy actually succeeded (has a real orderID).
        tp_order_id = ""
        tp_msg = ""
        if order.tag == "BTC5M-STRAT" and order_id:
            try:
                import time as _time
                _time.sleep(float(os.getenv("TP_SETTLE_DELAY_SEC", "4")))

                # Derive actual fill price from buy response: fill = makingAmount / takingAmount
                # (makingAmount = USDC spent, takingAmount = shares received).
                # If buy landed as GTC "live" (not immediately matched), poll until filled.
                fill_price = limit_price  # last resort fallback
                try:
                    _making = float(resp.get("makingAmount") or 0) if isinstance(resp, dict) else 0
                    _taking = float(resp.get("takingAmount") or 0) if isinstance(resp, dict) else 0
                    if _making > 0 and _taking > 0:
                        fill_price = round(_making / _taking, 4)
                    else:
                        # GTC not immediately matched — poll until filled or 60s timeout
                        _poll_deadline = _time.time() + 60
                        _poll_interval = 3
                        while _time.time() < _poll_deadline:
                            order_status = client.get_order(order_id)
                            _st = (order_status.get("status", "") if isinstance(order_status, dict)
                                   else getattr(order_status, "status", "")).upper()
                            _avg = 0.0
                            if isinstance(order_status, dict):
                                _avg = float(order_status.get("avgPrice") or order_status.get("average_price") or 0)
                            elif hasattr(order_status, "avgPrice") and order_status.avgPrice:
                                _avg = float(order_status.avgPrice)
                            if _avg > 0:
                                fill_price = _avg
                                break
                            if _st in ("MATCHED", "FILLED", "CANCELLED", "CANCELED"):
                                break
                            _time.sleep(_poll_interval)
                except Exception:
                    pass  # keep fill_price = limit_price

                BTC5M_TP = float(os.getenv("BTC5M_TAKE_PROFIT", "0.20"))  # flat 20%
                if BTC5M_TP <= 0:
                    raise ValueError("TP disabled (BTC5M_TAKE_PROFIT=0) — hold to resolution")
                tp_raw   = fill_price * (1.0 + BTC5M_TP)
                tp_price_sell = round(_math.ceil(tp_raw / tick) * tick, 2)
                tp_price_sell = min(tp_price_sell, round(1.0 - tick, 2))
                tp_resp  = client.create_and_post_order(
                    OrderArgsV2(
                        token_id=order.token_id,
                        price=tp_price_sell,
                        size=shares,
                        side=Side.SELL,
                    ),
                    options=PartialCreateOrderOptions(tick_size=tick_size),
                    order_type=OrderType.GTC,
                )
                tp_order_id = tp_resp.get("orderID", "") if isinstance(tp_resp, dict) else str(tp_resp)
                tp_msg = f" | TP_SELL={tp_order_id[:12]} @{tp_price_sell:.2f}"
            except Exception as tp_err:
                tp_msg = f" | TP_SELL_SKIP={tp_err}"

        result = TradeResult(
            success=True,
            order_id=order_id or "submitted",
            message=f"[LIVE] Order placed: {resp}{tp_msg}",
            order=order,
            tp_order_id=tp_order_id,
        )
    except Exception as e:
        result = TradeResult(
            success=False,
            order_id="",
            message=f"[LIVE ERROR] {e}",
            order=order,
        )

    _log_trade(result)
    return result


def check_slippage(token_id: str, side: str, amount_usdc: float) -> float | None:
    """
    Query the Polymarket order book for the specific token_id.
    Simulates buying amount_usdc from the asks.
    Returns the volume-weighted average execution price.
    Returns None if there is not enough liquidity or in mock test environments.
    """
    if not token_id or token_id == "mock_token_id":
        return None

    try:
        client = _get_clob_client()
        if client is None:
            return None

        ob   = client.get_order_book(token_id)
        if hasattr(ob, "bids"):
            asks = [{"price": str(a.price), "size": str(a.size)} for a in (ob.asks or [])]
            bids = [{"price": str(b.price), "size": str(b.size)} for b in (ob.bids or [])]
        else:
            asks = ob.get("asks", []) if isinstance(ob, dict) else []
            bids = ob.get("bids", []) if isinstance(ob, dict) else []

        asks.sort(key=lambda x: float(x.get("price", "1.0")))
        bids.sort(key=lambda x: float(x.get("price", "0.0")), reverse=True)

        MAX_SPREAD = float(os.getenv("MAX_SPREAD", "0.10"))
        if asks and bids:
            best_ask = float(asks[0].get("price", "1.0"))
            best_bid = float(bids[0].get("price", "0.0"))
            spread   = best_ask - best_bid
            if spread > MAX_SPREAD:
                print(f"  [ADV-SELECT] Spread {spread:.3f} > {MAX_SPREAD:.2f} — skipping")
                return None

        total_cost = 0.0
        shares_bought = 0.0
        remaining_usdc = amount_usdc

        for ask in asks:
            price = float(ask.get("price", "1.0"))
            size = float(ask.get("size", "0.0"))
            available_usdc_at_level = size * price

            if remaining_usdc <= available_usdc_at_level:
                shares = remaining_usdc / price
                shares_bought += shares
                total_cost += remaining_usdc
                remaining_usdc = 0.0
                break
            else:
                shares_bought += size
                total_cost += available_usdc_at_level
                remaining_usdc -= available_usdc_at_level

        if remaining_usdc > 0.01 or shares_bought == 0:
            return None
        
        avg_price = total_cost / shares_bought
        return avg_price

    except Exception as e:
        print(f"  [SLIPPAGE ERROR] Could not fetch order book: {e}")
        return None


def execute(order: TradeOrder) -> TradeResult:
    """Route to paper or live execution based on LIVE_TRADING env var."""
    if not LIVE_TRADING:
        return _paper_trade(order)
    else:
        print(f"[LIVE TRADE] {order.side} ${order.amount_usdc:.2f} on [{order.market_question[:50]}]")
        return _live_trade(order)
