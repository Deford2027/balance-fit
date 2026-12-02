/* Попап акции: открывается через 5 секунд после загрузки страницы.
   С data-promo-once (боевой режим) – не чаще раза в сутки на посетителя,
   без него (проверка) – при каждой загрузке.
   Модуль отдельный, потому что главная Адмирала собирается мимо каркаса Site.astro
   и общий src/scripts/site.ts не подключает. */
const promo = document.getElementById('pop-promo') as HTMLDialogElement | null;

if (promo) {
  const once = promo.dataset.promoOnce !== undefined;
  const key = 'bla-promo-seen';
  let seen = false;
  try {
    seen = once && Date.now() - Number(localStorage.getItem(key) || 0) < 864e5;
  } catch {}
  if (!seen)
    setTimeout(() => {
      if (document.querySelector('dialog[open]')) return;
      promo.querySelectorAll<HTMLElement>('[data-bg]').forEach((e) => {
        if (e.dataset.bg) {
          e.style.backgroundImage = `url('${e.dataset.bg}')`;
          e.removeAttribute('data-bg');
        }
      });
      promo.showModal();
      try {
        if (once) localStorage.setItem(key, String(Date.now()));
      } catch {}
    }, 5000);
  /* Закрытие – крестик и клик по подложке (в каркасе это делает site.ts) */
  promo.addEventListener('click', (e) => {
    if (e.target === promo || (e.target as Element).closest('[data-close]')) promo.close();
  });
}

export {};
