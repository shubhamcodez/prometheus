"""Playwright driver. Imported only when a real http(s) page is opened.

The user's mouse is not used. On Windows this launches the installed Edge.
Elsewhere it uses Playwright's Chromium (`playwright install chromium`).

Packaged installs resolve Chromium in this order (F13): ``PROMETHEUS_BROWSER_EXECUTABLE``,
then ``<data>/browsers/chromium`` from ``playwright_pin.json``, then system Edge on
Windows, then Playwright's own Chromium cache. ``PROMETHEUS_BROWSER_REQUIRE_PIN=1``
skips Edge/cache and fails closed when the pin/env binary is missing. An env path
that is set but not a file never falls through. Installers should place a binary
at the pin path; until they do, Edge / a prior ``playwright install chromium`` is
required (unless REQUIRE_PIN). The offline ``sandbox://`` practice site does not
need Playwright. TLS certificate verification is on by default. HTTPS continues keep the hostname
and dial through a loopback CONNECT pin proxy (checked public IP) so connect-time
DNS TOCTOU closes without disabling certs. ``PROMETHEUS_BROWSER_IGNORE_HTTPS_ERRORS=1``
rewrites HTTPS to the checked IP and disables cert checks (dangerous). Without a
pin proxy/table, HTTPS aborts (fail closed). Contexts block service workers; routes
abort private, unresolved, websocket, and other forbidden schemes (F24).

Wave39–40 OS foundations (still Partial overall): after Chromium launches, a
Windows Job Object may wrap new browser-like PIDs and their descendants
(process jail). An optional Windows Firewall loopback-only rule is best-effort
(often needs elevation). Wave40 adds a synthetic AppContainer browser-adjacency
probe (``Prometheus.BrowserOsProbe``). Wave41 proves product Chromium-in-
AppContainer is a hard stop (crashpad CreateNamedPipe ACCESS_DENIED; CDP dead),
so Playwright launch stays outside AppContainer. Set ``PROMETHEUS_BROWSER_REQUIRE_OS_JOB=1`` /
``PROMETHEUS_BROWSER_REQUIRE_OS_NETWORK=1`` to fail closed when the matching
layer cannot arm. Not Landlock/Seatbelt. Wave42 closes public hostile DNS
deny **synthetic** (loopback UDP); not real internet / system-DNS hijack.
Product Chromium-in-AppContainer = hard-stop evidence (Wave41), not Go.

Tests can call ``open_shared_browser()`` once so each ``PlaywrightSession``
reuses that process and only pays for a fresh context/page.
"""
from __future__ import annotations

import mimetypes
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .snapshot import Element, PageSnapshot, Region

_DROP_MAX = 2_000_000
_PAGE_TEXT_MAX = 200_000

# Harness-only origin for local HTML fixtures. Production never arms these routes.
# ``file:`` stays FORBIDDEN_SCHEME (F24 / NET-13); E2E loads fixtures here instead.
BROWSER_FIXTURE_HOST = "prometheus-fixtures.test"
BROWSER_FIXTURE_ORIGIN = f"https://{BROWSER_FIXTURE_HOST}"

# Shared browser for suites that open many short sessions (Edge E2E tests).
_SHARED_PW: Any = None
_SHARED_BROWSER: Any = None
_SHARED_HEADLESS: bool | None = None
# id(browser) → BrowserOsSandbox (F24 process/network foundations).
_BROWSER_OS_SANDBOX: dict[int, Any] = {}


def browser_fixture_url(path: str | Path) -> str:
    """HTTPS URL under the harness fixture origin for ``path``'s basename."""
    name = Path(path).name
    if not name or name in {".", ".."}:
        raise ValueError("fixture path must include a file name")
    return f"{BROWSER_FIXTURE_ORIGIN}/{name}"


def is_browser_fixture_url(url: str) -> bool:
    text = (url or "").strip().lower()
    return text.startswith(BROWSER_FIXTURE_ORIGIN.lower() + "/") or text.rstrip(
        "/"
    ) == BROWSER_FIXTURE_ORIGIN.lower()

