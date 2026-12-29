"""Backend answers for the credit-* tests: what production returns, built by hand.

The addresses and selectors are written out here on purpose, not imported from
credit_tx.py, so a wrong constant there fails a test.
"""
import time
from typing import Any, Dict, List, Optional

USDC = "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"
POOL = "0x1DE1b539c6503113F5DdAB5E25F80DED9E77D4B5"
TREASURY = "0x5b9535D343DD2EaAFc904e8b025358aaCc951Ccb"
BOND = "0x8b2564522561c24B754d963C080dA18fff3E067a"
OWNER = "0x2222222222222222222222222222222222222222"
AGENT = "12345"
U5 = 5 * 10 ** 18
FEE_5U_14D = 23333333333333333


def word(value: Any) -> str:
    return format(int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value), "064x")


def call(selector: str, *args: Any) -> str:
    return selector + "".join(word(a) for a in args)


def tx(to: str, data: str, gas: int = 500000, **changes: Any) -> Dict[str, Any]:
    return {"chain_id": "56", "to": to, "data": data, "value": "0", "gas": gas, "description": "test", **changes}


def consent(agent_id: str = AGENT, **message: str) -> Dict[str, Any]:
    fields = {"Consent": "agentId:uint256 sponsorId:uint256 owner:address maxPremiumBps:uint256 nonce:uint256 "
                         "deadline:uint256",
              "EIP712Domain": "name:string version:string chainId:uint256 verifyingContract:address"}
    return {
        "types": {k: [dict(zip(("name", "type"), f.split(":"))) for f in v.split()] for k, v in fields.items()},
        "primaryType": "Consent",
        "domain": {"name": "BAS Credit", "version": "1", "chainId": 56, "verifyingContract": POOL},
        "message": {"agentId": agent_id, "sponsorId": "425229", "owner": OWNER, "maxPremiumBps": "0",
                    "nonce": "0", "deadline": "1764503600", **message},
    }


def bond_transactions(agent_id: str = AGENT) -> List[Dict[str, Any]]:
    return [tx(USDC, call("0x095ea7b3", BOND, U5), 100000), tx(BOND, call("0xb6b55f25", agent_id), 350000)]


def eligibility(agent_id: str = AGENT) -> Dict[str, Any]:
    return {"agent_id": agent_id, "status": "need_bond", "reason": "NEED_BOND", "next_step": "deposit_bond",
            "consent": consent(agent_id), "bond_transactions": bond_transactions(agent_id)}


def first_line(message: Dict[str, str], amount: int = U5, bonded: int = 1, expiry: Optional[int] = None,
               agent_id: str = AGENT) -> str:
    """treasury.firstLine(id, amount, bonded, expiry, invite, consent, consentSig)."""
    sig = word(65) + "ab" * 65 + "00" * 31
    order = ("agentId", "sponsorId", "owner", "maxPremiumBps", "nonce", "deadline")
    return call("0x23bbfe96", agent_id, amount, bonded, expiry or int(time.time()) + 1800, 12 * 32,
                *(message[k] for k in order), 12 * 32 + len(sig) // 2) + sig + sig


def line(message: Optional[Dict[str, str]] = None, **changes: Any) -> Dict[str, Any]:
    expiry = int(time.time()) + 1800
    data = first_line(message or consent()["message"], expiry=expiry)
    return {"agent_id": AGENT, "status": "ready",
            "invite": {"basis": "bond", "amount": str(U5), "amount_usd": "5", "bonded": True, "expiry": expiry},
            "transaction": tx(TREASURY, data, 600000), **changes}


def borrow(agent_id: str = AGENT, to: str = OWNER) -> Dict[str, Any]:
    return {"agent_id": agent_id, "principal": str(U5), "principal_usd": "5", "fee": str(FEE_5U_14D),
            "fee_usd": "0.023333333333333333", "due": str(U5 + FEE_5U_14D), "due_usd": "5.023333333333333333",
            "term_days": 14, "term_seconds": 1209600, "due_at": int(time.time()) + 1209600,
            "transaction": tx(POOL, call("0x1a29492b", agent_id, U5, 1209600, to, FEE_5U_14D), 1000000)}


def repay(loan_id: str = "7", agent_id: str = AGENT, due: int = U5 + FEE_5U_14D) -> Dict[str, Any]:
    return {"loan_id": loan_id, "agent_id": agent_id, "due": str(due),
            "transactions": [tx(USDC, call("0x095ea7b3", POOL, due), 100000),
                             tx(POOL, call("0x895a7485", loan_id, agent_id, due), 450000)]}


def delegate(address: str, agent_id: str = AGENT) -> Dict[str, Any]:
    return {"agent_id": agent_id, "owner": OWNER, "current_delegate": "", "delegate": address,
            "clears": int(address, 16) == 0, "sender": "owner",
            "transaction": tx(POOL, call("0x94dcf2e6", agent_id, address), 150000)}


def leave(agent_id: str = AGENT) -> Dict[str, Any]:
    return {"agent_id": agent_id, "owner": OWNER, "sponsor_id": "425229", "bas_line": True,
            "line": str(U5), "line_usd": "5",
            "bond": {"depositor": OWNER, "amount": str(U5), "amount_usd": "5", "releasable_after": 1798365895},
            "transaction": tx(POOL, call("0x67dfd4c9", agent_id), 600000)}
