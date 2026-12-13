// tutor_v2 プレイグラウンドの画面（ビルドなし・素の JS）。
// 画面は何も計算しない。応答（turn 契約）を描画し、要求を送るだけ。
"use strict";

const SAMPLES = [
  "固有値って何ですか",
  "1 2 3 / 2 5 3 / 1 0 8 の行列式を教えて",
  "行列の積って順番関係ないよね？",
  "逆行列を求めて",
  "$\\begin{pmatrix}1&1\\\\4&1\\end{pmatrix}$ の固有値と固有ベクトル",
  "なぜ det(A−λE)=0 を解くの？",
  "x+y=1, 2x+2y=3 を解いて",
];
const OP_JA = {
  det: "行列式", inverse: "逆行列", rank: "階数", solve: "連立方程式を解く（拡大係数行列）",
  eigen: "固有値・固有ベクトル", diagonalize: "対角化",
};
const KIND_JA = {
  answer: "回答", clarify: "聞き返し", confirm_matrix: "行列の確認", request_input: "入力の依頼",
  check_result: "判定", short: "短答", error: "エラー",
};
const STEPS_FOLD = 5;

const $ = (id) => document.getElementById(id);
const el = (tag, cls, html) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (html != null) e.innerHTML = html;
  return e;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ------------------------------------------------------------ 数式と Markdown

const MATH_RE = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$[^$\n]+?\$)/g;

function katexHtml(tex, display) {
  if (!window.katex) return esc(display ? `$$${tex}$$` : `$${tex}$`);
  // 教科書の原文にある \unicode{x1D569}（𝕩）などは KaTeX に無いので、その文字にして表示する（原文の文字は変えない）
  tex = tex.replace(/\\unicode\s*\{\s*x([0-9A-Fa-f]{2,6})\s*\}/g, (_m, h) => `\\text{${String.fromCodePoint(parseInt(h, 16))}}`);
  // LMS（MathJax）では描ける書き方を、KaTeX でも描けるようにする（画面の確認で赤い生の式になっていた：eqnarray・&emsp;・$ の中の align）
  tex = tex.replace(/\\begin\{eqnarray\*?\}/g, "\\begin{array}{rcl}").replace(/\\end\{eqnarray\*?\}/g, "\\end{array}")
    .replace(/\\begin\{align\*?\}/g, "\\begin{aligned}").replace(/\\end\{align\*?\}/g, "\\end{aligned}")
    .replace(/&emsp;|&ensp;|&nbsp;/g, "\\quad ");
  try {
    return window.katex.renderToString(tex, { displayMode: display, throwOnError: false, strict: "ignore", trust: false });
  } catch (e) {
    return `<code>${esc(tex)}</code>`;
  }
}

function splitMath(src) {
  const parts = [];
  const text = String(src ?? "").replace(MATH_RE, (m) => {
    let tex, display;
    if (m.startsWith("$$")) { tex = m.slice(2, -2); display = true; }
    else if (m.startsWith("\\[")) { tex = m.slice(2, -2); display = true; }
    else if (m.startsWith("\\(")) { tex = m.slice(2, -2); display = false; }
    else { tex = m.slice(1, -1); display = false; }
    // 引用（> で始まる行）の中の複数行の式：Markdown より先に式を抜き出すので、行頭の > が式に残る（LMS では残らない）
    tex = tex.replace(/\n[ \t]*>[ \t]?/g, "\n");
    parts.push(katexHtml(tex.trim(), display));
    return `KXPH${parts.length - 1}XK`;
  });
  return { text, parts };
}

function restoreMath(html, parts) {
  return html.replace(/KXPH(\d+)XK/g, (_, i) => parts[Number(i)] ?? "");
}

// 段落・リストつきの Markdown（本文）
function renderMd(src) {
  const { text, parts } = splitMath(src);
  let html;
  if (window.marked) html = window.marked.parse(text, { breaks: true, gfm: true });
  else html = `<p>${esc(text).replace(/\n/g, "<br>")}</p>`;
  return restoreMath(html, parts);
}

// 1 行の Markdown（ボタンのラベルなど）
function renderInline(src) {
  const { text, parts } = splitMath(src);
  const html = window.marked ? window.marked.parseInline(text) : esc(text);
  return restoreMath(html, parts);
}

// ------------------------------------------------------------ セッション

// ------------------------------------------------------------ 図の設定（このブラウザだけに保存）

const figPrefs = (() => {
  const load = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } };
  return {
    inline: load("pg_inline_figs", true),
    source: load("pg_source_figs", true),
    hidden: new Set(load("pg_hidden_figs", [])),
    save() {
      try {
        localStorage.setItem("pg_inline_figs", JSON.stringify(this.inline));
        localStorage.setItem("pg_source_figs", JSON.stringify(this.source));
        localStorage.setItem("pg_hidden_figs", JSON.stringify([...this.hidden]));
      } catch (e) { /* 無視 */ }
      updateFigPrefsUi();
    },
  };
})();

function updateFigPrefsUi() {
  const a = $("pref-inline-figs"), b = $("pref-source-figs"), u = $("unhide-figs");
  if (a) a.checked = figPrefs.inline;
  if (b) b.checked = figPrefs.source;
  if (u) { u.hidden = figPrefs.hidden.size === 0; $("hidden-count").textContent = String(figPrefs.hidden.size); }
}

function figSrc(path) {
  return `/api/book-images/${encodeURI(String(path).replace(/^images\//, ""))}`;
}

