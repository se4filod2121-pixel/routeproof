import streamlit as st
import requests
import pandas as pd
from datetime import datetime, timezone

st.set_page_config(
    page_title="ROUTEPROOF",
    page_icon="🔎",
    layout="wide"
)

RPC = "https://api.mainnet-beta.solana.com"
COINGECKO = "https://api.coingecko.com/api/v3"

@st.cache_data(ttl=3600, show_spinner=False)
def get_token_label(mint):
    fallback = mint[:8] + "..."

    try:
        url = f"https://api.dexscreener.com/tokens/v1/solana/{mint}"
        response = requests.get(url, timeout=12)
        response.raise_for_status()
        pairs = response.json()

        matches = []

        for pair in pairs or []:
            for side in ("baseToken", "quoteToken"):
                token = pair.get(side, {})
                if token.get("address") == mint:
                    liquidity = float(
                        (pair.get("liquidity") or {}).get("usd") or 0
                    )
                    matches.append((liquidity, token))

        if matches:
            matches.sort(key=lambda item: item[0], reverse=True)
            token = matches[0][1]
            name = token.get("name")
            symbol = token.get("symbol")

            if name and symbol:
                return f"{name} ({symbol})"
            if symbol:
                return symbol

    except Exception:
        pass

    return fallback


st.markdown("""
<style>
.stApp {background:#0b1020;color:#ffffff}
.block-container {padding-top:2rem}
</style>
""", unsafe_allow_html=True)

def rpc_call(method, params):
    response = requests.post(
        RPC,
        json={
            "jsonrpc":"2.0",
            "id":1,
            "method":method,
            "params":params
        },
        timeout=25
    )
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise Exception(str(data["error"]))
    return data.get("result")

@st.cache_data(ttl=60)
def get_sol_price():
    response = requests.get(
        f"{COINGECKO}/simple/price",
        params={"ids":"solana","vs_currencies":"usd"},
        timeout=20
    )
    response.raise_for_status()
    return response.json()["solana"]["usd"]

def analyze_wallet(wallet, limit):
    signatures = rpc_call(
        "getSignaturesForAddress",
        [wallet, {"limit":limit}]
    )

    rows = []

    for item in signatures:
        signature = item["signature"]

        try:
            tx = rpc_call(
                "getTransaction",
                [
                    signature,
                    {
                        "encoding":"jsonParsed",
                        "maxSupportedTransactionVersion":0
                    }
                ]
            )

            if not tx or not tx.get("meta"):
                continue

            message = tx["transaction"]["message"]
            meta = tx["meta"]

            keys = message["accountKeys"]
            addresses = [
                k["pubkey"] if isinstance(k, dict) else k
                for k in keys
            ]

            if wallet not in addresses:
                continue

            index = addresses.index(wallet)

            sol_change = (
                meta["postBalances"][index]
                - meta["preBalances"][index]
            ) / 1_000_000_000

            fee = meta["fee"] / 1_000_000_000

            def token_totals(balances):
                totals = {}
                for balance in balances or []:
                    if balance.get("owner") != wallet:
                        continue
                    mint = balance["mint"]
                    amount = balance["uiTokenAmount"].get("uiAmount")
                    if amount is None:
                        amount = 0
                    totals[mint] = totals.get(mint, 0) + amount
                return totals

            before = token_totals(meta.get("preTokenBalances"))
            after = token_totals(meta.get("postTokenBalances"))

            movements = []
            for mint in set(before) | set(after):
                change = after.get(mint, 0) - before.get(mint, 0)
                if abs(change) > 0.00000001:
                    movements.append(
                        f"{get_token_label(mint)}: {change:+.6f}"
                    )

            token_changes = [
                (mint, after.get(mint, 0) - before.get(mint, 0))
                for mint in set(before) | set(after)
                if abs(after.get(mint, 0) - before.get(mint, 0)) > 0.00000001
            ]

            outgoing = [(mint, amount) for mint, amount in token_changes if amount < 0]
            incoming = [(mint, amount) for mint, amount in token_changes if amount > 0]

            swap_input = "Not identified"
            swap_output = "Not identified"
            realized_rate = "Not enough data"

            if len(outgoing) == 1 and len(incoming) == 1:
                input_mint, input_amount = outgoing[0]
                output_mint, output_amount = incoming[0]

                swap_input = f"{abs(input_amount):.8f} {get_token_label(input_mint)}"
                swap_output = f"{output_amount:.8f} {get_token_label(output_mint)}"
                realized_rate = f"{output_amount / abs(input_amount):.10f}"

            # Detect DEX and aggregator programs
            program_names = {
                "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4": "Jupiter V6",
                "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "Raydium AMM",
                "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C": "Raydium CPMM"
            }

            detected = set()
            instructions = message.get("instructions", [])

            for group in meta.get("innerInstructions", []):
                instructions += group.get("instructions", [])

            for instruction in instructions:
                program_id = instruction.get("programId")
                if program_id in program_names:
                    detected.add(program_names[program_id])

            detected_protocols = ", ".join(sorted(detected)) or "Not identified"

            if len(outgoing) == 1 and len(incoming) == 1:
                transaction_type = "Swap"
            elif len(outgoing) > 1 and len(incoming) > 1:
                transaction_type = "Multi-token transaction"
            elif len(outgoing) > 1 or len(incoming) > 1:
                transaction_type = "Complex transaction"
            else:
                transaction_type = "Transfer / Other"

            timestamp = item.get("blockTime")
            date = (
                datetime.fromtimestamp(timestamp, timezone.utc)
                .strftime("%Y-%m-%d %H:%M UTC")
                if timestamp else "Unknown"
            )

            rows.append({
                "Date":date,
                "SOL net change":round(sol_change, 8),
                "Network fee (SOL)":round(fee, 8),
                "Token movements":" | ".join(movements) or "None",
                "Swap input": swap_input,
                "Swap output": swap_output,
                "Realized rate (output/input)": realized_rate,
                "Transaction type": transaction_type,
                "Detected DEX / route":detected_protocols,
                "Status":item.get("confirmationStatus", "unknown"),
                "Signature":signature
            })

        except Exception:
            continue

    return rows

