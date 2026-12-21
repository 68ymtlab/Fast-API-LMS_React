"use client";

import { Fragment, useEffect, useRef, useState, useCallback, useMemo } from "react";
import { MathJax as BetterMathJax } from "better-react-mathjax";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import { updateNoteDocument, reEvaluateNoteDocument, type ReEvaluateResult } from "@/lib/api/notes";
import apiClient from "@/lib/api/apiClient";
import type { Block, SideBlock, SolutionEvaluation, ProblemEvaluation } from "@/types/api/notes";
import type { ReactNode, CSSProperties } from "react";

type EditableBlock = Block & { id: string };
// 判定結果に付く「画面上のブロック番号」(AIサーバーが付与。古い記録には無い)
type ProblemEvalWithBlock = ProblemEvaluation & { block_index?: number };
// 1行に「=」が複数ある解答を、「=」ごとに分けて表示するための行(AIサーバーが付与。無ければ従来どおり1行)
type StepRow = { latex: string; is_correct: boolean | null; comment?: string | null };
// step_kind: chain(計算の流れ) / claim(結論・場合分けなどの主張) / text(式のない説明の文章。○×を付けない)
type StepEvalWithRows = SolutionEvaluation & { rows?: StepRow[]; step_kind?: string };

type Props = {
  markdown: string;
  blocks: Block[];
  sideBlocks?: SideBlock[];
  documentId: string;
  originalImageUrl?: string;
  solutionEvaluations?: SolutionEvaluation[];
  problemEvaluations?: ProblemEvaluation[];
  onEvaluationUpdate?: (
    solutionEvaluations: SolutionEvaluation[],
    problemEvaluations: ProblemEvaluation[]
  ) => void;
  // 再評価の結果(フィードバック・タグを含む)をまとめて親に渡す
  onReEvaluated?: (result: ReEvaluateResult) => void;
  // 保存できたブロックを親に渡す(ノートを切り替えて戻ったときに、保存前の内容に戻らないように)
  onBlocksSaved?: (blocks: Block[]) => void;
  // 閲覧専用(管理者が学生のノートを見る画面。編集・再評価のボタンを出さない)
  readOnly?: boolean;
  // 図の画像の取得先(省略時は持ち主用の道。管理者画面では管理者用の道を渡す)
  visualUrl?: (file: string) => string;
};

const TAG_OPTIONS: Block["tag"][] = [
  "header_info", "main_question", "sub_question", "qa_pair",
  "question", "solution", "memo", "visuals", "self_correction", "scratchpad",
];

const TAG_LABELS: Record<string, string> = {
  header_info: "ヘッダー情報",
  main_question: "大問",
  sub_question: "小問",
  qa_pair: "穴埋め",
  question: "問題",
  solution: "解答",
  memo: "メモ",
  visuals: "図・グラフ",
  self_correction: "自己訂正",
  scratchpad: "下書き",
};

function isSolutionMath(t: string): boolean {
  if (/[\u3040-\u30ff\u4e00-\u9fff]/.test(t)) return false;
  return /\\[a-zA-Z]|\^|_\{|\$|^=/.test(t);
}

function normalizeSolutionText(t: string): string {
  let s = t.trim();
  while (s.endsWith("$")) s = s.slice(0, -1).trimEnd();
  s = s.replace(/^(=\s*)\$/, "$1");
  if (s.startsWith("$")) s = s.slice(1).trimStart();
  // 全体を $$ で囲んで表示するので、途中に残った「$」(「A+B = $\\begin{pmatrix}…$」の形)は外す
  s = s.replace(/(?<!\\)\$/g, "");
  return s.trim();
}

// 「$」で囲まれていない累乗・添字(A^{-1}、x^2、a_1 など)を、数式として表示できるように「$…$」で囲む。
// 画像から読み取った文章で、行列は数式になっているのに、同じ行の A^{-1} だけが文字のまま出るのを防ぐ。
// すでに「$」で囲まれた部分は変えない。「$」の数が合わないときは、何もしない。表示だけを変え、保存する文字列は変えない。
// 対象にしないもの(意味が変わったり、表示が壊れたりするため):
//   x^10・a_12(中かっこのない2文字以上の指数・添字)、A^-1(中かっこのないマイナス)、x^{n^{2}}(入れ子)、
//   A_01.pdf(後ろに英数字・「.」などが続く)、\begin{…}…\end{…} の中(MathJax が数式として表示する)
const MATH_SPAN = /\\begin\{([A-Za-z*]+)\}[\s\S]*?\\end\{\1\}|\$\$[\s\S]+?\$\$|\$[^$]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]/g;
const BARE_SCRIPT = /(?<![\\\w${}])((?:(?:\([^()$]*\)|[A-Za-z])(?:[\^_](?:\{[^{}]*\}|[A-Za-z0-9](?![A-Za-z0-9])))+)+)(?![\^_{}$A-Za-z0-9.\-\/\\])/g;
function wrapBareScripts(text: string): string {
  if (!text || !/[\^_]/.test(text)) return text;
  if (((text.replace(MATH_SPAN, "")).match(/\$/g) || []).length % 2 === 1) return text;
  // 前後の数式の区切り(「$」)も見て、「A^{-1}$B$」が「$A^{-1}$$B$」(区切りが壊れる)にならないようにする
  const fix = (t: string, pre: string, post: string) => {
    // 囲む候補の中に、中かっこのない2文字以上の指数・添字や「^-」があれば囲まない((x^10+1)^2 の x^10 など)
    const r = (pre + t + post).replace(BARE_SCRIPT, (m0, a: string) => (/[\^_](?:-|[A-Za-z0-9]{2})/.test(a) ? m0 : `$${a}$`));
    return r.slice(pre.length, r.length - post.length);
  };
  const re = new RegExp(MATH_SPAN.source, "g");
  let out = "", last = 0, m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    out += fix(text.slice(last, m.index), last > 0 ? text[last - 1] : "", text[m.index]) + m[0];
    last = m.index + m[0].length;
  }
  return out + fix(text.slice(last), last > 0 ? text[last - 1] : "", "");
}

type InlinePart = { type: "text"; content: string } | { type: "math"; content: string };

function splitInlineMath(text: string): InlinePart[] {
  const parts: InlinePart[] = [];
  const pattern = /(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push({ type: "text", content: text.slice(lastIndex, match.index) });
    }
    parts.push({ type: "math", content: match[1] });
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < text.length) {
    parts.push({ type: "text", content: text.slice(lastIndex) });
  }
  return parts;
}

function InlineMathText({ text: rawText }: { text: string }) {
  const text = wrapBareScripts(rawText);
  const parts = splitInlineMath(text);
  if (parts.length === 1 && parts[0].type === "text") {
    return <span className="nb-solution-text">{text}</span>;
  }
  return (
    <span className="nb-solution-text">
      {parts.map((part, i) =>
        part.type === "math" ? (
          <BetterMathJax key={i} dynamic hideUntilTypeset="first" inline>
            {`$${part.content}$`}
          </BetterMathJax>
        ) : (
          <span key={i}>{part.content}</span>
        )
      )}
    </span>
  );
}

// ============================================================================
// 式の部品(チップ)による編集。読み取った数式を、LaTeX を見せずに直すための部品。
//  ・式を部品の木に分け(parseMath)、部品ごとに直し、LaTeX に組み直す(serializeMath)
//  ・学生には LaTeX を見せない。分数・累乗・行列は入れ子の部品として扱う
// ============================================================================
type AtomKind = "num" | "op" | "rel" | "var" | "fn" | "paren" | "sym" | "text" | "raw" | "space";

// sp: 元の式で、この部品の前に空白があったか(組み直すときに空白を戻す)
// braced: ^ や _ の引数が、元の式で {…} に入っていたか(「_0」を「_{0}」に変えないため)
// space: \quad や \, などの空白の命令。部品としては見せず、組み直すときにそのまま戻す
type MathNode =
  | { id: number; sp?: boolean; t: "atom"; k: AtomKind; s: string }
  | { id: number; sp?: boolean; t: "frac"; cmd: string; num: MathNode[]; den: MathNode[] }
  | { id: number; sp?: boolean; t: "sqrt"; arg: MathNode[] }
  | { id: number; sp?: boolean; t: "sup"; arg: MathNode[]; braced?: boolean }
  | { id: number; sp?: boolean; t: "sub"; arg: MathNode[]; braced?: boolean }
  | { id: number; sp?: boolean; t: "grp"; arg: MathNode[] }
  | { id: number; sp?: boolean; t: "mat"; env: string; rows: MathNode[][][] };

let _nextId = 1;
const nid = () => _nextId++;

const OPS = new Set(["+", "-", "*", "/", "\\cdot", "\\times", "\\div", "\\pm", "\\mp", "−", "×", "÷", "·", "±"]);
const RELS = new Set(["=", "<", ">", "\\le", "\\ge", "\\leq", "\\geq", "\\ne", "\\neq", "\\approx", "\\to", "\\rightarrow",
  "\\Rightarrow", "\\Leftrightarrow", "≤", "≥", "≠", "≈"]);
const FNS = new Set(["\\sin", "\\cos", "\\tan", "\\log", "\\ln", "\\exp", "\\lim", "\\max", "\\min", "\\det"]);
const SYMS = new Set(["\\infty", "\\cdots", "\\ldots", "\\dots", "\\prime"]);
const GREEK = new Set(["\\alpha", "\\beta", "\\gamma", "\\delta", "\\epsilon", "\\theta", "\\lambda", "\\mu", "\\pi",
  "\\sigma", "\\phi", "\\omega", "\\Delta", "\\Sigma", "\\Omega"]);
const SKIP = new Set(["\\,", "\;", "\\:", "\\!", "\\ ", "\\quad", "\\qquad"]);
const MATH_UNICODE = new Set(["−", "×", "÷", "·", "±", "≤", "≥", "≠", "≈"]);
const WRAP_CMDS = new Set(["\\text", "\\mathrm", "\\mathbf", "\\boldsymbol", "\\vec", "\\overrightarrow", "\\overline",
  "\\hat", "\\bar", "\\mathbb", "\\mathcal", "\\operatorname", "\\bm"]);

// 画面に出す文字(ラベル)
const LABELS: Record<string, string> = {
  "-": "−", "*": "*", "\\cdot": "·", "\\times": "×", "\\div": "÷", "\\pm": "±", "\\mp": "∓",
  "\\le": "≤", "\\leq": "≤", "\\ge": "≥", "\\geq": "≥", "\\ne": "≠", "\\neq": "≠", "\\approx": "≈",
  "\\to": "→", "\\rightarrow": "→", "\\Rightarrow": "⇒", "\\Leftrightarrow": "⇔",
  "\\pi": "π", "\\alpha": "α", "\\beta": "β", "\\gamma": "γ", "\\delta": "δ", "\\theta": "θ", "\\lambda": "λ",
  "\\mu": "μ", "\\sigma": "σ", "\\phi": "φ", "\\omega": "ω", "\\infty": "∞", "\\cdots": "⋯", "\\ldots": "…", "\\dots": "…",
  "\\prime": "′", "\\left(": "(", "\\right)": ")", "\\left[": "[", "\\right]": "]", "\\left|": "|", "\\right|": "|",
  "\\left\\{": "{", "\\right\\}": "}", "\\{": "{", "\\}": "}",
};
function labelOf(n: MathNode): string {
  if (n.t === "atom") {
    if (n.k === "fn") return n.s.replace("\\", "");
    return LABELS[n.s] ?? (n.s.startsWith("\\") && n.k === "raw" ? n.s : n.s);
  }
  if (n.t === "frac") return "分数";
  if (n.t === "sqrt") return "√";
  if (n.t === "sup") return "累乗";
  if (n.t === "sub") return "添字";
  if (n.t === "grp") return "{ }";
  return "行列";
}

// ---------- 読み込み ----------
function matchBrace(s: string, i: number): number {
  // s[i] === "{" の対応する "}" の位置。無ければ -1
  let d = 0;
  for (let j = i; j < s.length; j++) {
    const c = s[j];
    if (c === "\\") { j++; continue; }
    if (c === "{") d++;
    else if (c === "}") { d--; if (d === 0) return j; }
  }
  return -1;
}

function findEnd(s: string, from: number, env: string): number {
  // from 以降で、対応する \end{env} の位置(入れ子の同じ環境を数える)。無ければ -1
  const b = "\\begin{" + env + "}", e = "\\end{" + env + "}";
  let depth = 1, j = from;
  while (j < s.length) {
    const nb = s.indexOf(b, j), ne = s.indexOf(e, j);
    if (ne < 0) return -1;
    if (nb >= 0 && nb < ne) { depth++; j = nb + b.length; }
    else { depth--; if (depth === 0) return ne; j = ne + e.length; }
  }
  return -1;
}

