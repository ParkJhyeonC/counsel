/* 상담일지 공통 스크립트: 학생 검색(초성 지원), 임시저장, 단축키, CSRF */
(function () {
  'use strict';

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';

  // ---------------------------------------------------------------- CSRF
  function addCsrfInputs(root) {
    root.querySelectorAll('form').forEach((form) => {
      if ((form.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
      if (form.querySelector('input[name="_csrf"]')) return;
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = '_csrf';
      input.value = csrfToken;
      form.appendChild(input);
    });
  }

  window.postJSON = async function (url, body) {
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await resp.json(); } catch (e) { /* ignore */ }
    return { ok: resp.ok, data };
  };

  // ---------------------------------------------------------------- 초성 검색
  const CHO = ['ㄱ', 'ㄲ', 'ㄴ', 'ㄷ', 'ㄸ', 'ㄹ', 'ㅁ', 'ㅂ', 'ㅃ', 'ㅅ', 'ㅆ', 'ㅇ', 'ㅈ', 'ㅉ', 'ㅊ', 'ㅋ', 'ㅌ', 'ㅍ', 'ㅎ'];
  function toChosung(text) {
    let out = '';
    for (const ch of text) {
      const code = ch.charCodeAt(0) - 0xac00;
      if (code >= 0 && code <= 11171) out += CHO[Math.floor(code / 588)];
      else out += ch;
    }
    return out;
  }
  const isChosungOnly = (q) => /^[ㄱ-ㅎ]+$/.test(q);

  // ---------------------------------------------------------------- 학생 목록
  let studentsPromise = null;
  function loadStudents() {
    if (!studentsPromise) {
      studentsPromise = fetch('/api/students', { headers: { Accept: 'application/json' } })
        .then((r) => (r.ok ? r.json() : []))
        .then((list) => list.map((s) => ({ ...s, _cho: toChosung(s.name), _cls: `${s.grade}-${s.class_no}` })))
        .catch(() => []);
    }
    return studentsPromise;
  }
  window.loadStudents = loadStudents;

  function searchStudents(list, query) {
    const q = query.trim().replace(/\s+/g, ' ');
    if (!q) {
      // 검색어가 없으면 최근 상담한 학생 순
      return list
        .filter((s) => s.last_date && s.active !== false)
        .sort((a, b) => (a.last_date < b.last_date ? 1 : -1))
        .slice(0, 8);
    }
    const tokens = q.split(' ');
    const scored = [];
    for (const s of list) {
      let score = 0;
      let ok = true;
      for (const t of tokens) {
        if (/^\d+-\d*$/.test(t)) { // 1-3 (학년-반)
          if (s._cls === t || (t.endsWith('-') ? s._cls.startsWith(t) : false)) score += 2; else { ok = false; break; }
        } else if (/^\d+$/.test(t)) { // 학번
          if (s.no.startsWith(t)) score += 3; else if (s.no.includes(t)) score += 1; else { ok = false; break; }
        } else if (isChosungOnly(t)) {
          const idx = s._cho.indexOf(t);
          if (idx === 0) score += 3; else if (idx > 0) score += 1; else { ok = false; break; }
        } else {
          const idx = s.name.indexOf(t);
          if (s.name === t) score += 6; else if (idx === 0) score += 4; else if (idx > 0) score += 2; else { ok = false; break; }
        }
      }
      if (ok) scored.push({ s, score: s.active === false ? score - 10 : score });
    }
    scored.sort((a, b) => b.score - a.score || (a.s.last_date < b.s.last_date ? 1 : -1));
    return scored.slice(0, 12).map((x) => x.s);
  }

  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function describe(s) {
    const meta = [];
    if (s.no) meta.push(s.no);
    meta.push(s.log_count ? `상담 ${s.log_count}회` : '상담 기록 없음');
    if (s.last_date) meta.push(`최근 ${s.last_date.slice(5).replace('-', '/')}`);
    return meta.join(' · ');
  }

  /**
   * 학생 선택 상자.
   * <div class="student-picker" data-name="student_id" data-value="12" data-required="1" data-mode="select|navigate"></div>
   */
  let pickerSeq = 0;
  function initPicker(el) {
    const mode = el.dataset.mode || 'select';
    const placeholder = el.dataset.placeholder || '이름, 초성, 학번, 2-3…';
    el.innerHTML = '';
    pickerSeq += 1;
    const listId = `picker-list-${pickerSeq}`;
    const input = document.createElement('input');
    input.type = 'search';
    input.className = 'picker-input';
    input.placeholder = placeholder;
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-controls', listId);
    // <label>로 감싸지 않은 곳(머리글 검색 등)에서만 이름을 따로 붙인다
    if (!el.closest('label')) input.setAttribute('aria-label', el.dataset.label || '학생 검색');
    input.id = el.dataset.inputId || `picker-input-${pickerSeq}`;
    if (el.dataset.invalid) {
      input.setAttribute('aria-invalid', 'true');
      if (el.dataset.describedby) input.setAttribute('aria-describedby', el.dataset.describedby);
    }
    const hidden = document.createElement('input');
    hidden.type = 'hidden';
    if (el.dataset.name) hidden.name = el.dataset.name;
    hidden.value = el.dataset.value || '';
    const list = document.createElement('ul');
    list.className = 'picker-list';
    list.id = listId;
    list.setAttribute('role', 'listbox');
    list.setAttribute('aria-label', '학생 검색 결과');
    list.hidden = true;
    const live = document.createElement('span');
    live.className = 'sr-only';
    live.setAttribute('role', 'status');
    el.append(input, hidden, list, live);

    let results = [];
    let active = -1;
    let students = [];

    function renderSelected(s) {
      input.value = s ? s.label : '';
      el.classList.toggle('has-value', !!s);
    }

    function setOpen(open) {
      list.hidden = !open;
      input.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (!open) input.removeAttribute('aria-activedescendant');
    }

    function choose(s) {
      setOpen(false);
      if (mode === 'navigate') {
        window.location.href = `/students/${s.id}`;
        return;
      }
      hidden.value = s.id;
      renderSelected(s);
      input.setCustomValidity('');
      hidden.dispatchEvent(new Event('change', { bubbles: true }));
      el.dispatchEvent(new CustomEvent('student-selected', { detail: s, bubbles: true }));
    }

    function render() {
      list.innerHTML = '';
      if (!results.length) {
        const li = document.createElement('li');
        li.className = 'picker-empty';
        li.setAttribute('role', 'presentation');
        li.innerHTML = input.value.trim()
          ? `검색 결과가 없습니다. <a href="/students?q=${encodeURIComponent(input.value.trim())}#add-student">학생 추가하기</a>`
          : '이름이나 초성을 입력하세요';
        list.appendChild(li);
      }
      results.forEach((s, i) => {
        const li = document.createElement('li');
        li.className = 'picker-item' + (i === active ? ' active' : '');
        li.id = `${listId}-opt-${i}`;
        li.setAttribute('role', 'option');
        li.setAttribute('aria-selected', i === active ? 'true' : 'false');
        li.innerHTML = `<strong>${escapeHtml(s.label)}</strong><span class="picker-sub">${escapeHtml(describe(s))}</span>`;
        li.addEventListener('mousedown', (e) => { e.preventDefault(); choose(s); });
        list.appendChild(li);
        if (i === active) {
          input.setAttribute('aria-activedescendant', li.id);
          requestAnimationFrame(() => li.scrollIntoView({ block: 'nearest' }));
        }
      });
      if (active < 0) input.removeAttribute('aria-activedescendant');
      if (!input.value.trim() && results.length) {
        const head = document.createElement('li');
        head.className = 'picker-head';
        head.setAttribute('role', 'presentation');
        head.textContent = '최근 상담한 학생';
        list.prepend(head);
      }
      setOpen(true);
    }

    async function update() {
      students = await loadStudents();
      results = searchStudents(students, input.value);
      active = results.length ? 0 : -1;
      render();
      if (input.value.trim()) live.textContent = results.length ? `${results.length}명 찾음. 위아래 화살표로 고르세요.` : '찾는 학생이 없습니다.';
    }

    input.addEventListener('focus', () => { if (mode === 'select' && hidden.value) input.select(); update(); });
    input.addEventListener('input', () => {
      if (mode === 'select' && hidden.value) { hidden.value = ''; el.classList.remove('has-value'); }
      update();
    });
    input.addEventListener('blur', () => {
      setTimeout(() => setOpen(false), 120);
      if (mode === 'select' && !hidden.value && input.value.trim() && results.length === 1) choose(results[0]);
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(active + 1, results.length - 1); render(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(active - 1, 0); render(); }
      else if (e.key === 'Enter') {
        if (!list.hidden && results[active]) { e.preventDefault(); choose(results[active]); }
        else if (mode === 'navigate' && input.value.trim()) { e.preventDefault(); window.location.href = `/students?q=${encodeURIComponent(input.value.trim())}`; }
      } else if (e.key === 'Escape') { if (!list.hidden) { e.preventDefault(); setOpen(false); } }
    });

    // 필수 검증: 학생을 목록에서 고르지 않으면 제출 막기
    const form = el.closest('form');
    if (form && el.dataset.required) {
      form.addEventListener('submit', (e) => {
        if (!hidden.value) {
          e.preventDefault();
          input.setCustomValidity('목록에서 학생을 선택해 주세요.');
          input.reportValidity();
          input.focus();
        }
      });
    }

    el.setValue = async (id) => {
      hidden.value = id || '';
      if (!id) { renderSelected(null); return; }
      const all = await loadStudents();
      renderSelected(all.find((s) => String(s.id) === String(id)) || null);
    };
    if (hidden.value) el.setValue(hidden.value);
    if (el.dataset.autofocus && !hidden.value) setTimeout(() => input.focus(), 50);
  }

  // ---------------------------------------------------------------- 임시저장(작성 중 내용 보호)
  const DRAFT_PREFIX = 'counsel-draft:';
  function initDraft(form) {
    const key = DRAFT_PREFIX + form.dataset.draftKey;
    const fields = () => [...form.elements].filter((f) => f.name && f.name !== '_csrf' && f.type !== 'file' && f.type !== 'submit' && f.type !== 'button');

    if (form.dataset.draftRestore === '1') {
      const saved = localStorage.getItem(key);
      if (saved) {
        try {
          const data = JSON.parse(saved);
          let restored = false;
          fields().forEach((f) => {
            if (!(f.name in data)) return;
            if (f.type === 'radio' || f.type === 'checkbox') {
              const want = f.value === data[f.name];
              if (f.checked !== want) { f.checked = want; restored = true; }
            } else if (f.value !== data[f.name] && data[f.name] !== '') {
              f.value = data[f.name];
              restored = true;
            }
          });
          const picker = form.querySelector('.student-picker');
          if (picker && data.student_id && picker.setValue) picker.setValue(data.student_id);
          if (restored && data._t) showDraftBanner(form, key, data._t);
        } catch (e) { localStorage.removeItem(key); }
      }
    }

    let timer = null;
    const save = () => {
      const data = { _t: new Date().toISOString() };
      let hasText = false;
      fields().forEach((f) => {
        if ((f.type === 'radio' || f.type === 'checkbox') && !f.checked) return;
        data[f.name] = f.value;
        if (f.tagName === 'TEXTAREA' && f.value.trim()) hasText = true;
        if (f.name === 'summary' && f.value.trim()) hasText = true;
      });
      if (hasText) localStorage.setItem(key, JSON.stringify(data));
    };
    form.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(save, 400); });
    form.addEventListener('change', () => { clearTimeout(timer); timer = setTimeout(save, 400); });
    form.addEventListener('submit', (e) => {
      if (e.defaultPrevented) return;
      sessionStorage.setItem('counsel-draft-pending', JSON.stringify({ key, draftKey: form.dataset.draftKey }));
    });
  }

  function showDraftBanner(form, key, time) {
    const d = new Date(time);
    const banner = document.createElement('div');
    banner.className = 'draft-banner';
    banner.setAttribute('role', 'status');
    banner.innerHTML = `<span>${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}에 작성하던 내용을 불러왔습니다.</span>`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn btn-ghost btn-sm';
    btn.textContent = '버리고 새로 쓰기';
    btn.addEventListener('click', () => { localStorage.removeItem(key); window.location.reload(); });
    banner.appendChild(btn);
    form.prepend(banner);
  }

  function clearSubmittedDraft() {
    const raw = sessionStorage.getItem('counsel-draft-pending');
    if (!raw) return;
    sessionStorage.removeItem('counsel-draft-pending');
    try {
      const { key, draftKey } = JSON.parse(raw);
      // 같은 폼이 다시 나타났다면(입력 오류) 임시저장을 남겨 둔다
      const sameForm = document.querySelector(`form[data-draft-key="${CSS.escape(draftKey)}"]`);
      const hasError = document.querySelector('.flashes .flash-error, .error-summary');
      if (!(sameForm && hasError)) localStorage.removeItem(key);
    } catch (e) { /* ignore */ }
  }

  // ---------------------------------------------------------------- 기타 UI
  function initAutoGrow(root) {
    root.querySelectorAll('textarea.autogrow').forEach((ta) => {
      const fit = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight + 2, 600) + 'px'; };
      ta.addEventListener('input', fit);
      setTimeout(fit, 0);
    });
  }

  function initDateShortcuts(root) {
    root.querySelectorAll('[data-date-target]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = document.querySelector(btn.dataset.dateTarget);
        if (!target) return;
        if (btn.dataset.days === '') { target.value = ''; target.dispatchEvent(new Event('input', { bubbles: true })); return; }
        const baseInput = btn.dataset.base ? document.querySelector(btn.dataset.base) : null;
        const base = baseInput && baseInput.value ? new Date(baseInput.value + 'T00:00:00') : new Date();
        base.setDate(base.getDate() + Number(btn.dataset.days || 0));
        const y = base.getFullYear();
        const m = String(base.getMonth() + 1).padStart(2, '0');
        const d = String(base.getDate()).padStart(2, '0');
        target.value = `${y}-${m}-${d}`;
        target.dispatchEvent(new Event('input', { bubbles: true }));
      });
    });
  }

  function initDetailsSummary(root) {
    // NEIS 항목 접기 상자의 요약 문구를 현재 값으로 갱신
    root.querySelectorAll('details[data-live-summary]').forEach((det) => {
      const out = det.querySelector('.live-summary');
      const refresh = () => {
        const parts = [...det.querySelectorAll('[data-summary-part]')]
          .map((f) => (f.value ? f.value + (f.dataset.summaryPart || '') : ''))
          .filter(Boolean);
        if (out) out.textContent = parts.join(' · ');
      };
      det.addEventListener('input', refresh);
      det.addEventListener('change', refresh);
      refresh();
    });
  }

  function initFlashes() {
    // 성공 알림만 잠시 뒤 사라진다. 오류 알림은 직접 닫을 때까지 남는다.
    document.querySelectorAll('.flashes li:not(.flash-error)').forEach((li) => {
      setTimeout(() => { li.classList.add('fade'); setTimeout(() => li.remove(), 450); }, 8000);
    });
    document.querySelectorAll('.flash-close').forEach((btn) => {
      btn.addEventListener('click', () => btn.closest('li')?.remove());
    });
    // 입력 오류 요약이 있으면 그리로 초점을 옮긴다
    const summary = document.querySelector('.error-summary');
    if (summary) summary.focus();
  }

  // 저장 버튼: 누르면 "저장 중…"으로 바꾸고 두 번 눌리지 않게 막는다
  function initBusySubmit() {
    document.addEventListener('submit', (e) => {
      const form = e.target;
      if (e.defaultPrevented || !form.matches('form[data-busy]')) return;
      const btn = e.submitter && e.submitter.matches('button') ? e.submitter : form.querySelector('button[type="submit"], button:not([type])');
      if (!btn) return;
      if (btn.name) { // 비활성화하면 버튼 값이 빠지므로 숨은 칸으로 옮긴다
        const keep = document.createElement('input');
        keep.type = 'hidden'; keep.name = btn.name; keep.value = btn.value;
        form.appendChild(keep);
      }
      btn.dataset.label = btn.textContent;
      btn.innerHTML = '<span class="spinner" aria-hidden="true"></span>저장 중…';
      btn.setAttribute('aria-disabled', 'true');
      setTimeout(() => { btn.disabled = true; }, 0);
      form.dataset.submitting = '1';
    });
    // 뒤로 가기 캐시로 돌아왔을 때 버튼을 되살린다
    window.addEventListener('pageshow', () => {
      document.querySelectorAll('form[data-busy] button[aria-disabled="true"]').forEach((btn) => {
        btn.disabled = false; btn.removeAttribute('aria-disabled');
        if (btn.dataset.label) btn.textContent = btn.dataset.label;
      });
      document.querySelectorAll('form[data-submitting]').forEach((f) => delete f.dataset.submitting);
    });
  }

  // 상담 기록을 쓰다가 저장하지 않고 떠나려 하면 확인
  function initLeaveGuard() {
    const forms = [...document.querySelectorAll('form[data-guard]')];
    if (!forms.length) return;
    forms.forEach((f) => f.addEventListener('input', () => { f.dataset.dirty = '1'; }));
    window.addEventListener('beforeunload', (e) => {
      if (forms.some((f) => f.dataset.dirty && !f.dataset.submitting)) { e.preventDefault(); e.returnValue = ''; }
    });
  }

  function initShortcuts() {
    document.addEventListener('keydown', (e) => {
      const tag = (e.target.tagName || '').toLowerCase();
      const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || e.target.isContentEditable;
      if (e.key === '/' && !typing) {
        const search = document.getElementById('global-search');
        if (search) { e.preventDefault(); search.focus(); }
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && typing) {
        const form = e.target.closest('form');
        if (form) { e.preventDefault(); form.requestSubmit(); }
      }
    });
  }

  function initConfirm(root) {
    root.querySelectorAll('form[data-confirm]').forEach((form) => {
      form.addEventListener('submit', (e) => { if (!window.confirm(form.dataset.confirm)) e.preventDefault(); });
    });
  }

  // 주소의 #아이디가 접힌 상자(details)를 가리키면 펼친다(예: /students#import)
  function openHashTarget() {
    if (!location.hash) return;
    let el = null;
    try { el = document.querySelector(location.hash); } catch (e) { return; }
    if (!el) return;
    const det = el.tagName === 'DETAILS' ? el : el.closest('details');
    if (det && !det.open) { det.open = true; el.scrollIntoView({ block: 'start' }); }
  }
  window.addEventListener('hashchange', openHashTarget);

  document.addEventListener('DOMContentLoaded', () => {
    openHashTarget();
    clearSubmittedDraft();
    addCsrfInputs(document);
    document.querySelectorAll('.student-picker').forEach(initPicker);
    document.querySelectorAll('form[data-draft-key]').forEach(initDraft);
    initAutoGrow(document);
    initDateShortcuts(document);
    initDetailsSummary(document);
    initFlashes();
    initBusySubmit();
    initLeaveGuard();
    initShortcuts();
    initConfirm(document);
  });
})();