// 図1枚（説明文と「この図はいらない」ボタンつき）
function figureEl(f, where) {
  const fig = el("figure", "tfig");
  fig.dataset.fig = f.id;
  const img = document.createElement("img");
  img.src = figSrc(f.src || f.path);
  img.alt = f.caption || "教科書の図";
  img.loading = "lazy";
  fig.appendChild(img);
  const cap = el("figcaption", "", `${esc(f.caption || "")}${where ? `<span class="tfig-where">（教科書${where.startsWith("「") ? "" : " "}${esc(where)}）</span>` : ""}`);
  const hide = el("button", "tfig-hide", "この図はいらない");
  hide.type = "button";
  hide.title = "この図を今後は出しません（サイドバーで元に戻せます）";
  hide.onclick = () => hideFigures(f.id, f.caption);
  cap.appendChild(hide);
  fig.appendChild(cap);
  return fig;
}

// テンプレート図（システムが描いた図。id は T1, T2…）。隠すときは種類ごと（例 "T:eigen"）
const isTemplateFig = (f) => !!f && (f.kind === "template" || /^T\d+$/.test(String(f.id || "")));
const tplKey = (f) => `T:${f.template || f.id}`;
const figHidden = (f) => figPrefs.hidden.has(isTemplateFig(f) ? tplKey(f) : f.id);

function hideFigures(key, caption) {
  figPrefs.hidden.add(key);
  figPrefs.save();
  document.querySelectorAll("figure.tfig").forEach((x) => {
    if (x.dataset.fig !== key) return;
    if (x._figDestroy) x._figDestroy();
    x.replaceWith(el("div", "tfig-hidden", `図を隠しました（${esc(caption || key)}）`));
  });
}

// テンプレート図1枚：動く図の部品を、はじめから「要点の1コマ」（静止）で出す。
// 動かすのは部品の「▶ 動かして見る」。静止図と動く図を別の絵にしない（部品が使えないときだけ svg の静止図）
function templateFigureEl(f) {
  const key = tplKey(f);
  const fig = el("figure", "tfig tfig-template");
  fig.dataset.fig = key;
  fig.dataset.tpl = f.template || "";
  const look = el("div", "tfig-look", `<b>見るポイント：</b>${esc(f.look || "")}`);
  look.hidden = !f.look;
  const stage = el("div", "tfig-stage");
  const showStatic = () => { stage.innerHTML = f.svg || ""; };
  fig.append(look, stage);
  // 「わかること」と図の説明文は出さない（本文の図の直後の文と重なり、読む量が増えるだけ）。説明文は読み上げ用に残す
  stage.setAttribute("aria-label", f.caption || "");

  const cap = el("figcaption", "", f.where ? `<span class="tfig-where">${esc(f.where)}</span>` : "");
  const hide = el("button", "tfig-hide", "この図はいらない");
  hide.type = "button";
  hide.title = "この種類の図を今後は出しません（サイドバーで元に戻せます）";
  hide.onclick = () => hideFigures(key, f.caption || f.template);
  cap.appendChild(hide);
  fig.appendChild(cap);

  const mount = window.figanim && window.figanim.mounters[f.template];
  let inst = null;
  if (f.anim && mount && f.data) {
    const box = el("div", "tfig-anim");
    stage.appendChild(box);
    try {
      inst = mount(box, f.data);
      fig.classList.add("animating");
    } catch (e) {
      console.warn("動く図を作れませんでした（静止図を出します）", f.id, e);
      inst = null;
      showStatic();
    }
  } else {
    showStatic();
  }
  fig._figDestroy = () => { if (inst) { inst.destroy(); inst = null; } };
  return fig;
}

function anyFigureEl(f) {
  return isTemplateFig(f) ? templateFigureEl(f) : figureEl(f, f.where);
}

// 本文の [[fig:F28]] / [[fig:T1]] を図にする（隠した図は出さない）
const FIG_TOKEN = /\[\[\s*fig\s*:\s*(F\d{2,3}|T\d+)\s*\]\]/g;
function renderAnswerMd(md, figs) {
  const byId = Object.fromEntries((figs || []).map((f) => [f.id, f]));
  const src = String(md).replace(FIG_TOKEN, (_m, id) => (byId[id] && !figHidden(byId[id]) ? `\n\n<div data-figslot="${id}"></div>\n\n` : ""));
  const box = el("div", "md", renderMd(src));
  box.querySelectorAll("[data-figslot]").forEach((slot) => {
    slot.replaceWith(anyFigureEl(byId[slot.dataset.figslot]));
  });
  return box;
}

// 本文に印のないテンプレート図（計算の回答で、手順のあとに出す）
function untokenedTemplateFigs(md, figs) {
  const used = new Set([...String(md).matchAll(FIG_TOKEN)].map((m) => m[1]));
  return (figs || []).filter((f) => isTemplateFig(f) && !used.has(f.id) && !figHidden(f));
}

function renderExtraFigs(figs) {
  const box = el("div", "tfig-after");
  for (const f of figs) box.appendChild(templateFigureEl(f));
  return box;
}

function newSessionId() {
  return "pg-" + Math.random().toString(36).slice(2, 10);
}
let sessionId = (() => {
  try {
    const s = sessionStorage.getItem("pg_session");
    if (s) return s;
    const n = newSessionId();
    sessionStorage.setItem("pg_session", n);
    return n;
  } catch (e) {
    return newSessionId();
  }
})();

const turns = []; // {request, response, elapsedMs}
let selectedTurn = -1;
let busy = false;

// ------------------------------------------------------------ メッセージ描画

function scrollToBottom() {
  const s = $("scroll");
  s.scrollTop = s.scrollHeight;
}

function clearEmpty() {
  const e = document.querySelector("#messages .empty");
  if (e) e.remove();
}

