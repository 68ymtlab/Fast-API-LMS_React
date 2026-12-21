// チューター v2 の応答（/api/tutor/message の "v2"）の型と、描画の前の下ごしらえ（副作用のない関数だけ）。
// 画面は何も計算しない。応答を描画し、要求を送るだけ（移植元: tutor/playground/static/app.js）。
// テスト: v2.test.mjs（node --experimental-strip-types --test）

export type V2Kind =
	| "answer"
	| "short"
	| "clarify"
	| "request_input"
	| "confirm_matrix"
	| "check_result"
	| "error"
	| (string & {});

export type V2Option = { id: string; label: string };

// 段の中の小さな段（成分ごとの式など）。value が空なら式だけ（ヒントで値を伏せたとき）
export type V2StepDetail = { text?: string; expr?: string; value?: string };

export type V2Step = {
	id?: string;
	label?: string;
	ops?: string[];
	after_latex?: string | null;
	detail?: V2StepDetail[];
	answer?: boolean;
	hidden?: boolean;
};

export type V2Echo = { latex?: string; operation_ja?: string };

export type V2AnswerFormat =
	| "number"
	| "matrix"
	| "yes_no"
	| "text"
	| (string & {});

export type V2CheckQuestion = {
	id?: string;
	text_md?: string;
	answer_format?: V2AnswerFormat;
	title?: string; // 欄の見出し（無ければ「確認問題」。手順の「一緒に一手」は「やってみよう」）
};

export type V2Ref = { label: string; uid: string };

// 本文の参照を、出典の欄で開ける形に（出典の欄は uid で教科書の塊を開く）
export function refAsCitation(r: V2Ref): V2Citation {
	return { uid: r.uid, label: r.label, example: r.label };
}

// 出典にすでにある塊は、参照の行にくり返し出さない
export function refsNotCited(
	refs: V2Ref[] | undefined,
	citations: V2Citation[],
): V2Ref[] {
	const cited = new Set(citations.map((c) => c.uid).filter(Boolean));
	return (Array.isArray(refs) ? refs : []).filter(
		(r) => r?.uid && r?.label && !cited.has(r.uid),
	);
}

export type V2Citation = {
	sec_no?: string | null;
	sec_title?: string | null;
	section?: string | null;
	sub?: string | null;
	label?: string | null;
	example?: string | null;
	line?: number | null;
	uid?: string | null;
};

// 教科書の図（id は F28 など）と、システムが描いた図（テンプレート図。id は T1 など）と、
// 補足の図（あらかじめ用意した動かせる図。id は S26-1 など、kind は "aux"。本文には置かず、回答の下に閉じて出す）
export type V2Figure = {
	id: string;
	kind?: "template" | "aux" | (string & {});
	// 教科書の図
	src?: string;
	path?: string;
	uid?: string;
	// テンプレート図
	template?: "eigen" | "linmap" | "solve" | (string & {});
	anim?: boolean;
	svg?: string;
	look?: string; // 補足の図でも使う（見るポイント。$…$ の数式が入ることがある）
	learn?: string;
	data?: unknown;
	// 補足の図
	title?: string;
	caution?: string;
	// 共通
	caption?: string;
	where?: string;
};

export type V2Grounding = "textbook" | "partial" | "none";

export type TutorV2 = {
	kind?: V2Kind;
	text_md?: string;
	echo?: V2Echo | null;
	steps?: V2Step[];
	options?: V2Option[];
	allow_free_text?: boolean;
	check_question?: V2CheckQuestion | null;
	chips?: V2Option[];
	citations?: V2Citation[];
	// 本文に出てきた「例題 2.4」などと、その教科書の塊（押すと出典の欄で開く）
	refs?: V2Ref[];
	figures?: V2Figure[];
	grounding?: V2Grounding | null;
	notice?: string | null;
};

// 行列の入力欄から送る行列
export type V2Matrix = {
	name: string;
	rows: string[][];
	operation: string | null;
};

export const OP_JA: Record<string, string> = {
	det: "行列式",
	inverse: "逆行列",
	rank: "階数",
	solve: "連立方程式を解く（拡大係数行列）",
	eigen: "固有値・固有ベクトル",
	diagonalize: "対角化",
};

export const GROUNDING_LABEL: Record<V2Grounding, string> = {
	textbook: "教科書に基づく回答",
	partial: "一部は教科書外の補足",
	none: "教科書で見つからなかった内容",
};

