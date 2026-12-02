"use client";

// 出典の本文（教科書の該当部分）を右から出すパネル。移植元: tutor/playground/static/app.js openSource()
//   GET /api/tutor/source?uid=…（教科書の塊。例題なら解答も並ぶ）か ?line=…&label=…（教科書の該当行のまわり）。
//   本文は LMS の教科書画面と同じ Markdown + MathJax。根拠にした塊（行）を薄い黄色にして、そこまでスクロールする。
//   本文の図の参照「(images/第10回/w10_08.png)」は図にする（隠した図は畳んでおき、押すと出す）
import { ArrowLeft, BookOpen, Loader2, X } from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import axios from "@/lib/axios";
import { figPrefsStore } from "@/lib/tutor/figPrefs";
import {
	citationLabel,
	citationQuery,
	protectMath,
	splitSourceFigures,
	type V2Citation,
} from "@/lib/tutor/v2";
import { SafeMathJax } from "./SafeMathJax";
import { TextbookFigure, useFigPrefs } from "./TutorFigure";
import { logTutorEvent } from "./tutorStream";

type SourceFig = { id: string; path: string; caption?: string };
type SourcePart = {
	uid?: string;
	kind?: string;
	md?: string;
	figures?: SourceFig[];
};
type SourcePassage = {
	title?: string;
	chapter?: string;
	section?: string;
	parts?: SourcePart[];
	focus?: number;
	md?: string;
	start?: number;
	end?: number;
};

function SourceFigure({
	fig,
	turnId,
}: {
	fig: SourceFig;
	turnId?: number | null;
}) {
	const prefs = useFigPrefs();
	const [shown, setShown] = useState(false);
	if (prefs.hidden.includes(fig.id) && !shown) {
		return (
			<button
				type="button"
				className="my-2 block w-full rounded-md border border-dashed px-3 py-1.5 text-left text-xs text-muted-foreground hover:bg-muted"
				onClick={() => setShown(true)}
			>
				図（{fig.caption || "説明なし"}）— 隠した図。押すと表示します
			</button>
		);
	}
	return (
		<TextbookFigure
			fig={fig}
			onHide={() => {
				setShown(false);
				figPrefsStore.hide(fig.id);
				logTutorEvent("figure_hide", { key: fig.id }, turnId);
			}}
		/>
	);
}

function SourceMarkdown({
	md,
	figByPath,
	turnId,
}: {
	md: string;
	figByPath: Map<string, SourceFig>;
	turnId?: number | null;
}) {
	return (
		<>
			{splitSourceFigures(md).map((s) =>
				s.type === "md" ? (
					<div
						key={s.key}
						className="prose prose-sm max-w-none dark:prose-invert"
					>
						<SafeMathJax text={protectMath(s.text)} />
					</div>
				) : (
					<SourceFigure
						key={s.key}
						fig={
							figByPath.get(s.path) ?? { id: s.path, path: s.path, caption: "" }
						}
						turnId={turnId}
					/>
				),
			)}
		</>
	);
}

// 行の範囲の本文：根拠の行（を含む段落）だけを黄色にする
function splitAtFocus(md: string, focus: number): [string, string, string] {
	const lines = md.split("\n");
	const at = Math.max(0, Math.min(lines.length, focus));
	let end = at;
	while (end < lines.length && (end === at || lines[end].trim())) end++;
	return [
		lines.slice(0, at).join("\n"),
		lines.slice(at, end).join("\n"),
		lines.slice(end).join("\n"),
	];
}

/**
 * 出し方
 * - side: 会話の右に並べる（/tutor ページ。会話を見ながら読める。モーダルにしない）
 * - embedded: 親の枠いっぱいに出す（教科書横のパネルの中で、会話と切り替える。「← 回答に戻る」）
 */
