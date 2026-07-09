'use strict';

const _base = location.pathname.endsWith('/')
  ? location.pathname.slice(0, -1)
  : location.pathname.replace(/\/[^/]+$/, '');
const API = _base + '/api';

const form = document.getElementById('scanForm');
const urlInput = document.getElementById('urlInput');
const scanBtn = document.getElementById('scanBtn');
const progressWrap = document.getElementById('progressWrap');
const progressSteps = document.getElementById('progressSteps');
const reportBox = document.getElementById('reportBox');
const depthRow = document.getElementById('depthRow');
const hero = document.getElementById('hero');
const DEFAULT_TITLE = document.title;


// ---- depth selector ----

let scanDepth = 5;

document.querySelectorAll('.depth-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.depth-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    scanDepth = parseInt(btn.dataset.depth, 10);
  });
});

function isSinglePageUrl(url) {
  try {
    const u = new URL(url.startsWith('http') ? url : 'https://' + url);
    return u.pathname.replace(/\/$/, '') !== '';
  } catch { return false; }
}

urlInput.addEventListener('input', () => {
  if (depthRow) depthRow.style.display = isSinglePageUrl(urlInput.value.trim()) ? 'none' : 'flex';
});

// ---- load shareable report from hash ----

form.addEventListener('submit', (e) => {
  e.preventDefault();
  const url = urlInput.value.trim();
  if (!url) return;
  sessionStorage.setItem('lastUrl', url);
  startScan(url);
});

if (location.hash.startsWith('#r=')) {
  loadReport(location.hash.slice(3));
  history.replaceState(null, '', location.pathname);
}

document.addEventListener('click', function(e) {
  const btn = e.target.closest('.section-info-btn');
  if (btn) {
    const tip = btn.nextElementSibling;
    const isOpen = tip.style.display === 'block';
    document.querySelectorAll('.tech-tip').forEach(t => { t.style.display = 'none'; });
    if (!isOpen) tip.style.display = 'block';
  } else if (!e.target.closest('.tech-tip')) {
    document.querySelectorAll('.tech-tip').forEach(t => { t.style.display = 'none'; });
  }
});

// ---- progress UI ----

function showProgress() {
  progressWrap.style.display = 'block';
  progressSteps.innerHTML = '';
  reportBox.style.display = 'none';
  reportBox.innerHTML = '';
  hero.style.paddingBottom = '';
  document.title = DEFAULT_TITLE;
}

function addStep(message) {
  const prev = progressSteps.querySelector('.p-step.running');
  if (prev) {
    prev.className = 'p-step done';
    prev.querySelector('.p-icon').innerHTML = '&#10003;';
  }
  const div = document.createElement('div');
  div.className = 'p-step running';
  div.innerHTML = `<div class="p-icon"></div><span>${escHtml(message)}</span>`;
  progressSteps.appendChild(div);
}

function finalizeSteps() {
  const prev = progressSteps.querySelector('.p-step.running');
  if (prev) {
    prev.className = 'p-step done';
    prev.querySelector('.p-icon').innerHTML = '&#10003;';
  }
}

function hideProgress() {
  progressWrap.style.display = 'none';
  progressSteps.innerHTML = '';
}

function resetBtn() {
  scanBtn.disabled = false;
  scanBtn.textContent = 'Scan now';
}

// ---- scan ----

function startScan(url) {
  scanBtn.disabled = true;
  scanBtn.textContent = 'Scanning...';
  showProgress();

  const maxPages = isSinglePageUrl(url) ? 1 : (scanDepth - 1);
  const es = new EventSource(API + '/scan/stream?url=' + encodeURIComponent(url) + '&max_pages=' + maxPages);

  es.onmessage = (e) => {
    const data = JSON.parse(e.data);
    if (data.type === 'progress') {
      addStep(data.message);
    } else if (data.type === 'result') {
      es.close();
      finalizeSteps();
      if (data.report.report_id) {
        history.replaceState(null, '', '#r=' + data.report.report_id);
      }
      setTimeout(() => {
        const savedY = window.scrollY;
        hideProgress();
        renderReport(data.report);
        requestAnimationFrame(() => window.scrollTo(0, savedY));
      }, 300);
      resetBtn();
    } else if (data.type === 'error') {
      es.close();
      hideProgress();
      showError(data.message);
      resetBtn();
    }
  };

  es.onerror = () => {
    es.close();
    hideProgress();
    showError('Connection lost. Please try again.');
    resetBtn();
  };
}

