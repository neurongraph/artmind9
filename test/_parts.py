"""Synthetic policy text and schema for the parts tests. Every name is invented."""

POLICY = """# Lending Policy

## 1 Purpose
This policy sets the bank's lending limits.

## 2 Approval Limits
2.1 Branch managers may approve loans up to £50,000.
2.2 Loans above £50,000 require approval by the Credit Committee.

Required documents:
- Proof of identity
- Proof of address
- Credit Committee approval

| Tier | Limit | Approver |
|---|---|---|
| A | £10,000 | Officer |
| B | £50,000 | Branch Manager |
"""

PART_SCHEMA = {
    "domain": "lending", "extraction": "linking",
    "entity_types": {
        "PERSON": {"identity": "name", "description": "A person."},
        "ROLE": {"identity": "name", "description": "A job role."},
        "POLICY_PROVISION": {
            "identity": "part", "description": "A rule the policy states.",
            "types": {"approval_threshold": {"family": "authority"}, "obligation": {"family": "obligation"},
                      "purpose": {"family": "descriptive"}},
            "properties": {
                "amount": {"description": "A money amount", "unit": "GBP"},
                "currency": {"description": "Currency", "values": ["GBP", "EUR", "USD"]},
                "control_code": {"description": "The control code as written"},
            },
            "identifier": "control_code",
        },
        "REQUIRED_DOCUMENTS": {"identity": "part", "description": "A list of documents a process requires."},
    },
}
