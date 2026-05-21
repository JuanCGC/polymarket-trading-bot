"""Test Polymarket CLOB connection with .env credentials."""
from dotenv import load_dotenv
import os
from py_clob_client.client import ClobClient
from py_clob_client.clob_types import ApiCreds

load_dotenv()

client = ClobClient(
    host="https://clob.polymarket.com",
    key=os.getenv("POLYMARKET_PRIVATE_KEY"),
    chain_id=137,
    creds=ApiCreds(
        api_key=os.getenv("POLYMARKET_API_KEY"),
        api_secret=os.getenv("POLYMARKET_API_SECRET"),
        api_passphrase=os.getenv("POLYMARKET_API_PASSPHRASE"),
    )
)

try:
    ok = client.get_ok()
    print(f"Connection: {ok}")
    markets = client.get_markets()
    count = len(markets.get("data", markets)) if isinstance(markets, dict) else len(markets)
    print(f"Markets fetched: {count} items")
    print("SUCCESS — credentials valid")
except Exception as e:
    print(f"ERROR: {e}")
