/* 카운슬로그 공통 화면 동작: 알림 메시지, 학생 검색, 작성 중 자동 저장, 저장 중 표시, 나가기 경고 */
(function () {
  'use strict';

  /* ---------- 알림 메시지: 닫기 버튼, 성공 메시지는 8초 뒤 흐려짐 ---------- */
  function initFlashes() {
    document.querySelectorAll('.flashes li').forEach(function (li) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'flash-close';
      btn.setAttribute('aria-label', '알림 닫기');
      btn.textContent = '×';
      btn.addEventListener('click', function () { li.remove(); });
      li.appendChild(btn);
      if (!li.classList.contains('flash-error')) {
        setTimeout(function () { li.classList.add('fade'); }, 8000);
      }
    });
  }

  /* ---------- 초성 검색 ---------- */
  var CHO = ['ㄱ', 'ㄲ', 'ㄴ', 'ㄷ', 'ㄸ', 'ㄹ', 'ㅁ', 'ㅂ', 'ㅃ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅉ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ'];
  function chosung(text) {
    var out = '';
    for (var i = 0; i < text.length; i++) {
      var code = text.charCodeAt(i) - 0xac00;
      out += (code >= 0 && code <= 11171) ? CHO[Math.floor(code / 588)] : text[i];
    }
    return out;
  }
  function isChosungOnly(q) { return /^[ㄱ-ㅎ]+$/.test(q); }
  function matches(label, q) {
    var hay = label.replace(/\s+/g, '').toLowerCase();
    var needle = q.replace(/\s+/g, '').toLowerCase();
    if (!needle) return true;
    if (hay.indexOf(needle) !== -1) return true;
    return isChosungOnly(needle) && chosung(hay).indexOf(needle) !== -1;
  }

  /* select[data-student-search] 위에 검색칸을 붙여, 이름·초성·학번·반으로 목록을 좁힌다.
     select는 그대로 두므로 자바스크립트가 꺼져 있어도 폼은 동작한다. */
  function initStudentSearch() {
    document.querySelectorAll('select[data-student-search]').forEach(function (select, n) {
      var wrap = document.createElement('div');
      wrap.className = 'student-search';
      var id = 'student-search-' + n;
      wrap.innerHTML =
        '<label class="sr-only" for="' + id + '">학생 검색</label>' +
        '<input type="search" id="' + id + '" autocomplete="off" placeholder="이름·초성(ㅎㄱㄷ)·학번으로 찾기">' +
        '<p class="form-hint" aria-live="polite"></p>';
      select.parentNode.insertBefore(wrap, select);
      var input = wrap.querySelector('input');
      var hint = wrap.querySelector('p');
      input.setAttribute('aria-controls', select.id || '');

      function apply() {
        var q = input.value.trim();
        var first = null;
        var count = 0;
        Array.prototype.forEach.call(select.options, function (opt) {
          if (!opt.value) return;
          // 학년·반 필터가 이미 숨긴 항목은 건드리지 않는다
          if (opt.dataset.filteredOut === '1') { opt.hidden = true; return; }
          var ok = matches(opt.textContent, q);
          opt.hidden = !ok;
          if (ok) { count++; if (!first) first = opt; }
        });
        if (!q) { hint.textContent = ''; return; }
        hint.textContent = count ? count + '명 찾음' + (count === 1 ? ' · Enter로 선택' : '') : '찾는 학생이 없습니다';
        if (count === 1 && first) {
          select.value = first.value;
          select.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
      input.addEventListener('input', apply);
      input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
          e.preventDefault();
          var firstVisible = Array.prototype.find.call(select.options, function (o) { return o.value && !o.hidden; });
          if (firstVisible) {
            select.value = firstVisible.value;
            select.dispatchEvent(new Event('change', { bubbles: true }));
            var next = select.form && select.form.querySelector('[name="summary"]');
            (next || select).focus();
          }
        }
      });
      select.addEventListener('student-filter-changed', apply);
    });
  }

  /* ---------- 작성 중 자동 저장 (form[data-draft="키"]) ---------- */
  var DRAFT_FIELDS = 'input:not([type=file]):not([type=hidden]):not([type=password]):not([type=search]), select, textarea';
  function initDrafts() {
    var forms = document.querySelectorAll('form[data-draft]');
    // 저장에 성공해 다른 화면으로 넘어왔으면 임시 저장분을 지운다
    // (같은 작성 화면이 다시 열렸다면 입력 오류로 되돌아온 것이므로 남겨 두고 복원한다)
    Object.keys(sessionStorage).forEach(function (k) {
      if (k.indexOf('draft-submitted:') !== 0) return;
      var key = k.slice('draft-submitted:'.length);
      var backOnForm = Array.prototype.some.call(forms, function (f) { return f.dataset.draft === key && !f.dataset.quick; });
      if (!backOnForm) localStorage.removeItem('draft:' + key);
      sessionStorage.removeItem(k);
    });

    forms.forEach(function (form) {
      var key = 'draft:' + form.dataset.draft;
      var saved = null;
      try { saved = JSON.parse(localStorage.getItem(key) || 'null'); } catch (e) { saved = null; }
      if (saved && saved.values) {
        var restored = false;
        form.querySelectorAll(DRAFT_FIELDS).forEach(function (el) {
          if (!el.name || !(el.name in saved.values)) return;
          var v = saved.values[el.name];
          if (el.type === 'checkbox' || el.type === 'radio') { el.checked = (v === true || v === el.value); }
          else if (v && el.value !== v) { el.value = v; restored = true; }
          el.dispatchEvent(new Event('change', { bubbles: true }));
        });
        if (restored) {
          var note = document.createElement('p');
          note.className = 'notice-banner';
          note.setAttribute('role', 'status');
          note.innerHTML = '작성하던 내용을 불러왔습니다. <button type="button" class="link-btn">지우고 새로 쓰기</button>';
          note.querySelector('button').addEventListener('click', function () {
            localStorage.removeItem(key);
            form.reset();
            note.remove();
          });
          form.parentNode.insertBefore(note, form);
        }
      }
      var timer = null;
      function save() {
        var values = {};
        var hasText = false;
        form.querySelectorAll(DRAFT_FIELDS).forEach(function (el) {
          if (!el.name) return;
          if (el.type === 'checkbox') values[el.name] = el.checked;
          else if (el.type === 'radio') { if (el.checked) values[el.name] = el.value; }
          else values[el.name] = el.value;
          if ((el.tagName === 'TEXTAREA' || el.name === 'summary') && el.value.trim()) hasText = true;
        });
        if (hasText) localStorage.setItem(key, JSON.stringify({ at: Date.now(), values: values }));
      }
      form.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(save, 400); });
      form.addEventListener('submit', function () { save(); sessionStorage.setItem('draft-submitted:' + form.dataset.draft, '1'); });
    });
  }

  /* ---------- Ctrl/⌘+Enter 저장, 저장 중 표시, 나가기 경고 ---------- */
  function initForms() {
    document.querySelectorAll('form[data-busy]').forEach(function (form) {
      form.addEventListener('keydown', function (e) {
        if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
          e.preventDefault();
          if (form.requestSubmit) form.requestSubmit(); else form.submit();
        }
      });
      form.addEventListener('submit', function (e) {
        if (form.dataset.submitting === '1') { e.preventDefault(); return; }
        if (e.defaultPrevented || !form.checkValidity()) return;
        form.dataset.submitting = '1';
        var btn = form.querySelector('button[type=submit]:not([formaction]), button:not([type])');
        if (btn) {
          btn.dataset.label = btn.textContent;
          btn.textContent = '저장 중…';
          btn.setAttribute('aria-busy', 'true');
          // 뒤로 가기로 돌아왔을 때 버튼이 묶여 있지 않게
          setTimeout(function () { btn.disabled = true; }, 0);
        }
      });
    });
    window.addEventListener('pageshow', function () {
      document.querySelectorAll('form[data-busy]').forEach(function (form) {
        form.dataset.submitting = '';
        form.querySelectorAll('button[aria-busy]').forEach(function (b) {
          b.disabled = false; b.removeAttribute('aria-busy'); if (b.dataset.label) b.textContent = b.dataset.label;
        });
      });
    });

    var dirty = false;
    document.querySelectorAll('form[data-guard]').forEach(function (form) {
      form.addEventListener('input', function () { dirty = true; });
      form.addEventListener('submit', function () { dirty = false; });
    });
    window.addEventListener('beforeunload', function (e) {
      if (dirty) { e.preventDefault(); e.returnValue = ''; }
    });
  }

  /* ---------- 칸 옆 오류 표시 (form[data-validate]) ----------
     빠진 칸 아래에 문장을 달고, 폼 위 요약에서 그 칸으로 이동할 수 있게 한다. */
  function fieldLabel(el) {
    var label = el.closest('label') || (el.id && document.querySelector('label[for="' + el.id + '"]'));
    if (!label) return el.name;
    var text = '';
    label.childNodes.forEach(function (n) { if (n.nodeType === 3) text += n.textContent; });
    return (text.trim() || label.textContent.trim()).split('\n')[0].replace(/\(.*?\)/g, '').trim();
  }
  function eulReul(word) {
    var c = word.charCodeAt(word.length - 1) - 0xac00;
    return (c >= 0 && c <= 11171 && c % 28 !== 0) ? word + '을' : word + '를';
  }
  function clearError(el) {
    el.removeAttribute('aria-invalid');
    var msg = document.getElementById(el.id + '-error');
    if (msg) msg.remove();
    var described = (el.getAttribute('aria-describedby') || '').split(' ').filter(function (x) { return x && x !== el.id + '-error'; });
    if (described.length) el.setAttribute('aria-describedby', described.join(' ')); else el.removeAttribute('aria-describedby');
  }
  function markField(el, text) {
    el.setAttribute('aria-invalid', 'true');
    var p = document.createElement('p');
    p.className = 'field-error';
    p.id = el.id + '-error';
    p.textContent = text;
    (el.closest('label') || el).insertAdjacentElement(el.closest('label') ? 'beforeend' : 'afterend', p);
    el.setAttribute('aria-describedby', ((el.getAttribute('aria-describedby') || '') + ' ' + p.id).trim());
  }
  function showSummary(form, n, bad) {
    var box = document.createElement('div');
    box.className = 'error-summary';
    box.setAttribute('role', 'alert');
    box.setAttribute('tabindex', '-1');
    box.dataset.for = String(n);
    box.innerHTML = '<strong>저장하지 못했습니다. ' + bad.length + '곳을 확인해 주세요.</strong><ul></ul>';
    bad.forEach(function (b) {
      var li = document.createElement('li');
      var a = document.createElement('a');
      a.href = '#' + b.el.id;
      a.textContent = b.text;
      a.addEventListener('click', function (ev) { ev.preventDefault(); b.el.focus(); });
      li.appendChild(a);
      box.querySelector('ul').appendChild(li);
    });
    form.parentNode.insertBefore(box, form);
    box.focus();
  }

  /* 서버가 돌려보낸 칸별 오류와 입력값(data-server-errors, data-posted)을 화면에 다시 채운다 */
  function applyServerErrors() {
    document.querySelectorAll('form[data-server-errors]').forEach(function (form, n) {
      var errors = {}, posted = {};
      try { errors = JSON.parse(form.dataset.serverErrors || '{}'); posted = JSON.parse(form.dataset.posted || '{}'); } catch (e) { return; }
      Object.keys(posted).forEach(function (name) {
        var el = form.elements[name];
        if (!el || el.type === 'file' || el.type === 'hidden' || !el.tagName) return;
        if (el.tagName === 'SELECT' && !Array.prototype.some.call(el.options, function (o) { return o.value === posted[name]; })) return;
        el.value = posted[name];
        el.dispatchEvent(new Event('change', { bubbles: true }));
      });
      var bad = [];
      Object.keys(errors).forEach(function (name, i) {
        var el = form.elements[name];
        if (!el || !el.tagName) return;
        if (!el.id) el.id = 'srv' + n + '-' + i;
        markField(el, errors[name]);
        bad.push({ el: el, text: errors[name] });
      });
      // 화면에 나온 순서대로 보여 준다
      bad.sort(function (x, y) { return x.el.compareDocumentPosition(y.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1; });
      if (bad.length) {
        document.querySelectorAll('.flashes li.flash-error').forEach(function (li) {
          if (li.textContent.indexOf('저장하지 못했습니다') === 0) li.remove();
        });
        showSummary(form, 'srv' + n, bad);
      }
    });
  }

  function initValidation() {
    document.querySelectorAll('form[data-validate]').forEach(function (form, n) {
      form.setAttribute('novalidate', '');
      form.addEventListener('submit', function (e) {
        var old = form.parentNode.querySelector('.error-summary[data-for="' + n + '"]');
        if (old) old.remove();
        var bad = [];
        form.querySelectorAll('input, select, textarea').forEach(function (el, i) {
          if (!el.willValidate) return;
          if (!el.id) el.id = 'f' + n + '-' + (el.name || i);
          clearError(el);
          if (el.checkValidity()) return;
          var name = fieldLabel(el);
          var text = el.validity.valueMissing ? eulReul(name) + ' 입력해 주세요.' : name + ' 값을 확인해 주세요.';
          if (el.validity.valueMissing && el.tagName === 'SELECT') text = eulReul(name) + ' 골라 주세요.';
          markField(el, text);
          bad.push({ el: el, text: text });
        });
        if (!bad.length) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        showSummary(form, n, bad);
      }, true);
      form.addEventListener('input', function (e) {
        if (e.target.getAttribute('aria-invalid') === 'true' && e.target.checkValidity()) clearError(e.target);
      });
      form.addEventListener('change', function (e) {
        if (e.target.getAttribute && e.target.getAttribute('aria-invalid') === 'true' && e.target.checkValidity()) clearError(e.target);
      });
    });
  }

  /* ---------- 새 틀: 어디서든 학생 찾기 (Ctrl+K) ---------- */
  function initGlobalSearch() {
    var box = document.querySelector('[data-global-search]');
    if (!box) return;
    var input = box.querySelector('input');
    var list = box.querySelector('ul');
    var students = null, loading = null, items = [], active = -1;
    function load() {
      if (students) return Promise.resolve(students);
      if (!loading) {
        loading = fetch(box.dataset.url, { credentials: 'same-origin' })
          .then(function (r) { return r.ok ? r.json() : []; })
          .then(function (d) { students = d; return d; })
          .catch(function () { students = []; return students; });
      }
      return loading;
    }
    function close() { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); active = -1; }
    function go(s) { window.location.href = box.dataset.detail.replace(/0$/, String(s.id)); }
    function setActive(i) {
      active = i;
      Array.prototype.forEach.call(list.children, function (li, n) { li.setAttribute('aria-selected', n === i ? 'true' : 'false'); });
      if (i >= 0 && list.children[i]) { input.setAttribute('aria-activedescendant', list.children[i].id); list.children[i].scrollIntoView({ block: 'nearest' }); }
    }
    function render() {
      var q = input.value.trim();
      if (!q) { close(); return; }
      load().then(function (all) {
        items = all.filter(function (s) { return matches(s.name + ' ' + s.no + ' ' + s.klass, q) || matches(s.name, q); }).slice(0, 12);
        list.innerHTML = '';
        if (!items.length) {
          var li = document.createElement('li'); li.className = 'empty'; li.textContent = '찾는 학생이 없습니다';
          list.appendChild(li);
        }
        items.forEach(function (s, n) {
          var li = document.createElement('li');
          li.id = 'gs-opt-' + n; li.setAttribute('role', 'option');
          var b = document.createElement('strong'); b.textContent = s.name;
          var m = document.createElement('span'); m.textContent = [s.klass, s.no].filter(Boolean).join(' · ');
          li.appendChild(b); li.appendChild(m);
          li.addEventListener('mousedown', function (e) { e.preventDefault(); go(s); });
          list.appendChild(li);
        });
        list.hidden = false; input.setAttribute('aria-expanded', 'true');
        setActive(items.length ? 0 : -1);
      });
    }
    input.addEventListener('focus', load);
    input.addEventListener('input', render);
    input.addEventListener('blur', function () { setTimeout(close, 100); });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' && items.length) { e.preventDefault(); setActive((active + 1) % items.length); }
      else if (e.key === 'ArrowUp' && items.length) { e.preventDefault(); setActive((active - 1 + items.length) % items.length); }
      else if (e.key === 'Enter' && active >= 0 && items[active]) { e.preventDefault(); go(items[active]); }
      else if (e.key === 'Escape') { input.value = ''; close(); }
    });
    document.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); input.focus(); input.select(); }
    });
  }

  /* ---------- 가림 모드: 누가 들어오면 이름·내용 흐리게 ---------- */
  function initMask() {
    var btn = document.querySelector('[data-mask-toggle]');
    if (!btn) return;
    function apply(on) {
      document.body.classList.toggle('masked', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      var label = btn.querySelector('.mask-label') || btn;
      label.textContent = on ? '가림 해제' : '가림 모드';
      btn.title = on ? '가림 해제' : '이름·내용 가리기';
    }
    apply(sessionStorage.getItem('counselog-masked') === '1');
    btn.addEventListener('click', function () {
      var on = !document.body.classList.contains('masked');
      sessionStorage.setItem('counselog-masked', on ? '1' : '0');
      apply(on);
    });
  }

  /* ---------- 오늘: 방금 상담 카드 (학생 칩 ↔ 다른 학생 고르기, 자세히 쓰기 링크) ---------- */
  function initComposer() {
    document.querySelectorAll('form[data-composer]').forEach(function (form) {
      var other = form.querySelector('[data-other-radio]');
      var select = form.querySelector('[data-other-select]');
      var link = form.querySelector('[data-detail-link]');
      var base = link ? link.getAttribute('href') : '';
      function current() {
        var r = form.querySelector('input[name="student_id"]:checked');
        if (r && r.value) return r.value;
        return select ? select.value : '';
      }
      function sync() {
        if (!link) return;
        var id = current();
        link.setAttribute('href', id ? base + (base.indexOf('?') < 0 ? '?' : '&') + 'student_id=' + encodeURIComponent(id) : base);
      }
      if (select && other) {
        select.addEventListener('change', function () { if (select.value) other.checked = true; sync(); });
        other.addEventListener('change', function () {
          var search = select.parentNode.querySelector('.student-search input');
          (search || select).focus();
        });
      }
      form.addEventListener('change', sync);
      sync();
    });
  }

  /* ---------- 기록 쓰기: 유형 select → 알약 칩, 날짜·교시 빠른 버튼 ---------- */
  function initTypeChips() {
    document.querySelectorAll('select[data-type-chips]').forEach(function (select, n) {
      var box = document.createElement('div');
      box.className = 'chip-row type-chip-box';
      box.setAttribute('role', 'radiogroup');
      box.setAttribute('aria-label', '상담 유형');
      select.parentNode.insertBefore(box, select.nextSibling);
      select.classList.add('is-chip-source');
      var label = document.querySelector('label[for="' + select.id + '"]');
      if (label) label.removeAttribute('for');
      function build() {
        box.innerHTML = '';
        Array.prototype.forEach.call(select.options, function (opt) {
          var l = document.createElement('label');
          l.className = 'type-chip';
          var r = document.createElement('input');
          r.type = 'radio';
          r.name = '_type_pick_' + n;
          r.value = opt.value;
          r.checked = opt.selected;
          r.addEventListener('change', function () {
            if (!r.checked) return;
            select.value = r.value;
            select.dispatchEvent(new Event('change', { bubbles: true }));
          });
          var sp = document.createElement('span');
          sp.textContent = opt.textContent;
          l.appendChild(r); l.appendChild(sp);
          box.appendChild(l);
        });
      }
      function sync() {
        box.querySelectorAll('input').forEach(function (r) { r.checked = r.value === select.value; });
      }
      build();
      new MutationObserver(build).observe(select, { childList: true });
      select.addEventListener('change', sync);
      select.addEventListener('input', sync);
      setTimeout(sync, 0);
    });
  }

  function initPicks() {
    var groups = {};
    document.querySelectorAll('button.pick[data-fill]').forEach(function (b) {
      var sel = b.dataset.fill;
      (groups[sel] = groups[sel] || []).push(b);
    });
    Object.keys(groups).forEach(function (sel) {
      var input = document.querySelector(sel);
      if (!input) return;
      var btns = groups[sel];
      function sync() { btns.forEach(function (b) { b.setAttribute('aria-pressed', b.dataset.value === input.value ? 'true' : 'false'); }); }
      btns.forEach(function (b) {
        b.addEventListener('click', function () {
          input.value = b.dataset.value;
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
          sync();
        });
      });
      input.addEventListener('input', sync);
      input.addEventListener('change', sync);
      sync();
      setTimeout(sync, 0);
    });
  }

  /* ---------- 펼침 상자(달 고르기 등): 바깥 누르면·Esc로 닫기, 학년도 넘기기 ---------- */
  function initPopovers() {
    document.querySelectorAll('details[data-popover]').forEach(function (d) {
      document.addEventListener('click', function (e) { if (d.open && !d.contains(e.target)) d.open = false; });
      d.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && d.open) { d.open = false; d.querySelector('summary').focus(); }
      });
      d.querySelectorAll('[data-mp-go]').forEach(function (a) {
        a.addEventListener('click', function (e) {
          var target = d.querySelector('[data-mp-year="' + a.dataset.mpGo + '"]');
          if (!target) return;
          e.preventDefault();
          d.querySelectorAll('[data-mp-year]').forEach(function (y) { y.hidden = y !== target; });
          var focusNext = target.querySelector('[data-mp-go="' + a.dataset.mpGo + '"]') || target.querySelector('.mp-month');
          var back = target.querySelector('.mp-arrow[data-mp-go]');
          (back || focusNext).focus();
        });
      });
    });
  }

  /* ---------- 더보기 메뉴 (위쪽 ⋯ 와 휴대폰 아래 더보기가 같은 메뉴를 연다) ---------- */
  function initMoreMenu() {
    var menu = document.getElementById('more-menu');
    var toggles = document.querySelectorAll('[data-more-toggle]');
    var scrim = document.querySelector('[data-more-close]');
    if (!menu || !toggles.length) return;
    var opener = null;
    function isOpen() { return !menu.hidden; }
    function set(on, from) {
      menu.hidden = !on;
      document.body.classList.toggle('more-open', on);
      if (scrim) scrim.hidden = !on;
      toggles.forEach(function (t) { t.setAttribute('aria-expanded', on ? 'true' : 'false'); });
      if (on) {
        opener = from || null;
        var first = menu.querySelector('a, button');
        if (first) first.focus();
      } else if (from !== false && opener) {
        opener.focus();
        opener = null;
      }
    }
    toggles.forEach(function (t) {
      t.addEventListener('click', function (e) { e.stopPropagation(); set(!isOpen(), t); });
    });
    if (scrim) scrim.addEventListener('click', function () { set(false); });
    document.addEventListener('click', function (e) {
      if (!isOpen()) return;
      if (menu.contains(e.target)) return;
      set(false, false);
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && isOpen()) { e.preventDefault(); set(false); }
    });
  }

  /* ---------- 탭 (스크립트가 없으면 모든 칸이 차례로 보인다) ---------- */
  function initTabs() {
    document.querySelectorAll('[data-tabs]').forEach(function (root) {
      var list = root.querySelector('[role="tablist"]');
      var tabs = Array.prototype.slice.call(root.querySelectorAll('[role="tab"]'));
      if (!list || !tabs.length) return;
      list.hidden = false;
      root.classList.add('is-ready');
      function select(tab, focus) {
        tabs.forEach(function (t) {
          var on = t === tab;
          t.setAttribute('aria-selected', on ? 'true' : 'false');
          t.tabIndex = on ? 0 : -1;
          var panel = document.getElementById(t.getAttribute('aria-controls'));
          if (panel) panel.hidden = !on;
        });
        if (focus) tab.focus();
        if (history.replaceState) history.replaceState(null, '', '#' + tab.getAttribute('aria-controls').replace('panel-', ''));
      }
      tabs.forEach(function (t, i) {
        t.addEventListener('click', function () { select(t, false); });
        t.addEventListener('keydown', function (e) {
          var n = null;
          if (e.key === 'ArrowRight') n = (i + 1) % tabs.length;
          else if (e.key === 'ArrowLeft') n = (i - 1 + tabs.length) % tabs.length;
          else if (e.key === 'Home') n = 0;
          else if (e.key === 'End') n = tabs.length - 1;
          if (n !== null) { e.preventDefault(); select(tabs[n], true); }
        });
      });
      var fromHash = tabs.filter(function (t) { return '#' + t.getAttribute('aria-controls').replace('panel-', '') === location.hash; })[0];
      select(fromHash || tabs[0], false);
      // 같은 화면 안의 #ai 같은 링크로 탭 바꾸기
      document.addEventListener('click', function (e) {
        var a = e.target.closest && e.target.closest('a[href^="#"]');
        if (!a) return;
        var hit = tabs.filter(function (t) { return '#' + t.getAttribute('aria-controls').replace('panel-', '') === a.getAttribute('href'); })[0];
        if (!hit) return;
        e.preventDefault();
        select(hit, true);
        list.scrollIntoView({ block: 'nearest' });
      });
    });
  }

  /* 연락처처럼 잠깐만 보여 줄 것: 열고 나서 정한 시간이 지나면 닫는다 */
  function initAutoClose() {
    document.querySelectorAll('details[data-auto-close]').forEach(function (d) {
      var timer = null;
      d.addEventListener('toggle', function () {
        clearTimeout(timer);
        if (d.open) timer = setTimeout(function () { d.open = false; }, Number(d.dataset.autoClose) * 1000);
      });
    });
    // 접힌 칸 안에 고른 값이 있으면 펼쳐서 보여 준다
    document.querySelectorAll('details.more-types').forEach(function (d) {
      if (d.querySelector('input:checked')) d.open = true;
    });
  }

  /* ---------- 기록 쓰기: 고른 학생의 지난 기록 ---------- */
  function initPrevLogs() {
    var box = document.querySelector('[data-prev-logs]');
    var select = document.getElementById('student-select');
    if (!box || !select) return;
    var body = box.querySelector('[data-prev-body]');
    function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
    function show(nodes) { body.innerHTML = ''; nodes.forEach(function (n) { body.appendChild(n); }); }
    var seq = 0;
    function load() {
      var id = select.value;
      if (!id) { show([el('p', 'empty-state', '학생을 고르면 지난 기록이 여기에 나옵니다.')]); return; }
      var mine = ++seq;
      var url = box.dataset.url.replace(/\/0\//, '/' + id + '/') + (box.dataset.exclude ? '?exclude=' + box.dataset.exclude : '');
      fetch(url, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
        if (mine !== seq) return;
        if (!d.logs.length) { show([el('p', 'empty-state', '이 학생의 첫 기록입니다.')]); return; }
        var nodes = [];
        var plan = d.logs.filter(function (l) { return l.plan; })[0];
        if (plan) {
          var c = el('div', 'prev-plan');
          c.appendChild(el('p', 'prev-plan-title', '지난번 실천 계획'));
          c.appendChild(el('p', 'pii', plan.plan));
          nodes.push(c);
        }
        d.logs.forEach(function (l) {
          var a = el('a', 'prev-item');
          a.href = l.url;
          a.appendChild(el('span', 'prev-meta', l.date + (l.period ? ' ' + l.period : '') + ' · ' + l.type));
          a.appendChild(el('span', 'pii', l.summary));
          nodes.push(a);
        });
        var more = el('a', 'prev-more', '학생 화면에서 모두 보기 (' + d.total + '건)');
        more.href = d.detail_url;
        nodes.push(more);
        show(nodes);
      }).catch(function () { if (mine === seq) show([el('p', 'empty-state', '지난 기록을 불러오지 못했습니다.')]); });
    }
    select.addEventListener('change', load);
    load();
  }


  /* ---------- 한글 자동 입력: 키보드가 영문 상태여도 두벌식 한글로 바꿔 넣는다 ----------
     운영체제 한글 입력기가 켜져 있으면(조합 중 keyCode 229) 아무것도 하지 않는다.
     한/영 키를 누르면 이 화면에서는 꺼지고, 그다음부터는 키보드 한/영 키가 그대로 동작한다. */
  var HG_CHO = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ';
  var HG_JUNG = 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ';
  var HG_JONG = ['', 'ㄱ', 'ㄲ', 'ㄳ', 'ㄴ', 'ㄵ', 'ㄶ', 'ㄷ', 'ㄹ', 'ㄺ', 'ㄻ', 'ㄼ', 'ㄽ', 'ㄾ', 'ㄿ', 'ㅀ', 'ㅁ', 'ㅂ', 'ㅄ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ'];
  var HG_KEYS = { q: 'ㅂ', w: 'ㅈ', e: 'ㄷ', r: 'ㄱ', t: 'ㅅ', y: 'ㅛ', u: 'ㅕ', i: 'ㅑ', o: 'ㅐ', p: 'ㅔ',
    a: 'ㅁ', s: 'ㄴ', d: 'ㅇ', f: 'ㄹ', g: 'ㅎ', h: 'ㅗ', j: 'ㅓ', k: 'ㅏ', l: 'ㅣ',
    z: 'ㅋ', x: 'ㅌ', c: 'ㅊ', v: 'ㅍ', b: 'ㅠ', n: 'ㅜ', m: 'ㅡ' };
  var HG_SHIFT = { q: 'ㅃ', w: 'ㅉ', e: 'ㄸ', r: 'ㄲ', t: 'ㅆ', o: 'ㅒ', p: 'ㅖ' };
  var HG_VOWEL_PAIR = { 'ㅗㅏ': 'ㅘ', 'ㅗㅐ': 'ㅙ', 'ㅗㅣ': 'ㅚ', 'ㅜㅓ': 'ㅝ', 'ㅜㅔ': 'ㅞ', 'ㅜㅣ': 'ㅟ', 'ㅡㅣ': 'ㅢ' };
  var HG_JONG_PAIR = { 'ㄱㅅ': 'ㄳ', 'ㄴㅈ': 'ㄵ', 'ㄴㅎ': 'ㄶ', 'ㄹㄱ': 'ㄺ', 'ㄹㅁ': 'ㄻ', 'ㄹㅂ': 'ㄼ', 'ㄹㅅ': 'ㄽ',
    'ㄹㅌ': 'ㄾ', 'ㄹㅍ': 'ㄿ', 'ㄹㅎ': 'ㅀ', 'ㅂㅅ': 'ㅄ' };
  var HG_JONG_SPLIT = {};
  Object.keys(HG_JONG_PAIR).forEach(function (k) { HG_JONG_SPLIT[HG_JONG_PAIR[k]] = [k[0], k[1]]; });

  function hangulAssemble(jamos) {
    var out = '';
    var cho = '', jung = '', jong = '';
    function flush() {
      if (cho && jung) {
        out += String.fromCharCode(0xac00 + (HG_CHO.indexOf(cho) * 21 + HG_JUNG.indexOf(jung)) * 28 + HG_JONG.indexOf(jong));
      } else {
        out += cho + jung;
      }
      cho = jung = jong = '';
    }
    jamos.forEach(function (j) {
      var isVowel = HG_JUNG.indexOf(j) >= 0;
      if (!isVowel) {
        if (cho && jung && !jong && HG_JONG.indexOf(j) > 0) { jong = j; return; }
        if (jong && HG_JONG_PAIR[jong + j]) { jong = HG_JONG_PAIR[jong + j]; return; }
        if (cho || jung) flush();
        cho = j;
        return;
      }
      if (jong) {
        var moved = jong;
        if (HG_JONG_SPLIT[jong]) { jong = HG_JONG_SPLIT[moved][0]; moved = HG_JONG_SPLIT[moved][1]; } else { jong = ''; }
        flush();
        cho = moved; jung = j;
        return;
      }
      if (jung) {
        if (HG_VOWEL_PAIR[jung + j]) { jung = HG_VOWEL_PAIR[jung + j]; return; }
        flush();
        jung = j;
        return;
      }
      jung = j;
    });
    flush();
    return out;
  }

  var HG_SKIP_NAME = /(key|token|secret|pass|email|mail|url|link|phone|tel|student_no|_no$|^no$|code|time|date|id$)/i;
  function hangulTarget(el) {
    if (!el || el.readOnly || el.disabled || el.closest('[data-latin]')) return false;
    if (el.tagName === 'TEXTAREA') return true;
    if (el.tagName !== 'INPUT') return false;
    var type = (el.getAttribute('type') || 'text').toLowerCase();
    if (type !== 'text' && type !== 'search') return false;
    if ((el.getAttribute('inputmode') || '') && el.getAttribute('inputmode') !== 'text') return false;
    return !HG_SKIP_NAME.test((el.name || '') + ' ' + (el.id || ''));
  }

  var IS_MAC = /Mac/i.test(navigator.platform || '');
  function initHangulInput() {
    var btn = document.querySelector('[data-hangul-toggle]');
    var stored = null;
    try { stored = localStorage.getItem('counselog-hangul'); } catch (e) { /* 저장소를 못 쓰면 기본값 */ }
    var enabled = stored !== 'off';
    var state = null; // { el, start, jamos, len }
    var internal = false;

    function paint() {
      if (!btn) return;
      btn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
      btn.title = enabled
        ? '영문 키보드 상태여도 한글로 입력됩니다. 영어를 쓰려면 한/영 키를 누르세요.'
        : '키보드 한/영 상태 그대로 입력됩니다.';
    }
    function reset() { state = null; }
    paint();

    if (btn) {
      btn.addEventListener('click', function () {
        enabled = !enabled;
        reset();
        try { localStorage.setItem('counselog-hangul', enabled ? 'on' : 'off'); } catch (e) { /* 무시 */ }
        paint();
      });
    }

    function write(el, jamos) {
      var text = hangulAssemble(jamos);
      el.setRangeText(text, state.start, state.start + state.len, 'end');
      state.len = text.length;
      internal = true;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      internal = false;
    }

    document.addEventListener('keydown', function (e) {
      var el = e.target;
      if (e.key === 'HangulMode' || e.code === 'Lang1' || e.code === 'AltRight' || (IS_MAC && e.key === 'CapsLock')) {
        // 한/영 키를 누른 사람은 키보드로 직접 바꾸려는 것: 이 화면에서는 자동 입력을 멈춘다.
        if (enabled) { enabled = false; reset(); paint(); }
        return;
      }
      if (!enabled || e.isComposing || e.keyCode === 229 || !hangulTarget(el)) return;
      if (e.ctrlKey || e.metaKey || e.altKey) { reset(); return; }

      if (state && (state.el !== el || el.selectionStart !== el.selectionEnd || el.selectionStart !== state.start + state.len)) reset();

      if (e.key === 'Backspace') {
        if (state && state.jamos.length) {
          e.preventDefault();
          state.jamos.pop();
          write(el, state.jamos);
          if (!state.jamos.length) reset();
        }
        return;
      }
      var m = /^Key([A-Z])$/.exec(e.code || '');
      if (!m) { if (e.key && e.key.length === 1 || e.key === 'Enter' || e.key.indexOf('Arrow') === 0) reset(); return; }
      var letter = m[1].toLowerCase();
      var jamo = (e.shiftKey && HG_SHIFT[letter]) || HG_KEYS[letter];
      if (!jamo) return;
      e.preventDefault();
      if (!state) {
        var s = el.selectionStart, end = el.selectionEnd;
        state = { el: el, start: s, len: end - s, jamos: [] };
      }
      state.jamos.push(jamo);
      write(el, state.jamos);
    }, true);

    document.addEventListener('input', function () { if (!internal) reset(); }, true);
    document.addEventListener('mousedown', reset, true);
    document.addEventListener('focusout', reset, true);
    document.addEventListener('compositionstart', reset, true);
  }

  document.addEventListener('DOMContentLoaded', function () {
    initHangulInput();
    initGlobalSearch();
    initPrevLogs();
    initTabs();
    initMask();
    initMoreMenu();
    initComposer();
    initTypeChips();
    initPicks();
    initPopovers();
    initValidation();
    initFlashes();
    initStudentSearch();
    initDrafts();
    applyServerErrors();
    initForms();
    initAutoClose();
  });
})();
