"""Reproducible prediction scoring and as-of delay recovery from saved trial bodies."""
import argparse,bisect,collections,contextlib,datetime as dt,gzip,html,io,json,statistics,sys,urllib.parse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.audit_coverage import audit,expected,epoch,around,passenger,TZ
from dart_trial import parse_rows,service_key


def forecast_at(snapshots,station,actual,horizon,scheduled,max_age=180):
    cutoff=actual-horizon*60
    candidates=[s for s in snapshots if s['finished']<=cutoff]
    if not candidates:return None
    snap=max(candidates,key=lambda s:s['finished'])
    if cutoff-snap['finished']>max_age:return None
    row=next((r for r in passenger(snap['rows']) if r['locationcode'].strip()==station and r['locationtype']!='O'),None)
    if not row or row.get('arrival') or not row.get('expectedarrival') or row['expectedarrival']=='00:00:00':return None
    if not row.get('scheduledarrival') or around(row['scheduledarrival'],scheduled)!=scheduled:return None
    predicted=around(row['expectedarrival'],scheduled)
    return {'error_seconds':predicted-actual,'baseline_error_seconds':scheduled-actual,'fetched':snap['finished'],'lead_minutes':(actual-snap['finished'])/60,'raw_key':snap['raw_key']}


def recovered_after(polls,peak_t):
    first=None;last=None
    for p in polls:
        if p['t']<peak_t:continue
        eligible=p['active']>=5 and p['covered']/p['active']>=.8
        good=eligible and (p['covered']-p['late'])/p['covered']>=.8
        if not good:first=None
        elif first is None or (last is not None and p['t']-last>300):first=p['t']
        if good and p['t']-first>=1800:return {'began':first,'confirmed':p['t'],'minutes_from_peak':(first-peak_t)/60}
        last=p['t']
    return None


def compute_daily_peaks(series,win_end):
    poll_days=sorted({dt.datetime.fromtimestamp(p['t'],TZ).date() for p in series if p['t']<win_end and 6<=dt.datetime.fromtimestamp(p['t'],TZ).hour<22})
    daily_peaks=[]
    for day in poll_days:
        day_start=dt.datetime.combine(day,dt.time(6,0),TZ).timestamp()
        day_end=dt.datetime.combine(day,dt.time(22,0),TZ).timestamp()
        day_cutoff=min(day_end,win_end)
        day_polls=[p for p in series if day_start<=p['t']<day_cutoff]
        day_elig=[p for p in day_polls if p['active']>=5 and p['covered']/p['active']>=.8]
        dpeak=max(day_elig,key=lambda p:p['total']) if day_elig else None
        # Evaluate same-day recovery up to 01:00 next morning so overnight service
        # shutdowns do not masquerade as recovery the following morning.
        service_end=day_end+3*3600
        drec=recovered_after([p for p in series if p['t']<=service_end],dpeak['t']) if dpeak else None
        daily_peaks.append({'date':day.isoformat(),'start_epoch':day_start,'end_epoch':day_end,'cutoff_epoch':day_cutoff,'daytime_polls':len(day_polls),'eligible_polls':len(day_elig),'peak':dpeak,'recovery':drec})
    best=max((d for d in daily_peaks if d['peak']),key=lambda d:d['peak']['total'],default=None)
    return daily_peaks,(best['peak'] if best else None),(best['recovery'] if best else None)


def summarize_horizon(scored,horizon):
    rows=[s for s in scored if s['horizon']==horizon];errors=[s['error_seconds'] for s in rows];absolute=[abs(s) for s in errors]
    return {'horizon':horizon,'n':len(rows),'journeys':len({r['service'] for r in rows}),'mean_absolute_seconds':statistics.mean(absolute) if absolute else None,'median_absolute_seconds':statistics.median(absolute) if absolute else None,'within_60_percent':100*sum(a<=60 for a in absolute)/len(rows) if rows else None,'mean_signed_seconds':statistics.mean(errors) if rows else None,'baseline_mean_absolute_seconds':statistics.mean(abs(r['baseline_error_seconds']) for r in rows) if rows else None}


