"""Transfer USDC from EOA to proxy wallet for CLOB API trading."""
from web3 import Web3
from dotenv import load_dotenv
import os

load_dotenv()

w3 = Web3(Web3.HTTPProvider('https://polygon.drpc.org'))
key = os.getenv('POLYMARKET_PRIVATE_KEY')
account = w3.eth.account.from_key(key)
eoa   = account.address
proxy = '0x3B02b9FDA56Dd6FE042966227F6E662f76908874'
USDC  = '0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359'

ABI = [
    {'name':'transfer','type':'function','inputs':[{'name':'to','type':'address'},{'name':'amount','type':'uint256'}],'outputs':[{'type':'bool'}],'stateMutability':'nonpayable'},
    {'name':'balanceOf','type':'function','inputs':[{'name':'account','type':'address'}],'outputs':[{'type':'uint256'}],'stateMutability':'view'},
    {'name':'approve','type':'function','inputs':[{'name':'spender','type':'address'},{'name':'amount','type':'uint256'}],'outputs':[{'type':'bool'}],'stateMutability':'nonpayable'},
]

c = w3.eth.contract(address=Web3.to_checksum_address(USDC), abi=ABI)
bal = c.functions.balanceOf(Web3.to_checksum_address(eoa)).call()
print(f'EOA USDC balance: {bal/1e6:.4f}')

if bal == 0:
    print('No USDC in EOA — nothing to transfer')
else:
    print(f'Transferring {bal/1e6:.4f} USDC to proxy {proxy}...')
    nonce = w3.eth.get_transaction_count(eoa)
    tx = c.functions.transfer(
        Web3.to_checksum_address(proxy), bal
    ).build_transaction({
        'from': eoa,
        'nonce': nonce,
        'gas': 100000,
        'gasPrice': w3.eth.gas_price,
    })
    signed = w3.eth.account.sign_transaction(tx, key)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)
    status = 'OK' if receipt.status == 1 else 'FAILED'
    print(f'Transfer {status}: {tx_hash.hex()}')

    new_bal = c.functions.balanceOf(Web3.to_checksum_address(proxy)).call()
    print(f'Proxy USDC balance: {new_bal/1e6:.4f}')
