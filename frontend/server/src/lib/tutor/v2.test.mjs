// 実行: node --experimental-strip-types --test src/lib/tutor/v2.test.mjs（TypeScript の v2.ts を直接読む。Node 22.6 以上）
import assert from "node:assert/strict";
import { test } from "node:test";
import {
	bookExamplePlace,
	bookMd,
	bookSummary,
	choiceLabel,
	citationLabel,
	citationQuery,
	figHideKey,
	hasInlineMatrix,
	inlineMatrixMath,
	isAuxFig,
	isTemplateFig,
	isValidCell,
	matrixLatex,
	matrixText,
	nextMatrixName,
	normalizeCell,
	parseMatrixPaste,
	pickAuxFig,
	pickMatrixName,
	protectMath,
	refAsCitation,
	refsNotCited,
	splitAnswerSections,
	splitAnswerSegments,
	splitAtStepsMark,
	splitSourceFigures,
	stripFigTokens,
	untokenedTemplateFigs,
} from "./v2.ts";

const F28 = {
	id: "F28",
	src: "images/第4回/w4_01.png",
	caption: "固有ベクトル",
};
const T1 = { id: "T1", kind: "template", template: "eigen", anim: true };
const T2 = { id: "T2", kind: "template", template: "linmap", anim: true };

const S26 = {
	id: "S26-1",
	kind: "aux",
	title: "固有ベクトルの向き",
	look: "$A\\mathbf{x}$ が $\\mathbf{x}$ と同じ向きになるところ。",
	caution: "",
};

const strip = (segs) =>
	segs.map((s) => (s.type === "md" ? ["md", s.text] : ["fig", s.fig.id]));

test("本文を、図の印のところで文と図に分ける", () => {
	const md =
		"はじめの文。\n\n[[fig:F28]]\n\nあいだの文。\n[[ fig : T1 ]]\nおわり。";
	const segs = splitAnswerSegments(md, [F28, T1]);
	assert.deepEqual(strip(segs), [
		["md", "はじめの文。"],
		["fig", "F28"],
		["md", "あいだの文。"],
		["fig", "T1"],
		["md", "おわり。"],
	]);
	// React の鍵は重ならない
	assert.equal(new Set(segs.map((s) => s.key)).size, segs.length);
});

test("figures に無い id の印は消し、前後の文はつなげる", () => {
	const segs = splitAnswerSegments("前。\n[[fig:F99]]\n後。", [F28]);
	assert.deepEqual(strip(segs), [["md", "前。\n\n後。"]]);
});

test("同じ図の印が2回あっても、鍵は別になる", () => {
	const segs = splitAnswerSegments("[[fig:F28]]\n本文\n[[fig:F28]]", [F28]);
	assert.deepEqual(strip(segs), [
		["fig", "F28"],
		["md", "本文"],
		["fig", "F28"],
	]);
	assert.notEqual(segs[0].key, segs[2].key);
});

test("図が無ければ本文そのまま。空の本文は何も出さない", () => {
	assert.deepEqual(strip(splitAnswerSegments("$x^2$ です", null)), [
		["md", "$x^2$ です"],
	]);
	assert.deepEqual(splitAnswerSegments("", [F28]), []);
	assert.deepEqual(splitAnswerSegments(null, null), []);
});

test("印のないテンプレート図だけを、手順のあとに出す図として返す（教科書の図は返さない）", () => {
	const extra = untokenedTemplateFigs("本文 [[fig:T1]]", [F28, T1, T2]);
	assert.deepEqual(
		extra.map((f) => f.id),
		["T2"],
	);
	// id が T 数字なら kind が無くてもテンプレート図とみなす
	assert.deepEqual(
		untokenedTemplateFigs("", [{ id: "T3", template: "solve" }]).map(
			(f) => f.id,
		),
		["T3"],
	);
});

test("隠すときの鍵：教科書の図は id、テンプレート図は種類ごと", () => {
	assert.equal(figHideKey(F28), "F28");
	assert.equal(figHideKey(T1), "T:eigen");
	assert.equal(figHideKey({ id: "T4" }), "T:T4");
});

test("補足の図（kind aux・id S26-1）を見分ける。隠すときの鍵は id", () => {
	assert.equal(isAuxFig(S26), true);
	assert.equal(isAuxFig({ id: "S26-1" }), true); // kind が無くても id の形で分かる
	assert.equal(isAuxFig({ id: "X", kind: "aux" }), true);
	assert.equal(isAuxFig(F28), false);
	assert.equal(isAuxFig(T1), false);
	assert.equal(isAuxFig(null), false);
	assert.equal(figHideKey(S26), "S26-1");
	// kind が aux なら、id や template が付いていてもテンプレート図とはみなさない
	assert.equal(isTemplateFig({ id: "T1", kind: "aux" }), false);
	assert.equal(isTemplateFig({ ...S26, template: "eigen" }), false);
});

