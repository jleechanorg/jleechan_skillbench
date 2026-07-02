#!/usr/bin/env python3
"""Load a contract-review playbook workbook into plain JSON.

Deviation-policy playbooks for contract review are commonly distributed as
multi-sheet Excel workbooks (typical sheet names: Metadata, Sources, Clauses,
Output_Schema -- but treat names loosely, not as a hardcoded contract). This
script converts every sheet into a normalized structure so the rule-matching
logic in SKILL.md can work from plain dicts/lists instead of re-deriving
openpyxl boilerplate on every task.

Usage:
    python3 load_playbook.py <playbook.xlsx> [--sheet SHEET_NAME]

With no --sheet, prints a JSON object: {sheet_name: rows_or_dict, ...}
With --sheet, prints just that sheet's data.

Conversion rule:
    - A sheet whose header row is exactly ["Field", "Value"] (case-insensitive)
      is converted into a flat {field: value} dict (this is the common shape
      for a "Metadata" sheet).
    - Every other sheet is converted into a list of row-dicts keyed by its
      header row (first non-empty row), preserving row order. Row order matters:
      most playbooks expect one output entry per data row, in sheet order.
    - Blank/None cells are preserved as None, not coerced to "".
"""
import argparse
import json
import sys

try:
    import openpyxl
except ImportError:
    sys.exit(
        "openpyxl is required (pip install openpyxl). It is preinstalled in "
        "most contract-review task sandboxes; if missing here, install it."
    )


def load_sheet(ws):
    rows = list(ws.iter_rows(values_only=True))
    rows = [r for r in rows if any(c is not None for c in r)]
    if not rows:
        return []
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    if [h.lower() for h in header] == ["field", "value"]:
        return {r[0]: r[1] for r in rows[1:] if r and r[0] is not None}
    return [dict(zip(header, r)) for r in rows[1:]]


def load_playbook(path):
    wb = openpyxl.load_workbook(path, data_only=True)
    return {name: load_sheet(wb[name]) for name in wb.sheetnames}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("playbook")
    ap.add_argument("--sheet", default=None)
    args = ap.parse_args()

    data = load_playbook(args.playbook)
    result = data.get(args.sheet, {}) if args.sheet else data
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
