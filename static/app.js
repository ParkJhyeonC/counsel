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

  document.addEventListener('DOMContentLoaded', function () {
    initValidation();
    initFlashes();
    initStudentSearch();
    initDrafts();
    applyServerErrors();
    initForms();
  });
})();