function showEmpty() {
  const box = el("div", "empty");
  box.innerHTML = `<div class="big">何でも聞いてください</div>
    左の「試す質問」を押すか、下に質問を書いてください。<br>行列は「▦ 行列を入力」から表で入れられます。`;
  $("messages").appendChild(box);
}

function matrixLatex(m) {
  const rows = m.rows || [];
  const aug = m.operation === "solve" && rows.length && rows[0].length > 1;
  const body = rows.map((r) => r.join(" & ")).join(" \\\\ ");
  if (aug) {
    const n = rows[0].length;
    return `${m.name || "A"} = \\left(\\begin{array}{${"c".repeat(n - 1)}|c}${body}\\end{array}\\right)`;
  }
  return `${m.name || "A"} = \\begin{pmatrix}${body}\\end{pmatrix}`;
}

function addUserMessage(display) {
  clearEmpty();
  const row = el("div", "msg-user");
  const b = el("div", "bubble");
  if (display.tag) b.appendChild(el("span", "choice-tag", esc(display.tag)));
  if (display.html) b.insertAdjacentHTML("beforeend", display.html);
  else b.appendChild(document.createTextNode(display.text || ""));
  row.appendChild(b);
  $("messages").appendChild(row);
  scrollToBottom();
}

// 待っている間の表示：いまの段階（サーバから届く）と経過秒。終わった段階は下に小さく並べる
function addThinking() {
  const row = el("div", "msg-tutor thinking-row");
  row.appendChild(el("div", "avatar", "✦"));
  const box = el("div", "thinking-box");
  const t = el("div", "thinking");
  t.innerHTML = `<span class="dots"><span></span><span></span><span></span></span><span class="stage-now">考えています…</span><span class="secs">0.0 秒</span>`;
  const done = el("ul", "stage-done");
  // 書いている途中の回答（まだ確かめていない下書き）。確かめが終わると、本物の回答に置き換わる
  const draftBox = el("div", "draft-box");
  draftBox.hidden = true;
  const draftLabel = el("div", "draft-label", "下書き（まだ確かめていません）");
  const draftBody = el("div", "draft-body md");
  draftBox.append(draftLabel, draftBody);
  // 先に届く確かめ済みの部分（計算・教科書の該当箇所・教科書の図）。説明はこのあと最終の回答で出る
  const partBox = el("div", "partial-box");
  partBox.hidden = true;
  const partLabel = el("div", "partial-label", "先に、計算と教科書の該当箇所を表示しています（説明は作成中）");
  const partBody = el("div", "partial-body");
  partBox.append(partLabel, partBody);
  box.append(t, done, partBox, draftBox);
  row.appendChild(box);
  $("messages").appendChild(row);
  scrollToBottom();
  const t0 = performance.now();
  const timer = setInterval(() => {
    t.querySelector(".secs").textContent = `${((performance.now() - t0) / 1000).toFixed(1)} 秒`;
  }, 100);
  let current = null;
  const seen = new Set();
  return {
    stage(ev) {
      if (!ev || !ev.label) return;
      // ひとつ前の段階を「終わった」に移す（同じ段階が2回あっても1行だけ）
      if (current && current.done_label && !seen.has(current.done_label)) {
        seen.add(current.done_label);
        done.appendChild(el("li", "", `✓ ${esc(current.done_label)}`));
      }
      current = ev;
      const now = t.querySelector(".stage-now");
      now.textContent = `${ev.label}…`;
      now.classList.toggle("stage-redo", ev.key === "regenerate");
      scrollToBottom();
    },
    draft(ev) {
      if (!ev || typeof ev.text !== "string" || !ev.text.trim()) return;
      draftBox.hidden = false;
      draftLabel.textContent = ev.attempt > 0
        ? "書き直し中の下書き（まだ確かめていません）"
        : "下書き（まだ確かめていません）";
      draftBody.innerHTML = renderMd(ev.text);
      scrollToBottom();
    },
    partial(ev) {
      if (!ev || typeof ev.text_md !== "string" || !ev.text_md.trim()) return;
      partBox.hidden = false;
      // 計算が無い答えに「計算と…」と出ていた（画面の確認 i080）
      partLabel.textContent = ev.has_calc === false
        ? "先に、教科書の該当箇所を表示しています（説明は作成中）"
        : "先に、計算と教科書の該当箇所を表示しています（説明は作成中）";
      partBody.innerHTML = "";
      partBody.appendChild(renderAnswerMd(ev.text_md, ev.figures || []));
      scrollToBottom();
    },
    remove() { clearInterval(timer); row.remove(); },
  };
}

// 1ターンを送る。進み具合つき（/api/turn_stream の NDJSON）。使えなければ /api/turn にもどる
async function postTurn(payload, onStage, onDraft, onPartial) {
  let r;
  try {
    r = await fetch("/api/turn_stream", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
  } catch (e) {
    return { kind: "error", text_md: `サーバに届きませんでした: \`${e}\``, debug: {} };
  }
  if (r.status === 404 || !r.body) {
    const r2 = await fetch("/api/turn", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    return (r2.headers.get("content-type") || "").includes("json") ? r2.json() : { kind: "error", text_md: `HTTP ${r2.status}` };
  }
  if (!r.ok) return { kind: "error", text_md: `HTTP ${r.status}: ${await r.text()}`, debug: {} };
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (value) buf += dec.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line) continue;
      let ev;
      try { ev = JSON.parse(line); } catch (e) { continue; }
      if (ev.type === "done") return ev.response;
      if (ev.type === "stage") onStage(ev);
      else if (ev.type === "draft" && onDraft) onDraft(ev);
      else if (ev.type === "partial" && onPartial) onPartial(ev);
    }
    if (done) break;
  }
  return { kind: "error", text_md: "応答が途中で切れました。もう一度送ってください。", debug: {} };
}

