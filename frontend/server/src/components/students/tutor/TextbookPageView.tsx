"use client";

// 出典の教科書ページを、ページ全体で表示する（/tutor の会話の右に並べる）。
//   - 学習者がいつも見ている教科書ページと同じ見た目（同じ CSS・同じ数式の表示）
//   - 開いたときに根拠の段落を薄い黄色で光らせ、そこまでスクロールする。前後はスクロールで読める
//   - ‹ › で前後のページへ、↗ で教科書のページを新しいタブで開く
import {
	BookOpen,
	ChevronLeft,
	ChevronRight,
	ExternalLink,
	Loader2,
	X,
} from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import { useTextbookLayoutHints } from "@/components/shared/useTextbookLayoutHints";
import axios from "@/lib/axios";
import { highlightPassage, type SourcePageInfo } from "@/lib/tutor/sourcePage";

type LessonPage = {
	id: number;
	page_number: number;
	title?: string | null;
	rendered_content_body?: string | null;
	raw_content_body?: string | null;
};

const iconBtn =
	"inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-35";

// 会話の入力欄に1文字打つたびに親（TutorChat）が描き直される。教科書の本文は MathJax（dynamic）で、
// 描き直されるたびにページ全体の数式を組み直すため、入力が重くなった（2026-12-17 の模擬実験）。
// 中身（page・focus）が変わらない限り描き直さない。
export const TextbookPageView = memo(function TextbookPageView({
	page,
	focus,
	onClose,
}: {
	page: SourcePageInfo;
	/** 根拠の部分の文章（この段落を光らせる） */
	focus: string;
	onClose: () => void;
}) {
	const [pages, setPages] = useState<LessonPage[] | null>(null);
	const [error, setError] = useState(false);
	const [pageNo, setPageNo] = useState(page.page_number);
	const bodyRef = useRef<HTMLDivElement | null>(null);
	const scrollRef = useRef<HTMLDivElement | null>(null);

	useEffect(() => {
		setPageNo(page.page_number);
	}, [page]);

	useEffect(() => {
		let alive = true;
		setPages(null);
		setError(false);
		axios
			.get<LessonPage[]>(`/lesson-items/${page.lesson_item_id}/lesson-pages`)
			.then((res) => {
				if (alive)
					setPages([...res.data].sort((a, b) => a.page_number - b.page_number));
			})
			.catch(() => {
				if (alive) setError(true);
			});
		return () => {
			alive = false;
		};
	}, [page.lesson_item_id]);

	const total = pages?.length ?? page.total_pages;
	const current = pages?.find((p) => p.page_number === pageNo) ?? null;
	const content =
		current?.rendered_content_body || current?.raw_content_body || "";
	useTextbookLayoutHints(bodyRef, content);
	// 本文はページが変わったときだけ作り直す（ボタンの有効・無効などで描き直されても、数式は組み直さない）
	const body = useMemo(
		() => (
			<MathJaxSetup>
				<MathJax text={content} />
			</MathJaxSetup>
		),
		[content],
	);

	// ページを変えたら先頭へ。根拠のページなら、数式の描画を待ってから根拠の段落を光らせる
	useEffect(() => {
		const root = bodyRef.current;
		if (!root || !content) return;
		scrollRef.current?.scrollTo({ top: 0 });
		if (pageNo !== page.page_number) return;
		let found = false;
		const timers = [150, 600, 1400, 2600].map((ms) =>
			window.setTimeout(() => {
				if (found) return;
				found = !!highlightPassage(root, focus);
			}, ms),
		);
		return () => {
			for (const t of timers) window.clearTimeout(t);
		};
	}, [content, pageNo, page.page_number, focus]);

	const href = `/lesson/${page.course_id}/${page.lesson_item_id}/${pageNo}`;
	return (
		<aside
			aria-label="教科書"
			className="flex w-[min(560px,48%)] shrink-0 flex-col border-l bg-background max-md:absolute max-md:inset-0 max-md:z-30 max-md:w-full"
		>
			<div className="flex shrink-0 items-center gap-1 border-b py-1.5 pr-2 pl-4">
				<BookOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
				<div className="ml-1.5 min-w-0 flex-1 leading-tight">
					<div className="truncate text-sm font-semibold">
						{page.item_title || "教科書"}
					</div>
					<div className="text-xs text-muted-foreground tabular-nums">
						{pageNo} / {total} ページ
						{pageNo === page.page_number ? "（黄色の所が回答の根拠）" : ""}
					</div>
				</div>
				<button
					type="button"
					className={iconBtn}
					aria-label="前のページ"
					title="前のページ"
					disabled={pageNo <= 1}
					onClick={() => setPageNo((n) => n - 1)}
				>
					<ChevronLeft className="h-4 w-4" />
				</button>
				<button
					type="button"
					className={iconBtn}
					aria-label="次のページ"
					title="次のページ"
					disabled={pageNo >= total}
					onClick={() => setPageNo((n) => n + 1)}
				>
					<ChevronRight className="h-4 w-4" />
				</button>
				<span aria-hidden="true" className="mx-1 h-4 w-px bg-border" />
				<a
					href={href}
					target="_blank"
					rel="noopener noreferrer"
					className={iconBtn}
					aria-label="教科書のページで開く（新しいタブ）"
					title="教科書のページで開く（新しいタブ）"
				>
					<ExternalLink className="h-4 w-4" />
				</a>
				<button
					type="button"
					className={iconBtn}
					aria-label="閉じる"
					title="閉じる"
					onClick={onClose}
				>
					<X className="h-4 w-4" />
				</button>
			</div>
			<div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
				{error ? (
					<p className="p-5 text-sm text-destructive">
						教科書を開けませんでした。しばらくしてからもう一度お試しください。
					</p>
				) : !pages ? (
					<div className="flex items-center gap-2 p-5 text-sm text-muted-foreground">
						<Loader2 className="h-4 w-4 animate-spin" />
						読み込み中…
					</div>
				) : (
					<div className="textbook-wrap px-2 pt-2 pb-10">
						<div className="textbook">
							{current?.title ? <h1>{current.title}</h1> : null}
							<div ref={bodyRef} className="textbook-body">
								{body}
							</div>
						</div>
					</div>
				)}
			</div>
		</aside>
	);
});
