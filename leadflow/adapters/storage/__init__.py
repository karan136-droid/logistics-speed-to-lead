"""Storage adapters implementing core.ports.EnquiryRepository.

Import the one you need from its module (memory, sqlite, google_sheets,
fault_injection). Nothing is imported here so that environments without
sqlite3 (e.g. the in-browser demo) or gspread can still use the others.
"""
