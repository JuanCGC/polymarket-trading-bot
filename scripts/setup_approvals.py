"""
One-time setup: approve USDC for Polymarket CTF Exchange v2 contracts.
Run once after getting POL for gas.
"""
import os
from dotenv import load_dotenv
from web3 import Web3

load_dotenv()

POLYGON_RPC = "https://polygon.drpc.org"
PRIVATE_KEY = os.getenv("POLYMARKET_PRIVATE_KEY")

# Polymarket v2 contracts (from get_balance_allowance response)
EXCHANGE_V2      = "0xE111180000d2663C0091e4f400237545B87B996B"
NEG_RISK_ADAPTER = "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296"
NEG_RISK_EX_V2   = "0xe2222d279d744050d28e00520010520000310F59"

# USDC on Polygon (native)
USDC = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
# USDC.e (bridged)
USDC_E = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"

ERC20_ABI = [
    {"name": "approve", "type": "function", "inputs": [
        {"name": "spender", "type": "address"},
        {"name": "amount", "type": "uint256"}
    ], "outputs": [{"type": "bool"}], "stateMutability": "nonpayable"},
    {"name": "allowance", "type": "function", "inputs": [
        {"name": "owner", "type": "address"},
        {"name": "spender", "type": "address"}
    ], "outputs": [{"type": "uint256"}], "stateMutability": "view"},
]

MAX_UINT = 2**256 - 1

w3 = Web3(Web3.HTTPProvider(POLYGON_RPC))
account = w3.eth.account.from_key(PRIVATE_KEY)
wallet = account.address
print(f"Wallet: {wallet}")
print(f"POL balance: {w3.from_wei(w3.eth.get_balance(wallet), 'ether'):.4f} POL")

spenders = [
    ("Exchange v2",       EXCHANGE_V2),
    ("NegRisk Adapter",   NEG_RISK_ADAPTER),
    ("NegRisk Exchange",  NEG_RISK_EX_V2),
]

for token_name, token_addr in [("native USDC", USDC), ("USDC.e", USDC_E)]:
    contract = w3.eth.contract(address=Web3.to_checksum_address(token_addr), abi=ERC20_ABI)
    for spender_name, spender in spenders:
        try:
            current = contract.functions.allowance(wallet, Web3.to_checksum_address(spender)).call()
            if current > 10**18:
                print(f"[SKIP] {token_name} → {spender_name}: already approved")
                continue

            print(f"Approving {token_name} → {spender_name}...")
            nonce = w3.eth.get_transaction_count(wallet)
            tx = contract.functions.approve(
                Web3.to_checksum_address(spender), MAX_UINT
            ).build_transaction({
                "from": wallet,
                "nonce": nonce,
                "gas": 100000,
                "gasPrice": w3.eth.gas_price,
            })
            signed = w3.eth.account.sign_transaction(tx, PRIVATE_KEY)
            tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)
            status = "OK" if receipt.status == 1 else "FAILED"
            print(f"  {status} tx: {tx_hash.hex()}")
        except Exception as e:
            print(f"  Error {token_name} → {spender_name}: {e}")

print("\nDone. Restart the bot.")
