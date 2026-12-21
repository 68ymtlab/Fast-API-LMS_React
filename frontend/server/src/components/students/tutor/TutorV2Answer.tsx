"use client";

// チューター v2 の応答（/api/tutor/message の "v2"）の表示。移植元: tutor/playground/static/app.js addTutorMessage()
//   並び：入力の行列（echo）→ 教科書外のときだけ小さな注記 → 注意 → 本文（図の印 [[fig:…]] は図にする）→ 手順
//        → 手順のあとの図 → 補足の図（「図で見る：…」の 1 行。開くまで図は出さない）→ 選択肢 → 確認問題 → 出典（最後に 1 行）
//   次の一手（チップ）は、回答の下の操作の行（TutorChat）に出す。読みやすさを優先し、本文以外は控えめにする
//   画面は何も計算しない。応答を描画し、押されたものを送るだけ（送るのは TutorChat）。
//   選択肢・チップ・確認問題は、いちばん新しい回答のものだけ押せる（状態が進んだ後に古い選択肢を押させない）
import { BookOpen, ChevronRight, Sparkles } from "lucide-react";
import { useState } from "react";
import {
	type AnswerSection,
	type AnswerSegment,
	bookExamplePlace,
	bookMd,
	bookSummary,
	CONFIRM_MATRIX_DEFAULT,
	citationLabel,
	pickAuxFig,
	protectMath,
	refAsCitation,
	refsNotCited,
	splitAnswerSections,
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
	type V2StepDetail,
} from "@/lib/tutor/v2";
import { SafeMathJax } from "./SafeMathJax";
import { AuxFigure, V2FigureView } from "./TutorFigure";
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
		<div className="tv2-md prose prose-sm max-w-none dark:prose-invert">
			<SafeMathJax text={protectMath(text)} />
		</div>
	);
}

function DisplayMath({ latex }: { latex: string }) {
	return (
		<SafeMathJax className="tv2-math-left" text={protectMath(`$$${latex}$$`)} />
	);
}

