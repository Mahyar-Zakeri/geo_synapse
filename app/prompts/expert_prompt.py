import json
from app.prompts.base_prompt import BASE_PROMPT_SYSTEM
from app.prompts.rubrics import INDICES_METADATA

EXPERT_PROMPT_SYSTEM = BASE_PROMPT_SYSTEM + '''
از راهنمای امتیازدهی زیر استفاده کن. امتیازهای ۲ و ۴ حالت‌های بینابینی‌اند.
برای محصوریت، توازن بصری و بازبودن فضا را بسنج. در شاخص اغتشاش بصری امتیاز ۵ نشان‌دهندهٔ نظم است.
از خلوتی یک لحظه دربارهٔ میزان سرزندگی در زمان‌های دیگر نتیجه نگیر.
شرایط عبور عرضی زمانی قابل قضاوت است که محل عبور در قاب باشد.
''' + json.dumps({key: value['rubric'] for key, value in INDICES_METADATA.items()}, ensure_ascii=False)
