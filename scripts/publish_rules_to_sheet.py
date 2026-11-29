#!/usr/bin/env python3
"""Write the routing and SLA rules from config/rules.json into a "rules"
worksheet of the Google Sheet (read-only copy for reviewers; the JSON file
stays the source of truth), and tidy the enquiries/events tabs.

    GOOGLE_SERVICE_ACCOUNT_FILE=... GOOGLE_SHEET_ID=... python scripts/publish_rules_to_sheet.py
"""
import json
import os
import sys

import gspread

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    with open(os.path.join(ROOT, "config", "rules.json"), encoding="utf-8") as fh:
        rules = json.load(fh)
    sh = gspread.service_account(filename=os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"]).open_by_key(os.environ["GOOGLE_SHEET_ID"])
    try:
        ws = sh.worksheet("rules")
        ws.clear()
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="rules", rows=100, cols=6)

    rows = [[f"Routing and SLA rules (copy of config/rules.json, version {rules['version']}). Edit the JSON file, not this tab."], [],
            ["SERVICES"], ["service_id", "label", "sla_minutes", "keywords"]]
    rows += [[s["id"], s["label"], s["sla_minutes"], ", ".join(s["keywords"]) or "(fallback service)"] for s in rules["services"]]
    rows += [[], ["ROUTING RULES (top to bottom, first match wins)"], ["order", "rule_id", "conditions", "assign_to"]]
    rows += [[i + 1, r["id"], json.dumps(r["when"]), r["assign_to"]] for i, r in enumerate(rules["routing_rules"])]
    rows += [["-", "default_owner", "(no rule matched)", rules["default_owner"]]]
    rows += [[], ["OWNERS"], ["owner_id", "display_name", "email", "active"]]
    rows += [[o["id"], o["display_name"], o["email"], "yes" if o["active"] else "no"] for o in rules["owners"]]
    rows += [[], ["OTHER SETTINGS"], ["setting", "value"],
             ["required_fields", ", ".join(rules["intake"]["required_fields"])],
             ["duplicate_window_hours", rules["intake"]["duplicate_window_hours"]],
             ["sla_default_minutes", rules["sla"]["default_minutes"]],
             ["sla_warning_ratio (at risk after)", rules["sla"]["warning_ratio"]],
             ["fallback_service", rules["fallback_service"]]]
    width = max(len(r) for r in rows)
    ws.update(range_name="A1", values=[r + [""] * (width - len(r)) for r in rows], value_input_option="RAW")
    bold = {"textFormat": {"bold": True}}
    ws.format("A1", {"textFormat": {"bold": True, "fontSize": 12}})
    for i, r in enumerate(rows, start=1):
        if r and r[0] in ("SERVICES", "OWNERS", "OTHER SETTINGS") or (r and str(r[0]).startswith("ROUTING")):
            ws.format(f"A{i}", bold)
            ws.format(f"A{i + 1}:D{i + 1}", {"textFormat": {"bold": True}, "backgroundColor": {"red": .9, "green": .93, "blue": .98}})
    for title in ("enquiries", "events"):
        t = sh.worksheet(title)
        t.freeze(rows=1)
        t.format("1:1", {"textFormat": {"bold": True}, "backgroundColor": {"red": .9, "green": .93, "blue": .98}})
    print("rules tab written:", len(rows), "rows")


if __name__ == "__main__":
    sys.exit(main())
