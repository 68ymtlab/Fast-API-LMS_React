// 実行: node --experimental-strip-types --test src/components/students/tutor/figanim.test.mjs
// 動く図の部品はブラウザ（DOM）が要るので、ここでは数の読み取りと、読み込んでも window に触らないことだけを確かめる
import assert from "node:assert/strict";
import { test } from "node:test";
import { mounters, parseNum } from "./figanim.ts";

test("読み込むだけなら window・document に触らない（サーバー側で読み込んでも壊れない）", () => {
	assert.equal(typeof globalThis.window, "undefined");
	assert.deepEqual(Object.keys(mounters).sort(), ["eigen", "linmap", "solve"]);
});

test("数の読み取り：整数・分数・根号・LaTeX", () => {
	assert.equal(parseNum(3), 3);
	assert.equal(parseNum("-3"), -3);
	assert.equal(parseNum("−2"), -2);
	assert.equal(parseNum("1/2"), 0.5);
	assert.equal(parseNum("\\frac{3}{4}"), 0.75);
	assert.equal(parseNum("-\\dfrac{1}{2}"), -0.5);
	assert.ok(Math.abs(parseNum("1+√2") - (1 + Math.SQRT2)) < 1e-12);
	assert.ok(Math.abs(parseNum("2\\sqrt{2}") - 2 * Math.SQRT2) < 1e-12);
	assert.equal(parseNum("2^3"), 8);
});

test("読めない数は NaN（図は静止図にもどる）", () => {
	assert.ok(Number.isNaN(parseNum("")));
	assert.ok(Number.isNaN(parseNum("a")));
	assert.ok(Number.isNaN(parseNum("1+")));
	assert.ok(Number.isNaN(parseNum("(1")));
});
