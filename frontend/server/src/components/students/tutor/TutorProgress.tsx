"use client";

// 1ターンを待っている間の表示。移植元: tutor/playground/static/app.js addThinking()
//   いまの段階（サーバーから届く）と経過秒。終わった段階は下に小さく ✓ で並べる。
//   書いている途中の回答（まだ確かめていない下書き）を薄く出す。確かめが終わると、本物の回答に置き換わる
import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import type { TurnProgress } from "@/lib/tutor/ndjson";
import { protectMath, stripFigTokens } from "@/lib/tutor/v2";
import { SafeMathJax } from "./SafeMathJax";

export function TutorProgress({
	progress,
	startedAt,
}: {
	progress: TurnProgress;
	startedAt: number;
}) {
	const [now, setNow] = useState(() => Date.now());
	useEffect(() => {
		const id = window.setInterval(() => setNow(Date.now()), 100);
		return () => window.clearInterval(id);
	}, []);
	const secs = Math.max(0, (now - startedAt) / 1000).toFixed(1);
	const cur = progress.current;
	const redo = cur?.key === "regenerate";
	return (
		<div className="flex gap-3 text-sm">
			<div className="mt-0.5 shrink-0 self-start rounded-full border bg-background p-1.5 text-muted-foreground">
				<Loader2 className="h-3.5 w-3.5 animate-spin" />
			</div>
			<div className="min-w-0 flex-1">
				<output
					aria-live="polite"
					className="flex items-center gap-2 leading-7"
				>
					<span
						className={
							redo ? "text-amber-700 dark:text-amber-400" : "text-foreground"
						}
					>
						{cur?.label ? `${cur.label}…` : "考えています…"}
					</span>
					<span className="text-xs tabular-nums text-muted-foreground">
						{secs} 秒
					</span>
				</output>
				{progress.done.length ? (
					<ul className="ml-0.5 text-xs leading-5 text-muted-foreground">
						{progress.done.map((d) => (
							<li key={d}>✓ {d}</li>
						))}
					</ul>
				) : null}
				{progress.draft ? (
					<div className="mt-2 border-l-2 pl-3">
						<div className="mb-0.5 text-[11px] text-muted-foreground">
							{progress.draft.attempt > 0
								? "書き直し中の下書き（まだ確かめていません）"
								: "下書き（まだ確かめていません）"}
						</div>
						<div className="prose prose-sm max-w-none text-muted-foreground opacity-75 dark:prose-invert">
							<SafeMathJax
								text={protectMath(stripFigTokens(progress.draft.text))}
							/>
						</div>
					</div>
				) : null}
			</div>
		</div>
	);
}
