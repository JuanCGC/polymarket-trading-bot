"""
Run once to derive CLOB L2 API credentials from wallet private key.
Output: key, secret, passphrase → paste into .env
"""
from py_clob_client_v2 import ClobClient

PRIVATE_KEY = input("Paste wallet private key (not stored): ").strip()
FUNDER = input("Paste proxy/deposit wallet address (0x3B02b9...): ").strip()

client = ClobClient(
    host="https://clob.polymarket.com",
    key=PRIVATE_KEY,
    chain_id=137,
    funder=FUNDER,
    signature_type=3,
)

try:
    creds = client.derive_api_key()
    print("\n=== DERIVED (existing keys) ===")
except Exception as e1:
    print(f"derive failed: {e1}, trying create...")
    try:
        creds = client.create_api_key()
        print("\n=== CREATED (new keys) ===")
    except Exception as e2:
        print(f"create also failed: {e2}")
        exit(1)

print(f"POLYMARKET_API_KEY={creds.api_key}")
print(f"POLYMARKET_API_SECRET={creds.api_secret}")
print(f"POLYMARKET_API_PASSPHRASE={creds.api_passphrase}")
print("===============================")
