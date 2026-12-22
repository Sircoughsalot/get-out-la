#!/usr/bin/env python3
"""Safely add the provided source roster and adapter hook to an existing repository.
Run from repository root: python tools/install_performing_arts.py
Appends only absent source IDs, preserves existing settings, and refuses to
overwrite a custom source ID. Works with the established Dec 19+ run.py interface.
"""
import json, pathlib, sys
ROOT=pathlib.Path(__file__).resolve().parents[1]
def main():
    base=ROOT/'assets/directory.json'
    run=ROOT/'ingest/run.py'
    new=ROOT/'ingest/performing_arts_sources.json'
    d=json.loads(base.read_text()); roster=json.loads(new.read_text())
    source_by_id={s['id']:s for s in d['sources']}
    mandatory_by_id={s['id'] for s in d['mandatory']}
    for s in roster:
        if s['id'] in source_by_id and source_by_id[s['id']]!=s:
            raise SystemExit('Source ID conflict; no files changed: '+s['id'])
    run_text=run.read_text()
    if 'import performing_arts\n' not in run_text:
        anchor='import foraging\n'
        if anchor not in run_text:raise SystemExit('Unknown ingester version; no files changed.')
        run_text=run_text.replace(anchor,anchor+'import performing_arts\n',1)
    if 'return performing_arts.run(src, cfg, ctx)' not in run_text:
        anchor='        if sid in foraging.BY_ID:'
        if anchor not in run_text:raise SystemExit('Unknown source dispatcher; no files changed.')
        run_text=run_text.replace(anchor,'        if src.get("performingArts"):\n            return performing_arts.run(src, cfg, ctx)\n'+anchor,1)
    compile(run_text,str(run),'exec')
    count=0
    for s in roster:
        if s['id'] not in source_by_id:d['sources'].append(s); count+=1
        if s['performingArts']!='guide' and s['id'] not in mandatory_by_id:
            d['mandatory'].append({k:s[k] for k in ('name','id','url')});mandatory_by_id.add(s['id'])
    base.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
    run.write_text(run_text)
    test=ROOT/'ingest/tests/test_ingest.py'
    if test.exists():
        t=test.read_text();old='self.assertEqual(len(feed["venueAudit"]), 20)'
        if old in t:test.write_text(t.replace(old,'self.assertEqual(len(feed["venueAudit"]), len(run.load(run.ROOT / "assets" / "directory.json")["mandatory"]))'))
    print(f'Added {count} new sources, {len(d["sources"])} total; {len(d["mandatory"])} mandatory calendars.')
if __name__=='__main__':main()
