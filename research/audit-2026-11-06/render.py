"""Render the readiness workflow's final synthesis into docs/readiness-2026-11-06.md (lighter-bot).
Hand-written parts (summary table, eligibility) live in the two .md fragments next to this script;
everything else is the verified synthesis text, with scratch paths pointed at research/audit-2026-11-06/."""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
result = json.loads((HERE / "result.json").read_text(encoding="utf-8"))
f = result["final"]
EVID = "research/audit-2026-11-06/"


def fix(s: str) -> str:
    s = re.sub(r"\bscratch (?:audit/)?(?=[a-z0-9-]+/)", EVID, s)
    s = s.replace("(rule text in eligibility_summary)", "(rule text in the Eligibility section)")
    s = s.replace("scratch fundcmp.py", EVID + "verify-numbers-xmr-premium/fundcmp.py")
    s = s.replace("(TxFlow's written permission)", "(TxFlow's written permission)")
    s = re.sub(r"\('reside in, are located in, have the citizenship of'; 'WE DO NOT MAKE EXCEPTIONS'\)",
               "(residence, location and citizenship all count, and the Terms allow no exceptions)", s)
    s = s.replace("'including retroactively'", "even retroactively")
    s = s.replace("MOVING.md step 4's 'about 300 offline tests' is stale.",
                  "MOVING.md step 4's old test count is now corrected to about 550.")
    # "(a) ..." / "(1) ..." lines -> list items so Markdown does not run them together
    s = re.sub(r"(?m)^(\s*)\(([a-z0-9]+)\) ", lambda m: f"{m.group(1)}- ({m.group(2)}) ", s)
    return s.strip()


out = []
w = out.append
w("# Real-cash readiness audit, 6 Nov 2026")
w("")
w((HERE / "summary.md").read_text(encoding="utf-8").strip())
w("")
w("## Headline")
w("")
w(fix(f["headline"]))
w("")
w("## Ranking")
w("")
for line in f["ranking"]:
    w(fix(line))
    w("")
w("## Per bot")
w("")
for b in f["table"]:
    w(f"### {fix(b['bot'])}")
    w("")
    w(f"**Ready:** {b['ready']} · **Worth:** {b['worth']} · **Confidence:** {b['confidence']}")
    w("")
    for key, label in (("measured_edge", "Measured edge"), ("expected_usd_month", "Expected $/month"),
                       ("capital_at_risk", "Capital at risk"), ("worst_case", "Worst case"),
                       ("top_blocker", "Top blocker")):
        w(f"**{label}**")
        w("")
        w(fix(b[key]))
        w("")
w("## Pilot")
w("")
w(fix(f["pilot"]))
w("")
w("## Cross-cutting blockers")
w("")
for x in f["cross_cutting_blockers"]:
    w("- " + fix(x).replace("\n", "\n  "))
w("")
w((HERE / "eligibility.md").read_text(encoding="utf-8").strip())
w("")
w("## Rewards")
w("")
w(fix(f["rewards_context"]))
w("")
w("## Where the lanes disagreed, and how it was settled")
w("")
for x in f["disagreements_resolved"]:
    w("- " + fix(x).replace("\n", "\n  "))
w("")
w("## Evidence gaps")
w("")
for x in f["evidence_gaps"]:
    w("- " + fix(x).replace("\n", "\n  "))
w("")
w("## Next checks")
w("")
for i, x in enumerate(f["next_checks"], 1):
    w(f"{i}. " + fix(x).replace("\n", "\n   "))
w("")

text = "\n".join(out)
text = re.sub(r"\n{3,}", "\n\n", text)
Path(sys.argv[1]).write_text(text, encoding="utf-8", newline="\n")
print(len(text), "chars ->", sys.argv[1])
left = re.findall(r"\bscratch\b[^\n]{0,60}", text)
print("unmapped scratch refs:", left)
