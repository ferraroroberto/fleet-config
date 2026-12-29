"""The `tells` section of the in-page measurement script `measure.py` assembles.

Three reads of the rendered page: the filled buttons of each view (COMP-19), the rows of each list that carry a chip
(COMP-20) and the short label sitting directly above a heading (TYPE-08). It continues `measure_js_core.py`'s function
body (its `q`, `visible`, `sel`, `txt`, `rgba`, `over`, `ratio`, `bgOf` and `hex` helpers), so it is only valid JS
between the two halves. Read only: it opens, clicks and scrolls nothing. Scoring is `rules.py`.

    tells.views            [{view, filled, unread, items [{sel, label}]}], one per dialog or popover, plus `page`
    tells.chip_lists       [{sel, rows, chipped, busy, sample}], chip_list_count
    tells.heading_labels   [{sel, text, heading, px, heading_px, via [caps|tracking], color|null}], heading_label_count
"""

MEASURE_JS_TELLS = r"""
  // ---- tells: competing filled buttons (COMP-19), a chip on every row (COMP-20), an eyebrow over a heading (TYPE-08).
  section('tells', () => {
    const shows = (c, surface) => c[3] > 0.02 && Math.max(...[0,1,2].map(i => Math.abs(over(c, surface)[i] - surface[i]))) > 2;
    const CONTROL = 'button, a[href], input, select, textarea, summary, [role=button], [role=link], [role=tab], [role=switch], [role=checkbox], [role=radio], [role=menuitem]';

    // A filled button is a solid block of colour: at least half opaque and 2:1 or more against the surface behind it, any
    // hue, which a tint (16% of a hue) and a neutral surface button never reach. A choice or a state (a tab, a switch, a
    // pressed toggle, a day in a grid) is not an action, and a disabled button is not competing. A button inside a
    // disclosure the walk itself opened is not on the view a person sees. An image or gradient fill cannot be read.
    const BUTTON = 'button, a[href], input[type=submit], input[type=button], [role=button]';
    const STATEFUL = '[role=tab], [role=switch], [role=radio], [role=checkbox], [role=option], [role=menuitem], [role=gridcell], [aria-pressed], [aria-selected], '
      + '[aria-checked], [aria-current]:not([aria-current=false]), :disabled, [aria-disabled=true]';
    const NOT_ACTIONS = 'nav, [role=navigation], [role=tablist], [role=radiogroup], .segmented, [role=grid], [role=listbox], [role=menu]';
    const VIEW = 'dialog, [role=dialog], [role=alertdialog], [popover]';
    const folded = (el) => { for (let e = el.parentElement; e; e = e.parentElement)
      if (e.tagName === 'DETAILS' && e.__designReviewOpened) { const s = el.closest('summary'); if (!s || s.parentElement !== e) return true; }
      return false; };
    const views = new Map([['page', {view: 'page', filled: 0, unread: 0, items: []}]]);
    const roots = new Map();
    const viewOf = (el) => { const root = el.closest(VIEW); if (!root) return views.get('page');
      if (!roots.has(root)) roots.set(root, {view: sel(root), filled: 0, unread: 0, items: []});
      return roots.get(root); };
    q(BUTTON).forEach(el => {
      if (el.matches(STATEFUL) || el.closest(NOT_ACTIONS) || folded(el)) return;
      if (!labelOf(el) && !el.value && !el.querySelector('svg, img')) return;
      const st = getComputedStyle(el), v = viewOf(el);
      if (st.backgroundImage !== 'none') { v.unread++; return; }
      const own = rgba(st.backgroundColor); if (own[3] < 0.5) return;
      const behind = bgOf(el.parentElement || el);
      if (ratio(over(own, behind), behind) < 2) return;
      v.filled++; if (v.items.length < CAP) v.items.push({sel: sel(el), label: (labelOf(el) || el.value || '').slice(0, 30)}); });

    // A chip is a short word on its own painted box, by class or by a pill shape wider than it is tall (a round monogram
    // is not one). A control is not a chip (a reference pill or a filter opens something), nor is a bare count, nor code.
    // A class name with no paint behind it is a plain word. One chip or three, a row counts once.
    const CHIP_NAME = /(^|[-_\s])(chip|badge|pill|tag)($|[-_\s])/i;
    const isChip = (el, row) => {
      const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
      if (!text || text.length > 30 || /^[+\-−]?[\d.,%/\s]+$/.test(text)) return false;
      const inside = el.closest('code, pre, kbd, svg, [role=menu], ' + VIEW);
      if (el.matches(CONTROL) || (inside && row.contains(inside)) || el.querySelector(CONTROL) || !visible(el)) return false;
      const r = el.getBoundingClientRect(); if (r.height > 32 || r.height < 10) return false;
      const st = getComputedStyle(el), surface = bgOf(el.parentElement || el);
      const bordered = (parseFloat(st.borderTopWidth) || 0) > 0 && st.borderTopStyle !== 'none' && shows(rgba(st.borderTopColor), surface);
      if (!bordered && !shows(rgba(st.backgroundColor), surface)) return false;
      if (CHIP_NAME.test(el.getAttribute('class') || '') || el.hasAttribute('data-tone')) return true;
      const rad = parseFloat(st.borderTopLeftRadius) || 0;
      return r.width > r.height * 1.2 && (/%$/.test(st.borderTopLeftRadius) ? rad >= 50 : rad >= r.height / 2 - 1); };
    const chipLists = [];
    q('ul, ol, table, [role=list]').forEach(l => {
      if (l.closest('nav, [role=navigation], [role=menu], [role=listbox], [role=tablist], [role=tree], [role=grid], [role=treegrid]')) return;
      const rows = [...l.querySelectorAll(':scope > li, :scope > tbody > tr, :scope > tr, :scope > [role=listitem]')].filter(visible);
      if (rows.length < 2) return;
      const mine = (row, el) => el.closest('li, tr, [role=listitem]') === row;
      const chips = rows.map(row => [...row.querySelectorAll('*')].find(el => mine(row, el) && isChip(el, row))).filter(Boolean);
      const host = l.closest('[data-state]');
      const busy = !!l.closest('[aria-busy=true]') || !!l.querySelector('[aria-busy=true]') || (!!host && host.getAttribute('data-state') === 'loading');
      chipLists.push({sel: sel(l), rows: rows.length, chipped: chips.length, busy, sample: chips.length ? txt(chips[0]).slice(0, 30) : ''}); });

    // The label directly above a heading: the nearest visible thing before it, climbing out of at most two wrappers the
    // heading leads, at most 24px above it and over the same column. Short plain text only, smaller than the heading.
    // Capitals count from text-transform or typed (five letters or more, so an acronym is not a style). The colour goes
    // out for `rules.py` to compare with the accent; text painted by a clipped background has no colour to read.
    const HEADINGS = 'h1, h2, h3, h4, h5, h6, [role=heading]';
    const before = (h) => { let n = h;
      for (let d = 0; d < 3 && n && n !== scope && n !== document.body; d++) {
        for (let p = n.previousElementSibling; p; p = p.previousElementSibling) if (!p.matches('svg, script, style, template') && visible(p)) return p;
        n = n.parentElement; if (!n || n === pane || n === dialog) return null; }
      return null; };
    const labels = [];
    q(HEADINGS).forEach(h => {
      const p = before(h); if (!p || p.matches(CONTROL + ', nav, ul, ol, table, header') || p.closest('nav') || p.querySelector(CONTROL + ', ' + HEADINGS + ', img, ul, ol, table')) return;
      const text = (p.textContent || '').replace(/\s+/g, ' ').trim();
      if (!text || text.length > 40 || text.split(' ').length > 6 || !/\p{L}/u.test(text)) return;
      const a = p.getBoundingClientRect(), b = h.getBoundingClientRect(), gap = b.top - a.bottom;
      if (gap < -2 || gap > 24 || a.left >= b.right || b.left >= a.right) return;
      const tw = document.createTreeWalker(p, NodeFilter.SHOW_TEXT); let host = p;
      for (let t = tw.nextNode(); t; t = tw.nextNode()) if (t.data.trim()) { host = t.parentElement; break; }
      const st = getComputedStyle(host), px = parseFloat(st.fontSize), hpx = parseFloat(getComputedStyle(h).fontSize);
      if (px + 0.5 >= hpx) return;
      const via = [], letters = text.replace(/[^\p{L}]/gu, '');
      if (st.textTransform === 'uppercase' || (letters.length >= 5 && !/\p{Ll}/u.test(letters) && /\p{Lu}/u.test(letters))) via.push('caps');
      if ((parseFloat(st.letterSpacing) || 0) >= 0.05 * px) via.push('tracking');
      const ink = rgba(st.webkitTextFillColor || st.color), bg = bgOf(host);
      labels.push({sel: sel(host), text, heading: txt(h), px: r2(px), heading_px: r2(hpx), via, color: ink[3] < 0.02 ? null : hex(over(ink, bg))}); });

    return { views: [...views.values(), ...roots.values()], chip_lists: chipLists.slice(0, CAP), chip_list_count: chipLists.length,
      heading_labels: labels.slice(0, CAP), heading_label_count: labels.length };
  });

"""