// 前のメッセージのボタンを止める（状態が進んだ後に古い選択肢を押させない）
function disableOldInteractives() {
  document.querySelectorAll("#messages .live").forEach((n) => {
    n.querySelectorAll("button, input").forEach((b) => { b.disabled = true; });
    n.classList.remove("live");
  });
}

function renderSteps(steps) {
  const wrap = el("div", "steps");
  const folded = steps.length > STEPS_FOLD;
  const head = el("div", "steps-head", `<span>手順（${steps.length}段）</span>`);
  if (folded) {
    wrap.classList.add("collapsed");
    const t = el("button", "link-btn", "続きを見る（途中の式を開く）");
    t.type = "button";
    t.onclick = () => {
      const c = wrap.classList.toggle("collapsed");
      t.textContent = c ? "続きを見る（途中の式を開く）" : "途中の式を閉じる";
    };
    head.appendChild(t);
  }
  wrap.appendChild(head);
  const ol = el("ol");
  for (const s of steps) {
    const li = el("li", "step");
    li.appendChild(el("div", "step-label", renderInline(s.label || s.id || "")));
    const detail = el("div", "step-detail");
    if (s.ops && s.ops.length) {
      detail.appendChild(el("div", "step-ops", s.ops.map((o) => `<span>${renderInline(o)}</span>`).join("")));
    }
    if (s.after_latex) detail.appendChild(el("div", "step-after", katexHtml(s.after_latex, true)));
    li.appendChild(detail);
    ol.appendChild(li);
  }
  wrap.appendChild(ol);
  return wrap;
}

function addTutorMessage(resp, turnIndex, elapsedMs) {
  clearEmpty();
  disableOldInteractives();
  const row = el("div", "msg-tutor");
  row.appendChild(el("div", "avatar", "✦"));
  const body = el("div", "tutor-body");
  const kind = resp.kind || "answer";
  body.dataset.kind = kind;

  if (kind !== "answer") body.appendChild(el("div", "kind-tag", esc(KIND_JA[kind] || kind)));

  if (resp.echo && resp.echo.latex) {
    const echo = el("div", "echo");
    echo.appendChild(el("div", "echo-label", `解く行列${resp.echo.operation_ja ? `　・　操作: <b>${esc(resp.echo.operation_ja)}</b>` : ""}`));
    echo.insertAdjacentHTML("beforeend", katexHtml(resp.echo.latex, true));
    body.appendChild(echo);
  }
  const GROUND = { textbook: ["教科書に基づく回答", "g-textbook"], partial: ["一部は教科書外の補足", "g-partial"], none: ["教科書で見つからなかった内容", "g-none"] };
  if (resp.grounding && GROUND[resp.grounding]) {
    const [label, cls] = GROUND[resp.grounding];
    body.appendChild(el("div", `grounding ${cls}`, label));
  }
  if (resp.notice) body.appendChild(el("div", "notice", "⚠ " + renderInline(resp.notice)));

  const steps = Array.isArray(resp.steps) ? resp.steps : [];
  const md = String(resp.text_md ?? "");
  const STEPS_MARK = /<!--\s*steps\s*-->|\{\{steps\}\}/;
  if (kind === "error") {
    const box = el("div", "error-box");
    box.appendChild(el("div", "md", renderMd(md || "エラーが起きました。")));
    body.appendChild(box);
  } else {
    const extra = untokenedTemplateFigs(md, resp.figures);
    if (steps.length && STEPS_MARK.test(md)) {
      const [before, after] = md.split(STEPS_MARK);
      body.appendChild(renderAnswerMd(before, resp.figures));
      body.appendChild(renderSteps(steps));
      if (extra.length) body.appendChild(renderExtraFigs(extra));
      body.appendChild(renderAnswerMd(after, resp.figures));
    } else {
      body.appendChild(renderAnswerMd(md, resp.figures));
      if (steps.length) body.appendChild(renderSteps(steps));
      if (extra.length) body.appendChild(renderExtraFigs(extra));
    }
  }

  // 選択肢（clarify / confirm_matrix）
  let options = Array.isArray(resp.options) ? resp.options : [];
  if (kind === "confirm_matrix" && !options.length) {
    options = [{ id: "confirm_ok", label: "合っている" }, { id: "confirm_fix", label: "違う（直す）" }];
  }
  if (options.length) {
    const box = el("div", "options live");
    for (const o of options) {
      const b = el("button", "opt-btn" + (o.id === "omakase" ? " omakase" : ""), renderInline(o.label));
      b.type = "button";
      b.onclick = () => {
        b.classList.add("chosen");
        sendTurn({ text: "", choice_id: o.id }, { tag: "選択", html: renderInline(o.label) });
      };
      box.appendChild(b);
    }
    body.appendChild(box);
    if (resp.allow_free_text !== false && kind === "clarify") {
      body.appendChild(el("div", "free-hint", "（下の欄に自由に書いても大丈夫です）"));
    }
  }

  // 入力の依頼：行列の入力欄を開くボタン
  if (kind === "request_input") {
    const box = el("div", "options live");
    const b = el("button", "opt-btn", "▦ 行列を入力");
    b.type = "button";
    b.onclick = () => openGrid(true);
    box.appendChild(b);
    body.appendChild(box);
  }

  // 確認問題
  if (resp.check_question) {
    const cq = resp.check_question;
    const box = el("div", "check live");
    box.appendChild(el("div", "check-title", "確認問題"));
    box.appendChild(el("div", "md", renderMd(cq.text_md || "")));
    const r = el("form", "check-row");
    const inp = el("input");
    inp.placeholder = cq.answer_format === "number" ? "答え（数値）" : cq.answer_format === "yes_no" ? "はい／いいえ（＋一言）" : "答え";
    const sb = el("button", "primary-btn", "答える");
    sb.type = "submit";
    r.append(inp, sb);
    r.onsubmit = (e) => {
      e.preventDefault();
      const v = inp.value.trim();
      if (!v) { inp.focus(); return; }
      box.classList.add("done");
      sendTurn({ text: "", answer: v }, { tag: "確認問題の答え", text: v });
    };
    box.appendChild(r);
    body.appendChild(box);
  }

  // 本文に出てきた「例題 2.4」など（出典にない塊だけ）。押すと出典の欄で開く
  const cited = new Set((resp.citations || []).map((c) => c.uid).filter(Boolean));
  const refs = (resp.refs || []).filter((r) => r && r.uid && r.label && !cited.has(r.uid));
  if (refs.length) {
    const line = el("div", "citations", "本文に出てきた教科書の箇所: ");
    refs.forEach((r, i) => {
      if (i) line.appendChild(document.createTextNode("　・　"));
      const b = el("button", "cite-link", esc(r.label));
      b.type = "button";
      b.title = "教科書のこの箇所を開く";
      b.onclick = () => openSource({ uid: r.uid, label: r.label });
      line.appendChild(b);
    });
    body.appendChild(line);
  }

  if (Array.isArray(resp.citations) && resp.citations.length) {
    const line = el("div", "citations", "出典: ");
    resp.citations.forEach((x, i) => {
      if (i) line.appendChild(document.createTextNode("　・　"));
      const label = x.label || x.section || "";
      if (x.uid || x.line) {
        const b = el("button", "cite-link", esc(label));
        b.type = "button";
        b.title = "教科書の該当部分を開く";
        b.onclick = () => openSource(x);
        line.appendChild(b);
      } else {
        line.appendChild(document.createTextNode(label));
      }
    });
    body.appendChild(line);
  }

  if (Array.isArray(resp.chips) && resp.chips.length) {
    const box = el("div", "chips live");
    for (const ch of resp.chips.slice(0, 2)) {
      const b = el("button", "chip", renderInline(ch.label));
      b.type = "button";
      b.onclick = () => sendTurn({ text: "", choice_id: ch.id }, { tag: "チップ", html: renderInline(ch.label) });
      box.appendChild(b);
    }
    body.appendChild(box);
  }

  const foot = el("div", "msg-foot");
  const dbg = resp.debug || {};
  const meta = [`#${turnIndex + 1}`];
  if (elapsedMs != null) meta.push(`${(elapsedMs / 1000).toFixed(1)} 秒`);
  if (dbg.route) meta.push(`route: ${esc(dbg.route)}`);
  if (dbg.char_count != null) meta.push(`${dbg.char_count} 字`);
  foot.appendChild(el("span", "", meta.join("　")));
  const dl = el("button", "link-btn", "debug");
  dl.type = "button";
  dl.onclick = () => { selectTurn(turnIndex); setDebugOpen(true); };
  foot.appendChild(dl);
  body.appendChild(foot);

  row.appendChild(body);
  $("messages").appendChild(row);
  scrollToBottom();
  if (kind === "request_input") openGrid(true);
}