function splitTop(s: string, sep: string): string[] {
  // 括弧 {} と入れ子の環境の外で sep(&, \\)で分ける
  const out: string[] = [];
  let depth = 0, env = 0, last = 0;
  for (let i = 0; i < s.length; i++) {
    if (s.startsWith("\\begin{", i)) { env++; i += 6; continue; }
    if (s.startsWith("\\end{", i)) { env--; i += 4; continue; }
    const c = s[i];
    if (c === "\\" && s[i + 1] !== "\\") { i++; continue; }
    if (sep === "\\\\" && c === "\\" && s[i + 1] === "\\" && depth === 0 && env === 0) {
      out.push(s.slice(last, i)); i++; last = i + 1; continue;
    }
    if (c === "\\") { i++; continue; }
    if (c === "{") depth++;
    else if (c === "}") depth--;
    else if (sep === "&" && c === "&" && depth === 0 && env === 0) { out.push(s.slice(last, i)); last = i + 1; }
  }
  out.push(s.slice(last));
  return out;
}

function atom(k: AtomKind, s: string): MathNode { return { id: nid(), t: "atom", k, s }; }

function parseMath(src: string): MathNode[] {
  const s = src.replace(/\r?\n/g, " ");
  const raw: MathNode[] = [];
  let i = 0;
  let spaced = false;      // 直前に空白があったか
  // 部品を足すときに、直前の空白を覚えておく(組み直すときに戻すため)
  const out = {
    push(n: MathNode) { if (spaced) n.sp = true; spaced = false; raw.push(n); },
  };

  const readGroup = (): string | null => {
    while (s[i] === " ") i++;
    if (s[i] !== "{") return null;
    const e = matchBrace(s, i);
    if (e < 0) return null;
    const inner = s.slice(i + 1, e);
    i = e + 1;
    return inner;
  };
  // ^ や _ の直後の引数(中かっこ、または1つの部品)
  let lastBraced = false;
  const readScriptArg = (): MathNode[] => {
    lastBraced = false;
    while (s[i] === " ") i++;
    if (s[i] === "{") { lastBraced = true; const g = readGroup(); return parseMath(g ?? ""); }
    if (i >= s.length) return [];
    if (s[i] === "\\") {
      const m = /^\\([A-Za-z]+|.)/.exec(s.slice(i));
      const cmd = m ? m[0] : s[i];
      i += cmd.length;
      return [classifyCmd(cmd)];
    }
    const ch = s[i]; i++;
    if (/\d/.test(ch)) return [atom("num", ch)];
    if (/[A-Za-z]/.test(ch)) return [atom("var", ch)];
    return [atom(ch === "-" || ch === "+" ? "op" : "raw", ch)];
  };
  const classifyCmd = (cmd: string): MathNode => {
    if (OPS.has(cmd)) return atom("op", cmd);
    if (RELS.has(cmd)) return atom("rel", cmd);
    if (FNS.has(cmd)) return atom("fn", cmd);
    if (SYMS.has(cmd)) return atom("sym", cmd);
    if (GREEK.has(cmd)) return atom("var", cmd);
    return atom("raw", cmd);
  };

  while (i < s.length) {
    const c = s[i];
    if (c === " " || c === "\t") { spaced = true; i++; continue; }
    if (c === "$") { i++; continue; }
    if (/\d/.test(c) || (c === "." && /\d/.test(s[i + 1] ?? ""))) {
      const m = /^\d*\.?\d+|^\d+/.exec(s.slice(i))!;
      out.push(atom("num", m[0])); i += m[0].length; continue;
    }
    if (/[A-Za-z]/.test(c)) { out.push(atom("var", c)); i++; continue; }
    if (c === "\\") {
      const m = /^\\([A-Za-z]+|.)/.exec(s.slice(i));
      const cmd = m ? m[0] : "\\";
      if (SKIP.has(cmd)) { out.push(atom("space", cmd)); i += cmd.length; continue; }
      if (cmd === "\\begin") {
        const em = /^\\begin\{([A-Za-z*]+)\}/.exec(s.slice(i));
        if (em) {
          const env = em[1];
          const from = i + em[0].length;
          const e = findEnd(s, from, env);
          if (e >= 0) {
            const body = s.slice(from, e);
            const rows = splitTop(body, "\\\\").filter(r => r.trim() !== "").map(r => splitTop(r, "&").map(cell => parseMath(cell)));
            out.push({ id: nid(), t: "mat", env, rows });
            i = e + ("\\end{" + env + "}").length;
            continue;
          }
        }
        out.push(atom("raw", "\\begin")); i += 6; continue;
      }
      if (cmd === "\\frac" || cmd === "\\dfrac" || cmd === "\\tfrac") {
        i += cmd.length;
        const a = readGroup(), b = readGroup();
        if (a !== null && b !== null) { out.push({ id: nid(), t: "frac", cmd, num: parseMath(a), den: parseMath(b) }); continue; }
        out.push(atom("raw", cmd)); continue;
      }
      if (cmd === "\\sqrt") {
        i += cmd.length;
        if (s[i] === "[") { const e = s.indexOf("]", i); if (e > 0) { out.push(atom("raw", "\\sqrt" + s.slice(i, e + 1))); i = e + 1; const g = readGroup(); if (g !== null) { out.push({ id: nid(), t: "grp", arg: parseMath(g) }); } continue; } }
        const g = readGroup();
        if (g !== null) { out.push({ id: nid(), t: "sqrt", arg: parseMath(g) }); continue; }
        out.push(atom("raw", cmd)); continue;
      }
      if (cmd === "\\left" || cmd === "\\right") {
        i += cmd.length;
        while (s[i] === " ") i++;
        let d = s[i] ?? "";
        if (d === "\\") { const dm = /^\\([A-Za-z]+|.)/.exec(s.slice(i)); d = dm ? dm[0] : "\\"; }
        i += d.length;
        out.push(atom("paren", cmd + d)); continue;
      }
      if (WRAP_CMDS.has(cmd)) {
        const start = i; i += cmd.length;
        const g = readGroup();
        if (g !== null) {
          const whole = s.slice(start, i);
          out.push(atom(cmd === "\\text" || cmd === "\\mathrm" ? "text" : "var", whole));
          continue;
        }
        out.push(atom("raw", cmd)); continue;
      }
      if (cmd === "\\{" || cmd === "\\}") { out.push(atom("paren", cmd)); i += 2; continue; }
      i += cmd.length;
      out.push(classifyCmd(cmd)); continue;
    }
    if (c === "^" || c === "_") {
      i++;
      const arg = readScriptArg();
      out.push({ id: nid(), t: c === "^" ? "sup" : "sub", arg, braced: lastBraced }); continue;
    }
    if (c === "{") {
      const g = readGroup();
      if (g !== null) { out.push({ id: nid(), t: "grp", arg: parseMath(g) }); continue; }
      out.push(atom("raw", c)); i++; continue;
    }
    if ("()[]|".includes(c)) { out.push(atom("paren", c)); i++; continue; }
    if ("+-*/".includes(c)) { out.push(atom("op", c)); i++; continue; }
    if ("=<>".includes(c)) { out.push(atom("rel", c)); i++; continue; }
    if (c === "'") { out.push(atom("sym", "'")); i++; continue; }
    if (",;:!?.&".includes(c)) { out.push(atom("op", c)); i++; continue; }
    if (MATH_UNICODE.has(c)) {
      out.push(atom(c === "≤" || c === "≥" || c === "≠" || c === "≈" ? "rel" : "op", c)); i++; continue;
    }
    if (c.charCodeAt(0) > 127) {
      let j = i;
      while (j < s.length && s.charCodeAt(j) > 127 && !MATH_UNICODE.has(s[j])) j++;
      out.push(atom("text", s.slice(i, j))); i = j; continue;
    }
    out.push(atom("raw", c)); i++;
  }
  return raw;
}

// ---------- 組み直し ----------
function needsSpace(prev: string, next: string): boolean {
  // \cdot x のように、コマンドの直後に英字が来るときは空白が必要
  return /\\[A-Za-z]+$/.test(prev) && /^[A-Za-z]/.test(next);
}

function serializeMath(nodes: MathNode[]): string {
  let out = "";
  for (const n of nodes) {
    const piece = serializeNode(n);
    if (out && (n.sp || needsSpace(out, piece))) out += " ";
    out += piece;
  }
  return out;
}

// ^ や _ の引数。元が {…} なしで、今も1文字か1つの命令なら、{…} を付けない
function scriptArg(n: { arg: MathNode[]; braced?: boolean }): string {
  const body = serializeMath(n.arg);
  if (!n.braced && n.arg.length === 1 && (/^.$/.test(body) || /^\\[A-Za-z]+$/.test(body))) return body;
  return `{${body}}`;
}

function serializeNode(n: MathNode): string {
  switch (n.t) {
    case "atom": return n.s;
    case "frac": return `${n.cmd}{${serializeMath(n.num)}}{${serializeMath(n.den)}}`;
    case "sqrt": return `\\sqrt{${serializeMath(n.arg)}}`;
    case "sup": return `^${scriptArg(n)}`;
    case "sub": return `_${scriptArg(n)}`;
    case "grp": return `{${serializeMath(n.arg)}}`;
    case "mat":
      return `\\begin{${n.env}} ` + n.rows.map(r => r.map(cell => serializeMath(cell)).join(" & ")).join(" \\\\ ") + ` \\end{${n.env}}`;
  }
}

// ---------- 直す操作(id で指定。元の木は変えず、新しい木を返す) ----------
/** 隣り合う数字の部品を1つの数にまとめる(「1」「2」を並べたら「12」)。入れ子の中も同じ。 */
function normalizeNodes(nodes: MathNode[]): MathNode[] {
  const out: MathNode[] = [];
  for (const raw of nodes) {
    let n: MathNode = raw;
    switch (n.t) {
      case "frac": n = { ...n, num: normalizeNodes(n.num), den: normalizeNodes(n.den) }; break;
      case "sqrt": case "sup": case "sub": case "grp": n = { ...n, arg: normalizeNodes(n.arg) }; break;
      case "mat": n = { ...n, rows: n.rows.map(r => r.map(c => normalizeNodes(c))) }; break;
    }
    const prev = out[out.length - 1];
    if (prev && prev.t === "atom" && prev.k === "num" && n.t === "atom" && n.k === "num" && !prev.s.includes(".") && !n.sp) {
      out[out.length - 1] = { ...prev, s: prev.s + n.s };
    } else out.push(n);
  }
  return out;
}

type Fn = (n: MathNode) => MathNode | MathNode[] | null;

function mapNode(nodes: MathNode[], id: number, fn: Fn): MathNode[] {
  const out: MathNode[] = [];
  for (const n of nodes) {
    if (n.id === id) {
      const r = fn(n);
      if (r === null) continue;
      if (Array.isArray(r)) out.push(...r); else out.push(r);
      continue;
    }
    switch (n.t) {
      case "frac": out.push({ ...n, num: mapNode(n.num, id, fn), den: mapNode(n.den, id, fn) }); break;
      case "sqrt": case "sup": case "sub": case "grp": out.push({ ...n, arg: mapNode(n.arg, id, fn) }); break;
      case "mat": out.push({ ...n, rows: n.rows.map(r => r.map(cell => mapNode(cell, id, fn))) }); break;
      default: out.push(n);
    }
  }
  return out;
}

function findNode(nodes: MathNode[], id: number): MathNode | null {
  for (const n of nodes) {
    if (n.id === id) return n;
    let kids: MathNode[][] = [];
    if (n.t === "frac") kids = [n.num, n.den];
    else if (n.t === "sqrt" || n.t === "sup" || n.t === "sub" || n.t === "grp") kids = [n.arg];
    else if (n.t === "mat") kids = n.rows.flat();
    for (const k of kids) { const r = findNode(k, id); if (r) return r; }
  }
  return null;
}

/** 部品の中身を、入力された文字で置き換える。入力が空なら null(=削除) */
function replaceAtom(nodes: MathNode[], id: number, input: string): MathNode[] {
  const t = input.trim();
  if (!t) return mapNode(nodes, id, () => null);
  const parsed = parseMath(t);
  // 入れ替えた部品の前の空白は、そのまま残す
  return mapNode(nodes, id, old => (parsed.length ? [{ ...parsed[0], sp: old.sp }, ...parsed.slice(1)] : parsed));
}

function deleteNode(nodes: MathNode[], id: number): MathNode[] {
  return mapNode(nodes, id, () => null);
}

/** 部品の前後に、新しい部品(入力を読み込んだもの)を足す */
function insertNear(nodes: MathNode[], id: number, input: string, where: "before" | "after"): MathNode[] {
  const parsed = parseMath(input);
  if (parsed.length === 0) return nodes;
  return mapNode(nodes, id, n => (where === "before" ? [...parsed, n] : [n, ...parsed]));
}

// ---------- 候補(押して選べる入れ替え先) ----------
const CONFUSION: Record<string, string[]> = {
  "0": ["6", "8"], "1": ["7", "4"], "2": ["7", "3"], "3": ["8", "5"], "4": ["9", "1"],
  "5": ["6", "3"], "6": ["0", "5"], "7": ["1", "2"], "8": ["3", "0"], "9": ["4", "7"],
};

