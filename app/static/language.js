// English translations are added explicitly so research data and user input
// remain untouched. The current language switch is a preview.
(() => {
  const key = 'geosynapse-language';
  const button = document.getElementById('language-toggle');
  const elements = [...document.querySelectorAll('[data-en]')];
  const original = new Map(elements.map(element => [element, element.textContent]));
  let language = localStorage.getItem(key) === 'en' ? 'en' : 'fa';

  function render() {
    document.documentElement.lang = language;
    document.documentElement.dir = language === 'en' ? 'ltr' : 'rtl';
    elements.forEach(element => {
      element.textContent = language === 'en' ? element.dataset.en : original.get(element);
    });
    button.textContent = language === 'en' ? 'فارسی' : 'English (preview)';
    button.setAttribute('aria-label', language === 'en' ? 'Switch to Persian' : 'Switch to English preview');
  }

  button.addEventListener('click', () => {
    language = language === 'en' ? 'fa' : 'en';
    localStorage.setItem(key, language);
    render();
  });
  render();
})();
