import contextlib,gzip,hashlib,io,json,tempfile,unittest
from pathlib import Path
from scripts.audit_coverage import audit,epoch,around,match_pattern_and_departure,passenger

class CoverageTests(unittest.TestCase):
    def rows(self):
        return [
          {'locationcode':'MHIDE','locationtype':'O','locationorder':'1','scheduleddeparture':'23:30:00'},
          {'locationcode':'PERSE','locationtype':'S','locationorder':'2'},
          {'locationcode':'PERSE','locationtype':'T','locationorder':'3'},
          {'locationcode':'GSTNS','locationtype':'D','locationorder':'4'},
        ]
    def test_code_identity_needs_exact_origin_and_stopping_pattern(self):
        trip={'start':epoch('2026-11-21','23:30:00'),'pattern':['MHIDE','PERSE','GSTNS']}
        self.assertEqual(match_pattern_and_departure(trip,self.rows()),0)
        wrong_time=self.rows();wrong_time[0]['scheduleddeparture']='23:31:00'
        self.assertIsNone(match_pattern_and_departure(trip,wrong_time))
        wrong_destination=self.rows();wrong_destination[-1]['locationcode']='BRAY'
        self.assertIsNone(match_pattern_and_departure(trip,wrong_destination))
        missing_origin=self.rows()[1:]
        self.assertIsNone(match_pattern_and_departure(trip,missing_origin))
    def test_duplicate_operational_point_is_not_an_extra_passenger_stop(self):
        self.assertEqual([r['locationcode'] for r in passenger(self.rows())],['MHIDE','PERSE','GSTNS'])
    def test_gtfs_after_midnight_uses_next_day_without_changing_service_date(self):
        self.assertEqual(epoch('2026-11-21','24:15:00'),epoch('2026-11-22','00:15:00'))
        self.assertEqual(around('00:00:00',epoch('2026-11-21','24:01:00')),epoch('2026-11-22','00:00:00'))
    def test_consecutive_weekdays_with_same_code_and_clock_match_strictly(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);obj=d/'objects';prefix='weeks/test'
            idx_key='timetables/irish-rail/test/rail-index.json'
            (obj/idx_key).parent.mkdir(parents=True,exist_ok=True)
            index={
                'feed_info':[{'feed_start_date':'20261123','feed_end_date':'20261130'}],
                'routes':{'r1':{'route_short_name':'DART'}},
                'station_mapping':{'s1':{'code':'MHIDE'},'s2':{'code':'GSTNS'}},
                'calendar':{'svc':{'monday':'1','tuesday':'1','wednesday':'1','thursday':'1','friday':'1','saturday':'0','sunday':'0','start_date':'20261123','end_date':'20261130'}},
                'exceptions':{},
                'trips':{'t1':{'trip_id':'t1','route_id':'r1','service_id':'svc','trip_short_name':'E108','scope':'corridor','stops':[
                    {'stop_id':'s1','arrival_time':'08:00:00','departure_time':'08:00:00','pickup_type':'0','drop_off_type':'0'},
                    {'stop_id':'s2','arrival_time':'09:00:00','departure_time':'09:00:00','pickup_type':'0','drop_off_type':'0'},
                ]}}
            }
            (obj/idx_key).write_text(json.dumps(index))
            polls_dir=obj/prefix/'polls'/'2026-11-24'
            polls_dir.mkdir(parents=True,exist_ok=True)
            for idx,(day_iso,day_lbl) in enumerate([('2026-11-24','24 Nov 2026'),('2026-11-25','25 Nov 2026')]):
                xml=f'''<ArrayOfObjTrainMovements><objTrainMovements><TrainCode>E108</TrainCode><TrainDate>{day_lbl}</TrainDate><LocationCode>MHIDE</LocationCode><LocationType>O</LocationType><LocationOrder>1</LocationOrder><ScheduledDeparture>08:00:00</ScheduledDeparture><Departure>08:00:30</Departure></objTrainMovements><objTrainMovements><TrainCode>E108</TrainCode><TrainDate>{day_lbl}</TrainDate><LocationCode>GSTNS</LocationCode><LocationType>D</LocationType><LocationOrder>2</LocationOrder><ScheduledArrival>09:00:00</ScheduledArrival><Arrival>09:01:00</Arrival></objTrainMovements></ArrayOfObjTrainMovements>'''.encode()
                raw_key=f'{prefix}/raw/irishrail/{day_iso}/09/m{idx}.gz'
                (obj/raw_key).parent.mkdir(parents=True,exist_ok=True)
                (obj/raw_key).write_bytes(gzip.compress(xml))
                t=epoch(day_iso,'09:05:00')
                poll={'observed_at':t,'timetable_index_key':idx_key,'requests':[{'source':'irishrail','url':'https://api.irishrail.ie/realtime/realtime.asmx/getTrainMovementsXML','started':t-1,'finished':t,'raw_key':raw_key,'sha256':hashlib.sha256(xml).hexdigest(),'error':None}]}
                (polls_dir/f'{int(t*1000)}.json').write_text(json.dumps(poll))
            (d/'receipt.json').write_text(json.dumps({'start':'2026-11-24T00:00:00+00:00','discovery_ends':'2026-11-25T23:59:59+00:00','tail_ends':'2026-11-26T02:00:00+00:00'}))
            (d/'inventory.json').write_text(json.dumps({'prefix':prefix,'timetable_indexes':[idx_key]}))
            with contextlib.redirect_stdout(io.StringIO()):
                out,_,_,_,_=audit(d,'2026-11-25T23:59:59+00:00')
            self.assertEqual(out['summary']['departures_in_window']['statuses'],{'strict_match':2})

if __name__=='__main__':unittest.main()
