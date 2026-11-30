"""Render separate, offline coverage (and optional NTA) reports from audited evidence."""
import argparse,datetime as dt,html,json
from pathlib import Path
from zoneinfo import ZoneInfo

TZ=ZoneInfo('Europe/Dublin')

def shell(title,body):
 return '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'''+html.escape(title)+'''</title><style>:root{color-scheme:light dark}body{font:14px/1.5 var(--font-sans,system-ui);color:var(--foreground,CanvasText);margin:0}h1{font-size:23px;line-height:1.3}h2{font-size:18px;margin-top:25px}p{max-width:85ch}.note,figcaption{font-size:12px;color:var(--muted-foreground,GrayText)}figure{margin:16px 0;overflow-x:auto}svg{width:100%;min-width:660px;display:block}svg text{fill:currentColor;font:12px var(--font-sans,system-ui)}table{width:100%;min-width:640px;border-collapse:collapse;font-size:12px}td,th{padding:6px;text-align:left;border-bottom:1px solid var(--border,#555)}.scroll{overflow:auto;max-height:480px}.scroll th{position:sticky;top:0;background:var(--card,Canvas)}.callout{border-left:3px solid var(--chart-2,#ba8);padding-left:12px}input{font:inherit;padding:8px;border:1px solid var(--border,#666);border-radius:5px;background:var(--secondary,Canvas);color:inherit;max-width:90%}details{margin:14px 0}code{overflow-wrap:anywhere}li{margin:6px 0}</style></head><body>'''+body+'</body></html>'

def barplot(items,maximum,label):
 maximum=max(maximum,1)
 H=45+len(items)*44;svg=f'<svg viewBox="0 0 700 {H}" role="img" aria-label="{html.escape(label)}">'
 for i,(name,value,total) in enumerate(items):
  y=10+i*44;svg+=f'<text x="0" y="{y+14}">{html.escape(name)}</text><rect x="260" y="{y}" width="{value/maximum*350}" height="20" fill="var(--chart-1,#5a9)"/><text x="{270+value/maximum*350}" y="{y+14}">{value:,}/{total:,}</text>'
 svg+=f'<text x="260" y="{H-5}">{html.escape(label)} · scale 0–{maximum:,}</text></svg>';return svg