_COLLECT = """
(args) => {
  const startRef = (args && args.start) || 1;
  const limit = (args && args.limit) || 180;
  const sel = 'a, button, summary, input, textarea, select, [contenteditable="true"], [role="button"], [role="link"], [role="textbox"], [role="combobox"], [role="option"], [role="menuitem"], [role="checkbox"], [role="radio"], [role="tab"], [role="slider"], [role="gridcell"]';
  const textSel = 'h1, h2, p';
  const hiddenCache = new Map();
  const isHidden = (node) => {
    const cached = hiddenCache.get(node);
    if (cached !== undefined) return cached;
    const style = window.getComputedStyle(node);
    const hidden = style.display === 'none' || style.visibility === 'hidden';
    hiddenCache.set(node, hidden);
    return hidden;
  };
  const boxCache = new Map();
  const boxOf = (el) => {
    const hit = boxCache.get(el);
    if (hit) return hit;
    const box = el.getBoundingClientRect();
    boxCache.set(el, box);
    return box;
  };
  const clipCache = new Map();
  const clipOf = (el) => {
    if (clipCache.has(el)) return clipCache.get(el);
    const style = getComputedStyle(el);
    const oy = style.overflowY;
    const ox = style.overflowX;
    const clips = oy === 'auto' || oy === 'scroll' || oy === 'hidden' || ox === 'auto' || ox === 'scroll' || ox === 'hidden';
    const info = clips ? boxOf(el) : null;
    clipCache.set(el, info);
    return info;
  };
  const shown = (el) => {
    const box = boxOf(el);
    if (box.width <= 0 || box.height <= 0) return false;
    for (let node = el; node && node.nodeType === 1; ) {
      if (isHidden(node)) return false;
      const parent = node.parentElement;
      if (parent) node = parent;
      else {
        const root = node.getRootNode();
        node = root && root.host ? root.host : null;
      }
    }
    return true;
  };
  const clear = (root) => {
    root.querySelectorAll('[data-prometheus-ref]').forEach((el) => el.removeAttribute('data-prometheus-ref'));
    if (!document.createTreeWalker) {
      root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) clear(el.shadowRoot); });
      return;
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let el = walker.nextNode();
    while (el) {
      if (el.shadowRoot) clear(el.shadowRoot);
      el = walker.nextNode();
    }
  };
  const controls = [];
  const seen = [];
  const seenSet = new Set();
  const texts = [];
  const textCap = 40;
  const scanCap = 600;
  const chainShown = (el) => {
    let node = el.parentElement;
    if (!node) {
      const root = el.getRootNode();
      node = root && root.host ? root.host : null;
    }
    for (; node && node.nodeType === 1; ) {
      if (isHidden(node)) return false;
      const parent = node.parentElement;
      if (parent) node = parent;
      else {
        const root = node.getRootNode();
        node = root && root.host ? root.host : null;
      }
    }
    return true;
  };
  const isFile = (el) => el.tagName === 'INPUT' && (el.getAttribute('type') || '').toLowerCase() === 'file';
  const walk = (root) => {
    if (seen.length >= scanCap && texts.length >= textCap) return;
    const matches = root.querySelectorAll(sel);
    for (let i = 0; i < matches.length && seen.length < scanCap; i += 1) {
      const el = matches[i];
      if ((shown(el) || (isFile(el) && chainShown(el))) && !seenSet.has(el)) {
        seenSet.add(el);
        seen.push(el);
      }
    }
    if (texts.length < textCap) {
      const textNodes = root.querySelectorAll(textSel);
      for (let i = 0; i < textNodes.length && texts.length < textCap; i += 1) {
        const el = textNodes[i];
        if (!shown(el) || el.closest('a, button, label')) continue;
        if ((el.innerText || '').trim() && !texts.includes(el)) texts.push(el);
      }
    }
    if (seen.length >= scanCap && texts.length >= textCap) return;
    if (!document.createTreeWalker) {
      root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) walk(el.shadowRoot); });
      return;
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let el = walker.nextNode();
    while (el && !(seen.length >= scanCap && texts.length >= textCap)) {
      if (el.shadowRoot) walk(el.shadowRoot);
      el = walker.nextNode();
    }
  };
  clear(document);
  walk(document);
  const markSet = new Set();
  const regions = [];
  const addMarks = (root) => {
    if (markSet.size >= 8 && regions.length >= 9) return;
    const candidates = root.querySelectorAll('div, span, canvas, svg, img, [role="application"]');
    for (let i = 0; i < candidates.length && !(markSet.size >= 8 && regions.length >= 9); i += 1) {
      const el = candidates[i];
      if (seenSet.has(el)) continue;
      if (!shown(el) || !inView(el)) continue;
      if (el.matches('a, button, summary, input, textarea, select, label, h1, h2, h3, h4, h5, h6, p, li, td, th')) continue;
      const parent = el.parentElement;
      if (parent && parent.closest('a, button, summary, label, h1, h2, h3, h4, h5, h6, p, li, td, th')) continue;
      const box = boxOf(el);
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 800;
      if (box.width < 24 || box.height < 16) continue;
      if (box.width * box.height > vw * vh * 0.25) continue;
      const tag = el.tagName.toLowerCase();
      const role = (el.getAttribute('role') || '').toLowerCase();
      const drawing = tag === 'canvas' || tag === 'svg' || role === 'application' || tag === 'img';
      let own = (el.getAttribute('aria-label') || '').trim();
      if (!own && tag === 'img') own = (el.getAttribute('alt') || '').trim();
      if (!own && !drawing) own = (el.innerText || '').slice(0, 80).trim();
      own = own.replace(/\\s+/g, ' ').slice(0, 80);
      const named = own.length >= 2 && own.length <= 40;
      const pointer = window.getComputedStyle(el).cursor === 'pointer';
      if ((pointer || (drawing && named)) && named && !el.querySelector('a, button, input, textarea, select, div, span, canvas, svg, img')) {
        if (markSet.size < 8) {
          markSet.add(el);
          if (seen.length < scanCap) {
            seenSet.add(el);
            seen.push(el);
          }
        }
        continue;
      }
      if (drawing && !named && box.width >= 80 && box.height >= 80 && regions.length < 9) {
        const kind = tag === 'svg' ? 'svg' : (tag === 'img' ? 'image' : (role === 'application' ? 'application' : 'canvas'));
        regions.push({ kind, x: Math.round(box.x), y: Math.round(box.y), w: Math.round(box.width), h: Math.round(box.height) });
      }
    }
    if (markSet.size >= 8 && regions.length >= 9) return;
    if (!document.createTreeWalker) {
      root.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) addMarks(el.shadowRoot); });
      return;
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let node = walker.nextNode();
    while (node && !(markSet.size >= 8 && regions.length >= 9)) {
      if (node.shadowRoot) addMarks(node.shadowRoot);
      node = walker.nextNode();
    }
  };
  const inView = (el) => {
    const box = boxOf(el);
    const height = window.innerHeight || 800;
    const width = window.innerWidth || 1280;
    if (!(box.bottom > 0 && box.right > 0 && box.top < height && box.left < width)) return false;
    let node = el;
    while (node) {
      const parent = node.parentElement;
      let next = parent;
      if (!next) {
        const root = node.getRootNode();
        next = root && root.host ? root.host : null;
      }
      if (!next) break;
      const clip = clipOf(next);
      if (clip && !(box.bottom > clip.top + 1 && box.top < clip.bottom - 1 && box.right > clip.left + 1 && box.left < clip.right - 1)) return false;
      node = next;
    }
    return true;
  };
  addMarks(document);
  const inside = [];
  const outside = [];
  for (let i = 0; i < seen.length && inside.length < limit; i += 1) {
    const el = seen[i];
    if (inView(el)) inside.push(el);
    else outside.push(el);
  }
  const picked = inside.concat(outside).slice(0, limit);
  for (let i = 0; i < picked.length; i += 1) controls.push(picked[i]);
  const labelById = new Map();
  document.querySelectorAll('label[for]').forEach((lab) => {
    const id = lab.getAttribute('for');
    if (id && !labelById.has(id)) labelById.set(id, (lab.innerText || '').slice(0, 400));
  });
  const labelFor = (el) => {
    if (el.id && labelById.has(el.id)) return labelById.get(el.id);
    const parent = el.closest('label');
    return parent ? (parent.innerText || '').slice(0, 400) : '';
  };
  const tableCache = new Map();
  const gridFor = (table) => {
    const hit = tableCache.get(table);
    if (hit) return hit;
    const allRows = table.tagName === 'TABLE' ? Array.from(table.rows) : Array.from(table.querySelectorAll('[role="row"]')).filter((candidate) => candidate.closest('table, [role="table"], [role="grid"]') === table);
    const scanRows = allRows.slice(0, 200);
    const grid = [];
    const spanOf = (cell, attr) => {
      const raw = cell.getAttribute(attr) || cell.getAttribute('aria-' + attr) || '1';
      const count = Number(raw);
      return Math.max(1, Math.min(attr === 'colspan' ? 8 : 12, count || 1));
    };
    scanRows.forEach((tr, r) => {
      grid[r] = grid[r] || [];
      let column = 0;
      Array.from(tr.children).forEach((cell) => {
        while (grid[r][column]) column += 1;
        const text = (cell.innerText || '').slice(0, 240).replace(/\\s+/g, ' ').trim().slice(0, 180);
        const span = spanOf(cell, 'colspan');
        const down = spanOf(cell, 'rowspan');
        const role = (cell.getAttribute('role') || '').toLowerCase();
        const header = cell.tagName === 'TH' || role === 'columnheader' || role === 'rowheader';
        for (let rr = 0; rr < down; rr += 1) {
          grid[r + rr] = grid[r + rr] || [];
          for (let cc = 0; cc < span; cc += 1) {
            grid[r + rr][column + cc] = {text, header, show: cc === 0};
          }
        }
        column += span;
      });
    });
    const cached = {scanRows, grid};
    tableCache.set(table, cached);
    return cached;
  };
  const elements = controls.map((el, i) => {
    const ref = startRef + i;
    el.setAttribute('data-prometheus-ref', String(ref));
    const tag = el.tagName.toLowerCase();
    const inputType = (el.getAttribute('type') || '').toLowerCase();
    const role = markSet.has(el) ? 'button' : (el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'button' || tag === 'summary' ? 'button' : tag === 'select' ? 'combobox' : inputType === 'checkbox' ? 'checkbox' : inputType === 'radio' ? 'radio' : inputType === 'file' ? 'file' : inputType === 'range' ? 'slider' : 'textbox'));
    const secret = inputType === 'password';
    let name = (el.getAttribute('aria-label') || labelFor(el) || el.innerText || el.getAttribute('placeholder') || el.getAttribute('name') || (inputType === 'file' ? el.id : '') || (secret ? '' : el.getAttribute('value')) || '').slice(0, 400).trim().replace(/\\s+/g, ' ').slice(0, 180);
    if (!name && (tag === 'a' || role === 'link')) {
      const img = el.querySelector('img');
      if (img) name = (img.getAttribute('alt') || img.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 180);
    }
    const checkable = role === 'checkbox' || role === 'radio' || inputType === 'checkbox' || inputType === 'radio';
    const editable = inputType !== 'file' && !checkable && (el.matches('input, textarea, select') || el.isContentEditable);
    let value = '';
    if (checkable) value = (el.checked || el.getAttribute('aria-checked') === 'true') ? 'checked' : 'unchecked';
    else if (inputType === 'file') value = el.files ? Array.from(el.files).slice(0, 4).map((file) => file.name).join(', ') : '';
    else if (tag === 'select') {
      const chosen = Array.from(el.selectedOptions || []).map((option) => String(option.label || option.text || '').trim()).filter(Boolean);
      value = chosen.join(', ').slice(0, 200);
    }
    else if (secret) value = el.value ? 'filled' : '';
    else if (editable) value = String((el.value || el.innerText || '')).slice(0, 200);
    if (!secret && el.matches('input, textarea, select') && typeof el.checkValidity === 'function' && !el.checkValidity()) {
      const message = String(el.validationMessage || '').replace(/\\s+/g, ' ').trim().slice(0, 120);
      if (message) value = value ? (value + ' invalid: ' + message).slice(0, 200) : ('invalid: ' + message);
    }
    const disabled = !!(el.disabled || el.getAttribute('aria-disabled') === 'true');
    const row = el.closest('tr, li, [role="row"]');
    let context = '';
    const table = row ? row.closest('table, [role="table"], [role="grid"]') : null;
    if (table) {
      const cached = gridFor(table);
      const rowIndex = cached.scanRows.indexOf(row);
      const head = cached.grid[0] || [];
      const labeled = head.length > 0 && head.every((cell) => !cell || cell.header);
      const mine = cached.grid[rowIndex] || [];
      if (labeled && rowIndex > 0) {
        const bits = [];
        mine.forEach((cell, index) => {
          if (!cell || !cell.show || !cell.text || cell.text === name) return;
          const label = head[index] && head[index].text && head[index].text !== cell.text ? head[index].text : '';
          bits.push(label ? (label + ' ' + cell.text) : cell.text);
        });
        context = bits.join(' ').slice(0, 90);
      }
    }
    if (!context && row) {
      context = (row.innerText || '').slice(0, 240).replace(/\\s+/g, ' ').trim();
      if (context === name) context = '';
      context = context.slice(0, 90);
    }
    if (tag === 'select' && el.options) {
      const labels = [];
      const options = el.options;
      for (let n = 0; n < options.length && labels.length < 8; n += 1) {
        const option = options[n];
        if (!String(option.value || '').trim() || option.disabled) continue;
        const label = String(option.label || option.text || '').trim().slice(0, 80);
        if (label) labels.push(label);
      }
      if (labels.length) context = labels.join(', ').slice(0, 90);
      if (el.multiple) context = ('multiple ' + context).trim().slice(0, 90);
    }
    if (tag === 'input' && el.getAttribute('list')) {
      const listId = el.getAttribute('list') || '';
      const root = el.getRootNode();
      let data = null;
      if (listId && root.querySelector && window.CSS && CSS.escape) data = root.querySelector('#' + CSS.escape(listId));
      if (!data && document.getElementById) data = document.getElementById(listId);
      if (data) {
        const labels = [];
        Array.from(data.querySelectorAll('option')).forEach((option) => {
          if (option.disabled || labels.length >= 8) return;
          const label = String(option.label || option.textContent || option.value || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
          if (label) labels.push(label);
        });
        if (labels.length) context = labels.join(', ').slice(0, 90);
      }
    }
    if (tag !== 'select' && (role === 'combobox' || role === 'listbox')) {
      if (!value) {
        const named = (el.getAttribute('aria-valuetext') || '').trim().replace(/\\s+/g, ' ');
        if (named) value = named.slice(0, 200);
      }
      const listId = el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || '';
      const root = el.getRootNode();
      let list = null;
      if (listId && root.querySelector && window.CSS && CSS.escape) list = root.querySelector('#' + CSS.escape(listId));
      if (!list && role === 'listbox') list = el;
      if (!list) list = el.querySelector('[role="listbox"]');
      if (list) {
        const labels = [];
        let selected = '';
        const options = Array.from(list.querySelectorAll('[role="option"]')).slice(0, 40);
        options.forEach((option) => {
          const disabled = option.getAttribute('aria-disabled') === 'true';
          const label = (option.getAttribute('aria-label') || option.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
          if (!label || disabled) return;
          if (labels.length < 8) labels.push(label);
          if (option.getAttribute('aria-selected') === 'true') selected = label;
        });
        if (labels.length) context = labels.join(', ').slice(0, 90);
        if (!value && selected) value = selected.slice(0, 200);
        if (!value) {
          const shown = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
          const hit = labels.find((label) => label.toLowerCase() === shown.toLowerCase());
          if (hit) value = hit.slice(0, 200);
        }
      }
    }
    if (inputType === 'date' || inputType === 'time' || inputType === 'datetime-local') {
      context = ((context ? context + ' ' : '') + inputType).slice(0, 90);
    }
    if (inputType === 'range' || role === 'slider') {
      const min = el.getAttribute('min') || el.getAttribute('aria-valuemin') || '0';
      const max = el.getAttribute('max') || el.getAttribute('aria-valuemax') || '100';
      context = ('range ' + min + ' to ' + max).slice(0, 90);
      const now = String(el.value || el.getAttribute('aria-valuenow') || '').replace(/\\s+/g, ' ').trim().slice(0, 40);
      if (now) value = now;
    }
    if (inputType === 'file') {
      const accept = (el.getAttribute('accept') || '').trim().toLowerCase().replace(/\\s+/g, '').slice(0, 60);
      const bits = [];
      if (accept) bits.push('accept:' + accept);
      if (el.multiple) bits.push('multiple');
      if (context) bits.push(context);
      context = bits.join(' ').slice(0, 90);
    }
    if (checkable) {
      const group = el.closest('fieldset, [role="radiogroup"], [role="group"]');
      let legend = '';
      if (group) {
        const leg = group.tagName === 'FIELDSET' ? group.querySelector(':scope > legend') : null;
        if (leg) legend = (leg.innerText || '').trim();
        if (!legend) legend = (group.getAttribute('aria-label') || '').trim();
        if (!legend) {
          const ids = (group.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean);
          legend = ids.map((id) => {
            const node = document.getElementById(id);
            return node ? (node.innerText || node.textContent || '') : '';
          }).join(' ').trim();
        }
      }
      legend = legend.replace(/\\s+/g, ' ').slice(0, 60);
      if (legend && legend !== name && context.indexOf(legend) === -1) context = (legend + (context ? ' ' + context : '')).slice(0, 90);
    }
    if (!context && (tag === 'a' || role === 'link')) {
      const captionOf = (node) => {
        if (!node || node === el || node.matches('a, button')) return '';
        const text = (node.innerText || node.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
        if (!text || text === name) return '';
        if (node.matches('p, figcaption, span, time, h2, h3, h4')) return text;
        if (text.length <= 40 && /\\d:\\d{2}|\\$\\d/.test(text)) return text;
        return '';
      };
      const nodes = [el.nextElementSibling, el.previousElementSibling];
      const parent = el.parentElement;
      if (parent && parent !== document.body) {
        nodes.push(parent.nextElementSibling, parent.previousElementSibling);
      }
      const figure = el.closest('figure');
      if (figure) {
        const cap = figure.querySelector('figcaption');
        if (cap) nodes.push(cap);
      }
      for (const node of nodes) {
        const nearby = captionOf(node);
        if (nearby) {
          context = nearby;
          break;
        }
      }
    }
    return { ref, role, name, value, editable, disabled, context, inView: inView(el), href: tag === 'a' ? String(el.href || '') : '' };
  });
  const text = texts.slice(0, 40).map((el) => (el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 180)).filter(Boolean);
  return { elements, text, regions, truncated: seen.length > controls.length };
}
"""


