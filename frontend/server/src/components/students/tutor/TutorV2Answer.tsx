"use client";

// チューター v2 の応答（/api/tutor/message の "v2"）の表示。移植元: tutor/playground/static/app.js addTutorMessage()
//   並び：入力の行列（echo）→ 教科書に基づくか → 注意 → 本文（図の印 [[fig:…]] は図にする）→ 手順 → 手順のあとの図
//        → 選択肢 → 確認問題 → 出典 → チップ
//   画面は何も計算しない。応答を描画し、押されたものを送るだけ（送るのは TutorChat）。
//   選択肢・チップ・確認問題は、いちばん新しい回答のものだけ押せる（状態が進んだ後に古い選択肢を押させない）
import { BookOpen } from "lucide-react";
import { useState } from "react";
import {
	type AnswerSegment,
	CONFIRM_MATRIX_DEFAULT,
	citationLabel,
	GROUNDING_LABEL,
	protectMath,
	refAsCitation,
	refsNotCited,
	splitAnswerSegments,
	splitAtStepsMark,
	type TutorV2,
	untokenedTemplateFigs,
	type V2CheckQuestion,
	type V2Citation,
	type V2Figure,
	type V2Matrix,
	type V2Option,
	type V2Step,
} from "@/lib/tutor/v2";
import { SafeMathJax } from "./SafeMathJax";
import { V2FigureView } from "./TutorFigure";
import { logTutorEvent } from "./tutorStream";

export type V2SendRequest = {
	text?: string;
	choice_id?: string;
	answer?: string;
	matrix?: V2Matrix;
};

const STEPS_FOLD = 5;

// 1行の Markdown（ボタン・手順のラベルなど）
function InlineMd({
	text,
	className = "",
}: {
	text: string;
	className?: string;
}) {
	return (
		<SafeMathJax
			className={`tv2-inline inline ${className}`}
			text={protectMath(text)}
		/>
	);
}

function Md({ text }: { text: string }) {
	return (
		<div className="prose prose-sm max-w-none dark:prose-invert">
			<SafeMathJax text={protectMath(text)} />
		</div>
	);
}

function DisplayMath({ latex }: { latex: string }) {
	return (
		<SafeMathJax className="tv2-math-left" text={protectMath(`$$${latex}$$`)} />
	);
}

// 本文（文と図の並び）
function AnswerBody({
	md,
	figures,
	turnId,
}: {
	md: string;
	figures?: V2Figure[];
	turnId?: number | null;
}) {
	const segs: AnswerSegment[] = splitAnswerSegments(md, figures);
	return (
		<>
			{segs.map((s) =>
				s.type === "md" ? (
					<Md key={s.key} text={s.text} />
				) : (
					<V2FigureView key={s.key} fig={s.fig} turnId={turnId} />
				),
			)}
		</>
	);
}

function StepsBlock({ steps }: { steps: V2Step[] }) {
	const folded = steps.length > STEPS_FOLD;
	const [collapsed, setCollapsed] = useState(folded);
	return (
		<div className="my-3">
			<div className="mb-1 flex items-center gap-2 text-xs text-muted-foreground">
				<span>手順（{steps.length}段）</span>
				{folded ? (
					<button
						type="button"
						className="text-primary hover:underline"
						onClick={() => setCollapsed((c) => !c)}
					>
						{collapsed ? "続きを見る（途中の式を開く）" : "途中の式を閉じる"}
					</button>
				) : null}
			</div>
			<ol className="space-y-1.5">
				{steps.map((s, i) => (
					<li key={s.id ?? i} className="relative pl-8">
						<span className="absolute top-1 left-0 flex h-5 w-5 items-center justify-center rounded-full bg-primary/10 text-[11px] font-bold text-primary">
							{i + 1}
						</span>
						<div className="font-semibold">
							<InlineMd text={s.label || s.id || ""} />
						</div>
						{collapsed ? null : (
							<div>
								{s.ops?.length ? (
									<div className="flex flex-wrap gap-1.5 text-[13px] text-muted-foreground">
										{s.ops.map((o, j) => (
											<span
												key={`${j}-${o}`}
												className="rounded bg-muted px-1.5 leading-6"
											>
												<InlineMd text={o} />
											</span>
										))}
									</div>
								) : null}
								{s.after_latex ? <DisplayMath latex={s.after_latex} /> : null}
							</div>
						)}
					</li>
				))}
			</ol>
		</div>
	);
}

function OptionButtons({
	options,
	enabled,
	onPick,
}: {
	options: V2Option[];
	enabled: boolean;
	onPick: (o: V2Option) => void;
}) {
	const [chosen, setChosen] = useState<string | null>(null);
	return (
		<div className="my-2 flex flex-wrap gap-2">
			{options.map((o) => (
				<button
					key={o.id}
					type="button"
					disabled={!enabled}
					onClick={() => {
						setChosen(o.id);
						onPick(o);
					}}
					className={`rounded-lg border px-3.5 py-1.5 text-left leading-6 transition-colors enabled:hover:border-primary enabled:hover:bg-primary/5 disabled:cursor-default disabled:opacity-55 ${
						chosen === o.id
							? "border-primary bg-primary/10"
							: "border-primary/30 bg-background"
					} ${o.id === "omakase" ? "border-dashed" : ""}`}
				>
					<InlineMd text={o.label} />
				</button>
			))}
		</div>
	);
}