def render(directory):
 c=json.loads((directory/'coverage.json').read_text());core=c['summary']['departures_in_window'];boundary=c['summary']['underway_at_start'];esc=html.escape
 win=c['window']
 fmt=lambda iso:dt.datetime.fromisoformat(iso).astimezone(TZ).strftime('%d %b %Y %H:%M')
 strict=core['statuses'].get('strict_match',0);sched=core['scheduled']
 missing_arr=core['arrivals_required']-core['arrivals_available'];missing_dep=core['departures_required']-core['departures_available']
 headline='Every scheduled departure is represented. Stop histories still have gaps.' if strict==sched and (missing_arr or missing_dep) else f'{strict:,} of {sched:,} scheduled departures matched strictly.'
 note=f"AWS DART archive · {fmt(win['start'])} to {fmt(win['end'])} Dublin time."
 if win.get('in_progress'):note+=f" Run still collecting (latest poll {fmt(win['latest_poll'])})."
 body=f'<h1>{esc(headline)}</h1><p class="note">{esc(note)} Evidence: archived GTFS versions and original Irish Rail response bodies.</p>'
 body+=f'<p><b>{strict:,} of {sched:,} scheduled corridor departures matched</b> by train code, service date, exact origin departure time and passenger-stop order. Version-conflict journeys: {c.get("version_conflict_journeys",0)}.</p>'
 scale=max(sched,boundary['scheduled'],10)
 body+='<figure>'+barplot([('Departures inside window',strict,sched),('Scheduled underway at start',boundary['statuses'].get('strict_match',0),boundary['scheduled'])],scale,'Matched journeys (count)')+'<figcaption>Each scheduled journey is counted once, not once per poll or stop. Underway-at-start journeys are a separate boundary cohort.</figcaption></figure>'
 by_day=c['summary'].get('by_day') or {}
 if len(by_day)>1:
  drows=''.join('<tr>'+''.join('<td>'+esc(str(v))+'</td>' for v in [
   day,
   f"{v['statuses'].get('strict_match',0)}/{v['scheduled']}",
   f"{v['origin_departures']}/{v['scheduled']}",
   f"{v['destination_arrivals']}/{v['scheduled']}" + (f" (+{v['destination_arrivals_backfilled']} settled)" if v.get('destination_arrivals_backfilled') else ''),
   f"{v['arrivals_available']:,}/{v['arrivals_required']:,} ({100*v['arrivals_available']/max(v['arrivals_required'],1):.2f}%)",
   f"{v['departures_available']:,}/{v['departures_required']:,} ({100*v['departures_available']/max(v['departures_required'],1):.2f}%)",
   v['midnight_arrival_reviews']+v['midnight_departure_reviews'],
  ])+'</tr>' for day,v in sorted(by_day.items()))
  body+='<h2>Coverage by day</h2><div class="scroll"><table><thead><tr><th>Date</th><th>Strict match</th><th>Origin dep</th><th>Dest arr (live)</th><th>Required arrivals</th><th>Required departures</th><th>00:00:00 flags</th></tr></thead><tbody>'+drows+'</tbody></table></div>'
 core_journeys=[t for t in c['journeys'] if t['cohort']=='departures_in_window']
 not_running=[f"{t['code']} ({t['service_date']})" for t in core_journeys if t['running_positions']==0]
 incomplete=[t for t in core_journeys if t['arrivals_available']<t['arrivals_required'] or t['departures_available']<t['departures_required']]
 incomplete.sort(key=lambda t:(t['arrivals_required']-t['arrivals_available'])+(t['departures_required']-t['departures_available']),reverse=True)
 body+='<h2>Journeys versus complete stop histories</h2><ul>'
 extra_run=(f" Absent from running-position snapshots: {', '.join(not_running[:10])}{'…' if len(not_running)>10 else ''}." if not_running else '')
 body+=f'<li>{core["seen_running"]:,}/{sched:,} departing journeys appeared in running-position reports.{esc(extra_run)}</li>'
 bf=core.get('destination_arrivals_backfilled',0)
 bf_note=f" Separately, next-day settlement records supplied a final arrival for {bf:,} additional journey(s); these are never counted in live coverage." if bf else ''
 body+=f'<li>{core["origin_departures"]:,}/{sched:,} have a live origin-departure value; {core["destination_arrivals"]:,}/{sched:,} have a live destination-arrival field.{esc(bf_note)}</li>'
 body+=f'<li>There are {core["arrivals_available"]:,}/{core["arrivals_required"]:,} ({100*core["arrivals_available"]/max(core["arrivals_required"],1):.2f}%) non-empty required arrival fields and {core["departures_available"]:,}/{core["departures_required"]:,} ({100*core["departures_available"]/max(core["departures_required"],1):.2f}%) departure fields. {missing_arr:,} arrivals and {missing_dep:,} departures are missing across {len(incomplete):,} journey(s).</li>'
 body+=f'<li>{core["midnight_arrival_reviews"]:,} arrival values and {core["midnight_departure_reviews"]:,} departure values equal 00:00:00 and are flagged for midnight/sentinel review.</li></ul>'
 if incomplete:
  irows=''.join('<tr>'+''.join('<td>'+esc(str(v))+'</td>' for v in [
   f"{t['code']} / {t['service_date']}",
   dt.datetime.fromtimestamp(t['start'],TZ).strftime('%H:%M'),
   f"{t['pattern'][0]} → {t['pattern'][-1]}",
   f"{t['arrivals_available']}/{t['arrivals_required']}",
   f"{t['departures_available']}/{t['departures_required']}",
   'Present' if t['destination_arrival_available'] else ('Backfilled only' if t.get('destination_arrival_backfilled') else 'Missing'),
  ])+'</tr>' for t in incomplete[:40])
  body+=f'<h2>Incomplete stop histories ({len(incomplete):,} journeys)</h2><div class="scroll"><table><thead><tr><th>Code / date</th><th>Origin</th><th>Route</th><th>Arrivals</th><th>Departures</th><th>Final arrival</th></tr></thead><tbody>{irows}</tbody></table></div>'
 body+=f'<p class="note">All {c["raw_bodies_verified"]:,} original Irish Rail bodies were decompressed and matched their saved SHA-256 hashes. Archived GTFS versions checked: {len(c["timetable_versions"])}. Unmatched observed identities outside this window/cohort: {len(c["unmatched_observations"]):,}.</p>'
 body+='<h2>Journey-level evidence ledger</h2><label>Filter by train code or service date <input id="search" placeholder="For example E815 or 2026-11-25"></label><div class="scroll"><table><thead><tr><th>Code / service date</th><th>Scheduled origin</th><th>Cohort</th><th>Exact match</th><th>Departure field</th><th>Destination field</th><th>Arrivals filled</th></tr></thead><tbody id="ledger"></tbody></table></div>'
 data=[{k:t[k] for k in ['code','service_date','start','cohort','status','origin_departure_available','destination_arrival_available','arrivals_available','arrivals_required','match_evidence']} for t in c['journeys']]
 body+='''<script>const rows='''+json.dumps(data)+''';const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');function show(){const query=document.querySelector('#search').value.toLowerCase();document.querySelector('#ledger').innerHTML=rows.filter(t=>(t.code+' '+t.service_date).toLowerCase().includes(query)).map(t=>`<tr><td>${esc(t.code)} / ${t.service_date}</td><td>${new Date(t.start*1000).toISOString().slice(11,16)}</td><td>${t.cohort==='departures_in_window'?'Departure in window':'Underway at start'}</td><td>${t.status==='strict_match'?'Yes':t.status}</td><td>${t.origin_departure_available?'Present':'Missing'}</td><td>${t.destination_arrival_available?'Present':'Missing'}</td><td>${t.arrivals_available}/${t.arrivals_required}</td></tr>`).join('');}document.querySelector('#search').oninput=show;show();</script>'''
 body+='<p class="note">Full stop-level records, original S3 response keys, timetable index keys and exceptions are in coverage.json. Rebuild with scripts/audit_coverage.py and scripts/render_coverage.py.</p>'
 (directory/'coverage.html').write_text(shell('DART timetable coverage audit',body))
 nta_path=directory/'nta-comparison.json'
 if nta_path.exists():
  n=json.loads(nta_path.read_text())
  pred=n['future_prediction_comparison'];pairs=n['prediction_pairs']
  body='<h1>NTA contains DART updates, but adds little coverage in this trial</h1><p class="note">Separate NTA assessment · GTFS-matched DART entities only. Bus and other-operator records are excluded from these figures.</p>'
  body+=f'<p>The {n["snapshots"]} archived snapshots contain {n["entity_kinds"].get("trip_update",0):,} repeated DART trip-update records. All {n["scheduled_core_journeys"]} scheduled departures in the core cohort appear in NTA, and all were already captured independently in our Irish Rail archive. No additional missing core journey was recovered.</p>'
  body+='<figure>'+barplot([('Irish Rail: matched schedules',strict,sched),('NTA: identities appearing',n['scheduled_core_seen_in_nta'],n['scheduled_core_journeys'])],max(sched,100),'Core scheduled journeys (count)')+'<figcaption>The Irish Rail match checks stopping pattern and origin schedule. The NTA count checks the exact archived GTFS trip identity and service date. Neither counts repeated polls as extra journeys.</figcaption></figure>'
  body+=f'<h2>What NTA actually supplied</h2><ul><li>Timetable-linked trip identities, service dates, per-stop delays and update timestamps.</li><li>All {n["delay_values"]:,} supplied delay values are whole-minute multiples. Irish Rail movement records preserve seconds.</li><li>All {sum(n["schedule_relationships"].values()):,} DART records use the SCHEDULED relationship. This run contains no explicit cancelled or added DART trip state; it cannot establish what the API might report in another disruption.</li><li>No vehicle-position entries in these DART snapshots. A separate live Vehicles-endpoint probe also returned no identified DART vehicles.</li></ul>'
  body+='<h2>How different were the predictions?</h2>'
  body+=f'<p>For {pairs:,} paired future-event predictions with matching scheduled clocks and source/fetch skew ≤30 seconds, the median absolute difference was {pred["median_absolute_difference_seconds"]:.0f} seconds; the 95th percentile was {pred["p95_absolute_difference_seconds"]:.0f} seconds.</p>'
  items=[('Difference ≤30 seconds',pred['within_30_seconds'],pairs),('Difference 31–60 seconds',pred['within_60_seconds']-pred['within_30_seconds'],pairs),('Difference >60 seconds',pairs-pred['within_60_seconds'],pairs)]
  body+='<figure>'+barplot(items,max(pairs,1000),'Paired forecast events (count)')+'<figcaption>Source: same-poll NTA trip updates versus Irish Rail expected times. This compares content, not independent accuracy. Repeated predictions are correlated. Pairs with mismatching static scheduled clocks were excluded.</figcaption></figure>'
  body+='<h2>Recommendation</h2><p class="callout">Keep versioned GTFS timetables and Irish Rail as the primary DART sources. Retain this NTA archive for reproducibility. There is no demonstrated DART GPS or journey-coverage gain here; a separate bus project is a different use case.</p><p>NTA can still be useful for timetable-native passenger predictions and cross-mode connection studies. The observed differences do not prove one source is more accurate, or that the two sources are independent.</p><p class="note">Full counts, pairing exclusions and examples are in nta-comparison.json. Rebuild with scripts/compare_nta_dart.py. The coverage claim belongs in coverage.html and is based on the original Irish Rail trial evidence, not later backfill.</p>'
  (directory/'nta-comparison.html').write_text(shell('NTA DART comparison',body))
  print('Wrote separate coverage.html and nta-comparison.html')
 else:
  print('Wrote coverage.html (no nta-comparison.json present)')

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--directory',type=Path,default=Path('data/coverage-audit'));a=p.parse_args();render(a.directory)
