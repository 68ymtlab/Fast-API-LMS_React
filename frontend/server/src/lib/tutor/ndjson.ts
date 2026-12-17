// 1 行 1 JSON（NDJSON）の読み取り。受け取った断片をためて、改行ごとに JSON にして返す。
// 読めない行・空行は捨てる（途中で切れた行は次の断片とつなげてから読む）。
// テスト: ndjson.test.mjs（node --experimental-strip-types --test）

export type NdjsonParser<T> = {
	/** 受け取った断片を足し、読み終わった行の JSON を返す */
	push(chunk: string): T[];
	/** 最後に改行のない行が残っていれば読む */
	flush(): T[];
};

export function createNdjsonParser<T = unknown>(): NdjsonParser<T> {
	let buf = "";
	const parseLine = (raw: string, out: T[]) => {
		const line = raw.trim();
		if (!line) return;
		try {
			out.push(JSON.parse(line) as T);
		} catch {
			/* 読めない行は捨てる */
		}
	};
	return {
		push(chunk: string) {
			buf += chunk;
			const out: T[] = [];
			let nl = buf.indexOf("\n");
			while (nl >= 0) {
				parseLine(buf.slice(0, nl), out);
				buf = buf.slice(nl + 1);
				nl = buf.indexOf("\n");
			}
			return out;
		},
		flush() {
			const out: T[] = [];
			parseLine(buf, out);
			buf = "";
			return out;
		},
	};
}

// /api/tutor/message_stream が流す知らせ
export type TutorStageEvent = {
	type: "stage";
	key?: string;
	label?: string;
	done_label?: string;
	elapsed_ms?: number;
};
export type TutorDraftEvent = {
	type: "draft";
	attempt?: number;
	text?: string;
};
// 先に届く確かめ済みの部分（計算・教科書の該当箇所・教科書の図）。説明はこのあと done で届く
export type TutorPartialEvent = {
	type: "partial";
	text_md?: string;
	figures?: unknown[];
	has_calc?: boolean;
	elapsed_ms?: number;
};
export type TutorDoneEvent<R> = { type: "done"; response: R };
export type TutorErrorEvent = {
	type: "error";
	status?: number;
	code?: string;
	detail?: string;
	retry_after_sec?: number;
	[k: string]: unknown;
};
export type TutorStreamEvent<R> =
	| TutorStageEvent
	| TutorDraftEvent
	| TutorPartialEvent
	| TutorDoneEvent<R>
	| TutorErrorEvent;

// 待っている間の表示の状態：いまの段階・終わった段階（同じ段階が2回あっても1行だけ）・下書き
export type TurnProgress = {
	current: TutorStageEvent | null;
	done: string[];
	draft: { attempt: number; text: string } | null;
};

export const EMPTY_PROGRESS: TurnProgress = {
	current: null,
	done: [],
	draft: null,
};

export function reduceProgress(
	p: TurnProgress,
	ev: TutorStageEvent | TutorDraftEvent,
): TurnProgress {
	if (ev.type === "stage") {
		if (!ev.label) return p;
		const prevDone = p.current?.done_label;
		const done =
			prevDone && !p.done.includes(prevDone) ? [...p.done, prevDone] : p.done;
		return { ...p, current: ev, done };
	}
	if (typeof ev.text !== "string" || !ev.text.trim()) return p;
	return { ...p, draft: { attempt: Number(ev.attempt) || 0, text: ev.text } };
}
