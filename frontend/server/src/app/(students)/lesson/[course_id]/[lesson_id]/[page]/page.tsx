"use client";

import {
	ArrowLeft,
	ChevronLeft,
	ChevronRight,
	Highlighter,
	MessageCircle,
	Plus,
	X,
} from "lucide-react";
import { useParams, useRouter } from "next/navigation";
import {
	memo,
	type MouseEvent as ReactMouseEvent,
	useCallback,
	useEffect,
	useId,
	useRef,
	useState,
} from "react";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import { useTextbookLayoutHints } from "@/components/shared/useTextbookLayoutHints";
import { TutorChat } from "@/components/students/tutor/TutorChat";
import TcAccessTime from "@/components/tc_access_time";
import { Button } from "@/components/ui/button";
import { useSidebar } from "@/components/ui/sidebar";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import axios from "@/lib/axios";
import {
	highlightPassage,
	PENDING_FOCUS_KEY,
	SHOW_IN_TEXTBOOK_EVENT,
	type ShowInTextbookDetail,
} from "@/lib/tutor/sourcePage";

// -----------------------------------------------------------------------
// DOM ハイライト適用ユーティリティ（コンポーネント外で定義）
// -----------------------------------------------------------------------

const MARKER_COLOR_MAP: Record<string, string> = {
	yellow: "#fff59d",
	pink: "#ffd6eb",
	green: "#d9fdd3",
	blue: "#dbeafe",
	orange: "#ffe4bf",
};

const STUDENT_RESUME_KEY = "student-last-learning-v1";

type StudentResumeSnapshot = {
	courseId: number;
	lessonItemId: number;
	page: number;
	href: string;
	savedAt: string;
};

function resolveMarkerColor(color: string | null | undefined): string {
	if (!color) return MARKER_COLOR_MAP.yellow;
	return MARKER_COLOR_MAP[color] ?? color;
}

function removeHighlights(container: HTMLElement) {
	container.querySelectorAll("span[data-textbook-marker]").forEach((span) => {
		const parent = span.parentNode;
		if (!parent) return;
		while (span.firstChild) parent.insertBefore(span.firstChild, span);
		parent.removeChild(span);
	});
	container
		.querySelectorAll<HTMLElement>("[data-textbook-marker-math='true']")
		.forEach((el) => {
			el.removeAttribute("data-textbook-marker-math");
			el.removeAttribute("data-marker-id");
			el.style.backgroundColor = "";
			el.style.borderRadius = "";
			el.style.boxShadow = "";
			el.style.cursor = "";
			el.title = "";
		});
	container.normalize();
}

// 空白を正規化（比較用）。連続空白・改行を1スペースにし trim
function normalizeSpaces(s: string): string {
	return s.replace(/\s+/g, " ").trim();
}

function isIgnoredForMarker(node: Node): boolean {
	const parent =
		node.nodeType === Node.ELEMENT_NODE
			? (node as Element)
			: node.parentElement;
	if (!parent) return true;
	return !!parent.closest(
		"mjx-assistive-mml, .MJX_Assistive_MathML, script, style, noscript",
	);
}

function getMarkerTextNodes(container: HTMLElement): Text[] {
	const walker = document.createTreeWalker(
		container,
		NodeFilter.SHOW_TEXT,
		null,
	);
	const nodes: Text[] = [];
	let node = walker.nextNode() as Text | null;
	while (node) {
		if ((node.nodeValue?.length ?? 0) > 0 && !isIgnoredForMarker(node)) {
			nodes.push(node);
		}
		node = walker.nextNode() as Text | null;
	}
	return nodes;
}

function getMarkerFullText(container: HTMLElement): string {
	return getMarkerTextNodes(container)
		.map((n) => n.nodeValue ?? "")
		.join("");
}

function getMathJaxContainerIndex(
	container: HTMLElement,
	node: Node,
): number | null {
	const base =
		node.nodeType === Node.ELEMENT_NODE
			? (node as Element)
			: node.parentElement;
	if (!base) return null;
	const math = base.closest("mjx-container");
	if (!math) return null;
	const all = Array.from(container.querySelectorAll("mjx-container"));
	const idx = all.indexOf(math as Element);
	return idx >= 0 ? idx : null;
}

function getMathJaxContainerByIndex(
	container: HTMLElement,
	index: number | null,
): HTMLElement | null {
	if (typeof index !== "number" || index < 0) return null;
	const mathEls = container.querySelectorAll<HTMLElement>("mjx-container");
	return mathEls[index] ?? null;
}

function getMathJaxReadableText(mathEl: HTMLElement | null): string {
	if (!mathEl) return "";
	const assistiveText =
		mathEl
			.querySelector("mjx-assistive-mml, .MJX_Assistive_MathML")
			?.textContent?.trim() ?? "";
	if (assistiveText) return assistiveText;
	const ariaLabel = mathEl.getAttribute("aria-label")?.trim() ?? "";
	if (ariaLabel) return ariaLabel;
	return mathEl.textContent?.trim() ?? "";
}

function getSingleMathJaxIndexFromRange(
	container: HTMLElement,
	range: Range,
): number | null {
	const mathEls = Array.from(
		container.querySelectorAll<HTMLElement>("mjx-container"),
	);
	const hit = mathEls
		.map((el, idx) => ({ el, idx }))
		.filter(({ el }) => {
			try {
				return range.intersectsNode(el);
			} catch {
				return false;
			}
		})
		.map(({ idx }) => idx);
	return hit.length === 1 ? hit[0] : null;
}

function getMathJaxIndexesFromRange(
	container: HTMLElement,
	range: Range,
): number[] {
	const mathEls = Array.from(
		container.querySelectorAll<HTMLElement>("mjx-container"),
	);
	return mathEls
		.map((el, idx) => ({ el, idx }))
		.filter(({ el }) => {
			try {
				return range.intersectsNode(el);
			} catch {
				return false;
			}
		})
		.map(({ idx }) => idx);
}

// container.textContent と同じ基準で、任意の DOM 境界点を「文字オフセット」に変換する
function boundaryToTextOffset(
	container: HTMLElement,
	boundaryNode: Node,
	boundaryOffset: number,
): number | null {
	const nodes = getMarkerTextNodes(container);
	let acc = 0;

	// 境界が Text ノード内なら直接
	if (
		boundaryNode.nodeType === Node.TEXT_NODE &&
		!isIgnoredForMarker(boundaryNode)
	) {
		for (const node of nodes) {
			const len = node.nodeValue?.length ?? 0;
			if (node === boundaryNode)
				return acc + Math.min(Math.max(boundaryOffset, 0), len);
			acc += len;
		}
		return null;
	}

	// Element などの場合は、その境界位置を示す collapsed Range を作り、
	// 各テキストノードの先頭が境界以上になる最初の位置を返す
	const br = document.createRange();
	try {
		br.setStart(boundaryNode, boundaryOffset);
		br.collapse(true);
	} catch {
		return null;
	}

	for (const node of nodes) {
		const len = node.nodeValue?.length ?? 0;
		const cmp = br.comparePoint(node, 0);
		if (cmp >= 0) {
			// このテキストノード先頭が境界以上 → 現在の acc が境界位置
			return acc;
		}
		acc += len;
	}

	// 境界が全テキストノードより後ろなら、全文末尾
	return acc;
}

// Range から container.textContent 基準のオフセット [start, end) を求める
function rangeToTextOffsets(
	container: HTMLElement,
	range: Range,
): { start: number; end: number } | null {
	const start = boundaryToTextOffset(
		container,
		range.startContainer,
		range.startOffset,
	);
	const end = boundaryToTextOffset(
		container,
		range.endContainer,
		range.endOffset,
	);
	if (typeof start === "number" && typeof end === "number" && end > start) {
		return { start, end };
	}

	// フォールバック: 交差しているテキストノード群から最小/最大オフセットを推定
	const nodes = getMarkerTextNodes(container);
	let acc = 0;
	let startGuess: number | null = null;
	let endGuess: number | null = null;

	for (const node of nodes) {
		const len = node.nodeValue?.length ?? 0;
		const nodeStart = acc;
		const nodeEnd = acc + len;
		let intersects = false;
		try {
			intersects = range.intersectsNode(node);
		} catch {
			intersects = false;
		}

		if (intersects) {
			if (startGuess === null) startGuess = nodeStart;
			endGuess = nodeEnd;
		}
		acc = nodeEnd;
	}

	if (
		typeof startGuess === "number" &&
		typeof endGuess === "number" &&
		endGuess > startGuess
	) {
		return { start: startGuess, end: endGuess };
	}
	return null;
}

// マーカー位置の検索結果（開始インデックスとハイライトする長さ）
type MarkerMatch = { start: number; length: number };

// コンテナ全体のプレーンテキスト上で、マーカーの位置を探す
function findMarkerPositionInFullText(
	fullText: string,
	marker: TextbookMarkerType,
): MarkerMatch | null {
	const target = marker.exact_text.trim();
	if (!target) return null;

	const normTarget = normalizeSpaces(target);

	// 1) 完全一致で検索（prefix/suffix は空白正規化して比較）
	let pos = 0;
	while (pos <= fullText.length - target.length) {
		const idx = fullText.indexOf(target, pos);
		if (idx === -1) break;

		const prefixLen = marker.text_prefix?.length ?? 0;
		const suffixLen = marker.text_suffix?.length ?? 0;
		const rawPrefix = fullText.slice(
			Math.max(0, idx - Math.max(prefixLen, 40)),
			idx,
		);
		const rawSuffix = fullText.slice(
			idx + target.length,
			idx + target.length + Math.max(suffixLen, 40),
		);
		const prefixOk =
			!marker.text_prefix ||
			normalizeSpaces(rawPrefix).endsWith(normalizeSpaces(marker.text_prefix));
		const suffixOk =
			!marker.text_suffix ||
			normalizeSpaces(rawSuffix).startsWith(
				normalizeSpaces(marker.text_suffix),
			);

		if (prefixOk && suffixOk) return { start: idx, length: target.length };
		pos = idx + target.length;
	}

	// 2) exact_text の最初の出現だけ使う
	const fallback = fullText.indexOf(target);
	if (fallback >= 0) return { start: fallback, length: target.length };

	// 3) 空白正規化した文字列で探す（改行・スペース差対策）
	for (let i = 0; i <= fullText.length - normTarget.length; i++) {
		let len = normTarget.length;
		const maxLen = Math.min(target.length + 300, fullText.length - i);
		for (; len <= maxLen; len++) {
			const slice = fullText.slice(i, i + len);
			if (normalizeSpaces(slice) === normTarget) {
				return { start: i, length: len };
			}
		}
	}
	return null;
}

