// Получаем только готовые снимки: сбор запускает жизненный цикл AIBar.
(() => {
  let revision = 0;
  let pending = false;
  const banner = document.createElement('div');
  banner.setAttribute('role', 'status');
  banner.style.cssText = 'position:sticky;top:0;z-index:10;padding:10px 20px;background:#fff3cd;color:#644d03;font:14px sans-serif';
  banner.hidden = true;
  document.body.prepend(banner);

  async function update() {
    if (pending) return;
    pending = true;
    try {
      const response = await fetch(new URL('data.json', location.href), { cache: 'no-store' });
      if (!response.ok) throw new Error('unavailable');
      const next = await response.json();
      if (next.data && revision !== next.revision) {
        const scroll = window.scrollY;
        Object.assign(RAW, next.data);
        state.sessions = RAW.sessions;
        state.daily = RAW.daily || [];
        state.dailyModels = RAW.daily_models || [];
        state.dailyTools = RAW.daily_tools || [];
        revision = next.revision;
        render();
        window.scrollTo(0, scroll);
      }
      banner.textContent = next.error ? 'Обновление задержано. ' + next.error : '';
      banner.hidden = !next.error;
    } catch (_) {
      banner.textContent = 'Нет связи с AIBar. Показан последний снимок; откройте «Статистику» из AIBar после его запуска.';
      banner.hidden = false;
    } finally {
      pending = false;
    }
  }
  setInterval(update, 2000);
  window.addEventListener('focus', update);
  update();
})();
