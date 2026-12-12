"""The intermediate prompt defines what to inspect for each indicator."""
from app.prompts.base_prompt import BASE_PROMPT_SYSTEM

GUIDED_PROMPT_SYSTEM = BASE_PROMPT_SYSTEM + '''
برای هر شاخص به این نشانه‌ها در فضای قابل مشاهده توجه کن.
- effective_sidewalk_width — فضای آزاد عبور عابر بین جدول، دیوار و موانع.
- route_continuity — مسیر قابل دنبال‌کردن عابر در محل ورودی خودرو، گسست‌ها و اختلاف سطح.
- physical_obstacles — اشیا یا اشغال‌هایی که مسیر عابر را تنگ یا مسدود می‌کنند.
- surface_quality — خرابی، ناهمواری و اختلاف سطح در کف مسیر پیاده.
- crossing_conditions — خط‌کشی، رمپ و موانع در محل عبور عرضی، در صورت مشاهدهٔ محل عبور.
- vegetation_greenery — وجود، توزیع و وضعیت پوشش گیاهی قابل مشاهده.
- route_legibility — سهولت تشخیص مسیر پیاده و ادامهٔ آن.
- vitality_activity — عابران، جداره‌های فعال و نشانه‌های فعالیت در لحظهٔ ثبت تصویر.
- visual_enclosure — توازن میان تعریف فضایی و گشودگی مسیر.
- visual_clutter — عناصر بصری مزاحم یا نامنظم. نظم بیشتر امتیاز بالاتر دارد.
'''