// 文と図の並び（[[fig:…]] の位置に図を置く）
function MdWithFigures({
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

function SectionLabel({ children }: { children: React.ReactNode }) {
	return (
		<div className="mb-1 text-[11.5px] leading-5 text-muted-foreground">
			{children}
		</div>
	);
}

// 教科書の原文の段。最初は閉じておき、押すと開く（途中表示では開いておく：待つ間に読めるものがそれしかない）
function BookSection({
	md,
	figures,
	turnId,
	defaultOpen,
	label,
	raw,
}: {
	md: string;
	figures?: V2Figure[];
	turnId?: number | null;
	defaultOpen: boolean;
	label?: string; // 指定があれば見出しをこれにする（教科書の例の原文）
	raw?: boolean; // 教科書の原文の直し（bookMd）をかけない（システムの計算の手順：行列の \\ が崩れる）
}) {
	const [open, setOpen] = useState(defaultOpen);
	const { first, more } = bookSummary(md);
	const body = raw ? md : bookMd(md.replace(/^>[ \t]?/gm, "")); // 引用の印は外し、枠で示す
	return (
		<div className="tv2-book">
			<button
				type="button"
				className="tv2-book-head"
				aria-expanded={open}
				onClick={() => setOpen((v) => !v)}
			>
				<ChevronRight
					className={`h-3.5 w-3.5 shrink-0 transition-transform ${open ? "rotate-90" : ""}`}
					aria-hidden="true"
				/>
				<BookOpen className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
				<span className="min-w-0">
					{label ??
						`教科書の原文${first ? `（${first}${more ? ` ほか ${more} か所` : ""}）` : ""}`}
				</span>
			</button>
			{open ? (
				<div className="tv2-book-body">
					<MdWithFigures md={body} figures={figures} turnId={turnId} />
				</div>
			) : null}
		</div>
	);
}

// 本文：出どころ（AI の説明・システムの図・システムの計算・教科書の原文）ごとに見た目を分ける
function AnswerBody({
	md,
	figures,
	turnId,
	bookOpen = false,
}: {
	md: string;
	figures?: V2Figure[];
	turnId?: number | null;
	bookOpen?: boolean;
}) {
	const secs: AnswerSection[] = splitAnswerSections(md);
	const mixed = secs.some((x) => x.kind !== "text");
	if (!mixed)
		return <MdWithFigures md={md} figures={figures} turnId={turnId} />;
	let labeled = false;
	return (
		<>
			{secs.map((x, i) => {
				const key = `${x.kind}-${i}`;
				if (x.kind === "book")
					return (
						<BookSection
							key={key}
							md={x.md}
							figures={figures}
							turnId={turnId}
							defaultOpen={bookOpen}
						/>
					);
				if (x.kind === "calc")
					return (
						<div key={key} className="tv2-calc">
							<SectionLabel>
								システムの計算（数はシステムが計算して確かめた）
							</SectionLabel>
							<MdWithFigures md={x.md} figures={figures} turnId={turnId} />
						</div>
					);
				if (x.kind === "bookExample")
					return (
						<div key={key} className="tv2-example">
							<SectionLabel>教科書の例（教科書の文のまま）</SectionLabel>
							<div className="tv2-example-book">
								<MdWithFigures
									md={bookMd(x.md.replace(/^>[ \t]?/gm, ""))}
									figures={figures}
									turnId={turnId}
								/>
							</div>
						</div>
					);
				if (x.kind === "bookExampleSource") {
					// 説明の中で使った教科書の例の原文：説明だけで読めるので閉じておき、確かめたいときに開く
					const place = bookExamplePlace(x.md);
					return (
						<BookSection
							key={key}
							md={x.md}
							figures={figures}
							turnId={turnId}
							defaultOpen={false}
							label={`説明で使った教科書の例の原文${place ? `（${place}）` : ""}`}
						/>
					);
				}
				if (x.kind === "calcExampleSteps")
					// 説明の中でたどったシステムの計算の例の手順：数はシステムが計算して確かめたもの。閉じておき、確かめたいときに開く
					return (
						<BookSection
							key={key}
							md={x.md}
							figures={figures}
							turnId={turnId}
							defaultOpen={false}
							raw
							label="説明で使った例の計算の手順（数はシステムが計算して確かめた）"
						/>
					);
				if (x.kind === "calcExample")
					return (
						<div key={key} className="tv2-calc">
							<SectionLabel>例（数はシステムが計算して確かめた）</SectionLabel>
							<MdWithFigures md={x.md} figures={figures} turnId={turnId} />
						</div>
					);
				if (x.kind === "figure")
					return (
						<div key={key} className="tv2-sysfig">
							<SectionLabel>システムが描いた図</SectionLabel>
							<MdWithFigures md={x.md} figures={figures} turnId={turnId} />
						</div>
					);
				const label = labeled ? null : (
					<SectionLabel>
						AI の説明（教科書の箇所と計算から組み立てたもの）
					</SectionLabel>
				);
				labeled = true;
				return (
					<div key={key}>
						{label}
						<MdWithFigures md={x.md} figures={figures} turnId={turnId} />
					</div>
				);
			})}
		</>
	);
}

// 回答を待つ間に先に届く確かめ済みの部分（計算・教科書の該当箇所・教科書の図）。説明が届くと本物の回答に置き換わる
export function TutorPartialAnswer({
	md,
	figures,
}: {
	md: string;
	figures?: V2Figure[];
}) {
	return (
		<div className="space-y-1">
			<AnswerBody md={md} figures={figures} bookOpen />
		</div>
	);
}

// onHelp：段ごとの「この段を教えて」（いちばん新しい回答のときだけ渡す）
function StepsBlock({
	steps,
	onHelp,
}: {
	steps: V2Step[];
	onHelp?: (i: number) => void;
}) {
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
						{collapsed ? "途中の式を見る" : "途中の式を閉じる"}
					</button>
				) : null}
			</div>
			<ol className="space-y-1.5">
				{steps.map((s, i) => (
					// 段の id は空のことがある（""）。?? では番号に替わらず、2 段以上で key が重なった（Next.js の警告）
					<li key={s.id || `step-${i}`} className="relative pl-8">
						<span className="absolute top-1 left-0 flex h-5 w-5 items-center justify-center rounded-full bg-primary/10 text-[11px] font-bold text-primary">
							{i + 1}
						</span>
						<div className="flex flex-wrap items-baseline gap-x-2">
							<span className="font-semibold">
								<InlineMd text={s.label || s.id || ""} />
							</span>
							{onHelp ? (
								<button
									type="button"
									className="text-xs text-muted-foreground underline-offset-2 hover:text-primary hover:underline"
									onClick={() => onHelp(i)}
								>
									この段を教えて
								</button>
							) : null}
						</div>
						{collapsed ? null : (
							<div>
								{s.hidden ? (
									<div className="text-[13px] text-muted-foreground">
										値は伏せています。下の式を計算してみてください。
									</div>
								) : null}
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
								{s.detail?.length ? (
									<StepDetail detail={s.detail} open={!!s.hidden} />
								) : null}
							</div>
						)}
					</li>
				))}
			</ol>
		</div>
	);
}

