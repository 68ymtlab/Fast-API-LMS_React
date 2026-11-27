"use client";

import {
	AlertCircle,
	ArrowLeft,
	ArrowRight,
	CheckCircle,
	ChevronDown,
	Lightbulb,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
	type MouseEvent as ReactMouseEvent,
	useCallback,
	useEffect,
	useMemo,
	useRef,
	useState,
} from "react";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import TcAccessTime from "@/components/tc_access_time";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "@/components/ui/card";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import axios from "@/lib/axios";

interface ExerciseSet {
	id: number;
	title: string;
	description?: string | null;
	course_id: number;
	question_ids: number[];
	due_date?: string | null;
}

interface CourseQuestion {
	id: number;
	title: string;
	question_type: string;
	difficulty: number | null;
	is_active: boolean;
	content_data: Record<string, unknown>;
	tag_names: string[];
}

type AnswerStatus = "correct" | "incorrect" | "unanswered";
type AnswerInput = Record<string, string | number>;
type SaveStatus = "unsaved" | "saving" | "saved" | "failed";

/** 1問ごとの解答状況。問題を行き来しても消えないよう、問題IDをキーに保持する。 */
interface QuestionRecord {
	input: AnswerInput;
	result: boolean | null;
	save: SaveStatus;
}

const EMPTY_INPUT: AnswerInput = {};

