import json, glob
from collections import defaultdict
BASE = "C:/Users/JensonRadjawali/Downloads/lighter-bot/backtest-data/dn-pair-2026-10-30"
CUT = 1793295910.0
rec = {json.loads(l)["run"]: json.loads(l) for l in open("C:/Users/JENSON~1/AppData/Local/Temp/claude/092ba7ceefda1d81/44a29265-4280-456b-b6c6-cd059c29cc9f/scratchpad/audit/verify-numbers-dn-points-pair/recompute.out.jsonl")}
tot_rt=[]
for r,x in rec.items():
    pos=defaultdict(float); px={}; reasons=[]; wl={"tx":[], "hl":[]}; segpos=None
    for f in sorted(glob.glob(f"{BASE}/paper-{r}-72h/dn-*.jsonl")):
        for line in open(f,encoding="utf-8",errors="replace"):
            try: d=json.loads(line)
            except ValueError: continue
            if d["t"]>CUT: continue
            k=d["kind"]
            if k=="start": pos=defaultdict(float)
            if k=="fill" and d["leg"]=="txflow":
                pos[d["sym"]] = d["pos"]; px[d["sym"]]=d["px"]
            if k=="plan": reasons += d.get("reasons") or []
            if k=="ledger":
                for leg in ("tx","hl"):
                    v=d.get(f"worst_liq_{leg}")
                    if v is not None: wl[leg].append(v)
    open_usd = sum(abs(u)*px[s] for s,u in pos.items() if abs(u)>1e-9)
    exit_cost = open_usd * x["cost_bps"]/1e4
    rt = x["realized"] - exit_cost
    enters=[z for z in reasons if "enter" in z]
    print(r, "open_tx_usd", round(open_usd,1), "exit_est", round(exit_cost,3), "realized", x["realized"], "realized_after_exit", round(rt,3),
          "per_day", round(rt/x["hours"]*24,3), "enters", len(enters), enters[:6], "minliq tx/hl", min(wl["tx"],default=None), min(wl["hl"],default=None))