test("補足の図は、本文の図・手順のあとの図としては出さない", () => {
	// 本文に図の印の形で書かれていても図にしない（印の形にも合わない）
	assert.deepEqual(
		strip(
			splitAnswerSegments("前。\n[[fig:F28]]\n後。[[fig:S26-1]]", [S26, F28]),
		),
		[
			["md", "前。"],
			["fig", "F28"],
			["md", "後。[[fig:S26-1]]"],
		],
	);
	// id が印の形（T1）でも、kind が aux なら本文に置かない
	const odd = { id: "T1", kind: "aux", title: "x" };
	assert.deepEqual(strip(splitAnswerSegments("a\n[[fig:T1]]\nb", [odd])), [
		["md", "a\n\nb"],
	]);
	assert.deepEqual(untokenedTemplateFigs("本文", [S26, odd, F28]), []);
	assert.deepEqual(
		untokenedTemplateFigs("本文", [S26, T2]).map((f) => f.id),
		["T2"],
	);
});

test("回答の下に出す補足の図は、id の形が合う最初の1つだけ", () => {
	assert.equal(pickAuxFig([F28, T1, S26]), S26);
	assert.equal(pickAuxFig([S26, { ...S26, id: "S27-1" }])?.id, "S26-1");
	assert.equal(pickAuxFig([F28, T1]), null);
	assert.equal(pickAuxFig([{ id: "../x", kind: "aux" }]), null); // id は図を取りにいくパスになる
	assert.equal(pickAuxFig([{ id: "S26-10", kind: "aux" }]), null);
	assert.equal(pickAuxFig(null), null);
});

test("下書きからは図の印を消す", () => {
	assert.equal(stripFigTokens("a\n\n[[fig:F28]]\n\nb"), "a\n\nb");
});

test("手順の印で本文を前後に分ける", () => {
	assert.deepEqual(splitAtStepsMark("前\n<!-- steps -->\n後"), {
		before: "前\n",
		after: "\n後",
	});
	assert.deepEqual(splitAtStepsMark("前 {{steps}} 後"), {
		before: "前 ",
		after: " 後",
	});
	assert.deepEqual(splitAtStepsMark("印なし"), {
		before: "印なし",
		after: null,
	});
});

test("出典の本文の図の参照「(images/…)」で区切る", () => {
	const segs = splitSourceFigures(
		"ベクトルの大きさ。\n\n  (images/第1回/w1_01.png)\n\n次の段落 ![図](images/第1回/w1_02.png) 終わり",
	);
	assert.deepEqual(
		segs.map((s) =>
			s.type === "md" ? ["md", s.text.trim()] : ["fig", s.path],
		),
		[
			["md", "ベクトルの大きさ。"],
			["fig", "images/第1回/w1_01.png"],
			["md", "次の段落"],
			["fig", "images/第1回/w1_02.png"],
			["md", "終わり"],
		],
	);
});

test("出典の表示名と、本文を取りにいく問い合わせ", () => {
	assert.equal(
		citationLabel({ label: "教科書 4.2「固有値」 例題4.1" }),
		"教科書 4.2「固有値」 例題4.1",
	);
	assert.equal(
		citationLabel({ sec_no: "4.2", sub: "固有値", label: null }),
		"4.2 「固有値」",
	);
	assert.deepEqual(citationQuery({ uid: "V0003", line: 10 }), { uid: "V0003" });
	assert.deepEqual(citationQuery({ line: 120, example: "例題4.1" }), {
		line: "120",
		label: "例題4.1",
	});
	assert.equal(citationQuery({ label: "どこか" }), null);
});

test("履歴の復元：choice_id から1つ前の回答の選択肢・チップのラベルを探す", () => {
	const v2 = {
		kind: "clarify",
		options: [{ id: "o1", label: "$A$ の行列式" }],
		chips: [{ id: "c1", label: "もう少し詳しく" }],
	};
	assert.equal(choiceLabel(v2, "o1"), "$A$ の行列式");
	assert.equal(choiceLabel(v2, "c1"), "もう少し詳しく");
	assert.equal(choiceLabel(v2, "zz"), null);
	assert.equal(
		choiceLabel({ kind: "confirm_matrix", options: [] }, "confirm_ok"),
		"合っている",
	);
	assert.equal(choiceLabel(null, "o1"), null);
});

