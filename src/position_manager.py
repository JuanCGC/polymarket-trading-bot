import json
import logging
import os
import threading
import time
import requests
from datetime import datetime
from dotenv import load_dotenv

logging.getLogger("py_clob_client_v2.http_helpers.helpers").setLevel(logging.CRITICAL)

load_dotenv()

try:
    from wallet_tracker import record_market_resolution as _record_wallet_resolution
except Exception:
    def _record_wallet_resolution(cid, idx): pass

POSITIONS_FILE  = "logs/positions.json"
LOG_FILE        = "logs/trades.jsonl"
ORACLE_STATUS_FILE = "logs/oracle_status.json"
LIVE_TRADING = os.getenv("LIVE_TRADING", "false").lower() == "true"

_positions_lock = threading.Lock()  # guards all positions.json read-modify-write ops

TAKE_PROFIT_PCT = float(os.getenv("TAKE_PROFIT_PCT", "0.20"))  # +20% default
STOP_LOSS_PCT   = float(os.getenv("STOP_LOSS_PCT", "0.15"))  # -15% default

_clob_client = None

def _get_clob_client():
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
        ) if api_key and LIVE_TRADING else None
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
        print(f"  [POSITION MANAGER] ClobClient v2 init failed: {e}")
        _clob_client = None
    return _clob_client

def load_positions() -> list[dict]:
    if os.path.exists(POSITIONS_FILE):
        try:
            with open(POSITIONS_FILE, "r") as f:
                return json.load(f)
        except:
            pass
    return []

def save_positions(positions: list[dict]):
    """Atomic write: tmp file + os.replace prevents partial/corrupted reads."""
    os.makedirs("logs", exist_ok=True)
    tmp = POSITIONS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(positions, f, indent=2)
    os.replace(tmp, POSITIONS_FILE)

def record_buy(token_id: str, market_question: str, side: str, amount_usdc: float, buy_price: float,
               condition_id: str = "", tag: str = "", btc_price_entry: float = 0.0,
               btc_target: float = 0.0, gap: float = 0.0, tp_order_id: str = "",
               end_ts: float = 0.0):
    if token_id == "mock_token_id":
        return
    effective_token_id = token_id or condition_id
    if not effective_token_id:
        return

    with _positions_lock:
        positions = load_positions()
        shares = amount_usdc / buy_price if buy_price > 0 else 0

        _tp_pct   = float(os.getenv("BTC5M_TAKE_PROFIT", "0.30"))
        _tp_price = round(buy_price * (1.0 + _tp_pct), 4) if tag == "BTC5M-STRAT" else 0.0
        positions.append({
            "id":        f"POS-{int(time.time())}",
            "token_id":  effective_token_id,
            "market":    market_question,
            "side":      side,
            "usdc":      amount_usdc,
            "shares":    shares,
            "buy_price": buy_price,
            "timestamp": datetime.now().isoformat(),
            "tag":             tag,
            "btc_price_entry": round(btc_price_entry, 2),
            "btc_target":      round(btc_target, 2),
            "condition_id":    condition_id,
            "gap":             round(gap, 4),
            "tp_order_id":     tp_order_id,
            "tp_price":        _tp_price,
            "end_ts":          end_ts,
        })
        save_positions(positions)

def _cancel_order(client, order_id: str):
    """Cancel a CLOB order by ID. cancel_order() expects OrderPayload(orderID=...)."""
    try:
        from py_clob_client_v2.clob_types import OrderPayload
        client.cancel_order(OrderPayload(orderID=order_id))
    except Exception:
        pass


def _check_resolved(token_id: str, pos: dict) -> dict | None:
    """
    Query CLOB API to detect if market resolved.
    Uses tokens[x].winner field — reliable for both YES/NO and Up/Down markets.
    Returns {pnl_usdc, reason} or None if not resolved yet.
    """
    try:
        cond_id = pos.get("condition_id", "")
        if not cond_id:
            return None   # no condition_id → cannot check

        r = requests.get(
            f"https://clob.polymarket.com/markets/{cond_id}",
            timeout=5,
        )
        data = r.json()

        # Market still open if accepting orders or not closed
        if data.get("accepting_orders") or not data.get("closed"):
            return None

        tokens = data.get("tokens") or []
        if not tokens:
            return None

        # tokens[0] = UP/YES outcome, tokens[1] = DOWN/NO outcome
        # winner field becomes True once Chainlink oracle settles
        up_wins = tokens[0].get("winner", False)
        dn_wins = tokens[1].get("winner", False) if len(tokens) > 1 else False

        if not up_wins and not dn_wins:
            return None   # neither winner set yet — still pending

        yes_resolve = 1.0 if up_wins else 0.0
        shares      = pos.get("shares", 0.0)
        side        = pos.get("side", "YES")
        payout_per_share = yes_resolve if side == "YES" else (1.0 - yes_resolve)
        revenue  = shares * payout_per_share
        pnl_usdc = revenue - pos.get("usdc", 0.0)
        winner   = "UP/YES" if up_wins else "DOWN/NO"
        winner_outcome_index = 0 if up_wins else 1
        return {"pnl_usdc": round(pnl_usdc, 4), "reason": f"MARKET RESOLVED ({winner} wins)",
                "winner_outcome_index": winner_outcome_index}
    except Exception:
        return None


