// Helpers evaluated in the Slack web client's canvas editor (Quip). They read the editor's DOM and set the DOM
// selection; the Python side then presses keys and pastes through the DevTools protocol, so every change goes
// through the editor's own handlers and sync.
(() => {
  const doc = () => document.querySelector("article.document-content");
  // Top-level blocks: headings, paragraphs, lists, tables. Deleted sections stay in the DOM with class "deleted".
  const blocks = () => [...(doc()?.children || [])].filter(s => s.classList.contains("section") && !s.classList.contains("deleted"));
  const contents = el => [...el.querySelectorAll(".section.allows-caret > .content")].filter(c => !c.closest(".deleted"))
    .concat(el.matches(".section.allows-caret") ? [el.querySelector(":scope > .content")] : []).filter(Boolean)
    .sort((a, b) => a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1);
  const level = b => b.dataset.sectionStyle === "48" ? 1 : b.getAttribute("role") === "heading" ? +b.getAttribute("aria-level") : 0;

  function select(startNode, startOffset, endNode, endOffset) {
    doc().focus();
    const r = document.createRange();
    r.setStart(startNode, startOffset);
    r.setEnd(endNode, endOffset);
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(r);
    return true;
  }
  const endOf = el => { const c = contents(el).pop(); return [c, c.childNodes.length]; };

  // Text nodes of one content element with their offsets, so a match can span bold/italic/link markup.
  // With plain, mentions and other inline controls are left out: the editor shows a name where Slack serves an id.
  function textMap(c, plain) {
    const nodes = [], w = document.createTreeWalker(c, NodeFilter.SHOW_TEXT, {
      acceptNode: n => n.parentElement.closest(plain ? "editor-ui, control" : "editor-ui") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
    let pos = 0, n;
    while ((n = w.nextNode())) { nodes.push([n, pos]); pos += n.data.length; }
    return { text: nodes.map(([n]) => n.data).join(""), at(i, end) {
      for (const [n, p] of nodes) if (i < p + n.data.length || (end && i === p + n.data.length)) return [n, i - p];
      const [n, p] = nodes[nodes.length - 1]; return [n, i - p];
    } };
  }
  function matches(find) {
    const out = [];
    for (const c of contents(doc())) {
      const m = textMap(c);
      for (let i = m.text.indexOf(find); i >= 0; i = m.text.indexOf(find, i + find.length)) out.push([m, i]);
    }
    return out;
  }

  window.__slkCanvas = {
    ready: () => !!doc() && blocks().length > 0 && doc().getAttribute("contenteditable") === "true",
    readOnly: () => !!doc() && blocks().length > 0 && doc().getAttribute("contenteditable") !== "true",
    outline: () => blocks().map((b, i) => ({ i, level: level(b), style: b.dataset.sectionStyle, text: b.textContent.slice(0, 80) })),
    // Caret at the end of block i (the last list item for a list).
    caretEnd: i => { const [n, o] = endOf(blocks()[i]); return select(n, o, n, o); },
    // From the end of block i (or the start of the document when i is -1) to the end of block j.
    selectAfter: (i, j) => {
      const [en, eo] = endOf(blocks()[j]);
      if (i < 0) { const c = contents(blocks()[0])[0]; return select(c, 0, en, eo); }
      const [sn, so] = endOf(blocks()[i]);
      return select(sn, so, en, eo);
    },
    // The block index range of the section under a heading: [heading, last block of its body].
    section: name => {
      const bs = blocks(), norm = s => s.replace(/\s+/g, " ").trim().toLowerCase();
      const hits = bs.map((b, i) => [b, i]).filter(([b]) => level(b) && norm(b.textContent) === norm(name));
      if (!hits.length) return { error: "no heading " + JSON.stringify(name), headings: bs.filter(level).map(b => b.textContent) };
      if (hits.length > 1) return { error: "more than one heading " + JSON.stringify(name) };
      const [h, i] = hits[0], lv = level(h);
      let j = i + 1;
      while (j < bs.length && !(level(bs[j]) && level(bs[j]) <= lv)) j++;
      return { heading: i, last: j - 1 };
    },
    // Tables and other embedded objects: the caret goes into a cell, so Enter stays inside them.
    isObject: i => blocks()[i].classList.contains("a11y-navigable-object-section"),
    inList: () => { const n = getSelection().anchorNode; return !!(n && (n.nodeType === 1 ? n : n.parentElement).closest("li")); },
    // The text of every paragraph, heading, list item and cell, in order.
    leafText: () => contents(doc()).map(c => textMap(c, true).text).join("\n"),
    count: find => matches(find).length,
    // Select the k-th occurrence of find; returns the text of its paragraph and where the match starts.
    selectMatch: (find, k) => {
      const [m, i] = matches(find)[k];
      const [sn, so] = m.at(i, false), [en, eo] = m.at(i + find.length, true);
      select(sn, so, en, eo);
      window.__slkCanvas.target = sn.parentElement.closest(".content");
      return { text: m.text, at: i };
    },
    targetText: () => { const c = window.__slkCanvas.target; return c && c.isConnected ? textMap(c).text : null; },
    paste: text => {
      const dt = new DataTransfer();
      dt.setData("text/plain", text);
      const n = getSelection().anchorNode, el = n.nodeType === 1 ? n : n.parentElement;
      const ev = new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true });
      el.dispatchEvent(ev);
      return ev.defaultPrevented;
    },
  };
})();