// プレーンテキスト上のオフセット範囲 [start, end) から DOM Range を構築
function createRangeFromOffsets(
	container: HTMLElement,
	start: number,
	end: number,
): Range | null {
	const nodes = getMarkerTextNodes(container);
	let acc = 0;
	const range = document.createRange();
	let startSet = false;
	let endSet = false;

	for (const node of nodes) {
		const len = node.nodeValue?.length ?? 0;
		const nodeStart = acc;
		const nodeEnd = acc + len;

		if (!startSet && start >= nodeStart && start <= nodeEnd) {
			range.setStart(node, start - nodeStart);
			startSet = true;
		}

		if (startSet && end >= nodeStart && end <= nodeEnd) {
			range.setEnd(node, end - nodeStart);
			endSet = true;
			break;
		}

		acc = nodeEnd;
	}

	// start/end のどちらかでも決まらなければ不正なオフセットとして扱う
	if (startSet && endSet && !range.collapsed) {
		return range;
	}
	return null;
}

// note フィールドからオフセット情報をパース（新規マーカー用）
function parseMarkerNote(note: string | null): {
	offsets: { start: number; end: number } | null;
	mathIndex: number | null;
	mathIndexes: number[];
} {
	if (!note) return { offsets: null, mathIndex: null, mathIndexes: [] };
	try {
		const parsed = JSON.parse(note) as {
			s?: number;
			e?: number;
			mjx?: number;
			mjx_list?: unknown;
		};
		const offsets =
			typeof parsed.s === "number" &&
			typeof parsed.e === "number" &&
			parsed.s >= 0 &&
			parsed.e >= parsed.s
				? { start: parsed.s, end: parsed.e }
				: null;
		const mathIndex =
			typeof parsed.mjx === "number" && parsed.mjx >= 0 ? parsed.mjx : null;
		const mathIndexes = Array.isArray(parsed.mjx_list)
			? parsed.mjx_list.filter(
					(v): v is number => typeof v === "number" && v >= 0,
				)
			: [];
		return { offsets, mathIndex, mathIndexes };
	} catch {
		return { offsets: null, mathIndex: null, mathIndexes: [] };
	}
}

function parseOffsetsFromNote(
	note: string | null,
): { start: number; end: number } | null {
	if (!note) return null;
	try {
		const parsed = JSON.parse(note) as { s?: number; e?: number };
		if (
			typeof parsed.s === "number" &&
			typeof parsed.e === "number" &&
			parsed.s >= 0 &&
			parsed.e >= parsed.s
		) {
			return { start: parsed.s, end: parsed.e };
		}
	} catch {
		// 旧データなど JSON でない場合は無視
	}
	return null;
}

function applyHighlightsToDOM(
	container: HTMLElement,
	markers: TextbookMarkerType[],
) {
	removeHighlights(container);
	if (!markers.length) return;
	let markerFullTextCache: string | null = null;

	// 長いものから先に処理（短いマーカーが長いものの内側にあるのを防ぐ）
	const sorted = [...markers].sort(
		(a, b) => b.exact_text.length - a.exact_text.length,
	);

	for (const marker of sorted) {
		const target = marker.exact_text.trim();
		if (!target) continue;

		const normTarget = normalizeSpaces(target);
		const parsedNote = parseMarkerNote(marker.note);
		const offsets = parsedNote.offsets ?? parseOffsetsFromNote(marker.note);
		let range: Range | null = null;

		if (parsedNote.mathIndexes.length > 0) {
			const mathEls = container.querySelectorAll<HTMLElement>("mjx-container");
			for (const idx of parsedNote.mathIndexes) {
				const mathEl = mathEls[idx];
				if (!mathEl) continue;
				const color = marker.color || "yellow";
				mathEl.setAttribute("data-textbook-marker-math", "true");
				mathEl.setAttribute("data-marker-id", String(marker.id));
				const resolvedColor = resolveMarkerColor(color);
				mathEl.style.backgroundColor = resolvedColor;
				mathEl.style.borderRadius = "0.2em";
				mathEl.style.boxShadow = `inset 0 -0.35em 0 ${resolvedColor}`;
				mathEl.style.cursor = "context-menu";
				mathEl.title = "右クリックでマーカーを削除";
			}
			// offsets がある場合は本文側も続けてハイライトする
			if (!offsets) continue;
		}

		if (typeof parsedNote.mathIndex === "number") {
			const mathEls = container.querySelectorAll<HTMLElement>("mjx-container");
			const mathEl = mathEls[parsedNote.mathIndex];
			if (mathEl) {
				const color = marker.color || "yellow";
				const resolvedColor = resolveMarkerColor(color);
				mathEl.setAttribute("data-textbook-marker-math", "true");
				mathEl.setAttribute("data-marker-id", String(marker.id));
				mathEl.style.backgroundColor = resolvedColor;
				mathEl.style.borderRadius = "0.2em";
				mathEl.style.boxShadow = `inset 0 -0.35em 0 ${resolvedColor}`;
				mathEl.style.cursor = "context-menu";
				mathEl.title = "右クリックでマーカーを削除";
				// offsets がある場合は本文側も続けてハイライトする
				if (!offsets) continue;
			}
		}

		// 1) まず保存済みオフセットから Range を復元してみる
		if (offsets) {
			range = createRangeFromOffsets(container, offsets.start, offsets.end);
			if (range && !range.collapsed) {
				const rendered = range.toString();
				const normRendered = normalizeSpaces(rendered);

				// オフセットが明らかにおかしい（極端に短い/長い or 内容が全然違う）場合は無効として扱う
				const tooShort =
					normRendered.length <
					Math.min(normTarget.length * 0.4, normTarget.length - 10);
				const tooLong = normRendered.length > normTarget.length + 300;
				const headMatch =
					normTarget.length <= 30 ||
					normRendered.startsWith(
						normTarget.slice(0, Math.min(30, normTarget.length)),
					);

				if (tooShort || tooLong || !headMatch) {
					range = null;
				}
			}
		}

		// 2) オフセットが使えない場合は、現在の本文テキストから検索して位置を決める
		if (!range) {
			if (markerFullTextCache === null) {
				markerFullTextCache = getMarkerFullText(container);
			}
			if (!markerFullTextCache) continue;
			const match = findMarkerPositionInFullText(markerFullTextCache, marker);
			if (!match) continue;
			const end = match.start + match.length;
			range = createRangeFromOffsets(container, match.start, end);
		}

		if (!range || range.collapsed) continue;

		// 最後の安全装置：レンダリングされた範囲が極端に長すぎる場合はスキップ（ページ全体が塗られるのを防ぐ）
		const finalRendered = range.toString();
		if (normalizeSpaces(finalRendered).length > normTarget.length + 400)
			continue;

		const spanAttrs = (span: HTMLSpanElement) => {
			span.setAttribute("data-textbook-marker", "true");
			span.setAttribute("data-marker-id", String(marker.id));
			span.style.backgroundColor = resolveMarkerColor(marker.color);
			// MathJaxの記号・数字が細かいノードに分かれる場合でも字間が開かないようにする
			span.style.padding = "0";
			span.style.borderRadius = "0.15em";
			span.style.cursor = "context-menu";
			span.title = "右クリックでマーカーを削除";
		};

		try {
			const span = document.createElement("span");
			spanAttrs(span);
			range.surroundContents(span);
		} catch {
			// ブロック要素をまたぐなどで一括で囲めない場合は、テキストノードごとに分割してハイライト
			applyHighlightBySegments(range, spanAttrs);
		}
	}
}

/** Range がブロックをまたぐ場合、テキストノード単位で span を当てる */
function applyHighlightBySegments(
	range: Range,
	spanAttrs: (span: HTMLSpanElement) => void,
) {
	const root =
		range.commonAncestorContainer.nodeType === Node.ELEMENT_NODE
			? (range.commonAncestorContainer as Element)
			: range.commonAncestorContainer.parentElement;
	if (!root) return;

	const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
	const segments: { node: Text; start: number; end: number }[] = [];
	let node = walker.nextNode() as Text | null;

	while (node) {
		if ((node.nodeValue?.length ?? 0) > 0 && range.intersectsNode(node)) {
			const len = node.length;
			const segStart = node === range.startContainer ? range.startOffset : 0;
			const segEnd = node === range.endContainer ? range.endOffset : len;
			if (segStart < segEnd) {
				segments.push({ node, start: segStart, end: segEnd });
			}
		}
		node = walker.nextNode() as Text | null;
	}

	for (const { node: textNode, start, end } of segments) {
		// 改行や段落間の空白だけのセグメントはレイアウト崩れの原因になるのでスキップ
		const slice = textNode.data.slice(start, end);
		if (/^[\n\r\t ]*$/.test(slice)) continue;
		try {
			const seg = document.createRange();
			seg.setStart(textNode, start);
			seg.setEnd(textNode, end);
			const span = document.createElement("span");
			spanAttrs(span);
			seg.surroundContents(span);
		} catch {
			// このセグメントはスキップ（既に別の span に含まれている等）
		}
	}
}

// 新APIのレスポンス型定義
type LessonPageType = {
	id: number;
	lesson_id: number;
	page_number: number;
	title: string | null;
	raw_content_id: number | null;
	rendered_content_id: number | null;
	is_active: boolean;
	raw_content_body: string | null;
	rendered_content_body: string | null;
};

type LessonItemType = {
	id: number;
	lesson_id: number;
	title: string;
	item_content_type: string;
	display_order: number;
};

type TextbookMarkerType = {
	id: number;
	user_id: number;
	lesson_page_id: number;
	exact_text: string;
	text_prefix: string;
	text_suffix: string;
	color: string;
	note: string | null;
	created_at: string;
	updated_at: string;
};

type PopupState = {
	exactText: string;
	textPrefix: string;
	textSuffix: string;
	top: number;
	left: number;
	startOffset: number | null;
	endOffset: number | null;
	mathJaxIndex: number | null;
	mathJaxIndexes: number[];
};