def analyse(directory,end_iso=None):
    with contextlib.redirect_stdout(io.StringIO()):coverage,evidence,indexes,polls,_=audit(directory,end_iso)
    core=[t for t in coverage['journeys'] if t['cohort']=='departures_in_window' and t['status']=='strict_match']
    plans={}
    for idx_key,index in indexes.items():
        dates=sorted({t['service_date'] for t in core if idx_key in t.get('versions',[])})
        for date in dates:
            for t in expected(index,dt.date.fromisoformat(date)):
                plans[(t['code'],t['service_date'],t['start'])]=t
    scored=[];excluded=collections.Counter();ground_events=0
    for t in core:
        key=tuple(t['observed_key']);ev=evidence[key];trip=plans[(t['code'],t['service_date'],t['start'])]
        for station,stop in zip(trip['pattern'][1:],trip['stops'][1:]):
            actual=ev['actuals'].get(station+'|arrival')
            if not actual:excluded['missing_final_actual']+=1;continue
            if actual['midnight_review']:excluded['midnight_value_review']+=1;continue
            scheduled=epoch(t['service_date'],stop['arrival_time']);a=around(actual['value'],scheduled)
            if a>actual['finished']+120 or abs(a-scheduled)>10800:excluded['implausible_actual']+=1;continue
            ground_events+=1
            for horizon in [5,10,20]:
                f=forecast_at(ev['snapshots'],station,a,horizon,scheduled)
                if f:scored.append({'service':key[0]+'|'+key[1],'service_date':t['service_date'],'station':station,'horizon':horizon,'actual':a,'actual_raw_key':actual['raw_key'],**f})
                else:excluded[str(horizon)+'min_no_eligible_forecast']+=1
    summaries=[summarize_horizon(scored,h) for h in [5,10,20]]
    service_days=sorted({t['service_date'] for t in core})
    summary_by_day={d:[summarize_horizon([s for s in scored if s['service_date']==d],h) for h in [5,10,20]] for d in service_days}
    # Running cohorts come from the actual position response. Movement forecasts
    # must have been fetched already and cannot be newer than that response.
    timelines={}
    for key,e in evidence.items():
        vals=[]
        for snap in sorted(e['snapshots'],key=lambda s:s['finished']):
            delay=None
            for typ,field in [('N','arrival'),('C','departure')]:
                candidates=sorted((r for r in snap['rows'] if r.get('stoptype')==typ and r.get('locationtype')!='T'),key=lambda r:int(r['locationorder']))
                for r in candidates:
                    sched=r.get('scheduled'+field);pred=r.get('expected'+field)
                    if sched and pred and pred!='00:00:00':
                        base=around(sched,snap['finished']);delay=(around(pred,base)-base)/60;break
                if delay is not None:break
            vals.append((snap['finished'],delay))
        timelines[key]=([v[0] for v in vals],vals)
    ids={tuple(t['observed_key']) for t in coverage['journeys'] if t['status']=='strict_match'};series=[]
    win_start=dt.datetime.fromisoformat(coverage['window']['start']).timestamp()
    win_end=dt.datetime.fromisoformat(coverage['window']['end']).timestamp()
    for p in polls:
        for req in p['requests']:
            if req['source']!='irishrail' or 'getCurrentTrainsXML' not in req['url'] or not req.get('raw_key') or req.get('error'):continue
            now=req['finished']
            if now<win_start or now>win_end+7200:continue
            rows=parse_rows(gzip.decompress((directory/'objects'/req['raw_key']).read_bytes()));active=0;values=[]
            for r in rows:
                key=service_key(r)
                if key not in ids or r.get('trainstatus')!='R':continue
                active+=1;times,vals=timelines.get(key,([],[]));pos=bisect.bisect_right(times,now)-1
                if pos>=0 and now-times[pos]<=300 and vals[pos][1] is not None:values.append(vals[pos][1])
            series.append({'t':now,'active':active,'covered':len(values),'late':sum(v>5 for v in values),'total':sum(max(0,v) for v in values)})
    daily_peaks,peak,recovery=compute_daily_peaks(series,win_end)
    start_str=dt.datetime.fromisoformat(coverage['window']['start']).astimezone(TZ).strftime('%d %b %Y %H:%M')
    end_str=dt.datetime.fromisoformat(coverage['window']['end']).astimezone(TZ).strftime('%d %b %Y %H:%M')
    out={'window':coverage['window'],'core_journeys':len(core),'ground_truth_arrivals':ground_events,'scored':scored,'summary':summaries,'summary_by_day':summary_by_day,'excluded':dict(excluded),'polls':series,'daily_peaks':daily_peaks,'peak':peak,'recovery':recovery,'scope':f'{len(core)} timetable-matched departures ({start_str} to {end_str} Dublin time). Original automatic reported times are the reference; no independent physical ground truth and no later backfill.'}
    (directory/'prediction-recovery.json').write_text(json.dumps(out,indent=2));return out


