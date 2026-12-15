// 実行: node --experimental-strip-types --test src/lib/tutor/figPrefs.test.mjs（TypeScript の figPrefs.ts を直接読む。Node 22.6 以上）
import assert from "node:assert/strict";
import { test } from "node:test";
import {
	createFigPrefsStore,
	DEFAULT_FIG_PREFS,
	FIG_PREFS_KEYS,
	loadFigPrefs,
	saveFigPrefs,
	toRequestPrefs,
} from "./figPrefs.ts";

const memoryStorage = (init = {}) => {
	const m = new Map(Object.entries(init));
	return {
		getItem: (k) => (m.has(k) ? m.get(k) : null),
		setItem: (k, v) => void m.set(k, String(v)),
		dump: () => Object.fromEntries(m),
	};
};

test("保存がなければ既定（図を出す・隠した図なし）", () => {
	assert.deepEqual(loadFigPrefs(memoryStorage()), { inline: true, hidden: [] });
	assert.equal(loadFigPrefs(null), DEFAULT_FIG_PREFS);
});

test("保存した値を読む。壊れた値・おかしな鍵は捨てる", () => {
	const s = memoryStorage({
		[FIG_PREFS_KEYS.inline]: "false",
		[FIG_PREFS_KEYS.hidden]: JSON.stringify([
			"F28",
			"T:eigen",
			"F28",
			"<script>",
			3,
			"T:linmap",
		]),
	});
	assert.deepEqual(loadFigPrefs(s), {
		inline: false,
		hidden: ["F28", "T:eigen", "T:linmap"],
	});
	const broken = memoryStorage({
		[FIG_PREFS_KEYS.inline]: "{",
		[FIG_PREFS_KEYS.hidden]: '"x"',
	});
	assert.deepEqual(loadFigPrefs(broken), { inline: true, hidden: [] });
});

test("localStorage が使えなくても（例外）既定で動く", () => {
	const throwing = {
		getItem() {
			throw new Error("denied");
		},
		setItem() {
			throw new Error("denied");
		},
	};
	assert.deepEqual(loadFigPrefs(throwing), { inline: true, hidden: [] });
	assert.doesNotThrow(() =>
		saveFigPrefs(throwing, { inline: false, hidden: ["F1"] }),
	);
});

test("送信用の形（prefs）", () => {
	assert.deepEqual(
		toRequestPrefs({ inline: false, hidden: ["F28", "T:eigen"] }),
		{
			inline_figures: false,
			hidden_figures: ["F28", "T:eigen"],
		},
	);
});

test("設定の共有：隠す・元に戻す・図を出すかの切り替えが保存され、購読者に知らされる", () => {
	const storage = memoryStorage();
	const store = createFigPrefsStore(() => storage);
	let calls = 0;
	const unsubscribe = store.subscribe(() => {
		calls += 1;
	});
	const first = store.get();
	assert.equal(
		store.get(),
		first,
		"変わらなければ同じオブジェクト（useSyncExternalStore 用）",
	);

	store.hide("F28");
	store.hide("F28"); // 2回目は何もしない
	store.hide("T:eigen");
	store.hide("bad key"); // おかしな鍵は無視
	store.hide("S26-10"); // 補足の図の id の形でないものも無視
	assert.deepEqual(store.get().hidden, ["F28", "T:eigen"]);
	assert.equal(calls, 2);
	assert.notEqual(store.get(), first);

	store.setInline(false);
	store.setInline(false);
	assert.equal(store.get().inline, false);
	assert.equal(calls, 3);
	assert.deepEqual(storage.dump(), {
		[FIG_PREFS_KEYS.inline]: "false",
		[FIG_PREFS_KEYS.hidden]: JSON.stringify(["F28", "T:eigen"]),
	});

	// 別のタブ・次に開いたときも同じ設定
	assert.deepEqual(loadFigPrefs(storage), {
		inline: false,
		hidden: ["F28", "T:eigen"],
	});

	store.unhideAll();
	assert.deepEqual(store.get().hidden, []);
	assert.equal(calls, 4);
	unsubscribe();
	store.hide("F1");
	assert.equal(calls, 4);
});

test("補足の図（S26-1）も隠せる。保存から読める", () => {
	const storage = memoryStorage();
	const store = createFigPrefsStore(() => storage);
	store.hide("S26-1");
	assert.deepEqual(store.get().hidden, ["S26-1"]);
	assert.deepEqual(loadFigPrefs(storage).hidden, ["S26-1"]);
	assert.deepEqual(toRequestPrefs(store.get()).hidden_figures, ["S26-1"]);
});