async function loadReport(id) {
  showProgress();
  addStep('Loading report...');
  try {
    const res = await fetch(API + '/report/' + id);
    if (!res.ok) { hideProgress(); return; }
    const data = await res.json();
    if (data.url) {
      urlInput.value = data.url;
      if (depthRow) depthRow.style.display = isSinglePageUrl(data.url) ? 'none' : 'flex';
    }
    finalizeSteps();
    setTimeout(() => { hideProgress(); renderReport(data); }, 200);
  } catch (_) {
    hideProgress();
  }
}

// ---- score explanation ----

const SCORE_POINTS = {
  // robots (starts at 100, penalties subtract — show what protects the score)
  robots_present: 0,  // baseline, no additive pts shown
  // structured_data
  schema_present: 30,
  schema_high_value_types: 20,
  schema_required_props: 20,
  schema_entity_anchor: 20,
  schema_ids_unique: 10,
  schema_speakable: 10,
  schema_wordcount: 5,
  schema_author_consistent: 5,
  // citability
  cit_author_present: 8,
  cit_h1_present: 10,
  cit_hierarchy_valid: 10,
  cit_answer_first: 20,
  cit_answer_first_partial: 10,
  cit_question_headings: 10,
  cit_structured_content: 10,
  cit_word_count: 10,
  cit_word_count_ok: 5,
  cit_meta_description: 10,
  cit_og_image: 8,
  cit_img_alt_good: 8,
  cit_img_alt_partial: 4,
  cit_passage_length: 10,
  cit_passage_length_partial: 5,
  cit_video_present: 5,
  cit_fresh_content: 10,
  // sitemap
  sitemap_present: 30,
  sitemap_in_robots: 10,
  sitemap_url_count: 10,
  sitemap_fresh: 20,
  sitemap_ok_date: 10,
  sitemap_urls_healthy: 30,
  sitemap_indexnow: 10,
  sitemap_bing_verified: 5,
  sitemap_llms_txt: 10,
  sitemap_llms_txt_sparse: 3,
  robots_ai_txt_present: 5,
  robots_ai_txt_sparse: 2,
  // technical
  tech_https: 10,
  tech_indexable: 40,
  tech_indexable_default: 40,
  tech_no_csr: 25,
  tech_ssr_framework: 25,
  tech_canonical: 15,
  tech_viewport: 10,
  tech_max_snippet_unlimited: 5,
};

const SECTION_DESCS = {
  robots: 'Starts at 100. Each AI bot blocked in robots.txt costs 8 pts; each WAF block found by live testing costs 15 pts. A missing robots.txt costs 10 pts.',
  structured_data: 'Additive, 0 to 100. Points are awarded for schema presence (+30), high-value types like Article or Organization (+20), complete required properties (+20), an entity anchor (+20), and extras like unique @ids and SpeakableSpec.',
  citability: 'Additive, 0 to 100. Points for heading structure, answer-first writing, question headings, lists and tables, word count, meta description, OG tags, image alt text, passage length, authorship, and content freshness.',
  sitemap: 'Additive, 0 to 100. Points for sitemap presence (+30), declaration in robots.txt (+10), URL count (+10), lastmod freshness (+20), healthy URLs (+30), IndexNow (+10), Bing verification (+5), and llms.txt (+10).',
  technical: 'Additive, 0 to 100. Points for HTTPS (+10), indexable page (+40), no client-side rendering (+25), canonical tag (+15), and viewport meta (+10). Penalties for noindex, nosnippet, CSR empty root, and paywall detection.',
};