function alternativesFor(n: MathNode): string[] {
  if (n.t !== "atom") return [];
  if (n.k === "op") {
    const base = ["+", "-", "\\cdot", "\\times", "\\div"];
    return base.filter(x => x !== n.s);
  }
  if (n.k === "rel") return ["=", "\\ne", "<", ">", "\\le", "\\ge"].filter(x => x !== n.s);
  // 関数: 取り違えやすいもの(sin ↔ cos ↔ tan、log ↔ ln ↔ exp)
  if (n.k === "fn") {
    const trig = ["\\sin", "\\cos", "\\tan"], logs = ["\\log", "\\ln", "\\exp"];
    const group = trig.includes(n.s) ? trig : logs.includes(n.s) ? logs : [...trig, ...logs];
    return group.filter(x => x !== n.s);
  }
  if (n.k === "num") {
    if (n.s.length === 1) return CONFUSION[n.s] ?? [];
    // 複数桁: どれか1桁を、読み間違えやすい別の数字に置き換えた候補
    const out: string[] = [];
    for (let k = 0; k < n.s.length; k++) {
      for (const alt of CONFUSION[n.s[k]] ?? []) out.push(n.s.slice(0, k) + alt + n.s.slice(k + 1));
    }
    return out.slice(0, 6);
  }
  return [];
}

// ---------- 「文章 + $数式$」の行を、文章と数式に分ける ----------
type Segment = { kind: "text"; text: string } | { kind: "math"; src: string; display: boolean; orig?: string };

function splitSegments(text: string): Segment[] {
  const segs: Segment[] = [];
  const re = /\$\$([\s\S]+?)\$\$|\$([^$]+?)\$/g;
  let last = 0, m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) segs.push({ kind: "text", text: text.slice(last, m.index) });
    segs.push({ kind: "math", src: (m[1] ?? m[2]).trim(), display: m[1] !== undefined, orig: m[0] });
    last = m.index + m[0].length;
  }
  if (last < text.length) segs.push({ kind: "text", text: text.slice(last) });
  return segs;
}

function joinSegments(segs: Segment[]): string {
  return segs.map(s => s.kind === "text" ? s.text : (s.display ? `$$${s.src}$$` : `$${s.src}$`)).join("");
}

/** 数式を含まない行(解答の行が、$ なしの数式だけのとき)。全体を1つの数式として扱う */
function isPlainMathLine(text: string): boolean {
  return !/\$/.test(text) && !/[぀-ヿ一-鿿]/.test(text);
}

// orig: 元の文字列($ を含む)。直していない数式は、組み直さずに元のまま戻す(少しの書き方の違いも出さない)
type Seg =
  | { kind: "text"; text: string }
  | { kind: "math"; nodes: MathNode[]; display: boolean; bare: boolean; orig?: string; dirty?: boolean };

type MathChipEditorProps = {
  value: string;                       // いまの文字列($…$ を含むことがある)
  onChange: (next: string) => void;    // 直すたびに、組み直した文字列を返す
  renderMath: (latex: string) => ReactNode;   // 数式の表示(MathJax)
};

type Sel = { seg: number; id: number } | null;   // id = 0 は「行の最後」
type Mode = "replace" | "before" | "after";

const KEYS: { label: string; latex: string }[] = [
  ..."0123456789".split("").map(d => ({ label: d, latex: d })),
  { label: "+", latex: "+" }, { label: "−", latex: "-" }, { label: "·", latex: "\\cdot" },
  { label: "÷", latex: "\\div" }, { label: "=", latex: "=" }, { label: "(", latex: "(" },
  { label: ")", latex: ")" }, { label: "x", latex: "x" },
];

// 関数・定数のキー(sin・cos などを読み間違えたとき・書き足すときに使う)
const FN_KEYS: { label: string; latex: string }[] = [
  { label: "sin", latex: "\\sin" }, { label: "cos", latex: "\\cos" }, { label: "tan", latex: "\\tan" },
  { label: "log", latex: "\\log" }, { label: "ln", latex: "\\ln" }, { label: "exp", latex: "\\exp" },
  { label: "π", latex: "\\pi" }, { label: "e", latex: "e" }, { label: "y", latex: "y" },
];

const CHIP_HAS_JA = /[\u3040-\u30ff\u4e00-\u9fff]/;

function toSegs(value: string): Seg[] {
  const parts = splitSegments(value);
  if (parts.some(p => p.kind === "math")) {
    return parts.map<Seg>(p =>
      p.kind === "text" ? { kind: "text", text: p.text }
        : { kind: "math", nodes: parseMath(p.src), display: p.display, bare: false, orig: p.orig });
  }
  // 「$」で囲まれていない(または崩れている)行: 日本語が無ければ、全体を1つの数式として扱う
  if (value.trim() !== "" && !CHIP_HAS_JA.test(value)) {
    return [{ kind: "math", nodes: parseMath(value.replace(/\$/g, "")), display: false, bare: true, orig: value }];
  }
  return [{ kind: "text", text: value }];
}

function fromSegs(segs: Seg[]): string {
  return segs.map(s => {
    if (s.kind === "text") return s.text;
    if (!s.dirty && s.orig !== undefined) return s.orig;     // 直していない数式は、元のまま
    const body = serializeMath(s.nodes);
    return s.bare ? body : (s.display ? `$$${body}$$` : `$${body}$`);
  }).join("");
}

const CHIP_STYLE = {
  wrap: { display: "flex", flexDirection: "column", gap: 10 } as const,
  preview: { padding: "8px 12px", background: "#fafafa", border: "1px solid #e5e7eb", borderRadius: 8, overflowX: "auto" } as const,
  row: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: 4 } as const,
  chip: (sel: boolean, kind: string): CSSProperties => ({
    minWidth: 26, height: 30, padding: "0 7px", borderRadius: 6, cursor: "pointer", fontSize: 15,
    border: sel ? "2px solid #2563eb" : "1px solid #cbd5e1",
    background: sel ? "#dbeafe" : kind === "op" || kind === "rel" ? "#fff7ed" : kind === "num" ? "#fff" : "#f8fafc",
    color: "#111827",
  }),
  box: { display: "inline-flex", flexDirection: "column", gap: 3, padding: "3px 5px", border: "1px dashed #94a3b8", borderRadius: 6 } as const,
  small: { fontSize: 11, color: "#64748b" } as const,
  panel: { padding: 10, border: "1px solid #bfdbfe", background: "#eff6ff", borderRadius: 8, display: "flex", flexDirection: "column", gap: 8 } as const,
  btn: (active = false): CSSProperties => ({
    height: 30, padding: "0 10px", borderRadius: 6, cursor: "pointer", fontSize: 13,
    border: active ? "2px solid #2563eb" : "1px solid #cbd5e1", background: active ? "#dbeafe" : "#fff", color: "#111827",
  }),
};

function MathChipEditor({ value, onChange, renderMath }: MathChipEditorProps) {
  const [segs, setSegs] = useState<Seg[]>(() => toSegs(value));
  const [sel, setSel] = useState<Sel>(null);
  const [mode, setMode] = useState<Mode>("replace");
  const [draft, setDraft] = useState("");

  const commit = (next: Seg[]) => { setSegs(next); onChange(fromSegs(next)); };
  const setNodes = (si: number, f: (n: MathNode[]) => MathNode[]) =>
    commit(segs.map((s, i) => (i === si && s.kind === "math" ? { ...s, nodes: normalizeNodes(f(s.nodes)), dirty: true } : s)));

  const selected: MathNode | null = useMemo(() => {
    if (!sel || sel.id === 0) return null;
    const s = segs[sel.seg];
    return s && s.kind === "math" ? findNode(s.nodes, sel.id) : null;
  }, [sel, segs]);

  const pick = (seg: number, id: number, n: MathNode | null) => {
    setSel({ seg, id });
    setMode(id === 0 ? "after" : "replace");
    setDraft(n && n.t === "atom" && (n.k === "num" || n.k === "var" || n.k === "text") ? n.s : "");
  };

  const applyKey = (latex: string) => {
    if (!sel) return;
    if (sel.id === 0) { setNodes(sel.seg, ns => [...ns, ...parseMath(latex)]); return; }
    if (mode === "replace") setNodes(sel.seg, ns => replaceAtom(ns, sel.id, latex));
    else setNodes(sel.seg, ns => insertNear(ns, sel.id, latex, mode));
    setSel(null);          // 直したら選択を外す(部品の番号が変わるため)
  };

  const renderNodes = (nodes: MathNode[], si: number): ReactNode => (
    <span style={CHIP_STYLE.row}>
      {nodes.map(n => renderNode(n, si))}
    </span>
  );

  const renderNode = (n: MathNode, si: number): ReactNode => {
    const isSel = !!sel && sel.seg === si && sel.id === n.id;
    switch (n.t) {
      case "atom":
        if (n.k === "space") return null;      // 空白の命令は、部品として見せない(組み直すときに戻す)
        return (
          <button key={n.id} type="button" style={CHIP_STYLE.chip(isSel, n.k)} onClick={() => pick(si, n.id, n)}>
            {labelOf(n)}
          </button>
        );
      case "frac":
        return (
          <span key={n.id} style={CHIP_STYLE.box}>
            <span style={CHIP_STYLE.small}>分数(上)</span>{renderNodes(n.num, si)}
            <span style={CHIP_STYLE.small}>分数(下)</span>{renderNodes(n.den, si)}
          </span>
        );
      case "sqrt":
        return <span key={n.id} style={CHIP_STYLE.box}><span style={CHIP_STYLE.small}>√の中</span>{renderNodes(n.arg, si)}</span>;
      case "sup":
        return <span key={n.id} style={CHIP_STYLE.box}><span style={CHIP_STYLE.small}>累乗</span>{renderNodes(n.arg, si)}</span>;
      case "sub":
        return <span key={n.id} style={CHIP_STYLE.box}><span style={CHIP_STYLE.small}>添字</span>{renderNodes(n.arg, si)}</span>;
      case "grp":
        return <span key={n.id} style={CHIP_STYLE.box}>{renderNodes(n.arg, si)}</span>;
      case "mat":
        return (
          <span key={n.id} style={CHIP_STYLE.box}>
            <span style={CHIP_STYLE.small}>行列</span>
            {n.rows.map((row, r) => (
              <span key={r} style={CHIP_STYLE.row}>
                {row.map((cell, c) => (
                  <span key={c} style={{ ...CHIP_STYLE.box, borderStyle: "solid", borderColor: "#e2e8f0" }}>{renderNodes(cell, si)}</span>
                ))}
              </span>
            ))}
          </span>
        );
    }
  };

  const alts = selected ? alternativesFor(selected) : [];
  const altLabel = (l: string) => { const p = parseMath(l); return p.length ? labelOf(p[0]) : l; };
  const canText = selected && selected.t === "atom" && (selected.k === "num" || selected.k === "var" || selected.k === "text");

  return (
    <div style={CHIP_STYLE.wrap}>
      {segs.map((s, si) => s.kind === "text" ? (
        <input key={si} type="text" value={s.text}
          onChange={(e: { target: { value: string } }) => commit(segs.map((x, i) => (i === si ? { kind: "text", text: e.target.value } : x)))}
          style={{ padding: "6px 8px", border: "1px solid #cbd5e1", borderRadius: 6, fontSize: 14 }} />
      ) : (
        <div key={si} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={CHIP_STYLE.preview}>{renderMath(serializeMath(s.nodes))}</div>
          <div style={CHIP_STYLE.row}>
            {renderNodes(s.nodes, si)}
            <button type="button" style={CHIP_STYLE.chip(!!sel && sel.seg === si && sel.id === 0, "end")} onClick={() => pick(si, 0, null)}
              title="行の最後に付け足す">＋</button>
          </div>
        </div>
      ))}

      {sel && (
        <div style={CHIP_STYLE.panel}>
          <div style={{ fontSize: 13 }}>
            {sel.id === 0 ? "行の最後に付け足します" : <>選んだ部品: <b>{selected ? labelOf(selected) : ""}</b></>}
          </div>
          {selected && (
            <div style={CHIP_STYLE.row}>
              {(["replace", "before", "after"] as Mode[]).map(m => (
                <button key={m} type="button" style={CHIP_STYLE.btn(mode === m)} onClick={() => setMode(m)}>
                  {m === "replace" ? "これを入れ替える" : m === "before" ? "この前に入れる" : "この後ろに入れる"}
                </button>
              ))}
              <button type="button" style={{ ...CHIP_STYLE.btn(), color: "#b91c1c" }}
                onClick={() => { setNodes(sel.seg, ns => deleteNode(ns, sel.id)); setSel(null); }}>
                削除
              </button>
            </div>
          )}
          {alts.length > 0 && mode === "replace" && (
            <div style={CHIP_STYLE.row}>
              <span style={CHIP_STYLE.small}>読み間違えやすい候補:</span>
              {alts.map(a => <button key={a} type="button" style={CHIP_STYLE.chip(false, "num")} onClick={() => applyKey(a)}>{altLabel(a)}</button>)}
            </div>
          )}
          {canText && mode === "replace" && (
            <div style={CHIP_STYLE.row}>
              <input type="text" value={draft} onChange={(e: { target: { value: string } }) => setDraft(e.target.value)}
                style={{ width: 120, padding: "4px 6px", border: "1px solid #cbd5e1", borderRadius: 6 }} />
              <button type="button" style={CHIP_STYLE.btn()} onClick={() => applyKey(draft)}>この文字に直す</button>
            </div>
          )}
          <div style={CHIP_STYLE.row}>
            {KEYS.map(k => <button key={k.label} type="button" style={CHIP_STYLE.chip(false, "num")} onClick={() => applyKey(k.latex)}>{k.label}</button>)}
          </div>
          <div style={CHIP_STYLE.row}>
            {FN_KEYS.map(k => <button key={k.label} type="button" style={CHIP_STYLE.chip(false, "fn")} onClick={() => applyKey(k.latex)}>{k.label}</button>)}
          </div>
        </div>
      )}
    </div>
  );
}

