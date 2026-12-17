// チューターへの1ターンの送信。進み具合（stage）・下書き（draft）・先に届く確かめ済みの部分（partial）を受け取りながら待つ。
//   POST /api/tutor/message_stream（NDJSON）。ブラウザの axios はストリームを読めないので fetch で読む。
//   ストリームが使えない（何も届く前に 404 など）ときは POST /api/tutor/message にもどる。
//   失敗は axios と同じ形（error.response = {status, data: {detail, code, retry_after_sec}}）で投げるので、
//   画面側は parseTutorError（src/lib/tutor/errors.ts）でそのまま出し分けられる。
import axios, { getAccessTokenCached } from "@/lib/axios";
import {
	createNdjsonParser,
	type TutorDraftEvent,
	type TutorPartialEvent,
	type TutorStageEvent,
	type TutorStreamEvent,
} from "@/lib/tutor/ndjson";
import config from "@/lib/utils/config";

export type StreamHandlers = {
	onStage?: (ev: TutorStageEvent) => void;
	onDraft?: (ev: TutorDraftEvent) => void;
	onPartial?: (ev: TutorPartialEvent) => void;
};

type ErrorData = {
	detail?: string;
	code?: string;
	retry_after_sec?: number;
	[k: string]: unknown;
};

export class TutorStreamError extends Error {
	response: { status: number; data: ErrorData };
	constructor(status: number, data: ErrorData) {
		super(data.detail || `HTTP ${status}`);
		this.name = "TutorStreamError";
		this.response = { status, data };
	}
}

const CUT_OFF_MESSAGE = "応答が途中で切れました。もう一度送ってください。";

async function readErrorBody(res: Response): Promise<ErrorData> {
	try {
		const data = (await res.json()) as unknown;
		return data && typeof data === "object" ? (data as ErrorData) : {};
	} catch {
		return {};
	}
}

export async function postTutorMessage<R>(
	body: Record<string, unknown>,
	handlers: StreamHandlers = {},
	signal?: AbortSignal,
): Promise<R> {
	const fallback = async () =>
		(await axios.post<R>("/tutor/message", body, { signal })).data;

	let res: Response;
	try {
		const token = await getAccessTokenCached().catch(() => null);
		res = await fetch(`${config.apiBaseUrl}/api/tutor/message_stream`, {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				Accept: "application/x-ndjson",
				...(token ? { Authorization: `Bearer ${token}` } : {}),
			},
			body: JSON.stringify(body),
			credentials: "include",
			signal,
		});
	} catch (e) {
		if (signal?.aborted) throw e;
		// ストリームに繋がらない（古い backend・プロキシなど）。まだ何も届いていないので /message で送り直す
		return fallback();
	}

	// 何も届く前の失敗：ストリームが無い（404/405）・本体が読めない・トークンが古い（401。axios が更新して送り直す）
	if (
		res.status === 404 ||
		res.status === 405 ||
		res.status === 401 ||
		(res.ok && !res.body)
	) {
		return fallback();
	}
	if (!res.ok) throw new TutorStreamError(res.status, await readErrorBody(res));
	if (!res.body)
		throw new TutorStreamError(res.status, { detail: CUT_OFF_MESSAGE });

	const reader = res.body.getReader();
	const dec = new TextDecoder();
	const parser = createNdjsonParser<TutorStreamEvent<R>>();
	const handle = (ev: TutorStreamEvent<R>): R | undefined => {
		if (!ev || typeof ev !== "object") return undefined;
		if (ev.type === "done") return ev.response;
		if (ev.type === "error") {
			const { type: _t, status, ...rest } = ev;
			throw new TutorStreamError(Number(status) || 500, rest as ErrorData);
		}
		if (ev.type === "stage") handlers.onStage?.(ev);
		else if (ev.type === "draft") handlers.onDraft?.(ev);
		else if (ev.type === "partial") handlers.onPartial?.(ev);
		return undefined;
	};
	try {
		for (;;) {
			const { value, done } = await reader.read();
			const events = value
				? parser.push(dec.decode(value, { stream: true }))
				: [];
			if (done) events.push(...parser.push(dec.decode()), ...parser.flush());
			for (const ev of events) {
				const r = handle(ev);
				if (r !== undefined) return r;
			}
			if (done) break;
		}
	} catch (e) {
		if (e instanceof TutorStreamError || signal?.aborted) throw e;
		throw new TutorStreamError(0, { detail: CUT_OFF_MESSAGE });
	} finally {
		reader.cancel().catch(() => {
			/* 読み終わっている */
		});
	}
	throw new TutorStreamError(0, { detail: CUT_OFF_MESSAGE });
}

// 画面での操作の記録（実験用）。待たない・失敗しても何もしない
export function logTutorEvent(
	event: string,
	payload: Record<string, unknown> = {},
	turnId?: number | null,
): void {
	void axios
		.post("/tutor/event", {
			event,
			payload,
			...(turnId ? { turn_id: turnId } : {}),
		})
		.catch(() => {
			/* 記録は付加情報なので失敗は無視 */
		});
}
