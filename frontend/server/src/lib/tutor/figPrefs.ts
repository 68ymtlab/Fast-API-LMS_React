// 図の設定（このブラウザだけに保存）。本文に図を出すか・隠した図（教科書の図は "F28"、テンプレート図は "T:eigen"、補足の図は "S26-1"）。
// 送信のたびに prefs として送る（{inline_figures, hidden_figures}）。React からは useSyncExternalStore で読む。
// テスト: figPrefs.test.mjs（node --experimental-strip-types --test）

export type FigPrefs = {
	inline: boolean;
	hidden: readonly string[];
};

export type StorageLike = Pick<Storage, "getItem" | "setItem">;

export const FIG_PREFS_KEYS = {
	inline: "tutor.fig.inline",
	hidden: "tutor.fig.hidden",
} as const;

export const DEFAULT_FIG_PREFS: FigPrefs = Object.freeze({
	inline: true,
	hidden: Object.freeze([]) as readonly string[],
});

const MAX_HIDDEN = 200;
const KEY_RE = /^(?:F\d{1,4}|T:[A-Za-z0-9_]{1,40}|S\d{2}-\d)$/;

export function loadFigPrefs(
	storage: StorageLike | null | undefined,
): FigPrefs {
	if (!storage) return DEFAULT_FIG_PREFS;
	let inline = DEFAULT_FIG_PREFS.inline;
	let hidden: string[] = [];
	try {
		const v = storage.getItem(FIG_PREFS_KEYS.inline);
		if (v !== null) {
			const parsed = JSON.parse(v);
			if (typeof parsed === "boolean") inline = parsed;
		}
	} catch {
		/* 壊れた値は既定に戻す */
	}
	try {
		const v = storage.getItem(FIG_PREFS_KEYS.hidden);
		if (v !== null) {
			const parsed = JSON.parse(v);
			if (Array.isArray(parsed)) {
				hidden = [
					...new Set(
						parsed.filter(
							(x): x is string => typeof x === "string" && KEY_RE.test(x),
						),
					),
				].slice(0, MAX_HIDDEN);
			}
		}
	} catch {
		/* 壊れた値は既定に戻す */
	}
	return { inline, hidden };
}

export function saveFigPrefs(
	storage: StorageLike | null | undefined,
	prefs: FigPrefs,
): void {
	if (!storage) return;
	try {
		storage.setItem(FIG_PREFS_KEYS.inline, JSON.stringify(prefs.inline));
		storage.setItem(FIG_PREFS_KEYS.hidden, JSON.stringify(prefs.hidden));
	} catch {
		/* 保存できない環境（容量・プライベートモード）は、このページの間だけ覚える */
	}
}

export function toRequestPrefs(p: FigPrefs): {
	inline_figures: boolean;
	hidden_figures: string[];
} {
	return { inline_figures: p.inline, hidden_figures: [...p.hidden] };
}

export type FigPrefsStore = {
	get(): FigPrefs;
	subscribe(fn: () => void): () => void;
	setInline(on: boolean): void;
	hide(key: string): void;
	unhideAll(): void;
};

// 画面全体で1つの設定を共有する（ある図を隠すと、同じ図・同じ種類の図が全部消える）
export function createFigPrefsStore(
	getStorage: () => StorageLike | null | undefined,
): FigPrefsStore {
	let state: FigPrefs | null = null;
	const subs = new Set<() => void>();
	const get = () => {
		if (state === null) state = loadFigPrefs(getStorage());
		return state;
	};
	const set = (next: FigPrefs) => {
		state = next;
		saveFigPrefs(getStorage(), next);
		for (const fn of subs) fn();
	};
	return {
		get,
		subscribe(fn) {
			subs.add(fn);
			return () => {
				subs.delete(fn);
			};
		},
		setInline(on) {
			const cur = get();
			if (cur.inline !== on) set({ ...cur, inline: on });
		},
		hide(key) {
			const cur = get();
			if (!KEY_RE.test(key) || cur.hidden.includes(key)) return;
			set({ ...cur, hidden: [...cur.hidden, key].slice(-MAX_HIDDEN) });
		},
		unhideAll() {
			const cur = get();
			if (cur.hidden.length) set({ ...cur, hidden: [] });
		},
	};
}

const browserStorage = (): StorageLike | null => {
	try {
		return typeof window !== "undefined" ? window.localStorage : null;
	} catch {
		return null;
	}
};

export const figPrefsStore = createFigPrefsStore(browserStorage);