type MarkerContextMenuState = {
	markerId: number;
	top: number;
	left: number;
};

/** 「教科書で見る」で移る前にいた場所（「元のページに戻る」用。ページをまたいで保つ） */
const TUTOR_RETURN_KEY = "lms-tutor-return";
/** 「元のページに戻る」で戻った先で、元のスクロール位置に合わせる */
const TUTOR_RESTORE_SCROLL_KEY = "lms-tutor-restore-scroll";
type TutorReturn = { href: string; scrollY: number; label: string };

/** AI チューターのパネルを開いていたか（ページをまたいで保つ） */
const TUTOR_OPEN_STORAGE_KEY = "lms-tutor-open";
/** パネルを開いたときに左のサイドバーを自動で畳んだか（閉じたときに戻すため。ページをまたいで保つ） */
const SIDEBAR_AUTO_COLLAPSED_KEY = "lms-tutor-collapsed-sidebar";
/** この幅より狭い PC でパネルを開くと、本文がスマホより狭くなるので左のサイドバーを畳む */
const COLLAPSE_SIDEBAR_QUERY = "(max-width: 1279px)";

/** 選んだ範囲の文字。数式は読み上げ用のテキスト（例: EA=A）にする */
function selectedReadableText(range: Range): string {
	const div = document.createElement("div");
	div.append(range.cloneContents());
	for (const m of div.querySelectorAll("mjx-container")) {
		m.replaceWith(m.querySelector("mjx-assistive-mml")?.textContent ?? "");
	}
	for (const m of div.querySelectorAll("mjx-assistive-mml")) m.remove();
	const t = (div.textContent ?? "").replace(/\s+/g, " ").trim();
	return t || range.toString().replace(/\s+/g, " ").trim();
}

const MARKER_COLOR_OPTIONS = [
	{ value: "yellow", label: "黄", hex: "#fff59d" },
	{ value: "pink", label: "桃", hex: "#ffd6eb" },
	{ value: "green", label: "緑", hex: "#d9fdd3" },
	{ value: "blue", label: "青", hex: "#dbeafe" },
	{ value: "orange", label: "橙", hex: "#ffe4bf" },
] as const;

// -----------------------------------------------------------------------
// React.memo でラップ → content が変わった時のみ再レンダリング
// markers が変わっても BetterMathJax は再タイプセットしないので
// useEffect で差し込んだ <span> が消えない
// -----------------------------------------------------------------------
const TextbookContent = memo(function TextbookContent({
	text,
}: {
	text: string;
}) {
	return (
		<MathJaxSetup>
			<MathJax text={text} />
		</MathJaxSetup>
	);
});

function countSatisfiedMarkers(
	container: HTMLElement,
	markerList: TextbookMarkerType[],
): number {
	const mathEls = Array.from(
		container.querySelectorAll<HTMLElement>("mjx-container"),
	);

	let satisfied = 0;
	for (const marker of markerList) {
		const markerId = String(marker.id);
		const noteInfo = parseMarkerNote(marker.note);
		const hasTextHighlight =
			container.querySelector(
				`span[data-textbook-marker][data-marker-id="${markerId}"]`,
			) !== null;

		let hasRequiredMathHighlight = true;
		if (noteInfo.mathIndexes.length > 0) {
			hasRequiredMathHighlight = noteInfo.mathIndexes.every((idx) => {
				const mathEl = mathEls[idx];
				return (
					!!mathEl &&
					mathEl.getAttribute("data-marker-id") === markerId &&
					mathEl.getAttribute("data-textbook-marker-math") === "true"
				);
			});
		} else if (typeof noteInfo.mathIndex === "number") {
			const mathEl = mathEls[noteInfo.mathIndex];
			hasRequiredMathHighlight =
				!!mathEl &&
				mathEl.getAttribute("data-marker-id") === markerId &&
				mathEl.getAttribute("data-textbook-marker-math") === "true";
		}

		const hasOffsets = !!noteInfo.offsets;
		const ok =
			hasRequiredMathHighlight &&
			(!hasOffsets ||
				hasTextHighlight ||
				marker.exact_text.startsWith("[math:"));
		if (ok) satisfied += 1;
	}
	return satisfied;
}