function buildScoreExplanation(key, sec) {
  const desc = SECTION_DESCS[key] || '';
  let findings = [];
  let isAvg = false;
  let pageCount = 0;

  if (sec.pages && sec.pages.length > 0) {
    findings = sec.pages[0].findings || [];
    isAvg = sec.pages.length > 1;
    pageCount = sec.pages.length;
  } else {
    findings = sec.findings || [];
  }

  const earned = [], missed = [];
  for (const f of findings) {
    const pts = SCORE_POINTS[f.id];
    if (!pts) continue;
    const label = f.message.replace(/\.$/, '');
    if (f.passed) earned.push({ pts, label });
    else missed.push({ pts, label });
  }

  let html = `<p class="se-desc">${escHtml(desc)}</p>`;

  if (earned.length) {
    const rows = earned.map(e =>
      `<div class="se-item"><span class="se-pill se-earn">+${e.pts}</span>${escHtml(e.label)}</div>`
    ).join('');
    html += `<div class="se-section"><div class="se-head">Points earned</div><div class="se-row">${rows}</div></div>`;
  }
  if (missed.length) {
    const rows = missed.map(e =>
      `<div class="se-item"><span class="se-pill se-miss">+${e.pts}</span>${escHtml(e.label)}</div>`
    ).join('');
    html += `<div class="se-section"><div class="se-head">Points available to earn</div><div class="se-row">${rows}</div></div>`;
  }
  if (isAvg) {
    html += `<p class="se-note">Score is averaged across ${pageCount} pages. Breakdown above is for the homepage.</p>`;
  }
  return html;
}

function toggleExplain(e, key) {
  e.stopPropagation();
  const section = document.getElementById('section-' + key);
  if (section) section.classList.toggle('explain-open');
}

// ---- fix snippets ----

const FIX_SNIPPETS = {
  schema_absent: `<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Organization",
  "@id": "https://yoursite.com/#org",
  "name": "Your Site Name",
  "url": "https://yoursite.com"
}
<\/script>`,
  schema_no_entity: `<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Organization",
  "@id": "https://yoursite.com/#org",
  "name": "Your Site Name",
  "url": "https://yoursite.com",
  "sameAs": ["https://linkedin.com/company/yoursite"]
}
<\/script>`,
  cit_h1_missing: `<!-- One H1 per page, as the first visible heading -->
<h1>Your Page Title</h1>`,
  tech_no_canonical: `<!-- Add to <head> -->
<link rel="canonical" href="https://yoursite.com/this-page/">`,
  cit_no_meta_description: `<!-- Add to <head> (aim for 150-160 characters) -->
<meta name="description" content="A direct answer to what this page is about, in one or two sentences.">`,
  sitemap_missing: `1. Create sitemap.xml and upload it to /sitemap.xml
2. Add to /robots.txt:

Sitemap: https://yoursite.com/sitemap.xml`,
  sitemap_no_indexnow: `1. Create a key file at https://yoursite.com/YOUR_KEY.txt
   containing just the key string

2. Add to <head>:
<meta name="indexnow-key" content="YOUR_KEY">

3. After publishing, submit the URL:
https://api.indexnow.org/indexnow?url=PAGE_URL&key=YOUR_KEY`,
  tech_csr_detected: `Your content loads via JavaScript. AI crawlers see an empty page.

Options:
- Next.js: use Pages Router with getServerSideProps or getStaticProps
- Nuxt: ensure universal (SSR) mode is on
- Any framework: enable static site generation (SSG)
- Quick fix: add key content inside a <noscript> tag`,
  robots_no_ai_txt: `Create /ai.txt at your domain root:

User-agent: *
Allow: /
Training: allowed
Search: allowed
Citation: allowed
Contact: you@yoursite.com`,
  sitemap_no_llms_txt: `Create /llms.txt at your domain root:

# Your Site Name
> One sentence about your site.

## Key Pages
- [Homepage](https://yoursite.com/): What it covers
- [About](https://yoursite.com/about/): ...`,
  tech_paywall: `Options for AI citability with a paywall:

1. Serve an open excerpt (200+ words) before the gate
2. Add full content to structured data even if the UI restricts it
3. Allow known AI crawler user-agents through (check-first strategy)
4. Create a public summary page that AI can index and cite`,
  sitemap_stale: `Update <lastmod> values whenever you publish content.

Most CMS plugins handle this automatically:
- WordPress: Yoast SEO or Rank Math
- Shopify: sitemap auto-updates
- Static sites: set lastmod in your sitemap generator config`,
  tech_nosnippet: `Remove nosnippet from your robots meta tag:

<!-- Change this: -->
<meta name="robots" content="nosnippet">

<!-- To this (or remove the tag entirely): -->
<meta name="robots" content="max-snippet:-1">`,
  tech_no_https: `Contact your host to enable HTTPS and install an SSL certificate.
Most hosts offer free certificates via Let's Encrypt.
After enabling, set up a 301 redirect from http:// to https://.`,
};