// ------------------------------------------------------------ 数式

// 回答は Markdown として描画するため、数式内の `\\`（行区切り）や `\{` が Markdown のエスケープで
// 消えてしまう。$...$ / $$...$$ / \(...\) / \[...\] の内側だけバックスラッシュを二重化して MathJax に無傷で渡す。
// `_` `*` `~` `<` もエスケープする：`}\tilde{a}_{i1} + a_{i2}` の `_..._` が強調と読まれ、式が <em> で切れて
// 生の LaTeX のまま表示された（開発用 60 問の 8 問。Markdown が `\_` を `_` に戻すので式は変わらない）。
const MATH_RE =
	/(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\])/g;
export function protectMath(text: string): string {
	return text.replace(MATH_RE, (m) =>
		m.replace(/\\/g, "\\\\").replace(/[_*~<]/g, (c) => `\\${c}`),
	);
}

// 教科書の原文の引用（「教科書の原文」の枠）。教科書の元データは Markdown にそのまま通す前提で書かれている
// （LMS の教科書ページは protectMath を通さない）ので、数式の中の `\\\\`（行区切り）・`\\{`（集合の括弧）は
// Markdown が `\\`・`\{` に戻す。protectMath の前に、数式の中だけ Markdown と同じ戻し方（\ + 記号 → 記号）をする
// （LMS の確認：引用の行列の行の間が空き、ker f = {x | …} の { } が消えた）。文の途中で切った引用に閉じていない
// `**` が残った段落は、記号を外す（「**例.」がそのまま出た）。
export function bookMd(md: string): string {
	const math = md.replace(MATH_RE, (m) =>
		m.replace(/\\([!-/:-@[-`{-~])/g, "$1"),
	);
	return math
		.split(/(\n[ \t]*\n)/)
		.map((para) =>
			(para.match(/\*\*/g) || []).length % 2 === 1
				? para.replace(/\*\*/g, "")
				: para,
		)
		.join("");
}

// ------------------------------------------------------------ 図

export const FIG_TOKEN_RE = /\[\[\s*fig\s*:\s*(F\d{2,3}|T\d+)\s*\]\]/g;

// 補足の図の id（図の HTML を取りにいくパスになるので、この形だけ通す）
export const AUX_FIG_ID_RE = /^S\d{2}-\d$/;

// 補足の図か。本文の図・手順のあとの図としては出さない（出すのは回答の下の「図で見る」だけ）
export function isAuxFig(f: V2Figure | null | undefined): boolean {
	return !!f && (f.kind === "aux" || AUX_FIG_ID_RE.test(String(f.id || "")));
}

export function isTemplateFig(f: V2Figure | null | undefined): boolean {
	return (
		!!f &&
		!isAuxFig(f) &&
		(f.kind === "template" || /^T\d+$/.test(String(f.id || "")))
	);
}

// 「この図はいらない」で隠すときの鍵。教科書の図・補足の図は id（F28・S26-1）、テンプレート図は種類ごと（T:eigen）
export function figHideKey(f: V2Figure): string {
	return isTemplateFig(f) ? `T:${f.template || f.id}` : f.id;
}

// 回答の下に出す補足の図（1つの回答に1つまで）。id の形が違うものは出さない
export function pickAuxFig(
	figures: V2Figure[] | null | undefined,
): V2Figure | null {
	return (
		(figures ?? []).find(
			(f) => isAuxFig(f) && AUX_FIG_ID_RE.test(String(f.id || "")),
		) ?? null
	);
}

// key は本文の中の位置（React の鍵に使う。同じ図の印が2回あっても重ならない）
export type AnswerSegment =
	| { type: "md"; key: string; text: string }
	| { type: "fig"; key: string; fig: V2Figure };

// 本文の [[fig:F28]] / [[fig:T1]] で区切って、文と図の並びにする。figures に無い id の印は消す（補足の図は本文に置かない）
export function splitAnswerSegments(
	md: string | null | undefined,
	figures: V2Figure[] | null | undefined,
): AnswerSegment[] {
	const byId = new Map(
		(figures ?? []).filter((f) => !isAuxFig(f)).map((f) => [f.id, f]),
	);
	const out: AnswerSegment[] = [];
	const src = String(md ?? "");
	let last = 0;
	const pushMd = (s: string, at: number) => {
		const prev = out.at(-1);
		if (prev?.type === "md") prev.text += s;
		else out.push({ type: "md", key: `m${at}`, text: s });
	};
	for (const m of src.matchAll(FIG_TOKEN_RE)) {
		const at = m.index ?? 0;
		pushMd(src.slice(last, at), last);
		last = at + m[0].length;
		const f = byId.get(m[1]);
		if (f) out.push({ type: "fig", key: `f${f.id}@${at}`, fig: f });
	}
	pushMd(src.slice(last), last);
	return out
		.map((s) =>
			s.type === "md"
				? { ...s, text: s.text.replace(/^(?:[ \t]*\n)+/, "").trimEnd() }
				: s,
		)
		.filter((s) => s.type !== "md" || s.text.trim() !== "");
}

// 本文に印のないテンプレート図（計算の回答で、手順のあとに出す）
export function untokenedTemplateFigs(
	md: string | null | undefined,
	figures: V2Figure[] | null | undefined,
): V2Figure[] {
	const used = new Set(
		[...String(md ?? "").matchAll(FIG_TOKEN_RE)].map((m) => m[1]),
	);
	return (figures ?? []).filter((f) => isTemplateFig(f) && !used.has(f.id));
}

// 下書き（確かめる前）には図を出さない。印だけ消す
export function stripFigTokens(md: string | null | undefined): string {
	return String(md ?? "")
		.replace(FIG_TOKEN_RE, "")
		.replace(/\n{3,}/g, "\n\n");
}

// 本文の中の「手順をここに置く」印（<!-- steps --> か {{steps}}）
const STEPS_MARK_RE = /<!--\s*steps\s*-->|\{\{steps\}\}/;
// 回答の本文を出どころごとに分ける（チューターが付ける見出しで切る）。見出しの行そのものは画面が付ける札に置き換える。
//   text：AI の説明 / figure：システムが描いた図 / calc：システムの計算 / book：教科書の原文
//   bookExample：教科書の例（原文のまま） / calcExample：システムが計算した例
//   bookExampleSource：説明の中で使った教科書の例の原文（確かめ用。教科書の原文と同じく閉じて出す。2026-12-18）
//   calcExampleSteps：説明の中でたどったシステムの計算の例の手順（確かめ用に閉じて出す。2026-12-18）
// 全部が同じ見た目でつながり、どこからが教科書か分からなかった（2026-12-13 の LMS の画面の確認）
// 例は説明のすぐ後に開いたまま出す（2026-12-17 の実験：定義・やり方に言葉だけで答え、具体的な例を聞き直させた）
export type AnswerSection = {
	kind:
		| "text"
		| "figure"
		| "calc"
		| "book"
		| "bookExample"
		| "bookExampleSource"
		| "calcExample"
		| "calcExampleSteps";
	md: string;
};
const SECTION_HEAD_RE =
	/^\*\*(✓ システムが計算して確かめた結果|システムが描いた図|教科書の該当箇所|教科書の例の原文|教科書の例|計算の例の手順|計算の例)\*\*[ \t]*$/gm;
const SECTION_KIND: Record<string, AnswerSection["kind"]> = {
	"✓ システムが計算して確かめた結果": "calc",
	システムが描いた図: "figure",
	教科書の該当箇所: "book",
	教科書の例: "bookExample",
	教科書の例の原文: "bookExampleSource",
	計算の例: "calcExample",
	計算の例の手順: "calcExampleSteps",
};
export function splitAnswerSections(
	md: string | null | undefined,
): AnswerSection[] {
	const src = String(md ?? "");
	const out: AnswerSection[] = [];
	let kind: AnswerSection["kind"] = "text";
	let last = 0;
	for (const m of src.matchAll(SECTION_HEAD_RE)) {
		const body = src.slice(last, m.index).trim();
		if (body) out.push({ kind, md: body });
		kind = SECTION_KIND[m[1]] ?? "text";
		last = (m.index ?? 0) + m[0].length;
	}
	const rest = src.slice(last).trim();
	if (rest) out.push({ kind, md: rest });
	return out;
}

// 教科書の原文の段を閉じているときの見出し：最初の場所と、ほかに何か所あるか
export function bookSummary(md: string): { first: string; more: number } {
	const places = [...md.matchAll(/\*\*教科書の原文\*\*（([^）\n]*)）/g)].map(
		(m) => m[1],
	);
	return { first: places[0] ?? "", more: Math.max(0, places.length - 1) };
}

// 教科書の例の原文の段を閉じているときの見出し：例の場所（先頭の太字「2.2「…」 例題2.2」）
export function bookExamplePlace(md: string): string {
	const m = /^>?\s*\*\*([^*\n]+)\*\*/m.exec(md);
	return m ? m[1].trim() : "";
}

export function splitAtStepsMark(md: string | null | undefined): {
	before: string;
	after: string | null;
} {
	const src = String(md ?? "");
	const m = STEPS_MARK_RE.exec(src);
	if (!m) return { before: src, after: null };
	return {
		before: src.slice(0, m.index),
		after: src.slice(m.index + m[0].length).replace(STEPS_MARK_RE, ""),
	};
}

// 教科書の図のパス（"images/第10回/w10_08.png"）→ /api/tutor/book-images/ 以下のパス
export function bookImagePath(src: string): string {
	return encodeURI(String(src).replace(/^\/?images\//, ""));
}

// 出典の本文の中の図の参照「(images/第10回/w10_08.png)」「![図](images/…)」で区切る
const SRC_FIG_RE =
	/(?:!\[[^\]]*\])?\(?(images\/[^)\s]+\.(?:png|jpe?g|gif|svg))\)?/gi;
export type SourceSegment =
	| { type: "md"; key: string; text: string }
	| { type: "fig"; key: string; path: string };
export function splitSourceFigures(
	md: string | null | undefined,
): SourceSegment[] {
	const src = String(md ?? "");
	const out: SourceSegment[] = [];
	let last = 0;
	for (const m of src.matchAll(SRC_FIG_RE)) {
		const at = m.index ?? 0;
		if (at > last)
			out.push({ type: "md", key: `m${last}`, text: src.slice(last, at) });
		out.push({ type: "fig", key: `f${at}`, path: m[1] });
		last = at + m[0].length;
	}
	if (last < src.length)
		out.push({ type: "md", key: `m${last}`, text: src.slice(last) });
	return out.filter((s) => s.type !== "md" || s.text.trim() !== "");
}

// ------------------------------------------------------------ 出典

export function citationLabel(c: V2Citation): string {
	if (c.label?.trim()) return c.label.trim();
	const head = c.sec_no || c.section || "";
	const name = c.sub || c.sec_title || "";
	return (
		[head, name ? `「${name}」` : "", c.example || ""]
			.filter(Boolean)
			.join(" ")
			.trim() || "教科書"
	);
}

export function citationQuery(c: V2Citation): Record<string, string> | null {
	if (c.uid) return { uid: c.uid };
	if (c.line != null) {
		const q: Record<string, string> = { line: String(c.line) };
		if (c.example) q.label = c.example;
		return q;
	}
	return null;
}

// ------------------------------------------------------------ 行列

export function matrixLatex(m: V2Matrix): string {
	const rows = m.rows ?? [];
	const name = m.name || "A";
	const body = rows.map((r) => r.join(" & ")).join(" \\\\ ");
	if (m.operation === "solve" && rows.length && rows[0].length > 1) {
		const n = rows[0].length;
		return `${name} = \\left(\\begin{array}{${"c".repeat(n - 1)}|c}${body}\\end{array}\\right)`;
	}
	return `${name} = \\begin{pmatrix}${body}\\end{pmatrix}`;
}

// 質問の文に書き込む行列「A = [[1,0],[0,1],[1,1]]」（チューターは文の中の [[...]] を行列として読む）
export function matrixText(m: V2Matrix): string {
	const body = (m.rows ?? []).map((r) => `[${r.join(",")}]`).join(",");
	return `${m.name || "A"} = [${body}]`;
}

// 文の中の行列 [[1,0],[0,1]]（前に「A =」が付いていてもよい）
const INLINE_MATRIX_RE =
	/(?:([A-Za-z][A-Za-z0-9]{0,3})\s*=\s*)?\[\s*\[[^[\]$]*\](?:\s*,\s*\[[^[\]$]*\])*\s*\]/g;

export function hasInlineMatrix(text: string): boolean {
	return new RegExp(INLINE_MATRIX_RE.source).test(String(text ?? ""));
}

function cellTex(x: string): string {
	const t = x.trim().replace(/[−–]/g, "-");
	const f = t.match(/^(-?)(\d+)\/(\d+)$/);
	return f ? `${f[1]}\\frac{${f[2]}}{${f[3]}}` : t;
}

// 表示用：文の中の [[...]] を行列の数式 $A = \begin{pmatrix}…\end{pmatrix}$ にする（送る文は変えない）。
// 文にもともと $ があるときは変えない（数式の中に数式を入れない）。マスが入力欄で書ける形（数・分数・文字）でない
// 行列もそのまま（& や \ がそのまま数式に入って、列が増えたり別の命令になったりした：push 前の Codex のレビュー）
export function inlineMatrixMath(text: string): string {
	const src = String(text ?? "");
	if (src.includes("$")) return src;
	return src.replace(INLINE_MATRIX_RE, (whole, name: string | undefined) => {
		const rows = [
			...whole.slice(whole.indexOf("[")).matchAll(/\[([^[\]]*)\]/g),
		].map((r) => r[1].split(","));
		if (
			!rows.length ||
			rows.some((r) =>
				r.some((x) => !x.trim() || !MATRIX_CELL_RE.test(normalizeCell(x))),
			)
		)
			return whole;
		const body = rows.map((r) => r.map(cellTex).join(" & ")).join(" \\\\ ");
		return `$${name ? `${name} = ` : ""}\\begin{pmatrix}${body}\\end{pmatrix}$`;
	});
}

// 入力欄を開いたときの行列の名前：質問の文でまだ使っていない A, B, C, …
export function nextMatrixName(text: string): string {
	const used = new Set(
		[...String(text ?? "").matchAll(/([A-Z])\s*=\s*\[\s*\[/g)].map((m) => m[1]),
	);
	return "ABCDEFGHPQRSTUVWXYZ".split("").find((c) => !used.has(c)) ?? "A";
}

// マスに書ける値：整数・小数・分数（1/2）・文字（a, 2a, λ）
export const MATRIX_CELL_RE =
	/^[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:\/\d+(?:\.\d+)?)?$|^[-+]?(?:\d+(?:\.\d+)?)?[a-zA-Zα-ωλθ][a-zA-Z0-9]*(?:\/\d+)?$/;

export function normalizeCell(v: string): string {
	const s = String(v ?? "")
		.trim()
		.replace(/[−–]/g, "-")
		.replace(/^\+/, "");
	return s === "" ? "0" : s;
}

export function isValidCell(v: string): boolean {
	const s = String(v ?? "")
		.trim()
		.replace(/[−–]/g, "-");
	return s === "" || MATRIX_CELL_RE.test(s);
}

// 行列の名前の欄：チューターが文の中で名前として読むのは大文字 1 文字だけ（「AB」は B と読まれた）。
// 新しく打った字を使う（前の字の前に打っても後ろに打っても、前の名前と違う字を選ぶ）
export function pickMatrixName(input: string, prev: string): string {
	const letters = String(input ?? "")
		.toUpperCase()
		.replace(/[^A-Z]/g, "");
	if (!letters) return "";
	const fresh = [...letters].filter((c) => c !== prev);
	return fresh.length ? fresh[fresh.length - 1] : letters[letters.length - 1];
}

// 貼り付けた文字から行列を作る。行の区切りは「 / 」（前後に空白）・「;」・改行。空白のない「1/2」は分数として残す
export function parseMatrixPaste(src: string, max = 5): string[][] {
	return String(src ?? "")
		.trim()
		.split(/\s+\/\s+|\s*[;\n]\s*/)
		.filter(Boolean)
		.map((r) =>
			r
				.split(/[\s,，]+/)
				.filter(Boolean)
				.slice(0, max),
		)
		.filter((r) => r.length)
		.slice(0, max);
}

// ------------------------------------------------------------ 送った選択の表示（履歴の復元用）

// 1つ前のチューターの応答の選択肢・チップから、choice_id のラベルを探す
export function choiceLabel(
	v2: TutorV2 | null | undefined,
	choiceId: string,
): string | null {
	if (!v2) return null;
	const all = [...(v2.options ?? []), ...(v2.chips ?? [])];
	if (v2.kind === "confirm_matrix" && !(v2.options ?? []).length)
		all.push(...CONFIRM_MATRIX_DEFAULT);
	return all.find((o) => o.id === choiceId)?.label ?? null;
}

export const CONFIRM_MATRIX_DEFAULT: V2Option[] = [
	{ id: "confirm_ok", label: "合っている" },
	{ id: "confirm_fix", label: "違う（直す）" },
];