def _refuse_stopped_browser() -> None:
    """A stopped run must not start Chromium. No current run still may."""
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = current_run_id()
        if rid and stop_reason(rid):
            raise RuntimeError(stop_reason(rid))
    except RuntimeError:
        raise
    except Exception:
        return


def open_shared_browser(*, headless: bool = True, prefer_chromium: bool = True) -> None:
    """Start one browser process for many ``PlaywrightSession`` instances."""
    global _SHARED_PW, _SHARED_BROWSER, _SHARED_HEADLESS
    _refuse_stopped_browser()
    if _SHARED_BROWSER is not None:
        if _SHARED_HEADLESS is not None and _SHARED_HEADLESS != headless:
            raise RuntimeError("shared browser already open with a different headless setting")
        return
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. For real websites run "
            "`pip install playwright` and `playwright install chromium`. "
            "The practice site is sandbox:// and does not need it."
        ) from exc
    pw = sync_playwright().start()
    try:
        browser = _launch(pw, headless, prefer_chromium=prefer_chromium)
    except Exception:
        pw.stop()
        raise
    _SHARED_PW = pw
    _SHARED_BROWSER = browser
    _SHARED_HEADLESS = headless


def close_shared_browser() -> None:
    """Stop the process started by ``open_shared_browser``."""
    global _SHARED_PW, _SHARED_BROWSER, _SHARED_HEADLESS
    browser, pw = _SHARED_BROWSER, _SHARED_PW
    _SHARED_BROWSER = None
    _SHARED_PW = None
    _SHARED_HEADLESS = None
    if browser is not None:
        try:
            _release_browser_os_sandbox(browser)
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
    if pw is not None:
        try:
            pw.stop()
        except Exception:
            pass