const JS_RENDER_IDS = new Set([
  'cit_h1_missing',
  'cit_hierarchy_invalid',
  'cit_answer_first_low',
  'cit_thin_content',
  'cit_no_structured_content',
]);

function jsRenderNoteHtml(affectedPages, pageJsMap) {
  let framework = null;
  let anyGap = false;
  let confident = false;
  for (const url of affectedPages) {
    const info = pageJsMap[url];
    if (info) {
      if (info.js_gap) anyGap = true;
      if (info.js_framework) framework = info.js_framework;
      if (info.js_confident) confident = true;
    }
  }

  if (!anyGap && !framework) {
    return '';
  }

  const frameworkLabel = (framework && framework !== 'an undetected framework')
    ? `This site uses <strong>${escHtml(framework)}</strong>.`
    : confident
      ? 'This page appears to use client-side rendering.'
      : 'This page may use client-side rendering (undetected framework suspected).';

  return `<div class="js-render-note">
    &#9432; ${frameworkLabel}
    <span class="js-can">Can see rendered content:</span> Google AI Overviews, Gemini (Googlebot renders JS).
    <span class="js-cannot">Cannot see rendered content:</span> ChatGPT (GPTBot), Claude (ClaudeBot), Perplexity (PerplexityBot) fetch raw HTML only.
  </div>`;
}

function fixSnippetHtml(findingId, scannedUrl) {
  let code = FIX_SNIPPETS[findingId];
  if (!code) return '';
  if (scannedUrl) {
    try {
      const host = new URL(scannedUrl).hostname;
      code = code.replace(/yoursite\.com/g, host);
    } catch (_) {}
  }
  return `<details class="fix-details">
    <summary class="fix-summary">How to fix</summary>
    <code class="fix-code">${escHtml(code)}</code>
  </details>`;
}

// ---- share link ----

function copyShareLink() {
  navigator.clipboard.writeText(window.location.href).then(() => {
    document.querySelectorAll('.diff-share-btn').forEach(btn => {
      btn.textContent = 'Copied!';
      setTimeout(() => { btn.textContent = 'Copy link'; }, 2000);
    });
  }).catch(() => {
    prompt('Copy this link:', window.location.href);
  });
}

// ---- report rendering ----

function showError(msg) {
  reportBox.innerHTML = '<div class="error-box">' + escHtml(msg) + '</div>';
  reportBox.style.display = 'block';
}