def render(data,path):
    from scripts.render_coverage import shell
    def fmt_time(t):return dt.datetime.fromtimestamp(t,TZ).strftime('%d %b %H:%M')
    def fmt_date(iso):return dt.datetime.fromisoformat(iso).astimezone(TZ).strftime('%d %b %Y %H:%M')
    win=data['window']
    span=f"{fmt_date(win['start'])} to {fmt_date(win['end'])} Dublin time"
    rows=''.join('<tr>'+''.join('<td>'+str(v)+'</td>' for v in [r['horizon'],f"{r['n']:,}",f"{r['journeys']:,}",round(r['mean_absolute_seconds'],1) if r['n'] else 'n/a',round(r['median_absolute_seconds'],1) if r['n'] else 'n/a',round(r['baseline_mean_absolute_seconds'],1) if r['n'] else 'n/a',str(round(r['within_60_percent'],1))+'%' if r['n'] else 'n/a'])+'</tr>' for r in data['summary'])
    body=f'<h1>How useful are the arrival predictions?</h1><p>Irish Rail DART archive, {html.escape(span)} ({data.get("core_journeys",0):,} matched departures). Each stop is scored once per forecast horizon against its final reported arrival. Automatic source times are the reference, so this measures agreement with those times.</p><table><thead><tr><th>Minutes before arrival</th><th>Scored stops</th><th>Journeys</th><th>Prediction MAE (s)</th><th>Prediction median AE (s)</th><th>Timetable MAE (s)</th><th>Within 1 minute</th></tr></thead><tbody>'+rows+'</tbody></table>'
    body+='<figure><svg id="accuracy" viewBox="0 0 700 230" aria-label="Mean absolute arrival prediction error by horizon"></svg><figcaption>Lower is better. Prediction and timetable use the same stops at each horizon. The eligible stops differ between horizons; this is not a controlled comparison of an identical cohort.</figcaption></figure>'
    daily_peaks=data.get('daily_peaks') or []
    summary_by_day=data.get('summary_by_day') or {}
    if len(summary_by_day)>1 or len(daily_peaks)>1:
        peak_map={d['date']:d for d in daily_peaks}
        all_days=sorted(set(summary_by_day)|set(peak_map))
        drows=[]
        for d in all_days:
            by_h={r['horizon']:r for r in summary_by_day.get(d,[])}
            r5,r10,r20=by_h.get(5,{}),by_h.get(10,{}),by_h.get(20,{})
            dp=peak_map.get(d,{});pk=dp.get('peak');rc=dp.get('recovery')
            pk_txt=f"{pk['total']:.1f} min at {fmt_time(pk['t'])[7:]} ({pk['late']} late)" if pk else 'n/a'
            rc_txt=f"{rc['minutes_from_peak']:.0f} min" if rc else ('none' if pk else 'n/a')
            drows.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in [
                d,
                f"{r5.get('n',0):,}" if r5.get('n') else '0',
                f"{r5['mean_absolute_seconds']:.1f}s" if r5.get('n') else 'n/a',
                f"{r5['baseline_mean_absolute_seconds']:.1f}s" if r5.get('n') else 'n/a',
                f"{r5['within_60_percent']:.1f}%" if r5.get('n') else 'n/a',
                f"{r10['mean_absolute_seconds']:.1f}s" if r10.get('n') else 'n/a',
                f"{r20['mean_absolute_seconds']:.1f}s" if r20.get('n') else 'n/a',
                pk_txt,
                rc_txt,
            ])+'</tr>')
        body+='<h2>Day-by-day breakdown</h2><div class="scroll"><table><thead><tr><th>Date</th><th>5m stops</th><th>5m pred MAE</th><th>5m sched MAE</th><th>5m ≤1m</th><th>10m pred MAE</th><th>20m pred MAE</th><th>Daytime peak delay</th><th>Recovery</th></tr></thead><tbody>'+''.join(drows)+'</tbody></table></div>'
    body+='<details><summary>Scoring rules and missing data</summary><p>Use the most recent movement snapshot fetched at or before 5, 10 or 20 minutes before the reported arrival. It must be no more than three minutes old at that cutoff, and its actual-arrival field must still be empty. The arrival schedule must match the archived GTFS. This excludes forecasts fetched after the cutoff, already reported arrivals, missing records and suspicious midnight values. Stops on a journey are correlated; these are descriptive statistics without confidence intervals.</p><pre>'+html.escape(json.dumps(data['excluded'],indent=2))+'</pre><p>'+f"{data['ground_truth_arrivals']:,}"+' valid reported arrivals were available before forecast-availability filtering. Forecast horizon is defined retrospectively relative to the final reported arrival. Scheduled arrival is the baseline forecast.</p></details>'
    peak=data['peak'];recovery=data['recovery']
    body+='<h2>When does the network settle after a delay peak?</h2>'
    if peak:
        body+=f'<p>The largest well-covered daytime forecast-delay peak in this dataset was at <b>{fmt_time(peak["t"])}</b>: {peak["total"]:.1f} positive train-minutes across {peak["covered"]} of {peak["active"]} running trains; {peak["late"]} were more than five minutes late.</p>'
        body+=f'<p>The recovery proxy first began at {fmt_time(recovery["began"])}, {recovery["minutes_from_peak"]:.0f} minutes after the peak, and was confirmed at {fmt_time(recovery["confirmed"])}.</p>' if recovery else '<p>No sustained recovery meeting the rule was established before the observations ended.</p>'
    peak_date=dt.datetime.fromtimestamp(peak['t'],TZ).date().isoformat() if peak else (daily_peaks[0]['date'] if daily_peaks else '')
    day_opts=''.join(f'<option value="{html.escape(d["date"])}"{" selected" if d["date"]==peak_date else ""}>{html.escape(d["date"])}</option>' for d in daily_peaks)
    body+=f'<label>Day <select id="day">{day_opts}</select></label> &nbsp; <label>Plot <select id="measure"><option value="total">Positive forecast delay, train-minutes</option><option value="late">Running trains more than 5 minutes late</option><option value="covered">Running trains with a fresh forecast</option></select></label><figure><svg id="network" viewBox="0 0 700 260" aria-label="Network delay through the day"></svg><figcaption id="netcap">06:00–22:00 Dublin time. Gaps indicate fewer than five running trains or forecasts covering less than 80% of them. Hover over a point for counts.</figcaption></figure>'
    body+='<p class="callout">Recovery means at least 80% of trains with a fresh forecast are no more than five minutes late, continuously for at least 30 minutes. Each sample needs five running trains and 80% forecast coverage; gaps longer than five minutes reset the clock. The train cohort changes. This describes network conditions, without establishing a physical traffic jam or its cause.</p><p class="note">A train’s delay comes from its next arrival forecast, or its current departure forecast when no next arrival is present. Only snapshots already fetched at each position report are used, with a maximum age of five minutes. Source fetch times can differ from source measurement times. Missing trains remain visible in coverage counts and never become zero-delay trains.</p>'
    display={k:data[k] for k in ['summary','polls','peak','recovery','daily_peaks']}
    body+='''<script>const d='''+json.dumps(display)+''';const NS='http://www.w3.org/2000/svg';function el(tag,a,text){let n=document.createElementNS(NS,tag);for(let k in a)n.setAttribute(k,a[k]);if(text!==undefined)n.textContent=text;return n}const acc=document.querySelector('#accuracy'),maximum=Math.max(1,...d.summary.flatMap(r=>[r.mean_absolute_seconds||0,r.baseline_mean_absolute_seconds||0]));d.summary.forEach((r,i)=>{let y=15+i*65;acc.append(el('text',{x:0,y:y+18},r.horizon+' minutes'));[['mean_absolute_seconds','var(--chart-1,#5a9)'],['baseline_mean_absolute_seconds','var(--chart-2,#c96)']].forEach(([key,color],j)=>{let value=r[key]||0;acc.append(el('rect',{x:110,y:y+j*23,width:value/maximum*450,height:18,fill:color}),el('text',{x:120+value/maximum*450,y:y+j*23+14},value.toFixed(1)+'s'))})});acc.append(el('text',{x:110,y:225},'First bar: prediction. Second bar: timetable. Mean absolute error.'));const svg=document.querySelector('#network');function plot(){svg.replaceChildren();const daySel=document.querySelector('#day').value,meta=(d.daily_peaks||[]).find(x=>x.date===daySel);if(!meta)return;const series=d.polls.filter(p=>p.t>=meta.start_epoch&&p.t<(meta.cutoff_epoch||meta.end_epoch));if(!series.length)return;const key=document.querySelector('#measure').value,left=meta.start_epoch,right=meta.end_epoch,max=Math.max(1,...series.map(p=>p[key])),x=t=>45+(t-left)/(right-left)*630,y=v=>220-v/max*180;[0,max/2,max].forEach(v=>svg.append(el('line',{x1:45,y1:y(v),x2:680,y2:y(v),stroke:'var(--border,#555)'}),el('text',{x:0,y:y(v)+4},v.toFixed(0))));for(let h=6;h<=22;h+=2)svg.append(el('text',{x:x(left+(h-6)*3600)-12,y:245},h+':00'));let previous=null;for(let p of series){if(p.active<5||p.covered/p.active<.8){previous=null;continue}if(previous&&p.t-previous.t<=300)svg.append(el('line',{x1:x(previous.t),y1:y(previous[key]),x2:x(p.t),y2:y(p[key]),stroke:'var(--chart-1,#5a9)','stroke-width':2}));let dot=el('circle',{cx:x(p.t),cy:y(p[key]),r:2,fill:'var(--chart-1,#5a9)'});dot.append(el('title',{},new Date(p.t*1000).toISOString().slice(11,16)+': '+p[key].toFixed(1)+'; '+p.covered+'/'+p.active+' covered; '+p.late+' >5 min late'));svg.append(dot);previous=p}if(meta.peak)svg.append(el('line',{x1:x(meta.peak.t),x2:x(meta.peak.t),y1:30,y2:220,stroke:'var(--chart-2,#c96)','stroke-dasharray':'4 4'}));document.querySelector('#netcap').textContent=meta.date+', 06:00–22:00 Dublin time. Gaps indicate fewer than five running trains or forecasts covering less than 80% of them. Hover over a point for counts.';}document.querySelector('#measure').onchange=plot;document.querySelector('#day').onchange=plot;plot();</script>'''
    page=shell('DART prediction accuracy and delay recovery',body).replace('<style>','<style>:root{color-scheme:light dark}').replace('var(--foreground,#ddd)','var(--foreground,CanvasText)').replace('var(--muted-foreground,#999)','var(--muted-foreground,GrayText)')
    path.write_text(page)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--directory',type=Path,default=Path('data/coverage-audit'));p.add_argument('--end',default=None,help='Optional ISO cutoff timestamp for departures');args=p.parse_args();data=analyse(args.directory,args.end);render(data,args.directory/'prediction-recovery.html');print(json.dumps({k:data[k] for k in ['summary','excluded','peak','recovery','daily_peaks']},indent=2))
