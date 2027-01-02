"""The spacing section of the in-page measurement script `measure.py` assembles.

Three reads of rendered geometry, between `measure_js_core.py`'s sections and `measure_js_layout.py`'s: the gap between
stacked siblings (LAYOUT-12), the distance from a key's text to its value in a list of key/value rows (LAYOUT-13) and
the space between neighbouring controls that draw a shape (LAYOUT-14).
It continues `measure_js_core.py`'s function body (it uses its `q`, `visible`, `sel`, `filled`, `rgba`, `pane`,
`dialog` and `layerOf` helpers), so it is only valid JS between the two halves.

Read only: it opens, clicks and scrolls nothing. Scoring is `gap_rule.py`.

    spacing.stack_pairs_read, stack_gap_bad [{sel, after, gap_px, kind, why}], stack_gap_bad_count,
            stack_scan_truncated
    spacing.kv_lists_read, kv_wide [{sel, rows, min_gap_px, key, value}], kv_wide_count, kv_unread_lists,
            kv_scan_truncated
    spacing.control_pairs_read, tight_controls [{sel, next, gap_px, why}], tight_controls_count,
            control_scan_truncated
"""

MEASURE_JS_SPACING = r"""
  // ---- spacing: the gap between stacked siblings (LAYOUT-12) and a key/value list's key-to-value distance (LAYOUT-13).
  // Both read rendered boxes, so a margin and a padding that add up are seen as the one gap a person sees.
  section('spacing', () => {
    const TOL = 0.5, CONTAINER_MAX = 3000, ITEM_CAP = 40, INK_MIN = 6, FLUSH = 2;
    const stackMax = +params.stackGapMax || 24, kvMax = +params.kvGapMax || 16;
    const SKIP_STACK = 'ul, ol, table, tbody, thead, tfoot, tr, select, svg, nav, pre, [role=list], [role=listbox], [role=menu], [role=menubar], [role=tablist], [role=tree], [role=grid], [role=row], [role=rowgroup], [role=table], [role=toolbar], [role=radiogroup]';
    const CONTROL = 'button, a[href], input, select, textarea, [role=button], [role=switch], [role=checkbox], [role=radio], [role=tab], [role=menuitem], summary';
    const SEPARATOR = 'hr, [role=separator]';
    const HEADING = 'h1, h2, h3, h4, h5, h6, [role=heading], legend, summary, ' + SEPARATOR;
    const inFlow = (el) => { const s = getComputedStyle(el);
      return s.position !== 'absolute' && s.position !== 'fixed' && s.position !== 'sticky' && s.cssFloat === 'none' && !/^(SCRIPT|STYLE|TEMPLATE|NOSCRIPT)$/.test(el.tagName); };
    const kidsOf = (el) => [...el.children].filter(k => visible(k) && inFlow(k));
    // The first visible thing in a block, down a short chain of first children: a section whose first element is its heading.
    const ledByHeading = (el) => { let e = el; for (let d = 0; e && d < 4; d++) { if (e.matches(HEADING)) return true; e = kidsOf(e)[0]; } return false; };
    const isCard = (el) => { if (el.matches(CONTROL)) return false;
      const s = getComputedStyle(el), r = el.getBoundingClientRect(); if (r.height < 24) return false;
      const border = ['Top', 'Right', 'Bottom', 'Left'].some(side => (parseFloat(s['border' + side + 'Width']) || 0) >= 1 && s['border' + side + 'Style'] !== 'none' && rgba(s['border' + side + 'Color'])[3] > 0.05);
      return border || (s.boxShadow && s.boxShadow !== 'none') || filled(el); };
    const textLine = (el) => { if (el.matches(CONTROL) || !(el.textContent || '').trim()) return false;
      const s = getComputedStyle(el), lh = parseFloat(s.lineHeight) || (parseFloat(s.fontSize) || 16) * 1.3;
      return el.getBoundingClientRect().height <= lh * 4 + 1; };
    const textRects = (el, skip) => { const out = [], w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode()) { const h = n.parentElement;
        if (!/\S/.test(n.data) || !h || h.closest('script, style, template, noscript, svg') || (skip && h.closest(skip)) || !visible(h)) continue;
        const range = document.createRange(); range.selectNodeContents(n);
        [...range.getClientRects()].forEach(c => { if (c.width > 0 && c.height > 0) out.push(c); }); }
      return out; };
    const DRAWN = 'img, svg, canvas, video, input, select, textarea, button';
    // A widget's own label (a switch's hidden ON/OFF) is not part of the line beside it.
    const WIDGET = 'button, select, textarea, [role=button], [role=switch]';
    // A box with nothing to see in it (an empty list) is not content, so the space beside it is no gap between two things.
    const hasInk = (el) => isCard(el) || el.matches(CONTROL + ', ' + DRAWN) || !!el.querySelector(DRAWN) || textRects(el).length > 0;
    // Box edges touching is only seen when the glyphs reach the card too: a line box's own padding (a list row, a section
    // head, a footer under its divider) already holds them apart.
    const inkTouches = (text, card, textAbove) => { const rs = textRects(text, WIDGET), c = card.getBoundingClientRect(); if (!rs.length) return false;
      const d = textAbove ? c.top - Math.max(...rs.map(r => r.bottom)) : Math.min(...rs.map(r => r.top)) - c.bottom;
      return d < INK_MIN - TOL; };
    // Bare text of the container between two of its elements (a sentence between two inline `code` spans) fills the gap.
    const textBetween = (c, top, bottom) => [...c.childNodes].some(n => { if (n.nodeType !== 3 || !/\S/.test(n.data)) return false;
      const range = document.createRange(); range.selectNodeContents(n);
      return [...range.getClientRects()].some(r => r.width > 0 && r.bottom > top + TOL && r.top < bottom - TOL); });
    // A value holding blocks one under another (a title over its detail) makes the row a list item, not a key and a value.
    const stackedBlocks = (el) => { const k = kidsOf(el).filter(x => (x.textContent || '').trim()).map(x => x.getBoundingClientRect());
      return k.some((r, i) => i > 0 && r.top >= k[i - 1].bottom - TOL); };
    const contentRight = (el) => { const s = getComputedStyle(el);
      return el.getBoundingClientRect().right - (parseFloat(s.paddingRight) || 0) - (parseFloat(s.borderRightWidth) || 0); };

    // A vertical auto margin (`margin-top: auto` on a footer) spends the container's free space on the gap, which is a
    // pinned footer, not a spacing choice. Computed style resolves auto to px, so the stylesheets and the inline style are read.
    const autoMargin = (el, side) => { const prop = 'margin' + side;
      if (el.style && el.style[prop] === 'auto') return true;
      const scan = (rules) => { for (const rule of rules) { try {
        if (rule.style && rule.style[prop] === 'auto' && el.matches(rule.selectorText)) return true;
        if (rule.cssRules && scan(rule.cssRules)) return true; } catch (e) { /* a rule this page cannot match */ } } return false; };
      for (const sheet of document.styleSheets) { try { if (scan(sheet.cssRules)) return true; } catch (e) { /* a cross-origin sheet */ } }
      return false; };

    const roots = new Set([...document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog], [popover]')].filter(visible));
    roots.add(pane);
    const containers = new Set();
    roots.forEach(root => { containers.add(root); root.querySelectorAll('*').forEach(e => { if (visible(e)) containers.add(e); }); });
    const list = [...containers];
    const stackBad = [], kvBad = []; let pairs = 0, stackBadCount = 0, kvLists = 0, kvUnread = 0, kvBadCount = 0;
    const scanned = list.slice(0, CONTAINER_MAX);

    scanned.forEach(c => {
      // ---- stacked siblings (LAYOUT-12): single-element bands one under another in a container that is not a list or table.
      if (!c.matches(SKIP_STACK) && !c.closest('svg, [role=listbox], [role=menu]')) {
        const kids = kidsOf(c).map(el => ({ el, r: el.getBoundingClientRect() })).sort((a, b) => a.r.top - b.r.top || a.r.left - b.r.left);
        const bands = [];
        kids.forEach(k => { const b = bands[bands.length - 1];
          if (b && k.r.top < b.bottom - TOL) { b.items.push(k); b.bottom = Math.max(b.bottom, k.r.bottom); }
          else bands.push({ items: [k], top: k.r.top, bottom: k.r.bottom }); });
        const cs = getComputedStyle(c);
        const spread = /space-(between|around|evenly)/.test(cs.justifyContent || '');
        for (let i = 0; i + 1 < bands.length; i++) {
          const a = bands[i], b = bands[i + 1]; if (a.items.length !== 1 || b.items.length !== 1) continue;
          const A = a.items[0], B = b.items[0], gap = B.r.top - A.r.bottom;
          const lap = Math.min(A.r.right, B.r.right) - Math.max(A.r.left, B.r.left);
          if (lap < 0.5 * Math.min(A.r.width, B.r.width) || gap < -TOL) continue;
          pairs++;
          let kind = null, why = null;
          if (gap <= TOL) {
            const aCard = isCard(A.el), bCard = isCard(B.el);
            if (aCard !== bCard && textLine(aCard ? B.el : A.el) && inkTouches(aCard ? B.el : A.el, aCard ? A.el : B.el, bCard)) { kind = 'touching'; why = '0px between ' + sel(A.el) + ' and ' + sel(B.el) + ': a text line against a card'; }
          } else if (gap > stackMax + TOL) {
            const pinned = autoMargin(B.el, 'Top') || autoMargin(A.el, 'Bottom');
            if (!spread && !pinned && !A.el.matches(SEPARATOR) && !ledByHeading(B.el) && hasInk(A.el) && hasInk(B.el) && !textBetween(c, A.r.bottom, B.r.top)) { kind = 'wide'; why = Math.round(gap) + 'px between ' + sel(A.el) + ' and ' + sel(B.el) + ' with no heading between them (over ' + stackMax + 'px)'; }
          }
          if (kind) { stackBadCount++; if (stackBad.length < ITEM_CAP) stackBad.push({ sel: sel(B.el), after: sel(A.el), gap_px: Math.round(gap), kind, why }); }
        }
      }
      // ---- key/value rows (LAYOUT-13): three or more rows of exactly two text cells, side by side.
      const rows = [];
      if (c.tagName === 'DL') { const k = kidsOf(c); for (let i = 0; i + 1 < k.length; i++) if (k[i].tagName === 'DT' && k[i + 1].tagName === 'DD') rows.push([k[i], k[i + 1]]); }
      else if (!c.matches('tr, svg')) kidsOf(c).forEach(row => { const cells = kidsOf(row);
        if (cells.length === 2 && cells.every(x => (x.textContent || '').trim() && !x.matches(CONTROL) && !x.querySelector(CONTROL))) rows.push(cells); });
      if (rows.length < 3) return;
      const read = rows.map(([k, v]) => { const kr = textRects(k), vr = textRects(v); if (!kr.length || !vr.length) return { state: 'unread' };
        if (stackedBlocks(v)) return { state: 'item' };
        const keyRight = Math.max(...kr.map(x => x.right)), valueLeft = Math.min(...vr.map(x => x.left));
        const sameLine = Math.min(...vr.map(x => x.top)) < Math.max(...kr.map(x => x.bottom)) - TOL && Math.min(...kr.map(x => x.top)) < Math.max(...vr.map(x => x.bottom)) - TOL;
        if (!sameLine || valueLeft < keyRight - TOL) return { state: 'stacked' };
        return { state: 'inline', gap: valueLeft - keyRight, valueLeft, valueRight: Math.max(...vr.map(x => x.right)), k, v }; });
      const inline = read.filter(x => x.state === 'inline');
      if (read.some(x => x.state === 'item')) return;  // one title-over-detail row makes the whole list a list, not keys and values
      if (inline.length < 3) { if (read.some(x => x.state === 'unread')) kvUnread++; return; }
      kvLists++;
      const lefts = inline.map(x => x.valueLeft), rights = inline.map(x => x.valueRight);
      const span = (xs) => Math.max(...xs) - Math.min(...xs);
      // A right-aligned value column is not a fixed key column: ragged left edges, or every value flush with its row's end
      // (values of one width, a column of dashes, have aligned lefts too).
      if (span(rights) <= FLUSH && (span(lefts) > FLUSH || inline.every(x => contentRight(x.v.parentElement) - x.valueRight <= FLUSH))) return;
      const worst = inline.reduce((m, x) => (x.gap < m.gap ? x : m));
      if (worst.gap > kvMax + TOL) { kvBadCount++; if (kvBad.length < ITEM_CAP)
        kvBad.push({ sel: sel(c), rows: inline.length, min_gap_px: Math.round(worst.gap), key: txt(worst.k).slice(0, 24), value: txt(worst.v).slice(0, 24) }); }
    });
    // ---- neighbouring controls (LAYOUT-14): two that draw a shape and face each other across less than the step.
    const CONTROL_MAX = 800, controlMin = +params.controlGapMin || 12;
    const JOINED = '.segmented, .tabs, nav, [role=tablist], [role=radiogroup], [role=menu], [role=menubar], [role=listbox]';
    const shadowed = (s) => s.boxShadow !== 'none' && s.boxShadow.split(/,(?![^(]*\))/).some(l => !/inset|rgba\(0, 0, 0, 0\)/.test(l));
    // A single hairline (a list row's divider) is no shape: a border counts from three sides.
    const shaped = (el) => { const s = getComputedStyle(el);
      const sides = ['Top', 'Right', 'Bottom', 'Left'].filter(side => (parseFloat(s['border' + side + 'Width']) || 0) >= 1 && s['border' + side + 'Style'] !== 'none' && rgba(s['border' + side + 'Color'])[3] > 0.05);
      return sides.length >= 3 || shadowed(s) || filled(el); };
    const found = new Set();
    roots.forEach(root => root.querySelectorAll(CONTROL).forEach(e => { if (!e.closest(JOINED) && visible(e)) found.add(e); }));
    const controls = [...found].slice(0, CONTROL_MAX).filter(shaped)
      .map(el => ({ el, r: el.getBoundingClientRect(), layer: layerOf(el) })).filter(x => x.r.width >= 8 && x.r.height >= 8);
    // Two touching controls with square corners where they meet are drawn as one joined group.
    const square = (el, corners) => corners.every(c => !(parseFloat(getComputedStyle(el)['border' + c + 'Radius']) || 0));
    const tight = []; let controlPairs = 0, tightCount = 0;
    controls.forEach((a, i) => controls.slice(i + 1).forEach(other => {
      if (a.layer !== other.layer || a.el.contains(other.el) || other.el.contains(a.el)) return;
      const acrossX = Math.min(a.r.right, other.r.right) - Math.max(a.r.left, other.r.left);
      const acrossY = Math.min(a.r.bottom, other.r.bottom) - Math.max(a.r.top, other.r.top);
      const beside = acrossY > 2 && acrossX <= TOL, under = acrossX > 2 && acrossY <= TOL;
      if (!beside && !under) return;
      controlPairs++;
      const gap = -(beside ? acrossX : acrossY);
      if (gap >= controlMin - TOL) return;
      const [first, second] = (beside ? a.r.left <= other.r.left : a.r.top <= other.r.top) ? [a, other] : [other, a];
      if (gap <= TOL && (beside ? square(first.el, ['TopRight', 'BottomRight']) && square(second.el, ['TopLeft', 'BottomLeft'])
                                : square(first.el, ['BottomLeft', 'BottomRight']) && square(second.el, ['TopLeft', 'TopRight']))) return;
      tightCount++;
      if (tight.length < ITEM_CAP) { const px = Math.max(0, Math.round(gap));
        tight.push({ sel: sel(first.el), next: sel(second.el), gap_px: px, why: px + 'px between ' + sel(first.el) + ' and ' + sel(second.el) + ' (under ' + controlMin + 'px)' }); }
    }));
    return { control_pairs_read: controlPairs, tight_controls: tight, tight_controls_count: tightCount, control_scan_truncated: found.size > CONTROL_MAX,
      stack_pairs_read: pairs, stack_gap_bad: stackBad, stack_gap_bad_count: stackBadCount, stack_scan_truncated: list.length > CONTAINER_MAX,
      kv_lists_read: kvLists, kv_wide: kvBad, kv_wide_count: kvBadCount, kv_unread_lists: kvUnread, kv_scan_truncated: list.length > CONTAINER_MAX };
  });
"""
