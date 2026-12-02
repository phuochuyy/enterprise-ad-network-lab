#!/usr/bin/env python3
"""Registry values of a CIS baseline GPO, derived from the HardeningKitty CIS finding list (#33).

The same list the compliance scan audits against is the source of the remediation, minus the
accepted exceptions of the register (docs/hardening/cis-exceptions.yml). Rules:

- only Method=Registry and RegistryList findings (user rights, audit and account policies are set
  elsewhere); a RegistryList item (one entry of a list policy such as the denied device classes)
  becomes value "1", "2", ... of its key, in list order, holding "{item}";
- operators =, >=, <=, <=!0: the recommended value is set;
- operators =|0 and notcontains are skipped: they pass while the setting is absent;
- operator != (free text such as the logon banner) needs an override value, else skipped;
- "(DC only)" / "(DC)" findings go to the DC profile only, "(MS only)" / "(Member...)" to members;
- the register's not_applicable entries are skipped like its exceptions;
- registry types follow HardeningKitty's own GPO mode (numbers: DWord, "Machine": MultiString,
  a few named items: String).

Usage: cis_baseline.py <finding list.csv> <cis-exceptions.yml> <dc|member|client> [overrides.json]
Prints {"set": [{id, key, name, type, value}], "remove": [...]} on stdout: "remove" holds the
values of excepted findings, so a GPO loses a value as soon as its finding becomes an exception.
"""
import csv
import json
import re
import sys

APPLY_OPERATORS = {"=", ">=", "<=", "<=!0"}
STRING_ITEMS = {"MitigationOptions_FontBocking", "Retention", "AllocateDASD", "ScRemoveOption", "AutoAdminLogon"}
# Role markers of the CIS server list: "(DC)", "(DC only)" / "(Member)", "(MS only)", "(Member, Hyper-V)".
DC_ONLY = re.compile(r"\((DC|DC only)\)", re.I)
MS_ONLY = re.compile(r"\((Member|MS only|Member, Hyper-V)\)", re.I)


def in_profile(name: str, profile: str) -> bool:
    if DC_ONLY.search(name):
        return profile == "dc"
    if MS_ONLY.search(name):
        return profile == "member"
    return True


def excepted_ids(exceptions: list, profile: str) -> set:
    out = set()
    for e in exceptions:
        if e.get("hosts"):
            # A deviation of named hosts only (the print server, #39): the tier's GPO keeps the CIS
            # value for every other host, and a purpose-built GPO overrides it on those hosts.
            continue
        scope = e.get("scope", "all")
        if scope == "all" or scope == profile or (scope == "servers" and profile in ("dc", "member")):
            out |= {str(i) for i in e["ids"]}
    return out


def reg_value(item: str, value: str) -> tuple:
    if item in STRING_ITEMS:
        return "String", value
    if item == "Machine":
        return "MultiString", [v for v in value.split(";") if v]
    if re.fullmatch(r"\d+", value):
        return "DWord", int(value)
    return "String", value


def baseline(rows: list, exceptions: list, profile: str, overrides: dict) -> list:
    skip = excepted_ids(exceptions, profile)
    out, seen, list_index = [], set(), {}
    for r in rows:
        if r.get("Method") not in ("Registry", "RegistryList") or r["ID"] in skip or not in_profile(r["Name"], profile):
            continue
        if r["Method"] == "RegistryList":
            key = re.sub(r"\\+", r"\\", r["RegistryPath"].replace(":", "", 1))
            n = list_index[key.lower()] = list_index.get(key.lower(), 0) + 1
            out.append({"id": r["ID"], "key": key, "name": str(n), "type": "String", "value": "{" + r["RegistryItem"] + "}"})
            continue
        value = overrides.get(r["ID"])
        if value is None:
            if r["Operator"] not in APPLY_OPERATORS:
                continue
            value = r["RecommendedValue"]
        # Normalised: the Windows 11 list doubles the backslash after "HKLM:" in 18.10.79.1, and
        # Get-GPRegistryValue rejects such a key as an invalid path.
        key = re.sub(r"\\+", r"\\", r["RegistryPath"].replace(":", "", 1))
        if not key.upper().startswith("HKLM\\"):
            continue
        typ, val = reg_value(r["RegistryItem"], str(value))
        ident = (key.lower(), r["RegistryItem"].lower())
        if ident in seen:  # one value per registry item: the first finding wins
            continue
        seen.add(ident)
        out.append({"id": r["ID"], "key": key, "name": r["RegistryItem"], "type": typ, "value": val})
    return out


def removed(rows: list, exceptions: list, profile: str, overrides: dict) -> list:
    """Values the profile would set without the exceptions, but must not hold with them."""
    keep = {(v["key"].lower(), v["name"].lower()) for v in baseline(rows, exceptions, profile, overrides)}
    return [v for v in baseline(rows, [], profile, overrides) if (v["key"].lower(), v["name"].lower()) not in keep]


def main(argv: list) -> int:
    if len(argv) not in (3, 4):
        sys.exit(__doc__)
    import yaml

    with open(argv[0], newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    with open(argv[1]) as fh:
        register = yaml.safe_load(fh)
    exceptions = register["exceptions"] + register.get("not_applicable", [])
    overrides = {}
    if len(argv) == 4:
        with open(argv[3]) as fh:
            overrides = {str(k): v for k, v in json.load(fh).items()}
    json.dump({"set": baseline(rows, exceptions, argv[2], overrides),
               "remove": removed(rows, exceptions, argv[2], overrides)}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