function blocksToMarkdown(blocks: EditableBlock[]): string {
  const lines: string[] = [];
  for (const block of blocks) {
    if (block.text.trim().toLowerCase() === "none") continue;
    switch (block.tag) {
      case "header_info":   lines.push(`**${block.text}**`); break;
      case "main_question": lines.push(`## ${block.text}`); break;
      case "sub_question":  lines.push(`### ${block.text}`); break;
      case "qa_pair":       lines.push(`### ${block.text}`); break;
      case "question":      lines.push(`### ${block.text}`); break;
      case "solution": {
        const t = block.text.trim();
        const inner = normalizeSolutionText(t);
        if (inner.includes('\\hline')) {
          lines.push(`<div class="math-display">\\[${inner}\\]</div>`);
        } else if (isSolutionMath(t)) {
          lines.push(`$$\n${inner}\n$$`);
        } else {
          lines.push(`<p class="nb-solution-inline-text">${t}</p>`);
        }
        break;
      }
      case "memo":            lines.push(`> ${block.text}`); break;
      case "scratchpad":      break;
      case "visuals":         lines.push(`[図: ${block.text}]`); break;
      case "self_correction": lines.push(`> ${block.text}`); break;
    }
  }
  return lines.join("\n\n");
}

function StepEvalBadge({ evaluation }: { evaluation: SolutionEvaluation }) {
  const [showComment, setShowComment] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!showComment) return;
    const handleClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setShowComment(false);
        const section = document.getElementById("recommend-section");
        if (section) setTimeout(() => section.scrollIntoView({ behavior: "smooth", block: "start" }), 300);
      }
    };
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, [showComment]);

  if (evaluation.is_correct == null) {
    return <span className="nb-eval-badge nb-eval-unknown" title="自動では判定できませんでした">?</span>;
  }

  if (evaluation.is_correct) {
    return <span className="nb-eval-badge nb-eval-correct" title="正しい解答です">✓</span>;
  }

  return (
    <span ref={wrapRef} className="nb-eval-wrap">
      <button type="button" className="nb-eval-badge nb-eval-incorrect"
        onClick={() => {
          const willClose = showComment;
          setShowComment(v => !v);
          if (willClose && evaluation.comment) {
            const section = document.getElementById("recommend-section");
            if (section) setTimeout(() => section.scrollIntoView({ behavior: "smooth", block: "start" }), 300);
          }
        }}
        title="クリックで演習問題へ">✕</button>
      {showComment && evaluation.comment && (
        <span className="nb-eval-comment">
          <span className="nb-eval-comment-arrow" />
          💡 <MathJax text={evaluation.comment} untrusted />
        </span>
      )}
    </span>
  );
}

// 採点の根拠: AIの推定のときだけ小さく示す
function BasisTag({ evaluation }: { evaluation: ProblemEvaluation }) {
  const e = evaluation as ProblemEvaluation & { verification_method?: string; confidence?: string };
  if (e.is_correct == null || !e.verification_method) return null;
  const computed = /rule|deterministic|sympy|plugin|calc/i.test(e.verification_method);
  // 計算で確かめた場合は何も出さない(これが普通の状態)。計算できず、AIが判断したときだけ示す
  if (computed) return null;
  return (
    <span className="nb-basis nb-basis-ai" title="計算では確かめられず、AIが判断しました。間違いを含むことがあります">
      AIの推定
    </span>
  );
}

function ProblemEvalBadge({ evaluation }: { evaluation: ProblemEvaluation }) {
  return (
    <span className="nb-problem-badge-group">
      <ProblemEvalBadgeCore evaluation={evaluation} />
      <BasisTag evaluation={evaluation} />
    </span>
  );
}

function ProblemEvalBadgeCore({ evaluation }: { evaluation: ProblemEvaluation }) {
  const [showComment, setShowComment] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!showComment) return;
    const handleClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setShowComment(false);
        const section = document.getElementById("recommend-section");
        if (section) setTimeout(() => section.scrollIntoView({ behavior: "smooth", block: "start" }), 300);
      }
    };
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, [showComment]);

  if (evaluation.is_correct == null) {
    return <span className="nb-problem-badge nb-problem-unknown" title="自動では判定できませんでした">判定不能</span>;
  }

  if (evaluation.is_correct && evaluation.is_complete) {
    return <span className="nb-problem-badge nb-problem-correct" title="正しく完結しています">✅ 正解</span>;
  }

  if (evaluation.is_complete && !evaluation.is_correct) {
    return (
      <span ref={wrapRef} className="nb-eval-wrap">
        <button type="button" className="nb-problem-badge nb-problem-incorrect"
          onClick={() => {
            const willClose = showComment;
            setShowComment(v => !v);
            if (willClose && evaluation.comment) {
              const section = document.getElementById("recommend-section");
              if (section) setTimeout(() => section.scrollIntoView({ behavior: "smooth", block: "start" }), 300);
            }
          }}>❌ 不正解</button>
        {showComment && evaluation.comment && (
          <span className="nb-eval-comment nb-eval-comment-problem">
            <span className="nb-eval-comment-arrow" />💡 <MathJax text={evaluation.comment} untrusted />
          </span>
        )}
      </span>
    );
  }

  return (
    <span ref={wrapRef} className="nb-eval-wrap">
      <button type="button" className="nb-problem-badge nb-problem-incomplete"
        onClick={() => {
          const willClose = showComment;
          setShowComment(v => !v);
          if (willClose && evaluation.comment) {
            const section = document.getElementById("recommend-section");
            if (section) setTimeout(() => section.scrollIntoView({ behavior: "smooth", block: "start" }), 300);
          }
        }}>⚠️ 未完結</button>
      {showComment && evaluation.comment && (
        <span className="nb-eval-comment nb-eval-comment-problem">
          <span className="nb-eval-comment-arrow" />💡 <MathJax text={evaluation.comment} untrusted />
        </span>
      )}
    </span>
  );
}

function VisualCard({ documentId, visualFile, alt, onFail, visualUrl }: {
  documentId: string;
  visualFile: string;
  visualUrl?: (file: string) => string;
  alt: string;
  onFail?: () => void;
}) {
  const [blobUrl, setBlobUrl] = useState<string | null>(null);

  useEffect(() => {
    let objectUrl: string | null = null;
    apiClient.get(visualUrl ? visualUrl(visualFile) : `/notes/documents/${documentId}/visuals/${visualFile}`, { responseType: "blob" })
      .then(res => {
        objectUrl = URL.createObjectURL(res.data);
        setBlobUrl(objectUrl);
      })
      .catch(err => {
        console.error("visual fetch error:", err);
        onFail?.();   // 取得できない図は、右の欄ごと隠す(空の余白を残さない)
      });
    return () => { if (objectUrl) URL.revokeObjectURL(objectUrl); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentId, visualFile]);

  return (
    <div className="nb-visual-card">
      {blobUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={blobUrl} alt={alt} className="nb-visual-img" />
      ) : (
        <div style={{ width: "100%", aspectRatio: "2/1", background: "#f1efe8", borderRadius: "2px" }} />
      )}
    </div>
  );
}

// ── 右の余白のメモを、関係する行のすぐ下に出す ───────────────
// メモ(side_blocks の memo)と本文のブロックは、どちらも、ノート画像の上下方向の位置(0〜1000)を持つ。
// メモの縦の位置に、いちばん近い本文のブロックを探し、そのブロックの直下に出す。
function yRangeOf(box: unknown): [number, number] | null {
  if (!Array.isArray(box) || box.length < 1) return null;
  const nums = box.map(Number);
  if (nums.some(n => !Number.isFinite(n))) return null;
  const a = nums[0];
  const b = nums.length >= 3 ? nums[2] : nums[0];
  return a <= b ? [a, b] : [b, a];
}

type MemoPlacement = {
  byBlock: Map<number, SideBlock[]>; // 本文のブロック番号 → その直下に出すメモ
  before: Map<number, SideBlock[]>;  // 本文のブロック番号 → その直前に出すメモ(メモが、そのブロックより上にあるとき)
  rest: SideBlock[];                 // 位置が分からないメモ(本文の最後に出す)
  all: SideBlock[];                  // すべてのメモ(上から下の順。位置の情報を使わない表示用)
};

function placeMemos(blocks: Block[], sideBlocks: SideBlock[]): MemoPlacement {
  const memos = sideBlocks.filter(b => b.tag === "memo" && !!b.text && b.text.trim() !== "");
  const byBlock = new Map<number, SideBlock[]>();
  const before = new Map<number, SideBlock[]>();
  const rest: SideBlock[] = [];
  if (memos.length === 0) return { byBlock, before, rest, all: [] };

  // メモをぶら下げられる本文のブロック(非表示の下書き・図・メモ自身は除く)
  const anchors: { index: number; range: [number, number] }[] = [];
  blocks.forEach((blk, index) => {
    if (blk.tag === "scratchpad" || blk.tag === "visuals" || blk.tag === "memo") return;
    const range = yRangeOf((blk as { box?: unknown }).box);
    if (range) anchors.push({ index, range });
  });

  // メモは、上から下の順にする
  const sorted = [...memos].sort((m, n) => (yRangeOf(m.box)?.[0] ?? Infinity) - (yRangeOf(n.box)?.[0] ?? Infinity));
  for (const memo of sorted) {
    const range = yRangeOf(memo.box);
    if (!range || anchors.length === 0) {
      rest.push(memo);
      continue;
    }
    const cy = (range[0] + range[1]) / 2;
    let best = anchors[0];
    let bestDist = Infinity;
    for (const a of anchors) {
      // 範囲の中なら 0。外なら、いちばん近い端までの距離
      const dist = cy >= a.range[0] && cy <= a.range[1] ? 0 : Math.min(Math.abs(cy - a.range[0]), Math.abs(cy - a.range[1]));
      if (dist < bestDist) { best = a; bestDist = dist; }
    }
    // メモが、いちばん近いブロックより上にあるときは、そのブロックの直前に出す(例: 本文の先頭の公式)
    const target = cy < best.range[0] ? before : byBlock;
    const list = target.get(best.index) ?? [];
    list.push(memo);
    target.set(best.index, list);
  }
  return { byBlock, before, rest, all: [...sorted.filter(m => !rest.includes(m)), ...rest] };
}

function InlineMemo({ memo }: { memo: SideBlock }) {
  // 「⇐」「←」は、右の余白から行を指していた矢印なので、行の直下に出すときは外す
  const text = memo.text.replace(/^\s*[⇐⇦⬅←]+\s*/, "");
  return (
    <div className="nb-inline-memo" role="note">
      <span className="nb-memo-icon">📝</span>
      <span className="nb-inline-memo-text">
        <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(text)}</BetterMathJax>
      </span>
    </div>
  );
}

function renderMemos(list: SideBlock[]): ReactNode {
  return list.map((m, k) => <InlineMemo key={`memo-${k}`} memo={m} />);
}

function SideLane({ sideBlocks, documentId, leftHeight, onVisualFail, visualUrl }: {
  sideBlocks: SideBlock[];
  documentId: string;
  visualUrl?: (file: string) => string;
  leftHeight: number;
  onVisualFail?: (file: string) => void;
}) {
  if (sideBlocks.length === 0) return null;

  return (
    <div className="nb-side-lane">
      {sideBlocks.map((block, i) => {
        const ymin = block.box ? block.box[0] : null;
        const topPx = ymin !== null && leftHeight > 0
          ? (ymin / 1000) * leftHeight
          : null;

        const style: React.CSSProperties = topPx !== null
          ? { position: "absolute", top: `${topPx}px`, left: "10px", right: "10px" }
          : { position: "relative", marginBottom: "12px" };

        if (block.tag === "visuals" && block.visual_file) {
          return (
            <div key={i} style={style}>
              <VisualCard documentId={documentId} visualFile={block.visual_file} alt={block.text} visualUrl={visualUrl}
                onFail={() => onVisualFail?.(block.visual_file as string)} />
            </div>
          );
        }
        return null; // メモは、本文の行の直下に出す(InlineMemo)
      })}
    </div>
  );
}

