"""Real-browser workflow against an isolated temporary store; no provider calls."""
import io
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import requests
import uvicorn
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
from app.config import ROOT, Settings
from app.main import create_app


def main():
    artifacts=ROOT/'artifacts/streetview-smoke';artifacts.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='geoai-browser-') as tmp:
        config=Settings(data_dir=Path(tmp),stations_file=ROOT/'stations',google_api_key='',ai_backend='disabled')
        app=create_app(config)
        point=app.state.collection.registry.add_custom_point('TEH_METRO_TEATR_SHAHR',35.7012407,51.4055785)
        sock=socket.socket();sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
        worker=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);worker.start()
        base=f'http://127.0.0.1:{port}'
        for _ in range(100):
            try:
                if requests.get(base+'/api/health',timeout=.2).ok:break
            except requests.RequestException:pass
            time.sleep(.1)
        try:
            with sync_playwright() as p:
                edge=Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
                browser=p.chromium.launch(executable_path=str(edge) if edge.exists() else None,headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1100},device_scale_factor=1)
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.route('https://**/*',lambda route:route.abort())
                page.goto(base,wait_until='domcontentloaded')
                page.wait_for_selector('#points-body tr[data-point]')
                assert page.locator('html').get_attribute('dir')=='rtl'
                assert page.locator('#points-body tr[data-point]').count()==1
                page.locator('#map .point-marker-div').first.wait_for(state='visible')
                assert page.locator('#station').input_value()=='TEH_METRO_TEATR_SHAHR'
                assert '۱۰۰' in page.locator('#map-radius-legend').inner_text()
                assert page.locator('#btn-fetch-google-4dirs').is_visible()
                assert page.locator('#station option').count()>=2
                page.screenshot(path=str(artifacts/'dashboard-persian-desktop.png'),full_page=False)
                assert page.locator('link[href^="/static/styles.css?v="]').count() == 1
                page.wait_for_function('state.metroLayer?.getLayers().length && state.brtLayer?.getLayers().length')
                assert page.evaluate(r"""state.brtLayer.getLayers().every(marker => {
                    const popup = new DOMParser().parseFromString(marker.getPopup().getContent(), 'text/html');
                    return (popup.body.textContent.match(/\bBRT\b/g) || []).length === 1;
                })""")
                for theme, ink in [('dark', 'rgb(241, 245, 249)'), ('light', 'rgb(33, 56, 47)')]:
                    page.evaluate('(theme) => applyTheme(theme)', theme)
                    for layer in ('metroLayer', 'brtLayer'):
                        color = page.evaluate("""layer => {
                            const marker = state[layer].getLayers().find(
                                candidate => candidate.getPopup().getContent().includes('میدان انقلاب'));
                            marker.openPopup();
                            const title = marker.getPopup().getElement().querySelector('h4');
                            return getComputedStyle(title).color;
                        }""", layer)
                        assert color == ink
                        assert page.evaluate('window.getSelection().toString()') == ''
                page.evaluate("state.map.closePopup(); applyTheme('dark');")
                page.locator('#points-body tr[data-point]').first.locator('button').click()
                assert page.locator('[data-coverage-source]').count()==1
                page.locator('[data-coverage-source=GOOGLE_STREETVIEW]').click()
                coverage=page.locator('#coverage-form')
                coverage.locator('[name=status]').select_option('ACCESS_RESTRICTED')
                coverage.locator('[name=reason]').fill('دسترسی در محیط آزمون محدود است.')
                coverage.get_by_role('button',name='ذخیره مشاهده').click()
                page.wait_for_function("!document.querySelector('#coverage-dialog').open")
                page.get_by_role('button',name='ثبت تصویر گوگل',exact=True).click()
                form=page.locator('#upload-form')
                image=Image.new('RGB',(640,640),'#316749');ImageDraw.Draw(image).rectangle((40,40,260,370),fill='#ebddba')
                out=io.BytesIO();image.save(out,'PNG')
                form.locator('[name=file]').set_input_files({'name':'test-fixture.png','mimeType':'image/png','buffer':out.getvalue()})
                form.locator('[name=source_url]').fill('https://www.google.com/maps/test-fixture')
                form.locator('[name=image_latitude]').fill(str(point['latitude']))
                form.locator('[name=image_longitude]').fill(str(point['longitude']))
                form.locator('[name=attribution]').fill('مالک fixture آزمون')
                form.locator('[name=license_note]').fill('تصویر مصنوعی صرفاً در محیط موقت آزمون')
                form.get_by_role('button',name='ثبت برای بازبینی').click()
                page.wait_for_function("!document.querySelector('#upload-dialog').open")
                preview=page.locator('#point-inspector .preview-card [data-review]')
                preview.wait_for()
                page.locator('[data-tab=images]').first.click()
                assert page.locator('#image-grid article').count()==0
                page.locator('[data-tab=collection]').first.click()
                preview.click()
                review=page.locator('#review-form')
                review.locator('[name=status]').select_option('REJECTED')
                review.get_by_role('button',name='ذخیره بازبینی').click()
                page.wait_for_function("!document.querySelector('#review-dialog').open")
                page.locator('#point-inspector .preview-card').filter(has_text='ردشده').wait_for()
                page.locator('[data-tab=images]').first.click()
                assert page.locator('#image-grid article').count()==0
                page.locator('[data-tab=collection]').first.click()
                preview.click()
                review=page.locator('#review-form')
                assert not review.locator('[name=rights_confirmed]').is_checked()
                review.locator('[name=status]').select_option('ACCEPTED')
                review.locator('[name=dataset_split]').select_option('validation')
                for field in ('sidewalk_visible','location_verified','privacy_checked','rights_confirmed'):
                    review.locator(f'[name={field}]').check()
                review.locator('[name=notes]').fill('کنترل صحت گردش کار در محیط موقت')
                review.get_by_role('button',name='ذخیره بازبینی').click()
                page.wait_for_function("!document.querySelector('#review-dialog').open")
                page.locator('[data-tab=images]').first.click()
                page.locator('#image-grid .btn-card-review-action').click()
                assert page.locator('#review-fields').is_hidden()
                page.locator('#review-dialog .close-dialog').click()
                assert page.locator('#image-grid [data-evaluate]').count() == 0
                assert not app.state.collection.repo.evaluations()
                page.screenshot(path=str(artifacts/'image-review-persian.png'),full_page=False)
                page.locator('#images [data-tab=results]').click()
                assert page.locator('#run-prompt-levels').count() == 0
                assert page.locator('.point-text-prompts summary').all_text_contents()[:3] == [
                    'پرامپت ساده', 'پرامپت متوسط', 'پرامپت پیشرفته']
                page.locator('#select-all-point-text').click()
                assert page.locator('#point-text-points input[type=text]').count() == 0
                with page.expect_download() as downloaded:
                    page.locator('#download-point-text').click()
                with ZipFile(downloaded.value.path()) as archive:
                    bundle = json.loads(archive.read('manifest.json'))
                    assert bundle['points'][0]['point_id'] == point['point_id']
                    assert bundle['points'][0]['target_sidewalk'] == ''
                    assert len(bundle['points'][0]['views']) == 1
                report = {'schema_version': 1, 'station_id': bundle['station_id'],
                          'run': {'model': {'name': 'qwen3-vl:8b-instruct'}},
                          'points': {}, 'errors': {point['point_id']: {
                              'prompt_level': 'BASE',
                              'detail': 'The model did not return complete text in Persian script.'
                          }}}
                result_file = page.locator('#point-text-result-file')
                result_file.set_input_files({'name': 'point-text-results.json', 'mimeType': 'application/json',
                                             'buffer': json.dumps(report).encode('utf-8')})
                page.locator('.point-result-error').wait_for()
                assert 'خطا در پرامپت ساده' in page.locator('.point-result-error').inner_text()
                assert page.locator('.point-result-card').count() == 0
                entry = bundle['points'][0]
                response = {'description_fa': 'کف پیاده‌رو دیده می‌شود. در نمای V1 نیز مشخص است.', 'unjudgeable_fa': 'عرض دقیق.',
                            'evidence_image_ids': [entry['views'][0]['image_id']]}
                report['points'] = {point['point_id']: dict(entry, texts=dict.fromkeys(['BASE', 'GUIDED', 'EXPERT'], response))}
                report['errors'] = {}
                report['bundle_point_count'] = 3
                result_file.set_input_files({'name': 'point-text-results.json', 'mimeType': 'application/json',
                                             'buffer': json.dumps(report, ensure_ascii=False).encode('utf-8')})
                page.locator('.point-result-card').first.wait_for()
                assert page.locator('.point-result-card').count() == 3
                assert 'کف پیاده‌رو دیده می‌شود' in page.locator('.point-result-card').first.inner_text()
                assert 'عکس‌های شاهد' in page.locator('.point-result-card').first.inner_text()
                assert page.locator('.point-result-card img').count() == 3
                page.wait_for_function("document.querySelector('.point-result-card img').naturalWidth > 0")
                assert 'این نسخهٔ خروجی بخش پیشنهادها را ندارد.' in page.locator('.point-result-card').first.inner_text()
                assert 'V1' not in page.locator('.point-result-card').first.inner_text()
                assert '۲ نقطهٔ پردازش‌نشده از ۳ نقطهٔ بسته' in page.locator('#point-text-load-status').inner_text()
                response['recommendations'] = {
                    'physical': [{'criterion': 'surface_quality', 'text_fa': 'ترمیم بخش ناهموار کف در نمای V1.',
                                  'evidence_image_id': entry['views'][0]['image_id']}],
                    'visual': [],
                }
                report['points'] = {}
                report['partial_points'] = {point['point_id']: dict(entry, texts={'BASE': response})}
                result_file.set_input_files({'name': 'point-text-results-v3.json', 'mimeType': 'application/json',
                                             'buffer': json.dumps(report, ensure_ascii=False).encode('utf-8')})
                suggestions = page.locator('.point-result-suggestions')
                suggestions.wait_for()
                assert 'کالبدی · کیفیت سطح مسیر' in suggestions.inner_text()
                assert 'بصری' in suggestions.inner_text()
                assert 'V1' not in suggestions.inner_text()
                assert '۱ نقطهٔ ناتمام' in page.locator('#point-text-load-status').inner_text()
                page.wait_for_selector('#group-metrics tr')
                assert '—' in page.locator('#validation-results').inner_text()
                page.locator('#spatial-panel summary').click()
                page.locator('#spatial-button').click()
                page.wait_for_selector('#spatial-results table')
                assert 'داده ناکافی' in page.locator('#spatial-results').inner_text()
                # Blinded human survey: actual model controls/results are absent.
                page.goto(base+'/survey',wait_until='networkidle')
                page.wait_for_selector('#scene:not([hidden])')
                page.locator('[name=evaluator_id]').fill('browser_rater_001')
                page.locator('[name=consent]').check()
                page.locator('[name=overall_quality]').select_option('4')
                page.locator('[name=visual_evidence_summary]').fill('فقط شواهد fixture آزمون')
                blocks=page.locator('[data-index]')
                for i in range(blocks.count()):
                    blocks.nth(i).locator('select').select_option('null' if i==4 else '3')
                    blocks.nth(i).locator('input').fill('در تصویر آزمون بررسی شد')
                page.locator('#submit-survey').click()
                page.wait_for_function("document.querySelector('#notice').textContent.includes('ثبت شد')")
                assert len(app.state.collection.repo.evaluations())==1
                page.goto(base,wait_until='networkidle')
                page.set_viewport_size({'width':390,'height':844})
                page.wait_for_selector('#points-body tr[data-point]')
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                page.screenshot(path=str(artifacts/'dashboard-persian-mobile.png'),full_page=True)
                assert not errors,errors
                browser.close()
                result={'status':'passed','checks':['RTL desktop','vendored Leaflet without external requests','metro and BRT popup themes','Valiasr Metro default and 100 m map radius','four-direction button without a key','Google-only coverage and upload','collection review and approved-only gallery','read-only gallery preview','disabled AI saves no results','point prompt and ZIP handoff','empty validation is null','spatial data insufficient','human survey submission','mobile width','no JavaScript errors'],'screenshots':3}
                (artifacts/'browser-report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
                print(json.dumps(result,ensure_ascii=False))
        finally:
            server.should_exit=True;worker.join(timeout=5);sock.close()


if __name__=='__main__':main()
