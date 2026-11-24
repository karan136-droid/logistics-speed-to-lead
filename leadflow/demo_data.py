"""Synthetic sample enquiries (no real people, companies or shipments).

Used by the scenario runner, the tests and `python -m leadflow seed-demo`.
All email addresses use the reserved `.test` domain.
"""

CUSTOMS = {
    "contact_name": "Sample Contact A",
    "email": "contact.a@importer.example.test",
    "phone": "+1 555 010 0001",
    "company": "Example Importer Ltd",
    "subject": "Customs clearance for inbound machinery",
    "message": "We need customs clearance and duty calculation for two crates of industrial machinery "
               "arriving next week. Please advise on the HS code and documents required.",
    "origin": "Port A",
    "destination": "Inland City B",
}

WAREHOUSING = {
    "contact_name": "Sample Contact B",
    "email": "contact.b@retailer.example.test",
    "company": "Example Retail Group",
    "subject": "Short-term pallet storage",
    "message": "Looking for warehouse storage for around 120 pallets of packaged goods for three months, "
               "with pick and pack for weekly store replenishment.",
    "service_requested": "",
}

MISSING_INFO = {
    "contact_name": "",
    "email": "not-an-email",
    "message": "Need a quote",
}

SLA_BREACH = {
    "contact_name": "Sample Contact C",
    "email": "contact.c@manufacturer.example.test",
    "company": "Example Manufacturing",
    "subject": "Air freight quote",
    "message": "Please quote air cargo for 300 kg of spare parts from Airport X to Airport Y, "
               "ready to ship on Friday.",
}

REASSIGN = {
    "contact_name": "Sample Contact D",
    "email": "contact.d@distributor.example.test",
    "company": "Example Distribution",
    "subject": "Regular deliveries",
    "message": "We need FTL trucking twice a week between our two depots, plus occasional last mile delivery.",
}

GENERAL = {
    "contact_name": "Sample Contact E",
    "email": "contact.e@startup.example.test",
    "subject": "Partnership question",
    "message": "Hello, we are a new online brand and would like to talk about how you could support us next year.",
}
