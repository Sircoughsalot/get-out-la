#!/usr/bin/env python3
"""Run a feed through the website's OWN normalizeFeed() (extracted from assets/app.js) with Node.
The site rejects a whole feed if one row is bad, so CI runs this before publishing.
  python ingest/validate_with_site.py public/events.json
"""
import json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src = (ROOT / "assets" / "app.js").read_text(encoding="utf-8").split("\n")
pick = lambda p: next(l for l in src if l.startswith(p))
i = next(k for k, l in enumerate(src) if l.startswith("function normalizeFeed"))
j = next(k for k in range(i, len(src)) if src[k] == "}")
cats = json.loads((ROOT / "assets" / "directory.json").read_text(encoding="utf-8"))["categories"]
js = "\n".join([pick("const urlSafe"), pick("const dateObj"), pick("const validDate"), pick("const norm"),
                pick("const eventKey")] + src[i:j + 1]) + f"""
const raw=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8'));
const f=normalizeFeed(raw);
if(f.events.length!==raw.events.length){{console.error('Site would drop '+(raw.events.length-f.events.length)+' duplicate rows');process.exit(1)}}
console.log('site normalizeFeed OK: '+f.events.length+' events, '+f.audit.length+' audit, '+f.venueAudit.length+' venueAudit');
""".replace("const raw", f"const data={{categories:{json.dumps(cats)}}};\nconst raw", 1)
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as t:
    t.write(js)
sys.exit(subprocess.run(["node", t.name, sys.argv[1]]).returncode)