def _write_oracle_status(positions_open: int, resolved: list[dict]):
    try:
        os.makedirs("logs", exist_ok=True)
        data = {
            "last_check":         datetime.now().isoformat(),
            "positions_open":     positions_open,
            "resolved_this_scan": len(resolved),
            "resolved_markets":   [c.get("market", "")[:45] for c in resolved],
            "next_check_sec":     15,
        }
        tmp = ORACLE_STATUS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, ORACLE_STATUS_FILE)
    except Exception:
        pass


def scan_positions() -> list[dict]:
    """
    Scans all open positions and executes TP/SL if conditions are met.
    Returns list of closed position summaries: {"usdc_committed", "pnl_usdc"}.
    Runs in a thread pool (via run_in_executor) — _positions_lock guards against
    concurrent record_buy() calls corrupting positions.json.
    """
    with _positions_lock:
        positions = load_positions()
    if not positions:
        _write_oracle_status(0, [])
        return []

    client = _get_clob_client()
    if client is None:
        _write_oracle_status(len(positions), [])
        return []

    remaining_positions = []
    closed = []

    for pos in positions:
        token_id  = pos.get("token_id")
        buy_price = pos.get("buy_price", 1.0)
        shares    = pos.get("shares", 0.0)

        try:
            try:
                ob = client.get_order_book(token_id)
            except Exception as ob_err:
                err_str = str(ob_err).lower()
                if "404" in err_str or "no orderbook" in err_str:
                    # Check if TP sell order filled before market closed (BTC5M only)
                    _tp_oid = pos.get("tp_order_id", "")
                    if _tp_oid and LIVE_TRADING:
                        try:
                            _tp_ord = client.get_order(_tp_oid)
                            _tp_st  = (_tp_ord.get("status", "") if isinstance(_tp_ord, dict)
                                       else getattr(_tp_ord, "status", ""))
                            if _tp_st in ("MATCHED", "FILLED"):
                                _buy_p   = pos.get("buy_price", 1.0)
                                _tp_p    = float(_tp_ord.get("price", _buy_p) if isinstance(_tp_ord, dict)
                                                 else getattr(_tp_ord, "price", _buy_p))
                                _shares  = pos.get("shares", 0.0)
                                pnl_usdc = round(_shares * _tp_p - pos["usdc"], 4)
                                reason   = f"TAKE PROFIT FILLED ({_buy_p:.2f} → {_tp_p:.2f})"
                                print(f"\r{' '*120}\r\n[TP EXIT] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f} USDC")
                                with open(LOG_FILE, "a") as f:
                                    f.write(json.dumps({
                                        "time": datetime.now().isoformat(), "success": True,
                                        "order_id": _tp_oid + "-FILLED",
                                        "message": f"[TP FILLED] {reason}", "order": pos,
                                        "reason": reason, "pnl_usdc": pnl_usdc,
                                    }) + "\n")
                                closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                               "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                               "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                               "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                               "btc_target": pos.get("btc_target", 0.0),
                                               "condition_id": pos.get("condition_id", ""),
                                               "reason": reason})
                                continue
                        except Exception:
                            pass
                    # Fall back to oracle resolved check
                    resolved = _check_resolved(token_id, pos)
                    if resolved:
                        pnl_usdc = resolved["pnl_usdc"]
                        reason   = resolved["reason"]
                        if _tp_oid and LIVE_TRADING:
                            try:
                                _cancel_order(client, _tp_oid)
                            except Exception:
                                pass
                        _record_wallet_resolution(pos.get("condition_id", ""), resolved.get("winner_outcome_index", 0))
                        print(f"\r{' '*120}\r\n[POSITION EXIT] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f} USDC")
                        with open(LOG_FILE, "a") as f:
                            f.write(json.dumps({
                                "time":     datetime.now().isoformat(),
                                "success":  True,
                                "order_id": pos["id"] + "-RESOLVED",
                                "message":  f"[RESOLVED] {reason}",
                                "order":    pos,
                                "reason":   reason,
                                "pnl_usdc": pnl_usdc,
                            }) + "\n")
                        closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                       "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                       "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                       "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                       "btc_target": pos.get("btc_target", 0.0),
                                       "condition_id": pos.get("condition_id", ""),
                                       "reason": reason})
                    else:
                        remaining_positions.append(pos)
                    continue
                raise   # re-raise non-404 errors to outer except

            if hasattr(ob, "bids"):
                bids = [{"price": str(b.price), "size": str(b.size)} for b in (ob.bids or [])]
            else:
                bids = ob.get("bids", []) if isinstance(ob, dict) else []
            bids.sort(key=lambda x: float(x.get("price", "0.0")), reverse=True)

            # No bids at all — market may have resolved
            if not bids:
                resolved = _check_resolved(token_id, pos)
                if resolved:
                    pnl_usdc = resolved["pnl_usdc"]
                    reason   = resolved["reason"]
                    _record_wallet_resolution(pos.get("condition_id", ""), resolved.get("winner_outcome_index", 0))
                    print(f"\r{' '*120}\r\n[POSITION EXIT] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f} USDC")
                    with open(LOG_FILE, "a") as f:
                        f.write(json.dumps({
                            "time":     datetime.now().isoformat(),
                            "success":  True,
                            "order_id": pos["id"] + "-RESOLVED",
                            "message":  f"[RESOLVED] {reason}",
                            "order":    pos,
                            "reason":   reason,
                            "pnl_usdc": pnl_usdc,
                        }) + "\n")
                    closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                   "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                   "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                   "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                   "btc_target": pos.get("btc_target", 0.0),
                                   "condition_id": pos.get("condition_id", ""),
                                   "reason": reason})
                else:
                    remaining_positions.append(pos)
                continue

            shares_to_sell = shares
            total_revenue  = 0.0
            for bid in bids:
                price = float(bid.get("price", "0.0"))
                size  = float(bid.get("size", "0.0"))
                if shares_to_sell <= size:
                    total_revenue  += shares_to_sell * price
                    shares_to_sell  = 0.0
                    break
                else:
                    total_revenue  += size * price
                    shares_to_sell -= size

            if shares_to_sell > 0.01:
                remaining_positions.append(pos)
                continue

            vwap    = total_revenue / shares
            pnl_pct = (vwap - buy_price) / buy_price

            # 5-min positions: check TP fill first, then oracle resolution.
            if pos.get("tag") == "BTC5M-STRAT":
                tp_order_id = pos.get("tp_order_id", "")

                # Paper mode TP simulation: check if CLOB best bid hit tp_price
                if not LIVE_TRADING:
                    tp_target = pos.get("tp_price", 0.0)
                    if tp_target > 0:
                        try:
                            r = requests.get(
                                "https://clob.polymarket.com/book",
                                params={"token_id": token_id}, timeout=3,
                            )
                            if r.ok:
                                bids = r.json().get("bids", [])
                                best_bid = max((float(b["price"]) for b in bids), default=0.0)
                                if best_bid >= tp_target:
                                    pnl_usdc = round(shares * tp_target - pos["usdc"], 4)
                                    reason   = f"PAPER TP HIT ({buy_price:.2f} → {tp_target:.2f})"
                                    print(f"\r{' '*120}\r\n[PAPER TP] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f} USDC")
                                    with open(LOG_FILE, "a") as f:
                                        f.write(json.dumps({
                                            "time": datetime.now().isoformat(), "success": True,
                                            "order_id": f"PAPER-TP-{int(time.time())}",
                                            "message": f"[PAPER TP] {reason}",
                                            "order": pos, "reason": reason, "pnl_usdc": pnl_usdc,
                                        }) + "\n")
                                    closed.append({
                                        "usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                        "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                        "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                        "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                        "btc_target": pos.get("btc_target", 0.0),
                                        "condition_id": pos.get("condition_id", ""),
                                        "reason": reason,
                                    })
                                    continue
                        except Exception:
                            pass

                # Check if GTC sell (TP) filled before oracle settled
                if tp_order_id and LIVE_TRADING:
                    try:
                        tp_order = client.get_order(tp_order_id)
                        tp_status = (tp_order.get("status", "") if isinstance(tp_order, dict)
                                     else getattr(tp_order, "status", ""))
                        if tp_status in ("MATCHED", "MINED", "CONFIRMED", "matched", "FILLED"):
                            tp_price_val = float(tp_order.get("price", buy_price) if isinstance(tp_order, dict)
                                                 else getattr(tp_order, "price", buy_price))
                            tp_revenue   = shares * tp_price_val
                            pnl_usdc     = round(tp_revenue - pos["usdc"], 4)
                            reason       = f"TAKE PROFIT FILLED ({buy_price:.2f} → {tp_price_val:.2f})"
                            print(f"\r{' '*120}\r\n[TP EXIT] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f} USDC")
                            with open(LOG_FILE, "a") as f:
                                f.write(json.dumps({
                                    "time":     datetime.now().isoformat(),
                                    "success":  True,
                                    "order_id": tp_order_id + "-FILLED",
                                    "message":  f"[TP FILLED] {reason}",
                                    "order":    pos,
                                    "reason":   reason,
                                    "pnl_usdc": pnl_usdc,
                                }) + "\n")
                            closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                           "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                           "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                           "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                           "btc_target": pos.get("btc_target", 0.0),
                                           "condition_id": pos.get("condition_id", ""),
                                           "reason": reason})
                            continue
                    except Exception:
                        pass

                # Check oracle resolution
                resolved = _check_resolved(token_id, pos)
                if resolved:
                    pnl_usdc = resolved["pnl_usdc"]
                    reason   = resolved["reason"]
                    # Cancel open TP sell order (market resolved before TP hit)
                    if tp_order_id and LIVE_TRADING:
                        try:
                            _cancel_order(client, tp_order_id)
                        except Exception:
                            pass
                    _record_wallet_resolution(pos.get("condition_id", ""), resolved.get("winner_outcome_index", 0))
                    print(f"\r{' '*120}\r\n[POSITION EXIT] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f} USDC")
                    with open(LOG_FILE, "a") as f:
                        f.write(json.dumps({
                            "time":     datetime.now().isoformat(),
                            "success":  True,
                            "order_id": pos["id"] + "-RESOLVED",
                            "message":  f"[RESOLVED] {reason}",
                            "order":    pos,
                            "reason":   reason,
                            "pnl_usdc": pnl_usdc,
                        }) + "\n")
                    closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                   "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                   "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                   "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                   "btc_target": pos.get("btc_target", 0.0),
                                   "condition_id": pos.get("condition_id", ""),
                                   "reason": reason})
                    continue

                # Market still open — track current price. SL disabled: BTC5M is a binary
                # option (resolves 0 or 1 via oracle). Mid-market CLOB bids are noisy near
                # close; SL on thin book caused premature exits on winning positions.
                BTC5M_TP  = float(os.getenv("BTC5M_TAKE_PROFIT", "0.35"))
                tp_target = buy_price * (1.0 + BTC5M_TP)
                tp_status_str = f"TP_ORDER={tp_order_id[:8]}" if tp_order_id else "no_tp_order"
                if vwap >= tp_target:
                    if not tp_order_id:
                        # No GTC on book (placement failed or paper trade) — execute IOC sell now
                        reason = f"TP HIT NO-GTC ({pnl_pct:.2%}) — {vwap:.2f} >= {tp_target:.2f}"
                        if LIVE_TRADING:
                            if pos.get("tp_ioc_failed"):
                                # IOC exhausted — wait for oracle resolution, suppress repeat log
                                _end_ts = pos.get("end_ts", 0)
                                _now_ts = time.time()
                                if _end_ts and _now_ts > _end_ts + 30:
                                    # Market past end_ts + 30s grace → force-close as win
                                    pnl_usdc = round(shares * vwap - pos["usdc"], 4)
                                    reason   = f"MARKET RESOLVED (post-endts oracle, vwap={vwap:.2f})"
                                    print(f"\r{' '*120}\r\n[TP FORCE-CLOSE] {reason} | {pos['market'][:40]} | PnL: {pnl_usdc:+.2f}")
                                    with open(LOG_FILE, "a") as f:
                                        f.write(json.dumps({
                                            "time": datetime.now().isoformat(), "success": True,
                                            "order_id": pos["id"] + "-FORCE-CLOSE",
                                            "message": reason, "order": pos,
                                            "reason": reason, "pnl_usdc": pnl_usdc,
                                        }) + "\n")
                                    closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                                   "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                                   "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                                   "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                                   "btc_target": pos.get("btc_target", 0.0),
                                                   "condition_id": pos.get("condition_id", ""),
                                                   "reason": reason})
                                    continue
                                # Still within window — wait silently for oracle
                                pos["current_price"] = vwap
                                pos["pnl_pct"]       = pnl_pct
                                remaining_positions.append(pos)
                                continue
                            print(f"\r{' '*120}\r\n[TP TRIGGER] {reason} | {pos['market'][:40]}")
                            from py_clob_client_v2 import MarketOrderArgsV2, OrderType, Side
                            try:
                                resp = client.create_and_post_market_order(
                                    MarketOrderArgsV2(token_id=token_id, amount=shares, side=Side.SELL),
                                    order_type=OrderType.FAK,
                                )
                                msg = f"[TP IOC SELL] {resp}"
                            except Exception as _e:
                                _e_str = str(_e).lower()
                                msg = f"[TP IOC ERROR] {_e}"
                                print(f"  {msg}")
                                if "balance" in _e_str or "allowance" in _e_str:
                                    # Balance mismatch: use actual wallet balance if available
                                    import re as _re2
                                    _bal_m2 = _re2.search(r'balance:\s*(\d+)', str(_e))
                                    if _bal_m2:
                                        _actual2 = float(_bal_m2.group(1)) / 1e6
                                        if _actual2 > 0:
                                            shares = round(_actual2, 6)
                                    # Tokens not settled yet — retry after delay (max 3 attempts)
                                    _tp_retries = pos.get("tp_ioc_retries", 0)
                                    if _tp_retries < 3:
                                        pos["tp_ioc_retries"] = _tp_retries + 1
                                        time.sleep(5)
                                        try:
                                            resp = client.create_and_post_market_order(
                                                MarketOrderArgsV2(token_id=token_id, amount=shares, side=Side.SELL),
                                                order_type=OrderType.FAK,
                                            )
                                            msg = f"[TP IOC SELL RETRY] {resp}"
                                            print(f"  {msg}")
                                            pnl_usdc = total_revenue - pos["usdc"]
                                            print(f"  [TP EXIT RETRY] PnL: {pnl_usdc:+.2f} USDC")
                                            with open(LOG_FILE, "a") as f:
                                                f.write(json.dumps({
                                                    "time": datetime.now().isoformat(), "success": True,
                                                    "order_id": pos["id"] + "-TP-IOC-RETRY",
                                                    "message": msg, "order": pos,
                                                    "reason": reason, "pnl_usdc": pnl_usdc,
                                                }) + "\n")
                                            closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                                           "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                                           "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                                           "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                                           "btc_target": pos.get("btc_target", 0.0),
                                                           "condition_id": pos.get("condition_id", ""),
                                                           "reason": reason})
                                            continue
                                        except Exception:
                                            pass
                                    else:
                                        pos["tp_ioc_failed"] = True  # exhausted retries
                                pos["current_price"] = vwap
                                pos["pnl_pct"]       = pnl_pct
                                remaining_positions.append(pos)
                                continue
                        else:
                            print(f"\r{' '*120}\r\n[TP TRIGGER] {reason} | {pos['market'][:40]}")
                            msg = f"[PAPER TP IOC] Sold {shares:.2f} shares at {vwap:.4f}"
                        pnl_usdc = total_revenue - pos["usdc"]
                        print(f"  [TP EXIT] PnL: {pnl_usdc:+.2f} USDC")
                        with open(LOG_FILE, "a") as f:
                            f.write(json.dumps({
                                "time": datetime.now().isoformat(), "success": True,
                                "order_id": pos["id"] + "-TP-IOC",
                                "message": msg, "order": pos,
                                "reason": reason, "pnl_usdc": pnl_usdc,
                            }) + "\n")
                        closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                       "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                       "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                       "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                       "btc_target": pos.get("btc_target", 0.0),
                                       "condition_id": pos.get("condition_id", ""),
                                       "reason": reason})
                        continue
                    # GTC is on book — alert only, let GTC fill naturally
                    alert = f"BTC5M approaching TP ({vwap:.2f} >= {tp_target:.2f}) | {tp_status_str}"
                    if pos.get("tp_alert") != alert:
                        print(f"\r{' '*120}\r\n[TP NEAR] {alert} | {pos['market'][:40]}")
                        pos["tp_alert"] = alert
                    pos["current_price"] = vwap
                    pos["pnl_pct"]       = pnl_pct
                    remaining_positions.append(pos)
                    continue

                # Dynamic closing-window SL: no SL mid-position; threshold tightens
                # linearly as resolution approaches. At window start it tolerates big
                # swings; near resolution recovery is impossible so threshold tightens.
                #
                #   60s before end: SL at -35%  (only catastrophic losses)
                #   30s before end: SL at -25%
                #    0s before end: SL at -15%  (any real loss)
                #
                # Env vars:
                #   5MIN_DSL_WINDOW  — seconds before end when SL activates (default 60)
                #   5MIN_DSL_FAR     — SL threshold at window start (default 0.35)
                #   5MIN_DSL_NEAR    — SL threshold at resolution edge (default 0.15)
                _dsl_window = float(os.getenv("5MIN_DSL_WINDOW", "60"))
                _dsl_far    = float(os.getenv("5MIN_DSL_FAR",    "0.35"))
                _dsl_near   = float(os.getenv("5MIN_DSL_NEAR",   "0.15"))
                _pos_end_ts   = pos.get("end_ts", 0.0)
                _secs_to_end  = max(0.0, _pos_end_ts - time.time()) if _pos_end_ts > 0 else 999.0
                _in_dsl_zone  = _secs_to_end < _dsl_window
                if _in_dsl_zone:
                    _t            = _secs_to_end / _dsl_window          # 0=at end, 1=at zone start
                    _dsl_threshold = _dsl_near + _t * (_dsl_far - _dsl_near)
                    _dsl_triggered = vwap < buy_price * (1.0 - _dsl_threshold)
                else:
                    _dsl_triggered = False
                    _dsl_threshold = _dsl_far
                if _dsl_triggered:
                    reason = (f"DYNAMIC SL ({pnl_pct:.2%}) — "
                              f"bid {vwap:.2f} < {buy_price*(1-_dsl_threshold):.2f} "
                              f"threshold={_dsl_threshold:.0%} "
                              f"with {_secs_to_end:.0f}s left")
                    print(f"\r{' '*120}\r\n[DYNAMIC SL] {reason} | {pos['market'][:40]}")
                    tp_order_id = pos.get("tp_order_id", "")
                    if tp_order_id and LIVE_TRADING:
                        _cancel_order(client, tp_order_id)
                    if LIVE_TRADING:
                        from py_clob_client_v2 import MarketOrderArgsV2, OrderType, Side
                        _sell_ok = False
                        for _attempt in range(3):
                            try:
                                resp = client.create_and_post_market_order(
                                    MarketOrderArgsV2(token_id=token_id, amount=shares, side=Side.SELL),
                                    order_type=OrderType.FAK,
                                )
                                _sell_ok = True
                                break
                            except Exception as _se:
                                import re as _re
                                _bm = _re.search(r'balance:\s*(\d+)', str(_se))
                                if _bm and _attempt < 2:
                                    shares = round(float(_bm.group(1)) / 1e6, 6)
                                else:
                                    break
                        if not _sell_ok:
                            pos["current_price"] = vwap
                            pos["pnl_pct"]       = pnl_pct
                            remaining_positions.append(pos)
                            continue
                    pnl_usdc = total_revenue - pos["usdc"]
                    print(f"  [DYNAMIC SL EXIT] PnL: {pnl_usdc:+.2f} USDC")
                    with open(LOG_FILE, "a") as f:
                        f.write(json.dumps({
                            "time": datetime.now().isoformat(), "success": True,
                            "order_id": pos["id"] + "-DYNAMICSL",
                            "message": f"[DYNAMIC SL] {reason}", "order": pos,
                            "reason": reason, "pnl_usdc": pnl_usdc,
                        }) + "\n")
                    closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                   "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                   "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                   "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                   "btc_target": pos.get("btc_target", 0.0),
                                   "condition_id": pos.get("condition_id", ""),
                                   "reason": reason})
                    continue

                # SL disabled — one trade per window, let market resolve naturally.
                # TP GTC sell handles upside; position expires at window close.
                if False:
                    reason = f"SL {'FLOOR' if _floor_hit else 'HIT'} ({pnl_pct:.2%}) — {vwap:.2f} <= {sl_target:.2f}"
                    print(f"\r{' '*120}\r\n[SL TRIGGER] {reason} | {pos['market'][:40]}")

                    # Cancel open TP sell order first
                    tp_order_id = pos.get("tp_order_id", "")
                    if tp_order_id and LIVE_TRADING:
                        try:
                            _cancel_order(client, tp_order_id)
                        except Exception:
                            pass

                    if LIVE_TRADING:
                        from py_clob_client_v2 import MarketOrderArgsV2, OrderType, Side
                        _sell_ok  = False
                        _sell_msg = ""
                        _cur_vwap = vwap
                        for _attempt in range(3):
                            try:
                                resp = client.create_and_post_market_order(
                                    MarketOrderArgsV2(token_id=token_id, amount=shares, side=Side.SELL),
                                    order_type=OrderType.FAK,
                                )
                                _sell_msg = f"[SL LIVE SELL] {resp}"
                                _sell_ok  = True
                                break
                            except Exception as _sell_err:
                                _err_s = str(_sell_err).lower()
                                # Balance mismatch: wallet has fewer tokens than recorded
                                # Extract actual balance and retry with that amount
                                import re as _re
                                _bal_m = _re.search(r'balance:\s*(\d+)', str(_sell_err))
                                if _bal_m and _attempt < 2:
                                    _actual = float(_bal_m.group(1)) / 1e6
                                    if _actual > 0:
                                        shares = round(_actual, 6)
                                        continue
                                _is_fak = any(k in _err_s for k in ("fak", "ioc", "fok",
                                                                      "fill or kill", "no liquidity",
                                                                      "insufficient", "not enough",
                                                                      "rejected", "canceled"))
                                if _is_fak and _attempt < 2:
                                    time.sleep(0.150)
                                    try:
                                        _ob2 = client.get_order_book(token_id)
                                        if hasattr(_ob2, "bids"):
                                            _b2 = sorted(_ob2.bids or [], key=lambda b: float(b.price), reverse=True)
                                            if _b2:
                                                _cur_vwap = float(_b2[0].price)
                                    except Exception:
                                        pass
                                else:
                                    _sell_msg = f"[SL SELL ERROR] {_sell_err}"
                                    print(f"  {_sell_msg}")
                                    break

                        if not _sell_ok:
                            pos["current_price"] = _cur_vwap
                            pos["pnl_pct"]       = pnl_pct
                            remaining_positions.append(pos)
                            continue
                        msg = _sell_msg
                    else:
                        msg = f"[PAPER SL SELL] Sold {shares:.2f} shares at {vwap:.4f}"

                    pnl_usdc = total_revenue - pos["usdc"]
                    print(f"  [SL EXIT] PnL: {pnl_usdc:+.2f} USDC")
                    with open(LOG_FILE, "a") as f:
                        f.write(json.dumps({
                            "time":     datetime.now().isoformat(),
                            "success":  True,
                            "order_id": pos["id"] + "-SL",
                            "message":  msg,
                            "order":    pos,
                            "reason":   reason,
                            "pnl_usdc": pnl_usdc,
                        }) + "\n")
                    closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                                   "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                                   "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                                   "btc_price_entry": pos.get("btc_price_entry", 0.0),
                                   "btc_target": pos.get("btc_target", 0.0),
                                   "condition_id": pos.get("condition_id", ""),
                                   "reason": reason})
                    continue

                pos["current_price"] = vwap
                pos["pnl_pct"]       = pnl_pct
                pos["sl_ticks"]      = 0  # price recovered, reset counter
                remaining_positions.append(pos)
                continue

            if pnl_pct >= TAKE_PROFIT_PCT:
                reason = f"TAKE PROFIT (+{pnl_pct:.2%})"
            elif pnl_pct <= -STOP_LOSS_PCT:
                reason = f"STOP LOSS ({pnl_pct:.2%})"
            else:
                pos["current_price"] = vwap
                pos["pnl_pct"]       = pnl_pct
                remaining_positions.append(pos)
                continue

            print(f"\r{' '*120}\r\n[POSITION EXIT] {reason} at {pos['market'][:40]}... (Buy: {buy_price:.4f} -> Sell: {vwap:.4f})")

            if LIVE_TRADING:
                # Retry FAK/IOC: if server cancels due to insufficient liquidity,
                # wait 150ms, re-query bid and retry (max 3 attempts).
                from py_clob_client_v2 import MarketOrderArgsV2, OrderType, Side
                _MAX_RETRIES = 3
                _sell_ok  = False
                _sell_msg = ""
                _cur_vwap = vwap
                for _attempt in range(_MAX_RETRIES):
                    try:
                        resp = client.create_and_post_market_order(
                            MarketOrderArgsV2(token_id=token_id, amount=shares, side=Side.SELL),
                            order_type=OrderType.FAK,
                        )
                        _sell_msg = f"[LIVE SELL] {resp}"
                        _sell_ok  = True
                        break
                    except Exception as _sell_err:
                        _err_s = str(_sell_err).lower()
                        _is_fak = any(k in _err_s for k in ("fak", "ioc", "fok",
                                                              "fill or kill", "no liquidity",
                                                              "insufficient", "not enough",
                                                              "rejected", "canceled"))
                        if _is_fak and _attempt < _MAX_RETRIES - 1:
                            print(f"  [SELL RETRY {_attempt+1}/{_MAX_RETRIES}] "
                                  f"FAK/IOC — no liquidity, retrying in 150ms...")
                            time.sleep(0.150)
                            # Re-query bid for updated price
                            try:
                                _ob2 = client.get_order_book(token_id)
                                if hasattr(_ob2, "bids"):
                                    _b2 = sorted(_ob2.bids or [], key=lambda b: float(b.price), reverse=True)
                                    if _b2:
                                        _cur_vwap = float(_b2[0].price)
                                else:
                                    _b2 = sorted(
                                        _ob2.get("bids", []) if isinstance(_ob2, dict) else [],
                                        key=lambda b: float(b.get("price", "0")), reverse=True,
                                    )
                                    if _b2:
                                        _cur_vwap = float(_b2[0].get("price", _cur_vwap))
                            except Exception:
                                pass
                        else:
                            _sell_msg = f"[LIVE SELL ERROR] {_sell_err}"
                            print(f"  {_sell_msg}")
                            break

                if not _sell_ok:
                    pos["current_price"] = _cur_vwap
                    pos["pnl_pct"]       = pnl_pct
                    remaining_positions.append(pos)
                    continue
                msg = _sell_msg
            else:
                msg = f"[PAPER SELL] Sold {shares:.2f} shares at {vwap:.4f} USDC"

            pnl_usdc = total_revenue - pos["usdc"]
            with open(LOG_FILE, "a") as f:
                f.write(json.dumps({
                    "time":     datetime.now().isoformat(),
                    "success":  True,
                    "order_id": pos["id"] + "-SELL",
                    "message":  msg,
                    "order":    pos,
                    "reason":   reason,
                    "pnl_usdc": pnl_usdc,
                }) + "\n")

            closed.append({"usdc_committed": pos["usdc"], "pnl_usdc": pnl_usdc,
                           "tag": pos.get("tag", ""), "market": pos.get("market", ""),
                           "side": pos.get("side", ""), "gap": pos.get("gap", 0.0),
                           "btc_price_entry": pos.get("btc_price_entry", 0.0),
                           "btc_target": pos.get("btc_target", 0.0),
                           "condition_id": pos.get("condition_id", ""),
                           "reason": reason})

        except Exception as e:
            print(f"  [POSITION ERROR] Error scanning {token_id}: {e}")
            remaining_positions.append(pos)

    with _positions_lock:
        # Re-read so any record_buy() additions during scan are preserved —
        # same race as backfill_position_targets: new positions added between
        # initial load (line 186) and this save would be silently dropped.
        current_after_scan = load_positions()
        scanned_ids = {p.get("id") for p in positions}
        new_since_scan = [p for p in current_after_scan if p.get("id") not in scanned_ids]
        save_positions(remaining_positions + new_since_scan)
    _write_oracle_status(len(remaining_positions), closed)
    return closed


