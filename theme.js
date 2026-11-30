/* Synapse — единый переключатель темы для всех страниц.
   Одна книга: design.css задаёт внешний вид, этот файл — состояние и иконки.
   Подключается в <head> до Basic styles, чтобы не было мерцания темы. */
(function () {
  var KEY = 'synapse-theme';
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem(KEY);
    var query = new URLSearchParams(location.search).get('theme');
    if (query === 'light' || query === 'dark') saved = query;
    if (!saved) {
      saved = window.matchMedia && matchMedia('(prefers-color-scheme: light)').matches
        ? 'light' : 'dark';
    }
    root.setAttribute('data-theme', saved);
  } catch (e) {}

  var SUN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">' +
    '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2' +
    'M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4' +
    'M6.3 17.7l-1.4 1.4"/></svg>';
  var MOON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">' +
    '<path d="M20 14.5A8 8 0 019.5 4a8 8 0 1010.5 10.5z"/></svg>';

  function buttons() {
    return [document.getElementById('themeBtn'), document.getElementById('theme')]
      .filter(Boolean);
  }

  function renderButton(btn) {
    var light = root.getAttribute('data-theme') === 'light';
    btn.innerHTML = light ? MOON : SUN;
    var label = light ? 'Включить тёмную тему' : 'Включить светлую тему';
    btn.title = label;
    btn.setAttribute('aria-label', label);
  }

  function render() { buttons().forEach(renderButton); }

  function toggle() {
    var next = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
    root.setAttribute('data-theme', next);
    try { localStorage.setItem(KEY, next); } catch (e) {}
    render();
    return next;
  }

  function init() {
    buttons().forEach(function (btn) {
      renderButton(btn);
      btn.addEventListener('click', toggle);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  window.synapseTheme = { render: render, renderButton: renderButton, toggle: toggle };
})();
