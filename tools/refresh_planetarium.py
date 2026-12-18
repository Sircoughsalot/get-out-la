#!/usr/bin/env python3
"""Optional on-demand refresh of the official planetarium timetable.
Run from the extracted website folder, then redeploy it to Netlify.
Only public schedule facts are collected; no external scripts are executed.
Review source terms first. Existing files are changed only after validation.
"""
import argparse, json, re
from datetime import datetime
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo
from refresh_feed import allowed, get

ROOT=Path(__file__).resolve().parents[1]
URL="https://griffithobservatory.lacity.gov/exhibits/samuel-oschin-planetarium/"
class Schedule(HTMLParser):
 def __init__(self):
  super().__init__(convert_charrefs=True);self.incell=False;self.row=[];self.rows=[];self.cell=[];self.href=""
 def handle_starttag(self,tag,attrs):
  if tag=="tr":self.row=[]
  if tag in ("td","th"):self.incell=True;self.cell=[];self.href=""
  if tag=="a" and self.incell:self.href=dict(attrs).get("href","")
 def handle_data(self,data):
  if self.incell:self.cell.append(data)
 def handle_endtag(self,tag):
  if tag in ("td","th") and self.incell:
   self.row.append((" ".join("".join(self.cell).split()),self.href));self.incell=False
  if tag=="tr" and self.row:self.rows.append(self.row);self.row=[]
def parse(html, prior):
 parser=Schedule();parser.feed(html)
 group=None;shows={}
 previous={s["name"]:s for s in prior}
 for row in parser.rows:
  if row[0][0]=="Weekday Box Office Schedule":group="weekday";continue
  if row[0][0]=="Weekend Box Office Schedule":group="weekend";continue
  if not group or len(row)<2:continue
  m=re.fullmatch(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?",row[0][0],re.I)
  title,url=row[1]
  if not m or not title or not url:continue
  url=urljoin(URL,url)
  if not url.startswith("https://griffithobservatory.lacity.gov/planetarium/"):continue
  show=shows.setdefault(title,{"name":title,"url":url,"duration":previous.get(title,{}).get("duration",""),"weekday":[],"weekend":[]})
  time=f"{int(m[1])}:{m[2]} {m[3].upper()}M"
  if time not in show[group]:show[group].append(time)
 if not shows or any(not any(x[g] for x in shows.values()) for g in ("weekday","weekend")):
  raise ValueError("Both published schedule tables must parse before replacing the current timetable.")
 return list(shows.values())

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument("--allow-scan",action="store_true",help="Confirm you reviewed permission/terms for the official page");p.add_argument("--dry-run",action="store_true")
 args=p.parse_args()
 if not args.allow_scan:p.error("Review source terms, then run with --allow-scan.")
 if not allowed(URL):raise SystemExit("Robots permissions could not be confirmed; old schedule retained.")
 html,end=get(URL)
 if urlparse(end).hostname!=urlparse(URL).hostname:raise SystemExit("Unexpected redirect; old schedule retained.")
 assets=ROOT/"assets";d=json.loads((assets/"directory.json").read_text());f=json.loads((assets/"events.json").read_text())
 a=d["astronomy"]["planetarium"];a["shows"]=parse(html,a["shows"]);a["verified"]=datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
 for group in [d["astronomy"]["audit"],f["audit"]]:
  for audit in group:
   if audit["id"]=="griffith-planetarium":audit.update(status="checked",detail="Official showtime tables refreshed "+a["verified"]+". Confirm ticket prices and hours on the official site.")
 print(json.dumps(a["shows"],indent=2));print("Review prices, duration, hours and possible holiday timetable changes on "+URL)
 if args.dry_run:return
 (assets/"directory.json").write_text(json.dumps(d,ensure_ascii=False,indent=2)+"\n")
 (assets/"events.json").write_text(json.dumps(f,ensure_ascii=False,indent=2)+"\n")
 (assets/"launch-data.js").write_text("window.LA_DIRECTORY="+json.dumps(d,ensure_ascii=False,indent=2)+";\nwindow.LA_FEED="+json.dumps(f,ensure_ascii=False,indent=2)+";\n")
 print("Saved showtime update; redeploy this folder.")
if __name__=="__main__":main()