function renderReport(report) {
  reportBox.style.display = 'block';
  hero.style.paddingBottom = '16px';
  if (report.url) {
    try { document.title = new URL(report.url).hostname + ' - AI Readiness Scanner'; }
    catch (_) { document.title = report.url + ' - AI Readiness Scanner'; }
  }
  const grade = report.grade || 'F';
  const score = report.overall_score ?? 0;
  const scannedAt = report.scanned_at ? new Date(report.scanned_at).toLocaleString() : '';
  const pagesNote = report.pages_scanned > 1 ? ` · ${report.pages_scanned} pages` : '';
  const secs = report.sections || {};

  // Donut ring SVG
  const r = 45, circ = +(2 * Math.PI * r).toFixed(2);
  const dash = +((score / 100) * circ).toFixed(2);
  const ringColor = scoreColor(score);
  const donutSvg = `<svg width="120" height="120" viewBox="0 0 120 120" role="img" aria-label="Score ${score} out of 100">
    <circle cx="60" cy="60" r="${r}" fill="none" stroke="#e5e7eb" stroke-width="8"/>
    <circle cx="60" cy="60" r="${r}" fill="none" stroke="${ringColor}" stroke-width="8"
      stroke-dasharray="${dash} ${circ}" stroke-linecap="round"
      transform="rotate(-90 60 60)"/>
    <text x="60" y="57" text-anchor="middle" dominant-baseline="middle"
      font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="24" font-weight="700" fill="#111827">${score}</text>
    <text x="60" y="75" text-anchor="middle" dominant-baseline="middle"
      font-family="-apple-system,BlinkMacSystemFont,sans-serif" font-size="10" fill="#9ca3af">/100</text>
  </svg>`;

  // Module score cards
  const modules = [
    { key: 'robots', label: 'AI Bot Access' },
    { key: 'structured_data', label: 'Structured Data' },
    { key: 'citability', label: 'Citability' },
    { key: 'sitemap', label: 'Sitemap' },
    { key: 'technical', label: 'Technical' },
  ];
  const catCardsHtml = modules.map(m => {
    const s = secs[m.key];
    if (!s) return '';
    const ms = s.score ?? 0;
    const mc = scoreColor(ms), mbg = gradeBgColor(ms), mg = gradeFromScore(ms);
    const techInfo = m.key === 'technical'
      ? `<span class="tech-tip-wrap"><button class="section-info-btn" style="font-size:.75rem" aria-label="What is Technical Access?">ⓘ</button><span class="tech-tip">Checks whether AI can actually read your content once inside: no noindex directives, no client-side-only rendering, no nosnippet meta tags (which block AI from quoting your content).</span></span>`
      : '';
    return `<div class="cat-card">
      <div class="cat-name">${escHtml(s.title || m.label)}</div>
      <div style="display:flex;align-items:center;gap:4px"><div class="cat-num" style="color:${mc}">${ms}</div>${techInfo}</div>
      <span class="cat-grade" style="background:${mbg};color:${mc}">Grade ${mg}</span>
    </div>`;
  }).join('');

  // Priority issues: deduped by finding id, affected pages tracked per entry
  const sevRank = { critical: 0, high: 1, warning: 2, info: 3 };
  const seenKeys = new Set();
  const allFailures = [];
  for (const [secKey, sec] of Object.entries(secs)) {
    const cat = sec.title || secKey;
    if (sec.pages && sec.pages.length > 0) {
      const byId = new Map();
      for (const pg of sec.pages) {
        for (const f of (pg.findings || [])) {
          if (f.passed) continue;
          if (!byId.has(f.id)) byId.set(f.id, { f, cat, affectedPages: [] });
          byId.get(f.id).affectedPages.push(pg.url);
        }
      }
      for (const [id, entry] of byId) {
        const k = `${secKey}|${id}`;
        if (seenKeys.has(k)) continue;
        seenKeys.add(k);
        allFailures.push(entry);
      }
    } else if (secKey === 'robots') {
      const blockedSearch = [], blockedTraining = [];
      for (const f of (sec.findings || [])) {
        if (f.passed) continue;
        if (f.bot && f.robots_status === 'blocked') {
          if (f.severity === 'critical') blockedSearch.push(f.bot);
          else blockedTraining.push(f.bot);
        } else {
          const k = `${secKey}|${f.id}`;
          if (!seenKeys.has(k)) { seenKeys.add(k); allFailures.push({ f, cat, affectedPages: [] }); }
        }
      }
      if (blockedSearch.length) {
        allFailures.push({ f: {
          id: 'robots_search_rollup', severity: 'critical', passed: false,
          message: `${blockedSearch.length} search bot${blockedSearch.length !== 1 ? 's' : ''} blocked (${blockedSearch.join(', ')}). These pages will not appear in their live AI search results.`,
        }, cat, affectedPages: [] });
      }
      if (blockedTraining.length) {
        allFailures.push({ f: {
          id: 'robots_training_rollup', severity: 'high', passed: false,
          message: `${blockedTraining.length} training bot${blockedTraining.length !== 1 ? 's' : ''} blocked (${blockedTraining.join(', ')}). These bots cannot update their training data from this site.`,
        }, cat, affectedPages: [] });
      }
    } else {
      for (const f of (sec.findings || [])) {
        if (f.passed) continue;
        const k = `${secKey}|${f.id}`;
        if (seenKeys.has(k)) continue;
        seenKeys.add(k);
        allFailures.push({ f, cat, affectedPages: [] });
      }
    }
  }
  allFailures.sort((a, b) => (sevRank[a.f.severity] ?? 4) - (sevRank[b.f.severity] ?? 4));

  // Build url -> {js_framework, js_gap} from citability pages for JS rendering notes
  const pageJsMap = {};
  const citPages = (secs.citability && secs.citability.pages) || [];
  for (const pg of citPages) {
    if (pg.js_framework !== undefined || pg.js_gap !== undefined) {
      pageJsMap[pg.url] = {
        js_framework: pg.js_framework || null,
        js_gap: !!pg.js_gap,
        js_confident: !!pg.js_confident,
      };
    }
  }

  const issueGroups = { critical: [], high: [], warning: [], info: [] };
  for (const item of allFailures) {
    (issueGroups[item.f.severity] || issueGroups.info).push(item);
  }
  const SEV_GROUPS = [
    { key: 'critical', label: 'Critical', color: '#dc2626' },
    { key: 'high',     label: 'High',     color: '#ea580c' },
    { key: 'warning',  label: 'Medium',   color: '#d97706' },
    { key: 'info',     label: 'Low',      color: '#6b7280' },
  ];
  const issuesHtml = allFailures.length === 0
    ? '<div class="report-card"><div class="all-pass-msg">&#10003; All checks passed.</div></div>'
    : SEV_GROUPS.map(({ key, label, color }) => {
        const items = issueGroups[key];
        const rows = items.map(({ f, cat, affectedPages }) => {
          const chipsHtml = affectedPages.length
            ? `<div class="finding-pages">${affectedPages.map(u => `<a class="affect-chip" href="${escHtml(u)}" target="_blank" rel="noopener">${escHtml(displayUrl(u))}</a>`).join('')}</div>`
            : '';
          return `<div class="issue-row">
            <div class="issue-dot issue-dot-${f.severity || 'info'}"></div>
            <div class="issue-body">
              <div class="issue-msg"><span class="issue-cat-prefix">${escHtml(cat)}</span>${escHtml(f.message)}</div>
              ${chipsHtml}
              ${JS_RENDER_IDS.has(f.id) ? jsRenderNoteHtml(affectedPages, pageJsMap) : ''}
              ${fixSnippetHtml(f.id, report.url)}
            </div>
          </div>`;
        }).join('');
        return `<div class="report-card">
          <div class="impact-group-header" style="color:${color}">${label}</div>
          ${items.length ? rows : '<div class="impact-none">None</div>'}
        </div>`;
      }).join('');

  // Pages scanned note
  const sitemapFindings = (secs.sitemap && secs.sitemap.findings) || [];
  const noSitemap = !isSinglePageUrl(report.url || '') && sitemapFindings.some(f => f.id === 'sitemap_missing');
  const anyPageSec = secs.structured_data || secs.citability;
  const scannedPages = (anyPageSec && anyPageSec.pages) ? anyPageSec.pages : [];
  let pagesNoteHtml = '';
  if (scannedPages.length > 1) {
    const chips = scannedPages
      .map(p => `<span class="scanned-chip">${escHtml(displayUrl(p.url))}</span>`)
      .join('');
    const pagesWhy = noSitemap
      ? 'No sitemap found — pages sampled from homepage links. Add a sitemap for better coverage.'
      : 'Sampled from your sitemap: newest, oldest, and middle pages for larger sites; newest-first for small sites. Paste a specific URL above to inspect any page directly.';
    pagesNoteHtml = `<div class="pages-scanned-note">
      <span class="psn-label">Pages scanned:</span> ${chips}
      <span class="psn-why">${pagesWhy}</span>
    </div>`;
  }

  // Diff banner (re-scan comparison)
  let diffHtml = '';
  if (report.diff) {
    const d = report.diff;
    const delta = d.score_delta || 0;
    const prevDate = d.previous_scanned_at ? new Date(d.previous_scanned_at).toLocaleDateString() : 'last scan';
    const deltaStr = delta > 0 ? `+${delta} pts` : delta < 0 ? `${delta} pts` : 'No change';
    const deltaColor = delta > 0 ? '#16a34a' : delta < 0 ? '#dc2626' : '#6b7280';
    const parts = [];
    if (d.fixed_issue_count) parts.push(`${d.fixed_issue_count} issue${d.fixed_issue_count !== 1 ? 's' : ''} fixed`);
    if (d.new_issue_count) parts.push(`${d.new_issue_count} new issue${d.new_issue_count !== 1 ? 's' : ''}`);
    diffHtml = `<div class="diff-banner">
      <span class="diff-score" style="color:${deltaColor}">${escHtml(deltaStr)}</span>
      <span class="diff-meta">vs ${escHtml(prevDate)}${parts.length ? ' &middot; ' + escHtml(parts.join(', ')) : ''}</span>
      <button class="diff-share-btn" onclick="copyShareLink()">Copy link</button>
    </div>`;
  } else {
    diffHtml = `<div class="diff-banner">
      <span class="diff-meta" style="color:#9ca3af">First scan for this URL</span>
      <button class="diff-share-btn" onclick="copyShareLink()">Copy link</button>
    </div>`;
  }

  const overallBg = gradeBgColor(score);
  const overallFg = scoreColor(score);

  const noSitemapBanner = noSitemap
    ? `<div class="coverage-notice">No sitemap found. ${scannedPages.length > 1 ? 'Pages sampled from homepage links.' : 'This analysis covers the homepage only.'}</div>`
    : '';

  let html = `
  ${noSitemapBanner}
  ${diffHtml}
  <div class="report-card score-overview-card">
    <div class="score-col">
      ${donutSvg}
      <div class="overall-grade-label">Overall Score</div>
      <span class="overall-grade-badge" style="background:${overallBg};color:${overallFg}">Grade ${escHtml(grade)}</span>
      <div class="scan-meta">${escHtml(report.url || '')} &middot; ${escHtml(scannedAt)}${escHtml(pagesNote)}</div>
    </div>
    <div class="cat-cards-row">${catCardsHtml}</div>
  </div>
  ${pagesNoteHtml}
  <div class="issues-header-row"><h3 class="issues-heading">Priority Issues</h3></div>
  ${issuesHtml}`;

  for (const key of ['robots', 'structured_data', 'citability', 'sitemap', 'technical']) {
    const sec = secs[key];
    if (sec) html += renderSection(key, sec);
  }

  html += `
  <div class="report-card cta-card">
    <h3>Want weekly monitoring + email alerts?</h3>
    <p>Get notified when your score drops, a bot gets blocked, or your sitemap breaks. Coming soon.</p>
    <a class="cta-btn" href="mailto:mjopolko@gmail.com?subject=AI+Readiness+monitoring+waitlist">Join the waitlist</a>
  </div>`;

  reportBox.innerHTML = html;

  reportBox.querySelectorAll('.section-header').forEach(h => {
    h.addEventListener('click', () => h.parentElement.classList.toggle('open'));
  });


  reportBox.querySelectorAll('.section').forEach(sec => {
    if (sec.querySelector('.icon-fail-critical, .icon-fail-high, .icon-fail-warning')) {
      sec.classList.add('open');
    }
  });
}

