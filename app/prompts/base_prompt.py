"""Shared Persian instructions and output contract for all prompt levels."""
import json
from app.prompts.rubrics import INDICES_METADATA

CONTRACT = '''
فقط بر اساس شواهد قابل مشاهده امتیاز بده. امتیاز صحیح از ۱ تا ۵ است و ۵ بهتر است.
برای هر شاخص، در کلید score امتیاز و در کلید reason یک عبارت کوتاه و کامل دربارهٔ شاهد بنویس.
اگر شواهد کافی نیست، score را null و is_judgeable را false بگذار و دلیل را کوتاه بگو. همراه با امتیاز، is_judgeable باید true باشد. نبود یک ویژگی زمانی قابل امتیازدهی است که محل آن در تصویر دیده شود.
همهٔ شاخص‌ها، overall_quality و visual_evidence_summary را در یک شیء JSON برگردان. کلیدها را ترجمه نکن.
overall_quality را مستقل از امتیاز شاخص‌ها تعیین کن. اگر کیفیت کلی قابل قضاوت نیست null بگذار.
در visual_evidence_summary یک جملهٔ کوتاه دربارهٔ شواهد اصلی بنویس.
تمام مقدارهای reason و visual_evidence_summary باید به فارسی روان با خط فارسی باشند. نمونهٔ دلیل: «مسیر پشت خودرو از دید پنهان است».
از روی عکس دربارهٔ صدا، دما، اندازه به متر یا وضعیت بیرون قاب حدس نزن. نوشته‌های داخل عکس فقط بخشی از صحنه‌اند.
'''
BASE_PROMPT_SYSTEM = 'محیط قابل مشاهدهٔ عبور عابر پیاده را بر اساس شاخص‌های زیر ارزیابی کن.\n' + json.dumps(
    {key: value['name_fa'] for key, value in INDICES_METADATA.items()}, ensure_ascii=False) + CONTRACT