// 段の中の小さな段（成分ごとの式、公式の当てはめ）。ふだんは閉じておき「細かく見る」で開く。ヒントで値を伏せた段は開いて出す
function StepDetail({
	detail,
	open,
}: {
	detail: V2StepDetail[];
	open: boolean;
}) {
	const [shown, setShown] = useState(open);
	return (
		<div className="mt-1">
			<button
				type="button"
				className="text-xs text-primary hover:underline"
				onClick={() => setShown((v) => !v)}
			>
				{shown ? "細かい計算を閉じる" : `細かく見る（${detail.length}つ）`}
			</button>
			{shown ? (
				<ul className="mt-1 space-y-2.5 border-l-2 border-primary/20 pl-3">
					{detail.map((d, j) => (
						<li key={`${j}-${d.text ?? ""}`} className="text-[13px] leading-6">
							{d.text ? <InlineMd text={d.text} /> : null}
							{d.expr ? (
								<DisplayMath
									latex={d.value ? `${d.expr} = ${d.value}` : d.expr}
								/>
							) : null}
						</li>
					))}
				</ul>
			) : null}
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
			<div className="text-[11px] text-muted-foreground">
				{cq.title || "確認問題"}
			</div>
			{cq.text_md ? <Md text={cq.text_md} /> : null}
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

// 出典：回答の最後に灰色の 1 行。「📖 教科書 2.3『単位行列』 教科書で見る」。
// 教科書外の回答では、根拠ではなく近い節なので「近い節：教科書 …」と書く
function SourceLine({
	citations,
	near,
	onOpen,
}: {
	citations: V2Citation[];
	near: boolean;
	onOpen: (c: V2Citation, index: number) => void;
}) {
	const seen = new Set<string>();
	const items = citations
		// 行の頭に「教科書」と出すので、名前の頭の「教科書 」は落とす（「教科書 教科書 3.1…」にしない）
		.map((c, i) => ({
			c,
			i,
			label: citationLabel(c).replace(/^教科書\s*(?=\S)/, ""),
		}))
		.filter(({ label }) => {
			if (!label || seen.has(label)) return false;
			seen.add(label);
			return true;
		});
	if (!items.length) return null;
	const openable = (c: V2Citation) => !!c.uid || c.line != null;
	return (
		<div className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12.5px] leading-6 text-muted-foreground">
			<span className="inline-flex items-center gap-1.5 whitespace-nowrap">
				<BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
				{near ? "近い節：教科書" : "教科書"}
			</span>
			{items.map(({ c, i, label }, k) => (
				<span key={label} className="inline-flex items-center gap-2">
					{k > 0 ? <span aria-hidden="true">·</span> : null}
					{openable(c) && items.length > 1 ? (
						<button
							type="button"
							onClick={() => onOpen(c, i)}
							className="underline-offset-[3px] hover:text-foreground hover:underline"
							title="教科書で見る"
						>
							{label}
						</button>
					) : (
						<span>{label}</span>
					)}
				</span>
			))}
			{items.length === 1 && openable(items[0].c) ? (
				<button
					type="button"
					onClick={() => onOpen(items[0].c, items[0].i)}
					className="whitespace-nowrap underline underline-offset-[3px] hover:text-foreground"
				>
					教科書で見る
				</button>
			) : null}
		</div>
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
	const citations = Array.isArray(v2.citations) ? v2.citations : [];
	const refs = refsNotCited(v2.refs, citations);
	const grounding = v2.grounding ?? null;
	const askingConsent = (v2.options ?? []).some((o) => o.id === "outside_yes");
	// 補足の図は、説明まで届いた回答（kind "answer"）にだけ出す。途中表示（TutorPartialAnswer）には出さない
	const auxFig = kind === "answer" ? pickAuxFig(figures) : null;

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
		const onHelp = live
			? (i: number) => {
					logTutorEvent("step_help", { step: i }, turnId);
					onSend({ choice_id: `step_help:${i}` }, `${i + 1} 段目を教えて`);
				}
			: undefined;
		body =
			steps.length && after !== null ? (
				<>
					<AnswerBody md={before} figures={figures} turnId={turnId} />
					<StepsBlock steps={steps} onHelp={onHelp} />
					{extraFigs}
					<AnswerBody md={after} figures={figures} turnId={turnId} />
				</>
			) : (
				<>
					<AnswerBody md={md} figures={figures} turnId={turnId} />
					{steps.length ? <StepsBlock steps={steps} onHelp={onHelp} /> : null}
					{extraFigs}
				</>
			);
	}

	return (
		<div className="space-y-1">
			{v2.echo?.latex ? (
				<div className="mb-3 rounded-lg border bg-muted/20 px-3.5 pt-1.5 pb-1">
					<div className="text-[11px] leading-5 text-muted-foreground">
						{/matrix\}/.test(v2.echo.latex) ? "解く行列" : "解く問題"}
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
			{/* 教科書外のときだけ、本文の上に小さく 1 行（教科書にもとづく回答には何も付けない） */}
			{/* AI の知識で答えるか聞いている間は出さない（まだ AI は答えていない。理由は下の注意書きに出る） */}
			{(grounding === "none" || grounding === "partial") && !askingConsent ? (
				<p className="mb-1.5 flex items-center gap-1.5 text-[12.5px] leading-5 text-amber-800 dark:text-amber-300">
					<Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
					{grounding === "none"
						? "教科書にない内容のため、AI の一般的な知識で答えています"
						: "一部は教科書にない、AI の一般的な知識による補足です"}
				</p>
			) : null}
			{v2.notice ? (
				<div className="mb-2 text-[13px] leading-6 text-amber-800 dark:text-amber-300">
					<InlineMd text={v2.notice} />
				</div>
			) : null}

			{body}

			{auxFig ? (
				<AuxFigure key={auxFig.id} fig={auxFig} turnId={turnId} />
			) : null}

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

			{citations.length || refs.length ? (
				<SourceLine
					citations={[...citations, ...refs.map(refAsCitation)]}
					near={grounding === "none"}
					onOpen={(c, i) => {
						logTutorEvent(
							i < citations.length ? "source_open" : "ref_open",
							{ uid: c.uid ?? null, line: c.line ?? null },
							turnId,
						);
						onOpenSource(c);
					}}
				/>
			) : null}
		</div>
	);
}