st.title("🔎 ROUTEPROOF")
st.caption("Solana Trade Execution Intelligence")
st.markdown("---")

try:
    sol_price = get_sol_price()
    st.metric("SOL market price", f"${sol_price:,.2f}")
except Exception:
    sol_price = None
    st.warning("CoinGecko price service is temporarily unavailable.")

st.subheader("Wallet transaction analysis")
st.write("Enter a public Solana wallet address. Never enter your recovery phrase.")

wallet = st.text_input(
    "Solana wallet address",
    placeholder="Public wallet address"
)

limit = st.select_slider(
    "Transactions to inspect",
    options=[5, 10, 15, 20, 25],
    value=10
)

if st.button("Analyze wallet", type="primary"):
    if len(wallet.strip()) < 32 or len(wallet.strip()) > 44:
        st.error("Please enter a valid-looking Solana address.")
    else:
        with st.spinner("Reading real Solana transactions..."):
            try:
                rows = analyze_wallet(wallet.strip(), limit)

                if not rows:
                    st.info("No readable transactions were found.")
                else:
                    df = pd.DataFrame(rows)

                    st.success(f"{len(rows)} transactions analyzed")

                    total_fees = df["Network fee (SOL)"].sum()

                    col1, col2, col3 = st.columns(3)
                    col1.metric("Transactions", len(rows))
                    col2.metric("Total network fees", f"{total_fees:.6f} SOL")

                    if sol_price is not None:
                        col3.metric(
                            "Fee value",
                            f"${total_fees * sol_price:.4f}"
                        )

                    st.subheader("Transaction history")
                    st.dataframe(df, use_container_width=True)

                    st.download_button(
                        "Download transaction report",
                        df.to_csv(index=False),
                        file_name="routeproof_report.csv",
                        mime="text/csv"
                    )

            except Exception as error:
                st.error(f"Analysis error: {error}")

st.markdown("---")
st.caption(
    "ROUTEPROOF | Public blockchain data | "
    "Network fees are actual observed fees. "
    "This prototype does not calculate true historical slippage."
)
