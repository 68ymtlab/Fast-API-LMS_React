"use client";

// AI チューター チャット（共通コンポーネント）
//   - /tutor ページ（showSidebar: ページ全体で使う。会話一覧は LMS の左メニューに出す）と、
//     教科書ページのサイドパネル（compact, context 付き）で使う
//   - API: /api/tutor/open | message | conversations | preferences | summary | reset（backend が tutor サービスへ中継）
//   - 見た目は ChatGPT / Claude に寄せる: 最初は入力欄を真ん中に、会話中は枠のない回答と右寄せの質問、下に丸い入力欄。
//     回答の下にはコピー・👍👎（実験用の記録）と、サーバーが返す次の一手を控えめに並べる
//   - 会話一覧との連絡は window のイベント（tutor:conversations / tutor:switch / tutor:new）で行う
// 移植元: agents/workspace/rag/project/tutor-web/app/tutor_web.html

import {
	ArrowUp,
	Check,
	Copy,
	Grid3x3,
	Loader2,
	MoreHorizontal,
	NotebookPen,
	Pencil,
	RotateCcw,
	Square,
	TextQuote,
	ThumbsDown,
	ThumbsUp,
	Trash2,
	Wrench,
	X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import axios from "@/lib/axios";
import {
	maintenanceFromHealth,
	parseTutorError,
	recheckDelayMs,
	type TutorHealth,
	type TutorMaintenance,
} from "@/lib/tutor/errors";
import { TUTOR_EVENTS } from "@/lib/tutor/events";
import { figPrefsStore, toRequestPrefs } from "@/lib/tutor/figPrefs";
import {
	fetchSourcePassage,
	findSourcePage,
	focusText,
	SHOW_IN_TEXTBOOK_EVENT,
	type ShowInTextbookDetail,
	type SourcePageInfo,
} from "@/lib/tutor/sourcePage";
import {
	choiceLabel,
	hasInlineMatrix,
	inlineMatrixMath,
	matrixText,
	nextMatrixName,
	protectMath,
	type TutorV2,
	type V2Citation,
	type V2Figure,
	type V2Matrix,
	type V2Option,
} from "@/lib/tutor/v2";
import { MatrixGrid } from "./MatrixGrid";
import { type Reflection, ReflectionCard } from "./ReflectionCard";
import {
	type RelatedMeta,
	type RelatedQuestion,
	RelatedQuestions,
} from "./RelatedQuestions";
import { SafeMathJax } from "./SafeMathJax";
import { TextbookPageView } from "./TextbookPageView";
import { TutorSourcePanel } from "./TutorSourcePanel";
import {
	TutorPartialAnswer,
	TutorV2Answer,
	type V2SendRequest,
} from "./TutorV2Answer";
import { TutorViz, type VizSpec } from "./TutorViz";
import { logTutorEvent, postTutorMessage } from "./tutorStream";

export type TutorContext = {
	course_id?: number | null;
	lesson_item_id?: number | null;
	lesson_page_id?: number | null;
};

export type AnswerLength = "short" | "normal" | "long";
export type ReflectionScope = "current" | "previous" | "all";

type Choice = { id: string; label: string };
type ChoiceBundle = { prompt?: string; choices?: Choice[] };
type Citation = { section?: string; type?: string; excerpt?: string };

interface TutorMessageResponse {
	reply: string;
	state: Record<string, unknown>;
	diagnosis?: ChoiceBundle | null;
	clarify?: ChoiceBundle | null;
	citations?: Citation[];
	knowledge_mode?: string;
	banner?: string;
	viz?: VizSpec | null;
	conversation_id?: number | null;
	related_questions?: RelatedQuestion[];
	related_meta?: RelatedMeta | null;
	turn_id?: number | null;
	// チューター v2 の応答。あればこちらを表示する（上の項目は前の版の画面のため）
	v2?: TutorV2 | null;
}

interface HistoryItem {
	id?: number;
	seq: number;
	role: "student" | "tutor";
	text: string;
	choice_id?: string | null;
	banner?: string;
	citations?: Citation[];
	viz?: VizSpec | null;
	diagnosis?: ChoiceBundle | null;
	clarify?: ChoiceBundle | null;
	v2?: TutorV2 | null;
}

export interface ConversationItem {
	id: number;
	title: string;
	page_title?: string | null;
	turn_count?: number;
	ended?: boolean;
	last_activity_at?: string | null;
}

interface OpenResponse {
	resumed: boolean;
	conversation_id: number | null;
	greeting: string;
	history: HistoryItem[];
	persistence: boolean;
	answer_length?: AnswerLength;
	conversations?: ConversationItem[];
}

export interface ChatMessage {
	id: number;
	role: "student" | "tutor" | "system";
	text: string;
	banner?: string;
	citations?: Citation[];
	viz?: VizSpec | null;
	relatedQuestions?: RelatedQuestion[];
	relatedMeta?: RelatedMeta | null;
	reflection?: Reflection | null;
	reflectionMeta?: { level?: string; goal?: string; scope?: ReflectionScope };
	turnId?: number | null;
	// チューター v2 の応答（あれば text ではなくこちらを表示する）
	v2?: TutorV2 | null;
	// 履歴から戻したメッセージ（👍👎 は出さない。前と同じ）
	restored?: boolean;
	// 学生側：数式を含むラベル（選択肢・チップ）を送ったとき、数式として表示する
	math?: boolean;
	// 学生側：行列の入力欄から送った行列（LaTeX）
	matrixLatex?: string;
	// 学生側：本文から選んで引用した部分
	quote?: string;
}

const CITATION_HEADING = "## 参考（教科書）";

// 回答本文から、システムが付ける「参考」ブロックとバナーを取り除く（出典は別枠で表示）
function cleanReply(reply: string, banner?: string): string {
	let text = reply ?? "";
	if (banner && text.startsWith(banner)) {
		text = text.slice(banner.length).replace(/^\n+/, "");
	}
	const idx = text.indexOf(CITATION_HEADING);
	if (idx >= 0) text = text.slice(0, idx).trimEnd();
	return text;
}

// 引用つきの質問の形（onSubmit で作る形と同じ）
const QUOTED_RE = /^「([\s\S]+?)」について(?:。([\s\S]*)|教えて)$/;

function historyToMessages(
	history: HistoryItem[],
	nextId: () => number,
): {
	messages: ChatMessage[];
	pending: ChoiceBundle | null;
	pendingKind: "diagnosis" | "clarify";
} {
	const out: ChatMessage[] = [];
	let prevV2: TutorV2 | null = null; // 1つ前のチューターの v2 応答（選択肢のラベルを探す）
	for (const h of history) {
		if (h.role === "student") {
			const label = h.choice_id ? choiceLabel(prevV2, h.choice_id) : null;
			// 本文から引用した質問（「…」について。質問）は、送ったときと同じく引用と質問に分けて出す
			const q = !h.choice_id ? QUOTED_RE.exec(h.text ?? "") : null;
			out.push({
				id: nextId(),
				role: "student",
				text: q
					? (q[2] ?? "").trim() || "この部分について教えて"
					: (label ?? (h.choice_id ? `${h.choice_id}.` : h.text)),
				math: !!label,
				...(q ? { quote: q[1] } : {}),
			});
		} else if (h.v2 && typeof h.v2 === "object") {
			prevV2 = h.v2;
			out.push({
				id: nextId(),
				role: "tutor",
				text: "",
				v2: h.v2,
				turnId: h.id ?? null,
				restored: true,
			});
		} else {
			prevV2 = null;
			const bundle = h.diagnosis ?? h.clarify;
			out.push({
				id: nextId(),
				role: "tutor",
				text:
					bundle?.choices?.length && bundle.prompt
						? bundle.prompt
						: cleanReply(h.text, h.banner),
				banner: h.banner || undefined,
				citations: h.citations ?? [],
				viz: h.viz ?? null,
			});
		}
	}
	const last = history.at(-1);
	// v2 の選択肢は回答の中に出すので、入力欄の上の選択肢は使わない
	const pending =
		last?.role === "tutor" && !last.v2
			? (last.diagnosis ?? last.clarify ?? null)
			: null;
	return {
		messages: out,
		pending: pending?.choices?.length ? pending : null,
		pendingKind: last?.diagnosis ? "diagnosis" : "clarify",
	};
}

// 👎 のときの理由（任意）。実験の分析に使うので、選択肢は固定する
const DOWN_REASONS = [
	"間違っている",
	"分かりにくい",
	"長すぎる",
	"質問とずれている",
	"その他",
] as const;

// 👍👎 の記録。保存先は tutor.turn_feedback（週次の品質ループ・実験の入力）。
// 押した瞬間に評価を記録し、👎 の理由は後から（任意で）送る。
// 理由はコメントの先頭に「[理由: …]」として入れる（理由用の列ができるまでの間）
async function postFeedback(
	turnId: number,
	rating: -1 | 0 | 1,
	comment?: string,
) {
	try {
		await axios.post("/tutor/feedback", {
			turn_id: turnId,
			rating,
			comment: comment || null,
		});
	} catch {
		/* 付加情報なので失敗は無視（学習の邪魔をしない） */
	}
}

const iconBtn =
	"inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground/80 hover:bg-muted hover:text-foreground focus-visible:text-foreground";

// 👎 の理由を聞く枠。回答のすぐ下に収まる（本文を隠さない）。閉じても 👎 の記録は残る
function DownReasonCard({
	onSend,
	onClose,
}: {
	onSend: (reasons: string[], text: string) => void;
	onClose: () => void;
}) {
	const [reasons, setReasons] = useState<string[]>([]);
	const [text, setText] = useState("");
	const toggle = (r: string) =>
		setReasons((prev) =>
			prev.includes(r) ? prev.filter((x) => x !== r) : [...prev, r],
		);
	return (
		<div className="mt-1.5 max-w-lg rounded-xl border bg-background px-3.5 py-2.5">
			<div className="mb-2 flex items-center gap-2">
				<p className="flex-1 text-[13px]">
					どこが気になりましたか？
					<span className="text-muted-foreground">（任意）</span>
				</p>
				<button
					type="button"
					onClick={onClose}
					aria-label="閉じる"
					className="inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-muted"
				>
					<X className="h-3.5 w-3.5" />
				</button>
			</div>
			<div className="flex flex-wrap gap-1.5">
				{DOWN_REASONS.map((r) => {
					const on = reasons.includes(r);
					return (
						<button
							key={r}
							type="button"
							aria-pressed={on}
							onClick={() => toggle(r)}
							className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[12.5px] leading-6 transition-colors ${
								on ? "border-ink bg-ink text-white" : "hover:bg-muted"
							}`}
						>
							{on ? <Check className="h-3 w-3" aria-hidden="true" /> : null}
							{r}
						</button>
					);
				})}
			</div>
			{reasons.length ? (
				<form
					className="mt-2.5 flex items-center gap-2"
					onSubmit={(e) => {
						e.preventDefault();
						onSend(reasons, text.trim());
					}}
				>
					<input
						value={text}
						onChange={(e) => setText(e.target.value)}
						placeholder="詳しく（任意）"
						maxLength={500}
						aria-label="詳しく（任意）"
						className="min-w-0 flex-1 border-b bg-transparent px-0.5 py-1 text-[13px] outline-none focus:border-foreground"
					/>
					<button
						type="submit"
						aria-label="理由を送信"
						className="rounded px-1.5 py-1 text-[13px] font-semibold text-primary hover:bg-primary/5"
					>
						送信
					</button>
				</form>
			) : null}
		</div>
	);
}

/**
 * 回答の下の 1 行：コピー・👍・👎 ｜ 次の一手（サーバーが返す候補）・演習問題。
 * いちばん新しい回答では常に見せ、古い回答ではマウスを乗せたときだけ出す（主張を抑える）。
 */
function AnswerActions({
	copyText,
	turnId,
	canRate,
	latest,
	chips,
	onChip,
	hasRelated,
	relatedOpen,
	onToggleRelated,
}: {
	copyText: string;
	turnId?: number | null;
	canRate: boolean;
	latest: boolean;
	chips: V2Option[];
	onChip: (c: V2Option) => void;
	hasRelated: boolean;
	relatedOpen: boolean;
	onToggleRelated: () => void;
}) {
	const [copied, setCopied] = useState(false);
	const [rating, setRating] = useState<-1 | 0 | 1>(0);
	const [toast, setToast] = useState(false);
	const [reasonOpen, setReasonOpen] = useState(false);
	const [sent, setSent] = useState(false);
	const rate = (r: -1 | 1) => {
		if (!turnId) return;
		const next = rating === r ? 0 : r; // もう一度押すと取り消し
		setRating(next);
		setSent(false);
		void postFeedback(turnId, next);
		setToast(next === 1);
		if (next === 1) window.setTimeout(() => setToast(false), 1500);
		setReasonOpen(next === -1);
	};
	const nexts = [
		...chips.map((c) => ({
			key: `chip:${c.id}`,
			label: c.label,
			run: () => onChip(c),
		})),
		...(hasRelated
			? [
					{
						key: "related",
						label: relatedOpen ? "演習問題を閉じる" : "演習問題を解く",
						run: onToggleRelated,
					},
				]
			: []),
	];
	return (
		<div>
			<div
				className={`-ml-1.5 mt-1.5 flex flex-wrap items-center gap-0.5 transition-opacity ${
					latest || reasonOpen
						? ""
						: "opacity-0 focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
				}`}
			>
				<button
					type="button"
					className={iconBtn}
					aria-label="コピー"
					title="コピー"
					onClick={() => {
						void navigator.clipboard?.writeText(copyText).then(() => {
							setCopied(true);
							window.setTimeout(() => setCopied(false), 1500);
						});
					}}
				>
					{copied ? (
						<Check className="h-4 w-4" />
					) : (
						<Copy className="h-4 w-4" />
					)}
				</button>
				{canRate ? (
					<>
						<span className="relative">
							<button
								type="button"
								className={`${iconBtn} ${rating === 1 ? "text-foreground" : ""}`}
								aria-label="役に立った"
								aria-pressed={rating === 1}
								title="役に立った"
								onClick={() => rate(1)}
							>
								<ThumbsUp
									className="h-4 w-4"
									fill={rating === 1 ? "currentColor" : "none"}
								/>
							</button>
							{toast ? (
								<output className="pointer-events-none absolute bottom-full left-1/2 mb-1 -translate-x-1/2 whitespace-nowrap rounded-md bg-foreground px-2 py-0.5 text-[11.5px] text-background">
									記録しました
								</output>
							) : null}
						</span>
						<button
							type="button"
							className={`${iconBtn} ${rating === -1 ? "text-foreground" : ""}`}
							aria-label="役に立たなかった"
							aria-pressed={rating === -1}
							title="役に立たなかった"
							onClick={() => rate(-1)}
						>
							<ThumbsDown
								className="h-4 w-4"
								fill={rating === -1 ? "currentColor" : "none"}
							/>
						</button>
					</>
				) : null}
				{latest && nexts.length ? (
					<>
						<span aria-hidden="true" className="mx-2 h-3.5 w-px bg-border" />
						{nexts.map((n, i) => (
							<span key={n.key} className="inline-flex items-center">
								{i > 0 ? (
									<span
										aria-hidden="true"
										className="px-0.5 text-muted-foreground/50"
									>
										·
									</span>
								) : null}
								<button
									type="button"
									onClick={n.run}
									className="rounded-md px-1.5 py-1 text-[13px] text-muted-foreground hover:bg-muted hover:text-foreground"
								>
									<SafeMathJax
										className="tv2-inline inline"
										text={protectMath(n.label)}
									/>
								</button>
							</span>
						))}
					</>
				) : null}
			</div>
			{reasonOpen && rating === -1 && turnId ? (
				<DownReasonCard
					onClose={() => setReasonOpen(false)}
					onSend={(reasons, text) => {
						void postFeedback(
							turnId,
							-1,
							`[理由: ${reasons.join(", ")}]${text ? ` ${text}` : ""}`,
						);
						setReasonOpen(false);
						setSent(true);
						window.setTimeout(() => setSent(false), 4000);
					}}
				/>
			) : null}
			{sent ? (
				<output className="mt-1 flex items-center gap-1.5 text-[12.5px] text-muted-foreground">
					<Check className="h-3.5 w-3.5" aria-hidden="true" />
					送信しました。回答の改善に使います。
				</output>
			) : null}
		</div>
	);
}

type Props = {
	context?: TutorContext | null;
	/** サイドパネル用: 余白を詰める（見出しは親が出す） */
	compact?: boolean;
	/** /tutor ページ用: ページ全体で使う（見出し・最初の画面・出典を右に並べる）。会話一覧は LMS の左メニュー */
	showSidebar?: boolean;
	className?: string;
	onServiceStatus?: (ok: boolean) => void;
	/** サイドパネル用: 値が変わるたびに新しい会話を始める（親の「＋」ボタン） */
	newConversationRequest?: number;
	/** サイドパネル用: 本文から選んだ部分を引用として入力欄に入れる（seq が変わるたびに入れる） */
	quoteRequest?: { text: string; seq: number } | null;
};

export function TutorChat({
	context,
	compact = false,
	showSidebar = false,
	className = "",
	onServiceStatus,
	newConversationRequest,
	quoteRequest,
}: Props) {
	const [messages, setMessages] = useState<ChatMessage[]>([]);
	const [input, setInput] = useState("");
	// 本文から選んだ部分（引用）。送ると質問の前に付ける
	const [quote, setQuote] = useState<string | null>(null);
	// 本文から選んだ文字をパネルにドラッグしているところ
	const [dragOver, setDragOver] = useState(false);
	const [sending, setSending] = useState(false);
	// 回答を待つ間に先に届く確かめ済みの部分（計算・教科書の該当箇所・教科書の図）。説明が届くと消して本物の回答を出す
	const [partial, setPartial] = useState<{
		md: string;
		figures: V2Figure[];
	} | null>(null);
	const [opening, setOpening] = useState(true);
	const [choices, setChoices] = useState<{
		kind: "diagnosis" | "clarify";
		bundle: ChoiceBundle;
	} | null>(null);
	const [error, setError] = useState<string | null>(null);
	// 学内の AI サーバーに繋がらない等のとき、「メンテナンス中」と表示する（復旧すると自動で消える）
	const [maintenance, setMaintenance] = useState<TutorMaintenance | null>(null);
	const [answerLength, setAnswerLength] = useState<AnswerLength>("normal");
	const [conversations, setConversations] = useState<ConversationItem[]>([]);
	const [currentId, setCurrentId] = useState<number | null>(null);
	const [editingId, setEditingId] = useState<number | null>(null);
	const [editingTitle, setEditingTitle] = useState("");
	// 回答を待っている間に「止める」ためのもの
	const abortRef = useRef<AbortController | null>(null);
	// 回答の下の「演習問題を解く」で開いている回答
	const [relatedOpenId, setRelatedOpenId] = useState<number | null>(null);
	// 出典（「教科書で見る」）。載っている教科書ページが分かればページ全体を、分からなければ出典の部分だけを出す
	const [source, setSource] = useState<{
		citation: V2Citation;
		turnId?: number | null;
		resolving?: boolean;
		page?: SourcePageInfo | null;
		focus?: string;
	} | null>(null);
	const sourceSeqRef = useRef(0);
	// 教科書パネル（memo）を入力のたびに描き直さないよう、閉じる関数は作り直さない
	const closeSource = useCallback(() => setSource(null), []);
	const openSource = useCallback(
		async (citation: V2Citation, turnId?: number | null) => {
			const seq = ++sourceSeqRef.current;
			setSource({ citation, turnId, resolving: true });
			let text = "";
			try {
				text = focusText(await fetchSourcePassage(citation));
			} catch {
				/* 出典の本文が取れないときは、出典の部分の表示（エラー表示つき）に任せる */
			}
			const page = text
				? await findSourcePage(text, contextRef.current?.course_id ?? null)
				: null;
			if (seq !== sourceSeqRef.current) return; // 別の出典を押した
			if (compact && page) {
				// 教科書横のパネル：すぐ左の教科書そのものを、そのページの根拠の段落へ移す
				window.dispatchEvent(
					new CustomEvent<ShowInTextbookDetail>(SHOW_IN_TEXTBOOK_EVENT, {
						detail: { page, text },
					}),
				);
				setSource(null);
				return;
			}
			setSource({ citation, turnId, page, focus: text });
		},
		[compact],
	);
	// 行列の入力欄
	const [gridOpen, setGridOpen] = useState(false);
	// 入力欄で作った行列（チャット欄の上に札として付け、送るときに文の頭に「A = [[…]]、」として付ける）
	const [mats, setMats] = useState<V2Matrix[]>([]);
	const [editing, setEditing] = useState<V2Matrix | null>(null);
	const logRef = useRef<HTMLDivElement>(null);
	const textareaRef = useRef<HTMLTextAreaElement>(null);
	const idRef = useRef(0);
	const nextId = useCallback(() => ++idRef.current, []);
	const contextRef = useRef<TutorContext | null | undefined>(context);
	contextRef.current = context;

	const push = useCallback((m: Omit<ChatMessage, "id">) => {
		setMessages((prev) => [...prev, { ...m, id: ++idRef.current }]);
	}, []);

	// チューターの状態確認。学生が質問を打つ前から、メンテナンス中ならそう表示する。
	// 確認に失敗した（backend 自体に繋がらない）ときは、表示を変えない
	const checkHealth = useCallback(async () => {
		try {
			const res = await axios.get<TutorHealth>("/tutor/health");
			const next = maintenanceFromHealth(res.data);
			setMaintenance((prev) =>
				prev?.message === next?.message &&
				prev?.retryAfterSec === next?.retryAfterSec
					? prev
					: next,
			);
		} catch {
			/* 状態が分からないときは、表示を変えない */
		}
	}, []);

	const inMaintenance = maintenance !== null;
	const recheckMs = maintenance ? recheckDelayMs(maintenance) : 60_000;
	useEffect(() => {
		void checkHealth();
		const id = window.setInterval(() => {
			if (!document.hidden) void checkHealth();
		}, recheckMs);
		return () => window.clearInterval(id);
	}, [checkHealth, recheckMs]);

	const refreshConversations = useCallback(async () => {
		try {
			const res = await axios.get<{
				current_id: number | null;
				items: ConversationItem[];
			}>("/tutor/conversations");
			setConversations(res.data.items ?? []);
			setCurrentId(res.data.current_id ?? null);
		} catch {
			/* 一覧は補助情報なので失敗しても会話は続ける */
		}
	}, []);

	const openSession = useCallback(async () => {
		setOpening(true);
		setError(null);
		try {
			const res = await axios.post<OpenResponse>("/tutor/open", {
				context: contextRef.current ?? null,
			});
			const data = res.data;
			const {
				messages: restored,
				pending,
				pendingKind,
			} = historyToMessages(data.history ?? [], nextId);
			// あいさつ（data.greeting）は出さない。最初の画面の「前回の続き」などで足りる
			setMessages(restored);
			setChoices(pending ? { kind: pendingKind, bundle: pending } : null);
			if (data.answer_length) setAnswerLength(data.answer_length);
			setCurrentId(data.conversation_id ?? null);
			if (data.conversations) setConversations(data.conversations);
			onServiceStatus?.(true);
		} catch (e: unknown) {
			onServiceStatus?.(false);
			setMessages([]);
			const info = parseTutorError(
				e,
				"チューターに接続できません。しばらくしてから再度お試しください。",
			);
			if (info.kind === "maintenance") {
				setMaintenance({
					message: info.message,
					retryAfterSec: info.retryAfterSec ?? 30,
				});
			} else {
				setError(info.message);
			}
		} finally {
			setOpening(false);
		}
	}, [onServiceStatus, nextId]);

	useEffect(() => {
		void openSession();
	}, [openSession]);

	// 答えの先頭に合わせたメッセージ（同じ答えには 1 回だけ。「分かった」などで答えが更新されても、読んでいる位置から動かさない）
	const anchoredRef = useRef<number | null>(null);
	useEffect(() => {
		const el = logRef.current;
		if (!el) return;
		const last = messages[messages.length - 1];
		// 答えに合わせたあとでも、新しく送っている間（「振り返る」などメッセージを足さない送信）は、下の「調べています…」を見せる
		if (
			last?.role === "tutor" &&
			!last.restored &&
			!(sending && anchoredRef.current === last.id)
		) {
			// 届いた答え：説明は答えの先頭にあり、下には教科書の該当箇所が続く。画面に収まらない答えは、
			// 末尾ではなく答えの先頭（説明）を見せる（2026-12-18 利用者の確認：下までスクロールされて説明がわかりにくい）
			if (anchoredRef.current === last.id) return;
			anchoredRef.current = last.id;
			const node = el.querySelector<HTMLElement>(`[data-msg-id="${last.id}"]`);
			if (node && node.offsetHeight + 24 > el.clientHeight) {
				el.scrollTop =
					node.getBoundingClientRect().top -
					el.getBoundingClientRect().top +
					el.scrollTop -
					12;
				return;
			}
		}
		el.scrollTop = el.scrollHeight;
	}, [messages, sending]);

	// 入力欄の高さを内容に合わせる（最大 8 行程度）
	// biome-ignore lint/correctness/useExhaustiveDependencies: 入力内容が変わるたびに高さを測り直す
	useEffect(() => {
		const el = textareaRef.current;
		if (!el) return;
		el.style.height = "0px";
		el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
	}, [input]);

	const send = useCallback(
		async (
			payload: V2SendRequest,
			echo: string,
			display?: Pick<ChatMessage, "math" | "matrixLatex" | "quote">,
		) => {
			if (sending) return;
			setSending(true);
			setPartial(null);
			setError(null);
			push({ role: "student", text: echo, ...display });
			const controller = new AbortController();
			abortRef.current = controller;
			try {
				const data = await postTutorMessage<TutorMessageResponse>(
					{
						text: payload.text ?? "",
						choice_id: payload.choice_id ?? null,
						context: contextRef.current ?? null,
						answer_length: answerLength,
						...(payload.matrix ? { matrix: payload.matrix } : {}),
						...(payload.answer != null ? { answer: payload.answer } : {}),
						// 図の設定（本文に図を出すか・隠した図）。送信のたびに送る
						prefs: toRequestPrefs(figPrefsStore.get()),
					},
					{
						onPartial: (ev) => {
							if (typeof ev.text_md === "string" && ev.text_md.trim())
								setPartial({
									md: ev.text_md,
									figures: (Array.isArray(ev.figures)
										? ev.figures
										: []) as V2Figure[],
								});
						},
					},
					controller.signal,
				);
				if (data.v2 && typeof data.v2 === "object") {
					// チューター v2：本文・選択肢・確認問題などは回答の中に出す
					push({
						role: "tutor",
						text: "",
						v2: data.v2,
						relatedQuestions: data.related_questions ?? [],
						relatedMeta: data.related_meta ?? null,
						turnId: data.turn_id ?? null,
					});
					setChoices(null);
					if (data.v2.kind === "request_input") setGridOpen(true);
				} else {
					const bundle = data.diagnosis ?? data.clarify;
					push({
						role: "tutor",
						// 選択肢はボタンとして別枠に出すので、吹き出しには問いかけ文だけを残す
						text:
							bundle?.choices?.length && bundle.prompt
								? bundle.prompt
								: cleanReply(data.reply, data.banner),
						banner: data.banner || undefined,
						citations: data.citations ?? [],
						viz: data.viz ?? null,
						relatedQuestions: data.related_questions ?? [],
						relatedMeta: data.related_meta ?? null,
						turnId: data.turn_id ?? null,
					});
					setChoices(
						bundle?.choices?.length
							? { kind: data.diagnosis ? "diagnosis" : "clarify", bundle }
							: null,
					);
				}
				if (data.conversation_id && data.conversation_id !== currentId)
					setCurrentId(data.conversation_id);
				if (!compact) void refreshConversations();
				setMaintenance(null); // 答えが返ったので、メンテナンス表示は不要
			} catch (e: unknown) {
				if (controller.signal.aborted) {
					// 学習者が「止める」を押した。質問は残し、止めたことだけ小さく伝える
					push({ role: "system", text: "回答を止めました" });
					return;
				}
				const info = parseTutorError(e, "チューターとの通信に失敗しました。");
				if (info.kind === "maintenance") {
					// 学内の AI サーバーに繋がらない等。質問は消さずに入力欄へ戻し、メンテナンス中と伝える
					setMessages((prev) =>
						prev.length > 0 && prev[prev.length - 1].role === "student"
							? prev.slice(0, -1)
							: prev,
					);
					if (payload.text) setInput(payload.text);
					setMaintenance({
						message: info.message,
						retryAfterSec: info.retryAfterSec ?? 30,
					});
				} else if (info.kind === "overloaded") {
					// 混み合っている（AI サーバーは動いている）。質問は消さずに入力欄へ戻し、少し待ってから送り直してもらう
					setMessages((prev) =>
						prev.length > 0 && prev[prev.length - 1].role === "student"
							? prev.slice(0, -1)
							: prev,
					);
					if (payload.text) setInput(payload.text);
					setError(info.message);
				} else {
					setError(info.message);
				}
			} finally {
				abortRef.current = null;
				setSending(false);
				setPartial(null);
			}
		},
		[push, sending, answerLength, currentId, compact, refreshConversations],
	);

	const onSubmit = async () => {
		const text = input.trim();
		if (!text && !quote && !mats.length) return;
		setInput("");
		// 付けた行列は文の頭に「A = [[…]]、」として付けて送る（チューターは文の中の [[...]] を行列として読む）
		const head = mats.length ? `${mats.map(matrixText).join("、")}、` : "";
		setMats([]);
		if (quote) {
			const q = quote;
			setQuote(null);
			// 引用は質問の前に「」で付けて送る（チューターはそのまま文として読む）
			// 吹き出しにも付けた行列を見せる（文だけ見せると、行列を付けて送ったことが分からなかった）
			const shown = `${head}${text || "この部分について教えて"}`;
			await send(
				{
					text: `${head}「${q}」${text ? `について。${text}` : "について教えて"}`,
				},
				head ? inlineMatrixMath(shown) : shown,
				head ? { quote: q, math: true } : { quote: q },
			);
			return;
		}
		const full = head + text;
		// 文の中の行列は、吹き出しでは行列の形で見せる（送る文はそのまま）
		await send(
			{ text: full },
			hasInlineMatrix(full) ? inlineMatrixMath(full) : full,
			hasInlineMatrix(full) ? { math: true } : undefined,
		);
	};

	// 入力欄で作った行列を札として付ける（同じ名前は置き換える。札から開いて直したときは元の札と入れ替える）
	const attachMatrix = (m: V2Matrix) => {
		setMats((prev) => {
			const drop = new Set([m.name, editing?.name]);
			const rest = prev.filter((x) => !drop.has(x.name));
			const at = editing ? prev.findIndex((x) => x.name === editing.name) : -1;
			if (at < 0) return [...rest, m];
			const next = [...rest];
			next.splice(Math.min(at, next.length), 0, m);
			return next;
		});
		setEditing(null);
		setGridOpen(false);
		window.setTimeout(() => textareaRef.current?.focus(), 0);
	};

	// 本文から選んだ部分を受け取る（「AIに聞く」・パネルへのドラッグ）
	const takeQuote = useCallback((raw: string) => {
		const t = raw.replace(/\s+/g, " ").trim().slice(0, 400);
		if (!t) return;
		setQuote(t);
		window.setTimeout(() => textareaRef.current?.focus(), 0);
	}, []);
	// パネルを初めて開くのと同時に届いた引用も入れる（最初から「処理済み」にしない）
	const quoteSeqRef = useRef<number | undefined>(undefined);
	// 引用が入ったら入力欄へ（パネルを開いた直後は読み込み中で入力欄が使えないので、使えるようになってから）
	useEffect(() => {
		if (quote && !opening && !sending) textareaRef.current?.focus();
	}, [quote, opening, sending]);
	useEffect(() => {
		if (!quoteRequest || quoteRequest.seq === quoteSeqRef.current) return;
		quoteSeqRef.current = quoteRequest.seq;
		takeQuote(quoteRequest.text);
	}, [quoteRequest, takeQuote]);

	const onChoice = async (c: Choice) => {
		setChoices(null);
		await send({ choice_id: c.id }, `${c.id}. ${c.label}`);
	};

	const onSummary = async (scope: ReflectionScope = "current") => {
		if (sending) return;
		setSending(true);
		setError(null);
		try {
			const res = await axios.get<{
				summary: string;
				structured?: Reflection | null;
				state?: Record<string, unknown>;
			}>("/tutor/summary", { params: { scope, days: 30 } });
			const ls = (res.data.state?.learner_state ?? {}) as {
				understanding_level?: string;
				goal?: string;
			};
			const LV: Record<string, string> = {
				none: "はじめて",
				heard: "聞いたことがある",
				can_compute: "計算できる",
				can_prove: "証明・一般化まで",
			};
			const GL: Record<string, string> = {
				intuition: "イメージをつかむ",
				application: "使い方を知る",
				definition: "定義を正確に",
				proof: "証明を理解する",
				generalization: "一般化・条件を知る",
			};
			if (res.data.structured?.did?.length) {
				push({
					role: "system",
					text: "振り返り",
					reflection: res.data.structured,
					reflectionMeta: {
						level: LV[ls.understanding_level ?? ""],
						goal: GL[ls.goal ?? ""],
						scope,
					},
				});
			} else {
				push({
					role: "system",
					text: res.data.summary || "（まだ記録がありません）",
				});
			}
		} catch {
			setError("まとめの取得に失敗しました。");
		} finally {
			setSending(false);
		}
	};

	const onNewConversation = async () => {
		if (sending) return;
		setSending(true);
		setError(null);
		try {
			await axios.post("/tutor/conversations");
			setChoices(null);
			setMessages([]);
			setSource(null);
			await openSession();
		} catch {
			setError("新しい会話を開始できませんでした。");
		} finally {
			setSending(false);
		}
	};

	const onSwitch = async (id: number) => {
		if (sending || id === currentId) return;
		setSending(true);
		setError(null);
		try {
			const res = await axios.post<{
				conversation_id: number;
				history: HistoryItem[];
			}>(`/tutor/conversations/${id}/switch`);
			const {
				messages: restored,
				pending,
				pendingKind,
			} = historyToMessages(res.data.history ?? [], nextId);
			setMessages(restored);
			setChoices(pending ? { kind: pendingKind, bundle: pending } : null);
			setCurrentId(id);
			setSource(null);
		} catch {
			setError("会話を開けませんでした。");
		} finally {
			setSending(false);
		}
	};

	const onRename = async (id: number) => {
		const title = editingTitle.trim();
		setEditingId(null);
		if (!title) return;
		try {
			await axios.put(`/tutor/conversations/${id}`, { title });
			setConversations((prev) =>
				prev.map((c) => (c.id === id ? { ...c, title } : c)),
			);
		} catch {
			setError("名前を変更できませんでした。");
		}
	};

	const onDelete = async (id: number) => {
		if (!window.confirm("この会話を一覧から削除しますか？")) return;
		try {
			await axios.delete(`/tutor/conversations/${id}`);
			setConversations((prev) => prev.filter((c) => c.id !== id));
			if (id === currentId) {
				setMessages([]);
				setChoices(null);
				await openSession();
			}
		} catch {
			setError("削除できませんでした。");
		}
	};

	// ---------------------------------------------------------------- 会話一覧（LMS の左メニュー）との連絡
	// 最新の処理を ref に入れて、イベントの受け口からはいつも最新のものを呼ぶ
	const handlersRef = useRef({ onSwitch, onNewConversation });
	handlersRef.current = { onSwitch, onNewConversation };
	useEffect(() => {
		if (compact) return;
		const onSwitchEv = (e: Event) => {
			const id = Number((e as CustomEvent<{ id: number }>).detail?.id);
			if (id) void handlersRef.current.onSwitch(id);
		};
		const onNewEv = () => void handlersRef.current.onNewConversation();
		window.addEventListener(TUTOR_EVENTS.switch, onSwitchEv);
		window.addEventListener(TUTOR_EVENTS.newConversation, onNewEv);
		return () => {
			window.removeEventListener(TUTOR_EVENTS.switch, onSwitchEv);
			window.removeEventListener(TUTOR_EVENTS.newConversation, onNewEv);
		};
	}, [compact]);
	// ほかのページの左メニューから来たとき（/tutor?c=12 や /tutor?new=1）。開き終わってから 1 回だけ従う
	const urlHandledRef = useRef(false);
	useEffect(() => {
		if (compact || opening || urlHandledRef.current) return;
		urlHandledRef.current = true;
		const q = new URLSearchParams(window.location.search);
		const c = Number(q.get("c"));
		if (q.has("new")) void handlersRef.current.onNewConversation();
		else if (c) void handlersRef.current.onSwitch(c);
		if (q.has("new") || q.has("c"))
			window.history.replaceState(null, "", window.location.pathname);
	}, [compact, opening]);
	useEffect(() => {
		if (compact) return;
		window.dispatchEvent(
			new CustomEvent(TUTOR_EVENTS.conversations, {
				detail: { items: conversations, currentId },
			}),
		);
	}, [compact, conversations, currentId]);
	// サイドパネルの見出しの「＋」
	const newReqRef = useRef(newConversationRequest);
	useEffect(() => {
		if (newConversationRequest === newReqRef.current) return;
		newReqRef.current = newConversationRequest;
		void handlersRef.current.onNewConversation();
	}, [newConversationRequest]);

	const currentTitle = conversations.find((c) => c.id === currentId)?.title;
	// いちばん新しいメッセージがチューターの回答なら、その選択肢・チップ・確認問題だけを押せるようにする
	// （あとに付いた案内・振り返りなどのシステムメッセージは飛ばす）
	const lastTutorId = (() => {
		for (let i = messages.length - 1; i >= 0; i--) {
			if (messages[i].role === "tutor") return messages[i].id;
			if (messages[i].role === "student") return null;
		}
		return null;
	})();
	const showEmptyState =
		!opening && messages.filter((m) => m.role !== "system").length === 0;
	// /tutor の最初の画面：入力欄を真ん中に置く（ChatGPT・Claude と同じ）
	const centered = showEmptyState && showSidebar;
	const busy = sending || opening;
	const previous = conversations.find(
		(c) => c.id !== currentId && (c.turn_count ?? 0) > 0,
	);
	const textSize = compact ? "text-sm" : "text-[15px]";

	const composer = (
		<div className="space-y-2">
			{choices?.bundle?.choices?.length ? (
				<div className="rounded-xl border bg-muted/30 p-2">
					<p className="mb-2 px-1 text-xs text-muted-foreground">
						{choices.bundle.prompt ?? "選んでください"}
					</p>
					<div className="flex flex-wrap gap-2">
						{choices.bundle.choices.map((c) => (
							<Button
								key={c.id}
								variant="secondary"
								size="sm"
								className="rounded-full"
								disabled={sending}
								onClick={() => onChoice(c)}
							>
								<span className="mr-1 font-mono">{c.id}.</span>
								{c.label}
							</Button>
						))}
					</div>
				</div>
			) : null}
			{gridOpen ? (
				<MatrixGrid
					key={editing?.name ?? "new"}
					initial={editing ?? undefined}
					defaultName={nextMatrixName(
						[...mats.map(matrixText), input].join("、"),
					)}
					onInsert={attachMatrix}
					onClose={() => {
						setGridOpen(false);
						setEditing(null);
					}}
				/>
			) : null}
			{maintenance ? (
				<output
					aria-live="polite"
					className="flex items-center gap-1.5 px-1 text-[12.5px] text-amber-800 dark:text-amber-300"
				>
					<Wrench className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
					{maintenance.message}（復旧すると自動で使えるようになります）
				</output>
			) : null}
			{error ? <p className="px-1 text-xs text-destructive">{error}</p> : null}
			<div
				className={`rounded-3xl border bg-background shadow-sm focus-within:ring-1 focus-within:ring-ring ${centered ? "px-4 pt-3 pb-2" : "px-3 pt-1.5 pb-1.5"}`}
			>
				{quote ? (
					<div className="mt-1.5 mb-1 flex items-start gap-2 rounded-xl bg-muted px-3 py-2">
						<TextQuote
							className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground"
							aria-hidden="true"
						/>
						<p className="line-clamp-3 min-w-0 flex-1 text-[13px] leading-6">
							{quote}
						</p>
						<button
							type="button"
							onClick={() => setQuote(null)}
							aria-label="引用を外す"
							title="引用を外す"
							className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-background"
						>
							<X className="h-3.5 w-3.5" />
						</button>
					</div>
				) : null}
				{mats.length ? (
					// 付けた行列の札（押すと入力欄で直せる）
					<div className="mt-1 mb-0.5 flex flex-wrap gap-1.5">
						{mats.map((m) => (
							<div
								key={m.name}
								className="group flex items-center rounded-lg bg-muted/70 pr-0.5 hover:bg-muted"
							>
								<button
									type="button"
									onClick={() => {
										setEditing(m);
										setGridOpen(true);
									}}
									title="押すと直せます"
									aria-label={`行列 ${m.name} を直す`}
									className="px-2 py-0.5 text-[12px]"
								>
									<SafeMathJax
										className="tv2-inline"
										text={protectMath(inlineMatrixMath(matrixText(m)))}
									/>
								</button>
								<button
									type="button"
									onClick={() =>
										setMats((prev) => prev.filter((x) => x.name !== m.name))
									}
									aria-label={`行列 ${m.name} を外す`}
									title="外す"
									className="inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground opacity-60 hover:bg-background hover:opacity-100"
								>
									<X className="h-3 w-3" />
								</button>
							</div>
						))}
					</div>
				) : null}
				<textarea
					ref={textareaRef}
					value={input}
					onChange={(e) => setInput(e.target.value)}
					onKeyDown={(e) => {
						if (
							e.key === "Enter" &&
							!e.shiftKey &&
							!e.nativeEvent.isComposing
						) {
							e.preventDefault();
							void onSubmit();
						}
					}}
					placeholder={
						maintenance
							? "いまは質問できません（メンテナンス中）"
							: quote
								? "この部分について質問する（空でも送れます）"
								: mats.length
									? `${mats.map((m) => m.name).join("・")} について質問する（例：${mats[0].name} の逆行列は？）`
									: compact
										? "このページについて質問する（例：この式の意味は？）"
										: centered
											? "質問を入力（Enter で送信、Shift+Enter で改行）"
											: "続けて質問する…"
					}
					rows={centered ? 2 : 1}
					disabled={busy || inMaintenance}
					aria-label="質問"
					className={`block w-full resize-none bg-transparent px-1 py-1.5 outline-none placeholder:text-muted-foreground ${textSize}`}
				/>
				{hasInlineMatrix(input) ? (
					// 文に書き込んだ行列の見え方（送ると吹き出しもこの形で出る）
					<div className="border-t border-dashed px-1 pt-1.5 text-[13px] text-muted-foreground">
						<SafeMathJax
							className="tv2-inline whitespace-pre-wrap"
							text={protectMath(inlineMatrixMath(input))}
						/>
					</div>
				) : null}
				<div className="flex items-center gap-1">
					<button
						type="button"
						onClick={() => {
							setEditing(null);
							setGridOpen((v) => !v);
						}}
						aria-pressed={gridOpen}
						aria-label="行列を表で入力"
						title="行列を表で入力"
						className={`inline-flex h-8 items-center justify-center gap-1.5 rounded-md hover:bg-muted ${showEmptyState ? "px-2 text-[13px]" : "w-8"} ${gridOpen ? "text-primary" : "text-muted-foreground"}`}
					>
						<Grid3x3 className="h-4 w-4" />
						{/* 最初の画面では、行列を表で入れられることを文字でも見せる */}
						{showEmptyState ? <span>行列を入力</span> : null}
					</button>
					<span className="flex-1" />
					{sending ? (
						<Button
							onClick={() => abortRef.current?.abort()}
							size="icon"
							className="h-8 w-8 rounded-full"
							aria-label="回答を止める"
							title="回答を止める"
						>
							<Square className="h-3.5 w-3.5" fill="currentColor" />
						</Button>
					) : (
						<Button
							onClick={onSubmit}
							disabled={
								opening ||
								inMaintenance ||
								(!input.trim() && !quote && !mats.length)
							}
							size="icon"
							className="h-8 w-8 rounded-full"
							aria-label="送信"
						>
							<ArrowUp className="h-4 w-4" />
						</Button>
					)}
				</div>
			</div>
			<p className="px-1 text-center text-[11px] text-muted-foreground">
				{compact
					? "AI は間違えることがあります。教科書で確かめてください。"
					: "AI は間違えることがあります。大事なところは教科書で確かめてください。"}
			</p>
		</div>
	);

	// /tutor の見出し：会話の題名（… で名前の変更・削除）と「振り返る」
	const header = !showSidebar ? null : (
		<div className="flex h-12 shrink-0 items-center gap-1 px-4">
			{editingId !== null && editingId === currentId ? (
				<input
					className="h-8 min-w-0 max-w-md flex-1 rounded-md border bg-background px-2 text-sm"
					value={editingTitle}
					aria-label="会話の名前"
					onChange={(e) => setEditingTitle(e.target.value)}
					onBlur={() => void onRename(editingId)}
					onKeyDown={(e) => {
						if (e.key === "Enter" && !e.nativeEvent.isComposing)
							void onRename(editingId);
						if (e.key === "Escape") setEditingId(null);
					}}
					// biome-ignore lint/a11y/noAutofocus: 名前変更を始めた直後にそのまま入力できるようにする
					autoFocus
				/>
			) : (
				<h1 className="min-w-0 truncate text-[14.5px] font-semibold">
					{showEmptyState ? "" : (currentTitle ?? "")}
				</h1>
			)}
			{currentId && currentTitle && !showEmptyState && editingId === null ? (
				<DropdownMenu>
					<DropdownMenuTrigger asChild>
						<button
							type="button"
							aria-label="会話のメニュー"
							className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted"
						>
							<MoreHorizontal className="h-4 w-4" />
						</button>
					</DropdownMenuTrigger>
					<DropdownMenuContent align="start">
						<DropdownMenuItem
							onSelect={() => {
								setEditingId(currentId);
								setEditingTitle(currentTitle);
							}}
						>
							<Pencil className="h-4 w-4" />
							名前を変更
						</DropdownMenuItem>
						<DropdownMenuItem
							className="text-destructive focus:text-destructive"
							onSelect={() => void onDelete(currentId)}
						>
							<Trash2 className="h-4 w-4" />
							削除
						</DropdownMenuItem>
					</DropdownMenuContent>
				</DropdownMenu>
			) : null}
			<span className="flex-1" />
			<Button
				variant="outline"
				size="sm"
				className="gap-1.5 rounded-full"
				onClick={() => void onSummary(showEmptyState ? "all" : "current")}
				disabled={busy}
				title="学習の振り返り（やったこと・できていること・次に勉強するとよいこと）"
			>
				<NotebookPen className="h-4 w-4" />
				振り返る
			</Button>
		</div>
	);

	const renderTutor = (m: ChatMessage) => {
		const latest = m.id === lastTutorId && !sending && !opening;
		const chips =
			latest && m.v2 && Array.isArray(m.v2.chips) ? m.v2.chips.slice(0, 2) : [];
		const hasRelated = !!(
			m.relatedQuestions?.length || m.relatedMeta?.suppressed
		);
		return (
			<div key={m.id} className={`group min-w-0 ${textSize} leading-7`}>
				{m.v2 ? (
					<TutorV2Answer
						v2={m.v2}
						turnId={m.turnId}
						live={latest}
						onSend={(req, display) => void send(req, display, { math: true })}
						onOpenSource={(citation) => void openSource(citation, m.turnId)}
						onOpenMatrix={() => setGridOpen(true)}
					/>
				) : (
					<>
						{m.banner ? (
							<p className="mb-1.5 text-[12.5px] text-amber-800 dark:text-amber-300">
								{m.banner}
							</p>
						) : null}
						<div className="prose prose-sm max-w-none dark:prose-invert">
							<SafeMathJax text={protectMath(m.text)} />
						</div>
						<TutorViz viz={m.viz} />
					</>
				)}
				<AnswerActions
					copyText={m.v2?.text_md ?? m.text}
					turnId={m.turnId}
					canRate={!!m.turnId && !m.restored}
					latest={latest}
					chips={chips}
					onChip={(c) => {
						logTutorEvent("chip_click", { id: c.id }, m.turnId);
						void send({ choice_id: c.id }, c.label, { math: true });
					}}
					hasRelated={hasRelated}
					relatedOpen={relatedOpenId === m.id}
					onToggleRelated={() =>
						setRelatedOpenId((v) => (v === m.id ? null : m.id))
					}
				/>
				{hasRelated && relatedOpenId === m.id ? (
					<RelatedQuestions
						items={m.relatedQuestions ?? []}
						meta={m.relatedMeta}
					/>
				) : null}
			</div>
		);
	};

	const messageList = messages.map((m) => (
		<div key={m.id} data-msg-id={m.id}>
			{m.role === "system" ? (
				m.reflection ? (
					<ReflectionCard
						key={m.id}
						r={m.reflection}
						level={m.reflectionMeta?.level}
						goal={m.reflectionMeta?.goal}
						scope={m.reflectionMeta?.scope}
					/>
				) : /^##\s/m.test(m.text) ? (
					// 振り返りなど見出し付きの長文はカードで（幅いっぱい・通常サイズ）
					<div
						key={m.id}
						className="rounded-xl border bg-muted/30 px-4 py-3 text-sm"
					>
						<div className="prose prose-sm max-w-none dark:prose-invert">
							<SafeMathJax text={protectMath(m.text)} />
						</div>
					</div>
				) : (
					<p key={m.id} className="text-center text-xs text-muted-foreground">
						{m.text}
					</p>
				)
			) : m.role === "student" ? (
				<div key={m.id} className="flex justify-end">
					<div
						className={`max-w-[80%] whitespace-pre-wrap rounded-2xl bg-muted px-4 py-2 ${textSize} leading-7`}
					>
						{m.quote ? (
							<p className="mb-1.5 line-clamp-3 border-l-2 border-muted-foreground/40 pl-2.5 text-[13px] leading-6 text-muted-foreground">
								{m.quote}
							</p>
						) : null}
						{m.math ? (
							<SafeMathJax className="tv2-inline" text={protectMath(m.text)} />
						) : (
							m.text
						)}
						{m.matrixLatex ? (
							<SafeMathJax
								className="tv2-math-left whitespace-normal"
								text={protectMath(`$$${m.matrixLatex}$$`)}
							/>
						) : null}
					</div>
				</div>
			) : (
				renderTutor(m)
			)}
		</div>
	));

	// サイドパネル：出典はパネルの中身を切り替えて出す（「← 回答に戻る」）
	if (compact && source && !source.resolving) {
		return (
			<div
				className={`relative flex min-h-0 flex-1 overflow-hidden ${className}`}
			>
				<TutorSourcePanel
					variant="embedded"
					citation={source.citation}
					turnId={source.turnId}
					onClose={closeSource}
				/>
			</div>
		);
	}

	// 本文から選んだ文字をパネルにドラッグ＆ドロップすると、引用として入れる
	const isTextDrag = (e: React.DragEvent) =>
		Array.from(e.dataTransfer.types).includes("text/plain");
	return (
		// biome-ignore lint/a11y/noStaticElementInteractions: ドラッグ＆ドロップの受け口。同じことは本文の「AIに聞く」ボタンでもできる
		<div
			className={`relative flex min-h-0 flex-1 overflow-hidden ${className}`}
			onDragEnter={(e) => {
				if (isTextDrag(e)) setDragOver(true);
			}}
			onDragOver={(e) => {
				if (!isTextDrag(e)) return;
				e.preventDefault();
				e.dataTransfer.dropEffect = "copy";
			}}
			onDragLeave={(e) => {
				if (!e.currentTarget.contains(e.relatedTarget as Node | null))
					setDragOver(false);
			}}
			onDrop={(e) => {
				setDragOver(false);
				const t = e.dataTransfer.getData("text/plain");
				if (!t.trim()) return;
				e.preventDefault();
				takeQuote(t);
			}}
		>
			{dragOver ? (
				<div className="pointer-events-none absolute inset-2 z-20 flex items-center justify-center rounded-xl border-2 border-dashed border-primary/60 bg-primary/5 text-sm font-medium text-primary">
					ここに離すと、この部分について質問できます
				</div>
			) : null}
			<div className="flex min-h-0 min-w-0 flex-1 flex-col">
				{header}
				{centered ? (
					<div className="flex min-h-0 flex-1 flex-col justify-center overflow-y-auto px-4 pb-[12vh]">
						<div className="mx-auto w-full max-w-3xl">
							<h2 className="mb-6 text-center text-2xl font-bold">
								何を学びますか？
							</h2>
							{composer}
							<div className="mt-4 flex flex-wrap justify-center gap-2">
								{previous ? (
									<Button
										variant="outline"
										size="sm"
										className="max-w-full gap-1.5 rounded-full"
										disabled={busy}
										onClick={() => void onSwitch(previous.id)}
									>
										<RotateCcw className="h-3.5 w-3.5 shrink-0" />
										<span className="truncate">
											前回の続き：{previous.title}
										</span>
									</Button>
								) : null}
								<Button
									variant="outline"
									size="sm"
									className="gap-1.5 rounded-full"
									disabled={busy}
									onClick={() => void onSummary("all")}
								>
									<NotebookPen className="h-3.5 w-3.5" />
									最近の学習を振り返る
								</Button>
							</div>
						</div>
					</div>
				) : (
					<>
						<div ref={logRef} className="min-h-0 flex-1 overflow-y-auto">
							<div
								className={`mx-auto w-full ${compact ? "px-4 py-4" : "max-w-3xl px-6 py-6"} space-y-7`}
							>
								{opening ? (
									<div className="flex items-center gap-2 text-sm text-muted-foreground">
										<Loader2 className="h-4 w-4 animate-spin" />
										読み込み中…
									</div>
								) : null}
								{showEmptyState && compact ? (
									<p className="flex items-start gap-2 pt-1 text-[13px] leading-6 text-muted-foreground">
										<TextQuote
											className="mt-1 h-4 w-4 shrink-0"
											aria-hidden="true"
										/>
										<span>
											教科書の分からないところを選ぶと「AIに聞く」が出ます。選んだ文字をここにドラッグしても質問できます。
										</span>
									</p>
								) : null}
								{messageList}
								{sending && partial ? (
									<TutorPartialAnswer
										md={partial.md}
										figures={partial.figures}
									/>
								) : null}
								{sending ? (
									<div className="flex items-center gap-2 text-sm text-muted-foreground">
										<span
											aria-hidden="true"
											className="h-2 w-2 animate-pulse rounded-full bg-primary"
										/>
										{partial ? "説明を書いています…" : "教科書を調べています…"}
									</div>
								) : null}
							</div>
						</div>
						<div
							className={`shrink-0 ${compact ? "px-3 pb-2 pt-1" : "px-6 pb-3 pt-2"}`}
						>
							<div className={`mx-auto w-full ${compact ? "" : "max-w-3xl"}`}>
								{composer}
							</div>
						</div>
					</>
				)}
			</div>
			{!compact && source?.page ? (
				<TextbookPageView
					page={source.page}
					focus={source.focus ?? ""}
					onClose={closeSource}
				/>
			) : !compact && source && !source.resolving ? (
				<TutorSourcePanel
					variant="side"
					citation={source.citation}
					turnId={source.turnId}
					onClose={closeSource}
				/>
			) : null}
		</div>
	);
}