class PlaywrightSession:
    def __init__(self, headless: bool = True) -> None:
        _refuse_stopped_browser()
        owns = _SHARED_BROWSER is None
        if owns:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise RuntimeError(
                    "Playwright is not installed. For real websites run "
                    "`pip install playwright` and `playwright install chromium`. "
                    "The practice site is sandbox:// and does not need it."
                ) from exc
            self._pw = sync_playwright().start()
            self._browser = _launch(self._pw, headless)
        else:
            if _SHARED_HEADLESS is not None and _SHARED_HEADLESS != headless:
                raise RuntimeError("shared browser headless setting does not match this session")
            self._pw = _SHARED_PW
            self._browser = _SHARED_BROWSER
        self._owns_browser = owns
        from agents.browser_use.https_pin_proxy import HttpsPinProxy, HttpsPinTable
        from tools.web_research import browser_ignore_https_errors

        # TLS on by default. CONNECT pin proxy dials the checked public IP so
        # HTTPS can keep the hostname (cert validation) without DNS TOCTOU.
        # Block service workers so they cannot open a second request path (NET-11).
        self._https_pins = HttpsPinTable()
        self._https_pin_proxy = HttpsPinProxy(self._https_pins)
        proxy_server = self._https_pin_proxy.start()
        self._context = self._browser.new_context(
            viewport={"width": 1280, "height": 800},
            accept_downloads=True,
            ignore_https_errors=browser_ignore_https_errors(),
            service_workers="block",
            proxy={"server": proxy_server},
        )
        self._page = self._context.new_page()
        self._version = 1
        self._url = "about:blank"
        self._title = ""
        self._ref_frame = {}
        self._dialogs: list[str] = []
        self._prompt_reply: str | None = None
        self._prompt_note = ""
        self._fixture_root: Path | None = None
        self._fixture_routes = False
        self._arm(self._page)
        self._context.on("page", self._arm)
        self._public_routes = False
        self._arm_public_routes()

    def snapshot(self) -> PageSnapshot:
        self._ref_frame = {}
        elements = []
        texts: list[str] = []
        gathered: list[tuple[dict, object]] = []
        regions: list[Region] = []
        next_ref = 1
        truncated = False
        unlabeled_overflow = False
        try:
            frames = list(self._page.frames)
            self._url = self._page.url
            self._title = self._page.title()
        except Exception:
            frames = []
        for frame in frames:
            try:
                raw = frame.evaluate(_COLLECT, {"start": next_ref, "limit": 180}) or {}
            except Exception:
                continue
            if isinstance(raw, dict) and raw.get("truncated"):
                truncated = True
            items = raw.get("elements") if isinstance(raw, dict) else []
            got = 0
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                ref = int(item.get("ref") or 0)
                if ref <= 0:
                    continue
                gathered.append((item, frame))
                got += 1
                next_ref = max(next_ref, ref + 1)
            if got == 0:
                next_ref += 1
            for line in raw.get("text") or [] if isinstance(raw, dict) else []:
                text = str(line).strip()
                if text and text not in texts:
                    texts.append(text)
            ox, oy = self._frame_offset(frame)
            for item in raw.get("regions") or [] if isinstance(raw, dict) else []:
                if not isinstance(item, dict) or len(regions) >= 9:
                    continue
                try:
                    regions.append(
                        Region(
                            0,
                            str(item.get("kind") or "canvas"),
                            int(item.get("x") or 0) + int(ox),
                            int(item.get("y") or 0) + int(oy),
                            int(item.get("w") or 0),
                            int(item.get("h") or 0),
                        )
                    )
                except (TypeError, ValueError):
                    continue
        chosen: list[tuple[dict, object]] = []
        chosen_ids: set[int] = set()

        def take(pair: tuple[dict, object]) -> None:
            if id(pair[0]) in chosen_ids or len(chosen) >= 180:
                return
            chosen_ids.add(id(pair[0]))
            chosen.append(pair)

        by_frame: list[list[tuple[dict, object]]] = []
        seen_frames: list[object] = []
        for item, frame in gathered:
            if frame not in seen_frames:
                seen_frames.append(frame)
                by_frame.append([])
            by_frame[-1].append((item, frame))
        for group in by_frame:
            kept = 0
            for pair in group:
                if pair[0].get("role") == "file" or (pair[0].get("inView") and kept < 40):
                    if pair[0].get("inView"):
                        kept += 1
                    take(pair)
        rest = [pair for pair in gathered if id(pair[0]) not in chosen_ids]
        rest.sort(key=lambda pair: (0 if pair[0].get("role") == "file" else 1, 0 if pair[0].get("inView") else 1))
        for pair in rest:
            take(pair)
        if len(gathered) > len(chosen):
            truncated = True
        if len(regions) > 8:
            regions = []
            unlabeled_overflow = True
        else:
            regions = [
                Region(index, region.kind, region.x, region.y, region.w, region.h, region.name)
                for index, region in enumerate(regions, start=1)
            ]
        for item, frame in chosen:
            ref = int(item.get("ref") or 0)
            self._ref_frame[ref] = frame
            elements.append(
                Element(
                    ref,
                    str(item.get("role") or "control"),
                    str(item.get("name") or ""),
                    str(item.get("value") or ""),
                    bool(item.get("editable")),
                    bool(item.get("disabled")),
                    str(item.get("context") or ""),
                    str(item.get("href") or ""),
                )
            )
        for message in self._dialogs[-3:]:
            line = f"Dialog: {message}"
            if line not in texts:
                texts.append(line)
        pages = self._context.pages
        urls = [page.url for page in pages]
        try:
            current = pages.index(self._page)
        except ValueError:
            current = 0
        return PageSnapshot(
            self._version,
            self._url,
            self._title,
            elements,
            tabs=urls,
            current_tab=current,
            texts=texts[:40],
            truncated=truncated,
            regions=regions,
            unlabeled_overflow=unlabeled_overflow,
        )

    def _arm(self, page) -> None:
        page.on("dialog", self._on_dialog)

    def arm_prompt(self, reply: str | None) -> None:
        """The reply for a prompt this click may open. None dismisses it."""
        self._prompt_reply = None if reply is None else str(reply)[:200]
        self._prompt_note = ""

    def take_prompt_note(self) -> str:
        note = str(getattr(self, "_prompt_note", "") or "")
        self._prompt_note = ""
        self._prompt_reply = None
        return note

    def _remember_dialog(self, message: str, *, prompt: bool = False) -> None:
        text = (message or "")[:300]
        if not text:
            return
        self._dialogs.append(text)
        del self._dialogs[:-3]
        if prompt:
            self._prompt_note = text

    def _on_dialog(self, dialog) -> None:
        from .actions import is_high_impact

        message = (dialog.message or "")[:300]
        kind = getattr(dialog, "type", "alert")
        if kind == "prompt":
            reply = getattr(self, "_prompt_reply", None)
            self._prompt_reply = None
            if reply is None or is_high_impact(message):
                self._remember_dialog(
                    f"Prompt dismissed: {message}" if message else "Prompt dismissed",
                    prompt=True,
                )
                dialog.dismiss()
                return
            self._remember_dialog(f"Prompt: {message}" if message else "Prompt answered", prompt=True)
            dialog.accept(reply)
            return
        self._remember_dialog(message)
        if kind == "beforeunload" or is_high_impact(message):
            dialog.dismiss()
            return
        dialog.accept()

    def _covered(self, ref: int) -> str:
        """The control on top of this ref, or empty when the click can land."""
        try:
            name = self._ref(ref).evaluate(
                """(el) => {
                  const box = el.getBoundingClientRect();
                  const height = window.innerHeight || 0;
                  const width = window.innerWidth || 0;
                  if (box.width <= 0 || box.height <= 0) return '';
                  if (box.bottom <= 0 || box.top >= height || box.right <= 0 || box.left >= width) return '';
                  const x = box.left + box.width / 2;
                  const y = box.top + box.height / 2;
                  const hit = document.elementFromPoint(x, y);
                  if (!hit) return '';
                  const inShadowOf = (node) => {
                    let root = el.getRootNode();
                    while (root && root.host) {
                      if (root.host === node) return true;
                      root = root.host.getRootNode();
                    }
                    return false;
                  };
                  if (inShadowOf(hit)) return '';
                  for (let node = hit; node; ) {
                    if (node === el || inShadowOf(node)) return '';
                    const parent = node.parentElement;
                    if (parent) node = parent;
                    else {
                      const root = node.getRootNode();
                      node = root && root.host ? root.host : null;
                    }
                  }
                  const raw = hit.getAttribute('aria-label') || hit.innerText || hit.id || '';
                  return String(raw).trim().replace(/\\s+/g, ' ').slice(0, 80) || 'another control';
                }"""
            )
        except Exception:
            return ""
        name = str(name or "").strip()
        if not name:
            name = self._parent_cover(ref)
        if not name:
            return ""
        return f"That click is covered by {name}. Dismiss that first."

    def _parent_cover(self, ref: int) -> str:
        """A banner in a parent page can sit over a form that lives in a frame."""
        frame = self._ref_frame.get(int(ref), self._page.main_frame)
        parent = getattr(frame, "parent_frame", None)
        if parent is None:
            return ""
        try:
            local = self._ref(ref).evaluate(
                """(el) => {
                  const box = el.getBoundingClientRect();
                  if (box.width <= 0 || box.height <= 0) return null;
                  return {x: box.left + box.width / 2, y: box.top + box.height / 2};
                }"""
            )
            if not isinstance(local, dict):
                return ""
            iframe = frame.frame_element()
            name = iframe.evaluate(
                """(iframe, point) => {
                  const box = iframe.getBoundingClientRect();
                  const x = box.left + Number(point.x || 0);
                  const y = box.top + Number(point.y || 0);
                  const height = window.innerHeight || 0;
                  const width = window.innerWidth || 0;
                  if (x < 0 || y < 0 || x >= width || y >= height) return '';
                  const hit = document.elementFromPoint(x, y);
                  if (!hit || hit === iframe || iframe.contains(hit)) return '';
                  const raw = hit.getAttribute('aria-label') || hit.innerText || hit.id || '';
                  return String(raw).trim().replace(/\\s+/g, ' ').slice(0, 80) || 'another control';
                }""",
                local,
            )
        except Exception:
            return ""
        return str(name or "").strip()

    def _ref(self, ref: int, *, visible: bool = True):
        frame = self._ref_frame.get(int(ref), self._page.main_frame)
        suffix = ":visible" if visible else ""
        return frame.locator(f'[data-prometheus-ref="{int(ref)}"]{suffix}')

    def fixture_navigation_url(self, url: str) -> str | None:
        """Allow harness fixture-origin URLs only after ``open_fixture`` armed routes."""
        if self._fixture_root is None:
            return None
        text = (url or "").strip()
        if not is_browser_fixture_url(text):
            return None
        mapped = self._fixture_path_for_url(text)
        if mapped is None or not mapped.is_file():
            return None
        return text

    def open_fixture(self, path: str | Path) -> str:
        """Load a local HTML fixture without ``file:`` (F24 forbids ``file:``).

        Serves files from the fixture directory via a page-scoped HTTPS origin
        (``BROWSER_FIXTURE_ORIGIN``). Production sessions never arm these routes;
        ``file:`` stays aborted by the egress classifier.
        """
        target_path = Path(path).resolve()
        if not target_path.is_file():
            return "Refusing that URL"
        self._arm_fixture_routes(target_path.parent)
        target = browser_fixture_url(target_path)
        self._arm_public_routes()
        self._page.goto(target, wait_until="domcontentloaded", timeout=20000)
        self._version += 1
        return f"Opened {self._shown_url()}"

    def _fixture_path_for_url(self, url: str) -> Path | None:
        root = self._fixture_root
        if root is None:
            return None
        parsed = urlparse(url or "")
        name = Path(unquote(parsed.path or "")).name
        if not name or name in {".", ".."}:
            return None
        candidate = (root / name).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            return None
        return candidate

    def _arm_fixture_routes(self, root: Path) -> None:
        """Fulfill harness fixture-origin requests from ``root`` (LIFO before abort)."""
        self._fixture_root = Path(root).resolve()
        if self._fixture_routes:
            return

        origin = BROWSER_FIXTURE_ORIGIN

        def handler(route):
            target = route.request.url or ""
            if not is_browser_fixture_url(target):
                try:
                    route.fallback()
                except Exception:
                    route.abort()
                return
            mapped = self._fixture_path_for_url(target)
            if mapped is None or not mapped.is_file():
                route.abort()
                return
            mime, _encoding = mimetypes.guess_type(str(mapped))
            try:
                body = mapped.read_bytes()
            except OSError:
                route.abort()
                return
            route.fulfill(
                status=200,
                body=body,
                content_type=mime or "application/octet-stream",
            )

        # Register after public abort routes so this handler wins (Playwright LIFO).
        self._context.route(f"{origin}/**", handler)
        self._fixture_routes = True

    def goto(self, url: str) -> str:
        from agents.browser_use.actions import navigation_url

        box = getattr(self, "sandbox", None)
        raw = url or ""
        fixture = self.fixture_navigation_url(raw)
        if fixture:
            target = fixture
        elif box is not None:
            target = box.commit_navigation(raw)
        else:
            target = navigation_url(raw)
        if not target:
            return "Refusing that URL"
        self._arm_public_routes()
        self._page.goto(target, wait_until="domcontentloaded", timeout=20000)
        self._version += 1
        final = self.page_url()
        if final.lower().startswith(("http://", "https://")):
            if is_browser_fixture_url(final):
                landed = ""
            elif box is not None:
                landed = box.reject_landed(final)
            else:
                from tools.web_research import host_resolves_public

                landed = "" if host_resolves_public(final) else "private"
            if landed:
                try:
                    self._page.goto("about:blank", wait_until="domcontentloaded", timeout=5000)
                except Exception:
                    pass
                self._version += 1
                return "Refusing that URL"
        return f"Opened {self._shown_url()}"

    def _save_download(self, download) -> str:
        """Write a browser download only inside a read_write grant."""
        from tools.folder_grants import active_grants, fresh_save_path

        name = Path(download.suggested_filename or "").name
        if not name or name in {".", ".."}:
            name = "download"
        grants = [grant for grant in active_grants() if grant.get("mode") == "read_write"]
        if not grants:
            try:
                download.delete()
            except Exception:
                pass
            return "Refusing to save a download; no read_write folder is granted"
        dest = fresh_save_path(str(Path(grants[0]["path"]) / name))
        if not dest.get("ok"):
            try:
                download.delete()
            except Exception:
                pass
            return str(dest.get("error") or "Refusing that download")
        target = Path(dest["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        download.save_as(str(target))
        box = getattr(self, "sandbox", None)
        if box is not None:
            try:
                size = target.stat().st_size
            except OSError:
                size = -1
            if not box.commit_download(size):
                try:
                    target.unlink()
                except OSError:
                    pass
                return "Refusing a download over the session limit"
        return f"Saved download to {target}"

    def click(self, ref: int, modifiers: list[str] | None = None) -> str:
        covered = self._covered(ref)
        if covered:
            return covered
        extra = {"modifiers": modifiers} if modifiers else {}
        try:
            info = self._ref(ref).evaluate(
                "el => ({blank: el.target === '_blank', download: el.hasAttribute('download'), href: el.href || ''})"
            ) or {}
        except Exception:
            info = {}
        href = str(info.get("href") or "").split("?", 1)[0].split("#", 1)[0].lower()
        fileish = href.endswith((".pdf", ".txt", ".csv", ".zip", ".docx", ".xlsx", ".pptx"))
        if info.get("download") or fileish:
            with self._page.expect_download(timeout=8000) as waiting:
                self._ref(ref).click(timeout=5000, **extra)
            self._version += 1
            return self._save_download(waiting.value)
        if info.get("blank"):
            with self._page.expect_popup(timeout=5000) as waiting:
                self._ref(ref).click(timeout=5000, **extra)
            return self._adopt_popup(waiting.value)
        self._arm_settle(ref)
        before = list(self._context.pages)
        held: dict[str, object] = {}
        popped: dict[str, object] = {}
        chosen: dict[str, object] = {}

        def on_download(item) -> None:
            held["download"] = item

        def on_popup(page) -> None:
            popped["page"] = page

        def on_file(chooser) -> None:
            chosen["chooser"] = chooser
            try:
                chooser.set_files([])
            except Exception:
                pass

        self._page.on("download", on_download)
        self._page.once("popup", on_popup)
        self._page.once("filechooser", on_file)
        try:
            self._ref(ref).click(timeout=5000, **extra)
        except Exception as exc:
            if "intercepts pointer events" in str(exc):
                self._page.remove_listener("popup", on_popup)
                self._finish_settle(ref)
                return "That click is covered by another control. Dismiss that first."
            if "download" not in held and "chooser" not in chosen:
                self._page.remove_listener("popup", on_popup)
                self._finish_settle(ref)
                raise
        finally:
            self._page.remove_listener("download", on_download)
            self._page.remove_listener("filechooser", on_file)
        if chosen.get("chooser") is not None:
            self._page.remove_listener("popup", on_popup)
            self._finish_settle(ref)
            self._version += 1
            return "That click opens a file chooser. Use upload on the file field."
        if held.get("download") is not None:
            self._page.remove_listener("popup", on_popup)
            self._finish_settle(ref)
            self._version += 1
            return self._save_download(held["download"])
        page = popped.get("page")
        opened = [item for item in self._context.pages if item not in before]
        if page is None and not opened:
            try:
                self._page.evaluate("() => 0")
            except Exception:
                pass
            page = popped.get("page")
            opened = [item for item in self._context.pages if item not in before]
        self._page.remove_listener("popup", on_popup)
        if page is not None:
            self._finish_settle(ref)
            return self._adopt_popup(page)
        if opened:
            self._finish_settle(ref)
            return self._adopt_popup(opened[-1])
        self._version += 1
        self._finish_settle(ref)
        return f"Clicked {ref}"

    def _arm_settle(self, ref: int) -> None:
        frame = self._ref_frame.get(int(ref), self._page.main_frame)
        try:
            frame.evaluate(
                """() => {
                  const state = {changed: false};
                  const root = document.documentElement;
                  window.__prometheusSettle = state;
                  if (!root) return;
                  const observer = new MutationObserver(() => { state.changed = true; });
                  observer.observe(root, {subtree: true, childList: true, characterData: true});
                  state.stop = () => observer.disconnect();
                }"""
            )
        except Exception:
            return

    def _finish_settle(self, ref: int) -> None:
        """Read a result that appears just after the click."""
        frame = self._ref_frame.get(int(ref), self._page.main_frame)
        try:
            frame.evaluate(
                """() => new Promise((resolve) => {
                  const state = window.__prometheusSettle || {changed: false};
                  let settled = false;
                  const finish = () => {
                    if (settled) return;
                    settled = true;
                    if (state.stop) state.stop();
                    resolve(true);
                  };
                  state.changed = false;
                  const root = document.documentElement;
                  if (!root) { finish(); return; }
                  const watch = (node) => {
                    observer.observe(node, {subtree: true, childList: true, characterData: true, attributes: true});
                    if (!document.createTreeWalker) {
                      node.querySelectorAll('*').forEach((el) => { if (el.shadowRoot) watch(el.shadowRoot); });
                      return;
                    }
                    const walker = document.createTreeWalker(node, NodeFilter.SHOW_ELEMENT);
                    let el = walker.nextNode();
                    while (el) {
                      if (el.shadowRoot) watch(el.shadowRoot);
                      el = walker.nextNode();
                    }
                  };
                  const observer = new MutationObserver(() => { state.changed = true; });
                  watch(root);
                  const started = Date.now();
                  const tick = () => {
                    if (state.changed) {
                      observer.disconnect();
                      setTimeout(finish, 40);
                      return;
                    }
                    if (Date.now() - started >= 180) {
                      observer.disconnect();
                      finish();
                      return;
                    }
                    setTimeout(tick, 20);
                  };
                  tick();
                })"""
            )
        except Exception:
            return

    def _adopt_popup(self, page) -> str:
        from urllib.parse import urlparse

        from agents.browser_use.actions import popup_target

        try:
            page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        target = page.url or ""
        clean = popup_target(self._page.url, target)
        if target and clean is None:
            try:
                page.close()
            except Exception:
                pass
            self._version += 1
            return "Refusing that URL"
        if clean and clean != target and (urlparse(target).username or urlparse(target).password):
            try:
                page.goto(clean, wait_until="domcontentloaded", timeout=20000)
            except Exception:
                try:
                    page.close()
                except Exception:
                    pass
                self._version += 1
                return "Refusing that URL"
        self._page = page
        self._page.bring_to_front()
        self._version += 1
        return f"Opened {self._shown_url()}"

    def _field_kind(self, ref: int) -> str:
        try:
            kind = self._ref(ref).evaluate("(el) => (el.getAttribute('type') || '').toLowerCase()")
        except Exception:
            return ""
        return str(kind or "")

    def _is_slider(self, ref: int) -> bool:
        if self._field_kind(ref) == "range":
            return True
        try:
            role = self._ref(ref).evaluate("(el) => (el.getAttribute('role') || '').toLowerCase()")
        except Exception:
            return False
        return role == "slider"

    def _set_range(self, ref: int, text: str) -> str:
        raw = (text or "").strip()
        try:
            number = float(raw)
        except ValueError:
            return f"Refusing that value: {raw[:40]}"
        loc = self._ref(ref)
        try:
            bounds = loc.evaluate(
                """el => {
                  const min = Number(el.getAttribute('min') || el.getAttribute('aria-valuemin') || 0);
                  const max = Number(el.getAttribute('max') || el.getAttribute('aria-valuemax') || 100);
                  const stepRaw = el.getAttribute('step') || '1';
                  const step = stepRaw === 'any' ? 0 : Number(stepRaw);
                  return {min, max, step};
                }"""
            )
        except Exception:
            return "Cannot set that slider"
        lo = float(bounds.get("min") or 0)
        hi = float(bounds.get("max") or 100)
        step = float(bounds.get("step") or 0)
        if lo != lo or hi != hi or number != number or lo > hi:
            return f"Refusing that value: {raw[:40]}"
        if step != step or step < 0:
            step = 1.0
        if number < lo or number > hi:
            return f"Refusing that value: {raw[:40]}"
        if step:
            steps = round((number - lo) / step)
            snapped = lo + steps * step
            if abs(snapped - number) > 1e-6:
                return f"Refusing that value: {raw[:40]}"
        shown = str(int(number)) if float(number).is_integer() else str(number)
        self._arm_settle(ref)
        try:
            loc.evaluate(
                """(el, value) => {
                  if ('value' in el) el.value = value;
                  el.setAttribute('aria-valuenow', value);
                  el.dispatchEvent(new Event('input', {bubbles: true}));
                  el.dispatchEvent(new Event('change', {bubbles: true}));
                }""",
                shown,
            )
        finally:
            self._finish_settle(ref)
        return f"Set {ref} to {shown}"

    def _fill_field(self, ref: int, text: str) -> str:
        loc = self._ref(ref)
        kind = self._field_kind(ref)
        if self._is_slider(ref):
            return self._set_range(ref, text)
        if kind in {"date", "time", "datetime-local"}:
            from .actions import date_field_value

            value = date_field_value(text, kind)
            if not value:
                return f"Refusing that value: {text.strip()[:40]}"
            text = value
        self._arm_settle(ref)
        try:
            loc.fill(text, timeout=5000)
        finally:
            self._finish_settle(ref)
        return f"Typed into {ref}"

    def type_text(self, ref: int, text: str) -> str:
        wanted = (text or "").strip()
        try:
            current = self._ref(ref).input_value().strip()
        except Exception:
            current = ""
        if wanted and (current.lower() == wanted.lower() or f"({wanted.lower()})" in current.lower()):
            return f"Already in {ref}"
        before = 0
        try:
            before = self._shown_option_count(self._ref(ref))
        except Exception:
            before = 0
        typed = self._fill_field(ref, text)
        if typed.startswith("Typed") or typed.startswith("Set"):
            try:
                loc = self._ref(ref)
                after = self._shown_option_count(loc)
                if after != before or self._datalist_label(loc, text, apply=True):
                    self._version += 1
            except Exception:
                pass
        return typed

    def type_keys(self, ref: int, text: str) -> str:
        """Replace the field with the keyboard: select all, then type."""
        if self._field_kind(ref) in {"date", "time", "datetime-local"} or self._is_slider(ref):
            return self._fill_field(ref, text)
        loc = self._ref(ref)
        loc.click()
        loc.press("Meta+A" if sys.platform == "darwin" else "Control+A")
        self._page.keyboard.type(text)
        return f"Typed keys into {ref}"

    def value_of(self, ref: int) -> str:
        return self._ref(ref).input_value()

    def drag(self, ref: int) -> str:
        """Drag across a control, from its left side to its right, for a slider."""
        loc = self._ref(ref)
        box = loc.bounding_box()
        if not box:
            return "Cannot drag that control"
        y = box["y"] + box["height"] / 2
        start_x = box["x"] + min(4, box["width"] / 4)
        end_x = box["x"] + box["width"] - min(4, box["width"] / 4)
        self._page.mouse.move(start_x, y)
        self._page.mouse.down()
        self._page.mouse.move(end_x, y)
        self._page.mouse.up()
        self._version += 1
        return f"Dragged {ref}"

    def press(self, key: str) -> str:
        from agents.browser_use.actions import browser_key

        named = browser_key(key)
        self._page.keyboard.press(named)
        if named == "Enter":
            self._version += 1
        return f"Pressed {named}"

    def press_ref(self, ref: int, key: str) -> str:
        from agents.browser_use.actions import browser_key

        named = browser_key(key)
        self._ref(ref).press(named)
        if named == "Enter":
            self._version += 1
        return f"Pressed {named} on {ref}"

    def select(self, ref: int, label: str) -> str:
        loc = self._ref(ref)
        wanted = (label or "").strip()
        tag = str(loc.evaluate("el => el.tagName") or "").upper()
        if tag != "SELECT":
            return self._select_listbox(ref, wanted)
        chosen = loc.evaluate(
            """(el, wanted) => {
              const low = String(wanted || '').trim().toLowerCase();
              const match = Array.from(el.options || []).find((option) => {
                const label = String(option.label || option.text || '').trim().toLowerCase();
                return label === low && String(option.value || '').trim() && !option.disabled;
              });
              return match ? String(match.label || match.text || '').trim() : '';
            }""",
            wanted,
        )
        if not chosen:
            return f"Could not select {wanted}"
        multiple = bool(loc.evaluate("el => !!el.multiple"))
        if multiple:
            current = loc.evaluate(
                """el => Array.from(el.selectedOptions || []).map((option) => String(option.label || option.text || '').trim()).filter(Boolean)"""
            )
            labels = [str(item) for item in current or [] if str(item).strip()]
            if chosen not in labels:
                labels.append(chosen)
            loc.select_option(label=labels)
        else:
            loc.select_option(label=chosen)
        return f"Selected {chosen}"

    def _listbox_option(self, loc, wanted: str):
        """The option element for this label, or None when the list has no such choice."""
        handle = loc.evaluate_handle(
            """(el, wanted) => {
              const low = String(wanted || '').trim().toLowerCase();
              const nameOf = (node) => (node.getAttribute('aria-label') || node.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
              const enabled = (node) => node.getAttribute('aria-disabled') !== 'true' && nameOf(node) === low;
              const roots = [el.getRootNode()];
              if (document && roots[0] !== document) roots.push(document);
              const byId = (id) => {
                if (!id || !window.CSS || !CSS.escape) return null;
                for (const root of roots) {
                  if (!root.querySelector) continue;
                  const hit = root.querySelector('#' + CSS.escape(id));
                  if (hit) return hit;
                }
                return null;
              };
              const listId = el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || '';
              let list = byId(listId);
              const role = (el.getAttribute('role') || '').toLowerCase();
              if (!list && role === 'listbox') list = el;
              if (!list) list = el.querySelector('[role="listbox"]');
              if (!list) {
                const shownList = (node) => {
                  if (!node || node.hidden) return false;
                  const style = window.getComputedStyle(node);
                  return style.display !== 'none' && style.visibility !== 'hidden';
                };
                for (const root of roots) {
                  if (!root.querySelectorAll) continue;
                  list = Array.from(root.querySelectorAll('[role="listbox"]')).find((node) => (
                    shownList(node) && Array.from(node.querySelectorAll('[role="option"]')).some(enabled)
                  )) || null;
                  if (list) break;
                }
              }
              if (!list) return null;
              return Array.from(list.querySelectorAll('[role="option"]')).find(enabled) || null;
            }""",
            wanted,
        )
        element = handle.as_element()
        if element is None:
            return None, ""
        label = str(
            element.evaluate(
                "node => (node.getAttribute('aria-label') || node.textContent || '').replace(/\\s+/g, ' ').trim()"
            )
            or ""
        ).strip()
        if not label:
            return None, ""
        return element, label

    def _select_listbox(self, ref: int, wanted: str) -> str:
        """Open a combobox list and choose the option with that label."""
        if not wanted:
            return "Could not select"
        covered = self._covered(ref)
        if covered:
            return covered
        loc = self._ref(ref)
        element, label = self._listbox_option(loc, wanted)
        opened = False

        def _shown(node) -> bool:
            try:
                return bool(node.is_visible())
            except Exception:
                return False

        if element is None or not _shown(element):
            role = (loc.get_attribute("role") or "").lower()
            expanded = (loc.get_attribute("aria-expanded") or "") == "true"
            if role != "listbox" and not expanded:
                try:
                    loc.click(timeout=3000)
                    opened = True
                except Exception:
                    if element is None:
                        return f"Could not select {wanted}"
            element, label = self._listbox_option(loc, wanted)
        if (element is None or not label) and self._typeahead_field(loc):
            element, label = self._type_for_option(loc, wanted)
        if element is None and label:
            return f"Selected {label}"
        if element is None or not label:
            if opened:
                self._close_listbox(loc)
            return f"Could not select {wanted}"
        try:
            element.click(timeout=3000)
        except Exception:
            try:
                element.evaluate("node => node.click()")
            except Exception:
                if opened:
                    self._close_listbox(loc)
                return f"Could not select {wanted}"
        return f"Selected {label}"

    def _close_listbox(self, loc) -> None:
        """Close a menu that was opened and did not contain the choice."""
        try:
            loc.press("Escape", timeout=1000)
        except Exception:
            try:
                self._page.keyboard.press("Escape")
            except Exception:
                pass
        if (loc.get_attribute("aria-expanded") or "") == "true":
            try:
                loc.click(timeout=1000)
            except Exception:
                pass

    def _typeahead_field(self, loc) -> bool:
        """A text field whose list appears only after a query is typed."""
        try:
            kind = loc.evaluate(
                """el => {
                  const tag = el.tagName;
                  if (tag === 'TEXTAREA') return 'text';
                  if (tag !== 'INPUT') return '';
                  const type = (el.getAttribute('type') || 'text').toLowerCase();
                  const blocked = ['hidden', 'checkbox', 'radio', 'file', 'button', 'submit', 'range', 'date', 'time', 'datetime-local', 'color', 'image'];
                  return blocked.includes(type) ? '' : 'text';
                }"""
            )
        except Exception:
            return False
        return kind == "text"

    def _type_for_option(self, loc, wanted: str):
        """Type a query, then take an exact option or the only row that appears."""
        try:
            previous = loc.input_value()
        except Exception:
            previous = ""
        try:
            loc.fill(wanted, timeout=3000)
        except Exception:
            return None, ""
        element, label = self._await_option(loc, wanted)
        if element is not None and label:
            return element, label
        picked = self._datalist_label(loc, wanted, apply=True)
        if picked:
            return None, picked
        try:
            loc.fill(previous, timeout=3000)
        except Exception:
            pass
        self._close_listbox(loc)
        return None, ""

    def _await_option(self, loc, wanted: str):
        """The matching row, waiting briefly when the list appears after the keystrokes."""
        for attempt in range(5):
            element, label = self._listbox_option(loc, wanted)
            if element is None:
                element, label = self._only_list_option(loc)
            if element is not None and label:
                return element, label
            if attempt >= 2 and self._shown_option_count(loc) > 1:
                return None, ""
            try:
                loc.page.wait_for_timeout(100)
            except Exception:
                break
        return None, ""

    def _shown_option_count(self, loc) -> int:
        try:
            count = loc.evaluate(
                """(el) => {
                  const roots = [el.getRootNode()];
                  if (document && roots[0] !== document) roots.push(document);
                  const shown = (node) => {
                    if (!node || node.hidden) return false;
                    const style = window.getComputedStyle(node);
                    return style.display !== 'none' && style.visibility !== 'hidden';
                  };
                  return roots.reduce((count, root) => {
                    if (!root.querySelectorAll) return count;
                    return count + Array.from(root.querySelectorAll('[role="listbox"]')).filter(shown).reduce((inner, list) => (
                      inner + Array.from(list.querySelectorAll('[role="option"]')).filter((node) => (
                        node.getAttribute('aria-disabled') !== 'true' && shown(node)
                      )).length
                    ), 0);
                  }, 0);
                }"""
            )
        except Exception:
            return 0
        try:
            return int(count or 0)
        except (TypeError, ValueError):
            return 0

    def _only_list_option(self, loc):
        """The only enabled option currently shown, when the query left just one."""
        handle = loc.evaluate_handle(
            """(el) => {
              const roots = [el.getRootNode()];
              if (document && roots[0] !== document) roots.push(document);
              const shown = (node) => {
                if (!node || node.hidden) return false;
                const style = window.getComputedStyle(node);
                return style.display !== 'none' && style.visibility !== 'hidden';
              };
              const options = roots.flatMap((root) => (
                root.querySelectorAll ? Array.from(root.querySelectorAll('[role="listbox"]')).filter(shown).flatMap((list) => (
                  Array.from(list.querySelectorAll('[role="option"]')).filter((node) => (
                    node.getAttribute('aria-disabled') !== 'true' && shown(node)
                  ))
                )) : []
              ));
              return options.length === 1 ? options[0] : null;
            }"""
        )
        element = handle.as_element()
        if element is None:
            return None, ""
        label = str(
            element.evaluate(
                "node => (node.getAttribute('aria-label') || node.textContent || '').replace(/\\s+/g, ' ').trim()"
            )
            or ""
        ).strip()
        if not label:
            return None, ""
        return element, label

    def _datalist_label(self, loc, wanted: str, apply: bool) -> str:
        """The one datalist choice for this query. Ambiguous queries return nothing."""
        try:
            label = loc.evaluate(
                """(el, payload) => {
                  const listId = el.getAttribute('list') || '';
                  if (!listId) return '';
                  const data = document.getElementById(listId);
                  if (!data) return '';
                  const low = String(payload.wanted || '').trim().toLowerCase();
                  if (!low) return '';
                  const textOf = (node, field) => String(node[field] || '').replace(/\\s+/g, ' ').trim();
                  const visible = (node) => textOf(node, 'label') || textOf(node, 'textContent') || textOf(node, 'value');
                  const stored = (node) => textOf(node, 'value') || visible(node);
                  const options = Array.from(data.querySelectorAll('option')).filter((node) => !node.disabled && stored(node));
                  const exactLabel = options.filter((node) => visible(node).toLowerCase() === low);
                  const labelHits = options.filter((node) => visible(node).toLowerCase().includes(low));
                  const exactCode = options.filter((node) => textOf(node, 'value').toLowerCase() === low);
                  let match = null;
                  if (exactLabel.length === 1) match = exactLabel[0];
                  else if (exactCode.length === 1 && labelHits.every((node) => node === exactCode[0])) match = exactCode[0];
                  else if (labelHits.length === 1) match = labelHits[0];
                  if (!match) return '';
                  const label = visible(match);
                  if (payload.apply) {
                    el.value = stored(match);
                    el.dispatchEvent(new Event('input', {bubbles: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                  }
                  return label;
                }""",
                {"wanted": wanted, "apply": apply},
            )
        except Exception:
            return ""
        return str(label or "").strip()

    def hover(self, ref: int) -> str:
        covered = self._covered(ref)
        if covered:
            return covered
        self._ref(ref).hover(timeout=5000)
        self._version += 1
        return f"Hovered {ref}"

    def right_click(self, ref: int) -> str:
        covered = self._covered(ref)
        if covered:
            return covered
        self._ref(ref).click(button="right", timeout=5000)
        self._version += 1
        return f"Right-clicked {ref}"

    def double_click(self, ref: int) -> str:
        covered = self._covered(ref)
        if covered:
            return covered
        self._ref(ref).dblclick(timeout=5000)
        self._version += 1
        return f"Double-clicked {ref}"

    def new_tab(self, url: str = "") -> str:
        box = getattr(self, "sandbox", None)
        if box is not None:
            if not box.commit_tab(len(self._context.pages)):
                return "Refusing another tab"
            if url:
                allowed = box.commit_navigation(url)
                if not allowed:
                    return "Refusing that URL"
                url = allowed
        self._page = self._context.new_page()
        if url:
            self._page.goto(url, wait_until="domcontentloaded", timeout=20000)
        self._version += 1
        return f"Opened tab {self._shown_url()}"

    def switch_tab(self, index: int) -> str:
        pages = self._context.pages
        self._page = pages[int(index)]
        self._page.bring_to_front()
        self._version += 1
        return f"Switched to {self._shown_url()}"

    def close_tab(self, index: int | None = None) -> str:
        pages = list(self._context.pages)
        if len(pages) <= 1:
            return "Only one tab is open"
        target = self._page if index is None else pages[int(index)]
        if target == self._page:
            replacement = next(page for page in pages if page != target)
            self._page = replacement
            self._page.bring_to_front()
        target.close()
        self._version += 1
        return f"Closed a tab, now {len(self._context.pages)} open at {self._shown_url()}"

    def wait_for(self, text: str, timeout: float = 3.0) -> str:
        try:
            self._page.get_by_text(text, exact=False).first.wait_for(state="visible", timeout=int(timeout * 1000))
        except Exception as exc:
            return f"Wait failed: {exc}"
        self._version += 1
        return f"Saw {text}"

    def back(self) -> str:
        try:
            response = self._page.go_back(wait_until="domcontentloaded", timeout=8000)
        except Exception as exc:
            return f"Back failed: {exc}"
        self._version += 1
        if response is None and self._page.url.startswith("about:"):
            return "No previous page"
        return f"Back to {self._shown_url()}"

    def upload(self, ref: int, path: str | list[str]) -> str:
        files = path if isinstance(path, list) else [path]
        self._ref(ref, visible=False).set_input_files(files)
        self._version += 1
        count = len(files)
        return f"Uploaded {count} file" if count == 1 else f"Uploaded {count} files"

    def drop_file(self, ref: int, path: str | list[str]) -> str:
        """Drop granted files on a control. The page's own drop handler receives them."""
        import base64

        paths = path if isinstance(path, list) else [path]
        files: list[dict[str, str]] = []
        for item in paths:
            file_path = Path(item)
            try:
                if file_path.stat().st_size > _DROP_MAX:
                    return f"{file_path.name} is too large to drop"
                with file_path.open("rb") as handle:
                    data = handle.read(_DROP_MAX + 1)
            except OSError as exc:
                return f"Could not read that file: {exc}"
            if len(data) > _DROP_MAX:
                return f"{file_path.name} is too large to drop"
            files.append({"name": file_path.name, "b64": base64.b64encode(data).decode("ascii")})
        if not files:
            return "drop requires a path"
        try:
            result = self._ref(ref).evaluate(
                """(el, payload) => {
                  const transfer = new DataTransfer();
                  for (const item of payload.files) {
                    const binary = atob(item.b64);
                    const bytes = new Uint8Array(binary.length);
                    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
                    transfer.items.add(new File([bytes], item.name));
                  }
                  for (const kind of ['dragenter', 'dragover', 'drop']) {
                    const event = new DragEvent(kind, {bubbles: true, cancelable: true, dataTransfer: transfer});
                    el.dispatchEvent(event);
                  }
                  return 'dropped';
                }""",
                {"files": files},
            )
        except Exception as exc:
            return f"Drop failed: {exc}"
        self._version += 1
        if result != "dropped":
            return "This page cannot drop that file"
        return "Dropped " + ", ".join(item["name"] for item in files)

    def _scroll_in(self, frame, amount: int, *, commit: bool) -> dict:
        got = frame.evaluate(
            """(args) => {
              const dy = Number(args.dy || 0);
              const commit = !!args.commit;
              const doc = document.documentElement;
              const body = document.body;
              const maxY = Math.max(doc ? doc.scrollHeight : 0, body ? body.scrollHeight : 0) - (window.innerHeight || 0);
              const pageRoom = dy < 0 ? window.scrollY : Math.max(0, maxY - window.scrollY);
              if (pageRoom > 2) {
                if (commit) {
                  const before = window.scrollY;
                  window.scrollBy(0, dy);
                  if (window.scrollY === before) return {where: 'edge', room: 0};
                }
                return {where: 'page', room: pageRoom, name: document.title || ''};
              }
              const nodes = [];
              let seen = 0;
              const walk = (root) => {
                if (!root || seen >= 4000 || !document.createTreeWalker) return;
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                let el = walker.currentNode;
                const consider = (node) => {
                  if (!node || node.nodeType !== 1 || seen >= 4000) return;
                  seen += 1;
                  if (node !== body && node !== doc && node.scrollHeight > node.clientHeight + 4) {
                    const style = getComputedStyle(node);
                    const oy = style.overflowY;
                    if (oy === 'auto' || oy === 'scroll') nodes.push(node);
                  }
                  if (node.shadowRoot) walk(node.shadowRoot);
                };
                if (el && el.nodeType === 1) consider(el);
                while (seen < 4000 && (el = walker.nextNode())) consider(el);
              };
              walk(document);
              const dir = dy < 0 ? -1 : 1;
              let best = null;
              let bestRoom = 0;
              const height = window.innerHeight || 0;
              const width = window.innerWidth || 0;
              for (const el of nodes) {
                const box = el.getBoundingClientRect();
                if (!(box.bottom > 0 && box.right > 0 && box.top < height && box.left < width)) continue;
                const max = el.scrollHeight - el.clientHeight;
                const room = dir > 0 ? max - el.scrollTop : el.scrollTop;
                if (room > bestRoom + 1) {
                  best = el;
                  bestRoom = room;
                }
              }
              if (!best || bestRoom < 2) return {where: 'edge', room: 0};
              if (commit) {
                const start = best.scrollTop;
                best.scrollTop = Math.max(0, Math.min(best.scrollHeight, start + dy));
                if (best.scrollTop === start) return {where: 'edge', room: 0};
              }
              const raw = best.getAttribute('aria-label') || best.id || '';
              return {where: 'panel', room: bestRoom, name: String(raw).trim().replace(/\\s+/g, ' ').slice(0, 60)};
            }""",
            {"dy": amount, "commit": commit},
        )
        return got if isinstance(got, dict) else {"where": "edge", "room": 0}

    def _frame_on_screen(self, frame) -> bool:
        if frame == self._page.main_frame:
            return True
        try:
            box = frame.frame_element().bounding_box()
        except Exception:
            return False
        if not box or box.get("width", 0) < 4 or box.get("height", 0) < 4:
            return False
        return box.get("y", 0) < 900 and box.get("y", 0) + box.get("height", 0) > 0

    def find(self, text: str) -> str:
        """Scroll a matching control into view. A password value is not a match."""
        query = " ".join((text or "").split()).lower()
        if len(query) < 2:
            return "find requires text"
        try:
            frames = list(self._page.frames)
        except Exception:
            frames = []
        for frame in frames:
            if not self._frame_on_screen(frame):
                continue
            try:
                hit = frame.evaluate(
                    """(query) => {
                      const norm = (value) => String(value || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                      const pick = 'a, button, summary, input, textarea, select, label, h1, h2, h3, p, [role="button"], [role="link"]';
                      const secret = (el) => (el.getAttribute('type') || '').toLowerCase() === 'password';
                      const labelOf = (el) => {
                        const bits = [el.getAttribute('aria-label'), el.getAttribute('placeholder')];
                        const text = el.textContent;
                        if (text) bits.push(String(text).slice(0, 2000));
                        if (!secret(el) && el.value) bits.push(String(el.value).slice(0, 200));
                        return norm(bits.filter(Boolean).join(' ')).slice(0, 2000);
                      };
                      const titleOf = (el) => {
                        const raw = el.getAttribute('aria-label') || el.textContent || el.getAttribute('placeholder') || (secret(el) ? '' : el.value) || '';
                        return norm(String(raw).slice(0, 200)).slice(0, 80);
                      };
                      const visible = (el) => {
                        const box = el.getBoundingClientRect();
                        return box.width > 0 && box.height > 0;
                      };
                      let seen = 0;
                      let first = null;
                      let visibleHit = null;
                      const walk = (root) => {
                        if (!root || visibleHit || seen >= 4000 || !document.createTreeWalker) return;
                        const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                        let el = walker.currentNode;
                        const take = (node) => {
                          if (!node || node.nodeType !== 1 || visibleHit || seen >= 4000) return;
                          if (node.matches && node.matches(pick)) {
                            seen += 1;
                            if (labelOf(node).includes(query)) {
                              if (!first) first = node;
                              if (visible(node)) visibleHit = node;
                            }
                          }
                          if (!visibleHit && seen < 4000 && node.shadowRoot) walk(node.shadowRoot);
                        };
                        if (el && el.nodeType === 1) take(el);
                        while (!visibleHit && seen < 4000 && (el = walker.nextNode())) take(el);
                      };
                      walk(document);
                      const match = visibleHit || first;
                      if (!match) return '';
                      let node = match;
                      while (node) {
                        if (node.tagName === 'DETAILS') node.open = true;
                        const parent = node.parentElement;
                        if (parent) node = parent;
                        else {
                          const root = node.getRootNode();
                          node = root && root.host ? root.host : null;
                        }
                      }
                      match.scrollIntoView({block: 'center', inline: 'nearest'});
                      return titleOf(match) || 'a control';
                    }""",
                    query,
                )
            except Exception:
                continue
            name = str(hit or "").strip()
            if name:
                self._version += 1
                return f"Found {name}"
        return "Nothing on this page matches that text"

    def scroll(self, dy: int) -> str:
        amount = max(-80, min(80, int(dy))) * 80
        main = self._page.main_frame
        try:
            moved = self._scroll_in(main, amount, commit=True)
        except Exception:
            moved = {"where": "edge"}
        in_frame = False
        if moved.get("where") in (None, "edge"):
            best_frame = None
            best_room = 0.0
            try:
                frames = list(self._page.frames)
            except Exception:
                frames = []
            for frame in frames:
                if frame == main or not self._frame_on_screen(frame):
                    continue
                try:
                    got = self._scroll_in(frame, amount, commit=False)
                except Exception:
                    continue
                room = float(got.get("room") or 0)
                if room > best_room:
                    best_frame = frame
                    best_room = room
            if best_frame is not None:
                try:
                    moved = self._scroll_in(best_frame, amount, commit=True)
                except Exception:
                    moved = {"where": "edge"}
                in_frame = True
        if not isinstance(moved, dict) or moved.get("where") in (None, "edge"):
            return "Already at the edge of the page"
        self._version += 1
        if moved.get("where") == "panel":
            name = str(moved.get("name") or "").strip()
            return f"Scrolled {name}" if name else "Scrolled the panel"
        if in_frame:
            return "Scrolled the frame"
        return f"Scrolled {amount}"

    def _frame_offset(self, frame) -> tuple[float, float]:
        if frame == self._page.main_frame:
            return (0.0, 0.0)
        try:
            box = frame.frame_element().bounding_box()
        except Exception:
            return (0.0, 0.0)
        if not box:
            return (0.0, 0.0)
        return (float(box.get("x") or 0), float(box.get("y") or 0))

    def _label_at(self, x: float, y: float) -> str | None:
        """The control under a coordinate, or None when the page cannot be read."""
        try:
            name = self._page.evaluate(
                """(point) => {
                  const hit = document.elementFromPoint(Number(point.x), Number(point.y));
                  if (!hit) return '';
                  const control = hit.closest('a, button, input, [role="button"], [role="link"]');
                  const el = control || hit;
                  const raw = el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || el.getAttribute('value') || '';
                  return String(raw).trim().replace(/\\s+/g, ' ').slice(0, 120);
                }""",
                {"x": float(x), "y": float(y)},
            )
        except Exception:
            return None
        return str(name or "")

    def click_xy(self, x: float, y: float) -> str:
        from agents.browser_use.actions import is_high_impact

        label = self._label_at(x, y)
        if label is None:
            return "Refusing that click"
        if is_high_impact(label):
            return f"blocked high-impact control: {label}"
        self._page.mouse.click(float(x), float(y))
        self._version += 1
        return f"Clicked {int(x)},{int(y)}"

    def _arm_public_routes(self) -> None:
        """Abort forbidden egress. Pin http(s) to the address that was already checked.

        Covers navigations, redirects, iframes, XHR/fetch, and other subresources
        via Playwright's ``**/*`` route. WebSockets and private/unresolved hosts abort.
        """
        if self._public_routes:
            return
        from tools.web_research import pinned_browser_continue

        def handler(route):
            target = route.request.url or ""
            resource = ""
            try:
                resource = str(getattr(route.request, "resource_type", "") or "").lower()
            except Exception:
                resource = ""
            if resource == "websocket":
                route.abort()
                return
            # One DNS lookup inside pinned_browser_continue / _pinned_fetch.
            # HTTPS registers the checked IP on self._https_pins for the CONNECT proxy.
            pinned = pinned_browser_continue(target, pin_table=self._https_pins)
            if pinned is None:
                route.abort()
                return
            url, headers = pinned
            if not url:
                route.continue_()
                return
            merged = {**route.request.headers, **headers}
            route.continue_(url=url, headers=merged)

        self._context.route("**/*", handler)
        self._public_routes = True

    def drag_xy(self, x1: float, y1: float, x2: float, y2: float) -> str:
        self._page.mouse.move(float(x1), float(y1))
        self._page.mouse.down()
        self._page.mouse.move(float(x2), float(y2))
        self._page.mouse.up()
        self._version += 1
        return f"Dragged to {int(x2)},{int(y2)}"

    def screenshot_png(self) -> bytes:
        return self._page.screenshot(type="png")

    def _shown_url(self, url: str = "") -> str:
        from tools.web_research import _without_userinfo

        return _without_userinfo(url or getattr(self._page, "url", "") or "")

    def page_url(self) -> str:
        try:
            return self._shown_url()
        except Exception:
            return ""

    def refuse_private_navigation(self) -> None:
        """Do not let a research render request a local or private address."""
        from tools.web_research import pinned_browser_continue

        def handler(route):
            pinned = pinned_browser_continue(
                route.request.url, pin_table=getattr(self, "_https_pins", None)
            )
            if pinned is None:
                route.abort()
                return
            url, headers = pinned
            if not url:
                route.continue_()
                return
            merged = {**route.request.headers, **headers}
            route.continue_(url=url, headers=merged)

        self._page.route("**/*", handler)

    def html(self) -> str:
        try:
            text = self._page.evaluate(
                "(n) => (document.documentElement && document.documentElement.outerHTML || '').slice(0, n)",
                _PAGE_TEXT_MAX,
            )
        except Exception:
            return ""
        return text if isinstance(text, str) else ""

    def body_text(self) -> str:
        try:
            text = self._page.evaluate(
                "(n) => (document.body && (document.body.innerText || '') || '').slice(0, n)",
                _PAGE_TEXT_MAX,
            )
        except Exception:
            return ""
        return text if isinstance(text, str) else ""

    def close(self) -> None:
        try:
            self._context.close()
        except Exception:
            pass
        proxy = getattr(self, "_https_pin_proxy", None)
        if proxy is not None:
            try:
                proxy.stop()
            except Exception:
                pass
        if not self._owns_browser:
            return
        try:
            _release_browser_os_sandbox(self._browser)
        except Exception:
            pass
        try:
            self._browser.close()
        finally:
            self._pw.stop()


def _with_chromium_sandbox(options: dict) -> dict:
    """Keep Chromium's process sandbox on. A container flag that turns it off is refused."""
    args = [str(item) for item in (options.get("args") or [])]
    if any(item.strip() == "--no-sandbox" for item in args):
        raise RuntimeError("Refusing to disable the Chromium sandbox")
    merged = dict(options)
    merged["chromium_sandbox"] = True
    if args:
        merged["args"] = args
    return merged


def _remember_browser_os_sandbox(browser: Any, state: Any) -> None:
    if browser is None:
        return
    _BROWSER_OS_SANDBOX[id(browser)] = state


def _release_browser_os_sandbox(browser: Any) -> None:
    from agents.browser_use.os_process_sandbox import release_browser_os_sandbox

    state = _BROWSER_OS_SANDBOX.pop(id(browser), None) if browser is not None else None
    release_browser_os_sandbox(state)


def browser_os_sandbox_state(browser: Any) -> Any | None:
    """Test/helper access to the F24 OS sandbox armed for ``browser``."""
    if browser is None:
        return None
    return _BROWSER_OS_SANDBOX.get(id(browser))


def _launch(pw, headless: bool, *, prefer_chromium: bool = False):
    """Prefer a pinned/bundled Chromium, then the system channel, then Playwright's.

    Suites that share one process can pass ``prefer_chromium=True`` so the first
    non-pin launch skips the slower system Edge channel when Playwright's Chromium
    is installed. Empty attempt lists (REQUIRE_PIN miss, bad env override) raise
    immediately without calling Playwright. After a successful launch, Wave39/47
    attaches OS process/network sandbox foundations (Job Object; firewall —
    always-on when elevated or REQUIRE/ALWAYS_ON flags; fail-closed otherwise).
    """
    from agents.browser_use.os_process_sandbox import (
        arm_browser_os_sandbox,
        snapshot_browser_like_pids,
        wait_for_new_browser_pids,
    )
    from agents.browser_use.playwright_bundle import (
        launch_attempt_options,
        packaged_browser_missing_message,
        require_packaged_browser_ready,
    )

    ready_err = require_packaged_browser_ready()
    attempts = launch_attempt_options(headless=headless, prefer_chromium=prefer_chromium)
    # Empty attempts = override-miss or REQUIRE_PIN without a binary. Prefer the
    # ready helper message when present; do not invent a Chromium.
    if not attempts:
        raise RuntimeError(ready_err or packaged_browser_missing_message())

    errors: list[str] = []
    for kwargs in attempts:
        before = snapshot_browser_like_pids()
        browser = None
        try:
            browser = pw.chromium.launch(**_with_chromium_sandbox(kwargs))
            exe = kwargs.get("executable_path")
            if not exe:
                try:
                    exe = pw.chromium.executable_path
                except Exception:
                    exe = None
            fresh = wait_for_new_browser_pids(before, timeout_sec=3.0)
            state = arm_browser_os_sandbox(
                executable=exe,
                extra_pids=fresh,
                before_pids=before,
            )
            _remember_browser_os_sandbox(browser, state)
            return browser
        except Exception as exc:
            if browser is not None:
                try:
                    _release_browser_os_sandbox(browser)
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
            errors.append(str(exc).splitlines()[0][:240])
    detail = " | ".join(errors)
    raise RuntimeError(packaged_browser_missing_message() + ((" " + detail) if detail else ""))
