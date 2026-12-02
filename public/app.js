(function () {
  'use strict';

  var tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    try { tg.ready(); tg.expand(); } catch (e) { /* старый клиент */ }
  }

  // ---------- утилиты ----------
  function $(sel, el) { return (el || document).querySelector(sel); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function plural(n, one, few, many) {
    var a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    if (b === 1) return one;
    return many;
  }
  function termLabel(d) {
    var map = { 1: '1 день', 3: '3 дня', 7: '1 неделя', 14: '2 недели', 30: '1 месяц', 60: '2 месяца', 90: '3 месяца', 180: '6 месяцев', 365: '1 год' };
    return map[d] || (d + ' ' + plural(d, 'день', 'дня', 'дней'));
  }
  function store(key, val) {
    try { if (val === undefined) return window.localStorage.getItem(key); window.localStorage.setItem(key, val); } catch (e) { /* приватный режим */ }
    return null;
  }
  function haptic(kind) {
    try {
      if (!tg || !tg.HapticFeedback) return;
      if (kind === 'ok') tg.HapticFeedback.notificationOccurred('success');
      else if (kind === 'err') tg.HapticFeedback.notificationOccurred('error');
      else tg.HapticFeedback.selectionChanged();
    } catch (e) { /* нет haptic */ }
  }

  var ICON = {
    search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></svg>',
    clover: '<svg class="clover" viewBox="0 0 24 24" fill="currentColor" stroke="none"><path d="M12 2.5a4 4 0 0 0-3.6 5.7A4 4 0 1 0 10.5 14l-1.1 6.3 1.9.6.7-4.2.7 4.2 1.9-.6-1.1-6.3a4 4 0 1 0 2.1-5.8A4 4 0 0 0 12 2.5z"/></svg>',
    plane: '<svg viewBox="0 0 24 24"><path d="M21 3L3 10.5l6.3 2.4L11.7 21l3.4-5.4L19.5 18z"/><path d="M9.3 12.9L21 3"/></svg>',
    arrow: '<svg viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    out: '<svg viewBox="0 0 24 24"><path d="M7 17L17 7M9 7h8v8"/></svg>',
    diamond: '<svg viewBox="0 0 24 24"><path d="M12 3l9 9-9 9-9-9z"/><path d="M12 8l4 4-4 4-4-4z"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    cross: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>'
  };
  var KIND_ICON = { number: '📱', username: '💎', gift: '🎁' };
  var KIND_NAME = { number: 'Обычный номер', username: 'NFT Username', gift: 'Подарок' };
  var STATUS = { pending: 'Ожидает оплаты', paid: 'Оплачена', active: 'Активна', done: 'Завершена', expired: 'Истекла', conflict: 'Нужен возврат', canceled: 'Отменена' };
  var PAID = { paid: 1, active: 1, done: 1 };

  // ---------- состояние ----------
  var S = {
    cfg: { currency: 'USDT', shopName: 'RENT', methods: [], support: '', starsPerUsdt: 0 },
    items: [], loaded: false, failed: false,
    cat: 'all', q: '', tab: 'home',
    rentals: null,
    sheet: null,  // оформление: {item, days, method, code, promo, promoMsg, promoErr, busy}
    order: null   // созданный заказ
  };
  var pollTimer = null, polling = false;

  function fmt(cents) { return (cents / 100).toFixed(2) + ' ' + S.cfg.currency; }
  function user() { return (tg && tg.initDataUnsafe && tg.initDataUnsafe.user) || null; }

  // ---------- API ----------
  function api(path, opt) {
    opt = opt || {};
    return fetch(path, {
      method: opt.method || 'GET',
      headers: { 'Content-Type': 'application/json', 'X-Telegram-Init-Data': (tg && tg.initData) || '' },
      body: opt.body ? JSON.stringify(opt.body) : undefined
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error(data.error || ('Ошибка ' + res.status));
        return data;
      });
    }, function () { throw new Error('Нет связи с сервером'); });
  }

  // ---------- тост ----------
  var toastTimer = null;
  function toast(msg, isErr) {
    var t = $('#toast');
    t.textContent = msg;
    t.className = 'toast' + (isErr ? ' err' : '');
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.hidden = true; }, 2800);
    if (isErr) haptic('err');
  }

  // ---------- тема ----------
  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    $('#theme-btn').textContent = theme === 'dark' ? '☀️' : '🌙';
    var bg = theme === 'dark' ? '#0b101b' : '#f3f6fc';
    try { tg && tg.setHeaderColor && tg.setHeaderColor(bg); tg && tg.setBackgroundColor && tg.setBackgroundColor(bg); } catch (e) { /* не поддерживается */ }
  }

  // ---------- каталог ----------
  var CATS = [
    ['all', 'Все', function () { return true; }],
    ['regular', 'Обычные', function (i) { return i.kind === 'number' && i.tier !== 'vip'; }],
    ['vip', '👑 VIP', function (i) { return i.tier === 'vip'; }],
    ['username', 'NFT Username', function (i) { return i.kind === 'username'; }],
    ['gift', '🎁 Подарки', function (i) { return i.kind === 'gift'; }]
  ];
  function inCat(id, item) {
    for (var k = 0; k < CATS.length; k++) if (CATS[k][0] === id) return CATS[k][2](item);
    return true;
  }
  function filtered() {
    var q = S.q.trim().toLowerCase().replace(/\s+/g, '');
    return S.items.filter(function (i) {
      return inCat(S.cat, i) && (!q || i.name.toLowerCase().replace(/\s+/g, '').indexOf(q) !== -1);
    });
  }

  function catsHtml() {
    return CATS.map(function (c) {
      var n = S.items.filter(c[2]).length;
      if (c[0] !== 'all' && n === 0) return '';
      return '<button type="button" class="cat' + (c[0] === 'vip' ? ' vip' : '') + (S.cat === c[0] ? ' on' : '') + '" data-cat="' + c[0] + '">' +
        esc(c[1]) + '<span class="n">' + n + '</span></button>';
    }).join('');
  }

  function cardHtml(i) {
    var cls = i.tier === 'vip' ? 'vip' : (i.kind === 'gift' ? 'gift' : (i.kind === 'number' ? 'number' : ''));
    var pill = (i.kind === 'number' && i.tier !== 'vip') ? 'p' + (1 + (i.id % 8)) : (i.kind === 'number' ? 'p4' : 'p0');
    var tile = i.kind === 'gift' ? '<span class="emoji">🎁</span>'
      : i.kind === 'number' ? '<span class="glyph">+888</span>' : '<span class="glyph">@</span>';
    var badge = i.tier === 'vip' ? '<span class="badge vip">👑 VIP</span>' : (i.kind === 'username' ? '<span class="badge">NFT</span>' : '');
    return '<button type="button" class="card' + (i.busy ? ' busy' : '') + '" data-item="' + i.id + '">' +
      '<div class="art ' + cls + '">' + ICON.clover + badge + '<div class="tile">' + tile + '</div>' +
      '<div class="pill ' + pill + '">' + esc(i.name) + '</div>' +
      (i.busy ? '<div class="busy-tag">Занят</div>' : '') + '</div>' +
      '<h3>' + esc(i.name) + '</h3>' +
      '<div class="prices"><div>В день<b>' + (i.per_day ? fmt(i.per_day) : '—') + '</b></div>' +
      '<div>Мин. цена<b>' + fmt(i.min_price) + '</b></div></div></button>';
  }

  function gridHtml() {
    if (!S.loaded) return '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
    if (S.failed) return '';
    var list = filtered();
    return list.length ? list.map(cardHtml).join('') : '';
  }
  function emptyHtml() {
    if (S.failed) return '<div class="empty">Не удалось загрузить каталог.<br>Потяни вниз или попробуй позже.</div>';
    if (S.loaded && !filtered().length) return '<div class="empty">Ничего не нашлось.</div>';
    return '';
  }
  function updateGrid() {
    var cats = $('#cats'), grid = $('#grid'), empty = $('#empty');
    if (!grid) return;
    cats.innerHTML = catsHtml();
    grid.innerHTML = gridHtml();
    empty.innerHTML = emptyHtml();
  }

  function renderHome() {
    $('#view').innerHTML =
      '<label class="search">' + ICON.search + '<input id="q" type="search" placeholder="Найти номер, username или подарок" value="' + esc(S.q) + '" autocomplete="off" enterkeyhint="search"></label>' +
      '<div class="eyebrow"><span>' + esc(S.cfg.shopName) + ' Market</span><i class="dot"></i><span class="sub">Аренда в Telegram</span></div>' +
      '<p class="lead">Выбирай номер, NFT-username или подарок. Сроки и цены указаны в карточке.</p>' +
      '<div class="cats" id="cats">' + catsHtml() + '</div>' +
      '<div class="grid" id="grid">' + gridHtml() + '</div><div id="empty">' + emptyHtml() + '</div>';
  }

  function loadItems() {
    return api('/api/items').then(function (items) {
      S.items = items; S.loaded = true; S.failed = false;
    }, function () {
      S.loaded = true; S.failed = !S.items.length;
    }).then(function () { if (S.tab === 'home') updateGrid(); });
  }

  // ---------- мои аренды / профиль ----------
  function loadRentals() {
    return api('/api/rentals/my').then(function (r) { S.rentals = r; }, function (e) {
      S.rentals = S.rentals || [];
      if (S.tab === 'rentals') toast(e.message, true);
    }).then(function () { if (S.tab === 'rentals' || S.tab === 'profile') renderView(); });
  }

  function renderRentals() {
    var body;
    if (S.rentals === null) body = '<div class="skeleton" style="height:84px"></div>';
    else if (!S.rentals.length) body = '<div class="empty">Пока нет аренд.<br>Выбери номер или username на главной.</div>';
    else {
      body = '<div class="list">' + S.rentals.map(function (r, idx) {
        return '<button type="button" class="row" data-rental="' + idx + '"><span class="ico">' + (KIND_ICON[r.item_kind] || '•') + '</span>' +
          '<span class="t"><b>' + esc(r.item_name) + '</b><span>' + termLabel(r.days) + ' · ' + fmt(r.total) + '</span></span>' +
          '<span class="st ' + esc(r.status) + '">' + esc(STATUS[r.status] || r.status) + '</span></button>';
      }).join('') + '</div>';
    }
    $('#view').innerHTML = '<h2 class="h2">Мои аренды</h2>' + body;
  }

  function renderProfile() {
    var u = user() || {};
    var name = [u.first_name, u.last_name].filter(Boolean).join(' ') || 'Гость';
    var list = S.rentals || [];
    var total = list.filter(function (r) { return PAID[r.status]; }).length;
    var live = list.filter(function (r) { return r.status === 'paid' || r.status === 'active'; }).length;
    $('#view').innerHTML = '<h2 class="h2">Профиль</h2>' +
      '<div class="me"><div class="avatar"><span>' + esc(name.charAt(0).toUpperCase()) + '</span></div><div><b>' + esc(name) + '</b>' +
      '<span>' + (u.username ? '@' + esc(u.username) : 'без username') + (u.id ? ' · ID ' + esc(u.id) : '') + '</span></div></div>' +
      '<div class="stats"><div class="stat"><b>' + total + '</b><span>Всего аренд</span></div><div class="stat"><b>' + live + '</b><span>Активных сейчас</span></div></div>' +
      (S.cfg.support ? '<button type="button" class="cta ghost" data-act="support">Написать в поддержку</button>' : '');
  }

  function renderView() {
    $('#view').style.animation = 'none';
    if (S.tab === 'home') renderHome();
    else if (S.tab === 'rentals') renderRentals();
    else renderProfile();
  }

  function setTab(tab) {
    S.tab = tab;
    var btns = document.querySelectorAll('.tab');
    for (var k = 0; k < btns.length; k++) btns[k].classList.toggle('on', btns[k].getAttribute('data-tab') === tab);
    renderView();
    window.scrollTo(0, 0);
    if (tab === 'home') loadItems();
    else loadRentals();
  }

  // ---------- оверлей ----------
  function showOverlay() {
    $('#overlay').hidden = false;
    document.body.classList.add('lock');
    try { tg && tg.BackButton && tg.BackButton.show(); } catch (e) { /* нет кнопки */ }
  }
  function closeOverlay(silent) {
    var wasPending = S.order && S.order.status === 'pending';
    S.sheet = null; S.order = null;
    stopPoll();
    $('#overlay').hidden = true;
    document.body.classList.remove('lock');
    try { tg && tg.BackButton && tg.BackButton.hide(); } catch (e) { /* нет кнопки */ }
    if (wasPending && !silent) toast('Заказ сохранён в «Мои аренды»');
    if (S.tab === 'home') loadItems(); else loadRentals();
  }
  function renderOverlay() {
    var el = $('#sheet'), keep = el.scrollTop;
    el.innerHTML = S.order ? orderHtml() : (S.sheet ? sheetHtml() : '');
    el.scrollTop = keep;
  }

  // ---------- оформление аренды ----------
  function openSheet(item) {
    if (item.busy) { toast('Этот лот сейчас занят', true); return; }
    var methods = S.cfg.methods;
    S.order = null;
    S.sheet = { item: item, days: item.terms[0][0], method: methods.length ? methods[0].id : '', code: '', promo: null, promoMsg: '', promoErr: false, busy: false };
    var el = $('#sheet'); el.scrollTop = 0;
    renderOverlay(); showOverlay();
  }

  function basePrice(s) {
    for (var k = 0; k < s.item.terms.length; k++) if (s.item.terms[k][0] === s.days) return s.item.terms[k][1];
    return s.item.min_price;
  }
  function lotIcon(item) {
    if (item.kind === 'gift') return '<div class="lot-ico emoji">🎁</div>';
    return '<div class="lot-ico">' + (item.kind === 'number' ? '+888' : '@') + '</div>';
  }
  function lotLabel(item) {
    if (item.tier === 'vip') return 'VIP номер';
    return KIND_NAME[item.kind] || 'Лот';
  }
  function methodIcon(id) {
    if (id === 'stars') return '<span class="pay-ico stars">★</span>';
    if (id === 'ton') return '<span class="pay-ico ton">' + ICON.diamond + '</span>';
    return '<span class="pay-ico">' + ICON.out + '</span>';
  }

  function sheetHtml() {
    var s = S.sheet, base = basePrice(s), total = s.promo ? s.promo.total : base;
    var terms = s.item.terms.map(function (t) {
      return '<button type="button" class="term' + (t[0] === s.days ? ' on' : '') + '" data-days="' + t[0] + '"><b>' + termLabel(t[0]) + '</b><span>' + fmt(t[1]) + '</span></button>';
    }).join('');
    var methods = S.cfg.methods.length ? S.cfg.methods.map(function (m) {
      return '<button type="button" class="pay' + (m.id === s.method ? ' on' : '') + '" data-method="' + esc(m.id) + '">' + methodIcon(m.id) +
        '<span class="pay-t"><b>' + esc(m.title) + '</b><span>' + esc(m.sub) + '</span></span><span class="radio"></span></button>';
    }).join('') : '<div class="no-pay">Оплата пока не подключена. Напишите в поддержку.</div>';
    var starsHint = (s.method === 'stars' && S.cfg.starsPerUsdt) ? '≈ ' + Math.max(1, Math.ceil(total / 100 * S.cfg.starsPerUsdt)) + ' ⭐ · ' : '';
    return '<div class="grab"></div><button type="button" class="x" data-act="close" aria-label="Закрыть">' + ICON.cross + '</button>' +
      '<p class="kicker">' + esc(S.cfg.shopName) + ' / Оформление аренды</p>' +
      '<h2 class="h1">Выбери свой срок.</h2>' +
      '<p class="p">Всё просто: актив, срок аренды, способ оплаты. Готово.</p>' +
      '<div class="lot">' + lotIcon(s.item) + '<div><small>' + esc(lotLabel(s.item)) + '</small><b>' + esc(s.item.name) + '</b></div></div>' +
      '<h3 class="sec">01 / Срок аренды</h3><div class="terms">' + terms + '</div><div class="rule"></div>' +
      '<h3 class="sec">02 / Способ оплаты</h3>' + methods +
      '<h3 class="sec">03 / Промокод <span>(необязательно)</span></h3>' +
      '<div class="promo"><input id="promo" type="text" placeholder="ВВЕДИ КОД" value="' + esc(s.code) + '" maxlength="32" autocomplete="off" autocapitalize="characters" spellcheck="false"><button type="button" data-act="promo">Применить</button></div>' +
      (s.promoMsg ? '<div class="note' + (s.promoErr ? ' err' : '') + '">' + esc(s.promoMsg) + '</div>' : '') +
      '<div class="total"><div><small>К оплате</small><b>' + (s.promo ? '<s>' + fmt(base) + '</s>' : '') + fmt(total) + '</b></div>' +
      '<div class="r"><b>' + termLabel(s.days) + '</b>' + starsHint + 'Итоговая стоимость</div></div>' +
      '<button type="button" class="cta" data-act="checkout"' + ((s.busy || !S.cfg.methods.length) ? ' disabled' : '') + '>' +
      (s.busy ? '<span class="spin"></span>Создаём счёт…' : 'Продолжить к оплате' + ICON.arrow) + '</button>' +
      '<p class="fine">◇ Прозрачная стоимость без скрытых платежей</p>';
  }

  function applyPromo(silent) {
    var s = S.sheet; if (!s) return;
    var input = $('#promo'), code = input ? input.value.trim() : s.code;
    s.code = code;
    if (!code) { s.promo = null; s.promoMsg = ''; renderOverlay(); return; }
    api('/api/promo', { method: 'POST', body: { item_id: s.item.id, days: s.days, promo: code } }).then(function (r) {
      if (S.sheet !== s) return;
      s.promo = r; s.code = r.code;
      s.promoErr = false; s.promoMsg = 'Промокод применён: ' + r.code;
      renderOverlay(); haptic('ok');
    }, function (e) {
      if (S.sheet !== s) return;
      s.promo = null; s.promoErr = true; s.promoMsg = e.message;
      renderOverlay();
    });
  }

  function checkout() {
    var s = S.sheet;
    if (!s || s.busy || !s.method) return;
    var input = $('#promo'); if (input) s.code = input.value.trim();
    s.busy = true; renderOverlay();
    api('/api/checkout', { method: 'POST', body: { item_id: s.item.id, days: s.days, method: s.method, promo: s.promo ? s.promo.code : '' } }).then(function (r) {
      S.sheet = null; S.order = r; S.rentals = null;
      $('#sheet').scrollTop = 0;
      renderOverlay(); startPoll(); haptic('ok');
    }, function (e) {
      s.busy = false; toast(e.message, true);
      if (S.sheet === s) renderOverlay();
    });
  }

  // ---------- экран заказа ----------
  var METHOD_TITLE = { xrocket: 'xRocket', stars: 'Telegram Stars', ton: 'TON / Tonkeeper' };

  function orderRight(o) {
    var info = o.info || {};
    if (o.method === 'stars' && info.stars) return info.stars + ' ⭐';
    if (o.method === 'ton' && info.ton) return info.ton + ' TON';
    return fmt(o.total);
  }
  function orderCard(o) {
    return '<div class="order"><div><small>Твой заказ</small><b>' + esc(o.item_name) + '</b><div class="ref">' + o.days + ' дн. · ' + esc(String(o.ref).slice(0, 14)) + '</div></div>' +
      '<div class="r"><small>К оплате</small><b>' + esc(orderRight(o)) + '</b></div></div>';
  }

  function orderHtml() {
    var o = S.order, close = '<div class="grab"></div><button type="button" class="x" data-act="close" aria-label="Закрыть">' + ICON.cross + '</button>';
    if (PAID[o.status]) {
      return close + '<div class="center"><div class="hero ok">' + ICON.check + '</div>' +
        '<p class="kicker">Оплата подтверждена</p><h2 class="h1">Готово.</h2>' +
        '<p class="p">Подтверждение отправлено в чат с ботом.' + (S.cfg.support ? ' Для получения товара: @' + esc(S.cfg.support) + '.' : '') + '</p></div>' +
        orderCard(o) +
        '<button type="button" class="cta" data-act="to-rentals">Мои аренды' + ICON.arrow + '</button>';
    }
    if (o.status !== 'pending') {
      return close + '<div class="center"><div class="hero bad">' + ICON.cross + '</div>' +
        '<p class="kicker">Заказ не оплачен</p><h2 class="h1">Время вышло.</h2>' +
        '<p class="p">Счёт больше не действует. Оформи аренду заново — это быстро.</p></div>' + orderCard(o) +
        '<button type="button" class="cta" data-act="close">Закрыть</button>';
    }
    var title = METHOD_TITLE[o.method] || 'выбранный способ';
    var hero = o.method === 'stars' ? '★' : (o.method === 'ton' ? ICON.diamond : ICON.out);
    var info = o.info || {};
    var wallet = '', main = '';
    if (o.method === 'ton') {
      wallet = '<div class="wallet">TON на адрес:<button type="button" class="copy" data-copy="' + esc(info.address) + '">' + esc(info.address) + '</button>' +
        'Комментарий:<button type="button" class="copy" data-copy="' + esc(info.comment) + '">' + esc(info.comment) + '</button>' +
        '<div class="warn">Не меняй сумму и комментарий.</div></div>';
      main = '<button type="button" class="cta" data-act="open-pay">Открыть Tonkeeper' + ICON.out + '</button>';
    } else if (o.method === 'stars') {
      main = '<button type="button" class="cta" data-act="open-pay">Оплатить ' + esc(info.stars || '') + ' ⭐</button>';
    } else {
      main = '<button type="button" class="cta" data-act="open-pay">Открыть ' + esc(title) + ICON.out + '</button>';
    }
    return close + '<div class="center"><div class="hero">' + hero + '</div>' +
      '<p class="kicker">Заказ создан</p><h2 class="h1">Осталось оплатить.</h2>' +
      '<p class="p">Твой заказ создан. Следующий шаг — оплата через ' + esc(title) + '.</p></div>' +
      orderCard(o) + wallet + main +
      '<button type="button" class="cta ghost" data-act="check">Проверить статус оплаты</button>' +
      '<p class="after">После подтверждения оплаты заказ появится в разделе «Мои аренды».<br><span class="live"><i></i>Проверяем оплату автоматически</span></p>';
  }

  function openExternal(url) {
    if (tg && tg.openLink) { try { tg.openLink(url); return; } catch (e) { /* fallthrough */ } }
    window.open(url, '_blank', 'noopener');
  }
  function openTgLink(url) {
    if (tg && tg.openTelegramLink && /^https:\/\/t\.me\//.test(url)) { try { tg.openTelegramLink(url); return; } catch (e) { /* fallthrough */ } }
    openExternal(url);
  }

  function openPay() {
    var o = S.order; if (!o || !o.url) { toast('Счёт не найден. Оформи аренду заново.', true); return; }
    if (o.method === 'stars') {
      if (tg && tg.openInvoice) {
        tg.openInvoice(o.url, function (status) {
          if (status === 'paid') { toast('Оплата получена, проверяем…'); [800, 2500, 6000].forEach(function (ms) { setTimeout(function () { checkOrder(false); }, ms); }); }
          else if (status === 'failed') toast('Оплата не прошла. Попробуй ещё раз.', true);
        });
      } else openTgLink(o.url);
    } else if (o.method === 'ton') openExternal(o.url);
    else openTgLink(o.url);
  }

  function checkOrder(manual) {
    var o = S.order;
    if (!o || polling) return Promise.resolve();
    polling = true;
    return api('/api/rentals/' + encodeURIComponent(o.ref)).then(function (r) {
      if (S.order !== o) return;
      var changed = r.status !== o.status;
      for (var k in r) o[k] = r[k];
      if (o.status === 'pending') {
        if (manual) toast('Платёж ещё ожидается. Попробуй чуть позже.');
      } else {
        stopPoll(); S.rentals = null;
        if (PAID[o.status]) haptic('ok');
      }
      if (changed) { $('#sheet').scrollTop = 0; renderOverlay(); }
    }, function (e) { if (manual) toast(e.message, true); }).then(function () { polling = false; });
  }
  function startPoll() { stopPoll(); pollTimer = setInterval(function () { checkOrder(false); }, 4000); }
  function stopPoll() { clearInterval(pollTimer); pollTimer = null; }

  function copyText(text) {
    function done() { toast('Скопировано'); haptic(); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else fallback();
    function fallback() {
      var ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); done(); } catch (e) { toast('Не удалось скопировать', true); }
      document.body.removeChild(ta);
    }
  }

  // ---------- события ----------
  function closest(el, sel) { while (el && el.nodeType === 1) { if (el.matches(sel)) return el; el = el.parentNode; } return null; }

  document.addEventListener('click', function (e) {
    var t = e.target, b;
    if ((b = closest(t, '#scrim'))) { closeOverlay(); return; }
    if ((b = closest(t, '.tab'))) { var tab = b.getAttribute('data-tab'); if (tab !== S.tab) { haptic(); setTab(tab); } return; }
    if ((b = closest(t, '#theme-btn'))) {
      var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      store('rent-theme', next); applyTheme(next); return;
    }
    if ((b = closest(t, '[data-cat]'))) { S.cat = b.getAttribute('data-cat'); haptic(); updateGrid(); return; }
    if ((b = closest(t, '[data-item]'))) {
      var id = Number(b.getAttribute('data-item'));
      for (var k = 0; k < S.items.length; k++) if (S.items[k].id === id) { haptic(); openSheet(S.items[k]); break; }
      return;
    }
    if ((b = closest(t, '[data-rental]'))) {
      var r = S.rentals && S.rentals[Number(b.getAttribute('data-rental'))];
      if (r) {
        S.sheet = null; S.order = JSON.parse(JSON.stringify(r));
        renderOverlay(); showOverlay();
        if (r.status === 'pending') { startPoll(); checkOrder(false); }
      }
      return;
    }
    if ((b = closest(t, '[data-days]')) && S.sheet) {
      S.sheet.days = Number(b.getAttribute('data-days')); haptic();
      var had = S.sheet.promo; S.sheet.promo = null; S.sheet.promoMsg = '';
      renderOverlay(); if (had) applyPromo(true); return;
    }
    if ((b = closest(t, '[data-method]')) && S.sheet) { S.sheet.method = b.getAttribute('data-method'); haptic(); renderOverlay(); return; }
    if ((b = closest(t, '[data-copy]'))) { copyText(b.getAttribute('data-copy')); return; }
    if ((b = closest(t, '[data-act]'))) {
      var act = b.getAttribute('data-act');
      if (act === 'close') closeOverlay();
      else if (act === 'promo') applyPromo(false);
      else if (act === 'checkout') checkout();
      else if (act === 'open-pay') openPay();
      else if (act === 'check') checkOrder(true);
      else if (act === 'to-rentals') { closeOverlay(true); setTab('rentals'); }
      else if (act === 'support') openTgLink('https://t.me/' + S.cfg.support);
    }
  });

  document.addEventListener('input', function (e) {
    if (e.target && e.target.id === 'q') { S.q = e.target.value; updateGrid(); }
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && e.target && e.target.id === 'promo') { e.preventDefault(); applyPromo(false); }
  });
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && S.order && S.order.status === 'pending') checkOrder(false);
  });
  if (tg) {
    try { tg.BackButton.onClick(function () { closeOverlay(); }); } catch (e) { /* нет кнопки */ }
    try { tg.onEvent('activated', function () { if (S.order && S.order.status === 'pending') checkOrder(false); }); } catch (e) { /* нет события */ }
  }

  // ---------- старт ----------
  (function init() {
    var saved = store('rent-theme');
    var theme = saved || (tg && tg.colorScheme) || 'dark';
    applyTheme(theme === 'light' ? 'light' : 'dark');
    var u = user();
    $('#avatar span').textContent = ((u && (u.first_name || u.username)) || 'R').charAt(0).toUpperCase();
    renderHome();
    api('/api/config').then(function (cfg) {
      S.cfg = cfg;
      document.title = cfg.shopName;
      if (S.tab === 'home') updateGrid();
    }, function () { /* оставляем значения по умолчанию */ });
    loadItems();
  })();
})();