def backfill_position_targets():
    """Fetch priceToBeat from Gamma API for open positions where btc_target == 0.

    Safe read-fetch-patch-write pattern:
      1. Read snapshot (no lock — dirty read ok for initial filter)
      2. Fetch missing targets from API (slow, outside lock)
      3. Re-read under lock, patch only matching ids, save
         This preserves any concurrent record_buy() additions.
    """
    with _positions_lock:
        snapshot = load_positions()

    targets: dict[str, float] = {}  # position id -> fetched price_to_beat
    for pos in snapshot:
        if pos.get("btc_target", 0.0) != 0.0:
            continue
        cond_id = pos.get("condition_id", "")
        if not cond_id:
            continue
        try:
            r = requests.get(
                f"https://gamma-api.polymarket.com/markets/{cond_id}",
                timeout=3,
            )
            data = r.json()
            if isinstance(data, list):
                data = data[0] if data else {}
            event_id = data.get("eventId") or data.get("event_id", "")
            price_to_beat = 0.0
            if event_id:
                re2 = requests.get(
                    f"https://gamma-api.polymarket.com/events/{event_id}",
                    timeout=3,
                )
                edata = re2.json()
                if isinstance(edata, list): edata = edata[0] if edata else {}
                meta = edata.get("eventMetadata") or {}
                price_to_beat = float(meta.get("priceToBeat") or 0.0)
            if price_to_beat > 0:
                targets[pos["id"]] = round(price_to_beat, 2)
        except Exception:
            continue

    if targets:
        with _positions_lock:
            # Re-read so record_buy() additions between step 1 and now are preserved
            current = load_positions()
            updated = 0
            for p in current:
                if p.get("btc_target", 0.0) == 0.0 and p.get("id") in targets:
                    p["btc_target"] = targets[p["id"]]
                    updated += 1
            if updated:
                save_positions(current)
                print(f"  [POSITIONS] Backfilled {updated} missing price targets")
