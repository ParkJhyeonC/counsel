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
      btn.textContent = on ? '가림 해제' : '가림 모드';
    }
    apply(sessionStorage.getItem('counselog-masked') === '1');
    btn.addEventListener('click', function () {
      var on = !document.body.classList.contains('masked');
      sessionStorage.setItem('counselog-masked', on ? '1' : '0');
      apply(on);
    });
  }

  /* ---------- 휴대폰: 더보기 → 왼쪽 메뉴 ---------- */
  function initNavDrawer() {
    var openBtn = document.querySelector('[data-nav-open]');
    var scrim = document.querySelector('[data-nav-close]');
    if (!openBtn || !scrim) return;
    function set(on) {
      document.body.classList.toggle('nav-open', on);
      scrim.hidden = !on;
      openBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
      if (on) { var first = document.querySelector('#sidebar a'); if (first) first.focus(); }
    }
    openBtn.addEventListener('click', function () { set(true); });
    scrim.addEventListener('click', function () { set(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && document.body.classList.contains('nav-open')) { set(false); openBtn.focus(); } });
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

  document.addEventListener('DOMContentLoaded', function () {
    initGlobalSearch();
    initPrevLogs();
    initTabs();
    initMask();
    initNavDrawer();
    initValidation();
    initFlashes();
    initStudentSearch();
    initDrafts();
    applyServerErrors();
    initForms();
    initAutoClose();
  });
})();