const LessonPage = () => {
	const router = useRouter();
	const params = useParams();
	const course_id = params.course_id as string;
	const lesson_item_id = params.lesson_id as string; // URL上は lesson_id だが実際は lesson_item_id
	const page = params.page as string;

	const [lessonItem, setLessonItem] = useState<LessonItemType | null>(null);
	const [pages, setPages] = useState<LessonPageType[]>([]);
	const [currentPage, setCurrentPage] = useState<LessonPageType | null>(null);
	const [content, setContent] = useState<string>("");
	const [loading, setLoading] = useState(true);
	const [error, setError] = useState<string | null>(null);
	const [markers, setMarkers] = useState<TextbookMarkerType[]>([]);
	const [markerMode, setMarkerMode] = useState(false);
	// AI チューター（教科書を見ながら質問）サイドパネル。
	// 本文を隠さない非モーダルのパネルなので、開いたまま教科書をスクロールして読める
	const [tutorOpen, setTutorOpen] = useState(false);
	// 一度開いたら閉じても会話を残す（パネルを隠すだけで、TutorChat は破棄しない）
	const [tutorMounted, setTutorMounted] = useState(false);
	// 見出しの「＋」で新しい会話（押すたびに数を増やして TutorChat に伝える）
	const [tutorNewRequest, setTutorNewRequest] = useState(0);
	// 本文から選んだ部分を AI チューターの入力欄へ（「AIに聞く」）
	const [tutorQuote, setTutorQuote] = useState<{
		text: string;
		seq: number;
	} | null>(null);
	// 本文を選んだときに出す「AIに聞く」ボタン（マーカーモードでないとき）
	const [askPopup, setAskPopup] = useState<{
		text: string;
		top: number;
		left: number;
	} | null>(null);
	const askPopupRef = useRef<HTMLButtonElement | null>(null);
	const tutorPanelRef = useRef<HTMLElement | null>(null);
	const tutorPanelId = useId();
	const tutorButtonRef = useRef<HTMLButtonElement | null>(null);
	// ボタンで開いたときだけパネルへフォーカスを移す（ページを開いたときの自動復元では移さない）
	const tutorFocusOnOpenRef = useRef(false);
	const [showMarkerHint, setShowMarkerHint] = useState(true);
	const [popup, setPopup] = useState<PopupState | null>(null);
	const [contextMenu, setContextMenu] = useState<MarkerContextMenuState | null>(
		null,
	);
	const [markerSaving, setMarkerSaving] = useState(false);
	const [markerMessage, setMarkerMessage] = useState<string | null>(null);
	const [deletingMarkerIds, setDeletingMarkerIds] = useState<number[]>([]);
	const [updatingMarkerIds, setUpdatingMarkerIds] = useState<number[]>([]);
	const [selectedMarkerColor, setSelectedMarkerColor] =
		useState<string>("yellow");
	const containerRef = useRef<HTMLDivElement | null>(null);
	const popupRef = useRef<HTMLDivElement | null>(null);
	const contextMenuRef = useRef<HTMLDivElement | null>(null);
	const pointerDownRef = useRef(false);
	const lastPointerRef = useRef<{ x: number; y: number } | null>(null);
	const selectionChangeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
		null,
	);
	// markersの最新値をeffect内から参照するためのref
	const markersRef = useRef<TextbookMarkerType[]>([]);
	markersRef.current = markers;
	const deleteInFlightRef = useRef<Set<number>>(new Set());
	const applyRetryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
	const applyRetryRafRef = useRef<number | null>(null);

	// 表の列の性質（短い列は折り返さない）と、行に収まらない数式の目印を本文に書き込む
	useTextbookLayoutHints(containerRef, content);

	const openTutor = useCallback((open: boolean) => {
		setTutorOpen(open);
		if (open) {
			setTutorMounted(true);
			tutorFocusOnOpenRef.current = true;
		}
		try {
			window.sessionStorage.setItem(TUTOR_OPEN_STORAGE_KEY, open ? "1" : "0");
		} catch {
			/* sessionStorage が使えない環境では、ページをまたいで開いた状態を保たないだけ */
		}
		if (!open) tutorButtonRef.current?.focus();
	}, []);

	// スマホで全画面のチューターを開いている間は、後ろの教科書をスクロールさせない（読んでいた位置を保つ）
	useEffect(() => {
		if (!tutorOpen || window.matchMedia("(min-width: 768px)").matches) return;
		const html = document.documentElement;
		const prev = html.style.overflow;
		html.style.overflow = "hidden";
		return () => {
			html.style.overflow = prev;
		};
	}, [tutorOpen]);

	// スマホの下の操作バー：下へ読み進めている間は隠し、上へ戻したとき・ページの終わりでは出す
	const [barHidden, setBarHidden] = useState(false);
	useEffect(() => {
		let lastY = window.scrollY;
		const onScroll = () => {
			const y = window.scrollY;
			const atEnd =
				window.innerHeight + y >= document.documentElement.scrollHeight - 80;
			if (atEnd || y < 120) setBarHidden(false);
			else if (y > lastY + 6) setBarHidden(true);
			else if (y < lastY - 6) setBarHidden(false);
			lastY = y;
		};
		window.addEventListener("scroll", onScroll, { passive: true });
		return () => window.removeEventListener("scroll", onScroll);
	}, []);

	// 選んだ部分を AI チューターに渡す（パネルを開いて、入力欄に引用として入れる）
	const askTutor = useCallback(
		(text: string) => {
			const t = text.replace(/\s+/g, " ").trim();
			if (!t) return;
			openTutor(true);
			setTutorQuote((q) => ({ text: t, seq: (q?.seq ?? 0) + 1 }));
			setAskPopup(null);
			setPopup(null);
			window.getSelection()?.removeAllRanges();
		},
		[openTutor],
	);

	// 本文を選んだら、選んだ所のすぐ下に小さな「AIに聞く」を出す（マーカーモード中はマーカーの小窓に同じボタン）
	useEffect(() => {
		if (markerMode) {
			setAskPopup(null);
			return;
		}
		let timer: number | null = null;
		const update = () => {
			const sel = window.getSelection();
			const root = containerRef.current;
			if (!sel || sel.rangeCount === 0 || sel.isCollapsed || !root) {
				setAskPopup(null);
				return;
			}
			const range = sel.getRangeAt(0);
			if (!root.contains(range.commonAncestorContainer)) {
				setAskPopup(null);
				return;
			}
			const text = selectedReadableText(range);
			if (text.length < 2) {
				setAskPopup(null);
				return;
			}
			const r = range.getBoundingClientRect();
			const below = r.bottom + 48 < window.innerHeight;
			setAskPopup({
				text,
				top: below ? r.bottom + 8 : Math.max(56, r.top - 44),
				left: Math.min(
					Math.max(8, r.left + r.width / 2 - 52),
					window.innerWidth - 120,
				),
			});
		};
		const onChange = () => {
			if (timer) window.clearTimeout(timer);
			// ドラッグ中は出さず、選び終わってから出す
			timer = window.setTimeout(() => {
				if (!pointerDownRef.current) update();
			}, 180);
		};
		const onUp = () => {
			if (timer) window.clearTimeout(timer);
			timer = window.setTimeout(update, 10);
		};
		const onScroll = () => setAskPopup(null);
		document.addEventListener("selectionchange", onChange);
		document.addEventListener("mouseup", onUp);
		window.addEventListener("scroll", onScroll, true);
		return () => {
			if (timer) window.clearTimeout(timer);
			document.removeEventListener("selectionchange", onChange);
			document.removeEventListener("mouseup", onUp);
			window.removeEventListener("scroll", onScroll, true);
		};
	}, [markerMode]);

	// 「教科書で見る」で移る前の場所（あれば「元のページに戻る」を出す）
	const [tutorReturn, setTutorReturn] = useState<TutorReturn | null>(null);
	const tutorReturnRef = useRef<TutorReturn | null>(null);
	tutorReturnRef.current = tutorReturn;
	const lessonItemRef = useRef(lessonItem);
	lessonItemRef.current = lessonItem;
	const totalPagesRef = useRef(pages.length);
	totalPagesRef.current = pages.length;
	// ページを開いたとき：戻り先を読み込む。自分で元のページに戻ってきたなら、もう出さない
	useEffect(() => {
		try {
			const saved = JSON.parse(
				window.sessionStorage.getItem(TUTOR_RETURN_KEY) ?? "null",
			) as TutorReturn | null;
			if (saved && saved.href === window.location.pathname) {
				window.sessionStorage.removeItem(TUTOR_RETURN_KEY);
				setTutorReturn(null);
			} else {
				setTutorReturn(saved);
			}
		} catch {
			setTutorReturn(null);
		}
	}, []);
	const clearTutorReturn = useCallback(() => {
		setTutorReturn(null);
		try {
			window.sessionStorage.removeItem(TUTOR_RETURN_KEY);
		} catch {
			/* 何もしない */
		}
	}, []);
	const goTutorReturn = useCallback(() => {
		const back = tutorReturnRef.current;
		if (!back) return;
		clearTutorReturn();
		if (back.href === window.location.pathname) {
			window.scrollTo({ top: back.scrollY, behavior: "smooth" });
			return;
		}
		try {
			window.sessionStorage.setItem(
				TUTOR_RESTORE_SCROLL_KEY,
				JSON.stringify({ href: back.href, scrollY: back.scrollY }),
			);
		} catch {
			/* 元のページの先頭に戻るだけ */
		}
		router.push(back.href);
	}, [clearTutorReturn, router]);
	// 「元のページに戻る」で戻ってきたとき：本文（数式）の描画を待ってから、元のスクロール位置へ
	useEffect(() => {
		if (!content) return;
		let saved: { href: string; scrollY: number } | null = null;
		try {
			saved = JSON.parse(
				window.sessionStorage.getItem(TUTOR_RESTORE_SCROLL_KEY) ?? "null",
			);
		} catch {
			saved = null;
		}
		if (!saved || saved.href !== window.location.pathname) return;
		window.sessionStorage.removeItem(TUTOR_RESTORE_SCROLL_KEY);
		const y = saved.scrollY;
		const timers = [200, 700, 1500].map((ms) =>
			window.setTimeout(() => window.scrollTo({ top: y }), ms),
		);
		return () => {
			for (const t of timers) window.clearTimeout(t);
		};
	}, [content]);

	// AI チューターの「教科書で見る」：この教科書の、根拠の段落を見せる。
	// 別のページなら移ってから（移った先で読み込み後に）光らせる。スマホはパネルを閉じて本文を見せる
	useEffect(() => {
		const onShow = (e: Event) => {
			const d = (e as CustomEvent<ShowInTextbookDetail>).detail;
			if (!d?.page) return;
			const mobile = !window.matchMedia("(min-width: 768px)").matches;
			if (mobile) openTutor(false);
			// 移る前にいた場所を覚えておき、「元のページに戻る」を出す（すでに戻り先があれば、最初の場所を保つ）
			const back: TutorReturn = tutorReturnRef.current ?? {
				href: window.location.pathname,
				scrollY: window.scrollY,
				label: `${lessonItemRef.current?.title ?? "教科書"}（${page}/${totalPagesRef.current}）`,
			};
			setTutorReturn(back);
			try {
				window.sessionStorage.setItem(TUTOR_RETURN_KEY, JSON.stringify(back));
			} catch {
				/* 戻るボタンがページをまたいで残らないだけ */
			}
			const here =
				String(d.page.lesson_item_id) === String(lesson_item_id) &&
				String(d.page.page_number) === String(page);
			if (here && containerRef.current) {
				highlightPassage(containerRef.current, d.text, { fadeMs: 6000 });
				return;
			}
			try {
				window.sessionStorage.setItem(
					PENDING_FOCUS_KEY,
					JSON.stringify({
						key: `${d.page.lesson_item_id}/${d.page.page_number}`,
						text: d.text,
					}),
				);
			} catch {
				/* 移った先で光らせられないだけ */
			}
			router.push(
				`/lesson/${d.page.course_id}/${d.page.lesson_item_id}/${d.page.page_number}`,
			);
		};
		window.addEventListener(SHOW_IN_TEXTBOOK_EVENT, onShow);
		return () => window.removeEventListener(SHOW_IN_TEXTBOOK_EVENT, onShow);
	}, [lesson_item_id, page, router, openTutor]);

	// 「教科書で見る」で移ってきたとき：数式の描画を待ってから根拠の段落を光らせる
	useEffect(() => {
		if (!content) return;
		let pending: { key: string; text: string } | null = null;
		try {
			pending = JSON.parse(
				window.sessionStorage.getItem(PENDING_FOCUS_KEY) ?? "null",
			);
		} catch {
			pending = null;
		}
		if (!pending || pending.key !== `${lesson_item_id}/${page}`) return;
		window.sessionStorage.removeItem(PENDING_FOCUS_KEY);
		let done = false;
		const timers = [300, 900, 1800, 3000].map((ms) =>
			window.setTimeout(() => {
				const root = containerRef.current;
				if (done || !root || !pending) return;
				done = !!highlightPassage(root, pending.text, { fadeMs: 6000 });
			}, ms),
		);
		return () => {
			for (const t of timers) window.clearTimeout(t);
		};
	}, [content, lesson_item_id, page]);

	// PC では、前のページでパネルを開いていたら次のページでも開いたままにする
	// （スマホは本文の下半分を覆うので、ページを開くたびに閉じた状態から始める）
	useEffect(() => {
		try {
			if (
				window.sessionStorage.getItem(TUTOR_OPEN_STORAGE_KEY) === "1" &&
				window.matchMedia("(min-width: 768px)").matches
			) {
				setTutorOpen(true);
				setTutorMounted(true);
			}
		} catch {
			/* 既定（閉じた状態）のまま */
		}
	}, []);

	// 狭い PC（1280px 未満）でパネルを開いたら左のサイドバーを畳み、本文の幅を確保する。
	// 閉じたら、自動で畳んだときだけ元に戻す。開閉が変わったときだけ動かす
	// （パネルを開いたまま学習者がサイドバーを開き直したら、それに従う）
	const {
		open: sidebarOpen,
		setOpen: setSidebarOpen,
		isMobile: sidebarIsMobile,
	} = useSidebar();
	const prevTutorOpenRef = useRef(false);
	useEffect(() => {
		if (tutorOpen === prevTutorOpenRef.current) return;
		prevTutorOpenRef.current = tutorOpen;
		if (sidebarIsMobile) return;
		try {
			if (tutorOpen) {
				if (sidebarOpen && window.matchMedia(COLLAPSE_SIDEBAR_QUERY).matches) {
					window.sessionStorage.setItem(SIDEBAR_AUTO_COLLAPSED_KEY, "1");
					setSidebarOpen(false);
				}
			} else if (
				window.sessionStorage.getItem(SIDEBAR_AUTO_COLLAPSED_KEY) === "1"
			) {
				window.sessionStorage.removeItem(SIDEBAR_AUTO_COLLAPSED_KEY);
				setSidebarOpen(true);
			}
		} catch {
			/* sessionStorage が使えない環境では、サイドバーを自動で畳まない */
		}
	}, [tutorOpen, sidebarOpen, sidebarIsMobile, setSidebarOpen]);

	// ボタンで開いたときはパネルへフォーカスを移す。PC は入力欄へ（すぐ質問できるように）、
	// スマホはパネル自体へ（いきなりキーボードが出て本文が隠れないように）
	useEffect(() => {
		if (!tutorOpen || !tutorFocusOnOpenRef.current) return;
		tutorFocusOnOpenRef.current = false;
		const panel = tutorPanelRef.current;
		if (!panel || panel.contains(document.activeElement)) return;
		const input = window.matchMedia("(min-width: 768px)").matches
			? panel.querySelector<HTMLElement>("textarea, input")
			: null;
		(input ?? panel).focus({ preventScroll: true });
	}, [tutorOpen]);

	useEffect(() => {
		if (typeof window === "undefined") return;
		window.sessionStorage.setItem("currentCourseId", course_id);
		window.sessionStorage.setItem("currentLessonId", lesson_item_id);

		const parsedCourseId = Number.parseInt(course_id, 10);
		const parsedLessonItemId = Number.parseInt(lesson_item_id, 10);
		const parsedPage = Number.parseInt(page, 10);
		if (
			Number.isNaN(parsedCourseId) ||
			Number.isNaN(parsedLessonItemId) ||
			Number.isNaN(parsedPage) ||
			parsedCourseId <= 0 ||
			parsedLessonItemId <= 0 ||
			parsedPage <= 0
		) {
			return;
		}

		const snapshot: StudentResumeSnapshot = {
			courseId: parsedCourseId,
			lessonItemId: parsedLessonItemId,
			page: parsedPage,
			href: `/lesson/${parsedCourseId}/${parsedLessonItemId}/${parsedPage}`,
			savedAt: new Date().toISOString(),
		};
		window.localStorage.setItem(STUDENT_RESUME_KEY, JSON.stringify(snapshot));
	}, [course_id, lesson_item_id, page]);

	// レッスン項目情報とページ一覧を取得
	useEffect(() => {
		const fetchData = async () => {
			setLoading(true);
			setError(null);
			try {
				// レッスン項目情報とページ一覧を並列取得
				const [itemRes, pagesRes] = await Promise.all([
					axios.get(`/lesson-item/${lesson_item_id}`),
					axios.get(`/lesson-items/${lesson_item_id}/lesson-pages`),
				]);
				setLessonItem(itemRes.data);
				const sortedPages = (pagesRes.data as LessonPageType[]).sort(
					(a, b) => a.page_number - b.page_number,
				);
				setPages(sortedPages);
			} catch (err: unknown) {
				console.error("データ取得に失敗しました:", err);
				setError("コンテンツの取得に失敗しました。");
			} finally {
				setLoading(false);
			}
		};

		fetchData();
	}, [lesson_item_id]);

	// ページ番号が変わったら現在のページを更新
	useEffect(() => {
		if (pages.length > 0) {
			const pageIndex = Number.parseInt(page, 10) - 1;
			if (pageIndex >= 0 && pageIndex < pages.length) {
				const selectedPage = pages[pageIndex];
				setCurrentPage(selectedPage);
				// rendered_content_body があればそれを使用、なければ raw_content_body
				setContent(
					selectedPage.rendered_content_body ||
						selectedPage.raw_content_body ||
						"",
				);
			} else {
				setError("指定されたページが見つかりません。");
			}
		}
	}, [page, pages]);

	useEffect(() => {
		if (!currentPage?.id) {
			setMarkers([]);
			return;
		}
		setPopup(null);
		setMarkerMessage(null);
		axios
			.get(`/lesson-pages/${currentPage.id}/markers`)
			.then((res) => setMarkers((res.data as TextbookMarkerType[]) ?? []))
			.catch(() => setMarkers([]));
	}, [currentPage?.id]);

	// ----------------------------------------------------------------
	// ハイライト適用
	// - contentが変わった直後はMathJaxの非同期タイプセットを待って適用
	// - markersだけが変わった場合はDOMを再描画せずに即時適用
	// MutationObserverは使わない（DOM変更→再発火の無限ループを防ぐ）
	// ----------------------------------------------------------------
	const applyHighlights = useCallback(() => {
		const container = containerRef.current;
		if (!container) return;
		applyHighlightsToDOM(container, markersRef.current);
	}, []);

	const clearApplyRetry = useCallback(() => {
		if (applyRetryTimerRef.current) {
			clearTimeout(applyRetryTimerRef.current);
			applyRetryTimerRef.current = null;
		}
		if (applyRetryRafRef.current !== null) {
			cancelAnimationFrame(applyRetryRafRef.current);
			applyRetryRafRef.current = null;
		}
	}, []);

	const scheduleApplyHighlights = useCallback(
		(reason: "content" | "markers") => {
			clearApplyRetry();

			let attempt = 0;
			const maxAttempts = reason === "content" ? 12 : 6;

			const run = () => {
				applyHighlights();

				const container = containerRef.current;
				if (!container) return;

				const markerCount = markersRef.current.length;
				if (markerCount === 0) return;

				const satisfiedCount = countSatisfiedMarkers(
					container,
					markersRef.current,
				);
				if (satisfiedCount >= markerCount) return;

				if (attempt >= maxAttempts) {
					console.warn("[marker] highlight apply retry exceeded", {
						reason,
						markerCount,
						satisfiedCount,
					});
					return;
				}

				attempt += 1;
				const delay = reason === "content" ? 120 : 80;
				applyRetryTimerRef.current = setTimeout(run, delay);
			};

			applyRetryRafRef.current = requestAnimationFrame(run);
		},
		[applyHighlights, clearApplyRetry],
	);

	// biome-ignore lint/correctness/useExhaustiveDependencies: 本文（content）が変わったときにマーカーを付け直すためのきっかけ（値は使わない）
	useEffect(() => {
		// MathJax描画完了の揺らぎに備えて、content更新時は短時間リトライで適用
		scheduleApplyHighlights("content");
		return clearApplyRetry;
	}, [content, scheduleApplyHighlights, clearApplyRetry]);

	// biome-ignore lint/correctness/useExhaustiveDependencies: マーカー（markers）が変わったときに付け直すためのきっかけ（値は使わない）
	useEffect(() => {
		// markers更新直後はDOM確定前のことがあるため、即時 + 短時間リトライで補強
		scheduleApplyHighlights("markers");
	}, [markers, scheduleApplyHighlights]);

	// ----------------------------------------------------------------
	// テキスト選択でポップアップ表示（マウスカーソル付近に出す）
	// ----------------------------------------------------------------
	const openMarkerPopupFromSelection = useCallback(
		(cursor?: { x: number; y: number }) => {
			if (!markerMode) {
				// モードオフ時は何もしない
				return;
			}

			const container = containerRef.current;
			if (!container) {
				return;
			}

			const sel = window.getSelection();
			if (!sel || sel.rangeCount === 0) {
				return;
			}

			const range = sel.getRangeAt(0);
			const inContainer =
				container.contains(range.commonAncestorContainer) ||
				(container.contains(range.startContainer) &&
					container.contains(range.endContainer));
			if (!inContainer) return;

			const fullText = getMarkerFullText(container);
			const offsets = rangeToTextOffsets(container, range);
			const startMathIndex = getMathJaxContainerIndex(
				container,
				range.startContainer,
			);
			const endMathIndex = getMathJaxContainerIndex(
				container,
				range.endContainer,
			);
			const mathJaxIndexByBoundary =
				startMathIndex !== null && startMathIndex === endMathIndex
					? startMathIndex
					: null;
			const mathJaxIndexes = getMathJaxIndexesFromRange(container, range);
			const mathJaxIndex =
				mathJaxIndexByBoundary ??
				(mathJaxIndexes.length === 1
					? mathJaxIndexes[0]
					: getSingleMathJaxIndexFromRange(container, range));

			let exactText = sel.toString().trim();
			if (!exactText) {
				exactText = range.toString().trim();
			}
			if (!exactText) {
				try {
					exactText = range.cloneContents().textContent?.trim() ?? "";
				} catch {
					// clone失敗時は次のフォールバックへ
				}
			}
			if (!exactText && offsets) {
				// Selection API が空文字を返すケースでも、可視テキスト基準の範囲文字列で補完
				exactText = fullText.slice(offsets.start, offsets.end).trim();
			}
			if (!exactText && mathJaxIndex !== null) {
				const mathEl = getMathJaxContainerByIndex(container, mathJaxIndex);
				exactText = getMathJaxReadableText(mathEl);
			}
			if (!exactText && mathJaxIndexes.length > 0) {
				exactText = mathJaxIndexes
					.map((idx) =>
						getMathJaxReadableText(getMathJaxContainerByIndex(container, idx)),
					)
					.filter(Boolean)
					.join(" ");
			}
			if (!exactText && mathJaxIndex !== null) {
				// ここまで空文字の場合でも、MathJax選択として扱えるよう保存キーを作る
				exactText = `[math:${mathJaxIndex}]`;
			}
			if (!exactText && mathJaxIndexes.length > 0) {
				exactText = `[math-list:${mathJaxIndexes.join(",")}]`;
			}
			if (!exactText) {
				setPopup(null);
				return;
			}
			// オフセット計算が失敗しても、選択文字列が取れていればポップアップは表示する
			// （長い数式・特殊DOMで boundary 計算が不安定なケースの取りこぼし防止）
			const startOffset = offsets?.start ?? null;
			const endOffset = offsets?.end ?? null;
			// offsets がある場合は、保存用の exactText を本文基準で統一する
			// （MathJax可読文字列優先だと本文が欠けて保存され、再適用で数式だけになる）
			if (typeof startOffset === "number" && typeof endOffset === "number") {
				const fromOffsets = fullText.slice(startOffset, endOffset).trim();
				if (fromOffsets) exactText = fromOffsets;
			}
			const textPrefix =
				typeof startOffset === "number"
					? fullText.slice(Math.max(0, startOffset - 20), startOffset)
					: "";
			const textSuffix =
				typeof endOffset === "number"
					? fullText.slice(endOffset, endOffset + 20)
					: "";

			// マウスカーソル位置を基準にポップアップ表示位置を決定
			// ポップアップは position: fixed なので、スクロール量は足さない（client 座標をそのまま使う）
			const rect = range.getBoundingClientRect();
			const cursorX = cursor?.x ?? rect.right;
			const cursorY = cursor?.y ?? rect.bottom;
			const popupTop = Math.max(8, cursorY + 8);
			const popupLeft = Math.min(
				Math.max(8, cursorX + 8),
				window.innerWidth - 220,
			);

			setPopup({
				exactText,
				textPrefix,
				textSuffix,
				top: popupTop,
				left: popupLeft,
				startOffset,
				endOffset,
				mathJaxIndex,
				mathJaxIndexes,
			});
		},
		[markerMode],
	);

	const handleMouseUp = useCallback(
		(e: ReactMouseEvent<HTMLDivElement>) => {
			openMarkerPopupFromSelection({ x: e.clientX, y: e.clientY });
		},
		[openMarkerPopupFromSelection],
	);

	useEffect(() => {
		const onMouseUp = (e: globalThis.MouseEvent) => {
			pointerDownRef.current = false;
			lastPointerRef.current = { x: e.clientX, y: e.clientY };
			if (!markerMode) return;
			const targetNode = e.target as Node | null;
			if (
				(targetNode && popupRef.current?.contains(targetNode)) ||
				(targetNode && contextMenuRef.current?.contains(targetNode))
			) {
				return;
			}
			openMarkerPopupFromSelection({ x: e.clientX, y: e.clientY });
		};

		document.addEventListener("mouseup", onMouseUp);
		return () => document.removeEventListener("mouseup", onMouseUp);
	}, [markerMode, openMarkerPopupFromSelection]);

	useEffect(() => {
		const onSelectionChange = () => {
			if (!markerMode) return;
			if (pointerDownRef.current) return;
			if (selectionChangeTimerRef.current) {
				clearTimeout(selectionChangeTimerRef.current);
			}
			selectionChangeTimerRef.current = setTimeout(() => {
				const sel = window.getSelection();
				if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return;
				const range = sel.getRangeAt(0);
				const container = containerRef.current;
				if (!container) return;
				if (
					!container.contains(range.startContainer) ||
					!container.contains(range.endContainer)
				) {
					return;
				}
				openMarkerPopupFromSelection(lastPointerRef.current ?? undefined);
			}, 80);
		};

		document.addEventListener("selectionchange", onSelectionChange);
		return () => {
			document.removeEventListener("selectionchange", onSelectionChange);
			if (selectionChangeTimerRef.current) {
				clearTimeout(selectionChangeTimerRef.current);
				selectionChangeTimerRef.current = null;
			}
		};
	}, [markerMode, openMarkerPopupFromSelection]);

	useEffect(() => {
		const onDown = (e: globalThis.MouseEvent) => {
			pointerDownRef.current = true;
			lastPointerRef.current = { x: e.clientX, y: e.clientY };
			const targetNode = e.target as Node;
			const inContainer = !!containerRef.current?.contains(targetNode);
			const inPopup = !!popupRef.current?.contains(targetNode);
			const inContextMenu = !!contextMenuRef.current?.contains(targetNode);
			// 教科書本文 or ポップアップ内のクリックでは閉じない
			if (!inContainer && !inPopup) {
				setPopup(null);
			}
			if (!inContextMenu) {
				setContextMenu(null);
			}
		};
		const onBlur = () => {
			pointerDownRef.current = false;
		};
		document.addEventListener("mousedown", onDown);
		window.addEventListener("blur", onBlur);
		return () => {
			document.removeEventListener("mousedown", onDown);
			window.removeEventListener("blur", onBlur);
		};
	}, []);

	useEffect(() => {
		const onKeyDown = (e: KeyboardEvent) => {
			if (e.key === "Escape") {
				setPopup(null);
				setContextMenu(null);
			}
		};
		const onScroll = () => {
			setContextMenu(null);
		};
		document.addEventListener("keydown", onKeyDown);
		window.addEventListener("scroll", onScroll, true);
		return () => {
			document.removeEventListener("keydown", onKeyDown);
			window.removeEventListener("scroll", onScroll, true);
		};
	}, []);

	// ----------------------------------------------------------------
	// マーカー作成 / 削除
	// ----------------------------------------------------------------
	const deleteMarker = useCallback(async (id: number) => {
		if (deleteInFlightRef.current.has(id)) return;

		deleteInFlightRef.current.add(id);
		setDeletingMarkerIds((prev) => (prev.includes(id) ? prev : [...prev, id]));

		try {
			await axios.delete(`/textbook-markers/${id}`);
			setMarkers((prev) => prev.filter((m) => m.id !== id));
			setMarkerMessage(null);
		} catch (err) {
			const anyErr = err as any;
			if (anyErr?.response?.status === 404) {
				setMarkers((prev) => prev.filter((m) => m.id !== id));
				setMarkerMessage("対象マーカーは既に削除されています。");
			} else {
				setMarkerMessage(
					"マーカーの削除に失敗しました。通信状態をご確認ください。",
				);
			}
		} finally {
			deleteInFlightRef.current.delete(id);
			setDeletingMarkerIds((prev) => prev.filter((v) => v !== id));
		}
	}, []);

	const updateMarkerColor = useCallback(async (id: number, color: string) => {
		setMarkerMessage(null);
		setUpdatingMarkerIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
		try {
			const res = (await axios.put(`/textbook-markers/${id}`, {
				color,
			})) as { data: TextbookMarkerType };
			setMarkers((prev) =>
				prev.map((m) => (m.id === id ? { ...m, color: res.data.color } : m)),
			);
		} catch (err) {
			const anyErr = err as any;
			if (anyErr?.response?.status === 404) {
				setMarkers((prev) => prev.filter((m) => m.id !== id));
				setMarkerMessage("対象マーカーが見つかりませんでした。");
			} else {
				setMarkerMessage("マーカー色の更新に失敗しました。");
			}
		} finally {
			setUpdatingMarkerIds((prev) => prev.filter((v) => v !== id));
		}
	}, []);

	const isSameMarkerRange = useCallback(
		(marker: TextbookMarkerType, currentPopup: PopupState) => {
			if (marker.exact_text !== currentPopup.exactText) return false;
			const parsed = parseMarkerNote(marker.note);
			const markerOffsets = parsed.offsets;
			const popupHasOffsets =
				typeof currentPopup.startOffset === "number" &&
				typeof currentPopup.endOffset === "number";
			const markerHasOffsets = !!markerOffsets;
			const popupHasMath = typeof currentPopup.mathJaxIndex === "number";
			const markerHasMath = typeof parsed.mathIndex === "number";
			const popupHasMathList = currentPopup.mathJaxIndexes.length > 0;
			const markerHasMathList = parsed.mathIndexes.length > 0;

			if (popupHasMathList || markerHasMathList) {
				if (!popupHasMathList || !markerHasMathList) return false;
				if (currentPopup.mathJaxIndexes.length !== parsed.mathIndexes.length) {
					return false;
				}
				return currentPopup.mathJaxIndexes.every(
					(v, i) => v === parsed.mathIndexes[i],
				);
			}

			if (popupHasMath || markerHasMath) {
				if (!popupHasMath || !markerHasMath) return false;
				return currentPopup.mathJaxIndex === parsed.mathIndex;
			}

			if (popupHasOffsets || markerHasOffsets) {
				if (!popupHasOffsets || !markerHasOffsets) return false;
				return (
					currentPopup.startOffset === markerOffsets.start &&
					currentPopup.endOffset === markerOffsets.end
				);
			}

			return (
				marker.text_prefix === currentPopup.textPrefix &&
				marker.text_suffix === currentPopup.textSuffix
			);
		},
		[],
	);

	const createMarker = async () => {
		if (!currentPage?.id || !popup || markerSaving) return;
		setMarkerSaving(true);
		setMarkerMessage(null);
		try {
			// 同一範囲の既存マーカーがある場合のみトグル/色変更する
			const sameRangeMarker = markers.find((m) => isSameMarkerRange(m, popup));

			if (sameRangeMarker) {
				console.log("[marker] same range resolved", {
					markerId: sameRangeMarker.id,
					markerText: sameRangeMarker.exact_text,
					popupOffsets: {
						start: popup.startOffset,
						end: popup.endOffset,
						mjx: popup.mathJaxIndex,
						mjxList: popup.mathJaxIndexes,
					},
					markerNote: parseMarkerNote(sameRangeMarker.note),
				});
				if (sameRangeMarker.color === selectedMarkerColor) {
					console.log(
						"[marker] same range marker found, toggling (delete)",
						sameRangeMarker.id,
					);
					await deleteMarker(sameRangeMarker.id);
				} else {
					console.log(
						"[marker] same range marker found, updating color",
						sameRangeMarker.id,
					);
					await updateMarkerColor(sameRangeMarker.id, selectedMarkerColor);
				}
				setPopup(null);
				window.getSelection()?.removeAllRanges();
				setMarkerSaving(false);
				return;
			}

			// オフセット情報を note に保存しておく（ハイライト時はこれを最優先で使用）
			const notePayload =
				typeof popup.startOffset === "number" &&
				typeof popup.endOffset === "number" &&
				popup.startOffset >= 0 &&
				popup.endOffset >= popup.startOffset
					? JSON.stringify({
							s: popup.startOffset,
							e: popup.endOffset,
							mjx:
								typeof popup.mathJaxIndex === "number"
									? popup.mathJaxIndex
									: undefined,
							mjx_list:
								popup.mathJaxIndexes.length > 0
									? popup.mathJaxIndexes
									: undefined,
						})
					: typeof popup.mathJaxIndex === "number"
						? JSON.stringify({ mjx: popup.mathJaxIndex })
						: popup.mathJaxIndexes.length > 0
							? JSON.stringify({ mjx_list: popup.mathJaxIndexes })
							: null;

			// 選択内容をコンソールに出力してデバッグしやすくする
			console.log("[marker] createMarker payload", {
				lesson_page_id: currentPage.id,
				exact_text: popup.exactText,
				text_prefix: popup.textPrefix,
				text_suffix: popup.textSuffix,
				note: notePayload,
			});

			const res = (await axios.post(`/lesson-pages/${currentPage.id}/markers`, {
				exact_text: popup.exactText,
				text_prefix: popup.textPrefix,
				text_suffix: popup.textSuffix,
				color: selectedMarkerColor,
				note: notePayload,
			})) as { data: TextbookMarkerType };

			console.log("[marker] createMarker response", res.data);
			setMarkers((prev) => {
				if (prev.some((m) => m.id === res.data.id)) return prev;
				return [...prev, res.data];
			});
			setPopup(null);
			window.getSelection()?.removeAllRanges();
		} catch (err) {
			const anyErr = err as any;
			const status = anyErr?.response?.status;
			const detail = anyErr?.response?.data?.detail;
			console.error("[marker] createMarker error", err);
			if (status) {
				setMarkerMessage(
					`マーカーの保存に失敗しました（${status}${
						detail ? `: ${String(detail)}` : ""
					}）。`,
				);
			} else {
				setMarkerMessage("マーカーの保存に失敗しました。");
			}
		} finally {
			setMarkerSaving(false);
		}
	};

	// ----------------------------------------------------------------
	// ハイライト部分を右クリックで削除メニュー表示
	// ----------------------------------------------------------------
	const handleContainerContextMenu = useCallback(
		(e: ReactMouseEvent<HTMLDivElement>) => {
			if (!markerMode) return;
			const target = e.target as HTMLElement | null;
			if (!target) return;
			const span = target.closest(
				"span[data-textbook-marker]",
			) as HTMLSpanElement | null;
			const math = target.closest(
				"[data-textbook-marker-math='true']",
			) as HTMLElement | null;
			const markerEl = span ?? math;
			if (!markerEl) return;

			const idAttr = markerEl.getAttribute("data-marker-id");
			const id = idAttr ? Number(idAttr) : NaN;
			if (!id || Number.isNaN(id)) return;

			e.preventDefault();
			e.stopPropagation();
			const menuWidth = 140;
			const menuHeight = 44;
			const left = Math.min(
				Math.max(8, e.clientX),
				window.innerWidth - menuWidth - 8,
			);
			const top = Math.min(
				Math.max(8, e.clientY),
				window.innerHeight - menuHeight - 8,
			);

			setContextMenu({ markerId: id, left, top });
			setPopup(null);
		},
		[markerMode],
	);

	const totalPages = pages.length;

	const go_previous_page = () => {
		router.push(`/lesson/${course_id}/${lesson_item_id}/${Number(page) - 1}`);
	};

	const go_next_page = () => {
		router.push(`/lesson/${course_id}/${lesson_item_id}/${Number(page) + 1}`);
	};

	const go_lesson_page = () => {
		router.push(`/course/${course_id}`);
	};

	if (loading) {
		return (
			<div className="flex items-center justify-center min-h-screen">
				<p>読み込み中...</p>
			</div>
		);
	}

	if (error) {
		return (
			<div className="flex flex-col items-center justify-center min-h-screen">
				<p className="text-red-600 mb-4">{error}</p>
				<Button onClick={go_lesson_page}>コンテンツ一覧に戻る</Button>
			</div>
		);
	}

	return (
		<div
			className={`min-h-screen bg-white ${tutorOpen ? "md:pr-[412px] lg:pr-[452px]" : ""}`}
		>
			<TcAccessTime
				page="student_lesson_page"
				details={JSON.stringify({
					course_id,
					lesson_item_id,
					current_page: page,
					total_pages: totalPages,
				})}
			/>
			{/* AI チューター: 教科書を読みながら質問できるパネル。
			    PC はモーダルにせず右側に置いて本文を左に寄せる。スマホは画面が狭いので全画面にし、
			    「← 教科書」と下のバーの「AIに質問」で教科書と行き来する（会話も教科書の位置もそのまま残す） */}
			{tutorMounted && (
				<aside
					ref={tutorPanelRef}
					id={tutorPanelId}
					aria-label="AIチューター"
					tabIndex={-1}
					onKeyDown={(e) => {
						if (e.key === "Escape" && !e.defaultPrevented) openTutor(false);
					}}
					className={`fixed z-40 flex-col bg-white outline-none ${tutorOpen ? "flex" : "hidden"} max-md:inset-0 max-md:z-50 max-md:h-[100dvh] max-md:pt-[env(safe-area-inset-top)] max-md:pb-[env(safe-area-inset-bottom)] md:top-12 md:right-0 md:bottom-0 md:w-[360px] md:border-l md:border-grid lg:w-[400px]`}
				>
					{/* 見出し: 画面上部のヘッダーと同じ地の色にして、パネルが画面の一部だと分かるようにする */}
					<div className="flex shrink-0 items-center gap-2.5 border-b border-grid bg-paper py-2 pr-2 pl-4 max-md:gap-1 max-md:py-1 max-md:pl-1">
						{/* スマホ：教科書に戻る（全画面なので、戻り先を左上にはっきり出す） */}
						<Button
							variant="ghost"
							className="h-11 shrink-0 gap-1 px-2 text-sm md:hidden"
							onClick={() => openTutor(false)}
						>
							<ArrowLeft className="h-5 w-5" aria-hidden="true" />
							教科書
						</Button>
						<MessageCircle
							className="h-5 w-5 shrink-0 text-pencil max-md:hidden"
							aria-hidden="true"
						/>
						<div className="min-w-0 flex-1 leading-tight">
							<h2 className="text-sm font-semibold text-ink">AIチューター</h2>
							<p className="mt-0.5 truncate text-xs text-muted-foreground">
								{lessonItem?.title || currentPage?.title || "このページ"}
								{totalPages > 1 ? `（${page}/${totalPages}）` : ""}について
							</p>
						</div>
						<Button
							variant="ghost"
							size="icon"
							className="h-9 w-9 shrink-0 text-muted-foreground max-md:h-11 max-md:w-11"
							onClick={() => setTutorNewRequest((n) => n + 1)}
							aria-label="新しい会話"
							title="新しい会話"
						>
							<Plus className="h-5 w-5" aria-hidden="true" />
						</Button>
						<Button
							variant="ghost"
							size="icon"
							className="h-9 w-9 shrink-0 text-muted-foreground max-md:hidden"
							onClick={() => openTutor(false)}
							aria-label="AIチューターを閉じる"
							title="閉じる（Esc）"
						>
							<X className="h-5 w-5" aria-hidden="true" />
						</Button>
					</div>
					<MathJaxSetup>
						<TutorChat
							compact
							newConversationRequest={tutorNewRequest}
							quoteRequest={tutorQuote}
							context={{
								course_id: Number(course_id) || null,
								lesson_item_id: Number(lesson_item_id) || null,
								lesson_page_id: currentPage?.id ?? null,
							}}
						/>
					</MathJaxSetup>
				</aside>
			)}

			{/* マーカーモードトグル（画面右上に固定）＋簡単なガイド */}
			{/* PC: 右上に固定。スマホでは下部の操作バーに同じボタンを置く */}
			{/* AI チューターを開いている間は、本文とパネルの間に空けた細い列にアイコンだけで置き、本文に重ねない */}
			<div
				className={`fixed top-20 z-40 flex flex-col items-end gap-2 max-md:hidden ${tutorOpen ? "md:right-[368px] lg:right-[408px]" : "right-4"}`}
			>
				{/* 機能が分かるよう文字ラベルを付ける。パネルを開いている間は細い列に収まるようアイコンだけにする */}
				<Button
					ref={tutorButtonRef}
					variant={tutorOpen ? "default" : "outline"}
					onClick={() => openTutor(!tutorOpen)}
					aria-expanded={tutorOpen}
					aria-controls={tutorPanelId}
					aria-label={
						tutorOpen ? "AIチューターを閉じる" : "AIチューターに質問する"
					}
					title={tutorOpen ? "AIチューターを閉じる" : "AIチューターに質問する"}
					className={
						tutorOpen
							? "h-9 w-9 bg-pencil p-0 text-white hover:bg-pencil/90"
							: "h-9 gap-1.5 bg-white px-3"
					}
				>
					<MessageCircle className="h-4 w-4" aria-hidden="true" />
					{!tutorOpen && <span className="text-sm">AIに質問</span>}
				</Button>
				<Button
					variant={markerMode ? "default" : "outline"}
					className={`h-9 gap-1.5 ${tutorOpen ? "w-9 p-0" : "px-3"} ${markerMode ? "bg-yellow-300 text-black hover:bg-yellow-400" : "bg-white"}`}
					onClick={() => setMarkerMode((v) => !v)}
					aria-pressed={markerMode}
					aria-label="マーカー"
					title="マーカー"
				>
					<Highlighter className="h-4 w-4" aria-hidden="true" />
					{!tutorOpen && (
						<span className="text-sm">マーカー{markerMode ? "：ON" : ""}</span>
					)}
				</Button>
				{markerMode && showMarkerHint && (
					<div className="rounded-md border bg-white/90 px-3 py-2 text-xs text-gray-700 shadow-md max-w-xs">
						<div className="flex items-start gap-2">
							<div>
								<p>テキストを選択するとマーカーを追加できます。</p>
								<p>付いたハイライトを右クリックすると削除できます。</p>
							</div>
							<button
								type="button"
								className="ml-1 text-gray-400 hover:text-gray-600"
								onClick={() => setShowMarkerHint(false)}
								aria-label="ヒントを閉じる"
							>
								✕
							</button>
						</div>
					</div>
				)}
			</div>

			{/* 「教科書で見る」で移ってきたとき：元のページ（元の場所）に戻るボタン。本文の上に固定して、読みながらいつでも押せる */}
			{tutorReturn ? (
				<div className="pointer-events-none sticky top-14 z-30 flex justify-center px-4">
					<div className="pointer-events-auto flex max-w-full items-center gap-0.5 rounded-full border border-grid bg-white/95 py-1 pr-1 pl-1 shadow-md backdrop-blur">
						<button
							type="button"
							onClick={goTutorReturn}
							className="inline-flex min-w-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-sm hover:bg-paper max-md:py-2"
						>
							<ArrowLeft className="h-4 w-4 shrink-0" aria-hidden="true" />
							<span className="truncate">
								{tutorReturn.href ===
								`/lesson/${course_id}/${lesson_item_id}/${page}`
									? "読んでいた場所に戻る"
									: `${tutorReturn.label} に戻る`}
							</span>
						</button>
						<button
							type="button"
							onClick={clearTutorReturn}
							aria-label="戻るボタンを閉じる"
							title="閉じる"
							className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-paper max-md:h-10 max-md:w-10"
						>
							<X className="h-4 w-4" />
						</button>
					</div>
				</div>
			) : null}
			{/* ページ番号と本文は、左右の余白が同じになるよう中央に置く（幅と字数は style.css の .textbook-wrap）。
			    余白は最低 32px（本文がサイドバーやパネルに接しないように）。AI パネルを開いている間は、
			    右はパネル横のボタンの列が余白になるので、その分を本文に回す */}
			<div
				className={`textbook-wrap md:pl-8 ${tutorOpen ? "md:pr-0" : "md:pr-8"}`}
			>
				<div className="flex mb-6 pt-4 px-[10px] max-md:hidden">
					{totalPages > 0 && (
						<Tabs value={page} className="smart-tabs-bar">
							<TabsList className="flex underline-tabs-bar">
								{pages.map((pageItem, i) => (
									<TabsTrigger
										key={pageItem.id}
										value={(i + 1).toString()}
										className="smart-tab-btn"
										onClick={() =>
											router.push(
												`/lesson/${course_id}/${lesson_item_id}/${i + 1}`,
											)
										}
									>
										{i + 1}
									</TabsTrigger>
								))}
							</TabsList>
						</Tabs>
					)}
				</div>
				<div className={`container textbook max-md:px-4 max-md:pb-24`}>
					<h1>{lessonItem?.title || currentPage?.title || ""}</h1>

					{markerMessage && (
						<p className="mb-3 text-sm text-red-600">{markerMessage}</p>
					)}

					{/* 本文を選んだときの「AIに聞く」（マーカーモードでないとき） */}
					{askPopup && !markerMode ? (
						<button
							ref={askPopupRef}
							type="button"
							// 押した瞬間に選択が外れないよう、mousedown では何もしない
							onMouseDown={(e) => e.preventDefault()}
							onClick={() => askTutor(askPopup.text)}
							style={{ top: askPopup.top, left: askPopup.left }}
							className="fixed z-50 inline-flex items-center gap-1.5 rounded-full bg-ink px-3.5 py-1.5 text-sm font-medium text-white shadow-lg hover:bg-ink/90 max-md:py-2.5"
						>
							<MessageCircle className="h-4 w-4" aria-hidden="true" />
							AIに聞く
						</button>
					) : null}
					{/* 選択時だけ表示するポップアップ */}
					{popup && (
						<div
							ref={popupRef}
							className="fixed z-50 rounded-md border bg-white px-2 py-2 shadow-md"
							style={{ top: popup.top, left: popup.left }}
						>
							<div className="mb-2 text-xs text-gray-500">色を選択</div>
							<div className="mb-2 flex items-center gap-1">
								{MARKER_COLOR_OPTIONS.map((opt) => {
									const isActive = selectedMarkerColor === opt.value;
									return (
										<button
											key={opt.value}
											type="button"
											className={`h-6 w-6 rounded-full border transition ${
												isActive
													? "ring-2 ring-offset-1 ring-blue-500 border-gray-700"
													: "border-gray-300 hover:scale-105"
											}`}
											style={{ backgroundColor: opt.hex }}
											onClick={() => setSelectedMarkerColor(opt.value)}
											aria-label={`マーカー色: ${opt.label}`}
											title={`マーカー色: ${opt.label}`}
										/>
									);
								})}
							</div>
							<div className="flex items-center gap-1">
								<Button
									size="sm"
									variant="outline"
									className="gap-1.5"
									onClick={() => {
										const sel = window.getSelection();
										askTutor(
											sel && sel.rangeCount > 0
												? selectedReadableText(sel.getRangeAt(0))
												: popup.exactText,
										);
									}}
								>
									<MessageCircle className="h-4 w-4" aria-hidden="true" />
									AIに聞く
								</Button>
								<Button
									size="sm"
									variant="outline"
									disabled={markerSaving}
									onClick={() => {
										console.log("[marker] marker button clicked");
										void createMarker();
									}}
								>
									{markerSaving ? (
										"保存中..."
									) : (
										<>
											<Highlighter className="h-4 w-4" aria-hidden="true" />
											マーカー
										</>
									)}
								</Button>
								<Button
									size="sm"
									variant="ghost"
									onClick={() => {
										setPopup(null);
										window.getSelection()?.removeAllRanges();
									}}
								>
									✕
								</Button>
							</div>
						</div>
					)}

					{contextMenu && (
						<div
							ref={contextMenuRef}
							className="fixed z-50 rounded-md border bg-white p-1 shadow-md"
							style={{ top: contextMenu.top, left: contextMenu.left }}
						>
							<Button
								size="sm"
								variant="ghost"
								className="h-8 w-full justify-start px-2 text-sm"
								disabled={deletingMarkerIds.includes(contextMenu.markerId)}
								onClick={() => {
									void deleteMarker(contextMenu.markerId);
									setContextMenu(null);
								}}
							>
								{deletingMarkerIds.includes(contextMenu.markerId)
									? "削除中..."
									: "削除"}
							</Button>
						</div>
					)}

					{/* 教科書本文 — suppressHydrationWarning でDOM直接操作を許容 */}
					{/* biome-ignore lint/a11y/noStaticElementInteractions: 本文の文字選択（マウス）でマーカーを付けるための容器。キーボードでの代替は今後の課題 */}
					<div
						ref={containerRef}
						className="textbook-body"
						onMouseUp={handleMouseUp}
						onContextMenu={handleContainerContextMenu}
						suppressHydrationWarning
					>
						<TextbookContent text={content} />
					</div>

					{/* マーカーON中だけ表示する保存済みマーカー一覧 */}
					{markerMode && markers.length > 0 && (
						<div className="mt-6 space-y-1 border-t pt-4">
							<p className="mb-2 text-sm font-medium text-muted-foreground">
								マーカー一覧（このページ）
							</p>
							{markers.map((m) => (
								<div key={m.id} className="flex items-center gap-2 text-sm">
									<span
										className="inline-block h-3 w-4 shrink-0 rounded-sm"
										style={{ backgroundColor: resolveMarkerColor(m.color) }}
									/>
									<span className="flex-1 truncate text-muted-foreground">
										{m.exact_text}
									</span>
									<div className="flex items-center gap-1">
										{MARKER_COLOR_OPTIONS.map((opt) => (
											<button
												key={`${m.id}-${opt.value}`}
												type="button"
												disabled={updatingMarkerIds.includes(m.id)}
												className={`h-4 w-4 rounded-full border transition ${
													m.color === opt.value
														? "ring-2 ring-offset-1 ring-blue-500 border-gray-700"
														: "border-gray-300 hover:scale-105"
												} disabled:opacity-60`}
												style={{ backgroundColor: opt.hex }}
												onClick={() => {
													setSelectedMarkerColor(opt.value);
													void updateMarkerColor(m.id, opt.value);
												}}
												aria-label={`「${m.exact_text}」の色を${opt.label}に変更`}
												title={`色を${opt.label}に変更`}
											/>
										))}
									</div>
									<Button
										variant="ghost"
										size="sm"
										className="shrink-0 text-xs"
										disabled={
											deletingMarkerIds.includes(m.id) ||
											updatingMarkerIds.includes(m.id)
										}
										onClick={() => deleteMarker(m.id)}
									>
										{deletingMarkerIds.includes(m.id)
											? "削除中..."
											: updatingMarkerIds.includes(m.id)
												? "更新中..."
												: "削除"}
									</Button>
								</div>
							))}
						</div>
					)}
					{/* ページ送り（PC）。スマホでは下の操作バーに同じものがあるので出さない */}
					<div className="mt-8 flex items-center justify-between gap-3 max-md:hidden">
						{Number(page) !== 1 ? (
							<Button variant="outline" onClick={go_previous_page}>
								前のページ
							</Button>
						) : (
							<div />
						)}

						{totalPages > 0 && (
							<span className="text-sm text-gray-500 tabular-nums">
								{page} / {totalPages} ページ
							</span>
						)}

						{Number(page) === totalPages ? (
							<div className="flex flex-wrap justify-end gap-2">
								<Button variant="outline" onClick={go_lesson_page}>
									コンテンツ一覧に戻る
								</Button>
								{lessonItem?.lesson_id != null && (
									<Button
										onClick={() =>
											router.push(
												`/weekflows/${course_id}/${lessonItem.lesson_id}`,
											)
										}
									>
										この回の演習へ
									</Button>
								)}
							</div>
						) : (
							<Button onClick={go_next_page}>次のページ</Button>
						)}
					</div>
				</div>
			</div>

			{/* スマホ: 下の小さな操作バー（ページ送り・マーカー・AIに質問）。
			    本文を読む邪魔をしないよう、浮いた細いバーにして、下へ読み進めている間は隠す（上に戻す・ページの終わりで出す）。
			    AI チューターを開いている間は全画面なので出さない */}
			<nav
				aria-label="ページの操作"
				className={`fixed inset-x-3 bottom-[calc(0.5rem+env(safe-area-inset-bottom))] z-40 flex h-12 items-center rounded-full border border-grid bg-white/92 px-1 shadow-[0_2px_12px_rgba(27,42,65,0.10)] backdrop-blur transition-transform duration-200 md:hidden ${tutorOpen ? "hidden" : ""} ${barHidden && !markerMode ? "translate-y-[calc(100%+1rem)]" : ""}`}
			>
				<button
					type="button"
					onClick={go_previous_page}
					disabled={Number(page) <= 1}
					aria-label="前のページ"
					className="inline-flex h-11 w-11 items-center justify-center rounded-full text-ink disabled:text-gray-300"
				>
					<ChevronLeft className="h-5 w-5" />
				</button>
				<span className="min-w-[3.25rem] text-center text-[13px] tabular-nums text-gray-500">
					{page} / {totalPages}
				</span>
				{Number(page) < totalPages ? (
					<button
						type="button"
						onClick={go_next_page}
						aria-label="次のページ"
						className="inline-flex h-11 w-11 items-center justify-center rounded-full text-ink"
					>
						<ChevronRight className="h-5 w-5" />
					</button>
				) : lessonItem?.lesson_id != null ? (
					<button
						type="button"
						onClick={() =>
							router.push(`/weekflows/${course_id}/${lessonItem.lesson_id}`)
						}
						className="inline-flex h-11 items-center gap-0.5 rounded-full px-2.5 text-[13px] font-semibold text-pencil"
					>
						演習へ
						<ChevronRight className="h-4 w-4" aria-hidden="true" />
					</button>
				) : (
					<span className="w-11" />
				)}
				<span className="flex-1" />
				<button
					type="button"
					onClick={() => setMarkerMode((v) => !v)}
					aria-pressed={markerMode}
					aria-label={markerMode ? "マーカーをやめる" : "マーカー"}
					className={`inline-flex h-11 w-11 items-center justify-center rounded-full ${markerMode ? "bg-yellow-200 text-ink" : "text-gray-500"}`}
				>
					<Highlighter className="h-5 w-5" aria-hidden="true" />
				</button>
				<button
					type="button"
					onClick={() => openTutor(true)}
					aria-expanded={tutorOpen}
					aria-controls={tutorPanelId}
					aria-label="AIチューターに質問する"
					className="inline-flex h-11 items-center gap-1.5 rounded-full px-3.5 text-[13.5px] font-semibold text-pencil"
				>
					<MessageCircle className="h-5 w-5" aria-hidden="true" />
					AIに質問
				</button>
			</nav>
		</div>
	);
};

export default LessonPage;
