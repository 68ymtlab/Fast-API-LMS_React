"use client";

import { type RefObject, useEffect } from "react";

/** この文字数以下の値しか入らない列は「ラベルの列」とみなし、語の途中で折り返さない
 * （「キログラム (kilogram)」が 15 字なので、それが入る長さ） */
const SHORT_COLUMN_MAX_CHARS = 20;

/**
 * セルの見た目の文字数を概算する。
 * MathJax の描画前は TeX のソース（\(\mathrm{(m)}\) など）が入っているので、
 * 命令・波括弧・区切り記号を除いて、描画後とほぼ同じ文字数にする。
 */
const visibleLength = (cell: HTMLElement): number => {
	const copy = cell.cloneNode(true) as HTMLElement;
	// 描画後の数式は、読み上げ用の MathML の文字だけを数える
	for (const math of copy.querySelectorAll("mjx-container")) {
		const assistive = math.querySelector("mjx-assistive-mml");
		math.replaceWith(assistive?.textContent ?? "");
	}
	const text = (copy.textContent ?? "")
		.replace(/\\[()[\]]|\$/g, "")
		.replace(/\\[a-zA-Z]+/g, "")
		.replace(/[{}\s]/g, "");
	return [...text].length;
};

/**
 * 教科書の「データの表」（図と文章を並べるための表ではない表）に、列の性質を書き込む。
 *
 * - 表: data-textbook-table="data"（CSS で本文の列の幅に収める）
 * - 短い値だけの列のセル: data-nowrap（CSS で、広い画面では折り返さず、狭い画面でも語の途中では折り返さない）
 *
 * 日本語はどの文字の間でも改行できるため、表を本文の幅に収めると
 * 「メートル (m)」のような短いセルまで 2 行に割れてしまう。
 * 短い列は 1 行に保ち、長い説明文の列だけを折り返すための目印。
 */
const annotateTables = (root: HTMLElement) => {
	for (const table of root.querySelectorAll<HTMLTableElement>("table")) {
		// 画像 1 枚だけのセルを持つ表は「文章＋図」のレイアウト用なので対象外
		if (table.querySelector("td > img:only-child")) continue;
		table.dataset.textbookTable = "data";

		const maxLength: number[] = [];
		const cellsByColumn: HTMLElement[][] = [];
		for (const row of table.rows) {
			let column = 0;
			for (const cell of row.cells) {
				if (cell.colSpan === 1) {
					maxLength[column] = Math.max(
						maxLength[column] ?? 0,
						visibleLength(cell),
					);
					cellsByColumn[column] ??= [];
					cellsByColumn[column].push(cell);
				}
				column += cell.colSpan;
			}
		}
		cellsByColumn.forEach((cells, column) => {
			const short = (maxLength[column] ?? 0) <= SHORT_COLUMN_MAX_CHARS;
			for (const cell of cells) {
				if (short) cell.dataset.nowrap = "";
				else delete cell.dataset.nowrap;
			}
		});
	}
};

/**
 * 行に収まらない文中の数式に data-wide を付ける（CSS でその数式だけを 1 行に置き、横スクロールにする）。
 * MathJax は文中の数式を折り返さないため、スマホでは右側が切れて読めなくなる。
 * 幅が戻れば（画面を広げた・AI パネルを閉じた）目印を外す。
 */
const annotateWideMath = (root: HTMLElement) => {
	for (const math of root.querySelectorAll<HTMLElement>(
		'mjx-container:not([display="true"])',
	)) {
		if (math.closest("mjx-assistive-mml")) continue;
		const block = math.parentElement?.closest<HTMLElement>(
			"p, li, td, th, div, summary, details, dd, blockquote",
		);
		if (!block) continue;
		const cs = getComputedStyle(block);
		const available =
			block.clientWidth -
			Number.parseFloat(cs.paddingLeft) -
			Number.parseFloat(cs.paddingRight);
		// 目印を付けた後は 1 行の箱になるので、中身の幅（scrollWidth）で比べる
		const natural =
			"wide" in math.dataset
				? math.scrollWidth
				: math.getBoundingClientRect().width;
		if (available > 0 && natural > available + 1) math.dataset.wide = "";
		else delete math.dataset.wide;
	}
};

/** 横スクロールしうる要素（式番号付きの数式・行に収まらない数式・データの表） */
const SCROLLER_SELECTOR =
	'mjx-container[display="true"], mjx-container[data-wide], table[data-textbook-table="data"]';

/**
 * 横スクロールする要素に、続きがある側を data-fade で書き込む（CSS で端をフェードさせる）。
 * l: 左に続きがある、r: 右に続きがある、lr: 両方。はみ出していなければ外す。
 */
const updateFade = (el: HTMLElement) => {
	const max = el.scrollWidth - el.clientWidth;
	if (max <= 1) {
		delete el.dataset.fade;
		return;
	}
	const side =
		(el.scrollLeft > 1 ? "l" : "") + (el.scrollLeft < max - 1 ? "r" : "");
	if (side) el.dataset.fade = side;
	else delete el.dataset.fade;
};
const annotateScrollers = (root: HTMLElement) => {
	for (const el of root.querySelectorAll<HTMLElement>(SCROLLER_SELECTOR)) {
		if (el.closest("mjx-assistive-mml")) continue;
		updateFade(el);
	}
};

/**
 * 本文（ref の中身）が描画・再描画されるたび、また本文の幅が変わるたびに目印を付け直す。
 * 属性の変更だけでは MutationObserver（childList）は再発火しないので、ループしない。
 */
export function useTextbookLayoutHints(
	ref: RefObject<HTMLElement | null>,
	content: string,
) {
	// biome-ignore lint/correctness/useExhaustiveDependencies: 本文（content）が変わったときに付け直すためのきっかけ（値は使わない）
	useEffect(() => {
		const root = ref.current;
		if (!root) return;
		let frame: number | null = null;
		const schedule = () => {
			if (frame !== null) return;
			frame = requestAnimationFrame(() => {
				frame = null;
				annotateTables(root);
				annotateWideMath(root);
				annotateScrollers(root);
			});
		};
		schedule();
		const observer = new MutationObserver(schedule);
		observer.observe(root, { childList: true, subtree: true });
		// 画面幅の変更・AI パネルの開閉で本文の幅が変わったとき
		const resizeObserver = new ResizeObserver(schedule);
		resizeObserver.observe(root);
		// 横スクロールしたら、続きがある側を付け直す（scroll はバブルしないので捕捉で受ける）
		const onScroll = (e: Event) => {
			const el = e.target;
			if (el instanceof HTMLElement && el.matches(SCROLLER_SELECTOR))
				updateFade(el);
		};
		root.addEventListener("scroll", onScroll, { capture: true, passive: true });
		return () => {
			observer.disconnect();
			resizeObserver.disconnect();
			root.removeEventListener("scroll", onScroll, { capture: true });
			if (frame !== null) cancelAnimationFrame(frame);
		};
	}, [ref, content]);
}