// ------------------------------------------------------------ 送信

async function sendTurn(req, display) {
  if (busy) return;
  busy = true;
  setBusyUi(true);
  const request = { text: "", choice_id: null, matrix: null, answer: null, ...req };
  addUserMessage(display || { text: request.text });
  const thinking = addThinking();
  const t0 = performance.now();
  let resp;
  try {
    resp = await postTurn({ ...request, session_id: sessionId,
      prefs: { inline_figures: figPrefs.inline, hidden_figures: [...figPrefs.hidden] } }, (ev) => thinking.stage(ev), (ev) => thinking.draft(ev),
      (ev) => thinking.partial(ev));
  } catch (e) {
    resp = { kind: "error", text_md: `サーバに届きませんでした: \`${e}\``, debug: {} };
  }
  const elapsed = performance.now() - t0;
  thinking.remove();
  turns.push({ request, response: resp, elapsedMs: elapsed });
  const idx = turns.length - 1;
  addTutorMessage(resp, idx, elapsed);
  selectTurn(idx);
  busy = false;
  setBusyUi(false);
}

function setBusyUi(on) {
  $("send-btn").disabled = on;
  $("grid-send").disabled = on;
  document.querySelectorAll("#samples button").forEach((b) => { b.disabled = on; });
}

function sendText() {
  const input = $("input");
  const text = input.value.trim();
  if (!text || busy) return;
  input.value = "";
  autosize();
  sendTurn({ text }, { text });
}

async function resetSession() {
  try {
    await fetch("/api/reset", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: sessionId }),
    });
  } catch (e) { /* 表示だけ消す */ }
  sessionId = newSessionId();
  try { sessionStorage.setItem("pg_session", sessionId); } catch (e) { /* 無視 */ }
  $("session-id").textContent = sessionId;
  turns.length = 0;
  selectedTurn = -1;
  document.querySelectorAll("#messages figure.tfig").forEach((x) => { if (x._figDestroy) x._figDestroy(); });
  $("messages").innerHTML = "";
  showEmpty();
  renderDebug();
  closeGrid();
}

// ------------------------------------------------------------ 行列の入力欄

const grid = { rows: 3, cols: 3, cells: [] };
const CELL_OK = /^[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:\/\d+(?:\.\d+)?)?$|^[-+]?(?:\d+(?:\.\d+)?)?[a-zA-Zα-ωλθ][a-zA-Z0-9]*(?:\/\d+)?$/;

function cellValue(r, c) {
  return (grid.cells[r] && grid.cells[r][c]) || "";
}

