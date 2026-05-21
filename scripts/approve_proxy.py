"""Call proxy.execute() to approve USDC for Polymarket v2 exchanges."""
from web3 import Web3
from dotenv import load_dotenv
import os

load_dotenv()

w3 = Web3(Web3.HTTPProvider('https://polygon.drpc.org'))
key = os.getenv('POLYMARKET_PRIVATE_KEY')
account = w3.eth.account.from_key(key)
eoa   = account.address
proxy = Web3.to_checksum_address('0x3B02b9FDA56Dd6FE042966227F6E662f76908874')
USDC  = Web3.to_checksum_address('0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359')

EXCHANGE_V2      = Web3.to_checksum_address('0xE111180000d2663C0091e4f400237545B87B996B')
NEG_RISK_ADAPTER = Web3.to_checksum_address('0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296')
NEG_RISK_EX_V2   = Web3.to_checksum_address('0xe2222d279d744050d28e00520010520000310F59')

MAX_UINT = 2**256 - 1

# approve(address,uint256) calldata
def approve_data(spender):
    return (
        bytes.fromhex('095ea7b3') +
        Web3.to_bytes(hexstr=spender).rjust(32, b'\x00') +
        MAX_UINT.to_bytes(32, 'big')
    )

# execute(address,uint256,bytes) — EIP-7702 standard
EXECUTE_SIG = bytes.fromhex('b61d27f6')

def execute_calldata(target, data):
    from eth_abi import encode
    encoded = encode(['address', 'uint256', 'bytes'], [target, 0, data])
    return EXECUTE_SIG + encoded

print(f'EOA: {eoa}')
print(f'Proxy: {proxy}')

for name, spender in [('Exchange v2', EXCHANGE_V2), ('NegRisk Adapter', NEG_RISK_ADAPTER), ('NegRisk Exchange', NEG_RISK_EX_V2)]:
    print(f'\nApproving proxy USDC -> {name}...')
    try:
        calldata = execute_calldata(USDC, approve_data(spender))
        nonce = w3.eth.get_transaction_count(eoa)
        tx = {
            'from': eoa,
            'to': proxy,
            'data': calldata.hex(),
            'nonce': nonce,
            'gas': 150000,
            'gasPrice': w3.eth.gas_price,
            'chainId': 137,
        }
        signed = w3.eth.account.sign_transaction(tx, key)
        tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)
        print(f'  {"OK" if receipt.status == 1 else "FAILED"}: {tx_hash.hex()}')
    except Exception as e:
        print(f'  Error: {e}')