export function TutorSourcePanel({
	citation,
	turnId,
	onClose,
	variant = "side",
}: {
	citation: V2Citation | null;
	turnId?: number | null;
	onClose: () => void;
	variant?: "side" | "embedded";
}) {
	const [data, setData] = useState<SourcePassage | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [loading, setLoading] = useState(false);
	const focusRef = useRef<HTMLElement>(null);

	useEffect(() => {
		if (!citation) return;
		const params = citationQuery(citation);
		setData(null);
		setError(null);
		if (!params) {
			setError("この出典は本文を開けません。");
			return;
		}
		let alive = true;
		setLoading(true);
		axios
			.get<SourcePassage>("/tutor/source", { params })
			.then((res) => {
				if (alive) setData(res.data);
			})
			.catch(() => {
				if (alive)
					setError(
						"出典を開けませんでした。しばらくしてからもう一度お試しください。",
					);
			})
			.finally(() => {
				if (alive) setLoading(false);
			});
		return () => {
			alive = false;
		};
	}, [citation]);

	// 根拠の所まで送る（数式の組版で高さが変わるので、少し待ってからもう一度）
	useEffect(() => {
		if (!data) return;
		const go = () => focusRef.current?.scrollIntoView({ block: "center" });
		const t1 = window.setTimeout(go, 50);
		const t2 = window.setTimeout(go, 600);
		return () => {
			window.clearTimeout(t1);
			window.clearTimeout(t2);
		};
	}, [data]);

	const figByPath = new Map<string, SourceFig>();
	for (const p of data?.parts ?? [])
		for (const f of p.figures ?? []) figByPath.set(f.path, f);
	const where = [data?.chapter, data?.section].filter(Boolean).join(" ／ ");

	if (!citation) return null;
	const title = data?.title || citationLabel(citation) || "出典";
	const hint = data?.parts
		? `教科書${where ? `（${where}）` : ""}`
		: data?.start != null
			? `教科書の ${data.start}〜${data.end} 行目`
			: "教科書の該当部分";
	const body = (
		<div className="tv2-source min-h-0 flex-1 overflow-y-auto px-5 py-4 text-[14.5px] leading-7">
			{loading ? (
				<div className="flex items-center gap-2 text-muted-foreground">
					<Loader2 className="h-4 w-4 animate-spin" />
					読み込み中…
				</div>
			) : null}
			{error ? <p className="text-destructive">{error}</p> : null}
			{data?.parts
				? data.parts.map((p, i) => {
						const focus = i === (data.focus ?? 0);
						return (
							<section
								key={p.uid ?? i}
								ref={focus ? focusRef : undefined}
								className={`-mx-3 mb-3 rounded-md px-3 py-2 ${focus ? "bg-[#fff3b0] dark:bg-amber-950/30" : ""}`}
							>
								{p.kind ? (
									<div className="text-[11px] font-bold tracking-wide text-muted-foreground">
										{p.kind}
									</div>
								) : null}
								<SourceMarkdown
									md={p.md ?? ""}
									figByPath={figByPath}
									turnId={turnId}
								/>
							</section>
						);
					})
				: null}
			{!data?.parts && typeof data?.md === "string"
				? (() => {
						const [before, focusMd, after] = splitAtFocus(
							data.md,
							data.focus ?? 0,
						);
						return (
							<Fragment>
								{before ? (
									<SourceMarkdown
										md={before}
										figByPath={figByPath}
										turnId={turnId}
									/>
								) : null}
								<section
									ref={focusRef}
									className="-mx-3 rounded-md bg-amber-50 px-3 py-1 dark:bg-amber-950/30"
								>
									<SourceMarkdown
										md={focusMd}
										figByPath={figByPath}
										turnId={turnId}
									/>
								</section>
								{after ? (
									<SourceMarkdown
										md={after}
										figByPath={figByPath}
										turnId={turnId}
									/>
								) : null}
							</Fragment>
						);
					})()
				: null}
		</div>
	);
	if (variant === "embedded") {
		return (
			<section
				aria-label="教科書の該当部分"
				className="flex min-h-0 flex-1 flex-col bg-background"
			>
				<div className="flex shrink-0 items-center gap-1 border-b px-2 py-1.5">
					<button
						type="button"
						onClick={onClose}
						className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-sm hover:bg-muted"
					>
						<ArrowLeft className="h-4 w-4" aria-hidden="true" />
						回答に戻る
					</button>
				</div>
				<div className="flex shrink-0 items-center gap-1.5 px-5 pt-3 text-sm font-semibold">
					<BookOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
					<span className="truncate">{title}</span>
				</div>
				<p className="px-5 text-xs text-muted-foreground">{hint}</p>
				{body}
			</section>
		);
	}
	return (
		<aside
			aria-label="教科書の該当部分"
			className="flex w-[min(480px,45%)] shrink-0 flex-col border-l bg-background max-md:absolute max-md:inset-0 max-md:z-30 max-md:w-full"
		>
			<div className="flex shrink-0 items-center gap-2 border-b py-2 pr-2 pl-4">
				<BookOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
				<div className="min-w-0 flex-1 leading-tight">
					<div className="truncate text-sm font-semibold">{title}</div>
					<div className="truncate text-xs text-muted-foreground">{hint}</div>
				</div>
				<button
					type="button"
					onClick={onClose}
					aria-label="閉じる"
					title="閉じる"
					className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted"
				>
					<X className="h-4 w-4" />
				</button>
			</div>
			{body}
		</aside>
	);
}