function buildGrid() {
  const box = $("grid-cells");
  // 今の入力を保存
  box.querySelectorAll("input").forEach((inp) => {
    const r = +inp.dataset.r, c = +inp.dataset.c;
    grid.cells[r] = grid.cells[r] || [];
    grid.cells[r][c] = inp.value;
  });
  box.innerHTML = "";
  box.style.gridTemplateColumns = `repeat(${grid.cols}, auto)`;
  box.classList.toggle("augmented", $("grid-op").value === "solve");
  for (let r = 0; r < grid.rows; r++) {
    for (let c = 0; c < grid.cols; c++) {
      const inp = el("input");
      inp.dataset.r = r; inp.dataset.c = c;
      inp.value = cellValue(r, c);
      inp.placeholder = "0";
      inp.setAttribute("aria-label", `${r + 1}行${c + 1}列`);
      if (c === grid.cols - 1) inp.classList.add("last-col");
      inp.addEventListener("input", () => { validateCell(inp); updatePreview(); });
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); sendGrid(); }
      });
      box.appendChild(inp);
      if (inp.value) validateCell(inp);
    }
  }
  updatePreview();
}

function validateCell(inp) {
  const v = inp.value.trim().replace(/−/g, "-");
  inp.classList.toggle("bad", v !== "" && !CELL_OK.test(v));
}

function readGrid() {
  const rows = [];
  let bad = 0;
  $("grid-cells").querySelectorAll("input").forEach((inp) => {
    const r = +inp.dataset.r;
    rows[r] = rows[r] || [];
    let v = inp.value.trim().replace(/−/g, "-").replace(/^\+/, "");
    if (v === "") v = "0";
    if (!CELL_OK.test(v)) bad++;
    rows[r].push(v);
  });
  return { rows, bad };
}

function updatePreview() {
  const { rows } = readGrid();
  const op = $("grid-op").value || null;
  $("grid-preview").innerHTML = katexHtml(matrixLatex({ name: $("grid-name").value.trim() || "A", rows, operation: op }), true);
}

function openGrid(focus) {
  $("grid-panel").hidden = false;
  $("grid-open").classList.add("active");
  buildGrid();
  if (focus) {
    const first = $("grid-cells").querySelector("input");
    if (first) first.focus();
  }
}

function closeGrid() {
  $("grid-panel").hidden = true;
  $("grid-open").classList.remove("active");
  $("grid-error").textContent = "";
}

function sendGrid() {
  if (busy) return;
  const { rows, bad } = readGrid();
  if (bad) {
    $("grid-error").textContent = `読めないマスが ${bad} 個あります（赤枠）。`;
    return;
  }
  $("grid-error").textContent = "";
  const operation = $("grid-op").value || null;
  const name = $("grid-name").value.trim() || "A";
  const matrix = { name, rows, operation };
  const text = $("input").value.trim();
  $("input").value = "";
  autosize();
  const html = (text ? `${esc(text)}<br>` : "") + katexHtml(matrixLatex(matrix), true) +
    (operation ? `<span class="choice-tag">操作: ${esc(OP_JA[operation])}</span>` : "");
  closeGrid();
  sendTurn({ text, matrix }, { html });
}

function pasteIntoGrid() {
  const src = $("grid-paste").value.trim();
  if (!src) return;
  // 行の区切りは「 / 」（前後に空白）・「;」・改行。空白のない「1/2」は分数として残す
  const rows = src.split(/\s+\/\s+|\s*[;\n]\s*/).filter(Boolean).map((r) => r.split(/[\s,，]+/).filter(Boolean));
  if (!rows.length) return;
  grid.rows = Math.min(5, rows.length);
  grid.cols = Math.min(5, Math.max(...rows.map((r) => r.length)));
  grid.cells = rows.slice(0, 5).map((r) => r.slice(0, 5));
  $("grid-rows").value = grid.rows;
  $("grid-cols").value = grid.cols;
  $("grid-cells").innerHTML = "";
  buildGrid();
  $("grid-paste").value = "";
}

// ------------------------------------------------------------ デバッグ表示

let debugTab = "debug";
const HL_KEYS = new Set(["route", "char_count", "timings_ms"]);

function jsonHtml(value, indent = 0) {
  const pad = "  ".repeat(indent);
  const pad1 = "  ".repeat(indent + 1);
  if (value === null) return `<span class="j-lit">null</span>`;
  if (typeof value === "boolean") return `<span class="j-lit">${value}</span>`;
  if (typeof value === "number") return `<span class="j-num">${value}</span>`;
  if (typeof value === "string") return `<span class="j-str">${esc(JSON.stringify(value))}</span>`;
  if (Array.isArray(value)) {
    if (!value.length) return "[]";
    const simple = value.every((v) => v === null || typeof v !== "object");
    if (simple && JSON.stringify(value).length < 70) return "[" + value.map((v) => jsonHtml(v)).join(", ") + "]";
    return "[\n" + value.map((v) => pad1 + jsonHtml(v, indent + 1)).join(",\n") + "\n" + pad + "]";
  }
  const keys = Object.keys(value);
  if (!keys.length) return "{}";
  return "{\n" + keys.map((k) => {
    const key = `<span class="j-key">${esc(JSON.stringify(k))}</span>`;
    const line = `${key}: ${jsonHtml(value[k], indent + 1)}`;
    return pad1 + (indent <= 1 && HL_KEYS.has(k) ? `<span class="j-hl">${line}</span>` : line);
  }).join(",\n") + "\n" + pad + "}";
}