function renderSection(key, sec) {
  const score = sec.score ?? 0;
  const barColor = scoreColor(score);

  let bodyHtml = '';

  if (key === 'robots') {
    const botFindings = (sec.findings || []).filter(f => f.bot);
    if (botFindings.length) {
      bodyHtml += `
      <table class="bot-table">
        <thead><tr><th>Bot</th><th>robots.txt</th></tr></thead>
        <tbody>${botFindings.map(f => `
          <tr>
            <td>${escHtml(f.bot)}</td>
            <td class="status-${f.robots_status}">${f.robots_status}</td>
          </tr>`).join('')}
        </tbody>
      </table>`;
    }
    const others = (sec.findings || []).filter(f => !f.bot);
    bodyHtml += renderFindingsList(others) + passTally(others);

  } else if (sec.pages && sec.pages.length > 0) {
    bodyHtml = renderPageGroups(key, sec.pages);

  } else {
    const findings = sec.findings || [];
    bodyHtml = renderFindingsList(findings) + passTally(findings);
  }

  const explainHtml = buildScoreExplanation(key, sec);
  return `
  <div class="section" id="section-${key}">
    <div class="section-header" title="Expand to see passing and failing checks">
      <span class="section-title">${escHtml(sec.title)}</span>
      <div class="section-score">
        <div class="score-bar-wrap"><div class="score-bar" style="width:${score}%;background:${barColor}"></div></div>
        <span class="score-num" style="color:${barColor}">${score}</span>
        <button class="info-btn" title="Why this score? See the point breakdown" onclick="toggleExplain(event,'${key}')">ⓘ</button>
        <span class="chevron" title="Expand to see passing and failing checks">&#9660;</span>
      </div>
    </div>
    <div class="score-explain">${explainHtml}</div>
    <div class="findings">${bodyHtml || '<div style="color:#718096;font-size:.85rem;padding:8px 0">All checks passed.</div>'}</div>
  </div>`;
}

