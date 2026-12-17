// 実行: node --experimental-strip-types --test src/lib/tutor/ndjson.test.mjs（TypeScript の ndjson.ts を直接読む。Node 22.6 以上）
import assert from "node:assert/strict";
import { test } from "node:test";
import {
	createNdjsonParser,
	EMPTY_PROGRESS,
	reduceProgress,
} from "./ndjson.ts";

test("1行1JSON を読む。途中で切れた行は次の断片とつなげる", () => {
	const p = createNdjsonParser();
	assert.deepEqual(
		p.push('{"type":"stage","label":"教科書を探す"}\n{"type":"dr'),
		[{ type: "stage", label: "教科書を探す" }],
	);
	assert.deepEqual(p.push('aft","text":"下書き"}\n'), [
		{ type: "draft", text: "下書き" },
	]);
	assert.deepEqual(p.flush(), []);
});

test("1つの断片に何行あっても全部読む。空行・CRLF も扱う", () => {
	const p = createNdjsonParser();
	assert.deepEqual(p.push('{"a":1}\r\n\r\n{"a":2}\n\n{"a":3}\n'), [
		{ a: 1 },
		{ a: 2 },
		{ a: 3 },
	]);
});

test("読めない行は捨てて、次の行を読む", () => {
	const p = createNdjsonParser();
	assert.deepEqual(p.push('{"a":1}\nこわれた行\n{"a":2}\n'), [
		{ a: 1 },
		{ a: 2 },
	]);
});

test("最後の改行がない行は flush で読む", () => {
	const p = createNdjsonParser();
	assert.deepEqual(p.push('{"type":"done","response":{"reply":"x"}}'), []);
	assert.deepEqual(p.flush(), [{ type: "done", response: { reply: "x" } }]);
	assert.deepEqual(p.flush(), []);
});

test("日本語の途中で断片が切れても（TextDecoder の stream で）正しく読める", () => {
	const bytes = new TextEncoder().encode('{"text":"固有値"}\n');
	const dec = new TextDecoder();
	const p = createNdjsonParser();
	const out = [];
	for (let i = 0; i < bytes.length; i += 3) {
		out.push(...p.push(dec.decode(bytes.slice(i, i + 3), { stream: true })));
	}
	out.push(...p.push(dec.decode()), ...p.flush());
	assert.deepEqual(out, [{ text: "固有値" }]);
});

test("進み具合：前の段階を「終わった」に移す（同じ段階は1行だけ）", () => {
	let s = EMPTY_PROGRESS;
	s = reduceProgress(s, {
		type: "stage",
		key: "search",
		label: "教科書を探しています",
		done_label: "教科書を探した",
	});
	assert.equal(s.current?.key, "search");
	assert.deepEqual(s.done, []);
	s = reduceProgress(s, {
		type: "stage",
		key: "write",
		label: "回答を書いています",
		done_label: "回答を書いた",
	});
	assert.deepEqual(s.done, ["教科書を探した"]);
	s = reduceProgress(s, {
		type: "stage",
		key: "check",
		label: "確かめています",
		done_label: "確かめた",
	});
	s = reduceProgress(s, {
		type: "stage",
		key: "regenerate",
		label: "書き直しています",
		done_label: "回答を書いた",
	});
	s = reduceProgress(s, {
		type: "stage",
		key: "check",
		label: "確かめています",
		done_label: "確かめた",
	});
	assert.deepEqual(s.done, ["教科書を探した", "回答を書いた", "確かめた"]);
	// label の無い段階は無視
	assert.equal(reduceProgress(s, { type: "stage" }), s);
});

test("進み具合：下書きは最新のものに置き換える（空の下書きは無視）", () => {
	let s = reduceProgress(EMPTY_PROGRESS, {
		type: "draft",
		attempt: 0,
		text: "途中",
	});
	assert.deepEqual(s.draft, { attempt: 0, text: "途中" });
	s = reduceProgress(s, { type: "draft", attempt: 1, text: "書き直し" });
	assert.deepEqual(s.draft, { attempt: 1, text: "書き直し" });
	assert.equal(reduceProgress(s, { type: "draft", attempt: 1, text: "  " }), s);
});