function renderDebug() {
  const t = turns[selectedTurn];
  $("debug-turn").textContent = t ? `ターン #${selectedTurn + 1} / ${turns.length}` : "まだありません";
  const sum = $("debug-summary");
  sum.innerHTML = "";
  if (!t) { $("debug-json").textContent = ""; return; }
  const resp = t.response || {};
  const dbg = resp.debug || {};
  const meta = resp._meta || {};

  const r1 = el("div", "dbg-row");
  r1.innerHTML = `<span class="dbg-key">route</span><span class="dbg-badge">${esc(dbg.route ?? "—")}</span>
    <span class="dbg-key" style="width:auto;margin-left:8px">kind</span><span class="dbg-badge">${esc(resp.kind ?? "—")}</span>`;
  sum.appendChild(r1);

  const cc = dbg.char_count;
  const r2 = el("div", "dbg-row");
  r2.innerHTML = `<span class="dbg-key">char_count</span><span class="dbg-big">${cc ?? "—"}</span>` +
    (cc > 800 ? ` <span class="dbg-badge warn">800 字超え</span>` : ` <span style="color:var(--fg-muted)">/ 800</span>`);
  sum.appendChild(r2);

  const tm = dbg.timings_ms || {};
  const keys = Object.keys(tm);
  const r3 = el("div", "dbg-row");
  r3.appendChild(el("span", "dbg-key", "timings_ms"));
  if (keys.length) {
    const total = tm.total || keys.filter((k) => k !== "total").reduce((a, k) => a + (+tm[k] || 0), 0) || 1;
    const g = el("div", "timings");
    for (const k of keys) {
      const v = +tm[k] || 0;
      const isTotal = k === "total";
      g.insertAdjacentHTML("beforeend",
        `<span class="${isTotal ? "total" : ""}">${esc(k)}</span><span class="bar"><i style="width:${Math.min(100, (v / total) * 100).toFixed(1)}%"></i></span><span class="num ${isTotal ? "total" : ""}">${v}</span>`);
    }
    r3.appendChild(g);
  } else {
    r3.appendChild(el("span", "", "—"));
  }
  sum.appendChild(r3);

  const r4 = el("div", "dbg-row");
  r4.innerHTML = `<span class="dbg-key">往復</span><span>${(t.elapsedMs / 1000).toFixed(2)} 秒（サーバ ${meta.server_ms ?? "—"} ms, ${esc(meta.backend ?? "")}）</span>`;
  sum.appendChild(r4);

  showDebugTab(debugTab);
}

async function showDebugTab(tab) {
  debugTab = tab;
  document.querySelectorAll(".debug-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  const t = turns[selectedTurn];
  const out = $("debug-json");
  if (!t) { out.textContent = ""; return; }
  if (tab === "debug") out.innerHTML = jsonHtml(t.response.debug ?? null);
  else if (tab === "response") out.innerHTML = jsonHtml(t.response);
  else if (tab === "request") out.innerHTML = jsonHtml(t.request);
  else if (tab === "state") {
    out.textContent = "読み込み中…";
    try {
      const r = await fetch(`/api/state?session_id=${encodeURIComponent(sessionId)}`);
      out.innerHTML = jsonHtml(await r.json());
    } catch (e) {
      out.textContent = String(e);
    }
  }
}

// ------------------------------------------------------------ 出典の本文（教科書の該当部分）
// LMS の教科書画面と同じく Markdown → MathJax 3 で表示する（教科書の数式は \unicode や eqnarray を使うため KaTeX では出ない）。

let mathjaxReady = null;
function loadMathJax() {
  if (mathjaxReady) return mathjaxReady;
  mathjaxReady = new Promise((resolve, reject) => {
    window.MathJax = {
      tex: {
        packages: { "[+]": ["html"] },
        inlineMath: [["$", "$"], ["\\(", "\\)"]],
        displayMath: [["$$", "$$"], ["\\[", "\\]"]],
      },
      startup: { typeset: false, ready: () => { MathJax.startup.defaultReady(); resolve(); } },
    };
    const sc = document.createElement("script");
    sc.src = "https://cdn.jsdelivr.net/npm/mathjax@3.2.2/es5/tex-mml-chtml.js";
    sc.async = true;
    sc.onerror = () => reject(new Error("MathJax を読み込めませんでした"));
    document.head.appendChild(sc);
  });
  return mathjaxReady;
}

let sourceSeq = 0;
async function openSource(c) {
  const seq = ++sourceSeq;
  setDebugOpen(false);
  $("source").hidden = false;
  $("source-title").textContent = c.label || "";
  const box = $("source-body");
  box.innerHTML = '<div class="src-note">読み込み中…</div>';
  try {
    const q = new URLSearchParams();
    if (c.uid) q.set("uid", c.uid);
    else { q.set("line", String(c.line)); if (c.example) q.set("label", c.example); }
    const r = await fetch(`/api/source?${q}`);
    const d = await r.json();
    if (seq !== sourceSeq) return;
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    // 教科書の図の参照「(images/第10回/w10_08.png)」を、説明文つきの図にする（設定で出さない・隠した図は畳む）
    const capByPath = {};
    for (const p of d.parts || []) for (const f of p.figures || []) capByPath[f.path] = f;
    const withFigs = (s) => s.replace(/\(?(images\/[^)\s]+\.(?:png|jpe?g|gif|svg))\)?/g,
      (_m, p) => `\n\n<div data-srcfig="${esc(p)}"></div>\n\n`);
    const md = (s) => (window.marked ? marked.parse(withFigs(s)) : esc(s));
    let html;
    if (Array.isArray(d.parts)) {
      // 338塊：根拠にした塊を黄色に、例題と解答は組で並べる
      html = d.parts.map((p, i) =>
        `<section class="src-part${i === d.focus ? " src-focus-part" : ""}"${i === d.focus ? ' id="src-focus"' : ""}>` +
        `<div class="src-kind">${esc(p.kind)}</div>${md(p.md)}</section>`).join("");
      const where = [d.chapter, d.section].filter(Boolean).map(esc).join(" ／ ");
      box.innerHTML = `<div class="src-note">教科書 ${esc(d.title)}${where ? `（${where}）` : ""}。黄色が回答の根拠にした塊です。</div>` + html;
    } else {
      const lines = d.md.split("\n");
      lines.splice(d.focus, 0, '<div id="src-focus"></div>', "");
      html = md(lines.join("\n"));
      box.innerHTML = `<div class="src-note">教科書 ${esc(d.title)}（${d.start}〜${d.end}行目）。黄色が回答の根拠にした所です。</div>` + html;
    }
    box.querySelectorAll("[data-srcfig]").forEach((slot) => {
      const path = slot.dataset.srcfig;
      const f = capByPath[path] || { id: path, path, caption: "" };
      if (!figPrefs.source || figPrefs.hidden.has(f.id)) {
        const why = !figPrefs.source ? "図を表示しない設定" : "隠した図";
        const b = el("button", "tfig-collapsed", `図（${esc(f.caption || "説明なし")}）— ${why}。クリックで表示`);
        b.type = "button";
        b.onclick = () => b.replaceWith(figureEl(f, ""));
        slot.replaceWith(b);
      } else {
        slot.replaceWith(figureEl(f, ""));
      }
    });
    await loadMathJax();
    if (seq !== sourceSeq) return;
    await MathJax.typesetPromise([box]);
    const mark = document.getElementById("src-focus");
    const target = mark && (mark.classList.contains("src-part") ? mark : mark.nextElementSibling);
    if (target) {
      target.classList.add("src-focus");
      target.scrollIntoView({ block: "center" });
    }
  } catch (e) {
    if (seq === sourceSeq) box.innerHTML = `<div class="src-error">出典を開けませんでした: ${esc(e.message)}</div>`;
  }
}

