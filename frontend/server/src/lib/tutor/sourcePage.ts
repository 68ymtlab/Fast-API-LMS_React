// AI チューターの出典 → LMS の教科書ページ。
//   「教科書で見る」で、根拠の部分だけでなくページ全体と前後のページを読めるようにする。
//   1. /tutor/source で出典の本文（根拠の部分）を取る
//   2. /tutor/source-page で、その文章が載っている教科書ページを探す（本文の一致で探す）
//   3. 開いたページの中で、根拠の段落を探して光らせる（highlightPassage）
import axios from "@/lib/axios";
import { citationQuery, type V2Citation } from "@/lib/tutor/v2";

export type SourcePageInfo = {
	course_id: number;
	lesson_item_id: number;
	item_title?: string | null;
	page_number: number;
	page_title?: string | null;
	total_pages: number;
};

export type SourcePart = {
	uid?: string;
	kind?: string;
	md?: string;
	figures?: { id: string; path: string; caption?: string }[];
};
export type SourcePassage = {
	title?: string;
	chapter?: string;
	section?: string;
	parts?: SourcePart[];
	focus?: number;
	md?: string;
	start?: number;
	end?: number;
};

/** 出典の本文のうち、根拠になった部分の文章 */
export function focusText(p: SourcePassage | null): string {
	if (!p) return "";
	if (p.parts?.length) return p.parts[p.focus ?? 0]?.md ?? p.parts[0]?.md ?? "";
	if (typeof p.md === "string") {
		const lines = p.md.split("\n");
		const at = Math.max(0, Math.min(lines.length - 1, p.focus ?? 0));
		return lines.slice(at, at + 6).join("\n");
	}
	return "";
}

export async function fetchSourcePassage(
	citation: V2Citation,
): Promise<SourcePassage | null> {
	const params = citationQuery(citation);
	if (!params) return null;
	return (await axios.get<SourcePassage>("/tutor/source", { params })).data;
}

/** 出典の文章が載っている教科書ページ。見つからなければ null（LMS に載っていない章など） */
export async function findSourcePage(
	text: string,
	courseId?: number | null,
): Promise<SourcePageInfo | null> {
	const q = text.trim().slice(0, 3000);
	if (q.length < 6) return null;
	try {
		const res = await axios.get<{ found: boolean } & Partial<SourcePageInfo>>(
			"/tutor/source-page",
			{ params: { q, ...(courseId ? { course_id: courseId } : {}) } },
		);
		return res.data.found ? (res.data as SourcePageInfo) : null;
	} catch {
		return null;
	}
}

// ---------------------------------------------------------------- 根拠の段落を光らせる

const SHINGLE = 10;

/** 記号・TeX の命令・空白を落とす（描画前の TeX と、描画後の数式の読み上げ用テキストを同じ形にする） */
export function normalizeText(t: string): string {
	return (t || "")
		.normalize("NFKC")
		.replace(/&emsp;|&nbsp;/g, "")
		.replace(/!\[[^\]]*\]\([^)]*\)/g, "")
		.replace(/<[^>]+>/g, "")
		.replace(/\\[a-zA-Z]+/g, "")
		.replace(/[\s$\\{}()（）,，、．.。*_#|`~[\]:：;&]/g, "")
		.toLowerCase();
}

function shingles(n: string): string[] {
	if (n.length <= SHINGLE) return n.length >= 4 ? [n] : [];
	const out: string[] = [];
	for (let i = 0; i + SHINGLE <= n.length; i += 3)
		out.push(n.slice(i, i + SHINGLE));
	return out;
}

// 数式は、描画後は読み上げ用テキスト（mjx-assistive-mml）の文字だけを数える
function visibleText(el: Element): string {
	const copy = el.cloneNode(true) as Element;
	for (const m of copy.querySelectorAll("mjx-container")) {
		m.replaceWith(m.querySelector("mjx-assistive-mml")?.textContent ?? "");
	}
	return copy.textContent ?? "";
}

/**
 * root の中で、text に最もよく一致するブロックを探す（同じくらいなら小さいほう）。
 * 見つからなければ null。
 */
export function findPassageElement(
	root: Element,
	text: string,
): HTMLElement | null {
	const sh = shingles(normalizeText(text));
	if (!sh.length) return null;
	const blocks = root.querySelectorAll<HTMLElement>(
		"p, li, h1, h2, h3, h4, td, th, blockquote, pre, summary, div:not(:has(p, div, li, table))",
	);
	let best: { el: HTMLElement; hit: number; len: number } | null = null;
	for (const el of blocks) {
		if (el.closest("mjx-container")) continue;
		const n = normalizeText(visibleText(el));
		if (n.length < 4) continue;
		let hit = 0;
		for (const s of sh) if (n.includes(s)) hit++;
		if (!hit) continue;
		if (!best || hit > best.hit || (hit === best.hit && n.length < best.len))
			best = { el, hit, len: n.length };
	}
	if (!best || best.hit < Math.max(1, Math.ceil(sh.length * 0.3))) return null;
	return best.el;
}

/** 根拠の段落に印（data-tutor-focus）を付けて、そこまでスクロールする。印を付けた要素を返す */
export function highlightPassage(
	root: Element,
	text: string,
	opts: { scroll?: boolean; fadeMs?: number } = {},
): HTMLElement | null {
	for (const el of root.querySelectorAll("[data-tutor-focus]"))
		el.removeAttribute("data-tutor-focus");
	const el = findPassageElement(root, text);
	if (!el) return null;
	el.setAttribute("data-tutor-focus", "");
	if (opts.scroll !== false)
		el.scrollIntoView({ block: "center", behavior: "smooth" });
	if (opts.fadeMs)
		window.setTimeout(
			() => el.setAttribute("data-tutor-focus", "fade"),
			opts.fadeMs,
		);
	return el;
}

/** 教科書横のパネル → 教科書ページ：この教科書ページの、この段落を見せる */
export const SHOW_IN_TEXTBOOK_EVENT = "tutor:show-in-textbook";
export type ShowInTextbookDetail = { page: SourcePageInfo; text: string };
/** ページを移ったあとで光らせる段落（移った先のページが読み込み後に使う） */
export const PENDING_FOCUS_KEY = "lms-tutor-pending-focus";
