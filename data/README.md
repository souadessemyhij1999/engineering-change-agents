# Data

Everything here is invented by me for this project. "Kestrel Drive Systems" is a fictional supplier of electric drive units (e-axles) for trucks and vans; the people, suppliers, parts and numbers don't belong to any real company. Real standards and regulations (ISO 26262, UNECE R10/R155/R156, REACH, the ELV directive, IMDS, PPAP) are mentioned the way a supplier's internal guidelines would mention them, simplified and in my own words. **This is not regulatory guidance.**

## docs/: engineering guidelines (10 documents, 40 sections)

| Document | What it covers |
|---|---|
| change-process | change classes A/B/C, approvals per class, customer notification and PPAP, when a human must review |
| functional-safety | ASIL ratings of the parts, safety impact analysis, independent confirmation review, diagnostic coverage |
| materials-and-compliance | restricted substances, PFAS phase-out, IMDS, material substitution |
| emc-and-electrical | when an EMC re-test is needed, validated switching range (8-12 kHz), lab lead times, HV safety |
| thermal-and-mechanical | winding temperature (class H, 180 °C), coolant, bearings and gears, fasteners |
| validation-and-testing | DV/PV, durability (1,000 h), NVH, test lead times |
| supplier-management | approved supplier list, second source, single-source risk, end of life |
| software-and-cybersecurity | release board, HIL regression, cybersecurity and software updates |
| cost-and-approval | budget approval limits (10k / 100k EUR), tooling |
| homologation | what affects vehicle type approval, customer approval |

Each `## Heading` is one retrievable section, cited as `doc#Heading`.

## parts.json: 20 parts

Part number, name, assembly, ASIL rating (QM, B, C, D), material, supplier, single-source flag, unit cost, annual volume and vehicle programs.

## eval/change_requests.jsonl: 24 labelled change requests

Written the way engineers write them: some give part numbers, some only part names; one has no cost and no real proposal; two are documentation-only; three should be rejected (a switching frequency outside the validated range, removing a safety mechanism, leaded solder without an exemption).

Gold labels per request:

| Field | Used to score |
|---|---|
| `parts`, `change_types`, `cost_eur` | requirements agent |
| `docs` (guideline sections that require the expected tasks) | research agent (recall) |
| `risks` (9 categories), `change_class` | risk agent |
| `needs_human_review` | the human-review gate |
| `tasks` (from `configs/task_catalog.yaml`) | planning agent |
| `decision`, `approvals` | reporting agent |

Mix: 11 Class A, 11 Class B, 2 Class C; 14 need a human review; decisions are 18 approve with conditions, 3 reject, 2 approve, 1 needs more info.

**Caveat:** I wrote the guidelines, the labels and the rule-based agents. The rule-based agents implement the guideline text, so their high scores mostly show that the labels and the rules agree. They are a baseline and a fallback. The interesting comparison is the Claude agents against the same labels.

## Licence

Data: CC BY 4.0, Souad Essemyhij. Code: MIT.