function renderPageGroups(secKey, pages) {
  if (!pages || !pages.length) return '';

  const scoreRow = pages.map(page => {
    const c = scoreColor(page.score);
    return `<span class="ps-item"><a class="ps-label" href="${escHtml(page.url)}" target="_blank" rel="noopener">${escHtml(displayUrl(page.url))}</a><span class="ps-score" style="color:${c}">${page.score}</span></span>`;
  }).join('');

  const passById = new Map();
  const failById = new Map();
  for (const page of pages) {
    for (const f of (page.findings || [])) {
      if (f.passed && !passById.has(f.id)) passById.set(f.id, f);
      if (!f.passed && !failById.has(f.id)) failById.set(f.id, f);
    }
  }
  const passes = [...passById.values()];
  const failures = [...failById.values()];

  let html = `<div class="page-scores">${scoreRow}</div>`;

  if (failures.length) {
    html += failures.map(failItem).join('');
  }

  if (passes.length) {
    const items = passes.map(f => `
      <div class="pass-item">
        <div class="finding-icon icon-pass">&#10003;</div>
        <div class="finding-msg">${escHtml(f.message)}</div>
      </div>`).join('');
    html += `
    <details class="pass-tally">
      <summary>&#10003; ${passes.length} check${passes.length !== 1 ? 's' : ''} passed</summary>
      <div class="pass-items">${items}</div>
    </details>`;
  }

  // Citation passage preview (citability section only)
  if (secKey === 'citability') {
    const allPassages = [];
    for (const page of pages) {
      for (const p of (page.citation_passages || [])) {
        allPassages.push({ ...p, pageUrl: page.url });
      }
    }
    if (allPassages.length) {
      allPassages.sort((a, b) => Math.abs(150 - a.word_count) - Math.abs(150 - b.word_count));
      const top = allPassages.slice(0, 3);
      const items = top.map(p => `
        <div class="passage-item">
          <div class="passage-src">${escHtml(displayUrl(p.pageUrl))}</div>
          <div class="passage-text">${escHtml(p.text)}</div>
          <div class="passage-wc">${p.word_count} words</div>
        </div>`).join('');
      html += `
      <details class="passage-details">
        <summary class="passage-summary">Most citable passages (${top.length})</summary>
        <div class="passage-list">${items}</div>
      </details>`;
    }
  }

  return html;
}

