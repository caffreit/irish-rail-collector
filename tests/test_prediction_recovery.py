import unittest
from scripts.prediction_recovery import compute_daily_peaks,forecast_at,recovered_after,summarize_horizon

class PredictionRecoveryTests(unittest.TestCase):
    def test_forecast_never_uses_snapshot_after_cutoff(self):
        def snap(t,pred):return {'finished':t,'raw_key':str(t),'rows':[{'locationtype':'S','locationorder':'2','locationcode':'B','scheduledarrival':'12:00:00','expectedarrival':pred,'arrival':None}]}
        import datetime as dt
        from scripts.audit_coverage import epoch
        target=epoch('2026-11-22','12:00:00')
        rows=[snap(target-330,'11:58:00'),snap(target-299,'12:00:00')]
        r=forecast_at(rows,'B',target,5,target)
        self.assertEqual(r['fetched'],target-330)
        self.assertEqual(r['error_seconds'],-120)
        self.assertIsNone(forecast_at([snap(target-481,'12:00:00')],'B',target,5,target))
        rows[0]['rows'][0]['arrival']='12:00:00'
        self.assertIsNone(forecast_at(rows,'B',target,5,target))

    def test_recovery_needs_continuity_and_sufficient_trains(self):
        good=lambda t:{'t':t,'active':10,'covered':8,'late':1}
        self.assertIsNotNone(recovered_after([good(t) for t in range(0,1801,120)],0))
        self.assertIsNone(recovered_after([good(0),good(1800)],0))
        self.assertIsNone(recovered_after([{**good(t),'active':3,'covered':3} for t in range(0,1801,120)],0))
        series=[good(t) for t in range(0,1801,120)];series[5]['covered']=7
        self.assertIsNone(recovered_after(series,0))

    def test_summarize_horizon_handles_empty_and_populated_rows(self):
        empty=summarize_horizon([],5)
        self.assertEqual(empty['n'],0)
        self.assertIsNone(empty['mean_absolute_seconds'])
        rows=[
            {'horizon':5,'service':'E101|2026-11-24','error_seconds':-30,'baseline_error_seconds':-120},
            {'horizon':5,'service':'E101|2026-11-24','error_seconds':90,'baseline_error_seconds':-240},
            {'horizon':10,'service':'E102|2026-11-24','error_seconds':150,'baseline_error_seconds':-300},
        ]
        s=summarize_horizon(rows,5)
        self.assertEqual(s['n'],2)
        self.assertEqual(s['journeys'],1)
        self.assertEqual(s['mean_absolute_seconds'],60.0)
        self.assertEqual(s['within_60_percent'],50.0)
        self.assertEqual(s['baseline_mean_absolute_seconds'],180.0)

    def test_daily_peaks_does_not_spill_recovery_into_next_morning(self):
        from scripts.audit_coverage import epoch
        # Peak on 25 Nov at 13:00, never recovers on 25 Nov, fresh on-time morning on 26 Nov at 06:00-06:40
        p25=[{'t':epoch('2026-11-25','13:00:00'),'active':10,'covered':10,'late':8,'total':120.0}]
        p26=[{'t':epoch('2026-11-26','06:00:00')+m*120,'active':10,'covered':10,'late':0,'total':2.0} for m in range(25)]
        daily,peak,rec=compute_daily_peaks(p25+p26,epoch('2026-11-26','22:00:00'))
        self.assertEqual(len(daily),2)
        self.assertEqual(peak['total'],120.0)
        self.assertIsNone(rec)