function CheckQuestionBox({
	cq,
	enabled,
	onAnswer,
}: {
	cq: V2CheckQuestion;
	enabled: boolean;
	onAnswer: (answer: string) => void;
}) {
	// 送ったあとは、新しい回答が来て live でなくなるので入力欄は消える（送れなかったときは残る）
	const [value, setValue] = useState("");
	const fmt = cq.answer_format ?? "text";
	const submit = (v: string) => {
		const answer = v.trim();
		if (!answer || !enabled) return;
		onAnswer(answer);
	};
	const placeholder =
		fmt === "number"
			? "答え（数値）"
			: fmt === "matrix"
				? "答え（例: 1 2 / 3 4）"
				: "答え";
	return (
		<div className="my-3 rounded-lg border bg-muted/20 px-3 py-2">
			<div className="text-[11px] text-muted-foreground">確認問題</div>
			<Md text={cq.text_md ?? ""} />
			{!enabled ? null : fmt === "yes_no" ? (
				<div className="mt-2 flex gap-2">
					{["はい", "いいえ"].map((v) => (
						<button
							key={v}
							type="button"
							onClick={() => submit(v)}
							className="rounded-full border px-4 py-1 text-sm hover:bg-muted"
						>
							{v}
						</button>
					))}
				</div>
			) : (
				<form
					className="mt-2 flex gap-2"
					onSubmit={(e) => {
						e.preventDefault();
						submit(value);
					}}
				>
					<input
						value={value}
						onChange={(e) => setValue(e.target.value)}
						placeholder={placeholder}
						inputMode={fmt === "number" ? "decimal" : undefined}
						aria-label="確認問題の答え"
						className="h-8 w-56 max-w-full rounded-md border bg-background px-2.5 text-sm outline-none focus:border-primary"
					/>
					<button
						type="submit"
						disabled={!value.trim()}
						className="rounded-full bg-foreground px-3.5 text-sm text-background disabled:opacity-40"
					>
						答える
					</button>
				</form>
			)}
		</div>
	);
}

// 回答ごとの「分かった」。1つだけ選べて、あとで変えられる
const UNDERSTANDING: { level: "yes" | "partial" | "no"; label: string }[] = [
	{ level: "yes", label: "分かった" },
	{ level: "partial", label: "一部分かった" },
	{ level: "no", label: "分からなかった" },
];

export function UnderstandingButtons({ turnId }: { turnId: number }) {
	const [level, setLevel] = useState<string | null>(null);
	return (
		<fieldset className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
			<legend className="sr-only">この回答は分かりましたか</legend>
			{UNDERSTANDING.map((u) => (
				<button
					key={u.level}
					type="button"
					aria-pressed={level === u.level}
					onClick={() => {
						if (level === u.level) return;
						setLevel(u.level);
						logTutorEvent("understanding", { level: u.level }, turnId);
					}}
					className={`rounded-full border px-2.5 py-0.5 transition-colors ${
						level === u.level
							? "border-primary bg-primary/10 text-primary"
							: "text-muted-foreground hover:bg-muted"
					}`}
				>
					{u.label}
				</button>
			))}
		</fieldset>
	);
}

type Props = {
	v2: TutorV2;
	turnId?: number | null;
	/** いちばん新しい回答で、送信できる状態か（選択肢・チップ・確認問題を押せる） */
	live: boolean;
	onSend: (req: V2SendRequest, display: string) => void;
	onOpenSource: (c: V2Citation) => void;
	onOpenMatrix?: () => void;
};