function scoreColor(n) {
  return n >= 75 ? '#16a34a' : n >= 50 ? '#d97706' : '#dc2626';
}

function gradeBgColor(n) {
  return n >= 75 ? '#dcfce7' : n >= 50 ? '#fef9c3' : '#fee2e2';
}

function gradeFromScore(n) {
  if (n >= 90) return 'A';
  if (n >= 75) return 'B';
  if (n >= 60) return 'C';
  if (n >= 45) return 'D';
  return 'F';
}

function failItem(f) {
  const sev = f.severity || 'warning';
  const iconClass = `icon-fail-${sev === 'critical' || sev === 'high' || sev === 'warning' ? sev : 'info'}`;
  const symbol = sev === 'critical' ? '&#10005;' : '!';
  return `<div class="pass-item">
    <div class="finding-icon ${iconClass}">${symbol}</div>
    <div class="finding-msg">${escHtml(f.message)}</div>
  </div>`;
}

function renderFindingsList(findings) {
  const failures = (findings || []).filter(f => !f.passed);
  if (!failures.length) return '';
  const sevRankLocal = { critical: 0, high: 1, warning: 2, info: 3 };
  failures.sort((a, b) => (sevRankLocal[a.severity] ?? 4) - (sevRankLocal[b.severity] ?? 4));
  return `<details class="fail-tally" open>
    <summary class="fail-summary">&#10007; ${failures.length} check${failures.length !== 1 ? 's' : ''} failed</summary>
    <div class="fail-items">${failures.map(failItem).join('')}</div>
  </details>`;
}

function passTally(findings) {
  const passing = (findings || []).filter(f => f.passed);
  if (!passing.length) return '';
  const items = passing.map(f => `
    <div class="pass-item">
      <div class="finding-icon icon-pass">&#10003;</div>
      <div class="finding-msg">${escHtml(f.message)}</div>
    </div>`).join('');
  return `
  <details class="pass-tally">
    <summary>&#10003; ${passing.length} check${passing.length !== 1 ? 's' : ''} passed</summary>
    <div class="pass-items">${items}</div>
  </details>`;
}

function displayUrl(url) {
  return (url || '').replace(/^https?:\/\//, '');
}


function escHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}