test("行列の入力：貼り付け・マスの読み取り・LaTeX", () => {
	assert.deepEqual(parseMatrixPaste("1 2 3 / 4 5 6"), [
		["1", "2", "3"],
		["4", "5", "6"],
	]);
	assert.deepEqual(parseMatrixPaste("1/2, 3; -1 4"), [
		["1/2", "3"],
		["-1", "4"],
	]);
	assert.equal(isValidCell(""), true);
	assert.equal(isValidCell("−3"), true);
	assert.equal(isValidCell("2a"), true);
	assert.equal(isValidCell("1/2"), true);
	assert.equal(isValidCell("1+"), false);
	assert.equal(normalizeCell(""), "0");
	assert.equal(normalizeCell(" +5 "), "5");
	assert.equal(normalizeCell("−2"), "-2");
	assert.equal(
		matrixLatex({
			name: "A",
			rows: [
				["1", "2"],
				["3", "4"],
			],
			operation: "det",
		}),
		"A = \\begin{pmatrix}1 & 2 \\\\ 3 & 4\\end{pmatrix}",
	);
	assert.equal(
		matrixLatex({ name: "B", rows: [["1", "1", "2"]], operation: "solve" }),
		"B = \\left(\\begin{array}{cc|c}1 & 1 & 2\\end{array}\\right)",
	);
});

test("数式の中のバックスラッシュだけを二重にする", () => {
	assert.equal(protectMath("a \\ b $x \\\\ y$"), "a \\ b $x \\\\\\\\ y$");
});

test("数式の中の _ * ~ < は Markdown に読まれないようにエスケープする（式の外はそのまま）", () => {
	assert.equal(
		protectMath("_a_ $a_{1}\\tilde{a}_{1}$"),
		"_a_ $a\\_{1}\\\\tilde{a}\\_{1}$",
	);
	assert.equal(protectMath("$x<y, a*b$"), "$x\\<y, a\\*b$");
});

test("本文の参照は、出典にある塊を除いて出す", () => {
	const refs = [
		{ label: "例題2.4", uid: "V0068" },
		{ label: "定理3.6", uid: "V0131" },
		{ label: "", uid: "V0001" },
	];
	const out = refsNotCited(refs, [{ uid: "V0131", label: "教科書 3.2" }]);
	assert.deepEqual(out, [{ label: "例題2.4", uid: "V0068" }]);
	assert.deepEqual(refsNotCited(undefined, []), []);
	assert.deepEqual(refAsCitation(out[0]), {
		uid: "V0068",
		label: "例題2.4",
		example: "例題2.4",
	});
});

test("回答の本文を出どころ（説明・図・計算・教科書）ごとに分ける", () => {
	const md = [
		"説明の文。",
		"**システムが描いた図**",
		"見るポイント\n\n[[fig:T1]]",
		"**✓ システムが計算して確かめた結果**",
		"計算の結果",
		"**教科書の該当箇所**",
		"> **教科書の原文**（9.1「テストの節」）\n>\n> 原文 A\n\n> **教科書の原文**（9.2「別の節」）\n>\n> 原文 B",
	].join("\n\n");
	const secs = splitAnswerSections(md);
	assert.deepEqual(
		secs.map((s) => s.kind),
		["text", "figure", "calc", "book"],
	);
	assert.equal(secs[0].md, "説明の文。");
	assert.ok(!secs[3].md.includes("教科書の該当箇所"));
	assert.deepEqual(bookSummary(secs[3].md), {
		first: "9.1「テストの節」",
		more: 1,
	});
	// 見出しが無い回答はそのまま 1 つ
	assert.deepEqual(splitAnswerSections("ただの文"), [
		{ kind: "text", md: "ただの文" },
	]);
});

test("教科書の原文の引用は、教科書ページと同じく数式の Markdown のエスケープを戻す", () => {
	// 元データの \\\\（行区切り）・\\{（集合の括弧）は Markdown が \\・\{ に戻す前提
	const src =
		"$\\begin{pmatrix}1&2 \\\\\\\\3&4\\end{pmatrix}$ と $W = \\\\{ x \\mid Ax = 0 \\\\}$";
	assert.equal(
		bookMd(src),
		"$\\begin{pmatrix}1&2 \\\\3&4\\end{pmatrix}$ と $W = \\{ x \\mid Ax = 0 \\}$",
	);
	// 閉じていない ** の段落は記号を外す。閉じている段落はそのまま
	assert.equal(bookMd("**例.\n\n**定理** です"), "例.\n\n**定理** です");
});

// ---- 行列を質問の文に書き込む（入力欄の「質問に入れる」）
test("matrixText: 入力欄の行列を文に書く形にする", () => {
	assert.equal(
		matrixText({
			name: "A",
			rows: [
				["1", "0"],
				["0", "1"],
				["1", "1"],
			],
			operation: null,
		}),
		"A = [[1,0],[0,1],[1,1]]",
	);
});