export function NoteBook({
  markdown,
  blocks,
  sideBlocks = [],
  documentId,
  originalImageUrl,
  solutionEvaluations = [],
  problemEvaluations = [],
  onEvaluationUpdate,
  onReEvaluated,
  onBlocksSaved,
  readOnly = false,
  visualUrl,
}: Props) {
  const [editableBlocks, setEditableBlocks] = useState<EditableBlock[]>([]);
  const [editMode, setEditMode] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");
  const [saving, setSaving] = useState(false);
  const [savedMessage, setSavedMessage] = useState(false);
  // 保存に失敗したままか(画面に出して、もう一度保存できるようにする)
  const [saveError, setSaveError] = useState(false);
  // 削除でブロックの番号が詰まったあと、採点結果の位置を合わせたことを知らせる
  const [evalShifted, setEvalShifted] = useState(false);
  // 保存は1件ずつ順番に行う(並行して送ると、古い内容があとから届いて上書きしてしまう)
  const saveQueueRef = useRef<Promise<unknown>>(Promise.resolve());
  const pendingSavesRef = useRef(0);
  // 最後に保存できたブロックのタグの並び。これが変わったら、サーバー側が採点結果を消すので、画面も消す
  const savedTagsRef = useRef<string[] | null>(null);
  const savedTextsRef = useRef<string[] | null>(null);   // 最後に保存した(または受け取った)各行の本文
  // 親に渡した(保存できた)ブロック。親から同じものが戻ってきたときは、画面を作り直さない
  // (作り直すと、保存の順番待ちの間に直した内容が、いったん消えて見えるため)
  const reportedBlocksRef = useRef<string | null>(null);
  const [reEvaluating, setReEvaluating] = useState(false);
  const [reEvalStage, setReEvalStage] = useState<"saving" | "grading">("saving");
  const [reEvalSeconds, setReEvalSeconds] = useState(0);
  const [reEvalResult, setReEvalResult] = useState<
    | { kind: "done"; ok: number; ng: number; unk: number; prevNg: number | null }
    | { kind: "error"; message?: string }
    | null
  >(null);
  const [renderKey, setRenderKey] = useState(0);
  const [viewMode, setViewMode] = useState<"digital" | "original">("digital");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const paperRef = useRef<HTMLDivElement>(null);
  const [paperHeight, setPaperHeight] = useState(0);

  const [currentSolutionEvals, setCurrentSolutionEvals] = useState<SolutionEvaluation[]>(solutionEvaluations);
  const [currentProblemEvals, setCurrentProblemEvals] = useState<ProblemEvaluation[]>(problemEvaluations);
  // 保存(非同期)のあとで、その時点の採点結果を読むため
  const evalsRef = useRef({ sol: currentSolutionEvals, prob: currentProblemEvals });
  evalsRef.current = { sol: currentSolutionEvals, prob: currentProblemEvals };

  useEffect(() => { setCurrentSolutionEvals(solutionEvaluations); }, [solutionEvaluations]);
  useEffect(() => { setCurrentProblemEvals(problemEvaluations); }, [problemEvaluations]);

  useEffect(() => {
    if (!paperRef.current) return;
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) setPaperHeight(entry.contentRect.height);
    });
    observer.observe(paperRef.current);
    return () => observer.disconnect();
  }, []);

  const stepEvalMap = useMemo(() => new Map<number, StepEvalWithRows>(
    currentSolutionEvals.map(e => [e.block_index, e as StepEvalWithRows])
  ), [currentSolutionEvals]);

  const problemEvalMap = useMemo(() => new Map<number, ProblemEvaluation>(
    currentProblemEvals.map(e => [e.question_index, e])
  ), [currentProblemEvals]);

  // AIサーバーが付けたブロック番号があれば、それで位置を決める(見出しの数え方に左右されない)
  const problemEvalByBlock = useMemo(() => {
    const m = new Map<number, ProblemEvaluation>();
    for (const e of currentProblemEvals as ProblemEvalWithBlock[]) {
      if (typeof e.block_index === "number" && e.block_index >= 0) m.set(e.block_index, e);
    }
    return m;
  }, [currentProblemEvals]);
  const hasBlockIndex = problemEvalByBlock.size > 0;

  // 余白のメモを、本文のどの行の下に出すか
  const memoPlacement = useMemo(() => placeMemos(editableBlocks, sideBlocks), [editableBlocks, sideBlocks]);

  useEffect(() => {
    if (blocks?.length > 0) {
      const sig = JSON.stringify(blocks.map(({ tag, text, box }) => ({ tag, text, box })));
      if (sig === reportedBlocksRef.current) return;
      savedTagsRef.current = blocks.map(b => b.tag);
      savedTextsRef.current = blocks.map(b => b.text);
      setEditableBlocks(blocks.map((b, i) => ({ ...b, id: `block-${i}` })));
    }
  }, [blocks]);

  const startEdit = (block: EditableBlock) => {
    setEditingId(block.id);
    setEditingText(block.text);
    setTimeout(() => { textareaRef.current?.focus(); textareaRef.current?.select(); }, 50);
  };

  // 保存を順番待ちの列に入れる。成功したら true、失敗したら false を返す(画面にも失敗を出す)
  const saveBlocks = useCallback((updated: EditableBlock[], silent = false): Promise<boolean> => {
    const payload = updated.map(({ tag, text, box }) => ({ tag, text, box }));
    pendingSavesRef.current += 1;
    setSaving(true);
    const run = saveQueueRef.current.then(async () => {
      try {
        await updateNoteDocument(documentId, payload);
        reportedBlocksRef.current = JSON.stringify(payload);
        onBlocksSaved?.(payload as Block[]);
        // ブロックの数やタグの並びが変わると、サーバー側(LMS と note の両方)は採点結果を消す。
        // 位置がずれた採点結果を画面に残すと、開き直したときに表示が食い違うので、画面も消す
        const tags = payload.map(b => b.tag);
        const prev = savedTagsRef.current;
        const prevTexts = savedTextsRef.current;
        savedTagsRef.current = tags;
        savedTextsRef.current = payload.map(b => b.text);
        if (prev && (prev.length !== tags.length || prev.some((t, i) => t !== tags[i]))) {
          setCurrentSolutionEvals(cur => (cur.length > 0 ? [] : cur));
          setCurrentProblemEvals(cur => (cur.length > 0 ? [] : cur));
          onEvaluationUpdate?.([], []);
          setEvalShifted(true);
        } else if (prevTexts) {
          // 並びは同じで、本文だけ直した行は、その行の採点結果を消す(サーバー側も同じ)。
          // 残すと、行ごとの表示(rows)に、直す前の式が出続ける
          const changed = new Set(payload.map((b, i) => (b.text !== prevTexts[i] ? i : -1)).filter(i => i >= 0));
          if (changed.size > 0) {
            const cur = evalsRef.current.sol;
            const kept = cur.filter(e => !(typeof e.block_index === "number" && changed.has(e.block_index)));
            if (kept.length !== cur.length) {
              setCurrentSolutionEvals(kept);
              onEvaluationUpdate?.(kept, evalsRef.current.prob);
            }
          }
        }
        return true;
      } catch (e) {
        console.error("保存に失敗しました", e);
        return false;
      }
    });
    saveQueueRef.current = run;
    return run.then(ok => {
      pendingSavesRef.current -= 1;
      if (pendingSavesRef.current === 0) setSaving(false);
      if (ok) {
        setSaveError(false);
        if (!silent) {
          setSavedMessage(true);
          setTimeout(() => setSavedMessage(false), 2000);
        }
      } else {
        setSaveError(true);
      }
      return ok;
    });
  }, [documentId, onEvaluationUpdate, onBlocksSaved]);

  const commitEdit = useCallback(async () => {
    if (!editingId) return;
    const updated = editableBlocks.map(b => b.id === editingId ? { ...b, text: editingText } : b);
    setEditableBlocks(updated);
    setEditingId(null);
    setRenderKey(k => k + 1);
    await saveBlocks(updated);
  }, [editingId, editingText, editableBlocks, saveBlocks]);

  const deleteBlock = async (id: string) => {
    const idx = editableBlocks.findIndex(b => b.id === id);
    if (idx < 0) return;
    const updated = editableBlocks.filter(b => b.id !== id);
    setEditableBlocks(updated);
    setRenderKey(k => k + 1);
    // 採点結果は、ブロックの位置で行に結び付いている。構造が変わると、保存のときに採点結果も消える(saveBlocks)
    await saveBlocks(updated);
  };

  const changeTag = useCallback(async (id: string, newTag: Block["tag"]) => {
    const updated = editableBlocks.map(b => b.id === id ? { ...b, tag: newTag } : b);
    setEditableBlocks(updated);
    await saveBlocks(updated);
  }, [editableBlocks, saveBlocks]);

  // 再評価中は経過時間を数える(待っていることが分かるように)
  useEffect(() => {
    if (!reEvaluating) return;
    setReEvalSeconds(0);
    const timer = setInterval(() => setReEvalSeconds(n => n + 1), 1000);
    return () => clearInterval(timer);
  }, [reEvaluating]);

  // 結果の表示は、しばらくしたら自動で消す(エラーは残す)
  useEffect(() => {
    if (reEvalResult?.kind !== "done") return;
    const timer = setTimeout(() => setReEvalResult(null), 12000);
    return () => clearTimeout(timer);
  }, [reEvalResult]);

  const countProblems = (evals: ProblemEvaluation[]) => ({
    ok: evals.filter(e => e.is_correct === true).length,
    ng: evals.filter(e => e.is_correct === false).length,
    unk: evals.filter(e => e.is_correct !== true && e.is_correct !== false).length,
  });

  const saveAndReEvaluate = useCallback(async () => {
    if (editableBlocks.length === 0 || reEvaluating) return;
    const before = currentProblemEvals && currentProblemEvals.length > 0
      ? countProblems(currentProblemEvals) : null;
    setReEvalResult(null);
    setReEvalStage("saving");
    // 開いたままの式の編集も、捨てずに反映してから保存する
    let current = editableBlocks;
    if (editingId) {
      current = editableBlocks.map(b => (b.id === editingId ? { ...b, text: editingText } : b));
      setEditableBlocks(current);
      setRenderKey(k => k + 1);
    }
    setEditingId(null);
    setReEvaluating(true);
    let succeeded = false;
    try {
      const blocksPayload = current.map(({ tag, text, box }) => ({ tag, text, box }));
      // 順番待ちの保存が終わってから、最新の内容を保存する(失敗したら、再評価には進まない)
      const saved = await saveBlocks(current, true);
      if (!saved) throw new Error("保存に失敗しました");
      setReEvalStage("grading");
      const result = await reEvaluateNoteDocument(documentId, blocksPayload);
      setCurrentSolutionEvals(result.solution_evaluations);
      setCurrentProblemEvals(result.problem_evaluations);
      onEvaluationUpdate?.(result.solution_evaluations, result.problem_evaluations);
      onReEvaluated?.(result);
      setRenderKey(k => k + 1);
      const after = countProblems(result.problem_evaluations || []);
      setReEvalResult({ kind: "done", ...after, prevNg: before ? before.ng : null });
      setEvalShifted(false);
      succeeded = true;
    } catch (e) {
      console.error("再評価に失敗しました", e);
      // 採点中の変更(409)・長すぎる(413)・採点できない式(422)・混雑(429)は、サーバーが返した理由をそのまま見せる
      const res = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
      const detail = res && [409, 413, 422, 429].includes(res.status ?? 0) && typeof res.data?.detail === "string"
        ? res.data.detail : undefined;
      setReEvalResult({ kind: "error", message: detail });
    } finally {
      setReEvaluating(false);
      // 失敗したときは編集画面に残す(直した内容を失わないように)
      if (succeeded) setEditMode(false);
    }
  }, [documentId, editableBlocks, editingId, editingText, onEvaluationUpdate, onReEvaluated, reEvaluating, currentProblemEvals, saveBlocks]);

  // 編集画面の一覧でも、LaTeX ではなく描画された数式で見せる
  const renderBlockText = (b: EditableBlock) => {
    const t = b.text.trim();
    if (b.tag === "solution" && isSolutionMath(t)) {
      return <BetterMathJax dynamic hideUntilTypeset="first">{`$$${normalizeSolutionText(t)}$$`}</BetterMathJax>;
    }
    return <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(b.text)}</BetterMathJax>;
  };

  const currentMarkdown = editableBlocks.length > 0 ? blocksToMarkdown(editableBlocks) : markdown;

  const renderNormalView = () => {
    // 採点結果がなくても、ブロックがあれば、採点ありと同じく1ブロックずつ描画する(Markdown を通さない)。
    // Markdown を通すと、学生の文を HTML として扱わない設定(untrusted)のため、文章の解答行や表が消え、
    // 行列の改行(\\)や \{ \} も崩れる。○×の印は、採点結果があるブロックにだけ出る
    if (editableBlocks.length === 0) {
      return (
        <MathJaxSetup>
          <div key={renderKey}>
            <MathJax text={currentMarkdown} untrusted protectMath />
            {renderMemos(memoPlacement.all)}
          </div>
        </MathJaxSetup>
      );
    }

    let questionIndex = -1;
    return (
      <MathJaxSetup>
        <div key={renderKey}>
          {editableBlocks.map((block, i) => {
            const element = (() => {

            if (block.tag === "header_info") {
              return (
                <div key={block.id} className="nb-header-info-row">
                  <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(block.text)}</BetterMathJax>
                </div>
              );
            }

            if (block.tag === "main_question") {
              return (
                <div key={block.id} className="nb-main-question-row">
                  <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(block.text)}</BetterMathJax>
                </div>
              );
            }

            if (block.tag === "sub_question" || block.tag === "question") {
              questionIndex += 1;
              const problemEval = hasBlockIndex ? problemEvalByBlock.get(i) : problemEvalMap.get(questionIndex);
              return (
                <div key={block.id} className="nb-question-row">
                  <div className="nb-question-content">
                    <h3 className="nb-question-heading">
                      <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(block.text)}</BetterMathJax>
                    </h3>
                  </div>
                  {problemEval && <div className="nb-question-eval"><ProblemEvalBadge evaluation={problemEval} /></div>}
                </div>
              );
            }

            if (block.tag === "qa_pair") {
              questionIndex += 1;
              const problemEval = hasBlockIndex ? problemEvalByBlock.get(i) : problemEvalMap.get(questionIndex);
              const eqIndex = block.text.lastIndexOf("=");
              const qPart = eqIndex >= 0 ? block.text.slice(0, eqIndex).trim() : block.text;
              const aPart = eqIndex >= 0 ? block.text.slice(eqIndex + 1).trim() : "";
              const qPartClean = qPart.replace(/\$/g, "").trim();
              const aPartClean = aPart.replace(/\$/g, "").trim();
              return (
                <div key={block.id}>
                  <div className="nb-question-row">
                    <div className="nb-question-content">
                      <h3 className="nb-question-heading">
                        <BetterMathJax dynamic hideUntilTypeset="first" inline>{`$${qPartClean} =$`}</BetterMathJax>
                      </h3>
                    </div>
                    {problemEval && <div className="nb-question-eval"><ProblemEvalBadge evaluation={problemEval} /></div>}
                  </div>
                  <div className="nb-solution-row">
                    <div className="nb-solution-content">
                      <BetterMathJax dynamic hideUntilTypeset="first">{`$$${aPartClean}$$`}</BetterMathJax>
                    </div>
                  </div>
                </div>
              );
            }

            if (block.tag === "solution") {
              const t = block.text.trim();
              const math = isSolutionMath(t);
              const inner = normalizeSolutionText(t);
              const stepEval = stepEvalMap.get(i);
              if (stepEval?.rows && stepEval.rows.length >= 2) {
                return (
                  <div key={block.id}>
                    {stepEval.rows.map((row, k) => {
                      const rt = row.latex.trim();
                      const hasJa = /[\u3040-\u30ff\u4e00-\u9fff]/.test(rt);
                      return (
                        <div key={k} className="nb-solution-row">
                          <div className="nb-solution-content">
                            {hasJa
                              ? <InlineMathText text={rt} />
                              : <BetterMathJax dynamic hideUntilTypeset="first">{`$$${normalizeSolutionText(rt)}$$`}</BetterMathJax>}
                          </div>
                          <div className="nb-solution-eval">
                            <StepEvalBadge evaluation={{ ...stepEval, is_correct: row.is_correct, comment: row.comment ?? null } as SolutionEvaluation} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                );
              }
              return (
                <div key={block.id} className="nb-solution-row">
                  <div className="nb-solution-content">
                    {math
                      ? <BetterMathJax dynamic hideUntilTypeset="first">{`$$${inner}$$`}</BetterMathJax>
                      : <InlineMathText text={t} />}
                  </div>
                  {stepEval && stepEval.step_kind !== "text" && <div className="nb-solution-eval"><StepEvalBadge evaluation={stepEval} /></div>}
                </div>
              );
            }

            if (block.tag === "scratchpad") return null;

            if (block.tag === "self_correction") {
              return (
                <div key={block.id} className="nb-self-correction-row">
                  <span className="nb-memo-icon">✏️</span>
                  <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(block.text)}</BetterMathJax>
                </div>
              );
            }

            return (
              <div key={block.id}>
                <BetterMathJax dynamic hideUntilTypeset="first" inline>{wrapBareScripts(block.text)}</BetterMathJax>
              </div>
            );
            })();
            const memosBefore = memoPlacement.before.get(i);
            const memosHere = memoPlacement.byBlock.get(i);
            return (
              <Fragment key={block.id}>
                {memosBefore && renderMemos(memosBefore)}
                {element}
                {memosHere && renderMemos(memosHere)}
              </Fragment>
            );
          })}
          {memoPlacement.rest.length > 0 && renderMemos(memoPlacement.rest)}
        </div>
      </MathJaxSetup>
    );
  };

  const correctCount = currentSolutionEvals.filter(e => e.is_correct === true).length;
  const incorrectCount = currentSolutionEvals.filter(e => e.is_correct === false).length;
  // 説明の文章(text)は、○×の対象ではないので、「判定不能」に数えない
  const unknownCount = currentSolutionEvals.filter(
    e => e.is_correct == null && (e as StepEvalWithRows).step_kind !== "text"
  ).length;
  const completeCount = currentProblemEvals.filter(e => e.is_complete && e.is_correct === true).length;
  // 右の欄は、表示できる図があるときだけ出す(メモは、本文の行の直下に出す)
  const [failedVisuals, setFailedVisuals] = useState<string[]>([]);
  const hasVisuals = sideBlocks.some(b =>
    b.tag === "visuals" && !!b.visual_file && !failedVisuals.includes(b.visual_file)
  );

  return (
    <>
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Noto+Serif+JP:wght@400;500;600&family=Inter:wght@400;500&display=swap');

        .nb-card {
          background: #ffffff;
          border: 0.5px solid rgba(0,0,0,0.08);
          border-radius: 12px;
          box-shadow: 0 1px 3px rgba(0,0,0,0.02);
          position: relative;
          overflow: hidden;
          animation: nb-fade-in 0.5s cubic-bezier(0.22,1,0.36,1);
        }
        @keyframes nb-fade-in {
          from { opacity:0; transform:translateY(8px); }
          to   { opacity:1; transform:translateY(0); }
        }
        .nb-header {
          display: flex; align-items: center; justify-content: space-between;
          padding: 14px 20px;
          border-bottom: 1px solid rgba(0,0,0,0.08);
          background: #f3f2ee;
        }
        .nb-header-title {
          font-family: 'Inter', system-ui, sans-serif; font-size: 15px; font-weight: 600;
          color: #1a1a1a; letter-spacing: 0.02em;
          display: flex; align-items: center; gap: 10px;
        }
        .nb-header-title::before {
          content: ""; width: 3px; height: 14px;
          background: #2563eb; border-radius: 1px;
        }
        .nb-header-actions { display: flex; align-items: center; gap: 6px; }

        .nb-view-toggle {
          display: flex; align-items: center;
          border: 0.5px solid rgba(0,0,0,0.12); border-radius: 7px; overflow: hidden;
          background: #ffffff;
        }
        .nb-view-btn {
          font-family: 'Inter', system-ui, sans-serif; font-size: 11.5px; font-weight: 500;
          padding: 5px 12px; border: none; cursor: pointer;
          transition: all 0.15s ease; color: #6b7280; background: transparent;
          letter-spacing: 0.02em;
        }
        .nb-view-btn + .nb-view-btn { border-left: 0.5px solid rgba(0,0,0,0.10); }
        .nb-view-btn.active { background: #1e293b; color: #ffffff; }
        .nb-view-btn:not(.active):hover { background: #f3f2ee; color: #1a1a1a; }

        .nb-action-btn {
          font-family: 'Inter', system-ui, sans-serif; font-size: 12px; font-weight: 500;
          padding: 6px 14px; border-radius: 6px; border: 0.5px solid rgba(0,0,0,0.12);
          background: #ffffff; color: #4a5568; cursor: pointer;
          transition: all 0.18s ease; display: inline-flex; align-items: center;
          gap: 6px; letter-spacing: 0.02em;
        }
        .nb-action-btn:hover { border-color: rgba(0,0,0,0.2); background: #fafaf7; color: #1a1a1a; }
        .nb-action-btn.primary { border-color: #2563eb; color: #2563eb; background: #eff6ff; }
        .nb-action-btn.primary:hover { background: #dbeafe; }
        .nb-action-btn.success { border-color: #16a34a; color: #16a34a; background: #f0fdf4; }
        .nb-action-btn.success:hover { background: #dcfce7; }
        .nb-action-btn:disabled { opacity: 0.5; cursor: not-allowed; }

        .nb-saved-toast {
          position: absolute; top: 14px; left: 50%; transform: translateX(-50%);
          font-family: 'Inter', sans-serif; font-size: 12px; font-weight: 500;
          color: #16a34a; background: #f0fdf4; border: 0.5px solid #86efac;
          padding: 5px 14px; border-radius: 14px; opacity: 0; transition: opacity 0.3s;
          pointer-events: none; z-index: 30; box-shadow: 0 2px 8px rgba(22,163,74,0.08);
        }
        .nb-saved-toast.visible { opacity: 1; }
        .nb-save-error, .nb-eval-shifted {
          font-family: 'Inter', sans-serif; font-size: 12.5px; line-height: 1.6;
          padding: 8px 14px; margin: 8px 14px 0; border-radius: 6px;
        }
        .nb-save-error { color: #b91c1c; background: #fef2f2; border: 0.5px solid #fca5a5; }
        .nb-save-error button {
          margin-left: 10px; font-size: 12px; padding: 2px 10px; border-radius: 4px;
          border: 0.5px solid #b91c1c; background: #fff; color: #b91c1c; cursor: pointer;
        }
        .nb-save-error button:disabled { opacity: 0.5; cursor: default; }
        .nb-eval-shifted { color: #92400e; background: #fffbeb; border: 0.5px solid #fcd34d; }

        .nb-spinner {
          display: inline-block; width: 12px; height: 12px; margin-right: 6px; vertical-align: -2px;
          border: 2px solid currentColor; border-right-color: transparent; border-radius: 50%;
          animation: nb-spin 0.8s linear infinite;
        }
        .nb-spinner.large { width: 22px; height: 22px; margin: 0; color: #2563eb; border-width: 3px; }
        @keyframes nb-spin { to { transform: rotate(360deg); } }
        .nb-progress { height: 3px; background: #dbeafe; overflow: hidden; position: relative; }
        .nb-progress-bar {
          position: absolute; top: 0; bottom: 0; width: 35%; background: #2563eb; border-radius: 2px;
          animation: nb-progress-move 1.2s ease-in-out infinite;
        }
        @keyframes nb-progress-move { 0% { left: -35%; } 100% { left: 100%; } }
        .nb-paper.nb-busy > :not(.nb-reeval-overlay) { opacity: 0.45; pointer-events: none; user-select: none; }
        .nb-paper > .nb-reeval-overlay {
          position: absolute; inset: 0; z-index: 20; display: flex; justify-content: center; align-items: flex-start;
          background: rgba(253,252,248,0.35); opacity: 1 !important; pointer-events: auto !important;
        }
        .nb-reeval-card {
          position: sticky; top: 120px; margin-top: 80px; display: flex; align-items: center; gap: 14px;
          background: #fff; border: 1px solid #bfdbfe; border-radius: 12px; padding: 14px 22px;
          box-shadow: 0 6px 24px rgba(37,99,235,0.15); font-family: 'Inter', 'Noto Sans JP', sans-serif; line-height: 1.5;
        }
        .nb-reeval-main { font-size: 14px; font-weight: 600; color: #1e3a8a; }
        .nb-reeval-sub { font-size: 12px; color: #64748b; }
        .nb-reeval-banner {
          display: flex; align-items: center; gap: 14px; flex-wrap: wrap; padding: 10px 16px;
          font-family: 'Inter', 'Noto Sans JP', sans-serif; font-size: 13px;
          border-bottom: 0.5px solid #86efac; background: #f0fdf4; color: #166534;
        }
        .nb-reeval-banner.error { background: #fef2f2; border-color: #fca5a5; color: #991b1b; }
        .nb-reeval-title { font-weight: 600; }
        .nb-reeval-counts { display: inline-flex; gap: 10px; font-size: 12px; }
        .nb-reeval-counts .ok { color: #15803d; }
        .nb-reeval-counts .ng { color: #b91c1c; }
        .nb-reeval-counts .unk { color: #a16207; }
        .nb-reeval-diff { font-size: 12px; color: #475569; }
        .nb-reeval-close { margin-left: auto; border: none; background: transparent; font-size: 18px; line-height: 1; cursor: pointer; color: inherit; opacity: 0.6; }
        .nb-reeval-close:hover { opacity: 1; }

        .nb-original-view {
          padding: 20px;
          background: #fdfcf8;
          display: flex; align-items: flex-start; justify-content: center;
        }
        .nb-original-img {
          max-width: 100%; height: auto;
          border-radius: 6px;
          box-shadow: 0 2px 12px rgba(0,0,0,0.08);
        }

        .nb-body {
          display: grid;
          /* 1fr だと、長い数式の行に合わせて紙が広がり、右端の採点バッジがカードの外に隠れる */
          grid-template-columns: minmax(0, 1fr);
        }
        .nb-body.has-side {
          grid-template-columns: minmax(0, 1fr) clamp(200px, 28%, 280px);
        }

        /* ノートPC(狭め)〜タブレット */
        @media (max-width: 1100px) {
          .nb-paper { padding: 24px 28px 32px; }
        }
        /* タブレット縦〜スマホ: 図の欄は下に回す */
        @media (max-width: 768px) {
          .nb-body.has-side { grid-template-columns: minmax(0, 1fr); }
          .nb-side-lane { border-left: none; border-top: 1px solid rgba(0,0,0,0.06); min-height: 0; }
        }
        /* スマホ */
        @media (max-width: 640px) {
          .nb-header { flex-wrap: wrap; gap: 8px; padding: 10px 12px; }
          .nb-header-actions { flex-wrap: wrap; gap: 6px; }
          .nb-action-btn { padding: 8px 12px; }
          .nb-view-btn { padding: 8px 12px; }
          .nb-paper {
            padding: 16px 12px 24px; font-size: 14px;
            background: #fdfcf8;
          }
          .nb-original-view { padding: 10px; }
          .nb-main-question-row { padding: 6px 10px; }
          .nb-question-row, .nb-solution-row { gap: 6px; }
          .nb-solution-row { margin: 12px 0; }
          /* 採点バッジを式の下ではなく横に置くため、式側が縮められるようにする */
          .nb-question-content, .nb-solution-content { min-width: 0; }
          /* 長い式は、行の中だけ横にスクロールさせる(採点バッジは常に右端に見える) */
          .nb-solution-content { overflow-x: auto; overflow-y: hidden; -webkit-overflow-scrolling: touch; }
          /* 指でも押しやすい大きさにする */
          .nb-eval-badge { width: 24px; height: 24px; font-size: 12px; }
          .nb-problem-badge { font-size: 10.5px; padding: 2px 6px; }
          /* 吹き出しは画面からはみ出さない幅にする */
          .nb-eval-comment { width: min(300px, calc(100vw - 72px)); right: 26px; }
          .nb-eval-comment-problem { width: min(300px, calc(100vw - 48px)); right: 0; }
          /* 行の編集・削除ボタンは、ホバーできないので常に表示し、行の下に置く */
          .nb-row-actions {
            position: static; transform: none; opacity: 1;
            justify-content: flex-end; flex-wrap: wrap; margin-top: 4px;
          }
          .nb-block-row:hover .nb-row-actions { transform: none; }
          .nb-row-btn { padding: 6px 12px; }
          .nb-tag-select { height: 32px; }
          .nb-reeval-card { top: 80px; margin: 40px 12px 0; padding: 12px 14px; }
        }
        /* マウスで触れない端末(タッチ)では、常にボタンを出す */
        @media (hover: none) {
          .nb-row-actions { opacity: 1; transform: translateY(-50%) translateX(0); }
        }

        .nb-paper {
          position: relative; padding: 32px 40px 40px;
          background:
            linear-gradient(to right, transparent 38px, rgba(220,50,50,0.10) 38px, rgba(220,50,50,0.10) 39px, transparent 39px),
            #fdfcf8;
          min-width: 0;
          min-height: 360px; font-family: 'Noto Serif JP', serif;
          font-size: 14.5px; line-height: 1.8; color: #1a1a1a; overflow-wrap: break-word;
        }
        .nb-paper::before { display: none; }
        .nb-paper > * { position: relative; z-index: 1; }
        .nb-paper h3 {
          font-family: 'Noto Serif JP', serif; font-size: 15px; font-weight: 600;
          color: #1e293b; margin: 0.6em 0 0.3em; padding-bottom: 3px;
          border-bottom: 1px solid #cbd5e1; display: inline-block; letter-spacing: 0.02em;
        }
        .nb-paper strong { font-weight: 600; color: #1e3a5f; }
        .nb-paper blockquote {
          margin: 0.4em 0; padding: 4px 12px;
          border-left: 2px solid #d97706; background: rgba(217,119,6,0.06);
          border-radius: 0 4px 4px 0; color: #5c4012; font-size: 13.5px; font-style: normal;
        }
        .nb-paper p { margin: 0; }
        .nb-solution-inline-text { text-align: center; margin: 0.3em 0; font-family: 'Noto Serif JP', serif; font-size: 14.5px; color: #1a1a1a; line-height: 2; }
        .nb-paper em { font-style: italic; color: #6b7280; }
        .nb-paper mjx-container {
          max-width: 100%; display: block !important; overflow: visible; font-size: 0.88em;
        }
        .nb-paper mjx-container[display="true"] {
          overflow-x: auto; overflow-y: hidden; padding: 4px 0; margin: 0; max-width: 100%;
        }
        .nb-solution-content mjx-container[display="true"] {
          overflow-x: auto; overflow-y: hidden; padding: 4px 0; margin: 0 !important; max-width: 100%;
        }
        .nb-solution-text {
          font-family: 'Noto Serif JP', serif; font-size: 14.5px;
          color: #1a1a1a; line-height: 2;
        }
        .nb-solution-text mjx-container {
          display: inline !important;
          font-size: 1em;
        }

        .nb-side-lane {
          position: relative;
          background:
            linear-gradient(to right, transparent 38px, rgba(220,50,50,0.10) 38px, rgba(220,50,50,0.10) 39px, transparent 39px),
            #f7f6f2;
          border-left: 1px solid rgba(0,0,0,0.06);
          min-height: 100%;
        }
        .nb-side-lane::before { display: none; }

        .nb-visual-card {
          background: #ffffff; border: 0.5px solid rgba(0,0,0,0.10); border-radius: 3px;
          box-shadow: 0 2px 8px rgba(0,0,0,0.10); padding: 4px; width: 100%;
          position: relative; z-index: 1;
        }
        .nb-visual-img { width: 100%; height: auto; display: block; border-radius: 2px; }

        .nb-inline-memo {
          display: flex; align-items: flex-start; gap: 8px;
          margin: 2px 0 10px; padding: 6px 12px;
          font-family: 'Noto Serif JP', serif; font-size: 13px; line-height: 1.8;
          color: #5c4012; background: rgba(245,158,11,0.10);
          border-left: 3px solid rgba(217,119,6,0.55); border-radius: 0 6px 6px 0;
        }
        .nb-inline-memo-text { flex: 1; min-width: 0; overflow-wrap: anywhere; }
        .nb-inline-memo mjx-container { display: inline !important; font-size: 1em; }

        .nb-main-question-row {
          font-family: 'Noto Serif JP', serif; font-size: 15px; font-weight: 600;
          color: #1e3a5f; margin: 1.3em 0 0.6em;
          border-left: 4px solid #2563eb; padding: 6px 12px;
          background: rgba(37,99,235,0.04); border-radius: 0 4px 4px 0;
          line-height: 1.8;
        }
        .nb-main-question-row mjx-container { display: inline !important; font-size: 1em; }

        .nb-question-row { display: flex; align-items: flex-start; gap: 8px; margin: 10px 0; }
        .nb-question-content { flex: 1; min-width: 0; }
        .nb-question-eval { flex-shrink: 0; padding-top: 6px; }
        .nb-problem-badge {
          display: inline-flex; align-items: center; justify-content: center;
          padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600;
          font-family: 'Inter', sans-serif; white-space: nowrap; cursor: default;
        }
        .nb-problem-correct { background: #dcfce7; color: #16a34a; border: 1px solid #86efac; }
        .nb-problem-incorrect { background: #fef2f2; color: #dc2626; border: 1px solid #fca5a5; cursor: pointer; transition: all 0.15s ease; }
        .nb-problem-incorrect:hover { background: #fee2e2; }
        .nb-problem-incomplete { background: #fefce8; color: #ca8a04; border: 1px solid #fde047; cursor: pointer; transition: all 0.15s ease; }
        .nb-problem-incomplete:hover { background: #fef9c3; }
        .nb-problem-unknown { background: #f3f4f6; color: #6b7280; border: 1px solid #d1d5db; }
        .nb-problem-badge-group { display: inline-flex; flex-direction: column; align-items: flex-start; gap: 3px; }
        .nb-basis {
          display: inline-block; font-size: 10px; line-height: 1.3; padding: 1px 6px; border-radius: 8px;
          font-family: 'Inter', 'Noto Sans JP', sans-serif; white-space: nowrap;
        }
        .nb-basis-computed { color: #0f766e; background: #f0fdfa; border: 1px solid #99f6e4; }
        .nb-basis-ai { color: #92400e; background: #fffbeb; border: 1px solid #fde68a; }
        .nb-solution-row { display: flex; align-items: center; gap: 8px; margin: 14px 0; }
        .nb-solution-content { flex: 1; min-width: 0; }
        .nb-solution-eval { flex-shrink: 0; padding-top: 0; }
        .nb-eval-badge {
          display: inline-flex; align-items: center; justify-content: center;
          width: 20px; height: 20px; border-radius: 50%;
          font-size: 11px; font-weight: 700; font-family: 'Inter', sans-serif; flex-shrink: 0;
        }
        .nb-eval-correct { background: #dcfce7; color: #16a34a; border: 1px solid #86efac; cursor: default; }
        .nb-eval-incorrect { background: #fef2f2; color: #dc2626; border: 1px solid #fca5a5; cursor: pointer; transition: all 0.15s ease; }
        .nb-eval-incorrect:hover { background: #fee2e2; transform: scale(1.1); }
        .nb-eval-unknown { background: #f3f4f6; color: #6b7280; border: 1px solid #d1d5db; cursor: default; }
        .nb-eval-wrap { position: relative; display: inline-flex; align-items: center; }
        .nb-eval-comment {
          position: absolute; right: 28px; top: 50%; transform: translateY(-50%);
          background: #1e293b; color: #f8fafc;
          font-family: 'Noto Serif JP', serif; font-size: 12px; line-height: 1.6;
          padding: 8px 14px; border-radius: 8px; width: 320px; white-space: normal;
          z-index: 50; box-shadow: 0 4px 16px rgba(0,0,0,0.2); animation: nb-fade-in 0.15s ease;
        }
        .nb-eval-comment-problem { right: 0; left: auto; top: 32px; transform: none; width: 280px; }
        .nb-eval-comment-arrow {
          position: absolute; right: -6px; top: 50%; transform: translateY(-50%);
          width: 0; height: 0; border-style: solid; border-width: 6px 0 6px 6px;
          border-color: transparent transparent transparent #1e293b;
        }
        .nb-eval-comment-problem .nb-eval-comment-arrow { display: none; }
        .nb-block-row {
          position: relative; padding: 8px 8px; margin: 6px -8px;
          border-radius: 6px; cursor: pointer; transition: background 0.15s ease;
          font-family: 'Noto Serif JP', serif; font-size: 14.5px; line-height: 2; color: #1a1a1a;
        }
        .nb-block-row:hover { background: rgba(37,99,235,0.05); }
        .nb-block-row:hover .nb-row-actions { opacity: 1; transform: translateY(-50%) translateX(0); }
        .nb-row-actions {
          position: absolute; right: 8px; top: 50%;
          transform: translateY(-50%) translateX(8px);
          display: flex; align-items: center; gap: 4px;
          opacity: 0; transition: all 0.2s ease; z-index: 10;
        }
        .nb-row-btn {
          font-family: 'Inter', sans-serif; font-size: 11px; font-weight: 500;
          padding: 3px 10px; border-radius: 5px; border: 0.5px solid rgba(0,0,0,0.1);
          background: #ffffff; cursor: pointer; transition: all 0.15s ease;
          letter-spacing: 0.02em; line-height: 1.6;
        }
        .nb-row-btn.edit { color: #2563eb; }
        .nb-row-btn.edit:hover { background: #eff6ff; border-color: #93c5fd; }
        .nb-row-btn.delete { color: #dc2626; }
        .nb-row-btn.delete:hover { background: #fef2f2; border-color: #fca5a5; }
        .nb-tag-select {
          font-family: 'Inter', sans-serif; font-size: 11px; font-weight: 500;
          padding: 3px 6px; border-radius: 5px; border: 0.5px solid rgba(0,0,0,0.12);
          background: #ffffff; color: #4a5568; cursor: pointer;
          transition: all 0.15s ease; height: 24px; line-height: 1.6;
        }
        .nb-tag-select:hover { border-color: rgba(0,0,0,0.2); background: #fafaf7; }
        .nb-tag-select:focus { outline: none; border-color: #2563eb; box-shadow: 0 0 0 2px rgba(37,99,235,0.1); }
        .nb-block-tag-label {
          font-size: 10px; color: #9ca3af; font-family: 'Inter', sans-serif;
          margin-right: 6px; letter-spacing: 0.04em; user-select: none;
        }
        .nb-inline-edit {
          background: #ffffff; border: 1px solid #2563eb; border-radius: 6px;
          padding: 8px 10px; margin: 2px -10px; box-shadow: 0 0 0 3px rgba(37,99,235,0.08);
        }
        .nb-inline-edit textarea {
          width: 100%; font-family: 'Noto Serif JP', serif; font-size: 14px; line-height: 1.7;
          border: none; outline: none; background: transparent;
          resize: vertical; min-height: 56px; color: #1a1a1a;
        }
        .nb-inline-actions { display: flex; gap: 6px; margin-top: 8px; justify-content: flex-end; }
        .nb-inline-btn {
          font-family: 'Inter', sans-serif; font-size: 11px; font-weight: 500;
          padding: 4px 12px; border-radius: 5px; border: 0.5px solid;
          cursor: pointer; transition: all 0.15s ease; letter-spacing: 0.02em;
        }
        .nb-inline-btn.cancel { color: #6b7280; border-color: rgba(0,0,0,0.12); background: #ffffff; }
        .nb-inline-btn.cancel:hover { background: #f9fafb; }
        .nb-inline-btn.save { color: #ffffff; border-color: #2563eb; background: #2563eb; }
        .nb-inline-btn.save:hover { background: #1d4ed8; }
        .nb-inline-btn:disabled { opacity: 0.5; cursor: not-allowed; }
        .nb-page-meta {
          padding: 10px 24px; border-top: 1px solid rgba(0,0,0,0.08);
          display: flex; justify-content: space-between; align-items: center;
          font-family: 'Inter', sans-serif; font-size: 11px; color: #9ca3af;
          letter-spacing: 0.04em; background: #f3f2ee;
        }
        .nb-eval-summary { display: flex; align-items: center; gap: 10px; }
        .nb-eval-summary-item { display: flex; align-items: center; gap: 3px; font-size: 11px; }
        .nb-eval-dot { width: 6px; height: 6px; border-radius: 50%; }
        .nb-eval-dot.correct { background: #16a34a; }
        .nb-eval-dot.incorrect { background: #dc2626; }
        .nb-eval-dot.unknown { background: #9ca3af; }
        .nb-eval-divider { color: #e2e8f0; }
        .nb-header-info-row {
          font-family: 'Inter', system-ui, sans-serif; font-size: 16px; font-weight: 600;
          color: #1e3a5f; margin: 0.6em 0; line-height: 1.9;
        }
        .nb-header-info-row mjx-container { display: inline !important; font-size: 1em; }
        .nb-memo-row {
          display: flex; align-items: flex-start; gap: 6px;
          margin: 0.4em 0; padding: 4px 4px; color: #4b5563; font-size: 13.5px; line-height: 1.8;
        }
        .nb-memo-row mjx-container { display: inline !important; font-size: 1em; }
        .nb-self-correction-row {
          display: flex; align-items: flex-start; gap: 6px;
          margin: 0.4em 0; padding: 4px 4px; color: #4b5563; font-size: 13.5px; line-height: 1.8;
        }
        .nb-self-correction-row mjx-container { display: inline !important; font-size: 1em; }
        .nb-memo-icon { flex-shrink: 0; font-size: 12px; margin-top: 3px; }
        .nb-question-heading {
          font-family: 'Noto Serif JP', serif; font-size: 15px; font-weight: 600;
          color: #1e293b; margin: 0.6em 0 0.3em; letter-spacing: 0.02em;
          display: block; line-height: 1.8;
          background: rgba(37,99,235,0.04);
          border-left: 3px solid #2563eb;
          padding: 6px 12px;
          border-radius: 0 4px 4px 0;
        }
        .nb-question-heading mjx-container { display: inline !important; font-size: 1em; }
      `}</style>

      <div className="nb-card">
        <div className={`nb-saved-toast ${savedMessage ? "visible" : ""}`}>✓ 保存しました</div>
        {saveError && (
          <div className="nb-save-error" role="alert">
            保存に失敗しました。通信を確かめて、もう一度保存してください。
            <button type="button" onClick={() => saveBlocks(editableBlocks)} disabled={saving}>
              {saving ? "保存中..." : "もう一度保存"}
            </button>
          </div>
        )}
        {evalShifted && !saveError && (
          <div className="nb-eval-shifted" role="status">
            ブロックの数やタグが変わったため、採点結果を消しました（位置がずれるため）。「保存して再評価」で採点し直してください。
          </div>
        )}

        <div className="nb-header">
          <div className="nb-header-title">ノート</div>
          <div className="nb-header-actions">
            {originalImageUrl && (
              <div className="nb-view-toggle">
                <button
                  type="button"
                  className={`nb-view-btn ${viewMode === "original" ? "active" : ""}`}
                  onClick={() => setViewMode("original")}
                >
                  元画像
                </button>
                <button
                  type="button"
                  className={`nb-view-btn ${viewMode === "digital" ? "active" : ""}`}
                  onClick={() => setViewMode("digital")}
                >
                  デジタル ✓
                </button>
              </div>
            )}

            {viewMode === "digital" && !readOnly && (
              !editMode ? (
                <button type="button" className="nb-action-btn primary"
                  onClick={() => setEditMode(true)} disabled={editableBlocks.length === 0}>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <path d="M12 20h9M16.5 3.5a2.121 2.121 0 1 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
                  </svg>
                  編集
                </button>
              ) : (
                <>
                  <button type="button" className="nb-action-btn success"
                    onClick={() => { setEditMode(false); setEditingId(null); }} disabled={reEvaluating}>
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                    完了
                  </button>
                  <button type="button" className="nb-action-btn primary"
                    onClick={saveAndReEvaluate} disabled={reEvaluating}>
                    {reEvaluating ? (<><span className="nb-spinner" />{reEvalStage === "saving" ? "保存中..." : "採点中..."}</>) : "保存して再評価"}
                  </button>
                </>
              )
            )}
          </div>
        </div>

        {reEvaluating && <div className="nb-progress" aria-hidden="true"><div className="nb-progress-bar" /></div>}

        {reEvalResult && !reEvaluating && (
          <div className={`nb-reeval-banner ${reEvalResult.kind}`} role="status">
            {reEvalResult.kind === "done" ? (
              <>
                <span className="nb-reeval-title">✓ 再評価が完了しました</span>
                <span className="nb-reeval-counts">
                  <span className="ok">正解 {reEvalResult.ok}</span>
                  <span className="ng">誤り {reEvalResult.ng}</span>
                  {reEvalResult.unk > 0 && <span className="unk">判定不能 {reEvalResult.unk}</span>}
                </span>
                {reEvalResult.prevNg !== null && reEvalResult.prevNg !== reEvalResult.ng && (
                  <span className="nb-reeval-diff">誤り {reEvalResult.prevNg} → {reEvalResult.ng}</span>
                )}
              </>
            ) : (
              <span className="nb-reeval-title">
                {reEvalResult.message
                  ? `${reEvalResult.message}（編集内容は残してあります）`
                  : "再評価に失敗しました。編集内容は残してあります。もう一度お試しください。"}
              </span>
            )}
            <button type="button" className="nb-reeval-close" onClick={() => setReEvalResult(null)} aria-label="閉じる">×</button>
          </div>
        )}

        {viewMode === "original" && originalImageUrl && (
          <div className="nb-original-view">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={originalImageUrl} alt="元のノート" className="nb-original-img" />
          </div>
        )}

        {viewMode === "digital" && (
          <div className={`nb-body${hasVisuals ? " has-side" : ""}`}>
            <div className={`nb-paper${reEvaluating ? " nb-busy" : ""}`} ref={paperRef}>
              {reEvaluating && (
                <div className="nb-reeval-overlay" role="status" aria-live="polite">
                  <div className="nb-reeval-card">
                    <span className="nb-spinner large" />
                    <div className="nb-reeval-text">
                      <div className="nb-reeval-main">
                        {reEvalStage === "saving" ? "編集内容を保存しています" : "もう一度採点しています"}
                      </div>
                      <div className="nb-reeval-sub">
                        {reEvalStage === "grading" ? "計算で確かめています。しばらくお待ちください(" : "("}{reEvalSeconds}秒)
                      </div>
                    </div>
                  </div>
                </div>
              )}
              {!editMode ? renderNormalView() : (
                <MathJaxSetup>{editableBlocks.map((block, bi) => {
                  const row = (() => {
                  const isInlineEditing = editingId === block.id;
                  if (isInlineEditing) {
                    return (
                      <div key={block.id} className="nb-inline-edit">
                        <div onKeyDown={e => { if (e.key === "Escape") setEditingId(null); }}>
                          <MathChipEditor
                            value={editingText}
                            onChange={setEditingText}
                            renderMath={latex => <BetterMathJax dynamic hideUntilTypeset="first">{`$$${latex}$$`}</BetterMathJax>}
                          />
                        </div>
                        <div className="nb-inline-actions">
                          <button type="button" className="nb-inline-btn cancel" onClick={() => setEditingId(null)}>キャンセル</button>
                          <button type="button" className="nb-inline-btn save" onClick={commitEdit} disabled={saving}>
                            {saving ? "保存中..." : "保存"}
                          </button>
                        </div>
                      </div>
                    );
                  }
                  return (
                    <div key={block.id} className="nb-block-row">
                      <span className="nb-block-tag-label">[{TAG_LABELS[block.tag] ?? block.tag}]</span>
                      <span>{renderBlockText(block)}</span>
                      <div className="nb-row-actions">
                        <select className="nb-tag-select" value={block.tag}
                          onChange={e => changeTag(block.id, e.target.value as Block["tag"])}
                          onClick={e => e.stopPropagation()}>
                          {TAG_OPTIONS.map(tag => (
                            <option key={tag} value={tag}>{TAG_LABELS[tag]}</option>
                          ))}
                        </select>
                        <button type="button" className="nb-row-btn edit" onClick={() => startEdit(block)}>編集</button>
                        <button type="button" className="nb-row-btn delete" onClick={() => deleteBlock(block.id)}>削除</button>
                      </div>
                    </div>
                  );
                  })();
                  const memosBefore = memoPlacement.before.get(bi);
                  const memosHere = memoPlacement.byBlock.get(bi);
                  return (
                    <Fragment key={block.id}>
                      {memosBefore && renderMemos(memosBefore)}
                      {row}
                      {memosHere && renderMemos(memosHere)}
                    </Fragment>
                  );
                })}{memoPlacement.rest.length > 0 && renderMemos(memoPlacement.rest)}</MathJaxSetup>
              )}
            </div>

            {hasVisuals && (
              <MathJaxSetup>
                <SideLane sideBlocks={sideBlocks} documentId={documentId} leftHeight={paperHeight} visualUrl={visualUrl}
                  onVisualFail={f => setFailedVisuals(prev => prev.includes(f) ? prev : [...prev, f])} />
              </MathJaxSetup>
            )}
          </div>
        )}

        <div className="nb-page-meta">
          <div className="nb-eval-summary">
            {currentSolutionEvals.length > 0 && (
              <>
                <span className="nb-eval-summary-item">
                  <span className="nb-eval-dot correct" />
                  <span style={{ color: "#16a34a" }}>{correctCount} ステップ正解</span>
                </span>
                {incorrectCount > 0 && (
                  <span className="nb-eval-summary-item">
                    <span className="nb-eval-dot incorrect" />
                    <span style={{ color: "#dc2626" }}>{incorrectCount} ステップ要確認</span>
                  </span>
                )}
                {unknownCount > 0 && (
                  <span className="nb-eval-summary-item">
                    <span className="nb-eval-dot unknown" />
                    <span style={{ color: "#6b7280" }}>{unknownCount} ステップ判定不能</span>
                  </span>
                )}
              </>
            )}
            {currentProblemEvals.length > 0 && (
              <>
                <span className="nb-eval-divider">｜</span>
                <span className="nb-eval-summary-item">
                  <span style={{ color: "#16a34a" }}>問題 {completeCount}/{currentProblemEvals.length} 完答</span>
                </span>
              </>
            )}
          </div>
          <span>Page 1</span>
        </div>
      </div>
    </>
  );
}