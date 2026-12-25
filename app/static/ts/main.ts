interface MarkdownIt {
  linkify: { set(options: Record<string, boolean>): void };
  render(source: string): string;
}
// Loaded only on Markdown pastes.
declare const markdownit: ((options: Record<string, boolean>) => MarkdownIt) | undefined;

function initWhitespace(): void {

  // THEME TOGGLE
  const themeToggle = document.getElementById('theme-toggle');
  const themeIcon = document.getElementById('theme-icon');
  const hljsDark = document.getElementById('hljs-theme-dark') as HTMLLinkElement | null;
  const hljsLight = document.getElementById('hljs-theme-light') as HTMLLinkElement | null;

  function applyTheme(theme: string): void {
    document.documentElement.setAttribute('data-theme', theme);
    if (themeIcon) {
      themeIcon.className = theme === 'dark' ? 'fas fa-sun' : 'fas fa-moon';
    }
    if (hljsDark) hljsDark.disabled = (theme === 'light');
    if (hljsLight) hljsLight.disabled = (theme === 'dark');
  }

  applyTheme(document.documentElement.getAttribute('data-theme') || 'dark');

  if (themeToggle) {
    themeToggle.addEventListener('click', () => {
      const next = (document.documentElement.getAttribute('data-theme') || 'dark') === 'dark' ? 'light' : 'dark';
      localStorage.setItem('ws-theme', next);
      applyTheme(next);
    });
  }

  // NAVBAR BURGER TOGGLE
  const burgers = document.querySelectorAll('.navbar-burger');
  burgers.forEach(burger => {
    burger.addEventListener('click', () => {
      const targetId = (burger as HTMLElement).dataset.target;
      if (!targetId) return;
      const target = document.getElementById(targetId);
      burger.classList.toggle('is-active');
      target?.classList.toggle('is-active');
    });
  });

  // FLASH MESSAGE DISMISS
  document.querySelectorAll('.notification .delete').forEach(btn => {
    btn.addEventListener('click', () => btn.closest('.notification')?.remove());
  });

  // SYNTAX HIGHLIGHTING + LINE NUMBERS
  document.querySelectorAll<HTMLElement>('pre code.hljs-target').forEach(block => {
    // textContent, read before highlighting: same text, no forced layout.
    const text = block.textContent ?? '';
    block.classList.add('hljs');
    // Auto-detection runs every grammar, so big pastes the server could not
    // classify stay plain text.
    if (text.length <= 100000 || /\blanguage-/.test(block.className)) {
      highlight([block]);
    }
    const count = text.endsWith('\n') ? text.split('\n').length - 1 : text.split('\n').length;
    const gutter = document.createElement('div');
    gutter.className = 'line-numbers';
    gutter.setAttribute('aria-hidden', 'true');
    gutter.textContent = Array.from({length: count}, (_, i) => i + 1).join('\n');
    block.closest('pre')?.prepend(gutter);
    const cs = window.getComputedStyle(block as HTMLElement);
    gutter.style.lineHeight = cs.lineHeight;
    gutter.style.fontSize   = cs.fontSize;
    gutter.style.paddingTop = cs.paddingTop;
    gutter.style.paddingBottom = cs.paddingBottom;
  });

  // MARKDOWN VIEW
  const sourcePane = document.getElementById('paste-source');
  const renderedPane = document.getElementById('paste-rendered');
  const mdToggle = document.getElementById('md-toggle');
  const mdSource = sourcePane?.querySelector('code.hljs-target')?.textContent ?? '';
  // Rendering blocks the page, so very large pastes only get the source view.
  if (sourcePane && renderedPane && mdToggle && typeof markdownit !== 'undefined' && mdSource.length <= 200000) {
    const buttons = mdToggle.querySelectorAll<HTMLElement>('[data-md-view]');
    buttons.forEach(btn => {
      btn.addEventListener('click', () => {
        const rendered = btn.dataset.mdView === 'rendered';
        if (rendered && !renderedPane.hasChildNodes()) {
          renderedPane.append(renderMarkdown(mdSource));
          // No auto-detection: only blocks that name their language.
          highlight(Array.from(renderedPane.querySelectorAll<HTMLElement>('pre code[class]')));
        }
        sourcePane.classList.toggle('is-hidden', rendered);
        renderedPane.classList.toggle('is-hidden', !rendered);
        buttons.forEach(b => {
          b.classList.toggle('is-active', b === btn);
          b.setAttribute('aria-pressed', String(b === btn));
        });
      });
    });
    mdToggle.classList.remove('is-hidden');
  }

  // COPY TO CLIPBOARD
  const copyBtn = document.getElementById('copy-btn');
  if (copyBtn) {
    copyBtn.addEventListener('click', () => {
      if (renderedPane && !renderedPane.classList.contains('is-hidden')) {
        copyRendered(renderedPane).then(() => showCopied(copyBtn));
        return;
      }
      const codeEl = document.querySelector<HTMLElement>('pre code.hljs-target');
      if (!codeEl) return;
      navigator.clipboard.writeText(codeEl.innerText).then(() => showCopied(copyBtn));
    });
  }

  // COPY LINK TO CLIPBOARD
  const copyLinkBtn = document.getElementById('copy-link-btn');
  if (copyLinkBtn) {
    copyLinkBtn.addEventListener('click', () => {
      navigator.clipboard.writeText(window.location.href).then(() => showCopied(copyLinkBtn));
    });
  }

  // LANGUAGE SELECTOR
  const langSelect = document.getElementById('language-select') as HTMLSelectElement | null;
  const langHint = document.getElementById('lang-auto-hint');
  if (langSelect && langHint) {
    langSelect.addEventListener('change', () => {
      (langHint as HTMLElement).style.display = langSelect.value === '' ? 'block' : 'none';
    });
  }

  // PASSWORD VISIBILITY TOGGLE
  document.querySelectorAll<HTMLElement>('.toggle-password').forEach(btn => {
    btn.addEventListener('click', () => {
      const targetId = btn.dataset.target;
      if (!targetId) return;
      const target = document.getElementById(targetId) as HTMLInputElement | null;
      if (!target) return;
      const isHidden = target.type === 'password';
      target.type = isHidden ? 'text' : 'password';
      const icon = btn.querySelector('i');
      icon?.classList.toggle('fa-eye', !isHidden);
      icon?.classList.toggle('fa-eye-slash', isHidden);
    });
  });

  // FILE ATTACHMENT PREVIEW
  const fileInput = document.getElementById('attachments') as HTMLInputElement | null;
  const fileList = document.getElementById('file-list') as HTMLElement | null;
  const maxFiles = parseInt(fileList?.dataset.max ?? '10');

  function renderFileList(): void {
    if (!fileInput || !fileList) return;
    fileList.innerHTML = '';
    const files = Array.from(fileInput.files ?? []).slice(0, maxFiles);
    if (files.length === 0) return;

    files.forEach(file => {
      const item = document.createElement('div');
      item.className = 'attachment-item';
      item.innerHTML = `
        <span class="icon has-text-info"><i class="fas fa-paperclip"></i></span>
        <span class="attachment-name">${escapeHtml(file.name)}</span>
        <span class="attachment-size">${formatBytes(file.size)}</span>
      `;
      fileList.appendChild(item);
    });

    if ((fileInput.files?.length ?? 0) > maxFiles) {
      const warn = document.createElement('p');
      warn.className = 'help is-warning';
      warn.textContent = `Only the first ${maxFiles} files will be uploaded.`;
      fileList.appendChild(warn);
    }
  }

  if (fileInput && fileList) {
    fileInput.addEventListener('change', renderFileList);
  }

  // PASTE FILES/IMAGES FROM CLIPBOARD
  if (fileInput && fileList) {
    document.addEventListener('paste', e => {
      const clipboardFiles = Array.from(e.clipboardData?.items ?? [])
        .filter(item => item.kind === 'file')
        .map(item => item.getAsFile())
        .filter((f): f is File => f !== null);
      if (clipboardFiles.length === 0) return;

      e.preventDefault();
      const merged = new DataTransfer();
      Array.from(fileInput.files ?? []).forEach(f => merged.items.add(f));
      clipboardFiles.forEach((f, i) => {
        // Clipboard images arrive as generic "image.png" - disambiguate multiple pastes.
        const named = f.name === 'image.png'
          ? new File([f], `pasted-image-${Date.now()}-${i}.png`, { type: f.type })
          : f;
        merged.items.add(named);
      });
      fileInput.files = merged.files;
      renderFileList();
    });
  }

  // IMAGE LIGHTBOX
  const lightbox = document.getElementById('image-lightbox');
  const lightboxImg = document.getElementById('lightbox-img') as HTMLImageElement | null;
  const lightboxCaption = document.getElementById('lightbox-caption');
  const lightboxClose = lightbox?.querySelector('.ws-lightbox-close');
  const lightboxBackdrop = lightbox?.querySelector('.ws-lightbox-backdrop');

  function openLightbox(url: string, name: string): void {
    if (!lightbox || !lightboxImg || !lightboxCaption) return;
    lightboxImg.src = url;
    lightboxImg.alt = name;
    lightboxCaption.textContent = name;
    lightbox.style.display = 'flex';
    document.body.style.overflow = 'hidden';
  }

  function closeLightbox(): void {
    if (!lightbox || !lightboxImg) return;
    lightbox.style.display = 'none';
    lightboxImg.src = '';
    document.body.style.overflow = '';
  }

  document.querySelectorAll<HTMLElement>('.attachment-image-trigger').forEach(el => {
    el.addEventListener('click', () => {
      const url = el.dataset.lightboxUrl;
      const name = el.dataset.lightboxName ?? '';
      if (url) openLightbox(url, name);
    });
  });

  lightboxClose?.addEventListener('click', closeLightbox);
  lightboxBackdrop?.addEventListener('click', closeLightbox);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && lightbox?.style.display === 'flex') closeLightbox();
  });

  // PDF VIEWER
  const pdfViewer = document.getElementById('pdf-viewer');
  const pdfFrame = document.getElementById('pdf-frame') as HTMLIFrameElement | null;
  const pdfCaption = document.getElementById('pdf-caption');
  const pdfClose = pdfViewer?.querySelector('.ws-lightbox-close');
  const pdfBackdrop = pdfViewer?.querySelector('.ws-lightbox-backdrop');

  function openPdfViewer(url: string, name: string): void {
    if (!pdfViewer || !pdfFrame || !pdfCaption) return;
    pdfFrame.src = url;
    pdfFrame.title = name;
    pdfCaption.textContent = name;
    pdfViewer.style.display = 'flex';
    document.body.style.overflow = 'hidden';
  }

  function closePdfViewer(): void {
    if (!pdfViewer || !pdfFrame) return;
    pdfViewer.style.display = 'none';
    pdfFrame.src = '';
    document.body.style.overflow = '';
  }

  document.querySelectorAll<HTMLElement>('.attachment-pdf-trigger').forEach(el => {
    el.addEventListener('click', () => {
      const url = el.dataset.pdfUrl;
      const name = el.dataset.pdfName ?? '';
      if (url) openPdfViewer(url, name);
    });
  });

  pdfClose?.addEventListener('click', closePdfViewer);
  pdfBackdrop?.addEventListener('click', closePdfViewer);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && pdfViewer?.style.display === 'flex') closePdfViewer();
  });

  // CONFIRM DANGEROUS ACTIONS
  document.querySelectorAll<HTMLElement>('[data-confirm]').forEach(el => {
    el.addEventListener('click', e => {
      const msg = el.dataset.confirm;
      if (msg && !confirm(msg)) {
        e.preventDefault();
      }
    });
  });

  // BURN-AFTER-READ WARNING
  const burnWarning = document.getElementById('burn-warning');
  if (burnWarning) {
    setTimeout(() => burnWarning.classList.add('is-hidden'), 8000);
  }

}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initWhitespace);
} else {
  initWhitespace();
}