test("inlineMatrixMath: 文の中の行列を数式にする（名前つき・分数）", () => {
	assert.equal(
		inlineMatrixMath("A = [[1,0],[0,1],[1,1]]、A で (2,3,5) に移る点は？"),
		"$A = \\begin{pmatrix}1 & 0 \\\\ 0 & 1 \\\\ 1 & 1\\end{pmatrix}$、A で (2,3,5) に移る点は？",
	);
	assert.equal(
		inlineMatrixMath("[[1/2, -3/4],[a, λ]] の行列式"),
		"$\\begin{pmatrix}\\frac{1}{2} & -\\frac{3}{4} \\\\ a & λ\\end{pmatrix}$ の行列式",
	);
});

test("inlineMatrixMath: 行列でないものと、$ を含む文は変えない", () => {
	assert.equal(inlineMatrixMath("点 (2,3) と [1,2]"), "点 (2,3) と [1,2]");
	assert.equal(inlineMatrixMath("$A$ = [[1,2],[3,4]]"), "$A$ = [[1,2],[3,4]]");
	assert.equal(inlineMatrixMath("[[1,,2]]"), "[[1,,2]]");
	assert.equal(hasInlineMatrix("A = [[1,2],[3,4]]"), true);
	assert.equal(hasInlineMatrix("(1,2) と [3,4]"), false);
});

test("nextMatrixName: 文で使っていない名前", () => {
	assert.equal(nextMatrixName(""), "A");
	assert.equal(nextMatrixName("A = [[1,2],[3,4]]、"), "B");
	assert.equal(nextMatrixName("A = [[1]]、B = [[2]]、"), "C");
});

test("inlineMatrixMath: 入力欄で書けない形のマス（& や \\）は数式にしない", () => {
	assert.equal(inlineMatrixMath("[[1&2,3],[4,5]]"), "[[1&2,3],[4,5]]");
	assert.equal(
		inlineMatrixMath("[[\\href{x}{y},1],[2,3]]"),
		"[[\\href{x}{y},1],[2,3]]",
	);
	assert.equal(
		inlineMatrixMath("[[−1, 2a],[θ, 0.5]]"),
		"$\\begin{pmatrix}-1 & 2a \\\\ θ & 0.5\\end{pmatrix}$",
	);
});

test("pickMatrixName: 新しく打った大文字 1 文字を名前にする", () => {
	assert.equal(pickMatrixName("AB", "A"), "B"); // 後ろに打った
	assert.equal(pickMatrixName("BA", "A"), "B"); // 前に打った
	assert.equal(pickMatrixName("b", ""), "B");
	assert.equal(pickMatrixName("AA", "A"), "A");
	assert.equal(pickMatrixName("1", "A"), "");
	assert.equal(pickMatrixName("", "A"), "");
});

test("splitAnswerSections: 教科書の例・計算の例は別の段（見出しだけの行のとき）", () => {
	const md =
		"説明の文。\n\n**教科書の例**\n\n> **2.1 例1**\n>\n> 例の文。\n\n**計算の例**\n\n$$A$$\n\n**教科書の該当箇所**\n\n> 原文";
	assert.deepEqual(
		splitAnswerSections(md).map((s) => s.kind),
		["text", "bookExample", "calcExample", "book"],
	);
	// 前の流れの見出し（後ろに注記が付く）は説明の続きのまま
	assert.deepEqual(
		splitAnswerSections(
			"説明。\n\n**計算の例**（数はシステムが計算）\n\n$$A$$",
		).map((s) => s.kind),
		["text"],
	);
});

test("splitAnswerSections: 説明で使った教科書の例の原文は別の種類（閉じて出す）", () => {
	const md =
		"説明の文。教科書の例では…。\n\n**教科書の例の原文**\n\n> **2.2「節」 例題2.2**\n>\n> 例の文。\n\n**教科書の該当箇所**\n\n> 原文";
	const secs = splitAnswerSections(md);
	assert.deepEqual(
		secs.map((s) => s.kind),
		["text", "bookExampleSource", "book"],
	);
	assert.equal(bookExamplePlace(secs[1].md), "2.2「節」 例題2.2");
});

test("splitAnswerSections: 計算の例の手順は別の種類（閉じて出す）", () => {
	const md =
		"説明。\n\n**システムが計算した例で見ると**（教科書にない数の例）\n\nこの例では…\n\n**計算の例の手順**\n\n$$A$$";
	assert.deepEqual(
		splitAnswerSections(md).map((s) => s.kind),
		["text", "calcExampleSteps"],
	);
});