function closeSource() {
  $("source").hidden = true;
}

function selectTurn(i) {
  selectedTurn = i;
  renderDebug();
}

function setDebugOpen(on) {
  if (on) closeSource();
  $("debug").hidden = !on;
  $("debug-toggle").setAttribute("aria-pressed", String(on));
  try { localStorage.setItem("pg_debug_open", on ? "1" : "0"); } catch (e) { /* 無視 */ }
}

// ------------------------------------------------------------ 初期化

function autosize() {
  const i = $("input");
  i.style.height = "auto";
  i.style.height = Math.min(200, i.scrollHeight) + "px";
}

async function checkHealth() {
  const s = $("backend-status");
  try {
    const r = await fetch("/api/health");
    const h = await r.json();
    s.textContent = h.ok ? `バックエンド: ${h.backend} ✓` : `バックエンド: ${h.backend} を読み込めません`;
    s.title = h.error || "";
    s.className = "backend-status " + (h.ok ? "ok" : "ng");
  } catch (e) {
    s.textContent = "バックエンド: 応答なし";
    s.className = "backend-status ng";
  }
}

function init() {
  $("session-id").textContent = sessionId;

  const ul = $("samples");
  for (const q of SAMPLES) {
    const li = el("li");
    const b = el("button", "", renderInline(q));
    b.type = "button";
    b.title = q;
    b.onclick = () => sendTurn({ text: q }, { html: renderInline(q) });
    li.appendChild(b);
    ul.appendChild(li);
  }

  $("composer").addEventListener("submit", (e) => { e.preventDefault(); sendText(); });
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); sendText(); }
  });
  $("input").addEventListener("input", autosize);
  $("reset-btn").onclick = resetSession;

  for (const id of ["grid-rows", "grid-cols"]) {
    const sel = $(id);
    for (let n = 1; n <= 5; n++) sel.appendChild(new Option(String(n), String(n)));
    sel.value = "3";
    sel.onchange = () => { grid[id === "grid-rows" ? "rows" : "cols"] = +sel.value; buildGrid(); };
  }
  $("grid-op").onchange = () => buildGrid();
  $("grid-name").oninput = updatePreview;
  $("grid-open").onclick = () => ($("grid-panel").hidden ? openGrid(true) : closeGrid());
  $("grid-close").onclick = closeGrid;
  $("grid-send").onclick = sendGrid;
  $("grid-clear").onclick = () => { grid.cells = []; $("grid-cells").innerHTML = ""; buildGrid(); };
  $("grid-paste-btn").onclick = pasteIntoGrid;
  $("grid-paste").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); pasteIntoGrid(); } });

  $("debug-toggle").onclick = () => setDebugOpen($("debug").hidden);
  $("debug-close").onclick = () => setDebugOpen(false);
  $("source-close").onclick = closeSource;
  updateFigPrefsUi();
  $("pref-inline-figs").onchange = (e) => { figPrefs.inline = e.target.checked; figPrefs.save(); };
  $("pref-source-figs").onchange = (e) => { figPrefs.source = e.target.checked; figPrefs.save(); };
  $("unhide-figs").onclick = () => { figPrefs.hidden.clear(); figPrefs.save(); };
  document.querySelectorAll(".debug-tabs button").forEach((b) => { b.onclick = () => showDebugTab(b.dataset.tab); });
  let open = false;
  try { open = localStorage.getItem("pg_debug_open") === "1"; } catch (e) { /* 無視 */ }
  setDebugOpen(open);

  showEmpty();
  renderDebug();
  checkHealth();
  $("input").focus();
}

// テスト・スクリーンショット用に一部を公開する
window.playground = { sendTurn, openGrid, setDebugOpen, resetSession };

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();