// HELPERS

function showCopied(btn: HTMLElement): void {
  // A second click while the message shows would save it as the original label.
  if (btn.classList.contains('is-success')) return;
  const original = btn.innerHTML;
  btn.innerHTML = '<span class="icon"><i class="fas fa-check"></i></span><span>Copied!</span>';
  btn.classList.add('is-success');
  setTimeout(() => {
    btn.innerHTML = original;
    btn.classList.remove('is-success');
  }, 2000);
}

// Some highlighter grammars take minutes on hostile text. A worker keeps the
// page usable meanwhile, and is stopped when time is up. Blocks not done by then
// stay plain text.
const HIGHLIGHT_TIMEOUT = 5000;
async function highlight(blocks: HTMLElement[]): Promise<void> {
  if (blocks.length === 0) return;
  // The library as loaded by the page. A worker cannot check integrity hashes
  // itself, so fetch does.
  const scripts = Array.from(document.querySelectorAll<HTMLScriptElement>('script[src*="/highlight.js/"]'));
  let url = '';
  try {
    const sources = await Promise.all(scripts.map(script =>
      fetch(script.src, { integrity: script.integrity, referrerPolicy: 'no-referrer' }).then(r => r.text())));
    url = URL.createObjectURL(new Blob([sources.join('\n'), `
      onmessage = ({ data: { index, text, language } }) => {
        if (language && !hljs.getLanguage(language)) return;
        const result = language ? hljs.highlight(text, { language, ignoreIllegals: true }) : hljs.highlightAuto(text);
        postMessage({ index, html: result.value });
      };`], { type: 'text/javascript' }));
    const worker = new Worker(url);
    setTimeout(() => worker.terminate(), HIGHLIGHT_TIMEOUT);
    worker.onmessage = ({ data }) => { blocks[data.index].innerHTML = data.html; };  // escaped by highlight.js
    blocks.forEach((block, index) => worker.postMessage({
      index, text: block.textContent, language: /\blanguage-(\S+)/.exec(block.className)?.[1],
    }));
  } catch {
    // Library or workers unavailable: the text stays readable without colors.
  } finally {
    URL.revokeObjectURL(url);
  }
}