export default function StudentExerciseSetPage() {
	const params = useParams();
	const courseId = params.course_id as string;
	const weekId = params.week_id as string;
	const setId = params.set_id as string;

	const [setInfo, setSetInfo] = useState<ExerciseSet | null>(null);
	const [questions, setQuestions] = useState<CourseQuestion[]>([]);
	const [loading, setLoading] = useState(true);
	const [errorMessage, setErrorMessage] = useState("");
	const [currentPage, setCurrentPage] = useState(1);
	const [records, setRecords] = useState<Record<number, QuestionRecord>>({});
	const [showHint, setShowHint] = useState(false);
	const [showSolution, setShowSolution] = useState(false);
	// スマホでは問題番号のマスを畳んでおき、「問題一覧」で開く（PC は常に表示）
	const [gridOpen, setGridOpen] = useState(false);
	const resultRef = useRef<HTMLDivElement | null>(null);
	const [sessionError, setSessionError] = useState("");
	const [sessionStarting, setSessionStarting] = useState(false);
	const pendingSavesRef = useRef<Map<number, Promise<boolean>>>(new Map());
	const [finishDialogOpen, setFinishDialogOpen] = useState(false);
	const [finishSubmitting, setFinishSubmitting] = useState(false);
	const [finishError, setFinishError] = useState("");
	const [finishedScore, setFinishedScore] = useState<number | null>(null);
	const [sessionId, setSessionId] = useState<number | null>(null);
	const [activeNumericField, setActiveNumericField] = useState<string | null>(
		null,
	);
	const [isNumpadOpen, setIsNumpadOpen] = useState(false);
	const [numpadPosition, setNumpadPosition] = useState<{
		x: number;
		y: number;
	} | null>(null);
	const [numpadSize, setNumpadSize] = useState({ width: 232, height: 248 });
	const [isNumpadDragging, setIsNumpadDragging] = useState(false);
	const [isNumpadResizing, setIsNumpadResizing] = useState(false);
	const multiNumericInputRefs = useRef<Record<string, HTMLInputElement | null>>(
		{},
	);
	const numpadRef = useRef<HTMLDivElement | null>(null);
	const numpadDragOffsetRef = useRef({ x: 0, y: 0 });
	const numpadResizeStartRef = useRef({
		mouseX: 0,
		mouseY: 0,
		width: 232,
		height: 248,
	});

	const router = useRouter();

	const orderedQuestions = useMemo(() => {
		if (!setInfo?.question_ids?.length) return [];
		const byId = new Map(questions.map((q) => [q.id, q]));
		return setInfo.question_ids
			.map((id) => byId.get(id))
			.filter((q): q is CourseQuestion => q != null);
	}, [setInfo, questions]);

	const totalPages = orderedQuestions.length;
	const currentQuestion = orderedQuestions[currentPage - 1] ?? null;
	const content = currentQuestion?.content_data as
		| Record<string, unknown>
		| undefined;
	const currentRecord = currentQuestion
		? records[currentQuestion.id]
		: undefined;
	const answerInput = currentRecord?.input ?? EMPTY_INPUT;
	const submitted = currentRecord?.result != null;
	const isCorrect = currentRecord?.result ?? null;

	const pageAnswerStatus = useMemo(() => {
		const status: Record<number, AnswerStatus> = {};
		orderedQuestions.forEach((q, i) => {
			const result = records[q.id]?.result;
			status[i + 1] =
				result == null ? "unanswered" : result ? "correct" : "incorrect";
		});
		return status;
	}, [orderedQuestions, records]);

	const hasUnfinishedProgress =
		finishedScore === null &&
		Object.values(records).some((r) => r.result != null);
	const failedSaveCount = Object.values(records).filter(
		(r) => r.result != null && r.save === "failed",
	).length;

	const isPastDue = useMemo(() => {
		if (!setInfo?.due_date) return false;
		return new Date(setInfo.due_date) < new Date();
	}, [setInfo]);
	// 解答後・期限後は入力を固定し、表示と採点結果が食い違わないようにする
	const answerLocked = submitted || isPastDue;

	const fetchData = useCallback(async () => {
		try {
			setLoading(true);
			setErrorMessage("");
			const [setRes, questionsRes] = await Promise.all([
				axios.get<ExerciseSet>(`/exercise-sets/${setId}`),
				axios.get<CourseQuestion[]>(`/courses/${courseId}/questions`),
			]);
			setSetInfo(setRes.data);
			setQuestions(questionsRes.data ?? []);
		} catch (e) {
			console.error(e);
			setErrorMessage("演習セットまたは問題の取得に失敗しました");
		} finally {
			setLoading(false);
		}
	}, [courseId, setId]);

	/** 解答の記録先となるセッションを開始する。失敗したら理由を表示し、再試行できるようにする。 */
	const startSession = useCallback(async () => {
		setSessionStarting(true);
		setSessionError("");
		try {
			const res = await axios.post<{ id: number }>(
				`/exercise-sets/${setId}/sessions`,
				{},
			);
			if (!res.data?.id) throw new Error("session id missing");
			setSessionId(res.data.id);
		} catch (e) {
			console.error("Failed to start exercise session", e);
			setSessionError(
				"解答を記録する準備ができませんでした。このまま解くと解答が保存されず、成績も提出できません。",
			);
		} finally {
			setSessionStarting(false);
		}
	}, [setId]);

	useEffect(() => {
		fetchData();
		startSession();
	}, [fetchData, startSession]);

	// 問題を切り替えたら、その問題に紐づかない一時的な表示だけを閉じる（解答は records に残る）
	// biome-ignore lint/correctness/useExhaustiveDependencies: 問題が切り替わったときだけ実行する
	useEffect(() => {
		setShowHint(false);
		setShowSolution(false);
		setIsNumpadOpen(false);
		setActiveNumericField(null);
	}, [currentPage, currentQuestion?.id]);

	// スマホ: 解答したら、キーボードを閉じて結果（と「もう一度解く」等）が操作バーの上に見えるまでスクロールする
	// biome-ignore lint/correctness/useExhaustiveDependencies: 解答状態か問題が変わったときだけ実行する
	useEffect(() => {
		if (!submitted || typeof window === "undefined") return;
		if (!window.matchMedia("(max-width: 767px)").matches) return;
		const active = document.activeElement as HTMLElement | null;
		if (active && /^(INPUT|TEXTAREA)$/.test(active.tagName)) active.blur();
		const id = window.setTimeout(
			() =>
				resultRef.current?.scrollIntoView({
					block: "nearest",
					behavior: "smooth",
				}),
			80,
		);
		return () => window.clearTimeout(id);
	}, [submitted, currentQuestion?.id]);

	// 成績を提出せずにページを離れようとしたら確認する
	useEffect(() => {
		if (!hasUnfinishedProgress) return;
		const handleBeforeUnload = (e: BeforeUnloadEvent) => {
			e.preventDefault();
			e.returnValue = "";
		};
		window.addEventListener("beforeunload", handleBeforeUnload);
		return () => window.removeEventListener("beforeunload", handleBeforeUnload);
	}, [hasUnfinishedProgress]);

	const saveAnswer = useCallback(
		(
			targetSessionId: number,
			questionId: number,
			input: AnswerInput,
			result: boolean,
		) => {
			setRecords((prev) => ({
				...prev,
				[questionId]: { ...prev[questionId], input, result, save: "saving" },
			}));
			const request = axios
				.post(`/exercise-sessions/${targetSessionId}/answers`, {
					question_id: questionId,
					answer_data: input,
					is_correct: result,
				})
				.then(() => true)
				.catch((e) => {
					console.error("Failed to save answer", e);
					return false;
				})
				.then((ok) => {
					setRecords((prev) => ({
						...prev,
						[questionId]: {
							...prev[questionId],
							save: ok ? "saved" : "failed",
						},
					}));
					if (pendingSavesRef.current.get(questionId) === request) {
						pendingSavesRef.current.delete(questionId);
					}
					return ok;
				});
			pendingSavesRef.current.set(questionId, request);
			return request;
		},
		[],
	);

	// セッションが後から確立した場合（再試行成功時）、それまでの解答をまとめて保存する
	useEffect(() => {
		if (!sessionId) return;
		for (const [qid, record] of Object.entries(records)) {
			if (record.result != null && record.save === "unsaved") {
				saveAnswer(sessionId, Number(qid), record.input, record.result);
			}
		}
	}, [sessionId, records, saveAnswer]);

	const retryFailedSaves = () => {
		if (!sessionId) return;
		for (const [qid, record] of Object.entries(records)) {
			if (record.result != null && record.save === "failed") {
				saveAnswer(sessionId, Number(qid), record.input, record.result);
			}
		}
	};

	const confirmLeave = (e: ReactMouseEvent) => {
		if (
			hasUnfinishedProgress &&
			!window.confirm(
				"成績をまだ提出していません。このページを離れると、ここまでの解答状況は引き継がれません。移動しますか？",
			)
		) {
			e.preventDefault();
		}
	};

	useEffect(() => {
		if (!isNumpadDragging && !isNumpadResizing) return;

		const handleMouseMove = (e: MouseEvent) => {
			if (isNumpadDragging) {
				if (!numpadRef.current) return;
				const width = numpadRef.current.offsetWidth;
				const height = numpadRef.current.offsetHeight;
				const nextX = e.clientX - numpadDragOffsetRef.current.x;
				const nextY = e.clientY - numpadDragOffsetRef.current.y;
				setNumpadPosition({
					x: Math.max(8, Math.min(nextX, window.innerWidth - width - 8)),
					y: Math.max(8, Math.min(nextY, window.innerHeight - height - 8)),
				});
			}

			if (isNumpadResizing) {
				const diffX = e.clientX - numpadResizeStartRef.current.mouseX;
				const diffY = e.clientY - numpadResizeStartRef.current.mouseY;
				const nextWidth = Math.max(
					200,
					Math.min(numpadResizeStartRef.current.width + diffX, 420),
				);
				const nextHeight = Math.max(
					220,
					Math.min(numpadResizeStartRef.current.height + diffY, 560),
				);
				setNumpadSize({ width: nextWidth, height: nextHeight });
			}
		};

		const handleMouseUp = () => {
			setIsNumpadDragging(false);
			setIsNumpadResizing(false);
		};

		document.addEventListener("mousemove", handleMouseMove);
		document.addEventListener("mouseup", handleMouseUp);
		return () => {
			document.removeEventListener("mousemove", handleMouseMove);
			document.removeEventListener("mouseup", handleMouseUp);
		};
	}, [isNumpadDragging, isNumpadResizing]);

	const checkAnswer = useCallback(() => {
		if (!currentQuestion || !content) return;
		const type = currentQuestion.question_type;
		let result = false;

		if (type === "mcq") {
			const answer = content.answer as string;
			const selected = answerInput.choice as string | undefined;
			result = selected === answer;
		} else if (type === "numeric") {
			const answers = content.answers as number[];
			const tolerance = (content.tolerance as number) ?? 0;
			const raw = answerInput.value as string | undefined;
			const num =
				raw != null && raw !== "" ? Number.parseFloat(String(raw).trim()) : NaN;
			result = answers.some(
				(a) => !Number.isNaN(num) && Math.abs(num - a) <= tolerance,
			);
		} else if (type === "multiple_numeric") {
			const blanks =
				(content.blanks as Array<{
					blank_id: string;
					answers: number[];
					tolerance?: number;
				}>) ?? [];
			let allCorrect = true;
			for (const blank of blanks) {
				const key = `blank_${blank.blank_id}`;
				const raw = answerInput[key] as string | undefined;
				const num =
					raw != null && raw !== ""
						? Number.parseFloat(String(raw).trim())
						: NaN;
				const tol = blank.tolerance ?? 0;
				const ok = blank.answers.some(
					(a) => !Number.isNaN(num) && Math.abs(num - a) <= tol,
				);
				if (!ok) allCorrect = false;
			}
			result = allCorrect;
		} else if (type === "descriptive") {
			const correct = (content.answer as string)?.trim().toLowerCase();
			const user = (answerInput.value as string)?.trim().toLowerCase();
			result = user === correct;
		} else {
			result = false;
		}
		if (sessionId) {
			saveAnswer(sessionId, currentQuestion.id, answerInput, result);
		} else {
			setRecords((prev) => ({
				...prev,
				[currentQuestion.id]: { input: answerInput, result, save: "unsaved" },
			}));
		}
	}, [currentQuestion, content, answerInput, sessionId, saveAnswer]);

	// スマホ: 入力欄を選んだら、操作バーのすぐ上に来るようにスクロールする。
	// 中央ではなく「操作バーの上」に置くことで、入力欄の上に問題文をできるだけ残す。
	// キーボード表示中は visualViewport（実際に見えている範囲）を基準にする（iOS は画面の高さが変わらないため）
	const revealInput = (el: HTMLElement) => {
		if (
			typeof window === "undefined" ||
			!window.matchMedia("(max-width: 767px)").matches
		)
			return;
		window.setTimeout(() => {
			// その間に解答して入力欄が隠れた・別の場所に移った場合は何もしない
			if (document.activeElement !== el || el.offsetParent === null) return;
			const vv = window.visualViewport;
			const visibleTop = vv ? vv.offsetTop : 0;
			const visibleBottom = vv ? vv.offsetTop + vv.height : window.innerHeight;
			const dockHeight = 72;
			const headerHeight = 56;
			const r = el.getBoundingClientRect();
			const maxBottom = visibleBottom - dockHeight - 8;
			// 入力欄の下端を操作バーのすぐ上に揃える（上に戻せる分だけ戻して、問題文を多く見せる）
			let delta = r.bottom - maxBottom;
			if (delta < 0) delta = Math.max(delta, -window.scrollY);
			// ただし入力欄の上端がヘッダーに隠れない範囲で
			if (r.top - delta < visibleTop + headerHeight)
				delta = r.top - (visibleTop + headerHeight) - 8;
			if (Math.abs(delta) > 1)
				window.scrollBy({ top: delta, behavior: "smooth" });
		}, 300);
	};

	const setSingleAnswer = (key: string, value: string | number) => {
		if (!currentQuestion) return;
		const questionId = currentQuestion.id;
		setRecords((prev) => {
			const record = prev[questionId] ?? {
				input: {},
				result: null,
				save: "unsaved" as const,
			};
			return {
				...prev,
				[questionId]: { ...record, input: { ...record.input, [key]: value } },
			};
		});
	};

	const normalizeNumericInput = (value: string) =>
		value
			.replace(/[０-９]/g, (s) => String.fromCharCode(s.charCodeAt(0) - 0xfee0))
			.replace("．", ".")
			.replace(/[－ー]/g, "-")
			.replace(/[，、]/g, ",")
			.replace(/,/g, "");

	const openNumpadForField = (fieldKey: string) => {
		setActiveNumericField(fieldKey);
		setIsNumpadOpen(true);
		if (!numpadPosition) {
			setNumpadPosition({
				x: Math.max(8, window.innerWidth - 260),
				y: Math.max(8, window.innerHeight - 340),
			});
		}
	};

	const handleNumpadDragStart = (e: ReactMouseEvent) => {
		if (!numpadRef.current) return;
		const rect = numpadRef.current.getBoundingClientRect();
		numpadDragOffsetRef.current = {
			x: e.clientX - rect.left,
			y: e.clientY - rect.top,
		};
		setIsNumpadDragging(true);
	};

	const handleNumpadResizeStart = (e: ReactMouseEvent) => {
		e.preventDefault();
		e.stopPropagation();
		numpadResizeStartRef.current = {
			mouseX: e.clientX,
			mouseY: e.clientY,
			width: numpadSize.width,
			height: numpadSize.height,
		};
		setIsNumpadResizing(true);
	};

	const handleNumpadEnter = () => {
		if (currentQuestion?.question_type !== "multiple_numeric") return;
		const blanks =
			(content?.blanks as
				| Array<{ blank_id: string; label: string }>
				| undefined) ?? [];
		if (blanks.length === 0) return;
		const currentIndex = blanks.findIndex(
			(blank) => `blank_${blank.blank_id}` === activeNumericField,
		);
		if (currentIndex >= 0 && currentIndex < blanks.length - 1) {
			const next = blanks[currentIndex + 1];
			setActiveNumericField(`blank_${next.blank_id}`);
			multiNumericInputRefs.current[next.blank_id]?.focus();
		}
	};

	const handleNumpadInput = (key: string) => {
		let targetField = activeNumericField;
		if (!targetField && currentQuestion?.question_type === "numeric") {
			targetField = "value";
		}
		if (!targetField) {
			const blanks =
				(content?.blanks as
					| Array<{ blank_id: string; label: string }>
					| undefined) ?? [];
			if (blanks.length > 0) {
				targetField = `blank_${blanks[0].blank_id}`;
				setActiveNumericField(targetField);
				multiNumericInputRefs.current[blanks[0].blank_id]?.focus();
			}
		}
		if (!targetField) return;

		const currentValue = String(answerInput[targetField] ?? "");
		let nextValue = currentValue;

		if (key === "clear") {
			nextValue = "";
		} else if (key === "backspace") {
			nextValue = currentValue.slice(0, -1);
		} else if (key === ".") {
			if (!currentValue.includes(".")) {
				nextValue =
					currentValue === "" || currentValue === "-"
						? `${currentValue}0.`
						: `${currentValue}.`;
			}
		} else if (key === "-") {
			nextValue = currentValue.startsWith("-")
				? currentValue.slice(1)
				: `-${currentValue}`;
		} else if (/^[0-9]$/.test(key)) {
			nextValue = `${currentValue}${key}`;
		}

		setSingleAnswer(targetField, normalizeNumericInput(nextValue));
	};

	const unansweredCount = useMemo(() => {
		let answered = 0;
		for (let pageNum = 1; pageNum <= totalPages; pageNum++) {
			if (
				pageAnswerStatus[pageNum] === "correct" ||
				pageAnswerStatus[pageNum] === "incorrect"
			) {
				answered++;
			}
		}
		return totalPages - answered;
	}, [pageAnswerStatus, totalPages]);

	const finishSession = async () => {
		if (!sessionId) return;
		setFinishSubmitting(true);
		setFinishError("");
		try {
			// 保存中の解答を待ってから提出する（保存と終了の競合を防ぐ）
			const saveResults = await Promise.all(pendingSavesRef.current.values());
			if (saveResults.includes(false) || failedSaveCount > 0) {
				setFinishError(
					"保存できていない解答があります。「保存をやり直す」を押してから、もう一度提出してください。",
				);
				return;
			}
			const correctCount = Object.values(pageAnswerStatus).filter(
				(s) => s === "correct",
			).length;
			const score = totalPages > 0 ? (correctCount / totalPages) * 100 : 0;

			await axios.put(`/exercise-sessions/${sessionId}/finish`, { score });
			setFinishedScore(Math.round(score));
		} catch (e) {
			console.error(e);
			setFinishError(
				"成績の提出に失敗しました。通信環境を確認して、もう一度お試しください。",
			);
		} finally {
			setFinishSubmitting(false);
		}
	};

	if (loading) {
		return (
			<div className="container mx-auto py-8 px-4 flex items-center justify-center">
				<div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary" />
			</div>
		);
	}

	if (errorMessage || !setInfo) {
		return (
			<div className="container mx-auto py-8 px-4 max-w-2xl">
				{errorMessage && (
					<Alert variant="destructive" className="mb-6">
						<AlertCircle className="h-4 w-4" />
						<AlertDescription>{errorMessage}</AlertDescription>
					</Alert>
				)}
				<Button variant="outline" asChild>
					<Link href={`/weekflows/${courseId}/${weekId}`}>
						演習問題一覧に戻る
					</Link>
				</Button>
			</div>
		);
	}

	if (totalPages === 0) {
		return (
			<div className="container mx-auto py-8 px-4 max-w-2xl">
				<Alert className="mb-6">
					<AlertDescription>
						このセットには問題が含まれていません。
					</AlertDescription>
				</Alert>
				<Button variant="outline" asChild>
					<Link href={`/weekflows/${courseId}/${weekId}`}>
						演習問題一覧に戻る
					</Link>
				</Button>
			</div>
		);
	}

	const questionText = (content?.question as string) ?? "";
	const hintText = (content?.hint as string) ?? "";
	const answerComment = (content?.answer_comment as string) ?? "";
	// 空欄のラベル: 問題文の空欄記号（\fbox{ア} など）と数が合い、ラベルが既定の「解答1」等なら記号を使う
	const blankList =
		(content?.blanks as Array<{
			blank_id: string;
			label: string;
			answers?: number[];
		}>) ?? [];
	const fboxLabels = [...questionText.matchAll(/\\fbox\{([^}]*)\}/g)].map((m) =>
		m[1].trim(),
	);
	const blankLabel = (index: number) => {
		const original = blankList[index]?.label ?? "";
		const useFbox =
			fboxLabels.length === blankList.length && /^解答\s*\d+$/.test(original);
		return useFbox && fboxLabels[index] ? fboxLabels[index] : original;
	};
	// 選択肢が短い（数式だけ・短い語）ならスマホで2列に並べる
	const choiceList =
		(content?.choices as Array<{ choice_id: string; choice_text: string }>) ??
		[];
	const isShortChoice = (text: string) => {
		const plain = text.replace(/\$[^$]*\$/g, "").trim();
		const math = (text.match(/\$[^$]*\$/g) ?? [])
			.join("")
			.replace(/\\(begin|end)\{[a-z]*\}|\\\\|&|\$|\s/g, "");
		return plain.length <= 10 && math.length <= 24;
	};
	const compactChoices =
		choiceList.length >= 2 &&
		choiceList.every((c) => isShortChoice(c.choice_text));
	// 短いラベル（ア・イ等）ならスマホで2列に並べる
	const compactBlanks =
		blankList.length >= 2 &&
		blankList.every((_, i) => blankLabel(i).length <= 4);
	// 中くらいのラベル（10字以内）なら2列にしてラベルを入力欄の上に置く
	const stackedBlanks =
		!compactBlanks &&
		blankList.length >= 2 &&
		blankList.every((_, i) => blankLabel(i).length <= 10);
	// 解説が登録されていない問題でも、せめて正答は示す
	const correctAnswerText = (() => {
		if (!content || !currentQuestion) return "";
		switch (currentQuestion.question_type) {
			case "mcq": {
				const choices =
					(content.choices as Array<{
						choice_id: string;
						choice_text: string;
					}>) ?? [];
				return (
					choices.find((c) => c.choice_id === content.answer)?.choice_text ??
					String(content.answer ?? "")
				);
			}
			case "numeric":
				return String((content.answers as number[] | undefined)?.[0] ?? "");
			case "multiple_numeric":
				return blankList
					.map((b, i) => `${blankLabel(i)}: ${b.answers?.[0] ?? ""}`)
					.join("、");
			case "descriptive":
				return String(content.answer ?? "");
			default:
				return "";
		}
	})();
	// もう一度解く（任意）。保存済みの誤答は、解き直した解答で上書きされる
	const retryCurrentQuestion = () => {
		if (!currentQuestion) return;
		const questionId = currentQuestion.id;
		setRecords((prev) => ({
			...prev,
			[questionId]: { input: {}, result: null, save: "unsaved" },
		}));
		setShowSolution(false);
	};
	const solutionVisible = showSolution;
	// 結果カードに出す「あなたの解答」（スマホでは解答欄を隠して結果カードに置き換えるため）
	const answerSummary = (() => {
		if (!currentQuestion) return "";
		if (currentQuestion.question_type === "mcq") {
			const choices =
				(content?.choices as Array<{
					choice_id: string;
					choice_text: string;
				}>) ?? [];
			return (
				choices.find((c) => c.choice_id === answerInput.choice)?.choice_text ??
				""
			);
		}
		if (currentQuestion.question_type === "multiple_numeric") {
			return blankList
				.map(
					(b, i) =>
						`${blankLabel(i)}: ${answerInput[`blank_${b.blank_id}`] ?? ""}`,
				)
				.join("、");
		}
		return String(answerInput.value ?? "");
	})();

	return (
		<MathJaxSetup>
			<TcAccessTime
				page="student_weekflow_set"
				details={JSON.stringify({
					course_id: courseId,
					week_id: weekId,
					set_id: setId,
					current_page: currentPage,
					current_question_id: currentQuestion?.id,
				})}
			/>
			<div className="container mx-auto pt-4 pb-6 px-4 max-w-5xl space-y-4 max-md:space-y-3 max-md:px-3 max-md:pt-3 max-md:pb-28 max-md:overflow-x-clip">
				{/* スマホではヘッダーに「戻る」があるため、この行は出さない（期限は進捗の行に表示） */}
				<div className="flex flex-wrap items-center justify-between gap-2 px-1 max-md:hidden">
					<Button
						variant="ghost"
						size="sm"
						asChild
						className="text-gray-600 hover:text-gray-900 h-8"
					>
						<Link
							href={`/weekflows/${courseId}/${weekId}`}
							onClick={confirmLeave}
							className="flex items-center gap-2"
						>
							<ArrowLeft className="h-4 w-4" />
							演習問題一覧に戻る
						</Link>
					</Button>
					<div className="text-xs text-gray-500">
						{setInfo.due_date
							? `回答期限: ${new Date(setInfo.due_date).toLocaleString("ja-JP")}`
							: "回答期限: なし"}
					</div>
				</div>

				{sessionError && (
					<Alert variant="destructive">
						<AlertCircle className="h-4 w-4" />
						<AlertDescription className="flex flex-wrap items-center justify-between gap-3">
							<span>{sessionError}</span>
							<Button
								type="button"
								variant="outline"
								size="sm"
								onClick={startSession}
								disabled={sessionStarting}
							>
								{sessionStarting ? "準備中…" : "もう一度試す"}
							</Button>
						</AlertDescription>
					</Alert>
				)}

				<Card className="shadow-none border-grid max-md:gap-0 max-md:py-0">
					<CardContent className="pt-5 max-md:px-4 max-md:py-1">
						{/* スマホ: 1 行に畳んだ進捗 */}
						<div className="flex items-center gap-3 md:hidden">
							<button
								type="button"
								onClick={() => setGridOpen((v) => !v)}
								aria-expanded={gridOpen}
								className="flex h-11 items-center gap-1 text-sm font-semibold text-ink"
							>
								問題一覧
								<ChevronDown
									className={`h-4 w-4 transition-transform ${gridOpen ? "rotate-180" : ""}`}
								/>
							</button>
							{setInfo.due_date && (
								<span className="text-xs text-gray-500">
									期限 {new Date(setInfo.due_date).toLocaleDateString("ja-JP")}
								</span>
							)}
							<span className="ml-auto shrink-0 text-xs tabular-nums text-gray-600">
								解答済み {totalPages - unansweredCount} / {totalPages}
							</span>
							<div className="h-1.5 w-16 shrink-0 rounded-full bg-grid/60">
								<div
									className="h-1.5 rounded-full bg-pencil"
									style={{
										width: `${((totalPages - unansweredCount) / Math.max(totalPages, 1)) * 100}%`,
									}}
								/>
							</div>
						</div>
						<div
							className={gridOpen ? "max-md:mt-1 max-md:pb-3" : "max-md:hidden"}
						>
							<div className="flex justify-center gap-2 flex-wrap max-md:grid max-md:grid-cols-6">
								{Array.from({ length: totalPages }, (_, i) => {
									const pageNum = i + 1;
									const status = pageAnswerStatus[pageNum] || "unanswered";
									return (
										<button
											key={pageNum}
											type="button"
											onClick={() => {
												setCurrentPage(pageNum);
												setGridOpen(false);
											}}
											aria-current={
												pageNum === currentPage ? "step" : undefined
											}
											aria-label={`問題${pageNum}（${
												status === "correct"
													? "正解"
													: status === "incorrect"
														? "不正解"
														: "未解答"
											}）`}
											className={`relative h-10 w-10 max-md:h-11 max-md:w-auto rounded-md border bg-white text-sm font-medium tabular-nums text-ink transition-colors hover:bg-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pencil focus-visible:ring-offset-2 ${
												pageNum === currentPage
													? "border-2 border-pencil text-pencil"
													: status === "unanswered"
														? "border-grid"
														: status === "correct"
															? "border-pass/50"
															: "border-redpen/50"
											}`}
										>
											{pageNum}
											{status !== "unanswered" && (
												<span
													aria-hidden="true"
													className={`absolute -right-2 -top-2.5 flex size-5 items-center justify-center rounded-full bg-white text-base font-bold leading-none ${
														status === "correct" ? "text-pass" : "text-redpen"
													}`}
												>
													{status === "correct" ? "○" : "×"}
												</span>
											)}
										</button>
									);
								})}
							</div>
							<div className="mt-4 flex items-center gap-3 text-xs text-gray-600 max-md:hidden">
								<span className="shrink-0 tabular-nums">
									解答済み {totalPages - unansweredCount} / {totalPages}
								</span>
								<div className="h-1.5 w-full rounded-full bg-grid/60">
									<div
										className="h-1.5 rounded-full bg-pencil transition-[width] duration-300"
										style={{
											width: `${((totalPages - unansweredCount) / Math.max(totalPages, 1)) * 100}%`,
										}}
									/>
								</div>
							</div>
							{/* スマホ: 提出は問題一覧の中から */}
							<Button
								variant="outline"
								className="mt-3 h-11 w-full font-bold md:hidden"
								onClick={() => {
									setFinishError("");
									setFinishDialogOpen(true);
								}}
								disabled={!sessionId}
							>
								成績を提出して終了
								{unansweredCount > 0 ? `（未解答 ${unansweredCount}問）` : ""}
							</Button>
						</div>
						{isPastDue && (
							<Alert variant="destructive" className="mt-4 max-md:mb-3">
								<AlertCircle className="h-4 w-4" />
								<AlertDescription>
									回答期限（
									{new Date(setInfo.due_date!).toLocaleString("ja-JP")}
									）を過ぎているため、解答できません。
								</AlertDescription>
							</Alert>
						)}
					</CardContent>
				</Card>

				<Card className="shadow-none border-grid max-md:gap-3 max-md:py-4">
					<CardHeader className="pb-4 max-md:px-4 max-md:pb-0">
						<div className="flex flex-row items-center justify-between gap-4">
							<CardTitle className="text-lg font-bold text-ink tabular-nums">
								問題 {currentPage}
								<span className="ml-1 text-sm font-normal text-gray-500">
									/ {totalPages}
								</span>
							</CardTitle>
							{hintText && (
								<Button
									variant={showHint ? "secondary" : "outline"}
									size="sm"
									onClick={() => setShowHint(!showHint)}
									className="gap-2 shrink-0 rounded-full max-md:h-11"
								>
									<Lightbulb
										className={`h-4 w-4 ${showHint ? "text-yellow-500 fill-yellow-500" : "text-gray-500"}`}
									/>
									<span className="md:hidden">
										{showHint ? "ヒントを隠す" : "ヒント"}
									</span>
									<span className="max-md:hidden">
										{showHint ? "ヒントを隠す" : "ヒントを見る"}
									</span>
								</Button>
							)}
						</div>
						<CardDescription className="text-sm mt-1 max-md:hidden">
							{currentQuestion?.title ?? "問題"}
						</CardDescription>
					</CardHeader>
					<CardContent className="space-y-4 max-md:px-4">
						<div className="question-body max-w-[40em]">
							<MathJax text={questionText} />
						</div>

						{showHint && hintText && (
							<Alert>
								<Lightbulb className="h-4 w-4" />
								<AlertDescription>
									<MathJax text={hintText} />
								</AlertDescription>
							</Alert>
						)}

						<div
							className={`mt-4 rounded-lg border border-grid bg-white px-5 pb-5 md:px-6 md:pb-6 max-md:mt-3 max-md:px-4 max-md:pb-4 ${submitted ? "max-md:hidden" : ""}`}
						>
							<div className="-mx-5 mb-5 flex items-center justify-between gap-2 rounded-t-lg border-b border-grid bg-paper/60 px-5 py-3 md:-mx-6 md:px-6 max-md:-mx-4 max-md:mb-3 max-md:px-4 max-md:py-2.5">
								<h3 className="text-base font-bold text-ink">解答</h3>
								{(currentQuestion?.question_type === "numeric" ||
									currentQuestion?.question_type === "multiple_numeric") && (
									<Button
										type="button"
										variant="outline"
										size="sm"
										className="max-md:hidden"
										onClick={() => {
											if (currentQuestion?.question_type === "numeric") {
												openNumpadForField("value");
												return;
											}
											const blanks =
												(content?.blanks as
													| Array<{ blank_id: string; label: string }>
													| undefined) ?? [];
											if (blanks.length > 0) {
												openNumpadForField(`blank_${blanks[0].blank_id}`);
												multiNumericInputRefs.current[
													blanks[0].blank_id
												]?.focus();
											}
										}}
									>
										数字入力
									</Button>
								)}
							</div>

							{currentQuestion?.question_type === "mcq" && (
								<div
									className={`space-y-3 ${compactChoices ? "max-md:grid max-md:grid-cols-2 max-md:gap-2 max-md:space-y-0" : ""}`}
								>
									{(
										(content?.choices as Array<{
											choice_id: string;
											choice_text: string;
										}>) ?? []
									).map((choice) => {
										const isSelected =
											(answerInput.choice as string) === choice.choice_id;
										return (
											<label
												key={choice.choice_id}
												className={`flex items-center gap-4 rounded-md border bg-white p-4 transition-colors max-md:min-h-11 max-md:gap-3 max-md:p-3 ${
													isSelected
														? "border-2 border-pencil"
														: "border-grid hover:border-gray-400"
												} ${answerLocked ? "cursor-default opacity-80" : "cursor-pointer"}`}
											>
												<input
													type="radio"
													name="mcq-choice"
													checked={isSelected}
													disabled={answerLocked}
													onChange={() =>
														setSingleAnswer("choice", choice.choice_id)
													}
													className="h-5 w-5 accent-[var(--color-pencil)]"
												/>
												<span className="min-w-0 flex-1 overflow-x-auto text-base">
													<MathJax text={choice.choice_text} />
												</span>
											</label>
										);
									})}
								</div>
							)}

							{currentQuestion?.question_type === "numeric" && (
								<div className="space-y-2">
									<Input
										type="text"
										inputMode="decimal"
										placeholder="数値を入力"
										aria-label="解答（数値）"
										readOnly={answerLocked}
										value={(answerInput.value as string) ?? ""}
										onChange={(e) =>
											setSingleAnswer(
												"value",
												normalizeNumericInput(e.target.value),
											)
										}
										onFocus={(e) => {
											setActiveNumericField("value");
											revealInput(e.currentTarget);
										}}
										enterKeyHint="done"
										onKeyDown={(e) => {
											if (e.key === "Enter") {
												e.preventDefault();
												if (!answerLocked) checkAnswer();
											}
										}}
										className="bg-white border-2 border-slate-400 text-xl tabular-nums py-6 rounded-md focus-visible:border-pencil focus-visible:ring-pencil"
									/>
								</div>
							)}

							{currentQuestion?.question_type === "multiple_numeric" && (
								<div
									className={`space-y-4 max-md:space-y-0 max-md:gap-2 ${compactBlanks || stackedBlanks ? "max-md:grid max-md:grid-cols-2" : "max-md:flex max-md:flex-col"}`}
								>
									{blankList.map((blank, index, blanks) => (
										<div
											key={blank.blank_id}
											className={`rounded-md border border-grid bg-paper/60 p-4 max-md:p-2 ${stackedBlanks ? "" : "max-md:flex max-md:items-center max-md:gap-2"}`}
										>
											<label
												htmlFor={`blank-${blank.blank_id}`}
												className={`mb-2 block text-base font-bold text-ink max-md:px-1 ${stackedBlanks ? "max-md:mb-1 max-md:text-xs" : "max-md:mb-0 max-md:shrink-0"}`}
											>
												{blankLabel(index)}
											</label>
											<Input
												id={`blank-${blank.blank_id}`}
												readOnly={answerLocked}
												ref={(el) => {
													multiNumericInputRefs.current[blank.blank_id] = el;
												}}
												type="text"
												inputMode="decimal"
												className="bg-white border-2 border-slate-400 text-xl tabular-nums py-5 rounded-md focus-visible:border-pencil focus-visible:ring-pencil max-md:h-11 max-md:min-w-0 max-md:py-1 max-md:text-lg"
												enterKeyHint={
													index < blanks.length - 1 ? "next" : "done"
												}
												value={
													(answerInput[`blank_${blank.blank_id}`] as string) ??
													""
												}
												onChange={(e) => {
													setSingleAnswer(
														`blank_${blank.blank_id}`,
														normalizeNumericInput(e.target.value),
													);
												}}
												onFocus={(e) => {
													setActiveNumericField(`blank_${blank.blank_id}`);
													revealInput(e.currentTarget);
												}}
												onKeyDown={(e) => {
													if (e.key !== "Enter") return;
													e.preventDefault();
													const next = blanks[index + 1];
													if (next) {
														multiNumericInputRefs.current[
															next.blank_id
														]?.focus();
														setActiveNumericField(`blank_${next.blank_id}`);
														return;
													}
													// 最後の空欄で「完了」を押したら、そのまま解答する
													if (!answerLocked) checkAnswer();
												}}
											/>
										</div>
									))}
								</div>
							)}

							{currentQuestion?.question_type === "descriptive" && (
								<Textarea
									placeholder="解答を入力"
									aria-label="解答"
									readOnly={answerLocked}
									rows={5}
									value={(answerInput.value as string) ?? ""}
									onChange={(e) => setSingleAnswer("value", e.target.value)}
									onFocus={(e) => revealInput(e.currentTarget)}
									className="bg-white border-2 border-slate-400 rounded-md text-base p-4 focus-visible:border-pencil focus-visible:ring-pencil"
								/>
							)}
						</div>
						<div className="flex justify-end pt-2 max-md:hidden">
							<Button
								onClick={checkAnswer}
								disabled={answerLocked}
								className="px-6 font-bold"
							>
								{isPastDue ? "期限切れ" : submitted ? "解答済み" : "解答する"}
							</Button>
						</div>
					</CardContent>
				</Card>

				{isNumpadOpen &&
					(currentQuestion?.question_type === "numeric" ||
						currentQuestion?.question_type === "multiple_numeric") && (
						<div
							ref={numpadRef}
							className="fixed z-50 rounded-xl border border-gray-200 bg-white p-3 shadow-xl"
							style={{
								left: numpadPosition?.x ?? 16,
								top: numpadPosition?.y ?? 16,
								width: numpadSize.width,
								height: numpadSize.height,
								minWidth: 200,
								minHeight: 220,
								maxWidth: 420,
								maxHeight: 560,
								overflow: "auto",
							}}
						>
							{/* biome-ignore lint/a11y/noStaticElementInteractions: 数字パッドをマウスで動かすためのつまみ（PC のみ。閉じるボタンはキーボードで操作できる） */}
							<div
								className="mb-2 flex items-center justify-between cursor-move select-none"
								onMouseDown={handleNumpadDragStart}
							>
								<p className="text-xs text-gray-500">数字入力</p>
								<Button
									type="button"
									variant="ghost"
									size="sm"
									className="h-7 px-2 text-xs"
									onClick={() => setIsNumpadOpen(false)}
								>
									閉じる
								</Button>
							</div>
							<div className="h-[calc(100%-2.1rem)] flex flex-col">
								<div className="grid flex-1 grid-cols-4 auto-rows-fr gap-2">
									{[
										"7",
										"8",
										"9",
										"backspace",
										"4",
										"5",
										"6",
										"clear",
										"1",
										"2",
										"3",
										"-",
										"0",
										".",
										"enter",
										"",
									].map((key) =>
										key ? (
											<Button
												key={key}
												type="button"
												variant="outline"
												size="sm"
												onClick={() =>
													key === "enter"
														? handleNumpadEnter()
														: handleNumpadInput(key)
												}
												className="h-full min-h-9 text-sm"
											>
												{key === "backspace"
													? "⌫"
													: key === "clear"
														? "C"
														: key === "enter"
															? "Enter"
															: key}
											</Button>
										) : (
											<div key="numpad-empty" />
										),
									)}
								</div>
							</div>
							{/* biome-ignore lint/a11y/noStaticElementInteractions: 数字パッドの大きさをマウスで変えるためのつまみ（PC のみ） */}
							<div
								className="absolute bottom-1 right-1 h-4 w-4 cursor-se-resize rounded-sm bg-gray-200"
								onMouseDown={handleNumpadResizeStart}
							/>
						</div>
					)}

				{submitted && (
					<div ref={resultRef}>
						<Card
							className={`border-grid border-l-4 shadow-none ${
								isCorrect ? "border-l-pass" : "border-l-redpen"
							}`}
						>
							<CardHeader className="pb-3">
								<CardTitle
									className={`flex items-center gap-3 text-xl ${isCorrect ? "text-pass" : "text-redpen"}`}
								>
									<span
										aria-hidden="true"
										className="text-3xl font-bold leading-none"
									>
										{isCorrect ? "○" : "×"}
									</span>
									{isCorrect ? "正解" : "不正解"}
								</CardTitle>
								{answerSummary && (
									<div className="flex flex-wrap items-baseline gap-1 text-sm text-gray-600 md:hidden">
										あなたの解答：
										<b className="text-ink">
											<MathJax text={answerSummary} />
										</b>
									</div>
								)}
								<p className="text-sm text-gray-600" aria-live="polite">
									{currentRecord?.save === "saving" && "解答を保存しています…"}
									{currentRecord?.save === "saved" && "解答を保存しました"}
									{currentRecord?.save === "unsaved" &&
										"解答はまだ保存されていません（記録の準備ができ次第、自動で保存します）"}
								</p>
								{currentRecord?.save === "failed" && (
									<div
										className="flex flex-wrap items-center gap-3 text-sm text-red-700"
										role="alert"
									>
										<span>解答を保存できませんでした。</span>
										<Button
											type="button"
											variant="outline"
											size="sm"
											onClick={retryFailedSaves}
										>
											保存をやり直す
										</Button>
									</div>
								)}
							</CardHeader>
							<CardContent className="space-y-4 empty:hidden">
								{/* 操作は常に結果のすぐ下に置く（解説を開いても下に押しやられない）。
							    不正解: 解き直すか正答を見るかを学習者が選ぶ（強制しない）／正解: 解説は必要なときだけ開く */}
								{(isCorrect === false || answerComment) && (
									<div className="flex flex-wrap gap-2">
										{isCorrect === false && !isPastDue && (
											<Button
												type="button"
												className="max-md:h-11"
												onClick={retryCurrentQuestion}
											>
												もう一度解く
											</Button>
										)}
										<Button
											type="button"
											variant="outline"
											className="max-md:h-11"
											aria-expanded={showSolution}
											onClick={() => setShowSolution((v) => !v)}
										>
											{showSolution
												? "閉じる"
												: isCorrect === false
													? answerComment
														? "正答と解説を見る"
														: "正答を見る"
													: "解説を見る"}
										</Button>
									</div>
								)}
								{solutionVisible &&
									((correctAnswerText && isCorrect === false) ||
										answerComment) && (
										<div className="space-y-3 rounded-md bg-paper p-5">
											{correctAnswerText && isCorrect === false && (
												<div className="question-body">
													<span className="mr-2 font-bold">正答</span>
													<MathJax text={correctAnswerText} />
												</div>
											)}
											{answerComment && (
												<div>
													<h4 className="mb-2 font-bold text-ink">解説</h4>
													<div className="question-body max-w-[40em]">
														<MathJax text={answerComment} />
													</div>
												</div>
											)}
										</div>
									)}
							</CardContent>
						</Card>
					</div>
				)}

				{/* スマホ: 画面下に固定した操作バー（PC の下部カードと同じボタン） */}
				<div className="fixed inset-x-0 bottom-0 z-30 flex gap-2 border-t border-grid bg-white px-3 pt-2 pb-[calc(0.5rem+env(safe-area-inset-bottom))] md:hidden">
					<Button
						variant="outline"
						className="h-11 px-3"
						onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
						disabled={currentPage <= 1}
					>
						<ArrowLeft className="h-4 w-4" />
						前の問題
					</Button>
					{!submitted ? (
						<Button
							className="h-11 flex-1 font-bold"
							onClick={checkAnswer}
							disabled={answerLocked}
						>
							{isPastDue ? "期限切れ" : "解答する"}
						</Button>
					) : currentPage < totalPages ? (
						<Button
							variant={isCorrect ? "default" : "outline"}
							className="h-11 flex-1 font-bold"
							onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
						>
							次の問題
							<ArrowRight className="h-4 w-4" />
						</Button>
					) : (
						<Button
							className="h-11 flex-1 font-bold"
							onClick={() => {
								setFinishError("");
								setFinishDialogOpen(true);
							}}
							disabled={!sessionId}
						>
							成績を提出して終了
						</Button>
					)}
					{!submitted && (
						<Button
							variant="outline"
							className="h-11 px-3"
							onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
							disabled={currentPage >= totalPages}
						>
							次の問題
							<ArrowRight className="h-4 w-4" />
						</Button>
					)}
				</div>

				<Card className="shadow-none border-grid max-md:hidden">
					<CardContent className="pt-6 flex flex-wrap items-center justify-between gap-3">
						<Button
							variant="outline"
							onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
							disabled={currentPage <= 1}
							className="gap-2 order-1 flex-1 sm:flex-none"
						>
							<ArrowLeft className="h-4 w-4" />
							前の問題
						</Button>
						<Button
							variant="outline"
							className="border-ink/30 text-ink font-bold px-6 order-3 w-full sm:order-2 sm:w-auto"
							onClick={() => {
								setFinishError("");
								setFinishDialogOpen(true);
							}}
							disabled={!sessionId}
						>
							成績を提出して終了
						</Button>
						<Button
							variant="outline"
							onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
							disabled={currentPage >= totalPages}
							className="gap-2 order-2 flex-1 sm:order-3 sm:flex-none"
						>
							次の問題
							<ArrowRight className="h-4 w-4" />
						</Button>
					</CardContent>
				</Card>

				{/* 提出の確認・結果ダイアログ */}
				<Dialog
					open={finishDialogOpen}
					onOpenChange={(open) => {
						// 提出完了後は×やオーバーレイで閉じても一覧に戻る
						if (!open && finishedScore !== null) {
							router.push(`/weekflows/${courseId}/${weekId}`);
							return;
						}
						if (!finishSubmitting) setFinishDialogOpen(open);
					}}
				>
					<DialogContent className="sm:max-w-md">
						{finishedScore === null ? (
							<>
								<DialogHeader>
									<DialogTitle>成績を提出して終了しますか？</DialogTitle>
									<DialogDescription className="space-y-2 pt-2">
										提出するとこの演習セッションは終了します。
									</DialogDescription>
								</DialogHeader>
								{unansweredCount > 0 && (
									<Alert className="border-amber-300 bg-amber-50 text-amber-800">
										<AlertCircle className="h-4 w-4 !text-amber-600" />
										<AlertDescription>
											未解答の問題が {unansweredCount}{" "}
											問あります。未解答のまま提出すると不正解として集計されます。
										</AlertDescription>
									</Alert>
								)}
								{finishError && (
									<Alert variant="destructive">
										<AlertCircle className="h-4 w-4" />
										<AlertDescription className="space-y-2">
											<p>{finishError}</p>
											{failedSaveCount > 0 && (
												<Button
													type="button"
													variant="outline"
													size="sm"
													onClick={retryFailedSaves}
												>
													保存をやり直す（{failedSaveCount}問）
												</Button>
											)}
										</AlertDescription>
									</Alert>
								)}
								<DialogFooter className="gap-2 sm:gap-0">
									<Button
										variant="outline"
										onClick={() => setFinishDialogOpen(false)}
										disabled={finishSubmitting}
									>
										解答に戻る
									</Button>
									<Button
										className="bg-green-600 hover:bg-green-700 text-white"
										onClick={finishSession}
										disabled={finishSubmitting}
									>
										{finishSubmitting ? "提出中..." : "提出して終了"}
									</Button>
								</DialogFooter>
							</>
						) : (
							<>
								<DialogHeader>
									<div className="flex justify-center pb-2">
										<CheckCircle className="h-14 w-14 text-green-500" />
									</div>
									<DialogTitle className="text-center">
										お疲れ様でした！
									</DialogTitle>
									<DialogDescription className="text-center pt-2">
										スコア {finishedScore} 点を記録しました。
									</DialogDescription>
								</DialogHeader>
								<DialogFooter>
									<Button
										className="w-full"
										onClick={() =>
											router.push(`/weekflows/${courseId}/${weekId}`)
										}
									>
										演習問題一覧に戻る
									</Button>
								</DialogFooter>
							</>
						)}
					</DialogContent>
				</Dialog>
			</div>
		</MathJaxSetup>
	);
}
