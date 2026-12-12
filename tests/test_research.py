"""Behavioral regressions for real acquisition and the proposal's research contract."""
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from zipfile import ZipFile
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.config import ROOT, Settings
from app.main import create_app
from app.models.evaluation import IndexRating
from app.models.collection import CollectionRequest
from app.prompts.rubrics import INDICES_METADATA
from app.services.mllm_service import evaluate_pair
from app.services.remote_imagery_service import google_metadata, validate_download_url
from app.services.sampling_service import haversine_distance
from app.services.stats_service import calculate_prediction_metrics, calculate_quadratic_weighted_kappa, calculate_ordinal_krippendorff_alpha, validation_report
from app.services.spatial_service import calculate_global_morans_i, calculate_getis_ord_gi
from app.static.research import run_point_text


def test_image(color='navy', width=640):
    image = Image.new('RGB',(width,width),color)
    ImageDraw.Draw(image).rectangle((20,20,width//2,width//2),fill='white')
    out=io.BytesIO();image.save(out,'PNG');return out.getvalue()


def ratings(score=3):
    return {**{k:dict(score=score,is_judgeable=True,reason='شاهد قابل مشاهده') for k in INDICES_METADATA},
        'overall_quality':score,'visual_evidence_summary':'شرح مستقل شواهد تصویر'}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='geoai-test-')
        test_stations_path = Path(self.tmp.name) / 'stations.json'
        test_stations_path.write_text(json.dumps([{
            'station_id': 'TEST_STATION',
            'station_name_fa': 'ایستگاه آزمایشی',
            'city': 'Tehran',
            'center_lat': 35.702,
            'center_lon': 51.4245,
            'point_prefix': 'TST',
            'sampling_step_meters': 30,
            'geometry_status': 'schematic_pilot_requires_verification',
            'corridors': [{
                'segment_id': 'SEG_TEST',
                'street_name': 'خیابان آزمایشی',
                'start': [35.702, 51.4245],
                'end': [35.702, 51.43],
                'sidewalk': 'NORTH',
                'headings': [90, 270]
            }]
        }], ensure_ascii=False), encoding='utf-8')
        self.config=Settings(data_dir=Path(self.tmp.name),stations_file=test_stations_path,google_api_key='',ai_backend='disabled')
        self.app=create_app(self.config);self.client=TestClient(self.app)
        self.service=self.app.state.collection
        self.sid=self.service.registry.stations[0]['station_id']
        self.point=self.service.registry.points(self.sid)[2]

    def tearDown(self):
        self.client.close();self.tmp.cleanup()

    def upload(self,content=None,**overrides):
        fields=dict(station_id=self.sid,point_id=self.point['point_id'],source='GOOGLE_STREETVIEW',azimuth_heading=90,
            source_url='https://www.google.com/maps/test-panorama',image_latitude=self.point['latitude'],
            image_longitude=self.point['longitude'],attribution='ناشر آزمایشی',license_note='فقط fixture آزمون')
        fields.update(overrides)
        return self.client.post('/api/images/upload',data=fields,files={'file':('scene.png',test_image() if content is None else content,'image/png')})

    def accept(self,image_id,split='validation'):
        return self.client.post(f'/api/images/{image_id}/review',json=dict(status='ACCEPTED',sidewalk_visible=True,
            location_verified=True,privacy_checked=True,rights_confirmed=True,dataset_split=split,notes='کنترل fixture آزمون'))

    def test_legacy_is_retained_but_excluded(self):
        self.assertEqual(self.service.repo.images(),[])
        archive=json.loads((Path(self.tmp.name)/'legacy_unverified.json').read_text(encoding='utf-8'))
        self.assertEqual(len(archive['images']),9)
        self.assertEqual(len(archive['evaluations']),36)

    def test_rtl_pages_and_empty_research(self):
        for url in ('/','/survey'):
            response=self.client.get(url)
            self.assertEqual(response.status_code,200)
            self.assertIn('lang="fa" dir="rtl"',response.text)
        report=self.client.get(f'/api/stations/{self.sid}/validation').json()
        self.assertIsNone(report['groups']['CITIZEN']['overall_quality']['base']['mae'])

    def test_point_bundle_and_runner_keep_views_together_and_resume(self):
        selected = []
        for color, heading in [('navy', 90), ('green', 180)]:
            image = self.upload(test_image(color), azimuth_heading=heading).json()['image']
            self.accept(image['image_id'], split='pilot').raise_for_status()
            selected.append(image['image_id'])
        self.upload(test_image('red'), azimuth_heading=270).raise_for_status()
        point_id = self.point['point_id']
        target = 'ضلع جنوبی خیابان'
        response = self.client.post(f'/api/stations/{self.sid}/point-text-bundle', json={'points': {point_id: target}})
        self.assertEqual(response.status_code, 200, response.text)
        bundle = Path(self.tmp.name) / 'batch.zip'
        bundle.write_bytes(response.content)
        with ZipFile(bundle) as archive:
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(len(manifest['points']), 1)
            point = manifest['points'][0]
            self.assertEqual(point['target_sidewalk'], target)
            self.assertEqual([view['image_id'] for view in point['views']], selected)
            self.assertEqual(len(archive.namelist()), 3)
            for view in point['views']:
                self.assertEqual(hashlib.sha256(archive.read(view['path'])).hexdigest(), view['sha256'])

        result_path = Path(self.tmp.name) / 'point-text-results.json'
        model_reply = MagicMock()
        model_reply.json.return_value = {'done_reason': 'stop', 'response': json.dumps({
            'description_fa': 'بخشی از کف پیاده‌رو در نمای V1 دیده می‌شود.',
            'unjudgeable_fa': 'ادامهٔ مسیر از قاب بیرون است.',
            'evidence_refs': ['V1', 'V2'],
            'recommendations': {
                'physical': [{'criterion': 'surface_quality', 'text_fa': 'بخش ناهموار کف را ترمیم کنید.',
                              'evidence_ref': 'V2'}],
                'visual': [],
            },
        }, ensure_ascii=False)}
        with patch.object(run_point_text, 'model_identity', return_value={'digest': 'fixture'}), \
             patch.object(run_point_text.requests, 'post', return_value=model_reply) as inference:
            output = run_point_text.run(bundle, result_path, 'fixture')
            self.assertEqual(inference.call_count, 3)
            sets = [call.kwargs['json']['images'] for call in inference.call_args_list]
            self.assertEqual(len(sets[0]), 2)
            self.assertTrue(all(views == sets[0] for views in sets))
            self.assertTrue(all('نماها به ترتیب ورودی:\nV1 — شرق، جهت دوربین 90.0 درجه'
                                in call.kwargs['json']['prompt'] for call in inference.call_args_list))
            self.assertEqual(output['bundle_point_count'], 1)
            self.assertIsNone(output['point_limit'])
            self.assertEqual(tuple(output['points'][point_id]['texts']), run_point_text.LEVELS)
            self.assertEqual(output['points'][point_id]['texts']['BASE']['evidence_image_ids'], selected)
            self.assertEqual(output['points'][point_id]['texts']['BASE']['recommendations']['physical'][0]
                             ['evidence_image_id'], selected[1])
            self.assertEqual(run_point_text.run(bundle, result_path, 'fixture'), output)
            self.assertEqual(inference.call_count, 3)
            truncated = MagicMock()
            failed_reply = '{"description_fa":'
            truncated.json.return_value = {'done_reason': 'length', 'response': failed_reply}
            checkpoint = Path(self.tmp.name) / 'partial.json'
            inference.reset_mock()
            inference.side_effect = [model_reply, truncated, truncated]
            failed = run_point_text.run(bundle, checkpoint, 'fixture')
            self.assertEqual(failed['points'], {})
            self.assertEqual(list(failed['partial_points'][point_id]['texts']), ['BASE'])
            self.assertEqual(failed['errors'][point_id]['prompt_level'], 'GUIDED')
            self.assertEqual(failed['errors'][point_id]['raw_response'], failed_reply)
            self.assertEqual(inference.call_count, 3)
            self.assertEqual(inference.call_args.kwargs['json']['options']['num_predict'], run_point_text.RETRY_TOKENS)
            inference.reset_mock()
            inference.side_effect = [truncated, model_reply, model_reply]
            resumed = run_point_text.run(bundle, checkpoint, 'fixture')
            self.assertEqual(inference.call_count, 3)
            self.assertEqual(resumed['points'][point_id]['texts']['GUIDED']['attempt'], 2)
            self.assertEqual(resumed['partial_points'], {})
            self.assertEqual(resumed['errors'], {})

    def test_missing_credentials_never_mean_no_coverage(self):
        result=self.service.collect(self.sid,CollectionRequest(point_ids=[self.point['point_id']]))
        self.assertEqual(result['results'][0]['outcomes'][0]['status'],'NOT_CONFIGURED')
        point=next(p for p in self.service.points(self.sid) if p['point_id']==self.point['point_id'])
        self.assertEqual(point['status'],'NEEDS_COLLECTION')
        self.assertEqual(self.service.summary(self.sid)['no_imagery_points'],0)

    def test_no_imagery_requires_an_explicit_google_observation(self):
        request = dict(point_id=self.point['point_id'], source='GOOGLE_STREETVIEW', status='NO_COVERAGE',
                       reason='بررسی کامل موقعیت در آزمون', evidence_url='https://www.google.com/maps/test')
        r = self.client.post(f'/api/stations/{self.sid}/coverage-review', json=request)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.service.summary(self.sid)['no_imagery_points'], 1)
        self.assertEqual(len(self.service.repo.checks(self.sid)), 1)

    def test_source_provenance_cannot_be_mislabeled(self):
        self.assertEqual(self.upload(source_url='https://evil.example/photo').status_code,422)
        self.assertEqual(self.upload(source='UNKNOWN').status_code,422)
        self.assertEqual(self.upload(source='NESHAN_STREETVIEW').status_code,422)
        self.assertEqual(self.upload(source='TEHRAN_MUNICIPALITY').status_code,422)
        self.assertEqual(self.upload(point_id='made-up').status_code,404)

    def test_bad_content_and_bad_coordinates_rejected(self):
        for content in (b'<html>not an image</html>',test_image(width=40)):
            self.assertEqual(self.upload(content).status_code,422)
        self.assertEqual(self.upload(image_latitude=0,image_longitude=0).status_code,422)
        self.assertEqual(self.upload(azimuth_heading=360).status_code,422)
        self.assertEqual(self.upload(captured_at='2025-99-99').status_code,422)
        self.assertEqual(self.service.repo.images(),[])

    def test_valid_image_unknown_date_duplicate_and_review(self):
        result=self.upload();self.assertEqual(result.status_code,200,result.text)
        image=result.json()['image'];iid=image['image_id']
        self.assertIsNone(image['captured_at']);self.assertTrue(image['collected_at'])
        self.assertEqual(image['review_status'],'PENDING_REVIEW')
        duplicate=self.upload();self.assertTrue(duplicate.json()['duplicate'])
        self.assertEqual(len(self.service.repo.images()),1)
        self.assertEqual(self.upload(azimuth_heading=270).status_code,409)
        self.assertEqual(self.client.post(f'/api/images/{iid}/review',json=dict(status='ACCEPTED',notes='test')).status_code,422)
        self.assertEqual(self.accept(iid).status_code,200)
        point=next(p for p in self.service.points(self.sid) if p['point_id']==self.point['point_id'])
        self.assertEqual(point['status'],'PARTIAL');self.assertEqual(point['missing_headings'],[270])
        stored=self.service.repo.image(iid)
        self.assertEqual(self.client.get(stored['file_url']).status_code,200)

    def test_ai_disabled_does_not_save_mock_results(self):
        iid=self.upload().json()['image']['image_id'];self.accept(iid)
        r=self.client.post(f'/api/images/{iid}/evaluate-pair',json={})
        self.assertEqual(r.status_code,422);self.assertEqual(self.service.repo.evaluations(),[])

    def test_atomic_model_pair_and_provenance(self):
        iid=self.upload().json()['image']['image_id'];self.accept(iid)
        image=self.service.repo.image(iid)
        with patch('app.services.mllm_service.evaluate',side_effect=[(ratings(),'fixed-version'),ValueError('bad model')]):
            with self.assertRaises(ValueError):evaluate_pair(image,self.service.repo,self.config)
        self.assertEqual(self.service.repo.evaluations(),[])
        with patch('app.services.mllm_service.evaluate',return_value=(ratings(),'fixed-version')):
            records=evaluate_pair(image,self.service.repo,self.config)
        self.assertEqual(len(records),2);self.assertEqual(records[0]['run_id'],records[1]['run_id'])
        self.assertEqual(records[0]['experiment_id'],records[1]['experiment_id'])
        self.assertNotEqual(records[0]['prompt_text'],records[1]['prompt_text'])

    def test_three_levels_are_saved_together_and_listed_for_pilot_images(self):
        image_id = self.upload().json()['image']['image_id']
        self.accept(image_id, split='pilot')
        target = f'/api/images/{image_id}/evaluate-prompts'
        failure = [(ratings(2), 'fixed-version'), (ratings(3), 'fixed-version'), ValueError('model failed')]
        with patch('app.services.mllm_service.evaluate', side_effect=failure):
            self.assertEqual(self.client.post(target).status_code, 422)
        self.assertEqual(self.service.repo.evaluations(), [])
        with patch('app.services.mllm_service.evaluate', side_effect=[(ratings(n), 'fixed-version') for n in (2, 3, 4)]):
            result = self.client.post(target)
        self.assertEqual(result.status_code, 200, result.text)
        rows = result.json()['evaluations']
        self.assertEqual([row['evaluator_type'] for row in rows], ['MLLM_BASE', 'MLLM_GUIDED', 'MLLM_EXPERT'])
        self.assertEqual(len({row['run_id'] for row in rows}), 1)
        self.assertEqual(len({row['experiment_id'] for row in rows}), 1)
        self.assertEqual(self.client.get('/api/evaluations/list?evaluator_type=MLLM').json()['count'], 3)
        report = self.client.get(f'/api/stations/{self.sid}/validation').json()
        self.assertEqual(report['experiment_id'], rows[0]['experiment_id'])
        self.assertEqual(report['validation_images'], 0)

    def test_display_translation_preserves_original_evaluation(self):
        image_id = self.upload().json()['image']['image_id']
        self.accept(image_id, split='pilot')
        original = dict(ratings(), visual_evidence_summary='Original evidence')
        with patch('app.services.mllm_service.evaluate', return_value=(original, 'fixed-version')):
            self.client.post(f'/api/images/{image_id}/evaluate-prompts').raise_for_status()
        raw = self.service.repo.evaluations(self.sid)[0]
        display = {'summary': 'ترجمهٔ شواهد', 'reasons': {}, 'method': 'manual_translation'}
        self.service.repo.save_evaluation_display_fa(raw['evaluation_id'], display)
        row = self.client.get(f'/api/evaluations/list?station_id={self.sid}&evaluator_type=MLLM').json()['evaluations'][0]
        self.assertEqual(row.pop('display_fa'), display)
        self.assertEqual(row, raw)
        self.assertEqual(self.service.repo.evaluations(self.sid)[0], raw)

    def test_image_integrity_checked_before_ai(self):
        iid=self.upload().json()['image']['image_id'];self.accept(iid)
        image=self.service.repo.image(iid)
        (self.config.upload_dir/image['file_name']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'تغییر'):evaluate_pair(image,self.service.repo,self.config)

    def test_human_codes_unique_and_group_limited(self):
        iid=self.upload().json()['image']['image_id'];self.accept(iid)
        body=dict(ratings(),image_id=iid,evaluator_id='rater_1',evaluator_type='CITIZEN',consent=True)
        self.assertEqual(self.client.post('/api/evaluations/submit',json=body).status_code,200)
        self.assertEqual(self.client.post('/api/evaluations/submit',json=body).status_code,409)
        body['evaluator_type']='URBAN_EXPERT'
        self.assertEqual(self.client.post('/api/evaluations/submit',json=body).status_code,409)
        body['evaluator_type']='CITIZEN'
        for n in (2,3):
            body['evaluator_id']=f'rater_{n}'
            self.assertEqual(self.client.post('/api/evaluations/submit',json=body).status_code,200)
        body['evaluator_id']='rater_4'
        self.assertEqual(self.client.post('/api/evaluations/submit',json=body).status_code,409)
        self.assertEqual(self.accept(iid,'pilot').status_code,422)

    def test_network_snapshot_prevents_silent_reassignment(self):
        self.upload()
        station=copy.deepcopy(self.service.registry.station(self.sid))
        station['center_lat']+=.001
        with self.assertRaisesRegex(ValueError,'observations'):
            self.service.repo.bind_station(station,self.service.registry.points(self.sid))

    def test_manual_map_radius_can_change_without_moving_observations(self):
        station = dict(station_id='MANUAL', center_lat=35.7012551, center_lon=51.4052694,
                       buffer_radius_meters=450, geometry_status='user_placed_network')
        repo = self.service.repo
        repo.bind_station(station, [])
        observation = repo.add_check('MANUAL', 'MANUAL-01', 'GOOGLE_STREETVIEW', 'AVAILABLE', 'Test observation')
        smaller = dict(station, buffer_radius_meters=100)
        repo.bind_station(smaller, [])
        self.assertEqual(repo.checks('MANUAL'), [observation])
        with self.assertRaisesRegex(ValueError, 'observations'):
            repo.bind_station(dict(smaller, center_lon=51.408), [])

    def test_exports_include_source_gaps_and_geometry_status(self):
        geo=self.client.get(f'/api/stations/{self.sid}/export').json()
        self.assertEqual(geo['type'],'FeatureCollection')
        point=geo['features'][0]
        self.assertEqual(point['geometry']['coordinates'],[point['properties']['longitude'],point['properties']['latitude']])
        self.assertIn('sources',point['properties']);self.assertIn('geometry_status',point['properties'])
        csv=self.client.get(f'/api/stations/{self.sid}/export?format=csv')
        self.assertIn('GOOGLE_STREETVIEW',csv.text)
        self.assertNotIn('TEHRAN_MUNICIPALITY',csv.text)

    def test_survey_excludes_accepted_pilot_images(self):
        iid = self.upload().json()['image']['image_id']
        self.assertEqual(self.accept(iid, 'pilot').status_code, 200)
        path = f'/api/stations/{self.sid}/survey-images'
        self.assertEqual(self.client.get(path).json()['images'], [])
        self.assertEqual(self.client.post('/api/evaluations/submit',
            json=dict(ratings(), image_id=iid, evaluator_id='rater_001', evaluator_type='CITIZEN', consent=True)).status_code, 422)
        self.assertEqual(self.accept(iid).status_code, 200)
        self.assertEqual([r['image_id'] for r in self.client.get(path).json()['images']], [iid])

    def test_research_point_delete_preserves_image_and_checks(self):
        iid = self.upload().json()['image']['image_id']
        response = self.client.delete(f"/api/stations/{self.sid}/custom-points/{self.point['point_id']}")
        self.assertEqual(response.status_code, 404)
        self.assertIsNotNone(self.service.repo.image(iid))
        self.assertEqual(len(self.service.repo.checks(self.sid)), 1)

    def test_valiasr_station_is_default_and_original_study_is_accessible(self):
        config = Settings(data_dir=Path(self.tmp.name) / 'pilot', stations_file=ROOT / 'stations')
        with TestClient(create_app(config)) as client:
            station, original = client.get('/api/stations').json()['stations'][:2]
            self.assertEqual(station['station_id'], 'TEH_METRO_TEATR_SHAHR')
            self.assertEqual((station['center_lat'], station['center_lon']), (35.7012551, 51.4052694))
            self.assertEqual(station['buffer_radius_meters'], 100)
            self.assertEqual(original['station_id'], 'TEH_METRO_VALIASR')
            self.assertEqual(client.get('/api/stations/TEH_METRO_VALIASR/survey-images').status_code, 200)
            self.assertEqual(client.get('/api/stations/TEH_METRO_VALIASR_PILOT/survey-images').status_code, 409)
            settings = client.get('/api/settings/status').json()
            self.assertEqual(set(settings['sources']), {'GOOGLE_STREETVIEW'})
            self.assertTrue(settings['google_download_enabled'])

    def test_browser_capture_four_headings_without_google_key(self):
        shots = [{'image_bytes': test_image(color=color), 'heading': heading,
                  'source_url': 'https://www.google.com/maps/fixture', 'panorama_id': 'fixture'}
                 for heading, color in zip((0, 90, 180, 270), ('navy', 'red', 'green', 'orange'))]
        path = f"/api/stations/{self.sid}/points/{self.point['point_id']}/capture-google"
        nearby = self.service.registry.points(self.sid)[3]
        nearby_path = f"/api/stations/{self.sid}/points/{nearby['point_id']}/capture-google"
        with patch('app.api.routes.capture_google_cardinal_directions', return_value=(shots, {})) as browser:
            response = self.client.post(path, json={'cardinal_directions': True})
            duplicate = self.client.post(path, json={'cardinal_directions': True})
            browser.assert_awaited_with(self.point['latitude'], self.point['longitude'])
            duplicate_at_neighbor = self.client.post(nearby_path, json={'cardinal_directions': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertEqual(duplicate_at_neighbor.status_code, 422)
        self.assertIn(self.point['point_id'], duplicate_at_neighbor.json()['detail'])
        images = self.service.repo.images(self.sid)
        self.assertEqual({image['azimuth_heading'] for image in images}, {0, 90, 180, 270})
        self.assertEqual(len(images), 4)
        self.assertTrue(all(image['review_status'] == 'PENDING_REVIEW' for image in images))

    def test_google_preview_reserves_panorama_for_one_point_before_capture(self):
        root = f'/api/stations/{self.sid}'
        candidate = {'latitude': self.point['latitude'], 'longitude': self.point['longitude']}
        metadata = {'panorama_id': 'new-safe-pano', 'source_url': 'https://www.google.com/maps/fixture'}
        with patch('app.api.routes.capture_google_streetview', return_value=(test_image(), metadata)):
            preview = self.client.post(root + '/google-point-preview', json=candidate).json()
            self.assertEqual(preview['status'], 'DISTINCT')
            self.assertTrue(preview['preview_jpeg'])
            self.assertIsNone(preview['camera_offset_meters'])
            self.assertEqual(self.service.repo.images(), [])
            self.assertEqual(self.service.registry.load_custom_points(self.sid), [])

            checked = dict(candidate, checked_google_panorama_id=preview['panorama_id'])
            point = self.client.post(root + '/custom-points', json=checked).json()['point']
            other = dict(candidate, longitude=candidate['longitude'] + .0001)
            self.assertEqual(self.client.post(root + '/google-point-preview', json=other).json(),
                             {'status': 'SHARED', 'existing_point_id': point['point_id']})
            collision = self.client.post(root + '/custom-points', json=dict(other, checked_google_panorama_id=preview['panorama_id']))
            self.assertEqual(collision.status_code, 409)
            self.assertEqual(len(self.service.registry.load_custom_points(self.sid)), 1)

        captured = dict(metadata, image_bytes=test_image(), heading=0)
        with patch('app.api.routes.capture_google_cardinal_directions', return_value=([captured], {})) as download:
            response = self.client.post(root + f"/points/{point['point_id']}/capture-google")
            self.assertEqual(response.status_code, 200, response.text)
            download.assert_awaited_once_with(candidate['latitude'], candidate['longitude'], panorama_id=preview['panorama_id'])
        self.assertEqual(len(self.service.repo.images()), 1)

    def test_sampling_intervals_do_not_stretch(self):
        points=self.service.registry.points(self.sid)
        a,b=points[0],points[1]
        self.assertAlmostEqual(haversine_distance(a['latitude'],a['longitude'],b['latitude'],b['longitude']),30,delta=.1)
        self.assertEqual(a['geometry_status'],'schematic_pilot_requires_verification')

    def test_new_station_is_isolated(self):
        definition=json.loads(self.config.stations_file.read_text(encoding='utf-8'))
        second=copy.deepcopy(definition[0]);second.update(station_id='NEW',point_prefix='NX')
        definition.append(second)
        path=Path(self.tmp.name)/'stations.json';path.write_text(json.dumps(definition),encoding='utf-8')
        config=Settings(data_dir=Path(self.tmp.name)/'second',stations_file=path)
        app=create_app(config)
        with TestClient(app) as client:
            self.assertEqual(len(client.get('/api/stations').json()['stations']),2)
            p=client.get('/api/stations/NEW/points').json()['points'][0]
            self.assertTrue(p['point_id'].startswith('NX-'))
            self.assertEqual(client.get('/api/images/list?station_id=NEW').json()['count'],0)

    def test_google_statuses_and_metadata_are_not_downloads(self):
        self.config.google_api_key='not-a-real-key'
        for provider,expected in [('ZERO_RESULTS','NO_COVERAGE'),('REQUEST_DENIED','ACCESS_RESTRICTED'),('OVER_QUERY_LIMIT','ERROR')]:
            mock=MagicMock();mock.get.return_value.json.return_value={'status':provider}
            with patch('app.services.remote_imagery_service.session') as factory:
                factory.return_value.__enter__.return_value=mock
                self.assertEqual(google_metadata(self.point,self.config)['status'],expected)
        mock.get.return_value.json.return_value=dict(status='OK',pano_id='pano',date='2024-03',location={'lat':self.point['latitude'],'lng':self.point['longitude']},copyright='owner')
        with patch('app.services.remote_imagery_service.session') as factory:
            factory.return_value.__enter__.return_value=mock
            result=google_metadata(self.point,self.config)
            self.assertEqual(result['captured_at'],'2024-03');self.assertEqual(result['status'],'AVAILABLE')
        self.assertEqual(self.service.repo.images(),[])

    def test_remote_fetch_private_and_unlisted_hosts_rejected(self):
        for url in ['http://127.0.0.1/image','https://example.com/image','file:///etc/passwd']:
            with self.assertRaises(ValueError):validate_download_url(url,())
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(ValueError):validate_download_url('https://allowed.example/image',('allowed.example',))


class MethodTests(unittest.TestCase):
    def test_three_level_metrics_use_the_same_visible_subset(self):
        images = [dict(image_id=i, review_status='ACCEPTED', dataset_split='validation') for i in ('a', 'b')]
        evaluations = []
        for image in images:
            image_id = image['image_id']
            evaluations.extend(dict(ratings(3), image_id=image_id, evaluator_id=f'expert_{n}', evaluator_type='URBAN_EXPERT')
                               for n in range(3))
            for level, score in (('BASE', 2), ('GUIDED', 3), ('EXPERT', 4)):
                row = dict(ratings(score), image_id=image_id, evaluator_type='MLLM_' + level,
                           experiment_id='three-levels', run_id='run-' + image_id)
                if image_id == 'b' and level == 'GUIDED':
                    row['overall_quality'] = None
                evaluations.append(row)
        report = validation_report(images, evaluations)
        metrics = report['groups']['URBAN_EXPERT']['overall_quality']
        self.assertEqual(metrics['image_ids'], ['a'])
        self.assertEqual([metrics[level]['mae'] for level in ('base', 'guided', 'expert')], [1, 0, 1])
        self.assertEqual(metrics['model_judgeable_counts'], {'BASE': 2, 'GUIDED': 1, 'EXPERT': 2})

    def test_unjudgeable_scores_cannot_leak_into_metrics(self):
        with self.assertRaises(ValidationError):IndexRating(score=1,is_judgeable=False,reason='not visible')
        with self.assertRaises(ValidationError):IndexRating(score=None,is_judgeable=True,reason='visible')

    def test_missing_data_is_not_perfect_accuracy(self):
        self.assertEqual(calculate_prediction_metrics([],[]),dict(mae=None,rmse=None,sample_count=0))
        self.assertIsNone(calculate_quadratic_weighted_kappa([3,3],[3,3]))
        self.assertAlmostEqual(calculate_prediction_metrics([1,5],[2,3])['mae'],1.5)

    def test_ordinal_alpha_handles_singletons_and_perfect_agreement(self):
        self.assertIsNone(calculate_ordinal_krippendorff_alpha([[1,None],[None,5]]))
        self.assertAlmostEqual(calculate_ordinal_krippendorff_alpha([[1,3,5],[1,3,5],[1,3,5]]),1)

    def test_validation_keeps_groups_and_image_pairs_separate(self):
        images=[dict(image_id='a',review_status='ACCEPTED',dataset_split='validation'),dict(image_id='pilot',review_status='ACCEPTED',dataset_split='pilot')]
        rows=[]
        for group,score in [('CITIZEN',1),('URBAN_EXPERT',5)]:
            rows.extend(dict(ratings(score),image_id='a',evaluator_id=f'{group}{n}',evaluator_type=group) for n in range(3))
        for kind,score in [('BASE',2),('EXPERT',4)]:
            rows.append(dict(ratings(score),image_id='a',evaluator_type='MLLM_'+kind,experiment_id='exp',run_id='paired'))
        report=validation_report(images,rows,'exp')
        self.assertEqual(report['groups']['CITIZEN']['overall_quality']['base']['mae'],1)
        self.assertEqual(report['groups']['URBAN_EXPERT']['overall_quality']['base']['mae'],3)
        self.assertEqual(report['groups']['CITIZEN']['overall_quality']['expert']['mae'],3)
        rows[-1]['run_id']='different'
        report=validation_report(images,rows,'exp')
        self.assertEqual(report['groups']['CITIZEN']['overall_quality']['base']['sample_count'],0)

    def test_spatial_pvalues_are_permuted_or_absent(self):
        self.assertIsNone(calculate_global_morans_i([1,2],[(35,51),(35.1,51)])['p_value'])
        coordinates=[(35+i*.0003,51) for i in range(24)]
        values=[1]*12+[5]*12
        a=calculate_global_morans_i(values,coordinates,permutations=99)
        b=calculate_global_morans_i(values,coordinates,permutations=99)
        self.assertEqual(a,b);self.assertGreaterEqual(a['p_value'],.01)
        local=calculate_getis_ord_gi(values,coordinates,permutations=99)
        self.assertEqual(len(local),24)
        self.assertTrue(all(r['adjusted_p_value']>=r['p_value'] for r in local))


if __name__=='__main__':unittest.main()
