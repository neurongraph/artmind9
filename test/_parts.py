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
    "domain": "lending",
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
        "REQUIRED_DOCUMENTS": {"identity": "part", "description": "A list of documents a process requires.",
                               "types": ["document_list"]},
    },
}


# P5b: an invented agreement and a change note that amends it (public, synthetic).
MSA = """# Master Services Agreement MSA-7

1. DEFINITIONS
1.1 "Services" means the services in Schedule 2.
1.2 "Charges" means the fees in Clause 6.1.

12. LIABILITY
12.1 Each party's liability is limited as set out in Clause 12.3.
12.3 Cap on Liability. The Supplier's total liability shall not exceed £1,000,000.
"""

CHANGE_NOTE = """# Change Note CN-12 to Master Services Agreement MSA-7

1. CHANGES
1.1 Clause 12.3 of the MSA-7 is deleted and replaced with: "The Supplier's total liability shall not exceed £2,000,000."
1.2 All other terms of the agreement remain as set out in Clause 1.1.
"""