export function TutorV2Answer({
	v2,
	turnId,
	live,
	onSend,
	onOpenSource,
	onOpenMatrix,
}: Props) {
	const kind = v2.kind || "answer";
	const md = String(v2.text_md ?? "");
	const steps = Array.isArray(v2.steps) ? v2.steps : [];
	const figures = Array.isArray(v2.figures) ? v2.figures : [];
	let options = Array.isArray(v2.options) ? v2.options : [];
	if (kind === "confirm_matrix" && !options.length)
		options = CONFIRM_MATRIX_DEFAULT;
	const chips = (Array.isArray(v2.chips) ? v2.chips : []).slice(0, 2);
	const citations = Array.isArray(v2.citations) ? v2.citations : [];
	const refs = refsNotCited(v2.refs, citations);
	const grounding =
		v2.grounding && GROUNDING_LABEL[v2.grounding] ? v2.grounding : null;

	let body: React.ReactNode;
	if (kind === "error") {
		body = (
			<div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200">
				<Md text={md || "エラーが起きました。"} />
			</div>
		);
	} else {
		const extra = untokenedTemplateFigs(md, figures);
		const extraFigs = extra.length ? (
			<div className="my-1">
				{extra.map((f) => (
					<V2FigureView key={f.id} fig={f} turnId={turnId} />
				))}
			</div>
		) : null;
		const { before, after } = splitAtStepsMark(md);
		body =
			steps.length && after !== null ? (
				<>
					<AnswerBody md={before} figures={figures} turnId={turnId} />
					<StepsBlock steps={steps} />
					{extraFigs}
					<AnswerBody md={after} figures={figures} turnId={turnId} />
				</>
			) : (
				<>
					<AnswerBody md={md} figures={figures} turnId={turnId} />
					{steps.length ? <StepsBlock steps={steps} /> : null}
					{extraFigs}
				</>
			);
	}

	return (
		<div className="space-y-1">
			{v2.echo?.latex ? (
				<div className="mb-3 rounded-lg border bg-muted/20 px-3.5 pt-1.5 pb-1">
					<div className="text-[11px] leading-5 text-muted-foreground">
						解く行列
						{v2.echo.operation_ja ? (
							<>
								　・　操作:{" "}
								<b className="font-semibold text-foreground/80">
									{v2.echo.operation_ja}
								</b>
							</>
						) : null}
					</div>
					<DisplayMath latex={v2.echo.latex} />
				</div>
			) : null}
			{grounding ? (
				<div
					className={`mb-1.5 inline-block rounded-md px-2 py-0.5 text-[11px] font-bold ${
						grounding === "textbook"
							? "bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300"
							: grounding === "partial"
								? "bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300"
								: "bg-red-50 text-red-800 dark:bg-red-950/40 dark:text-red-300"
					}`}
				>
					{GROUNDING_LABEL[grounding]}
				</div>
			) : null}
			{v2.notice ? (
				<div className="mb-2 rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 text-[13px] leading-6 text-amber-900 dark:border-amber-700/60 dark:bg-amber-950/40 dark:text-amber-200">
					⚠ <InlineMd text={v2.notice} />
				</div>
			) : null}

			{body}

			{options.length ? (
				<>
					<OptionButtons
						options={options}
						enabled={live}
						onPick={(o) => {
							logTutorEvent("option_click", { id: o.id }, turnId);
							onSend({ choice_id: o.id }, o.label);
						}}
					/>
					{live && v2.allow_free_text !== false && kind === "clarify" ? (
						<p className="text-xs text-muted-foreground">
							（下の欄に自由に書いても大丈夫です）
						</p>
					) : null}
				</>
			) : null}

			{kind === "request_input" && onOpenMatrix && live ? (
				<div className="my-2">
					<button
						type="button"
						onClick={onOpenMatrix}
						className="rounded-lg border border-primary/30 px-3.5 py-1.5 leading-6 hover:border-primary hover:bg-primary/5"
					>
						▦ 行列を入力
					</button>
				</div>
			) : null}

			{v2.check_question ? (
				<CheckQuestionBox
					cq={v2.check_question}
					enabled={live}
					onAnswer={(answer) => {
						logTutorEvent(
							"check_answer",
							{ answer_format: v2.check_question?.answer_format ?? "text" },
							turnId,
						);
						onSend({ answer }, `確認問題の答え：${answer}`);
					}}
				/>
			) : null}

			{refs.length ? (
				<div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
					<span>本文に出てきた教科書の箇所:</span>
					{refs.map((r) => (
						<button
							key={r.uid}
							type="button"
							title="教科書のこの箇所を開く"
							onClick={() => {
								logTutorEvent("ref_open", { uid: r.uid, label: r.label }, turnId);
								onOpenSource(refAsCitation(r));
							}}
							className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-foreground/80 hover:bg-muted"
						>
							<BookOpen className="h-3 w-3" />
							{r.label}
						</button>
					))}
				</div>
			) : null}

			{citations.length ? (
				<div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
					<span>出典:</span>
					{citations.map((c) => {
						const label = citationLabel(c);
						return c.uid || c.line != null ? (
							<button
								key={`${c.uid ?? ""}|${c.line ?? ""}|${label}`}
								type="button"
								title="教科書の該当部分を開く"
								onClick={() => {
									logTutorEvent(
										"source_open",
										{ uid: c.uid ?? null, line: c.line ?? null },
										turnId,
									);
									onOpenSource(c);
								}}
								className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-foreground/80 hover:bg-muted"
							>
								<BookOpen className="h-3 w-3" />
								{label}
							</button>
						) : (
							<span key={label} className="rounded-full border px-2 py-0.5">
								{label}
							</span>
						);
					})}
				</div>
			) : null}

			{chips.length ? (
				<div className="mt-2 flex flex-wrap gap-1.5">
					{chips.map((ch) => (
						<button
							key={ch.id}
							type="button"
							disabled={!live}
							onClick={() => {
								logTutorEvent("chip_click", { id: ch.id }, turnId);
								onSend({ choice_id: ch.id }, ch.label);
							}}
							className="rounded-full border bg-background px-2.5 text-xs leading-6 text-foreground/80 enabled:hover:bg-muted disabled:cursor-default disabled:opacity-50"
						>
							<InlineMd text={ch.label} />
						</button>
					))}
				</div>
			) : null}
		</div>
	);
}