// Formatted text for editors that accept it, plain text for the rest.
function copyRendered(pane: HTMLElement): Promise<void> {
  if (typeof ClipboardItem === 'undefined') {
    return navigator.clipboard.writeText(pane.innerText);
  }
  return navigator.clipboard.write([new ClipboardItem({
    'text/html': new Blob([pane.innerHTML], { type: 'text/html' }),
    'text/plain': new Blob([pane.innerText], { type: 'text/plain' }),
  })]);
}

// MARKDOWN RENDERING
// Pastes are untrusted. markdown-it escapes raw HTML (html: false), and its
// output is then rebuilt from this allowlist: anything not listed is dropped,
// so a renderer bug or a new feature cannot add other elements or attributes.
const MD_ATTRIBUTES: Record<string, Record<string, RegExp>> = {
  A: { href: /^/ },  // scheme checked in renderMarkdown
  CODE: { class: /^language-[\w+#.-]+$/ },
  OL: { start: /^\d{1,9}$/ },
  TD: { style: /^text-align:(left|center|right)$/ },
  TH: { style: /^text-align:(left|center|right)$/ },
};
const MD_ELEMENTS = new Set([
  'A', 'BLOCKQUOTE', 'BR', 'CODE', 'EM', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'HR', 'LI', 'OL', 'P',
  'PRE', 'S', 'STRONG', 'TABLE', 'TBODY', 'TD', 'TH', 'THEAD', 'TR', 'UL',
]);

function renderMarkdown(source: string): DocumentFragment {
  const md = markdownit!({ html: false, linkify: true });
  // Only full URLs become links, not file names such as setup.py.
  md.linkify.set({ fuzzyLink: false, fuzzyEmail: false });

  // A parsed document is inert: it loads no images and runs no scripts.
  const doc = new DOMParser().parseFromString(md.render(source), 'text/html');

  // Images would reveal the reader's IP address to any host the author picks
  // and send requests to this site, so they become links.
  doc.querySelectorAll('img').forEach(img => {
    const label = img.alt || img.getAttribute('src') || 'image';
    if (img.closest('a')) {
      img.replaceWith(label);
      return;
    }
    const link = doc.createElement('a');
    link.setAttribute('href', img.getAttribute('src') ?? '');
    link.textContent = label;
    img.replaceWith(link);
  });

  doc.body.querySelectorAll('*').forEach(el => {
    if (!MD_ELEMENTS.has(el.tagName)) {
      el.replaceWith(el.textContent ?? '');
      return;
    }
    Array.from(el.attributes).forEach(attr => {
      if (!MD_ATTRIBUTES[el.tagName]?.[attr.name]?.test(attr.value)) el.removeAttribute(attr.name);
    });
    if (el.tagName === 'A') secureLink(el as HTMLAnchorElement);
  });

  const fragment = document.createDocumentFragment();
  fragment.append(...Array.from(doc.body.childNodes));
  return fragment;
}

function secureLink(link: HTMLAnchorElement): void {
  let url: URL | null = null;
  try {
    url = new URL(link.getAttribute('href') ?? '', window.location.href);
  } catch {
    // Not a URL: handled below.
  }
  if (!url || !['http:', 'https:', 'mailto:'].includes(url.protocol)) {
    link.removeAttribute('href');
    return;
  }
  // Headings have no ids, so a link within the page goes nowhere, and opening
  // the page a second time would destroy a burn-after-reading paste.
  if (url.href.split('#')[0] === window.location.href.split('#')[0]) {
    link.removeAttribute('href');
    return;
  }
  link.href = url.href;  // absolute, so it still works when copied elsewhere
  link.title = url.href;  // the real target, whatever the link text claims
  link.target = '_blank';
  link.rel = 'noopener noreferrer nofollow ugc';
}

function escapeHtml(str: string): string {
  return str.replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  } as Record<string, string>)[c]);
}

function formatBytes(bytes: number): string {
  if (bytes === 0) return '0 B';
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`;
}
