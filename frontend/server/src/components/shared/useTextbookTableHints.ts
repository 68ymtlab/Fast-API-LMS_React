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
 * 本文（ref の中身）が描画・再描画されるたびに表へ目印を付ける。
 * 属性の変更だけでは MutationObserver（childList）は再発火しないので、ループしない。
 */
export function useTextbookTableHints(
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
			});
		};
		schedule();
		const observer = new MutationObserver(schedule);
		observer.observe(root, { childList: true, subtree: true });
		return () => {
			observer.disconnect();
			if (frame !== null) cancelAnimationFrame(frame);
		};
	}, [ref, content]);
}
